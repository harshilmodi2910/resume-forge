"""The master resume behind the Master page: read an uploaded file, say what to look at and what
differs, save it as a new version, and write the master out as a Word file.

Nothing here asks an AI, and nothing is written until save()."""
from __future__ import annotations

import hashlib
import threading
import zipfile
from collections import defaultdict, deque
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path

from .build import S_SUB, Builder, Settings, author_from_header
from .convert import ConversionError, build_master, config_lint, file_hash, load_master, write_master
from .extract import ExtractError, extract
from .history import History
from .privacy import KEY_TYPED, has_key, master_has_key
from .rules import bullet_issues, repeated_verbs

LIMITS = {".docx": 5, ".pdf": 10}       # MB
UNPACKED = 50                           # MB; a .docx is a zip file, and a small one can hold a huge one
MAX_NOTE = 200
KINDS = {"experience": "job", "projects": "project"}


class Problem(Exception):
    """A file that can't be used or saved, said for the page."""


class Changed(Problem):
    """The master is not the one the person looked at."""


# ------------------------------------------------------------------ read

def check_file(name: str, data: bytes) -> None:
    """Problem unless this is a .docx or .pdf of a usual size. The content decides, not only the name."""
    kind = Path(name).suffix.lower()
    if kind not in LIMITS:
        raise Problem("Pick a .docx or .pdf file.")
    if len(data) > LIMITS[kind] * 1_048_576:
        raise Problem(f"This file is larger than {LIMITS[kind]} MB.")
    if kind == ".docx":
        _check_docx(data)
    elif not data.startswith(b"%PDF-"):
        raise Problem("This is not a PDF, although its name says so.")


def read_upload(name: str, data: bytes) -> dict:
    """The checked master in an uploaded file."""
    check_file(name, data)
    try:
        lines = extract(name, data)
    except ExtractError as e:
        raise Problem(str(e)) from None
    except Exception:       # noqa: BLE001 (the readers raise many kinds for a damaged file)
        raise Problem("This file could not be read. Is it damaged or locked with a password?") from None
    try:
        return build_master(lines, Path(name).name, hashlib.sha256(data).hexdigest())
    except ConversionError as e:
        raise Problem(str(e)) from None


def _check_docx(data: bytes) -> None:
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            size, names = sum(i.file_size for i in z.infolist()), z.namelist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        size, names = 0, []
    if size > UNPACKED * 1_048_576:
        raise Problem(f"This file is too large when it is unpacked (over {UNPACKED} MB).")
    if "word/document.xml" not in names:
        raise Problem("This is not a Word file (.docx), although its name says so.")


# ------------------------------------------------------------------ what to look at

def lint(master: dict, cfg: dict) -> list[dict]:
    """Wording to look at, line by line. It reports only: the master is never changed by it."""
    out = []
    for kind in KINDS:
        for e in master.get(kind, []):
            for b in e["bullets"]:
                if issues := bullet_issues(b["text"]):
                    out.append({"id": b["id"], "place": _name(e), "text": b["text"], "issues": issues})
    rest = repeated_verbs(master) + config_lint(master, cfg)
    if rest:
        out.append({"id": "", "place": "The whole resume", "text": "", "issues": [x[0].upper() + x[1:] for x in rest]})
    return out


# ------------------------------------------------------------------ what differs

def _name(e: dict) -> str:
    return f"{e['title']}, {e['company']}" if "title" in e else e["name"].split(" | ")[0]


def _in_order(numbers: list[int]) -> set[int]:
    """The most numbers that are already in rising order; the others were moved."""
    best: list[tuple[int, ...]] = []
    for n in numbers:
        best.append(max((b for b in best if b[-1] < n), key=len, default=()) + (n,))
    return set(max(best, key=len, default=()))


def _row(kind: str, old: str = "", new: str = "", what: str = "", bullet: bool = False) -> dict:
    return {"kind": kind, "what": what, "old": old, "new": new, "bullet": bullet}


