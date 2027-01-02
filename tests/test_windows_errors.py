"""Windows error messages printed during tests are kept in a temporary folder, never in logs/, with the test they came from.

A Windows error that Word or another program link raises and handles itself fails no test, so it
is easy to miss. Here a made-up test raises one the same way, in a pytest of its own."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def run_pytest(folder, body):
    (folder / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (folder / "conftest.py").write_text(f"import sys\nsys.path.insert(0, {str(TESTS)!r})\n"
                                        "from windows_errors import *\n", encoding="utf-8")
    (folder / "test_made_up.py").write_text(body, encoding="utf-8")
    temp = folder / "temp"
    temp.mkdir()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(folder)], cwd=folder,
                       env={**os.environ, "TMP": str(temp), "TEMP": str(temp)},
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert not (folder / "logs").exists()
    return r, sorted(temp.rglob("windows_errors_*"))


def test_an_error_is_kept_with_its_text_and_its_test(tmp_path):
    r, logs = run_pytest(tmp_path, """import ctypes

def test_quiet():
    pass

def test_noisy():
    try:
        ctypes.windll.kernel32.RaiseException(0x800706be, 0, 0, None)
    except OSError:
        pass
""")
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(logs) == 1, logs
    text = logs[0].read_text(encoding="utf-8")
    assert "test_made_up.py::test_noisy" in text and "test_quiet" not in text
    assert "Windows fatal exception: code 0x800706be" in text and "in test_noisy" in text      # the full text
    assert "remote procedure call failed" in text.lower()                                       # what the code means
    assert "test_made_up.py::test_noisy" in r.stdout and str(logs[0]) in r.stdout               # and it says so


def test_nothing_is_written_when_nothing_happens(tmp_path):
    r, logs = run_pytest(tmp_path, "def test_quiet():\n    pass\n")
    assert r.returncode == 0 and logs == [] and "Windows error" not in r.stdout
