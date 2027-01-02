"""Run history and master versions (v2 plan, Section 7), plus application tracking.

One SQLite file (config history_file, default history/history.db, git-ignored) keeps:

- masters: every master version, once per content hash (a hand edit is a new version);
- jobs: each posting once (raw and cleaned JD, by hash of the raw text);
- runs: what each tailor run used and produced (master version, job, requirements, skills
  review and approved skills, final content, all scores, report, diff, providers, a config
  snapshot, the tool's git commit and the prompt version), its status and exit code;
- files: a copy of each run's .docx and .pdf with its path and sha256, so a later run with
  the same file name never changes an old run;
- run_status: a dated log of application status changes per run;
- letters: a posting and the resume lines used for it on the Letters tab, without a run;
- messages and message_files: the cover letters and messages written from a run or a letters
  entry (never both), with what you filled in, the sources of each sentence, the day you sent
  them, and a letter's files;
- chats: a text block that was copied for an AI chat, what it was made from, and the answer
  you pasted, so you can paste days later;
- letter_boxes: what you filled in for a run under "Bring your own cover letter";
- applications and tracker: the rows of the Tracker with your follow-up dates and notes (applications.py), and what was
  last written to its Excel file (tracker.py).

A run reopens exactly as it was: nothing is recomputed. The file holds your resume and job
postings; it stays on this machine and is never sent anywhere."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import sqlite3
import subprocess
from collections import Counter
from datetime import date, datetime
from pathlib import Path, PureWindowsPath

from .added_skills import names
from .applications import Applications
from .privacy import KEY_TYPED, has_key, hide_keys
from .progress import say

SCHEMA_VERSION = 1
STATUSES = ("applied", "interview", "rejected", "offer", "withdrawn")
MAX_TAG = 60
CONVERTED = "converted"

SCHEMA = """
CREATE TABLE masters (
    id INTEGER PRIMARY KEY, saved_at TEXT NOT NULL, source_file TEXT, source_hash TEXT,
    content_hash TEXT NOT NULL UNIQUE, content TEXT NOT NULL, note TEXT DEFAULT '');
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY, saved_at TEXT NOT NULL, company TEXT, role TEXT,
    jd_raw TEXT NOT NULL, jd_clean TEXT, jd_hash TEXT NOT NULL UNIQUE);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL,
    master_id INTEGER NOT NULL REFERENCES masters(id), job_id INTEGER NOT NULL REFERENCES jobs(id),
    parent_id INTEGER REFERENCES runs(id), company TEXT, role TEXT, tag TEXT DEFAULT '',
    status TEXT NOT NULL, exit_code INTEGER,
    requirements TEXT, review TEXT, approved TEXT, plan TEXT, scores TEXT, report TEXT, diff TEXT,
    providers TEXT, config TEXT, git_commit TEXT, prompt_version TEXT);
CREATE TABLE files (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), kind TEXT NOT NULL,
    path TEXT NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE run_status (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), status TEXT NOT NULL,
    date TEXT NOT NULL, note TEXT DEFAULT '', recorded_at TEXT NOT NULL);
CREATE INDEX runs_job ON runs(job_id);
CREATE INDEX status_run ON run_status(run_id);
"""
# Later schema changes go here as (version, SQL), applied in order.
MIGRATIONS: list[tuple[int, str]] = [(2, """
CREATE TABLE messages (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), created_at TEXT NOT NULL,
    edited_at TEXT DEFAULT '', kind TEXT NOT NULL, recipient TEXT DEFAULT '', status TEXT NOT NULL,
    sent_on TEXT DEFAULT '', earlier_id INTEGER REFERENCES messages(id),
    inputs TEXT NOT NULL, draft TEXT NOT NULL, report TEXT NOT NULL);
CREATE TABLE message_files (
    id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES messages(id), kind TEXT NOT NULL,
    path TEXT NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL);
CREATE INDEX message_run ON messages(run_id);
CREATE INDEX message_file ON message_files(message_id);
"""), (3, """
ALTER TABLE messages ADD COLUMN recheck TEXT DEFAULT '';
ALTER TABLE messages ADD COLUMN recheck_status TEXT DEFAULT '';
ALTER TABLE messages ADD COLUMN rechecked_at TEXT DEFAULT ''
"""), (4, """
CREATE TABLE letters (
    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, job_id INTEGER NOT NULL REFERENCES jobs(id),
    master_id INTEGER NOT NULL REFERENCES masters(id), run_id INTEGER REFERENCES runs(id),
    source TEXT NOT NULL, file_name TEXT DEFAULT '', company TEXT, role TEXT,
    requirements TEXT, plan TEXT NOT NULL, providers TEXT);
CREATE TABLE messages_4 (
    id INTEGER PRIMARY KEY, run_id INTEGER REFERENCES runs(id), letter_id INTEGER REFERENCES letters(id),
    created_at TEXT NOT NULL, edited_at TEXT DEFAULT '', kind TEXT NOT NULL, recipient TEXT DEFAULT '', status TEXT NOT NULL,
    sent_on TEXT DEFAULT '', earlier_id INTEGER REFERENCES messages(id),
    inputs TEXT NOT NULL, draft TEXT NOT NULL, report TEXT NOT NULL,
    recheck TEXT DEFAULT '', recheck_status TEXT DEFAULT '', rechecked_at TEXT DEFAULT '',
    CHECK ((run_id IS NULL) <> (letter_id IS NULL)));
INSERT INTO messages_4 (id, run_id, created_at, edited_at, kind, recipient, status, sent_on, earlier_id, inputs, draft, report,
    recheck, recheck_status, rechecked_at) SELECT id, run_id, created_at, edited_at, kind, recipient, status, sent_on, earlier_id,
    inputs, draft, report, recheck, recheck_status, rechecked_at FROM messages;
DROP TABLE messages;
ALTER TABLE messages_4 RENAME TO messages;
CREATE INDEX message_run ON messages(run_id);
CREATE INDEX message_letter ON messages(letter_id);
CREATE INDEX letter_job ON letters(job_id)
"""), (5, """
CREATE TABLE chats (
    id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, answered_at TEXT DEFAULT '',
    master_id INTEGER NOT NULL REFERENCES masters(id), letter_id INTEGER REFERENCES letters(id), run_id INTEGER REFERENCES runs(id),
    message_id INTEGER REFERENCES messages(id), company TEXT, role TEXT, data TEXT NOT NULL, block TEXT NOT NULL, answer TEXT DEFAULT '')
"""), (6, """
CREATE TABLE letter_boxes (run_id INTEGER PRIMARY KEY REFERENCES runs(id), saved_at TEXT NOT NULL, boxes TEXT NOT NULL)
"""), (7, """
CREATE TABLE made (
    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, master_id INTEGER NOT NULL REFERENCES masters(id),
    earlier_id INTEGER REFERENCES made(id) ON DELETE SET NULL, company TEXT, role TEXT, form TEXT NOT NULL, data TEXT NOT NULL, checked TEXT DEFAULT '');
CREATE TABLE made_files (
    id INTEGER PRIMARY KEY, made_id INTEGER NOT NULL REFERENCES made(id) ON DELETE CASCADE, kind TEXT NOT NULL,
    path TEXT NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL);
