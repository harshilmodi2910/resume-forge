"""History backups and Restore, and the logs to read. Clearing the cache is in cache.py.

Copies are made with SQLite's own backup, so one made while the history is in use is still whole.
Only files whose name fits OURS are ever removed, and only the ones after the newest KEEP."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from .history import MIGRATIONS, History
from .privacy import hide_keys

KEEP = 10
WAIT = 10                       # seconds to wait for another program that uses the history
OURS = re.compile(r"history_backup_(\d{8}_\d{6})(?:_(\d+))?\.db")
UPDATE = re.compile(r"history_(\d{8}_\d{6})_version\d+\.db")       # made before an update, never removed
LOG = re.compile(r"\d{8}_\d{6}_[\w.\-]+\.json|ui\.log")
MAX_LOGS = 40
MAX_SHOWN = 300_000             # bytes of one log
LOCK = threading.RLock()


class Problem(Exception):
    """What went wrong, in words for the page."""


def _copy(source: Path, target: Path) -> None:
    """One SQLite file into another, whole or not at all."""
    end = time.monotonic() + WAIT

    def look(*_):
        if time.monotonic() > end:
            raise Problem("The history is in use by another program. Nothing was changed. Try again in a moment.")
    a = sqlite3.connect(str(source), timeout=0.1)
    try:
        b = sqlite3.connect(str(target), timeout=0.1)
        try:
            a.backup(b, progress=look)
        finally:
            b.close()
    finally:
        a.close()


def _check(path: Path) -> int:
    """How many runs it holds. Problem when it is damaged, not a history, or from a newer version."""
    try:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise Problem("This file is damaged.")
            if con.execute("PRAGMA user_version").fetchone()[0] > max(v for v, _ in MIGRATIONS):
                raise Problem("This file is from a newer version of resume-forge.")
            con.execute("SELECT id, content FROM masters LIMIT 1").fetchone()
            return con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        if "locked" in str(e):
            raise Problem("The history is in use by another program. Nothing was changed. Try again in a moment.") from None
        raise Problem("This file is not a history of resume-forge.") from None
    except sqlite3.DatabaseError:
        raise Problem("This file is damaged.") from None


def _age(name: str) -> tuple[str, int]:
    found = OURS.fullmatch(name)
    return found[1], int(found[2] or 1)


def _new_name(folder: Path, kind: str) -> Path:
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    return next(p for n in range(1, 1000) if not (p := folder / f"history_{kind}_{stamp}{f'_{n}' if n > 1 else ''}.db").exists())


def _remove_old(folder: Path, made: str = "") -> None:
    """Our own backups after the newest ones. The one just made always stays."""
    mine = [p for p in folder.iterdir() if OURS.fullmatch(p.name) and p.is_file() and not p.is_symlink()]
    mine.sort(key=lambda p: (p.name == made, _age(p.name)), reverse=True)
    for p in mine[KEEP:]:
        try:
            p.unlink()
        except OSError:                 # open elsewhere: the next backup removes it
            pass


def back_up(history: str | Path, folder: str | Path, remove_old: bool = True) -> str:
    """A checked copy in the folder. Returns its name. Old ones go only after it is in place."""
    history, folder = Path(history), Path(folder)
    if not history.exists():
        raise Problem("There is no history yet, so there is nothing to back up.")
    with LOCK:
        part = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            new = _new_name(folder, "backup")
            part = new.with_name(new.name + ".part")
            _copy(history, part)
            _check(part)
            os.rename(part, new)
        except sqlite3.Error as e:
            raise Problem(f"The backup could not be made ({e}).") from None
        except OSError as e:
            raise Problem(f"The backup folder can't be used ({e.strerror or type(e).__name__}).") from None
        finally:
            if part:
                part.unlink(missing_ok=True)
        if remove_old:
            _remove_old(folder, new.name)
        return new.name


def backups(folder: str | Path) -> list[dict]:
    """The copies in the folder, newest first, each opened and checked."""
    out = []
    try:
        files = [p for p in Path(folder).iterdir() if p.is_file()]
    except OSError:
        return out
    for p in files:
        found = OURS.fullmatch(p.name) or UPDATE.fullmatch(p.name)
        if not found:
            continue
        try:
            made = datetime.strptime(found[1], "%Y%m%d_%H%M%S")
        except ValueError:
            continue
        try:
            runs, problem = _check(p), ""
        except Problem as e:
            runs, problem = None, str(e)
        out.append({"name": p.name, "made": made, "size": p.stat().st_size, "runs": runs, "problem": problem,
                    "before_update": not OURS.fullmatch(p.name)})
    return sorted(out, key=lambda b: (b["made"], b["name"]), reverse=True)


def chosen(folder: str | Path, name: str) -> dict:
    found = next((b for b in backups(folder) if b["name"] == name), None)
    if found is None:
        raise Problem("This backup is not in the folder.")
    if found["problem"]:
        raise Problem(f"{found['problem']} It can't be restored.")
    return found


def restore(history: str | Path, folder: str | Path, name: str) -> str:
    """Put a backup in place of the history, after backing that up. Returns the name of that copy."""
    history, folder = Path(history), Path(folder)
    with LOCK:
        source = folder / chosen(folder, name)["name"]
        damaged = kept = ""
        if history.exists():
            try:
                _check(history)
            except Problem as e:
                if "in use" in str(e):
                    raise
                damaged = str(e)
        try:
            if damaged:                             # SQLite can't copy it, so the file is kept as it is
                kept = _new_name(folder, "damaged").name
                shutil.copyfile(history, folder / kept)
            elif history.exists():
                kept = back_up(history, folder, remove_old=False)
            history.parent.mkdir(parents=True, exist_ok=True)
            if damaged:
                part = history.with_name(history.name + ".part")
                try:
                    _copy(source, part)
                    os.replace(part, history)
                finally:
                    part.unlink(missing_ok=True)
            else:
                _copy(source, history)
            History(history).close()                # brings a copy from an older version up to date
        except sqlite3.Error as e:
            raise Problem(f"The backup could not be restored ({e}).") from None
        except OSError as e:
            raise Problem(f"The backup could not be restored ({e.strerror or type(e).__name__}).") from None
        _remove_old(folder, kept)
        return kept


def run_count(history: str | Path) -> int | None:
    try:
        return _check(Path(history)) if Path(history).exists() else 0
    except Problem:
        return None


def in_onedrive(folder: str | Path) -> bool:
    """Files there are copied to the cloud. Also true for a Desktop that OneDrive keeps."""
    path = os.path.normcase(os.path.realpath(folder))
    roots = [os.path.normcase(os.path.realpath(r)) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if (r := os.environ.get(k))]
    return any(path == r or path.startswith(r + os.sep) for r in roots) or \
        any(re.match(r"onedrive($| - )", part, re.I) for part in Path(path).parts)


# ------------------------------------------------------------------ logs

def logs(folder: str | Path) -> list[dict]:
    """The newest logs. Only files with the names this program gives them."""
    try:
        files = [(p, p.stat()) for p in Path(folder).iterdir() if LOG.fullmatch(p.name) and p.is_file()]
    except OSError:
        return []
    files.sort(key=lambda x: (x[1].st_mtime, x[0].name), reverse=True)
    return [{"name": p.name, "made": datetime.fromtimestamp(s.st_mtime), "size": s.st_size} for p, s in files[:MAX_LOGS]]


def read_log(folder: str | Path, name: str) -> tuple[str, bool]:
    """(the text, True when only its end is shown). A provider's error can repeat a key, so those are hidden."""
    path = Path(folder) / name
    if not LOG.fullmatch(name) or not path.is_file():
        raise LookupError("There is no such log.")
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - MAX_SHOWN))
        raw = f.read()
    cut = size > MAX_SHOWN
    text = (raw.split(b"\n", 1)[-1] if cut else raw).decode("utf-8", errors="replace")
    return hide_keys(text), cut
