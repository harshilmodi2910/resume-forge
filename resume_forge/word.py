"""Microsoft Word for .docx -> PDF, with a time limit.

A Word call can block forever (a hidden dialog, a stuck WINWORD.EXE). LimitedWord runs Word in
its own thread and waits at most `timeout` seconds for it to start and for each file. When the
limit is reached it ends only the Word process this tool started: that process is found by a
unique caption the tool gives it, and held by a handle, so no other Word can be ended by
mistake. If your own document was opened in that same process, it is left open.

Windows ties the connection to Word to the thread that opened it. That thread releases each
document after its file, and Word and the connection when the work ends: normally, after an
error, or after a timeout once the stuck call returns. A Word that is still there 20 seconds after
it was closed is ended, under the same rule: only our own process, never one with your document."""
from __future__ import annotations

import queue
import threading
import traceback
import uuid
from pathlib import Path


LEAVE_SECONDS = 20      # how long Word may take to exit after it was closed


class PdfError(Exception):
    pass


class WordTimeout(PdfError):
    pass


def _tagged_pid(word) -> int | None:
    """The process id of this Word: the window that carries the caption set here, or None."""
    import win32gui
    import win32process
    tag = f"resume-forge-{uuid.uuid4().hex}"
    word.Caption = tag
    pids: set[int] = set()

    def look(hwnd, _):
        if tag in win32gui.GetWindowText(hwnd):
            pids.add(win32process.GetWindowThreadProcessId(hwnd)[1])
    win32gui.EnumWindows(look, None)
    return pids.pop() if len(pids) == 1 else None


def _windows(pid: int) -> list[int]:
    """The main windows of this Word process, hidden ones too."""
    import win32gui
    import win32process
    found = []

    def look(hwnd, _):
        if win32gui.GetClassName(hwnd) == "OpusApp" and win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
            found.append(hwnd)
    win32gui.EnumWindows(look, None)
    return found


def _shows_a_document(pid: int) -> bool:
    """True if this Word process has a visible document window. Ours never does, so it is yours."""
    import win32gui
    return any(win32gui.IsWindowVisible(w) for w in _windows(pid))


class WordConverter:
    name = "Microsoft Word"

    def __init__(self):
        import pythoncom
        import win32com.client
        self.word = self.pid = self.handle = None
        pythoncom.CoInitialize()
        self.connected = True
        try:
            self.word = win32com.client.DispatchEx("Word.Application")
            self.word.Visible = False
            self.word.DisplayAlerts = 0
        except BaseException:
            self.close()
            raise
        try:
            import win32api
            import win32con
            self.pid = _tagged_pid(self.word)
            if self.pid:
                self.handle = win32api.OpenProcess(win32con.PROCESS_TERMINATE | win32con.SYNCHRONIZE, False,
                                                   self.pid)
        except Exception:                   # then a stuck Word is left open, never guessed at
            self.handle = None

    def convert(self, docx: Path, pdf: Path) -> None:
        doc = self.word.Documents.Open(str(docx.resolve()), ReadOnly=True, AddToRecentFiles=False,
                                       ConfirmConversions=False, Visible=False)
        try:
            # 17 = wdExportFormatPDF; text stays selectable
            doc.ExportAsFixedFormat(str(pdf.resolve()), 17, OpenAfterExport=False,
                                    OptimizeFor=0, IncludeDocProps=True, DocStructureTags=True)
        finally:
            try:
                doc.Close(SaveChanges=0)
            finally:
                doc = None

    def close(self):
        """Let go of Word, then close it. Only in the thread that made this converter.

        In this order because Quit() first leaves Windows talking to a Word that is already
        exiting (error 0x800706be, "The remote procedure call failed")."""
        try:
            windows = _windows(self.pid) if self.pid else []
            if windows:
                import win32con
                import win32gui
                yours = _shows_a_document(self.pid)
                self.release()
                for w in windows if not yours else ():
                    win32gui.PostMessage(w, win32con.WM_CLOSE, 0, 0)
            elif self.word is not None:     # its window was not found: the only way left
                self.word.Quit()
        except Exception:
            pass
        self.release()

    def release(self):
        """Let go of Word without quitting it, and close the Windows connection, once."""
        self.word = None                    # before the connection closes, never after
        if self.connected:
            import pythoncom
            self.connected = False
            pythoncom.CoUninitialize()

    def end_if_left(self, seconds: float = LEAVE_SECONDS) -> bool:
        """After close(): end our process if it is still there after `seconds`. Word can stay on,
        hidden and empty, for minutes."""
        if self.handle is None:
            return False
        import win32event
        if win32event.WaitForSingleObject(self.handle, int(seconds * 1000)) != win32event.WAIT_TIMEOUT:
            return False
        return self.end_process()

    def end_process(self) -> bool:
        """End the process this converter started. False if it can't be done safely."""
        try:
            if self.handle is None or _shows_a_document(self.pid):
                return False
            import win32api
            win32api.TerminateProcess(self.handle, 1)
            return True
        except Exception:
            return False


