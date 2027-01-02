"""The time limit on Microsoft Word (config word_timeout_seconds). When it is reached the run
stops with a clear message, and only the Word process the tool itself started is closed."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import traceback
from types import SimpleNamespace

import pytest

from resume_forge.word import LimitedWord, WordConverter, WordTimeout


class FakeWord:
    pid = 4242

    def __init__(self, start=0.0, convert=0.0, close=0.0, user_documents=False):
        time.sleep(start)
        self.waits, self.user_documents = (convert, close), user_documents
        self.ended = self.closed = False
        self.thread, self.released = threading.get_ident(), []

    def convert(self, docx, pdf):
        time.sleep(self.waits[0])

    def close(self):
        time.sleep(self.waits[1])
        self.closed = True
        self.release()

    def release(self):
        self.released.append(threading.get_ident())

    def end_if_left(self, seconds=20):
        return False

    def end_process(self):
        self.ended = not self.user_documents
        return self.ended


def test_slow_conversion_stops_with_a_clear_message(tmp_path):
    word = FakeWord(convert=5)
    conv = LimitedWord(lambda: word, timeout=0.3)
    t0 = time.monotonic()
    with pytest.raises(WordTimeout) as err:
        conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
    assert time.monotonic() - t0 < 3 and word.ended
    msg = str(err.value)
    for part in ("a.docx", "0.3 seconds", "this tool started was closed", "No other Word window was touched",
                 "word_timeout_seconds"):
        assert part in msg
    conv.close()                                    # after a timeout there is nothing left to wait for


def test_word_holding_your_documents_is_left_open(tmp_path):
    conv = LimitedWord(lambda: FakeWord(convert=5, user_documents=True), timeout=0.3)
    with pytest.raises(WordTimeout) as err:
        conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
    assert "left open" in str(err.value) and "was closed" not in str(err.value)


def test_word_that_starts_too_late_is_closed_when_it_does():
    made = []

    def late():
        made.append(FakeWord(start=0.6))
        return made[0]
    with pytest.raises(WordTimeout) as err:
        LimitedWord(late, timeout=0.2)
    assert "did not start" in str(err.value)
    for _ in range(40):
        if made and made[0].closed:
            break
        time.sleep(0.05)
    assert made[0].closed


def test_slow_close_does_not_hang_or_fail_the_run():
    word = FakeWord(close=5)
    t0 = time.monotonic()
    LimitedWord(lambda: word, timeout=0.3).close()
    assert time.monotonic() - t0 < 3 and word.ended


def test_errors_from_word_come_through_unchanged(tmp_path):
    def broken():
        raise RuntimeError("Word is not installed")
    with pytest.raises(RuntimeError, match="not installed"):
        LimitedWord(broken, timeout=5)

    class Bad(FakeWord):
        def convert(self, docx, pdf):
            raise ValueError("bad file")
    with pytest.raises(ValueError, match="bad file"):
        LimitedWord(Bad, timeout=5).convert(tmp_path / "a.docx", tmp_path / "a.pdf")


def wait_for(done, seconds=5):
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        time.sleep(0.02)
    return done()


@pytest.mark.parametrize("yours", [False, True])
def test_after_a_timeout_the_thread_lets_go_of_word_and_ends(tmp_path, yours):
    """Windows allows only the thread that opened the connection to close it. A Word that holds
    your document is let go of, never quit."""
    word, before = FakeWord(convert=0.8, user_documents=yours), threading.active_count()

    def start():
        word.thread = threading.get_ident()
        return word
    conv = LimitedWord(start, timeout=0.2)
    with pytest.raises(WordTimeout):
        conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
    assert wait_for(lambda: word.released) and set(word.released) == {word.thread}
    assert not word.closed and wait_for(lambda: threading.active_count() <= before)


def test_an_error_does_not_keep_word_objects_alive(tmp_path):
    """An error remembers the functions it passed through, and with them their Word objects."""
    import weakref

    class Doc:
        pass
    seen = []

    class Bad(FakeWord):
        def convert(self, docx, pdf):
            doc = Doc()
            seen.append(weakref.ref(doc))
            try:
                doc.missing                         # this error keeps the object it is about
            except AttributeError:
                raise ValueError("bad file")
    conv = LimitedWord(Bad, timeout=5)
    with pytest.raises(ValueError, match="bad file") as err:
        conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
    assert seen[0]() is None and "in convert" in "".join(traceback.format_tb(err.value.__traceback__))
    conv.close()


def still_runs(pid: int) -> bool:
    """False once the process has ended. Windows can list an ended one for a minute while it clears
    it away, but then it already has an exit code."""
    import pywintypes
    import win32api
    import win32con
    import win32process
    if pid not in win32process.EnumProcesses():
        return False
    try:
        h = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except pywintypes.error:
        return pid in win32process.EnumProcesses()
    try:
        return win32process.GetExitCodeProcess(h) == win32con.STILL_ACTIVE
    finally:
        h.Close()


def test_still_runs_tells_a_live_process_from_an_ended_one():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    import subprocess
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    assert still_runs(p.pid)
    p.communicate(b"\n")
    assert not still_runs(p.pid)                # ended, though p still holds it


@pytest.fixture(params=[False, True], ids=["alone", "beside another connection"])
def shared_connection(request):
    """Another thread of this program may hold a shared Windows connection meanwhile."""
    if not request.param or sys.platform != "win32":
        yield
        return
    import ctypes
    ready, stop = threading.Event(), threading.Event()

    def hold():
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        ready.set()
        stop.wait(120)
        ctypes.windll.ole32.CoUninitialize()
    t = threading.Thread(target=hold, daemon=True)
    t.start()
    ready.wait(5)
    yield
    stop.set()
    t.join(5)


@pytest.mark.parametrize("ending", ["normal", "bad file", "timeout", "cannot start"])
def test_real_word_leaves_nothing_open(tmp_path, monkeypatch, shared_connection, ending):
    """Every Word object is released and the Windows connection closed, in Word's own thread."""
    from word_helper import timed_word
    timed_word().close()                            # skips here when Word is not available
    import ctypes

    import pythoncom
    from docx import Document
    docx = tmp_path / "a.docx"
    Document().save(docx)
    held, made, after = pythoncom._GetInterfaceCount(), [], []

    class Watched(WordConverter):
        def __init__(self):
            made.append(self)
            super().__init__()

        def convert(self, docx, pdf):
            if ending == "timeout":
                time.sleep(1.5)
            super().convert(docx, pdf)

        def release(self):
            super().release()
            kind, detail = ctypes.c_int(-1), ctypes.c_int(-1)  # is this thread still connected?
            code = ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind), ctypes.byref(detail)) & 0xFFFFFFFF
            after.append((code, kind.value, detail.value))
    if ending == "cannot start":
        import win32com.client

        def refuse(name):
            raise RuntimeError("Word cannot start")
        monkeypatch.setattr(win32com.client, "DispatchEx", refuse)
        with pytest.raises(RuntimeError, match="cannot start"):
            LimitedWord(Watched, timeout=60)
    else:
        conv = LimitedWord(Watched, timeout=60)
        if ending == "timeout":
            conv.timeout = 0.5
            with pytest.raises(WordTimeout):
                conv.convert(docx, tmp_path / "a.pdf")
        elif ending == "bad file":
            with pytest.raises(Exception, match="missing"):
                conv.convert(tmp_path / "missing.docx", tmp_path / "a.pdf")
        else:
            conv.convert(docx, tmp_path / "a.pdf")
            once = pythoncom._GetInterfaceCount()
            conv.convert(docx, tmp_path / "b.pdf")
            assert pythoncom._GetInterfaceCount() == once          # each document is let go of
        conv.close()
    assert wait_for(lambda: after), "the connection was not closed"
    # Closed: "not initialized", or only "implicit" because another thread holds a shared connection.
    # A connection of its own, as release() must close, would be kind 0 or 3.
    assert after[0][0] == 0x800401F0 or after[0] == (0, 1, 1), after
    assert made[0].word is None and wait_for(lambda: pythoncom._GetInterfaceCount() == held)
    if ending != "cannot start":
        assert wait_for(lambda: not still_runs(made[0].pid), 60), "Word is still open"


