"""The Tracker as an Excel file: tracker/applications.xlsx, beside the history folder. No AI, and nothing is sent anywhere.

History is where everything is kept. The file is written from it, and before that your Follow-up date and Notes are read from
the file, so an edit made in Excel is not lost. Each cell is compared with what was last written there: only a cell that was
also changed on the website needs a choice, and then the newer one stays. Excel keeps no time for a cell, so an edit there
counts from when the file was saved."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import threading
import uuid
from datetime import date, datetime
from pathlib import Path

from .applications import clean_day, clean_notes, link_key
from .privacy import KEY_TYPED, hide_keys
from .progress import say

NAME = "applications.xlsx"
OPEN = "Tracker is open in Excel, it will update when you close it"
COLUMNS = ("Date", "Company", "Role", "Location", "Job link", "Source", "Resume file", "Cover letter file", "Skills added without proof",
           "Answers", "Follow-up date", "Notes")
FOLLOW, NOTES, ROW_ID = "Follow-up date", "Notes", "Row ID"        # ROW_ID is the hidden last column
_WIDTHS = (13, 24, 28, 18, 36, 15, 46, 50, 30, 12, 16, 48)
_DATES = ("Date", FOLLOW)
_MOST = 32_767                                                      # what one Excel cell can hold
_SHOWN = 20
LOCK = threading.RLock()


def path_for(history: str | Path) -> Path:
    """tracker/ beside history/; for a history file somewhere else, in its folder."""
    folder = Path(history).absolute().parent
    return (folder.parent if folder.name.lower() == "history" else folder) / "tracker" / NAME


def day(text: str) -> str:
    """2026-12-27 as Dec 27, 2026."""
    d = date.fromisoformat(text)
    return f"{d:%b} {d.day}, {d.year}"


def _plain(text) -> str:
    text = re.sub(r"_x000D_", "", str(text)).replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text).strip()[:_MOST]


def cells(a: dict) -> dict[str, str]:
    """One row as text; dates as YYYY-MM-DD."""
    names = lambda files: "\n".join(f["name"] for f in files)           # noqa: E731
    row = (a["date"], a["company"], a["role"], a["location"], a["link"], a["source"], names(a["resume"]), names(a["letter"]), ", ".join(a["skills"]),
           f"{a['answers']} answer{'' if a['answers'] == 1 else 's'}" if a["answers"] else "", a["follow_up"], a["notes"])
    return {c: _plain(v) for c, v in zip(COLUMNS, row)}


# ------------------------------------------------------------------ the file

def book(rows: list[dict]) -> bytes:
    """The Excel file with these applications."""
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    out = Workbook()
    sheet = out.active
    sheet.title = "Applications"
    for n, title in enumerate((*COLUMNS, ROW_ID), 1):
        c = sheet.cell(1, n, title)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F2937")
        c.alignment = Alignment(vertical="center")
        sheet.column_dimensions[get_column_letter(n)].width = _WIDTHS[n - 1] if n <= len(_WIDTHS) else 12
    sheet.row_dimensions[1].height = 22
    last = get_column_letter(len(COLUMNS) + 1)
    sheet.column_dimensions[last].hidden = True
    for y, a in enumerate(rows, 2):
        for x, (title, text) in enumerate(cells(a).items(), 1):
            c = sheet.cell(y, x)
            c.alignment = Alignment(vertical="top", wrap_text=True, horizontal="left" if title in _DATES else None)
            if title in _DATES:
                c.value, c.number_format = (datetime.fromisoformat(text) if text else None), "mmm d, yyyy"
            elif text:
                c.value = text
                c.data_type = "s"                   # "=1+1" stays text
                if title == "Job link" and len(text) <= 2000:
                    c.hyperlink, c.font = text, Font(color="1F55D6", underline="single")
        sheet.cell(y, len(COLUMNS) + 1, a["key"])
    end = max(len(rows) + 1, 2)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{last}{end}"       # with the hidden column, so sorting keeps the rows whole
    follow = get_column_letter(COLUMNS.index(FOLLOW) + 1)
    sheet.conditional_formatting.add(f"A2:{get_column_letter(len(COLUMNS))}{end}", FormulaRule(
        formula=[f'AND(${follow}2<>"",${follow}2<=TODAY())'], fill=PatternFill("solid", bgColor="FDE9C9")))
    sheet.page_setup.orientation, sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = "landscape", 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    data = io.BytesIO()
    out.save(data)
    return data.getvalue()


def _as_day(value) -> str:
    """A date cell as YYYY-MM-DD; ValueError if it is no date."""
    if value is None or isinstance(value, str) and not value.strip():
        return ""
    if isinstance(value, datetime):
        return clean_day(value.date().isoformat())
    if isinstance(value, date):
        return clean_day(value.isoformat())
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 36_526 <= value <= 73_415:       # its number format was taken away
        from openpyxl.utils.datetime import from_excel
        return clean_day(from_excel(value).date().isoformat())
    for form in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%m/%d/%Y", "%m/%d/%y", "%d %b %Y"):
        with contextlib.suppress(ValueError):
            return clean_day(datetime.strptime(str(value).strip(), form).date().isoformat())
    raise ValueError("not a date")


def _quoted(text: str) -> str:
    text = " ".join(hide_keys(text).split())
    return f'"{text[:80]}{"..." if len(text) > 80 else ""}"' if text else "nothing"


def _shown(column: str, text: str) -> str:
    return f'"{day(text)}"' if text and column in _DATES else _quoted(text)


def _called(row: dict) -> str:
    return _plain(", ".join(x for x in (row.get("Role"), row.get("Company")) if x))[:120] or "A row without a name"


# ------------------------------------------------------------------ reading what you changed in Excel

def _read(h, raw: bytes, when: float, written: dict[str, dict]) -> tuple[list[str], list[str], bool]:
    """Save your Follow-up dates and Notes to History. Returns (what was changed in both places, what else was changed,
    whether the file must be written again even if History has the same).
    written: what was last written, by row; it is brought up to date with what was read."""
    from openpyxl import load_workbook
    try:
        found = load_workbook(io.BytesIO(raw))
        sheet = found["Applications"] if "Applications" in found.sheetnames else found.worksheets[0]
        table = [[c.value for c in row] for row in sheet.iter_rows()]
    except Exception:                               # noqa: BLE001 (openpyxl raises many kinds for a file that is damaged)
        return [], ["The Excel file could not be read, so it was made again from History."], True
    both: list[str] = []
    again = False
    other = [f"The sheet {_quoted(n)} was added." for n in found.sheetnames if n != sheet.title]
    heads = [_plain(x) if x is not None else "" for x in (table[0] if table else [])]
    at = {title: heads.index(title) for title in (*COLUMNS, ROW_ID) if title in heads}
    other += [f"The column {_quoted(x)} was added." for x in heads if x and x not in at]
    other += [f"The column {_quoted(x)} was removed or renamed." for x in COLUMNS if x not in at
              and (x != "Answers" or any(x in row for row in written.values()))]                  # a file from before that column
    mine = {a["key"]: a for a in h.applications()}
    rows, seen = [], set()
    for n, line in enumerate(table[1:], 2):
        get = lambda title: line[at[title]] if title in at and at[title] < len(line) else None          # noqa: B023, E731
        if any(v is not None and _plain(v) for i, v in enumerate(line) if i != at.get(ROW_ID)):
            key = str(get(ROW_ID) or "")
            key = key if key in mine and key not in seen else ""
            seen.add(key)
            rows.append((n, key, {t: get(t) for t in COLUMNS}))
    for n, key, row in rows:
        if not key:                                 # the ID was lost, or it is from another history file
            same = lambda c: (c["Company"].casefold(), c["Role"].casefold(), link_key(c["Job link"]))       # noqa: E731
            text = {t: _plain(row[t]) if row[t] is not None else "" for t in COLUMNS}
            fits = [k for k, a in mine.items() if k not in seen and same(cells(a)) == same(text)]
            if len(fits) != 1:
                other.append(f"Row {n} ({_quoted(_called(text))}) is not in History, so it was left out.")
                continue
            key = fits[0]
            seen.add(key)
        a, before = mine[key], written.get(key)
        now, name = cells(a), _called(cells(a))
        for title in COLUMNS:
            if title not in at:
                continue
            value = row[title]
            try:
                text = _as_day(value) if title in _DATES else _plain(value) if value is not None else ""
                if title == NOTES:
                    text = clean_notes(text)
            except ValueError as e:
                if title == "Date":
                    text = _plain(value)
                else:
                    why = "has text that looks like a key" if str(e) == KEY_TYPED else "is too long" if title == NOTES else f"{_quoted(_plain(value))} is not a date"
                    other.append(f"{name}: {title} {why}, so {_shown(title, now[title])} was kept.")
                    continue
            again = again or title in _DATES and isinstance(value, str)            # a date typed as text
            if title not in (FOLLOW, NOTES):
                if before and text != before[title]:
                    other.append(f"{name}: {title} was changed to {_quoted(text)}. It comes from History, so it was changed back.")
                continue
            column = "follow_up" if title == FOLLOW else "notes"
            typed = a[f"{column}_at"]
            if before is None:                      # never written from this history: the later one of the two
                changed, here = text != now[title], typed > 0
            else:
                changed, here = text != before[title], now[title] != before[title]
                before[title] = text
            if not changed or text == now[title]:
                continue
            if here:
                newer = "Excel's" if when > typed else "The website's"
                both.append(f"{name}: {title} was changed in Excel and on the website. {newer} is newer and was kept. "
                            f"Excel: {_shown(title, text)}. Website: {_shown(title, now[title])}.")
            if not here or when > typed:
                h.edit_application(a["id"], **{column: text}, at=when)
    gone = [_called(written[k]) for k in mine if k not in seen and k in written]
    other += [f"{x} was removed in Excel. It is still in History, so it is back." for x in gone]
    return both, other, again or bool(other)


# ------------------------------------------------------------------ keeping both the same

def state(h) -> dict:
    """pending: the file could not be written yet. notices: warnings you have not closed."""
    r = h.con.execute("SELECT * FROM tracker WHERE id=1").fetchone()
    return {"seen": r["seen"], "written": json.loads(r["written"]), "pending": bool(r["pending"]), "notices": json.loads(r["notices"])}


def _keep(h, **values) -> None:
    with h.con:
        for column, value in values.items():
            h.con.execute(f"UPDATE tracker SET {column}=? WHERE id=1", (value if isinstance(value, (str, int)) else json.dumps(value, ensure_ascii=False),))


def dismiss(h) -> None:
    _keep(h, notices=[])


def _content(path: Path) -> tuple[bytes | None, float]:
    try:
        with open(path, "rb") as f:
            return f.read(), os.fstat(f.fileno()).st_mtime
    except FileNotFoundError:
        return None, 0.0


def _digest(raw: bytes | None) -> str:
    return "" if raw is None else hashlib.sha256(raw).hexdigest()


def sync(h, force: bool = False) -> dict:
    """Read your edits from the Excel file, then write it if anything changed. force: write it in any case.
    A file that is open in Excel is left as it is: pending is then True, and the next sync writes it."""
    with LOCK:
        path = path_for(h.path)
        again = force
        for _ in range(3):
            s = state(h)
            try:
                raw, when = _content(path)
            except OSError:                         # being saved right now, or open without sharing
                _keep(h, pending=1)
                return state(h)
            if raw is not None and _digest(raw) != s["seen"]:
                both, other, needed = _read(h, raw, when, s["written"])
                notices = both
                if other:
                    copy = _copy(path, raw)
                    more = [f"And {len(other) - _SHOWN} more."] if len(other) > _SHOWN else []
                    notices = [*both, *other[:_SHOWN], *more, f"Your file as it was is kept as {copy.name} in the tracker folder."]
                again = again or needed
                _keep(h, seen=_digest(raw), written=s["written"], notices=[*s["notices"], *(n for n in notices if n not in s["notices"])])
                s = state(h)
            rows = h.applications()
            new = {a["key"]: cells(a) for a in rows}
            same = raw is not None and not s["pending"] and list(new.items()) == list(s["written"].items())
            if not again and (same or raw is None and not rows):
                return s
            data = book(rows)
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(f".{uuid.uuid4().hex}.part")
            try:
                part.write_bytes(data)
                if _digest(_content(path)[0]) != _digest(raw):
                    continue                        # saved in Excel in this moment: read it first
                os.replace(part, path)
            except PermissionError:
                _keep(h, pending=1)
                return state(h)
            finally:
                with contextlib.suppress(OSError):
                    part.unlink(missing_ok=True)
            _keep(h, seen=_digest(data), written=new, pending=0)
            return state(h)
        _keep(h, pending=1)
        return state(h)


def _copy(path: Path, raw: bytes) -> Path:
    base = f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}"
    for n in range(1, 1000):
        copy = path.with_name(f"{base}{f'_{n}' if n > 1 else ''}{path.suffix}")
        with contextlib.suppress(FileExistsError), open(copy, "xb") as f:
            f.write(raw)
            return copy
    raise OSError("No free name for the copy of the tracker.")


def update(history: str | Path) -> None:
    """After a build. Whatever goes wrong here, the build is done and saved; the next sync tries again."""
    from .history import History
    try:
        h = History(history)
        try:
            if sync(h)["pending"]:
                say(f"{OPEN}.")
        finally:
            h.close()
    except Exception as e:                          # noqa: BLE001 (the tracker must never fail a run)
        say(f"Warning: the tracker was not updated ({type(e).__name__}: {e}).")
