"""One real browser tab for a test, driven through its debugging port: real clicks, keys and drags."""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

# Without these, a new profile's own chores (sync, updates) can hold a page back for many seconds.
QUIET = ("--disable-sync", "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
         "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
         "--disable-component-extensions-with-background-pages", "--no-default-browser-check", "--metrics-recording-only")


def browser() -> str | None:
    roots = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    names = (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")
    return next((str(p) for n in names for r in roots if r and (p := Path(r) / n).exists()), None)


class Hung(Exception):
    """The browser stopped responding. browser_hangs.py runs the test once more, in a fresh one."""


class Socket:
    """The little of a WebSocket that is needed: text both ways, on this computer."""

    def __init__(self, url: str):
        host, path = url.removeprefix("ws://").split("/", 1)
        self.s = socket.create_connection(host.split(":"), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        self.f = self.s.makefile("rb")
        while self.f.readline() not in (b"\r\n", b""):
            pass

    def send(self, message: dict) -> None:
        data, mask = json.dumps(message).encode(), os.urandom(4)
        size = bytes([0x80 | len(data)]) if len(data) < 126 else b"\xfe" + len(data).to_bytes(2, "big")
        self.s.sendall(b"\x81" + size + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))

    def read(self) -> dict:
        size = self.f.read(2)[1]
        size = int.from_bytes(self.f.read(2 if size == 126 else 8), "big") if size > 125 else size
        return json.loads(self.f.read(size))


MINE = """Get-CimInstance Win32_Process -Filter "Name='msedge.exe' or Name='chrome.exe'" |
  Where-Object { $_.CommandLine -and $_.CommandLine.Contains($env:RF_PROFILE) } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"""


def close_browser(profile: Path) -> None:
    """End only the browser with this temporary profile folder. Edge may have handed over to a process
    that was not started here, so it is found by the folder and not by its number."""
    subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", base64.b64encode(MINE.encode("utf-16-le")).decode()],
                   capture_output=True, env={**os.environ, "RF_PROFILE": str(profile)})


class Tab:
    """answer: what is said to "Leave this page?"; asked counts how often it came up."""

    def __init__(self, app, folder):
        import uvicorn
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
        threading.Thread(target=self.server.run, daemon=True).start()
        while not self.server.started:
            time.sleep(0.05)
        self.base = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"
        self.folder, self.n, self.asked, self.answer, self.dragged = folder / "browser", 0, 0, True, None
        subprocess.Popen([browser(), "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", *QUIET,
                                      f"--user-data-dir={self.folder}", "--remote-debugging-port=0", "--window-size=1100,1000", "--disable-lcd-text", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.socket = Socket(self._find())
        self.do("Page.enable")
        self.do("Input.setInterceptDrags", enabled=True)

    def _find(self) -> str:
        for _ in range(150):
            try:
                port = (self.folder / "DevToolsActivePort").read_text().split()[0]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5) as r:
                    return next(x["webSocketDebuggerUrl"] for x in json.load(r) if x["type"] == "page")
            except (OSError, IndexError, StopIteration):
                time.sleep(0.2)
        close_browser(self.folder)
        raise Hung("the browser did not start")

    def do(self, method: str, **params) -> dict:
        try:
            return self._do(method, params)
        except (OSError, IndexError) as e:      # no answer in time, or the connection is gone
            raise Hung(f"the browser stopped responding at {method} ({type(e).__name__})") from e

    def _do(self, method: str, params: dict) -> dict:
        self.n += 1
        mine = self.n
        self.socket.send({"id": mine, "method": method, "params": params})
        while True:
            m = self.socket.read()
            if m.get("method") == "Page.javascriptDialogOpening":
                self.asked += 1
                self.n += 1
                self.socket.send({"id": self.n, "method": "Page.handleJavaScriptDialog", "params": {"accept": self.answer}})
            elif m.get("method") == "Input.dragIntercepted":
                self.dragged = m["params"]["data"]
            elif m.get("id") == mine:
                assert "error" not in m, m
                return m["result"]

    def js(self, code: str):
        r = self.do("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in r, r["exceptionDetails"]
        return r["result"].get("value")

    def until(self, code: str) -> None:
        end = time.monotonic() + 15
        while not self.js(code):
            assert time.monotonic() < end, f"{code} never came at {self.js('location.pathname')}: {self.js('document.body.innerText.slice(0, 600)')}"
            time.sleep(0.03)

    def at(self, path: str) -> None:
        """Wait for a page (a regular expression for its path), with its fonts, so nothing moves any more."""
        self.until(f"document.readyState === 'complete' && new RegExp({json.dumps('^' + path + '$')}).test(location.pathname)")
        self.js("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(1)))))")

    def go(self, path: str) -> None:
        self.do("Page.navigate", url=self.base + path)
        self.at(path)

    def middle(self, q: str) -> tuple[float, float]:
        """The middle of an element, once it has stopped moving and nothing covers it."""
        return tuple(self.js(f"""(async () => {{ const e = document.querySelector({json.dumps(q)});
            for (let i = 0; i < 100; i++) {{
              e.scrollIntoView({{block: "center", behavior: "instant"}});
              await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const b = e.getBoundingClientRect(), x = b.x + b.width / 2, y = b.y + b.height / 2;
              if (e.contains(document.elementFromPoint(x, y))) return [x, y];
            }}
            throw new Error("covered: " + e.outerHTML.slice(0, 200)); }})()"""))

    def mouse(self, kind: str, x: float, y: float) -> None:
        self.do("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1, buttons=0 if kind == "mouseReleased" else 1)

    def click(self, q: str) -> None:
        x, y = self.middle(q)
        self.mouse("mousePressed", x, y)
        self.mouse("mouseReleased", x, y)

    def leave(self, q: str) -> None:
        """Click a link and wait for the question, or for the next page."""
        asked, here = self.asked, self.js("location.pathname")
        self.click(q)
        for _ in range(100):
            if self.js("location.pathname") != here or self.asked != asked:
                return
            time.sleep(0.03)

    def press(self, key: str) -> None:
        """One key, down and up: Tab, Enter, Escape, an arrow or a space."""
        code, number, text = {"Tab": ("Tab", 9, ""), "Enter": ("Enter", 13, "\r"), "Escape": ("Escape", 27, ""), " ": ("Space", 32, " "),
                              "ArrowDown": ("ArrowDown", 40, "")}[key]
        same = {"key": key, "code": code, "windowsVirtualKeyCode": number}
        self.do("Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", **same, **({"text": text} if text else {}))
        self.do("Input.dispatchKeyEvent", type="keyUp", **same)

    def type(self, text: str) -> None:
        self.do("Input.insertText", text=text)

    def drag(self, q: str, to: str) -> None:
        x, y = self.middle(q)
        self.mouse("mousePressed", x, y)
        self.mouse("mouseMoved", x, y - 6)
        self.mouse("mouseMoved", x, y - 12)
        assert self.dragged, "nothing was picked up"
        tx, ty = self.js(f"(() => {{ const b = document.querySelector({json.dumps(to)}).getBoundingClientRect(); return [b.x + 20, b.y + 4]; }})()")
        for kind in ("dragEnter", "dragOver", "dragOver", "drop"):
            self.do("Input.dispatchDragEvent", type=kind, x=tx, y=ty, data=self.dragged)
        self.mouse("mouseReleased", tx, ty)

    def close(self) -> None:
        self.server.should_exit = True
        close_browser(self.folder)