def _forget_objects(error: BaseException) -> None:
    """An error keeps the variables of every function it passed through, Word objects included,
    and an AttributeError the object it was about. Drop them here, in Word's own thread, or the
    garbage collector does it later in any thread; the error still says where it happened."""
    todo, seen = [error], set()
    while todo:
        e = todo.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        traceback.clear_frames(e.__traceback__)
        if isinstance(e, AttributeError):
            e.obj = None
        todo += [e.__cause__, e.__context__]


class LimitedWord:
    """A converter with a time limit: convert(docx, pdf) and close(), like WordConverter."""
    name = WordConverter.name

    def __init__(self, factory=WordConverter, timeout: float = 120):
        self.timeout = float(timeout)
        self.conv = None
        self.gave_up = False
        self._lock = threading.Lock()
        self._jobs: queue.Queue = queue.Queue()
        self._results: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, args=(factory,), daemon=True).start()
        self._wait("start")

    def _run(self, factory) -> None:
        try:
            conv = factory()
        except Exception as e:              # Word is not installed or cannot start
            _forget_objects(e)
            self._results.put(e)
            return
        with self._lock:
            self.conv, late = conv, self.gave_up
        if late:                            # started after the limit: close it, nobody is waiting
            conv.close()
            return
        self._results.put(None)
        while (job := self._jobs.get()) is not None:
            error = None
            try:
                conv.convert(*job)
            except Exception as e:
                _forget_objects(e)
                error = e
            if self.gave_up:                # stopped at the limit: Word was ended, or holds your document
                conv.release()
                return
            self._results.put(error)
        conv.close()
        self._results.put(None)             # nobody waits for the rest
        conv.end_if_left()

    def _wait(self, what: str) -> None:
        try:
            error = self._results.get(timeout=self.timeout)
        except queue.Empty:
            with self._lock:
                self.gave_up = True
                conv = self.conv
            if conv is None:
                closed = "No Word process was closed. If this one starts later, the tool closes it."
            elif conv.end_process():
                closed = "The Word process this tool started was closed. No other Word window was touched."
            else:
                closed = ("The Word process this tool started was left open, because it could not be closed "
                          "safely (it may hold a document of yours). No Word window was touched.")
            raise WordTimeout(
                f"Microsoft Word did not {what} within {self.timeout:g} seconds, so this run was stopped. "
                f"{closed} Try again, or set a higher word_timeout_seconds in config.yaml.") from None
        if error is not None:
            raise error

    def convert(self, docx: Path, pdf: Path) -> None:
        if self.gave_up:
            raise WordTimeout("Microsoft Word was stopped earlier in this run. Start the run again.")
        self._jobs.put((docx, pdf))
        self._wait(f"convert {Path(docx).name} to PDF")

    def close(self) -> None:
        if self.gave_up:
            return
        self._jobs.put(None)
        try:
            self._wait("close")
        except WordTimeout:                 # the files are done; only closing was slow
            pass
