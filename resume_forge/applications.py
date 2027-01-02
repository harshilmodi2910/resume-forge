"""The applications of the Tracker: one row per job you applied for, whatever was built for it. No AI.

A row is the job link, its source and place, and your follow-up date and notes. Everything else in it (company, role, files,
skills added without proof) is read from the History entries that belong to it: runs, Letters entries and Just want file entries.
History (history.py) uses this class; tracker.py writes the Excel file."""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import PureWindowsPath
from urllib.parse import unquote, parse_qsl, urlencode, urlsplit

from .added_skills import names
from .privacy import KEY_TYPED, has_key

FOLLOW_UP_DAYS = 7
MAX_LINK, MAX_PLACE, MAX_NOTES = 2000, 120, 30_000
BOARDS = {"linkedin.com": "LinkedIn", "lnkd.in": "LinkedIn", "glassdoor.com": "Glassdoor", "ziprecruiter.com": "ZipRecruiter", "dice.com": "Dice",
          "joinhandshake.com": "Handshake", "monster.com": "Monster", "careerbuilder.com": "CareerBuilder", "simplyhired.com": "SimplyHired",
          "usajobs.gov": "USAJOBS", "clearancejobs.com": "ClearanceJobs", "wellfound.com": "Wellfound", "builtin.com": "Built In", "indeed.com": "Indeed"}
COMPANY = "Company site"
SOURCES = (*sorted(set(BOARDS.values()), key=str.lower), COMPANY, "Referral", "Other")
_TRACKING = re.compile(r"utm_\w+|trk\w*|tracking\w*|ref|refid|referer|referrer|gclid|fbclid|msclkid|mc_[ce]id|lipi|midtoken|src|source|from|e?bp|position|pagenum", re.I)
# (its table, the kind of its number)
_TABLES = ("runs", "letters", "made")
# Only for tracking: taken out of a link when it is saved. ref, source, src, from and position stay, because a site may need them to open the job.
_CODES = re.compile(r"utm_\w+|trk\w*|trackingid|refid|referer|referrer|gclid|fbclid|msclkid|mc_[ce]id|lipi", re.I)


# ------------------------------------------------------------------ the link, its source and the place

def clean_link(text: str) -> str:
    """A web address as it was typed, without its tracking codes, or ValueError."""
    text = (text or "").strip()
    if not text:
        return ""
    if has_key(text):
        raise ValueError(KEY_TYPED)
    if not re.match(r"[a-z][a-z0-9+.-]*:", text, re.I) or re.match(r"[\w.-]+:\d+(/|$)", text):
        text = "https://" + text
    try:
        at = urlsplit(text)
        ok = at.scheme.lower() in ("http", "https") and re.fullmatch(r"[\w-]+(\.[\w-]+)+", at.hostname or "") and not at.username and not at.password
        at.port                                     # noqa: B018 (ValueError when it is no number)
    except ValueError:
        ok = False
    if not ok or re.search(r"[\s\x00-\x1f<>\"]", text) or len(text) > MAX_LINK:
        raise ValueError("The job link must be a web address, like https://example.com/jobs/1.")
    front, mark, rest = text.partition("?")
    if not mark or "#" in front:
        return text
    query, hash_, page = rest.partition("#")
    query = "&".join(x for x in query.split("&") if not _CODES.fullmatch(unquote(x.partition("=")[0])))
    return front + (f"?{query}" if query else "") + hash_ + page


def clean_place(text: str) -> str:
    text = " ".join((text or "").split())
    if has_key(text):
        raise ValueError(KEY_TYPED)
    if len(text) > MAX_PLACE:
        raise ValueError(f"The location can have at most {MAX_PLACE} characters.")
    return text


def clean_where(where: dict) -> dict:
    """The boxes Job link, Source and Location, checked. ValueError says what is wrong."""
    source = (where.get("source") or "").strip()
    if source and source not in SOURCES:
        raise ValueError("Pick the source from the list.")
    return {"link": clean_link(where.get("link") or ""), "source": source, "location": clean_place(where.get("location") or "")}