def test_a_timeout_never_falls_back_to_libreoffice(monkeypatch):
    from resume_forge import fit
    monkeypatch.setattr(fit, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(fit, "LibreOfficeConverter", lambda: pytest.fail("fell back to LibreOffice"))
    monkeypatch.setattr(fit, "WordConverter", lambda: FakeWord(start=3))
    with pytest.raises(WordTimeout):
        fit.make_converter("word", 0.2)


def test_the_limit_comes_from_config(tmp_path):
    from resume_forge.cli import load_config
    path = tmp_path / "c.yaml"
    path.write_text("summary: auto\n", encoding="utf-8")
    assert load_config(path)["word_timeout_seconds"] == 120
    path.write_text("word_timeout_seconds: 45\n", encoding="utf-8")
    assert load_config(path)["word_timeout_seconds"] == 45
    for bad in ("0", "-5", "soon", "true", ".nan", ".inf"):
        path.write_text(f"word_timeout_seconds: {bad}\n", encoding="utf-8")
        with pytest.raises(SystemExit, match="word_timeout_seconds"):
            load_config(path)


def test_real_word_only_our_process_is_closed(tmp_path):
    """A second Word stands in for yours: it must survive with its document open."""
    from word_helper import timed_word
    timed_word().close()                            # skips here when Word is not available
    import win32con
    import win32gui
    import win32process
    from resume_forge.word import _tagged_pid, _windows

    class Stuck(WordConverter):
        def convert(self, docx, pdf):
            time.sleep(20)
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    yours = win32com.client.DispatchEx("Word.Application")
    try:
        yours_pid = _tagged_pid(yours)
        yours.Documents.Add(Visible=False)
        conv = LimitedWord(Stuck, timeout=60)
        ours_pid = conv.conv.pid
        assert ours_pid and ours_pid != yours_pid
        conv.timeout = 0.5
        with pytest.raises(WordTimeout, match="was closed"):
            conv.convert(tmp_path / "a.docx", tmp_path / "a.pdf")
        for _ in range(50):
            if ours_pid not in win32process.EnumProcesses():
                break
            time.sleep(0.1)
        assert ours_pid not in win32process.EnumProcesses()
        assert yours_pid in win32process.EnumProcesses() and yours.Documents.Count == 1
    finally:
        yours.Documents(1).Close(SaveChanges=0)
        windows, yours = _windows(yours_pid), None              # let go first, then close (see word.py)
        pythoncom.CoUninitialize()
        for w in windows:
            win32gui.PostMessage(w, win32con.WM_CLOSE, 0, 0)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("case, ended", [("lingers", True), ("leaves by itself", False), ("shows your document", False)])
def test_a_word_that_lingers_after_closing_is_ended(monkeypatch, case, ended):
    """Closing asks Word to leave. If our own process is still there later, it is ended, unless it
    shows a document of yours."""
    import win32api
    import win32con
    from resume_forge import word
    p = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({0 if case == 'leaves by itself' else 30})"])
    try:
        conv = WordConverter.__new__(WordConverter)
        conv.pid = p.pid
        conv.handle = win32api.OpenProcess(win32con.PROCESS_TERMINATE | win32con.SYNCHRONIZE, False, p.pid)
        monkeypatch.setattr(word, "_shows_a_document", lambda pid: case == "shows your document")
        assert conv.end_if_left(5 if case == "leaves by itself" else 0.5) is ended
        if case == "shows your document":
            assert p.poll() is None
        else:
            assert p.wait(5) == (1 if ended else 0)
    finally:
        p.kill()


def test_closing_does_not_wait_for_word_to_leave():
    done = threading.Event()

    class Lingers(FakeWord):
        def end_if_left(self, seconds=20):
            done.wait(5)
            return True
    conv = LimitedWord(Lingers, timeout=3)
    start = time.monotonic()
    conv.close()
    assert time.monotonic() - start < 2
    done.set()