CREATE INDEX made_file ON made_files(made_id)
"""), (8, """
CREATE TABLE learning (id INTEGER PRIMARY KEY, saved_at TEXT NOT NULL, term TEXT NOT NULL);
CREATE TABLE learning_postings (learning_id INTEGER NOT NULL REFERENCES learning(id) ON DELETE CASCADE, posting TEXT NOT NULL, PRIMARY KEY (learning_id, posting))
"""), (9, """
CREATE TABLE applications (
    id INTEGER PRIMARY KEY, row_key TEXT NOT NULL UNIQUE, built_at TEXT NOT NULL DEFAULT '', company TEXT, role TEXT,
    link TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
    follow_up TEXT NOT NULL DEFAULT '', follow_up_at REAL NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '', notes_at REAL NOT NULL DEFAULT 0);
CREATE TABLE tracker (
    id INTEGER PRIMARY KEY CHECK (id = 1), seen TEXT NOT NULL DEFAULT '', written TEXT NOT NULL DEFAULT '{}',
    pending INTEGER NOT NULL DEFAULT 0, notices TEXT NOT NULL DEFAULT '[]');
INSERT INTO tracker (id) VALUES (1);
ALTER TABLE runs ADD COLUMN application_id INTEGER REFERENCES applications(id);
ALTER TABLE letters ADD COLUMN application_id INTEGER REFERENCES applications(id);
ALTER TABLE made ADD COLUMN application_id INTEGER REFERENCES applications(id)
"""), (10, """
CREATE TABLE questions (
    id INTEGER PRIMARY KEY, run_id INTEGER REFERENCES runs(id) ON DELETE CASCADE, letter_id INTEGER REFERENCES letters(id) ON DELETE CASCADE,
    made_id INTEGER REFERENCES made(id) ON DELETE CASCADE, saved_at TEXT NOT NULL, question TEXT NOT NULL, unit TEXT NOT NULL DEFAULT '',
    most INTEGER NOT NULL DEFAULT 0, answer TEXT NOT NULL DEFAULT '', private INTEGER NOT NULL DEFAULT 0,
    CHECK ((run_id IS NOT NULL) + (letter_id IS NOT NULL) + (made_id IS NOT NULL) = 1))
