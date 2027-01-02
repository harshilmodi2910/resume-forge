"""requirements.txt names one version of every package: the one that is installed here and passes these tests. A new
version comes in only by changing the file and running the tests again."""
from __future__ import annotations

import re
import sys
from importlib.metadata import version
from pathlib import Path

LINES = [line.split("#")[0].strip() for line in (Path(__file__).resolve().parents[1] / "requirements.txt").read_text(encoding="utf-8").splitlines()]


def test_every_version_is_pinned_to_the_one_these_tests_run_with():
    wrong = []
    for line in filter(None, LINES):
        pin = re.fullmatch(r"([\w.-]+)==([\w.]+)(; sys_platform == \"win32\")?", line)
        if not pin or (sys.platform == "win32" or not pin[3]) and version(pin[1]) != pin[2]:
            wrong.append(line)
    assert len([x for x in LINES if x]) > 10 and not wrong
