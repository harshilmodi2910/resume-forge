"""No test may write to this computer's own history, logs, master, config or profile.

An audit hook sees every file and database that Python opens, renames or deletes, also in a thread that outlives its
test, and in each Python program that a test starts (tests/guard/sitecustomize.py). A try is stopped, and written to
a list; conftest.py then fails the test, also when the error itself was swallowed. Reading is allowed."""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.normcase(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
LIST = "RESUME_FORGE_REAL_FILES"            # the environment variable with the path of the list
_OWN = re.compile(r"(?:master|config|profile)[^/\\]*\.(?:json|yaml|yml|docx|pdf)$", re.I)
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# event: which of its arguments are files that change
_CHANGES = {"os.rename": (0, 1), "os.remove": (0,), "os.truncate": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.link": (1,),
            "os.symlink": (1,), "shutil.copyfile": (1,), "shutil.move": (0, 1), "shutil.rmtree": (0,), "_winapi.CopyFile2": (1,)}
_installed = False


def real(path) -> bool:
    """Is this the real history, tracker or logs folder, or a file in it, or the real master, config or profile (or a copy beside it)?"""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False                        # a number: a file that is already open
    full = os.path.normcase(os.path.realpath(os.fsdecode(path)))
    folder, name = os.path.split(full)
    folders = [os.path.join(ROOT, name) for name in ("history", "tracker", "logs")]
    return any(full == x or full.startswith(x + os.sep) for x in folders) or \
        folder == ROOT and ".example." not in name and _OWN.match(name) is not None


def _database(name) -> str:
    """The file a database is opened at for writing, or ""."""
    text = os.fsdecode(name) if isinstance(name, (str, bytes, os.PathLike)) else ""
    if text.startswith("file:"):
        path, _, how = text[5:].partition("?")
        from urllib.parse import unquote
        return "" if "mode=ro" in how else unquote(path)
    return "" if text == ":memory:" else text


def _hook(event, args) -> None:
    if event == "open":
        path, mode, flags = args
        if not (set("wax+") & set(mode) if isinstance(mode, str) else flags & _WRITES):
            return
        paths = (path,)
    elif event == "sqlite3.connect":
        paths = (_database(args[0]),)
    elif event in _CHANGES:
        paths = [args[i] for i in _CHANGES[event] if i < len(args)]
    else:
        return
    to = os.environ.get(LIST)
    for path in paths:
        if to and path and real(path):
            line = f"{os.environ.get('PYTEST_CURRENT_TEST', 'outside a test')}: {event} {os.path.basename(os.fsdecode(path))}\n"
            fd = os.open(to, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
            os.write(fd, line.encode())
            os.close(fd)
            raise PermissionError("A test tried to change this computer's own history, logs, master, config or profile: " + line.strip())


def install() -> None:
    global _installed
    if not _installed:
        _installed = True
        sys.addaudithook(_hook)
