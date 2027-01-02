"""Keeps the full text of "Windows fatal exception" messages printed during tests.

Python's faulthandler prints one whenever Windows raises an error inside the process, even when
Windows or Word then handles it and no test fails. They go to windows_errors_<time>_<pid>.log in a folder of their own
in the computer's temporary folder, never in logs/, with the test that was running and what the
code means, and the end of the test run names the file. If Python itself is stopped, the .raw file beside it still holds the text."""
from __future__ import annotations

import ctypes
import faulthandler
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

_CODE = re.compile(r"Windows fatal exception: (?:code (0x[0-9a-fA-F]+)|(.+))")


class Recorder:
    def __init__(self, folder):
        name = f"windows_errors_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}"
        folder.mkdir(exist_ok=True)
        self.log, self.raw = folder / f"{name}.log", folder / f"{name}.raw"
        self.file = self.raw.open("wb", buffering=0)
        self.read, self.seen = 0, []
        faulthandler.enable(file=self.file)

    def keep(self, where: str) -> None:
        """Move what was printed since the last call into the log, with where it came from."""
        text = self.raw.read_bytes()[self.read:]
        if not text:
            return
        self.read += len(text)
        text = text.decode("utf-8", "replace")
        codes = []
        for code, name in _CODE.findall(text):
            codes.append(f"{code} ({ctypes.FormatError(ctypes.c_int32(int(code, 16)).value).strip()})" if code else name.strip())
        what = ", ".join(dict.fromkeys(codes)) or "no code given"
        with self.log.open("a", encoding="utf-8") as f:
            f.write(f"=== {datetime.now():%Y-%m-%d %H:%M:%S}\nFrom: {where}\nError: {what}\n\n{text.strip()}\n\n")
        self.seen.append(f"{where}: {what}")

    def close(self) -> None:
        self.keep("after the last test")
        faulthandler.enable(file=sys.__stderr__)       # never leave it writing to a closed file
        self.file.close()
        self.raw.unlink(missing_ok=True)


_recorder = pytest.StashKey[Recorder]()


@pytest.hookimpl(trylast=True)
def pytest_sessionstart(session):
    if sys.platform == "win32":
        session.config.stash[_recorder] = Recorder(Path(tempfile.gettempdir()) / "resume_forge_test_logs")


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item):
    result = yield
    if r := item.config.stash.get(_recorder, None):
        r.keep(item.nodeid)
    return result


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    if r := session.config.stash.get(_recorder, None):
        r.close()


def pytest_terminal_summary(terminalreporter, config):
    r = config.stash.get(_recorder, None)
    if r and r.seen:
        terminalreporter.section("Windows error messages")
        for line in r.seen:
            terminalreporter.write_line(line)
        terminalreporter.write_line(f"Full text: {r.log}")
