"""The guard of conftest.py: no test can write to the real history, logs, master, config or profile, and every test starts in
its own empty folder. The tries here are stopped before anything changes, and use a list of their own."""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import real_files

ROOT = Path(__file__).resolve().parents[1]
OWN = ["history/history.db", "history/backups/new.db", "tracker/applications.xlsx", "logs/windows_errors_x.log", "master.json", "master_resume.docx", "config.yaml", "profile.yaml", "config.20260101_120000.yaml"]


@pytest.fixture
def tries(tmp_path, monkeypatch):
    """What the guard wrote down, away from the list that fails a test."""
    path = tmp_path / "tries.txt"
    monkeypatch.setenv(real_files.LIST, str(path))
    return lambda: path.read_text(encoding="utf-8").splitlines() if path.exists() else []


@pytest.mark.parametrize("name", OWN)
def test_writing_is_stopped_and_written_down(tries, tmp_path, name):
    real = ROOT / name
    before = real.stat() if real.exists() else None
    ways = [lambda: open(real, "a"), lambda: os.open(real, os.O_RDWR), lambda: os.replace(tmp_path / "x", real),
            lambda: real.unlink(), lambda: shutil.copyfile(ROOT / "README.md", real), lambda: sqlite3.connect(real),
            lambda: sqlite3.connect(f"file:{real.as_posix()}", uri=True)]
    (tmp_path / "x").write_text("x", encoding="utf-8")
    for n, way in enumerate(ways, 1):
        with pytest.raises(PermissionError, match="own history, logs, master, config or profile"):
            way()
        assert len(tries()) == n and real.name in tries()[-1]
    after = real.stat() if real.exists() else None
    assert (before and (before.st_size, before.st_mtime_ns)) == (after and (after.st_size, after.st_mtime_ns))


def test_reading_and_other_files_are_allowed(tries, tmp_path):
    assert (ROOT / "config.example.yaml").read_text(encoding="utf-8")
    if (ROOT / "history/history.db").exists():
        sqlite3.connect(f"file:{(ROOT / 'history/history.db').as_posix()}?mode=ro", uri=True).close()
    Path("master.json").write_text("{}", encoding="utf-8")                  # in this test's own folder
    sqlite3.connect(tmp_path / "history.db").close()
    sqlite3.connect(":memory:").close()
    assert tries() == [] and not real_files.real(ROOT / "config.example.yaml")


def test_a_job_that_outlives_its_folder_is_stopped_too(tries, monkeypatch):
    """The likely way the real history was upgraded on 2026-12-26: a relative path, once the test's folder was gone."""
    monkeypatch.chdir(ROOT)
    said = []

    def job():
        try:
            sqlite3.connect("history/history.db")
        except PermissionError as e:
            said.append(e)
    t = threading.Thread(target=job)
    t.start()
    t.join()
    assert said and len(tries()) == 1


def test_a_program_that_a_test_starts_is_guarded(tries):
    done = subprocess.run([sys.executable, "-c", "import sqlite3; sqlite3.connect('history/history.db')"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode and "PermissionError" in done.stderr and len(tries()) == 1


def test_a_test_that_tries_it_fails_even_if_the_error_is_swallowed(tmp_path):
    """A small suite of its own, with this conftest.py: the first test hides the error and still fails."""
    here = ROOT / "tests"
    (tmp_path / "conftest.py").write_text(
        f"import importlib.util, sys\nsys.path.insert(1, {str(here)!r})\n"
        f"spec = importlib.util.spec_from_file_location('outer', {str(here / 'conftest.py')!r})\n"
        "outer = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(outer)\n"
        "own_folder, session_folder = outer.own_folder, outer.session_folder\n", encoding="utf-8")
    (tmp_path / "test_it.py").write_text(
        f"def test_hides_it():\n    try:\n        open({str(ROOT / 'config.yaml')!r}, 'a')\n    except PermissionError:\n        pass\n\n"
        "def test_is_fine():\n    open('config.yaml', 'a').close()\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in (real_files.LIST, "PYTEST_CURRENT_TEST")}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert "2 errors" in done.stdout and "2 passed" in done.stdout and "test_hides_it" in done.stdout, done.stdout + done.stderr


def test_every_test_starts_in_its_own_folder():
    assert not Path.cwd().is_relative_to(ROOT) and [p.name for p in Path.cwd().iterdir()] == ["resume_forge_spec.md"]
