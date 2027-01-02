import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import browser_hangs  # noqa: E402
import real_files  # noqa: E402
from resume_forge.llm import SKIPS  # noqa: E402
from windows_errors import (pytest_runtest_protocol, pytest_sessionfinish, pytest_sessionstart,  # noqa: E402, F401
                            pytest_terminal_summary)


# No test may change this computer's own history, logs, master, config or profile (tests/real_files.py). Programs that a test
# starts get the same guard through PYTHONPATH.
if not os.environ.get(real_files.LIST):
    os.environ[real_files.LIST] = os.path.join(tempfile.mkdtemp(prefix="rf_tests_"), "tries.txt")
    os.environ["PYTHONPATH"] = os.pathsep.join(x for x in (str(ROOT / "tests" / "guard"), os.environ.get("PYTHONPATH")) if x)
TRIES = Path(os.environ[real_files.LIST])
real_files.install()


SPEC = "resume_forge_spec.md"


def pytest_configure(config):
    config.pluginmanager.register(browser_hangs)


def tried() -> list[str]:
    return TRIES.read_text(encoding="utf-8").splitlines() if TRIES.exists() else []


@pytest.fixture(scope="session", autouse=True)
def session_folder(tmp_path_factory):
    """Never the project's folder: a job that outlives its test falls back to this one."""
    before, folder = os.getcwd(), tmp_path_factory.mktemp("session")
    shutil.copyfile(ROOT / SPEC, folder / SPEC)
    os.chdir(folder)
    yield folder
    os.chdir(before)
    if tried():                                 # also one after the last test of its file
        pytest.fail("Tests tried to change this computer's own files:\n" + "\n".join(tried()))


@pytest.fixture(autouse=True)
def own_folder(session_folder, tmp_path_factory, monkeypatch):
    """Every test starts in a folder of its own, so a relative path never leads to the real files. It holds only the
    spec, which the engine reads for its instructions."""
    before, folder = len(tried()), tmp_path_factory.mktemp("own")
    shutil.copyfile(session_folder / SPEC, folder / SPEC)
    monkeypatch.chdir(folder)
    monkeypatch.setattr("resume_forge.providers._in_windows", lambda name: "")      # no test picks up a real key
    desktop = folder / "Desktop"
    monkeypatch.setattr("resume_forge.web.desktop.folder", lambda: desktop)         # never yours: a shortcut there changes what Settings shows
    SKIPS.clear()                               # a provider that failed in another test is asked again
    yield
    (folder / SPEC).unlink(missing_ok=True)     # pytest keeps the folders of three runs
    if tried()[before:]:
        pytest.fail("This computer's own files must not change in a test:\n" + "\n".join(tried()[before:]))


def _sample_module():
    spec = importlib.util.spec_from_file_location("make_sample_resume", ROOT / "scripts" / "make_sample_resume.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def sample_mod():
    return _sample_module()


@pytest.fixture(scope="session")
def sample_docx(tmp_path_factory, sample_mod):
    return sample_mod.build(tmp_path_factory.mktemp("s") / "sample.docx")


@pytest.fixture(scope="session")
def sample_master(sample_docx):
    from resume_forge.convert import build_master, file_hash
    from resume_forge.extract import extract
    return build_master(extract(sample_docx), sample_docx.name, file_hash(sample_docx))


@pytest.fixture(scope="session")
def sample_jd():
    return (ROOT / "examples" / "sample_jd.txt").read_text(encoding="utf-8")