def _lines(a: list[str], b: list[str], what: str = "", ids: tuple[list[str], list[str]] | None = None,
           bullet: bool = False) -> list[dict]:
    """Added, Removed, Changed and Moved lines, in the new order with the removed ones last. ids: the
    lines' own, where a line with the same id is the same line whatever it says now."""
    places = defaultdict(deque)
    for i, x in enumerate(a):
        places[x].append(i)
    pairs: dict[int, int] = {}
    if ids:
        was = {x: i for i, x in enumerate(ids[0])}
        known = {j: was[x] for j, x in enumerate(ids[1]) if x in was}
        same = {j: i for j, i in known.items() if a[i] == b[j]}
        pairs = {j: i for j, i in known.items() if a[i] != b[j]}
    else:
        same = {j: places[x].popleft() for j, x in enumerate(b) if places[x]}
    left = [i for i in range(len(a)) if i not in {*same.values(), *pairs.values()}]
    close = sorted(((SequenceMatcher(None, a[i].split(), b[j].split()).ratio(), -i, -j)
                    for i in left for j in range(len(b)) if not ids and j not in same), reverse=True)
    for ratio, i, j in close:
        if ratio >= 0.5 and -i in left and -j not in pairs:
            pairs[-j] = -i
            left.remove(-i)
    was = {**same, **pairs} if ids else same
    stayed = _in_order([was[j] for j in sorted(was)])
    out = []
    for j, x in enumerate(b):
        if j in pairs:
            out.append(_row("Changed", a[pairs[j]], x, what if not ids or pairs[j] in stayed else "Also moved", bullet))
        elif j not in same:
            out.append(_row("Added", "", x, what, bullet))
        elif same[j] not in stayed:
            out.append(_row("Moved", x, x, what, bullet))
    return out + [_row("Removed", a[i], "", what, bullet) for i in left]


def _fields(a: dict, b: dict, names: dict[str, str]) -> list[dict]:
    return [_row("Changed" if a.get(k) and b.get(k) else "Added" if b.get(k) else "Removed", a.get(k) or "", b.get(k) or "", what)
            for k, what in names.items() if (a.get(k) or "") != (b.get(k) or "")]


def _links(links: list[dict]) -> list[str]:
    return [f"{x.get('text', '')} ({x.get('url', '')})" for x in links]


WEIGHTS = {"title": 1.0, "company": 1.0, "name": 2.0, "dates": 0.5, "context": 0.25}


def _pairs(a: list[dict], b: list[dict], by_id: bool = False) -> dict[int, int]:
    """Which job or project is which, by what it says and not by its id. {place in b: place in a}"""
    if by_id:
        was = {x["id"]: i for i, x in enumerate(a)}
        return {j: was[y["id"]] for j, y in enumerate(b) if y["id"] in was}
    def alike(x, y):
        said = sum(w for k, w in WEIGHTS.items() if x.get(k) and x.get(k) == y.get(k))
        p, q = ({v["text"] for v in e["bullets"]} for e in (x, y))
        return said + 2 * len(p & q) / max(len(p), len(q), 1)
    found, used = {}, set()
    for score, i, j in sorted(((alike(x, y), -i, -j) for i, x in enumerate(a) for j, y in enumerate(b)), reverse=True):
        if score >= 1 and -i not in used and -j not in found:
            found[-j] = -i
            used.add(-i)
    return found


def _bullets(a: dict | None, b: dict | None, by_id: bool) -> list[dict]:
    x, y = (e["bullets"] if e else [] for e in (a, b))
    return _lines([v["text"] for v in x], [v["text"] for v in y], bullet=True,
                  ids=([v["id"] for v in x], [v["id"] for v in y]) if by_id else None)


def _bold(a: dict, b: dict) -> list[dict]:
    """Education lines with the same text that are now in bold, or no longer."""
    x, y = (dict(zip(m.get("education", []), (m.get("layout") or {}).get("education_bold") or [])) for m in (a, b))
    say = {True: "In bold", False: "Not in bold"}
    return [_row("Changed", say[x[k]], say[y[k]], k.replace("\t", " ")) for k in y if k in x and x[k] != y[k]]