""")]
SOURCES = ("run", "master", "upload")       # where a letters entry has its lines from
PASTED = "pasted"                           # a letter you wrote elsewhere: no posting, and exactly one letter

# The parts of config.yaml that shape a run's output (never keys or secrets).
CONFIG_KEYS = ("summary", "experience_bullets", "projects", "skills", "edit_policy", "truth", "jd_match",
               "scoring", "match", "improve", "max_pages", "pdf_engine", "project_display_names",
               "project_labels", "roles")


def _alike(a: str, b: str, same=None) -> bool:
    """The same skill, also under another name of it."""
    names_of = lambda t: {n.casefold() for n in (same(t) if same else [t])} | {t.casefold()}           # noqa: E731
    return bool(names_of(a) & names_of(b))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _default(o):
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return dataclasses.asdict(o)
    if isinstance(o, (set, tuple)):
        return list(o)
    if isinstance(o, Path):
        return str(o)
    if hasattr(o, "__dict__"):
        return {k: v for k, v in vars(o).items() if not k.startswith("_")}
    return str(o)


def to_json(obj) -> str:
    """JSON for anything a run holds: dataclasses (Selection) and other objects as plain data."""
    return json.dumps(obj, default=_default, ensure_ascii=False, sort_keys=True)


def _load(text):
    return json.loads(text) if text else None


def content_hash(master: dict) -> str:
    return hashlib.sha256(to_json(master).encode("utf-8")).hexdigest()


def config_snapshot(cfg: dict) -> dict:
    snap = {k: cfg.get(k) for k in CONFIG_KEYS if k in cfg}
    snap["providers"] = {n: {"model": p.get("model"), "base_url": p.get("base_url")}
                         for n, p in (cfg.get("providers") or {}).items()}
    return snap


def git_commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10,
                           cwd=Path(__file__).resolve().parent)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _back_up(path: Path, version: int) -> Path:
    """A copy of the history as it is, before its tables change. It is never removed here."""
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    copy = folder / f"history_{datetime.now():%Y%m%d_%H%M%S}_version{version}.db"
    old, new = sqlite3.connect(str(path)), sqlite3.connect(str(copy))
    try:
        old.backup(new)
    finally:
        new.close()
        old.close()
    return copy


def _result(draft) -> str:
    """What a letter or message is saved as. A letter you pasted was not checked, so it is neither of the first two."""
    return CONVERTED if draft.pasted else "verified" if draft.verified else "unverified"


def _day(text: str) -> str:
    """A date as it was typed, checked."""
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"Date {hide_keys(text)!r} must be written as YYYY-MM-DD.") from None
    return text


class History(Applications):
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(self.path))
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys = ON")
        if self._version() < max([SCHEMA_VERSION, *(v for v, _ in MIGRATIONS)]):
            try:
                self._upgrade()
            except BaseException:
                self.con.close()
                raise

    def _version(self) -> int:
        return self.con.execute("PRAGMA user_version").fetchone()[0]

    def _upgrade(self) -> None:
        """Create or migrate the tables. One connection at a time: others wait, then find it done."""
        self.con.execute("PRAGMA foreign_keys = OFF")       # a table that others point to may be rebuilt; checked at the end
        self.con.execute("BEGIN IMMEDIATE")
        with self.con:                      # commits, or undoes everything on an error
            version = self._version()       # read again: another connection may have just finished
            if 0 < version < max(v for v, _ in MIGRATIONS):
                copy = _back_up(self.path, version)
                say(f"History: a new version of the file is made. The old one is kept as {copy}.")
            for v, sql in [(1, SCHEMA), *MIGRATIONS]:
                if v > version:
                    for statement in filter(str.strip, sql.split(";")):
                        self.con.execute(statement)     # not executescript, which would commit first
                    version = v
                    if v == 9:
                        self._fill_applications()       # the Tracker starts with the entries you have
            if self.con.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("The history file has rows that point to nothing, so it was left as it was.")
            self.con.execute(f"PRAGMA user_version = {max(version, SCHEMA_VERSION)}")
        self.con.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self.con.close()

    # -------------------------------------------------------------- masters
    def find_master(self, master: dict) -> int | None:
        """The newest version with this content. A version that repeats an older one has a number after
        its hash, because the hashes in this table differ from each other."""
        h = content_hash(master)
        return self.con.execute("SELECT MAX(id) AS id FROM masters WHERE content_hash=? OR content_hash LIKE ?",
                                (h, h + "#%")).fetchone()["id"]

    def save_master(self, master: dict, source_file: str = "", note: str = "", again: bool = False) -> tuple[int, bool]:
        """(version id, True when a version was added). again: a save, so it becomes the latest version
        even when an older one holds the same."""
        h, latest = content_hash(master), self.latest_master_id()
        known = self.find_master(master)
        if known is not None and (known == latest or not again):
            return known, False
        if known is not None:
            h += f"#{latest + 1}"
        cur = self.con.execute(
            "INSERT INTO masters (saved_at, source_file, source_hash, content_hash, content, note) VALUES (?,?,?,?,?,?)",
            (_now(), str(source_file), master.get("source_hash", ""), h, to_json(master), note))
        self.con.commit()
        return cur.lastrowid, True

    def master(self, mid: int) -> dict:
        row = self.con.execute("SELECT * FROM masters WHERE id=?", (mid,)).fetchone()
        if not row:
            raise LookupError(f"No master version {mid}.")
        return {**dict(row), "content": json.loads(row["content"])}

    def masters(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT m.id, m.saved_at, m.source_file, m.note, m.content, "
            "(SELECT COUNT(*) FROM runs r WHERE r.master_id = m.id) AS runs FROM masters m ORDER BY m.id").fetchall()
        out = []
        for r in rows:
            c = json.loads(r["content"])
            n = sum(len(e.get("bullets", [])) for e in c.get("experience", []) + c.get("projects", []))
            out.append({"id": r["id"], "saved_at": r["saved_at"], "source_file": r["source_file"], "note": r["note"],
                        "bullets": n, "runs": r["runs"]})
        return out

    def latest_master_id(self) -> int | None:
        row = self.con.execute("SELECT MAX(id) AS id FROM masters").fetchone()
        return row["id"]

    def resolve_master(self, spec: str) -> int:
        """A version number, "latest", or "run:N" (the version run N used)."""
        spec = str(spec).strip().lower()
        if spec == "latest":
            mid = self.latest_master_id()
            if mid is None:
                raise LookupError("No master versions saved yet.")
            return mid
        m = re.fullmatch(r"run:(\d+)", spec)
        if m:
            return self.run(int(m.group(1)))["master_id"]
        if spec.isdigit():
            return self.master(int(spec))["id"]
        raise LookupError(f"Not a master version: {spec!r} (use a number, latest or run:N).")

    # -------------------------------------------------------------- runs
    def _job(self, raw: str, clean: str, company: str, role: str) -> int:
        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        row = self.con.execute("SELECT id FROM jobs WHERE jd_hash=?", (h,)).fetchone()
        if row:
            return row["id"]
        return self.con.execute("INSERT INTO jobs (saved_at, company, role, jd_raw, jd_clean, jd_hash) VALUES (?,?,?,?,?,?)",
                                (_now(), company, role, raw, clean, h)).lastrowid

    def record_run(self, *, master: dict, master_source: str = "", jd_raw: str, jd_clean: str = "", company: str = "",
                   role: str = "", requirements=None, review=None, approved=None, plan=None, scores=None,
                   report: str = "", diff: str = "", providers=None, config=None, tag: str = "",
                   status: str = "verified", exit_code: int | None = None, files: dict | None = None,
                   parent: int | None = None, where: dict | None = None) -> int:
        """where: the link, the source and the location of the job, for the Tracker."""
        from .rules import PROMPT_VERSION
        mid, new = self.save_master(master, master_source, "edited by hand" if master.get("edited_by_hand") else "")
        jid = self._job(jd_raw, jd_clean, company, role)
        if parent is not None and not self.exists(parent):
            parent = None                       # deleted while this one was made
        cur = self.con.execute(
            "INSERT INTO runs (created_at, master_id, job_id, parent_id, company, role, tag, status, exit_code, "
            "requirements, review, approved, plan, scores, report, diff, providers, config, git_commit, prompt_version) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (_now(), mid, jid, parent, company, role, tag, status, exit_code, to_json(requirements), to_json(review), to_json(approved),
             to_json(plan), to_json(scores), report, diff, to_json(providers), to_json(config), git_commit(),
             PROMPT_VERSION))
        rid = cur.lastrowid
        for kind, path in (files or {}).items():
            data = Path(path).read_bytes()
            self.con.execute("INSERT INTO files (run_id, kind, path, sha256, data) VALUES (?,?,?,?,?)",
                             (rid, kind, str(path), hashlib.sha256(data).hexdigest(), data))
        row = self.con.execute("SELECT created_at, (SELECT application_id FROM runs p WHERE p.id=r.parent_id) AS relative FROM runs r WHERE id=?", (rid,)).fetchone()
        self._join("runs", rid, company=company, role=role, where=where, posting=jd_raw, requirements=requirements, relative=row["relative"],
                   built=row["created_at"] if files else "")
        self.con.commit()
        return rid

    def last_run_of(self, posting: str) -> int | None:
        """The newest run of this posting, whatever its line breaks."""
        from .reading import same_text
        for r in self.con.execute("SELECT r.id, j.jd_raw FROM runs r JOIN jobs j ON j.id = r.job_id ORDER BY r.id DESC"):
            if same_text(r["jd_raw"]) == same_text(posting):
                return r["id"]
        return None

    def exists(self, rid: int) -> bool:
        return self.con.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone() is not None

    def run(self, rid: int) -> dict:
        row = self.con.execute(
            "SELECT r.*, j.jd_raw, j.jd_clean FROM runs r JOIN jobs j ON j.id = r.job_id "
            "WHERE r.id=?", (rid,)).fetchone()
        if not row:
            raise LookupError(f"No run {rid}.")
        out = dict(row)
        for k in ("requirements", "review", "approved", "plan", "scores", "providers", "config"):
            out[k] = _load(out[k])
        out["files"] = [dict(f) for f in self.con.execute(
            "SELECT kind, path, sha256, data FROM files WHERE run_id=? ORDER BY id", (rid,))]
        out["status_log"] = self.status_log(rid)
        out["added"] = names(out["plan"])
        return out

    def runs(self, company: str | None = None, status: str | None = None, limit: int | None = 20) -> list[dict]:
        rows = self.con.execute(
            "SELECT id, created_at, master_id, parent_id, tag, status, scores, company, role, providers, json_extract(plan, '$.added_skills') AS added "
            "FROM runs ORDER BY id DESC").fetchall()
        from .external import made_in_chat
        written: dict[int, list[dict]] = {}
        for m in self.con.execute("SELECT run_id, id, kind, recipient, COALESCE(NULLIF(recheck_status, ''), status) AS status, "
                                  "sent_on FROM messages WHERE run_id IS NOT NULL ORDER BY id"):
            written.setdefault(m["run_id"], []).append({k: m[k] for k in m.keys() if k != "run_id"})
        out = []
        for r in rows:
            if company and company.lower() not in (r["company"] or "").lower():
                continue
            log = self.status_log(r["id"])
            app = log[-1]["status"] if log else ""
            if status and app != status:
                continue
            s = _load(r["scores"]) or {}
            a, b, c = s.get("layer_a") or {}, s.get("layer_b") or {}, s.get("layer_c") or {}
            out.append({"id": r["id"], "created_at": r["created_at"], "company": r["company"], "role": r["role"],
                        "master_id": r["master_id"], "parent_id": r["parent_id"], "tag": r["tag"],
                        "run_status": r["status"], "layer_a": a.get("score"), "layer_b": b.get("score"),
                        "old_scoring": bool(a or b) and not (a.get("version") or b.get("version")), "cant_meet": b.get("cant_meet") or [],
                        "chat": made_in_chat(_load(r["providers"])), "terms": b.get("terms") or [], "verdict": b.get("verdict", ""), "layer_c": c.get("overall"), "app_status": app,
                        "messages": written.get(r["id"], []), "added": names({"added_skills": _load(r["added"]) if r["added"] else []})})
            if limit and len(out) >= limit:
                break
        return out

    def export_files(self, rid: int) -> list[tuple[str, bytes]]:
        """(name, content) of a run as it was: report.md, diff.md, scores.json, master.json, requirements.json, the
        raw and cleaned JD, the .docx and .pdf under their original names, and the messages in a folder."""
        r = self.run(rid)
        out: list[tuple[str, bytes]] = []

        def add(name, data):
            out.append((name, data if isinstance(data, bytes) else data.encode("utf-8")))

        def data(x):
            return json.dumps(x, indent=2, ensure_ascii=False)

        add("report.md", r["report"] or "")
        add("diff.md", r["diff"] or "")
        add("scores.json", data(r["scores"]))
        add("master.json", data(self.master(r["master_id"])["content"]))
        add("requirements.json", data(r["requirements"]))
        add("jd_raw.txt", r["jd_raw"] or "")
        add("jd_clean.txt", r["jd_clean"] or "")
        for f in r["files"]:
            add(PureWindowsPath(f["path"]).name, f["data"])
        if asked := self.questions(rid):
            from .answers import exported
            add("application_questions.txt", exported(asked))
        for m in self.messages(rid):
            name, d = f"messages/{m['id']}_{m['kind']}", m["draft"]
            add(f"{name}.txt", (f"Subject: {d.subject}\n\n" if d.subject else "") + d.text + "\n")
            add(f"{name}_report.md", m["report"])
            if m["original"]:
                add(f"{name}_original_report.md", m["original"]["report"])
            for f in m["files"]:
                add(f"messages/{m['id']}_{PureWindowsPath(f['path']).name}", f["data"])
        return out

    def export(self, rid: int, folder: str | Path) -> list[Path]:
        """Write export_files() into a folder."""
        out = []
        for name, data in self.export_files(rid):
            p = Path(folder) / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            out.append(p)
        return out

    # -------------------------------------------------------------- the Letters tab
    def _jobs_like(self, posting: str) -> list[int]:
        """The saved postings with this text, whatever their line breaks."""
        from .reading import same_text
        same = same_text(posting)
        return [r["id"] for r in self.con.execute("SELECT id, jd_raw FROM jobs ORDER BY id") if same_text(r["jd_raw"]) == same]

    def save_letter(self, *, master: dict, jd_raw: str, source: str, plan: dict, jd_clean: str = "", company: str = "", role: str = "",
                    requirements=None, providers=None, run: int | None = None, file_name: str = "", where: dict | None = None) -> str:
        """The entry for this posting and resume source, as "L3". The same one is used again, unless its link or place is another one."""
        if source not in SOURCES:
            raise ValueError(f"The source must be one of: {', '.join(SOURCES)}.")
        if run is not None:
            mid = self.run(run)["master_id"]            # that run's version, not today's
        else:
            mid = self.save_master(master, "", "edited by hand" if master.get("edited_by_hand") else "")[0]
        with self.con:
            jid = (self._jobs_like(jd_raw) or [None])[0] or self._job(jd_raw, jd_clean, company, role)
            values = (jid, mid, run, source, file_name, company, role, to_json(requirements), to_json(plan))
            row = self.con.execute("SELECT id, application_id FROM letters WHERE job_id=? AND master_id=? AND run_id IS ? AND source=? AND file_name=? AND "
                                   "company=? AND role=? AND requirements IS ? AND plan=?", values).fetchone()
            relative = row["application_id"] if row else self._row_of_run(run, jid)
            asked = {"link": "", "source": "", "location": "", **(where or {})}
            if row and self._row_for("", "", asked, relative) is None:
                row = None
            lid = row["id"] if row else self.con.execute(
                "INSERT INTO letters (job_id, master_id, run_id, source, file_name, company, role, requirements, plan, created_at, providers) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*values, _now(), to_json(providers))).lastrowid
            self._join("letters", lid, company=company, role=role, where=where, posting=jd_raw, requirements=requirements, relative=relative)
        return f"L{lid}"

    def letter_boxes(self, rid: int) -> dict:
        """What was filled in for this run's own cover letter (own_letter.py)."""
        row = self.con.execute("SELECT boxes FROM letter_boxes WHERE run_id=?", (rid,)).fetchone()
        return json.loads(row["boxes"]) if row else {}

    def save_letter_boxes(self, rid: int, boxes: dict) -> None:
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO letter_boxes (run_id, saved_at, boxes) VALUES (?,?,?)", (rid, _now(), to_json(boxes)))

    def save_pasted(self, rid: int | str | None, inputs, draft, files: dict, *, master: dict | None = None, plan: dict | None = None, mid: int | None = None, where: dict | None = None):
        """A letter you pasted: (its run or Letters entry, its number). Without a run it gets an entry of its own, with an empty posting.
        master and plan: for a new entry, whose plan is only the header. mid: the letter was changed and made again."""
        p = draft.pasted
        if mid is not None:
            self.update_message(rid, mid, draft, files, inputs)
            if isinstance(rid, str):
                with self.con:
                    self.con.execute("UPDATE letters SET company=?, role=? WHERE id=?", (p["company"], p["role"], int(rid[1:])))
                    if a := self.application_of(rid):
                        self._name_it(a["id"])
            return rid, mid
        if rid is not None:
            return rid, self.save_message(rid, inputs, draft, files)
        version = self.save_master(master, "", "edited by hand" if master.get("edited_by_hand") else "")[0]
        with self.con:                              # both or neither
            lid = self.con.execute("INSERT INTO letters (created_at, job_id, master_id, source, company, role, plan) VALUES (?,?,?,?,?,?,?)",
                                   (_now(), self._job("", "", "", ""), version, PASTED, p["company"], p["role"], to_json(plan))).lastrowid
            self._join("letters", lid, company=p["company"], role=p["role"], where=where)
            mid = self.save_message(f"L{lid}", inputs, draft, files)
        return f"L{lid}", mid

    def letter(self, owner: str) -> dict:
        """An entry in the shape of a run, so messages are written, checked and shown by the same code."""
        row = self.con.execute("SELECT l.*, j.jd_raw, j.jd_clean FROM letters l JOIN jobs j ON j.id = l.job_id WHERE l.id=?",
                               (int(owner[1:]),)).fetchone()
        if not row:
            raise LookupError("There is no such Letters entry.")
        out = dict(row)
        for k in ("requirements", "plan", "providers"):
            out[k] = _load(out[k])
        files = [dict(f) for f in self.con.execute("SELECT kind, path, sha256, data FROM files WHERE run_id=? ORDER BY id", (out["run_id"],))]
        return {**out, "id": owner, "status": "verified", "files": files, "source_name": self._source_name(out)}

    @staticmethod
    def _source_name(x: dict) -> str:
        if x["source"] == PASTED:
            return "text you pasted"
        if x["source"] == "run":
            return f"run {x['run_id']}" if x["run_id"] else "a run that was deleted"
        return f"your master, version {x['master_id']}" if x["source"] == "master" else f"the lines of {x['file_name']} that are in your master"

    def letters(self, company: str | None = None, posting: str | None = None) -> list[dict]:
        """Newest first, each with its messages."""
        jobs = None if posting is None else set(self._jobs_like(posting))
        written: dict[int, list[dict]] = {}
        for m in self.con.execute("SELECT letter_id, id, kind, recipient, COALESCE(NULLIF(recheck_status, ''), status) AS status, "
                                  "sent_on FROM messages WHERE letter_id IS NOT NULL ORDER BY id"):
            written.setdefault(m["letter_id"], []).append({k: m[k] for k in m.keys() if k != "letter_id"})
        out = []
        for r in self.con.execute("SELECT id, created_at, job_id, master_id, run_id, source, file_name, company, role FROM letters ORDER BY id DESC"):
            if company and company.lower() not in (r["company"] or "").lower() or jobs is not None and r["job_id"] not in jobs:
                continue
            out.append({**dict(r), "number": r["id"], "source_name": self._source_name(dict(r)), "messages": written.get(r["id"], [])})
        return out

    def runs_of(self, posting: str) -> list[dict]:
        """The runs of this posting, newest first."""
        jobs = self._jobs_like(posting)
        return [dict(r) for r in self.con.execute(
            f"SELECT id, created_at, company, role, status FROM runs WHERE job_id IN ({','.join('?' * len(jobs))}) ORDER BY id DESC", jobs)]

    def delete_letter(self, owner: str) -> None:
        """The entry with its messages, and its posting if nothing else uses it."""
        r = self.letter(owner)
        lid = int(owner[1:])
        with self.con:
            self.con.execute("DELETE FROM chats WHERE letter_id=?", (lid,))
            self._delete_messages("letter_id", lid)
            self.con.execute("DELETE FROM letters WHERE id=?", (lid,))
            self._drop_empty()
            self.con.execute("DELETE FROM jobs WHERE id=? AND id NOT IN (SELECT job_id FROM runs) AND id NOT IN (SELECT job_id FROM letters)",
                             (r["job_id"],))
        self.con.execute("VACUUM")

    def _delete_messages(self, column: str, number: int) -> None:
        self.con.execute(f"UPDATE chats SET message_id=NULL WHERE message_id IN (SELECT id FROM messages WHERE {column}=?)", (number,))
        self.con.execute(f"UPDATE messages SET earlier_id=NULL WHERE {column}=?", (number,))
        self.con.execute(f"DELETE FROM message_files WHERE message_id IN (SELECT id FROM messages WHERE {column}=?)", (number,))
        self.con.execute(f"DELETE FROM messages WHERE {column}=?", (number,))

    # -------------------------------------------------------------- cover letters and messages
    # Their owner is a run (its number) or a Letters entry ("L3").
    @staticmethod
    def _owner(owner: int | str) -> tuple[str, int]:
        return ("letter_id", int(owner[1:])) if isinstance(owner, str) else ("run_id", owner)

    def owner(self, owner: int | str) -> dict:
        """The run or the Letters entry."""
        return self.letter(owner) if isinstance(owner, str) else self.run(owner)

    def _message_files(self, mid: int, files: dict) -> None:
        self.con.execute("DELETE FROM message_files WHERE message_id=?", (mid,))
        for kind, path in files.items():
            data = Path(path).read_bytes()
            self.con.execute("INSERT INTO message_files (message_id, kind, path, sha256, data) VALUES (?,?,?,?,?)",
                             (mid, kind, str(path), hashlib.sha256(data).hexdigest(), data))
        if files:
            table, column = ("runs", "run_id") if self.con.execute("SELECT run_id FROM messages WHERE id=?", (mid,)).fetchone()[0] else ("letters", "letter_id")
            self._built(self.con.execute(f"SELECT x.application_id FROM {table} x JOIN messages m ON m.{column}=x.id WHERE m.id=?", (mid,)).fetchone()[0], _now())

    def save_message(self, rid: int, inputs, draft, files: dict | None = None, earlier: int | None = None) -> int:
        """inputs: messages.Inputs; draft: messages.Draft; earlier: the message a follow-up follows."""
        column, number = self._owner(rid)
        if not self.con.execute(f"SELECT 1 FROM {'letters' if column == 'letter_id' else 'runs'} WHERE id=?", (number,)).fetchone():
            raise LookupError(f"No run {rid}." if column == "run_id" else "There is no such Letters entry.")
        if earlier is not None:
            self._message_row(rid, earlier)
        with self.con:
            mid = self.con.execute(
                f"INSERT INTO messages ({column}, created_at, kind, recipient, status, earlier_id, inputs, draft, report) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (number, _now(), draft.kind, inputs.to_name, _result(draft), earlier,
                 to_json(inputs), to_json(draft.to_dict()), draft.report())).lastrowid
            self._message_files(mid, files or {})
        return mid

    def update_message(self, rid: int, mid: int, draft, files: dict | None = None, inputs=None) -> None:
        """The same message with an edited text. files replace the letter's files. With the same text it
        is a recheck, so the original result stays."""
        from .messages import Draft
        same = Draft.from_dict(json.loads(self._message_row(rid, mid)["draft"])).text == draft.text and not draft.pasted
        if same:
            self.recheck_message(rid, mid, draft)
        with self.con:
            if not same:
                self.con.execute("UPDATE messages SET edited_at=?, status=?, draft=?, report=?, recheck='', recheck_status='', "
                                 "rechecked_at='' WHERE id=?",
                                 (_now(), _result(draft), to_json(draft.to_dict()), draft.report(), mid))
            if inputs is not None:
                self.con.execute("UPDATE messages SET inputs=?, recipient=? WHERE id=?", (to_json(inputs), inputs.to_name, mid))
            if files is not None:
                self._message_files(mid, files)

    def recheck_message(self, rid: int, mid: int, draft) -> None:
        """Keep the result of the current rules beside the original one, or nothing when they agree."""
        from .messages import Draft, changes
        row = self._message_row(rid, mid)
        new = to_json(draft.to_dict()) if changes(Draft.from_dict(json.loads(row["draft"])), draft) else ""
        if new != (row["recheck"] or ""):
            with self.con:
                self.con.execute("UPDATE messages SET recheck=?, recheck_status=?, rechecked_at=? WHERE id=?", (
                    new, _result(draft) if new else "", _now() if new else "", mid))

    def _message_row(self, rid: int, mid: int) -> sqlite3.Row:
        column, number = self._owner(rid)
        row = self.con.execute(f"SELECT * FROM messages WHERE id=? AND {column}=?", (mid, number)).fetchone()
        if row is None:
            raise LookupError(f"Run {rid} has no message {mid}." if column == "run_id" else f"This Letters entry has no message {mid}.")
        return row

    def message(self, rid: int, mid: int) -> dict:
        """draft, status and report are the latest result; original is the first one if a recheck changed it."""
        from .messages import Draft, Inputs
        out = dict(self._message_row(rid, mid))
        out["inputs"], out["draft"] = Inputs(**json.loads(out["inputs"])), Draft.from_dict(json.loads(out["draft"]))
        out["original"] = None
        if out["recheck"]:
            out["original"] = {k: out[k] for k in ("draft", "status", "report")}
            out["draft"] = Draft.from_dict(json.loads(out["recheck"]))
            out["status"], out["report"] = out["recheck_status"], out["draft"].report()
        out["files"] = [dict(f) for f in self.con.execute(
            "SELECT kind, path, sha256, data FROM message_files WHERE message_id=? ORDER BY id", (mid,))]
        return out

    def messages(self, rid: int) -> list[dict]:
        """Oldest first."""
        column, number = self._owner(rid)
        return [self.message(rid, r["id"]) for r in
                self.con.execute(f"SELECT id FROM messages WHERE {column}=? ORDER BY id", (number,)).fetchall()]

    def message_before(self, company: str, recipient: str, mid: int | None = None) -> str:
        """The text of the last message to this person at this company, before message mid. "" without one. A letter you
        pasted never counts: nothing of it goes into a request or a check."""
        from .messages import Draft
        name = lambda x: " ".join((x or "").split()).casefold()             # noqa: E731
        if not name(recipient):
            return ""
        for m in self.con.execute("SELECT m.id, m.recipient, m.draft, COALESCE(r.company, l.company) AS company FROM messages m "
                                  "LEFT JOIN runs r ON r.id=m.run_id LEFT JOIN letters l ON l.id=m.letter_id WHERE m.status<>? ORDER BY m.id DESC", (CONVERTED,)):
            if (mid is None or m["id"] < mid) and (name(m["recipient"]), name(m["company"])) == (name(recipient), name(company)):
                return Draft.from_dict(json.loads(m["draft"])).body
        return ""

    def mark_sent(self, rid: int, mid: int, day: str) -> None:
        """The day you sent it; an empty one takes the mark away."""
        self._message_row(rid, mid)
        with self.con:
            self.con.execute("UPDATE messages SET sent_on=? WHERE id=?", (_day(day) if day else "", mid))

    def delete_message(self, rid: int, mid: int) -> None:
        self._message_row(rid, mid)
        with self.con:
            self.con.execute("UPDATE messages SET earlier_id=NULL WHERE earlier_id=?", (mid,))
            self.con.execute("UPDATE chats SET message_id=NULL WHERE message_id=?", (mid,))
            self.con.execute("DELETE FROM message_files WHERE message_id=?", (mid,))
            self.con.execute("DELETE FROM messages WHERE id=?", (mid,))
        self.con.execute("VACUUM")

    # -------------------------------------------------------------- the questions of an application form (answers.py)
    # Their owner is a run (its number), a Letters entry ("L3") or a Just want file entry ("M3").
    def _asked(self, owner: int | str) -> tuple[str, int]:
        table, number = self._entry(owner)
        if not self.con.execute(f"SELECT 1 FROM {table} WHERE id=?", (number,)).fetchone():
            raise LookupError("There is no such entry in History.")
        return {"runs": "run_id", "letters": "letter_id", "made": "made_id"}[table], number

    def questions(self, owner: int | str) -> list[dict]:
        column, number = self._asked(owner)
        return [{**dict(r), "private": bool(r["private"])} for r in self.con.execute(
            f"SELECT id, saved_at, question, unit, most, answer, private FROM questions WHERE {column}=? ORDER BY id", (number,))]

    def save_question(self, owner: int | str, row: dict, qid: int | None = None) -> int:
        """qid: the one to change. The answer is kept exactly as it is."""
        return self.save_questions(owner, [(row, qid)])[0]

    def save_questions(self, owner: int | str, rows: list[tuple[dict, int | None]]) -> list[int]:
        """All of them, or none when one can't be saved."""
        from .answers import clean
        column, number = self._asked(owner)
        ready, out = [(clean(row), qid) for row, qid in rows], []
        with self.con:
            for q, qid in ready:
                values = (_now(), q["question"], q["unit"], q["most"], q["answer"], int(q["private"]))
                if qid is None:
                    out.append(self.con.execute(f"INSERT INTO questions ({column}, saved_at, question, unit, most, answer, private) VALUES (?,?,?,?,?,?,?)", (number, *values)).lastrowid)
                elif self.con.execute(f"UPDATE questions SET saved_at=?, question=?, unit=?, most=?, answer=?, private=? WHERE id=? AND {column}=?", (*values, qid, number)).rowcount:
                    out.append(qid)
                else:
                    raise LookupError("This question is no longer there. It may have been deleted in another window.")
        return out

    def delete_question(self, owner: int | str, qid: int) -> None:
        column, number = self._asked(owner)
        with self.con:
            if not self.con.execute(f"DELETE FROM questions WHERE id=? AND {column}=?", (qid, number)).rowcount:
                raise LookupError("This question is no longer there. It may have been deleted in another window.")
        self.con.execute("VACUUM")          # the deleted text does not stay in the file

    # -------------------------------------------------------------- text blocks for an AI chat
    def save_chat(self, *, code: str, master: dict, data: dict, block: str, company: str = "", role: str = "", letter: str | None = None) -> int:
        """A copied block. The same facts are the same block, with the answer it may have."""
        row = self.con.execute("SELECT id FROM chats WHERE code=?", (code,)).fetchone()
        if row:
            with self.con:
                self.con.execute("UPDATE chats SET data=?, block=?, company=?, role=? WHERE id=?", (to_json(data), block, company, role, row["id"]))
            return row["id"]
        mid = self.letter(letter)["master_id"] if letter else self.save_master(master, "", "edited by hand" if master.get("edited_by_hand") else "")[0]
        with self.con:
            return self.con.execute(
                "INSERT INTO chats (code, created_at, master_id, letter_id, company, role, data, block) VALUES (?,?,?,?,?,?,?,?)",
                (code, _now(), mid, int(letter[1:]) if letter else None, company, role, to_json(data), block)).lastrowid

    def chat(self, cid: int) -> dict:
        row = self.con.execute("SELECT * FROM chats WHERE id=?", (cid,)).fetchone()
        if not row:
            raise LookupError("There is no such text block. It may have been deleted.")
        return {**dict(row), "data": _load(row["data"]), "answer": _load(row["answer"]), "owner": f"L{row['letter_id']}" if row["letter_id"] else None}

    def chat_with(self, code: str) -> int | None:
        row = self.con.execute("SELECT id FROM chats WHERE code=?", (code,)).fetchone()
        return row["id"] if row else None

    def chats(self) -> list[dict]:
        """The blocks nothing was made from yet, newest first."""
        return [dict(r) for r in self.con.execute("SELECT id, code, created_at, answered_at, letter_id, company, role FROM chats "
                                                  "WHERE run_id IS NULL AND message_id IS NULL ORDER BY id DESC")]

    def answer_chat(self, cid: int, answer: dict | None) -> None:
        with self.con:
            self.con.execute("UPDATE chats SET answer=?, answered_at=? WHERE id=?", (to_json(answer) if answer else "", _now() if answer else "", cid))

    def finish_chat(self, cid: int, run: int | None = None, message: int | None = None) -> None:
        """What was made from the pasted answer. Nothing happens if the block was deleted since."""
        with self.con:
            self.con.execute("UPDATE chats SET run_id=COALESCE(?, run_id), message_id=COALESCE(?, message_id) WHERE id=?", (run, message, cid))

    def delete_chat(self, cid: int) -> None:
        self.chat(cid)
        with self.con:
            self.con.execute("DELETE FROM chats WHERE id=?", (cid,))
        self.con.execute("VACUUM")

    # -------------------------------------------------------------- application tracking
    # -------------------------------------------------------------- skills to learn
    def learn(self, term: str, posting: str, same=None) -> None:
        """Put a skill on the list, with the posting that asks for it (only its fingerprint). same: term -> all its names."""
        from .reading import saved_name
        with self.con:
            row = next((r for r in self.con.execute("SELECT id, term FROM learning") if _alike(r["term"], term, same)), None)
            new = row["id"] if row else self.con.execute("INSERT INTO learning (saved_at, term) VALUES (?,?)", (_now(), term)).lastrowid
            if posting.strip():
                self.con.execute("INSERT OR IGNORE INTO learning_postings VALUES (?,?)", (new, saved_name(posting)))

    def to_learn(self, same=None) -> list[dict]:
        """The most asked first: {"id", "term", "postings": how many different ones asked for it, "runs": those it was added to}."""
        from .reading import saved_name
        rows = self.con.execute("SELECT id, term FROM learning").fetchall()
        if not rows:
            return []
        asked = [(saved_name(r["jd_raw"]), {str(t) for k in ("required_skills", "preferred_skills") for t in (_load(r["requirements"]) or {}).get(k) or []})
                 for r in self.con.execute("SELECT j.jd_raw, x.requirements FROM (SELECT job_id, requirements FROM runs UNION ALL SELECT job_id, requirements "
                                           "FROM letters) x JOIN jobs j ON j.id = x.job_id") if (r["jd_raw"] or "").strip()]
        added, out = [(r["id"], r["added"]) for r in self.runs(limit=None) if r["added"]], []
        for row in rows:
            postings = {r["posting"] for r in self.con.execute("SELECT posting FROM learning_postings WHERE learning_id=?", (row["id"],))}
            postings |= {p for p, terms in asked if any(_alike(row["term"], t, same) for t in terms)}
            out.append({"id": row["id"], "term": row["term"], "postings": len(postings),
                        "runs": sorted(i for i, terms in added if any(_alike(row["term"], t, same) for t in terms))})
        return sorted(out, key=lambda x: (-x["postings"], x["term"].lower()))

    def learning_count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM learning").fetchone()[0]

    def unlearn(self, number: int) -> None:
        with self.con:
            if not self.con.execute("DELETE FROM learning WHERE id=?", (number,)).rowcount:
                raise LookupError("This skill is not on the list.")

    # -------------------------------------------------------------- Just want file (pasted_resume.py)
    def save_made(self, *, master: dict, form: dict, data: dict, files: dict, earlier: int | None = None, checked: list | None = None,
                  where: dict | None = None) -> int:
        """form: the boxes as typed, so they can be edited. files: kind -> path. earlier: the entry this one was edited from."""
        mid = self.save_master(master, "", "edited by hand" if master.get("edited_by_hand") else "")[0]
        with self.con:
            if earlier is not None and not self.con.execute("SELECT 1 FROM made WHERE id=?", (earlier,)).fetchone():
                earlier = None                      # deleted while this one was made
            new = self.con.execute("INSERT INTO made (created_at, master_id, earlier_id, company, role, form, data, checked) VALUES (?,?,?,?,?,?,?,?)",
                                   (_now(), mid, earlier, form["company"], form["role"], to_json(form), to_json(data), to_json(checked) if checked is not None else "")).lastrowid
            for kind, path in files.items():
                content = Path(path).read_bytes()
                self.con.execute("INSERT INTO made_files (made_id, kind, path, sha256, data) VALUES (?,?,?,?,?)",
                                 (new, kind, str(path), hashlib.sha256(content).hexdigest(), content))
            relative = self.con.execute("SELECT application_id FROM made WHERE id=?", (earlier,)).fetchone()[0] if earlier else None
            self._join("made", new, company=form["company"], role=form["role"], where=where, posting=form.get("posting") or "", relative=relative,
                       built=_now() if files else "")
        return new

    def made(self, number: int) -> dict:
        row = self.con.execute("SELECT * FROM made WHERE id=?", (number,)).fetchone()
        if not row:
            raise LookupError("There are no such files in History.")
        out = dict(row)
        out.update(form=_load(out["form"]), data=_load(out["data"]), checked=_load(out["checked"]) if out["checked"] else None)
        out["files"] = [dict(f) for f in self.con.execute("SELECT kind, path, sha256, data FROM made_files WHERE made_id=? ORDER BY id", (number,))]
        return out

    def all_made(self, company: str | None = None) -> list[dict]:
        """Newest first, without the files themselves. look is None for an entry from before the check and the scores."""
        kinds: dict[int, list[str]] = {}
        for f in self.con.execute("SELECT made_id, kind FROM made_files ORDER BY id"):
            kinds.setdefault(f["made_id"], []).append(f["kind"])
        part = lambda path: f"json_extract(data, '$.{path}')"           # noqa: E731
        return [{**dict(r), "made": True, "kinds": kinds.get(r["id"], []), "added": _load(r["added"]) if r["added"] else [],
                 "cant_meet": _load(r["cant_meet"]) if r["cant_meet"] else [], "terms": _load(r["terms"]) if r["terms"] else [], "old_scoring": r["has_quality"] is not None and r["version"] is None}
                for r in self.con.execute(f"SELECT id, created_at, earlier_id, company, role, {part('look')} AS look, {part('added')} AS added, "
                                          f"{part('not_scored')} AS not_scored, {part('score.layer_a.score')} AS layer_a, {part('score.layer_b.score')} AS layer_b, "
                                          f"{part('score.layer_a.band')} AS has_quality, {part('score.layer_a.version')} AS version, "
                                          f"{part('score.layer_b.cant_meet')} AS cant_meet, {part('score.layer_b.terms')} AS terms, {part('score.layer_b.verdict')} AS verdict, {part('score.layer_c.overall')} AS layer_c FROM made ORDER BY id DESC")
                if not company or company.lower() in (r["company"] or "").lower()]

    def save_check(self, number: int, rows: list[dict], data: dict | None = None) -> None:
        """data: what the entry says now, when its scores or its status changed too."""
        with self.con:
            self.con.execute("UPDATE made SET checked=? WHERE id=?", (to_json(rows), number))
            if data is not None:
                self.con.execute("UPDATE made SET data=? WHERE id=?", (to_json(data), number))

    def delete_made(self, number: int) -> None:
        self.made(number)
        with self.con:
            self.con.execute("DELETE FROM made WHERE id=?", (number,))
            self._drop_empty()

    def mark(self, rid: int, status: str, date: str | None = None, note: str = "") -> None:
        if status not in STATUSES:
            raise ValueError(f"Status must be one of: {', '.join(STATUSES)}.")
        if has_key(note):
            raise ValueError(KEY_TYPED)
        d = _day(date or _today())
        if not self.con.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone():
            raise LookupError(f"No run {rid}.")
        self.con.execute("INSERT INTO run_status (run_id, status, date, note, recorded_at) VALUES (?,?,?,?,?)",
                         (rid, status, d, note or "", _now()))
        self.con.commit()

    def set_tag(self, rid: int, text: str) -> str:
        """Your own label for a run, on one line. An empty text removes it. Returns the tag."""
        tag = " ".join((text or "").split())
        if has_key(tag):
            raise ValueError(KEY_TYPED)
        if len(tag) > MAX_TAG:
            raise ValueError(f"A tag can have at most {MAX_TAG} characters; this one has {len(tag)}.")
        with self.con:
            if not self.con.execute("UPDATE runs SET tag=? WHERE id=?", (tag, rid)).rowcount:
                raise LookupError(f"No run {rid}.")
        return tag

    def status_log(self, rid: int) -> list[dict]:
        """Oldest first, by the date it happened (then the order entered)."""
        return [dict(x) for x in self.con.execute(
            "SELECT status, date, note, recorded_at FROM run_status WHERE run_id=? ORDER BY date, id", (rid,))]

    # -------------------------------------------------------------- delete
    def _deletable(self, rid: int) -> tuple[dict, bool]:
        """(the run, whether nothing else uses its posting). Master versions are never deleted with a run."""
        r = self.run(rid)
        job_alone = self.con.execute("SELECT COUNT(*) FROM runs WHERE job_id=? AND id<>?",
                                     (r["job_id"], rid)).fetchone()[0] == 0
        job_alone = job_alone and not self.con.execute("SELECT 1 FROM letters WHERE job_id=?", (r["job_id"],)).fetchone()
        return r, job_alone

    def deletion_preview(self, rid: int) -> str:
        r, job_alone = self._deletable(rid)
        parts = [f"run {rid} ({r['company']}, {r['role']}, {r['created_at'][:10]}) with its report, diff, scores, "
                 f"{len(r['files'])} file copies and {len(r['status_log'])} status entries"]
        n = self.con.execute("SELECT COUNT(*) FROM messages WHERE run_id=?", (rid,)).fetchone()[0]
        if n:
            parts.append(f"its {n} message{'s' if n > 1 else ''} (cover letters included)")
        if job_alone:
            parts.append("its job posting (no other run uses it)")
        return "; ".join(parts)

    def deletion(self, rid: int) -> tuple[list[str], list[str]]:
        """(what delete_run removes, what it leaves because something else needs it), one line each."""
        from .messages import KINDS
        from .pasted_letter import MARK
        r, job_alone = self._deletable(rid)
        what = ", ".join(x for x in (r["role"], r["company"]) if x)
        goes = [f"Run {rid}{': ' + what if what else ''}, made on {r['created_at'][:10]}, with its scores, report, changes and approved skills"]
        if r["files"]:
            goes.append("The stored copies of " + " and ".join(PureWindowsPath(f["path"]).name for f in r["files"]))
        if r["tag"]:
            goes.append(f"Its tag: {r['tag']}")
        if r["status_log"]:
            goes.append("Its status entries: " + "; ".join(f"{x['status']} on {x['date']}" + (f" ({x['note']})" if x["note"] else "")
                                                           for x in r["status_log"]))
        for m in self.con.execute("SELECT m.kind, m.status, m.recipient, m.created_at, m.sent_on, (SELECT COUNT(*) FROM message_files f "
                                  "WHERE f.message_id = m.id) AS files FROM messages m WHERE run_id=? ORDER BY id", (rid,)):
            goes.append((MARK if m["status"] == CONVERTED else KINDS[m["kind"]]) + (f" to {m['recipient']}" if m["recipient"] else "") + f", written on {m['created_at'][:10]}"
                        + (f", sent on {m['sent_on']}" if m["sent_on"] else "") + (", with its stored files" if m["files"] else ""))
        if self.con.execute("SELECT 1 FROM chats WHERE run_id=?", (rid,)).fetchone():
            goes.append("The text block copied for an AI chat, with the answer you pasted")
        if asked := len(self.questions(rid)):
            goes.append(f"{asked} application question{'' if asked == 1 else 's'}, with your answers")
        if self.letter_boxes(rid):
            goes.append("What you filled in under Bring your own cover letter")
        stays, others = [], self.shared_with(rid)
        if others:
            stays.append(f"Its row in the Tracker, which {others} other History entr{'y' if others == 1 else 'ies'} also use{'s' if others == 1 else ''}")
        elif self.application_of(rid):
            goes.append("Its row in the Tracker, with its follow-up date and notes")
        if job_alone:
            goes.append("The job posting, which no other run uses")
        else:
            ids = [str(x["id"]) for x in self.con.execute("SELECT id FROM runs WHERE job_id=? AND id<>? ORDER BY id", (r["job_id"], rid))]
            many = len(ids) > 1
            stays.append(f"The job posting, which run{'s' if many else ''} {', '.join(ids)} also use{'' if many else 's'}" if ids
                         else "The job posting, which the Letters tab also uses")
        n = self.con.execute("SELECT COUNT(*) FROM letters WHERE run_id=? OR job_id=?", (rid, r["job_id"])).fetchone()[0]
        if n:
            stays.append(f"{n} Letters entr{'y' if n == 1 else 'ies'} for this posting or from this run, with "
                         f"{'its' if n == 1 else 'their'} messages and the lines used")
        note = self.master(r["master_id"])["note"]
        stays.append(f"Master version {r['master_id']}{f' ({note})' if note else ''}. Master versions are always kept")
        for x in self.con.execute("SELECT id FROM runs WHERE parent_id=? ORDER BY id", (rid,)):
            stays.append(f"Run {x['id']}, which was re-tailored from this one. It only loses the link to it")
        return goes, stays

    def delete_run(self, rid: int) -> None:
        r, job_alone = self._deletable(rid)
        with self.con:
            self.con.execute("UPDATE runs SET parent_id=NULL WHERE parent_id=?", (rid,))
            self.con.execute("DELETE FROM chats WHERE run_id=?", (rid,))
            self._delete_messages("run_id", rid)
            self.con.execute("DELETE FROM letter_boxes WHERE run_id=?", (rid,))
            self.con.execute("UPDATE letters SET run_id=NULL WHERE run_id=?", (rid,))
            self.con.execute("DELETE FROM files WHERE run_id=?", (rid,))
            self.con.execute("DELETE FROM run_status WHERE run_id=?", (rid,))
            self.con.execute("DELETE FROM runs WHERE id=?", (rid,))
            self._drop_empty()
            if job_alone:
                self.con.execute("DELETE FROM jobs WHERE id=?", (r["job_id"],))
        self.con.execute("VACUUM")          # the deleted text and files do not stay in the file


