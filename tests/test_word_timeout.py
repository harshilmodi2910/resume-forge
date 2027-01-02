"""Tests that use Microsoft Word stop after a time limit and fail with a clear message instead
of hanging the whole run. A fake converter stands in for Word here."""
from __future__ import annotations

import time

import pytest

from word_helper import WORD_TIMEOUT, TimedWord


class Slow:
    def __init__(self, start=0.0, convert=0.0, fail_start=False):
        if fail_start:
            raise RuntimeError("Word is not installed")
        time.sleep(start)
        self.wait = convert

    def convert(self, docx, pdf):
        time.sleep(self.wait)

    def close(self):
        pass

    def end_if_left(self):
        return False

    def release(self):
        pass

    def end_process(self):
        return True


def test_default_limit_is_120_seconds():
    assert WORD_TIMEOUT == 120


def test_slow_conversion_fails_clearly(tmp_path):
    conv = TimedWord(factory=lambda: Slow(convert=5), timeout=0.3)
    t0 = time.monotonic()
    with pytest.raises(pytest.fail.Exception) as err:
        conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
    assert time.monotonic() - t0 < 3
    msg = str(err.value)
    assert "did not convert a.docx to PDF within 0.3 s" in msg and "stopped" in msg


def test_slow_start_fails_clearly():
    with pytest.raises(pytest.fail.Exception) as err:
        TimedWord(factory=lambda: Slow(start=5), timeout=0.3)
    assert "did not start" in str(err.value)


def test_word_that_cannot_start_skips():
    with pytest.raises(pytest.skip.Exception):
        TimedWord(factory=lambda: Slow(fail_start=True), timeout=5)


def test_fast_conversion_passes(tmp_path):
    conv = TimedWord(factory=Slow, timeout=5)
    conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
    conv.close()