def source_of(link: str) -> str:
    """Where a job was found, from its link's website. "" without a link."""
    host = (urlsplit(link).hostname or "").lower() if link else ""
    if not host:
        return ""
    return next((name for site, name in BOARDS.items() if host == site or host.endswith("." + site)),
                next((name for site, name in BOARDS.items() if re.search(rf"(^|\.){site.split('.')[0]}\.(com?\.)?[a-z]{{2}}$", host)), COMPANY))


def link_key(link: str) -> str:
    """Two links with the same key lead to the same job."""
    if not link:
        return ""
    at = urlsplit(link.lower())
    host = (at.hostname or "").removeprefix("www.") + (f":{at.port}" if at.port not in (None, 80, 443) else "")
    query = urlencode(sorted((k, v) for k, v in parse_qsl(at.query, keep_blank_values=True) if not _TRACKING.fullmatch(k)))
    page = at.fragment if at.fragment.startswith(("/", "!")) else ""        # some sites keep the job's number there
    return host + at.path.rstrip("/") + (f"?{query}" if query else "") + (f"#{page}" if page else "")


def _name(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


def same_place(a: str, b: str) -> bool:
    from .scoring.match import _place_key
    if _name(a) == _name(b):
        return True
    (city, state), (city2, state2) = _place_key(a), _place_key(b)
    return bool(city) and city == city2 and (state == state2 or not state or not state2)


def place_in(posting: str, requirements: dict | None) -> str:
    """The place of the job, when the posting names exactly one."""
    from .scoring.match import scan_hard_requirements
    places = scan_hard_requirements(posting, requirements).places if (posting or "").strip() else []
    return places[0][0][:MAX_PLACE] if len(places) == 1 else ""


def clean_day(text: str) -> str:
    """A follow-up date as YYYY-MM-DD, or ""; ValueError if it is no date."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        day = date.fromisoformat(text)
    except ValueError:
        day = date.min
    if not 2000 <= day.year <= 2100:
        raise ValueError("The follow-up date must be a date between 2000 and 2100.")
    return day.isoformat()


# ------------------------------------------------------------------ in the history file

class Applications:
    """The part of History that keeps the applications. con is its database."""

    def _entry(self, owner: int | str) -> tuple[str, int]:
        """A run (its number), a Letters entry ("L3") or a Just want file entry ("M3")."""
        return ("runs", owner) if isinstance(owner, int) else ("letters" if owner[0] == "L" else "made", int(owner[1:]))

    def _join(self, table: str, number: int, *, company: str, role: str, where: dict | None = None, posting: str = "", requirements=None,
              relative: int | None = None, built: str = "") -> None:
        """Put an entry into the row of its application, or into a new one. relative: the row of the entry it was made from.
        built: when its files were made; without files the row is not shown yet."""
        where = {"link": "", "source": "", "location": "", **(where or {})}
        where["location"] = where["location"] or place_in(posting, requirements)
        aid = self._row_for(company, role, where, relative)
        if aid is None:
            aid = self.con.execute("INSERT INTO applications (row_key, company, role, link, source, location) VALUES (?,?,?,?,?,?)",
                                   (uuid.uuid4().hex, company, role, where["link"], where["source"], where["location"])).lastrowid
        else:                                       # what the row did not have yet; a source is only changed by picking one
            for column in ("link", "location"):
                self.con.execute(f"UPDATE applications SET {column}=? WHERE id=? AND {column}=''", (where[column], aid))
            if where["source"]:
                self.con.execute("UPDATE applications SET source=? WHERE id=?", (where["source"], aid))
        self.con.execute(f"UPDATE {table} SET application_id=? WHERE id=?", (aid, number))
        self._name_it(aid)
        if built:
            self._built(aid, built)

    def _row_for(self, company: str, role: str, where: dict, relative: int | None) -> int | None:
        link, place = link_key(where["link"]), where["location"]

        def fit(a) -> int | None:
            """How well this row fits: 0 is best, None is not at all."""
            theirs, there = link_key(a["link"]), a["location"]
            if link and theirs and link != theirs or place and there and not same_place(place, there):
                return None
            return (link != theirs) * 2 + (bool(place) != bool(there))
        rows = self.con.execute("SELECT * FROM applications").fetchall()
        if relative is not None and any(a["id"] == relative and fit(a) is not None for a in rows):
            return relative
        if not _name(company) or not _name(role):
            return None
        near = [(f, a["id"]) for a in rows if (_name(a["company"]), _name(a["role"])) == (_name(company), _name(role)) and (f := fit(a)) is not None]
        best = [aid for f, aid in near if f == min(near)[0]]
        return best[0] if len(best) == 1 else None

    def _entries(self, aid: int | None = None) -> list[dict]:
        """The History entries of one application or of all, oldest first."""
        out = []
        for table in _TABLES:
            more = {"runs": "json_extract(plan, '$.added_skills') AS added", "letters": "NULL AS added",
                    "made": "COALESCE(json_extract(data, '$.added'), json_extract(data, '$.resume.missing')) AS added"}[table]
            out += [{**dict(r), "table": table} for r in self.con.execute(
                f"SELECT id, application_id, created_at, company, role, {more} FROM {table} WHERE application_id " + ("IS NOT NULL" if aid is None else "= ?"),
                () if aid is None else (aid,))]
        return sorted(out, key=lambda x: (x["created_at"], _TABLES.index(x["table"]), x["id"]))

    def _name_it(self, aid: int) -> None:
        """The company and the role of the newest entry that has them, for finding the row again."""
        entries = self._entries(aid)
        for column in ("company", "role"):
            if name := next((x[column] for x in reversed(entries) if _name(x[column])), ""):
                self.con.execute(f"UPDATE applications SET {column}=? WHERE id=?", (name, aid))

    def _built(self, aid: int | None, when: str) -> None:
        """Files were made. The first ones give the row its date and its follow-up date."""
        if aid is not None:
            try:
                follow = (datetime.fromisoformat(when).date() + timedelta(days=FOLLOW_UP_DAYS)).isoformat()
            except ValueError:                      # an entry with a damaged date must not stop the upgrade
                when, follow = datetime.now().isoformat(timespec="seconds"), ""
            self.con.execute("UPDATE applications SET built_at=?, follow_up=CASE WHEN follow_up='' AND follow_up_at=0 THEN ? ELSE follow_up END "
                             "WHERE id=? AND built_at=''", (when, follow, aid))

    def _drop_empty(self) -> None:
        self.con.execute("DELETE FROM applications WHERE id NOT IN (" + " UNION ".join(
            f"SELECT application_id FROM {t} WHERE application_id IS NOT NULL" for t in _TABLES) + ")")

    def _fill_applications(self) -> None:
        """Rows for the entries from before the Tracker, oldest first. Part of the upgrade."""
        entries = [("runs", r["id"], r["created_at"]) for r in self.con.execute("SELECT id, created_at FROM runs")]
        entries += [("letters", r["id"], r["created_at"]) for r in self.con.execute("SELECT id, created_at FROM letters")]
        entries += [("made", r["id"], r["created_at"]) for r in self.con.execute("SELECT id, created_at FROM made")]
        row_of = lambda table, number: (self.con.execute(f"SELECT application_id FROM {table} WHERE id=?", (number,)).fetchone() or [None])[0]     # noqa: E731
        for table, number, when in sorted(entries, key=lambda x: (x[2], x[0], x[1])):
            r = self.con.execute(f"SELECT * FROM {table} WHERE id=?", (number,)).fetchone()
            asked = {"company": r["company"] or "", "role": r["role"] or ""}
            if table == "made":
                built = when if self.con.execute("SELECT 1 FROM made_files WHERE made_id=?", (number,)).fetchone() else ""
                self._join(table, number, **asked, posting=(json.loads(r["form"]) or {}).get("posting") or "", built=built,
                           relative=row_of("made", r["earlier_id"]) if r["earlier_id"] else None)
                continue
            posting = self.con.execute("SELECT jd_raw FROM jobs WHERE id=?", (r["job_id"],)).fetchone()["jd_raw"]
            req = json.loads(r["requirements"]) if r["requirements"] else None
            column = "run_id" if table == "runs" else "letter_id"
            first = self.con.execute(f"SELECT MIN(m.created_at) FROM messages m JOIN message_files f ON f.message_id=m.id WHERE m.{column}=?", (number,)).fetchone()[0]
            if table == "runs":
                if self.con.execute("SELECT 1 FROM files WHERE run_id=?", (number,)).fetchone():
                    first = when
                relative = row_of("runs", r["parent_id"]) if r["parent_id"] else None
            else:
                relative = self._row_of_run(r["run_id"], r["job_id"])
            self._join(table, number, **asked, posting=posting, requirements=req, relative=relative, built=first or "")

    def _row_of_run(self, rid: int | None, job: int) -> int | None:
        """The row of the run a letter takes its lines from, if both are for the same posting."""
        row = self.con.execute("SELECT application_id FROM runs WHERE id=? AND job_id=?", (rid, job)).fetchone() if rid else None
        return row["application_id"] if row else None

    # -------------------------------------------------------------- what the pages and the Excel file show
    def applications(self, aid: int | None = None) -> list[dict]:
        """Newest first. aid: only this one, also when nothing was built for it yet."""
        entries: dict[int, list[dict]] = {}
        for x in self._entries(aid):
            entries.setdefault(x["application_id"], []).append(x)
        files: dict[int, dict[str, tuple[tuple, list[dict]]]] = {}            # application -> resume or letter -> (when, its files)

        def add(application: int, what: str, when: tuple, kind: str, path: str, url: str) -> None:
            mine = files.setdefault(application, {})
            if what not in mine or when > mine[what][0]:
                mine[what] = (when, [])
            if when == mine[what][0]:
                mine[what][1].append({"kind": kind, "name": PureWindowsPath(path).name, "url": url})
        only = "" if aid is None else f" AND x.application_id={int(aid)}"
        for r in self.con.execute(f"SELECT x.id, x.application_id AS a, x.created_at, f.kind, f.path FROM runs x JOIN files f ON f.run_id=x.id "
                                  f"WHERE x.application_id IS NOT NULL{only} ORDER BY f.id"):
            add(r["a"], "resume", (r["created_at"], 0, r["id"]), r["kind"], r["path"], f"/runs/{r['id']}/files/{r['kind']}")
        for r in self.con.execute(f"SELECT x.id, x.application_id AS a, x.created_at, f.kind, f.path FROM made x JOIN made_files f ON f.made_id=x.id "
                                  f"WHERE x.application_id IS NOT NULL{only} ORDER BY f.id"):
            what, _, kind = r["kind"].partition("_")
            add(r["a"], what, (r["created_at"], 1, r["id"]), kind, r["path"], f"/paste/files/{r['id']}/files/{r['kind']}")
        for table, column, at in (("runs", "run_id", "/runs"), ("letters", "letter_id", "/letters")):
            for r in self.con.execute(f"SELECT x.id, x.application_id AS a, m.id AS mid, MAX(m.created_at, COALESCE(m.edited_at, '')) AS at, f.kind, f.path "
                                      f"FROM {table} x JOIN messages m ON m.{column}=x.id JOIN message_files f ON f.message_id=m.id "
                                      f"WHERE x.application_id IS NOT NULL{only} ORDER BY f.id"):
                add(r["a"], "letter", (r["at"], 0, r["mid"]), r["kind"], r["path"], f"{at}/{r['id']}/messages/{r['mid']}/files/{r['kind']}")
        asked: dict[tuple[str, int], int] = {}      # the answers of each entry; a question without one is not counted
        for table, column in (("runs", "run_id"), ("letters", "letter_id"), ("made", "made_id")):
            asked |= {(table, r["n"]): r["many"] for r in self.con.execute(
                f"SELECT {column} AS n, COUNT(*) AS many FROM questions WHERE {column} IS NOT NULL AND TRIM(answer, ' ' || char(9, 10))<>'' GROUP BY {column}")}
        page = lambda x: {"runs": "/runs/{}", "made": "/paste/files/{}", "letters": "/letters/{}/messages"}[x["table"]].format(x["id"])      # noqa: E731
        out, today = [], date.today().isoformat()
        for a in self.con.execute("SELECT * FROM applications WHERE " + ("built_at<>'' ORDER BY built_at DESC, id DESC" if aid is None else "id=?"),
                                  () if aid is None else (aid,)):
            mine, got = entries.get(a["id"], []), files.get(a["id"], {})
            skills: list[str] = []
            for x in reversed(mine):                # of the newest resume: a letter adds no skill
                has = got.get("resume", ("", []))[1]
                if x["table"] != "letters" and has and re.match(rf"/{'runs' if x['table'] == 'runs' else 'paste/files'}/{x['id']}/", has[0]["url"]):
                    added = json.loads(x["added"]) if x["added"] else []
                    skills = names({"added_skills": added}) if x["table"] == "runs" else added
                    break
            last = mine[-1] if mine else None
            url = "/" if last is None else page(last)
            answered = next((x for x in reversed(mine) if (x["table"], x["id"]) in asked), None)          # the newest entry that has some, like the files
            out.append({"id": a["id"], "key": a["row_key"], "date": a["built_at"][:10], "company": a["company"] or "", "role": a["role"] or "",
                        "location": a["location"], "link": a["link"], "picked": a["source"], "source": a["source"] or source_of(a["link"]),
                        "resume": got.get("resume", ("", []))[1], "letter": got.get("letter", ("", []))[1], "skills": skills,
                        "answers": asked[answered["table"], answered["id"]] if answered else 0, "answers_url": page(answered) + "#questions" if answered else "",
                        "follow_up": a["follow_up"], "follow_up_at": a["follow_up_at"], "notes": a["notes"], "notes_at": a["notes_at"],
                        "due": bool(a["follow_up"]) and a["follow_up"] <= today, "url": url})
        return out

    def application(self, aid: int) -> dict:
        found = self.applications(aid)
        if not found:
            raise LookupError("There is no such application in the Tracker.")
        return found[0]

    def application_of(self, owner: int | str) -> dict | None:
        """The row of a History entry, also when nothing was built for it yet."""
        table, number = self._entry(owner)
        row = self.con.execute(f"SELECT application_id FROM {table} WHERE id=?", (number,)).fetchone()
        return self.application(row["application_id"]) if row and row["application_id"] else None

    def shared_with(self, owner: int | str) -> int:
        """How many other History entries are in the row of this one."""
        a = self.application_of(owner)
        return len(self._entries(a["id"])) - 1 if a else 0

    def set_where(self, aid: int, where: dict) -> None:
        """The link, the picked source and the location, from the form on an entry's page."""
        self.application(aid)
        w = clean_where(where)
        with self.con:
            self.con.execute("UPDATE applications SET link=?, source=?, location=? WHERE id=?", (w["link"], w["source"], w["location"], aid))

    def edit_application(self, aid: int, follow_up: str | None = None, notes: str | None = None, at: float | None = None) -> None:
        """Your follow-up date and notes. None leaves one as it is. at: when it was typed, for an edit made in Excel."""
        self.application(aid)
        new = {}
        if follow_up is not None:
            new["follow_up"] = clean_day(follow_up)
        if notes is not None:
            new["notes"] = clean_notes(notes)
        with self.con:
            for column, value in new.items():
                self.con.execute(f"UPDATE applications SET {column}=?, {column}_at=? WHERE id=? AND {column}<>?", (value, at or time.time(), aid, value))


def clean_notes(text: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if has_key(text):
        raise ValueError(KEY_TYPED)
    if len(text) > MAX_NOTES:
        raise ValueError(f"Notes can have at most {MAX_NOTES:,} characters.")
    return text
