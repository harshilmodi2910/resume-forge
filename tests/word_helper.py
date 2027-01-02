"""Microsoft Word for tests, with the engine's own time limit (resume_forge/word.py).

On a timeout the test fails with the engine's message, and only the Word process the test
started is closed. If Word cannot start at all, the test is skipped."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from resume_forge.word import LimitedWord, WordConverter, WordTimeout

WORD_TIMEOUT = 120     # seconds


class TimedWord:
    """Word with a time limit: convert(docx, pdf) and close(), like WordConverter."""

    def __init__(self, factory=WordConverter, timeout: float = WORD_TIMEOUT):
        try:
            self.word = LimitedWord(factory, timeout)
        except WordTimeout as e:
            pytest.fail(str(e), pytrace=False)
        except Exception as e:      # Word not installed or cannot start
            pytest.skip(f"Microsoft Word is not available: {e}")

    def convert(self, docx: Path, pdf: Path) -> None:
        try:
            self.word.convert(docx, pdf)
        except WordTimeout as e:
            pytest.fail(str(e), pytrace=False)

    def close(self) -> None:
        self.word.close()


def timed_word() -> TimedWord:
    """Word for a layout test: skipped in CI and off Windows, limited to WORD_TIMEOUT."""
    if os.environ.get("CI"):
        pytest.skip("layout tests need Microsoft Word; skipped in CI")
    if sys.platform != "win32":
        pytest.skip("Microsoft Word is not available on this platform")
    return TimedWord()