def _today() -> str:
    return date.today().isoformat()


def record_run_safe(path: str | Path, **kw) -> int | None:
    """Record a run; on any failure print one warning and carry on (the run itself succeeded)."""
    try:
        h = History(path)
        try:
            return h.record_run(**kw)
        finally:
            h.close()
    except Exception as e:      # noqa: BLE001 (history must never fail a run)
        say(f"Warning: the run was not saved to history ({type(e).__name__}: {e}).")
        return None


def save_master_safe(path: str | Path, master: dict, source: str, note: str = "") -> None:
    """The current master as the latest version."""
    try:
        h = History(path)
        try:
            h.save_master(master, source, note, again=True)
        finally:
            h.close()
    except Exception as e:      # noqa: BLE001
        say(f"Warning: the master version was not saved to history ({type(e).__name__}: {e}).")


# ------------------------------------------------------------------ compare master versions

def _bullets(master: dict) -> dict[str, tuple[str, str]]:
    out = {}
    for kind in ("experience", "projects"):
        for e in master.get(kind, []):
            where = e.get("title") or e.get("name") or e.get("id", "")
            for b in e.get("bullets", []):
                out[b["id"]] = (where.split(" | ")[0], b["text"])
    return out


def compare_masters(a: dict, b: dict) -> list[str]:
    """What changed from master version a to b: bullets added, removed and changed (words
    marked as in diff.md), skill items added and removed, and changed fixed sections."""
    from .report import marked_diff
    L: list[str] = []
    ba, bb = _bullets(a), _bullets(b)
    for bid, (where, text) in bb.items():
        if bid not in ba:
            L.append(f"- Added {bid} ({where}): {text}")
    for bid, (where, text) in ba.items():
        if bid not in bb:
            L.append(f"- Removed {bid} ({where}): {text}")
    for bid, (where, text) in bb.items():
        if bid in ba and ba[bid][1] != text:
            L.append(f"- Changed {bid} ({where}): {marked_diff(ba[bid][1], text)}")
    if L:
        L.insert(0, "Bullets:")
    sa = {s["label"]: s["items"] for s in a.get("skills", [])}
    sb = {s["label"]: s["items"] for s in b.get("skills", [])}
    sk = []
    for label in dict.fromkeys(list(sa) + list(sb)):
        if label not in sa:
            sk.append(f"- {label}: new category ({', '.join(sb[label])})")
        elif label not in sb:
            sk.append(f"- {label}: category removed")
        else:
            add = list((Counter(sb[label]) - Counter(sa[label])).elements())    # a duplicate counts too
            rem = list((Counter(sa[label]) - Counter(sb[label])).elements())
            if add or rem:
                bits = ([f"added {', '.join(add)}"] if add else []) + ([f"removed {', '.join(rem)}"] if rem else [])
                sk.append(f"- {label}: {'; '.join(bits)}")
    if sk:
        L += (["", "Skills:"] if L else ["Skills:"]) + sk
    fixed = []
    for key in ("header", "certifications", "education"):
        if a.get(key) != b.get(key):
            fixed.append(f"- {key.capitalize()}: {' | '.join(a.get(key) or []) or '(none)'} -> "
                         f"{' | '.join(b.get(key) or []) or '(none)'}")
    ea = {e["id"]: e for e in a.get("experience", [])}
    for e in b.get("experience", []):
        old = ea.get(e["id"])
        for k in ("title", "company", "dates", "location"):
            if old and old.get(k) != e.get(k):
                fixed.append(f"- {e['id']} {k}: {old.get(k) or '(none)'} -> {e.get(k) or '(none)'}")
    if fixed:
        L += (["", "Fixed sections:"] if L else ["Fixed sections:"]) + fixed
    return L or ["No differences."]