def counts(changed: list[tuple[str, list[dict]]]) -> dict[str, int]:
    """How many bullets were added, changed, removed and moved, and how many other lines differ."""
    rows = [r for _, rows in changed for r in rows]
    return {**{k: sum(r["bullet"] and r["kind"] == k for r in rows) for k in ("Added", "Changed", "Removed")},
            "Moved": sum(r["bullet"] and (r["kind"] == "Moved" or r["what"] == "Also moved") for r in rows),
            "other": sum(not r["bullet"] for r in rows)}


def changes(a: dict, b: dict, by_id: bool = False) -> list[tuple[str, list[dict]]]:
    """What differs from master a to master b, by section, job and project. Empty when nothing does.
    Ids and the file a master came from don't count. by_id: b is a edited here, where rows keep their id."""
    out = [("Contact details", _lines(a.get("header", []), b.get("header", []))
            + _lines(_links(a.get("header_links", [])), _links(b.get("header_links", [])), "Link")),
           ("Summary", _lines([x["text"] for x in a.get("summary", [])], [x["text"] for x in b.get("summary", [])])),
           ("Skills", _lines(*([f"{s['label']}: {', '.join(s['items'])}" for s in m.get("skills", [])] for m in (a, b))))]
    for kind, names in (("experience", {"title": "Title", "company": "Company", "location": "Location", "dates": "Dates"}),
                        ("projects", {"name": "Name", "context": "Label", "dates": "Dates"})):
        x, y = a.get(kind, []), b.get(kind, [])
        pairs = _pairs(x, y, by_id)
        stayed = _in_order([pairs[j] for j in sorted(pairs)])
        for j, e in enumerate(y):
            if j not in pairs:
                out.append((_name(e), [_row("Added", "", f"This {KINDS[kind]} is new", e.get("dates") or "")]
                            + _bullets(None, e, by_id)))
                continue
            old = x[pairs[j]]
            rows = [] if pairs[j] in stayed else [_row("Moved", *[f"This {KINDS[kind]} is in another place"] * 2)]
            rows += _fields(old, e, names) + _lines(_links(old.get("links", [])), _links(e.get("links", [])), "Link")
            out.append((_name(e), rows + _bullets(old, e, by_id)))
        for i, e in enumerate(x):
            if i not in pairs.values():
                out.append((_name(e), [_row("Removed", f"This {KINDS[kind]} is gone")] + _bullets(e, None, by_id)))
    out += [("Education", _lines(a.get("education", []), b.get("education", [])) + _bold(a, b)),
            ("Certifications", _lines(a.get("certifications", []), b.get("certifications", [])))]
    out.append(("Other sections", _lines(*([f"{s['heading']}: {x}" for s in m.get("other_sections", []) for x in s["lines"] or [""]]
                                           for m in (a, b)))))
    heads = [(m.get("layout") or {}).get("headings") or {} for m in (a, b)]
    out.append(("Section headings", _fields(*heads, {k: "" for k in heads[0] if k in heads[1]})))
    return [(title, rows) for title, rows in out if rows]


def moved_ids(a: dict, b: dict) -> list[str]:
    """Jobs whose id now means another job. The number of bullets per job in Settings goes by id."""
    x, y = a.get("experience", []), b.get("experience", [])
    pairs = _pairs(x, y)
    now = {e["id"]: (j, e) for j, e in enumerate(y)}
    return [f"{e['id']} was {_name(e)}. It is now {_name(now[e['id']][1])}." for i, e in enumerate(x)
            if e["id"] in now and pairs.get(now[e["id"]][0]) != i]


# ------------------------------------------------------------------ the file and its versions

_LOCK = threading.Lock()
SOURCE = ("source_file", "source_hash", "master_file_hash")


