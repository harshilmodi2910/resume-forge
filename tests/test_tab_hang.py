"""A browser that stops responding is replaced by a fresh one, and the test it happened in runs once more, so one hang
fails neither that test nor the ones after it. A test that hangs every time still fails."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import tab as tabs

TESTS = Path(__file__).resolve().parent


class Silent:
    """A connection to a browser that no longer answers."""

    def __init__(self, error):
        self.error = error

    def send(self, message):
        pass

    def read(self):
        raise self.error


@pytest.mark.parametrize("error", [TimeoutError("timed out"), ConnectionResetError(), OSError("cannot read from timed out object"), IndexError("closed")])
def test_every_way_a_browser_goes_silent_is_a_hang(error):
    t = tabs.Tab.__new__(tabs.Tab)
    t.n, t.socket = 0, Silent(error)
    with pytest.raises(tabs.Hung, match="Page.enable"):
        t.do("Page.enable")


def run_pytest(folder, body):
    (folder / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (folder / "conftest.py").write_text(f"import sys\nsys.path.insert(0, {str(TESTS)!r})\nimport browser_hangs\n\n"
                                        "def pytest_configure(config):\n    config.pluginmanager.register(browser_hangs)\n", encoding="utf-8")
    (folder / "test_made_up.py").write_text(body, encoding="utf-8")
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(folder)], cwd=folder,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


def test_the_test_it_happened_in_runs_once_more_with_a_fresh_browser(tmp_path):
    r = run_pytest(tmp_path, """import pytest
from tab import Hung
made, closed = [], []

@pytest.fixture(scope="module")
def shared():
    made.append(1)
    yield len(made)                     # the first browser goes silent, the second one works
    closed.append(1)

def test_before(shared):
    assert shared == 1

def test_hangs_once(shared):
    if shared == 1:
        raise Hung("silent")

def test_after_it(shared):
    assert shared == 2 and closed == [1]
""")
    assert r.returncode == 0 and "3 passed" in r.stdout, r.stdout + r.stderr
    assert "test_made_up.py::test_hangs_once" in r.stdout and "ran again" in r.stdout           # and it says so


def test_a_browser_that_does_not_start_is_tried_once_more(tmp_path):
    r = run_pytest(tmp_path, """import pytest
from tab import Hung
made = []

@pytest.fixture(scope="module")
def shared():
    made.append(1)
    if len(made) == 1:
        raise Hung("did not start")

def test_one(shared):
    pass
""")
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout + r.stderr


def test_a_test_that_always_hangs_fails_and_any_other_failure_is_not_repeated(tmp_path):
    r = run_pytest(tmp_path, """from tab import Hung
hung, wrong = [], []

def test_hangs():
    hung.append(1)
    raise Hung("silent")

def test_wrong():
    wrong.append(1)
    assert False

def test_how_often():
    assert (hung, wrong) == ([1, 1], [1])
""")
    assert "2 failed, 1 passed" in r.stdout, r.stdout + r.stderr
