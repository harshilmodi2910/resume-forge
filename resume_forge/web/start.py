"""Starting without a terminal: what the desktop shortcut runs (pythonw -m resume_forge.web.start).

There is no window, so messages go to logs/ui.log and a failed start shows a small message. If
resume-forge is already running, only its page is opened. This file imports nothing outside
Python itself at the top, so even a broken installation can say what is wrong."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:12]    # tells two copies apart, not a path
HOST = "127.0.0.1"
PORT, MORE_PORTS = 8000, 10
MAX_LOG = 1_000_000


def is_ours(port: int, seconds: float = 0) -> bool:
    """Whether this copy of resume-forge answers there. Waits that long for one that is starting."""
    end = time.monotonic() + seconds
    while True:
        con = http.client.HTTPConnection(HOST, port, timeout=2)
        try:
            con.request("GET", "/ping")
            return json.loads(con.getresponse().read(500)) == {"app": "resume-forge", "folder": FOLDER}
        except (http.client.HTTPException, ValueError):
            return False                        # something else is there
        except OSError:                         # nobody answers yet. Windows needs about 2 seconds to refuse, so a try can time out first
            if time.monotonic() >= end:
                return False
            time.sleep(0.2)
        finally:
            con.close()


def reserve(port: int, more: int = 0, wait: float = 8) -> tuple[socket.socket | None, int]:
    """(a socket on the first free port, its number), or (None, port) where we already run.
    Taking the port here, and not checking first, keeps two quick double-clicks apart."""
    for p in range(port, port + more + 1):
        s = socket.socket()
        try:
            s.bind((HOST, p))
            return s, p
        except OSError:
            s.close()
        if is_ours(p, wait):
            return None, p
    raise SystemExit(f"Port {port} is already in use. Try: python -m resume_forge ui --port {port + 1}")


def trim(log: Path) -> None:
    """Keep the newest part of a long log."""
    if log.exists() and log.stat().st_size > MAX_LOG:
        log.write_bytes(log.read_bytes()[-MAX_LOG // 4:].split(b"\n", 1)[-1])


def message_box(text: str) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "resume-forge", 0x10)


def run() -> None:
    from ..cli import open_config
    from .app import serve
    cfg, problem = open_config("config.yaml")
    serve(cfg, port=PORT, more_ports=MORE_PORTS, problem=problem)


def main() -> int:
    log = ROOT / "logs" / "ui.log"
    from ..privacy import KeylessLog, hide_keys
    try:
        os.chdir(ROOT)
        log.parent.mkdir(exist_ok=True)
        try:
            trim(log)
        except OSError:
            pass                                # another start is writing to it
        sys.stdout = sys.stderr = KeylessLog(log.open("a", encoding="utf-8", buffering=1))
        print(time.strftime("\n%Y-%m-%d %H:%M:%S starting"))
        run()
        return 0
    except (Exception, SystemExit) as e:
        if sys.stderr:
            traceback.print_exc()
        message_box(f"resume-forge could not start.\n\n{hide_keys(str(e)) or type(e).__name__}\n\nThe details are in {log}.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