def state(json_path: str | Path) -> str:
    """Which master.json this is, also when it can't be read. "" when there is none."""
    path = Path(json_path)
    return file_hash(path) if path.exists() else ""


def current(json_path: str | Path) -> tuple[dict | None, str]:
    """(the master, "") or (None, why it can't be read) or (None, "") when there is none yet."""
    path = Path(json_path)
    if not path.exists():
        return None, ""
    try:
        master = load_master(path)
        changes(master, {})                 # every part the pages show is there
        return master, ""
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return None, f"{path.name} can't be read. Upload your resume, or make an older version the current one."


def same_content(a: dict, b: dict) -> bool:
    a, b = ({k: v for k, v in m.items() if k not in SOURCE} for m in (a, b))
    return a == b


def current_version(h: History, master: dict | None) -> int | None:
    """The newest version that holds this master."""
    return h.find_master(master) if master else None


def save(db: str | Path, json_path: str | Path, master_file: str | Path, master: dict, *, note: str,
         seen: str | None = None) -> int:
    """Make this the current master and the latest version. (its version number)
    The one it replaces stays in the versions, also when you edited it by hand. Your own master_file is
    not touched: its hash is stored, so that a run asks about it again only when it changes later.
    seen: state() when the person looked; if the file is another one now, nothing is saved."""
    if master_has_key(master) or has_key(note):
        raise Problem(KEY_TYPED)
    path, own = Path(json_path), Path(master_file)
    with _LOCK:
        if seen is not None and state(path) != seen:
            raise Changed("Your master was changed after this page was shown. Look at the differences again, then save.")
        master = {**master, "master_file_hash": file_hash(own) if own.exists() else ""}
        h = History(db)
        try:
            old, _ = current(path)
            if old:
                h.save_master(old, old.get("source_file", ""), "edited by hand" if old.get("edited_by_hand") else "")
            try:
                write_master(master, path)
            except OSError:
                raise Problem(f"{path.name} could not be written. Is it open in another program? Nothing was changed.") from None
            return h.save_master(master, master.get("source_file", ""), note, again=True)[0]
        finally:
            h.close()


# ------------------------------------------------------------------ download

class _Everything(Builder):
    """The usual resume, without the shortening that makes a tailored one fit."""

    def heading_text(self, key: str) -> str:
        """The master's own, also for the skills."""
        return (self.plan.get("headings") or {}).get(key) or super().heading_text(key)

    def shown_projects(self) -> list[dict]:
        return self.plan["projects"]

    def target(self, part: str) -> str | None:
        """Only the links that are in the master, none made from the text."""
        url = super().target(part)
        return url if url in [x["url"] for x in self.plan["header_links"]] else None

    def project_line(self, pr: dict) -> None:
        p = self.entry_title()
        self.run(p, pr["name"], bold=True)
        if pr.get("dates"):
            self.run(p, "\t" + pr["dates"])
        links = [x for x in pr.get("links", []) if x.get("text")]
        if not (pr.get("context") or links):
            return
        p = self.para(S_SUB)
        self.run(p, pr.get("context") or "", italic=True)
        for n, x in enumerate(links):
            self.run(p, " | " if n else "\t")
            if x.get("url"):
                self.hyperlink(p, x["text"], x["url"])
            else:
                self.run(p, x["text"])

    def save(self, path):
        self.doc.save(path)
        return path


def to_docx(master: dict) -> bytes:
    """The whole master as a Word file that reads back as the same master."""
    layout = master.get("layout") or {}
    plan = {**{k: master.get(k) or [] for k in ("header", "header_links", "skills", "experience", "projects", "education",
                                                "certifications", "other_sections")},
            "summary": [x["text"] for x in master.get("summary", [])], "headings": layout.get("headings") or {},
            "education_bold": layout.get("education_bold") or []}
    out = BytesIO()
    _Everything(plan, Settings(), author_from_header(plan["header"])).build(out)
    return out.getvalue()
