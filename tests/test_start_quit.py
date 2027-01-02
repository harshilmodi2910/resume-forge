"""Starting without a terminal, Quit, and the first Settings page: keys, Test connection and the
desktop shortcut. No provider is called and the real desktop is never touched."""
from __future__ import annotations

import json
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from resume_forge.web import desktop, start
from resume_forge.web.app import create_app, serve
from test_web_design import Page
from test_wizard import hold, site  # noqa: F401 (fixture)
from test_wizard import start as start_job
from test_wizard import wait
from test_same_engine import loop_docx, loop_master  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
SECRET = "made-up-value-that-must-never-be-shown"
CFG = {"providers": {
    "main": {"base_url": "https://api.example.com/v1", "api_key_env": "RF_KEY_ONE", "model": "example/one"},
    "spare": {"base_url": "https://openrouter.ai/api/v1", "api_key_env": "RF_KEY_TWO", "model": "example/two:free"}},
    "roles": {"extraction": ["main", "spare"], "tailoring": ["main"], "critic": ["spare"]}}


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RF_KEY_ONE", SECRET)
    monkeypatch.delenv("RF_KEY_TWO", raising=False)
    monkeypatch.setattr(desktop, "folder", lambda: tmp_path / "Desktop")
    (tmp_path / "Desktop").mkdir()
    return TestClient(create_app({**CFG, "history_file": str(tmp_path / "h.db")}), base_url=BASE, headers={"origin": BASE})


def words(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


# ------------------------------------------------------------------ Quit

def test_quit_stops_the_server_and_says_the_tab_can_be_closed(web):
    stopped = []
    web.app.state.stop = lambda: stopped.append(1)
    assert re.search(r'<form[^>]*action="/quit"', web.get("/").text)
    page = web.post("/quit").text
    assert stopped == [1] and "close this tab" in page
    assert "the way you started it" in page and "python -m" not in page and "with the desktop shortcut" not in page      # there is none yet
    assert "<nav" not in page and "<form" not in page           # nothing there would still work


def test_quit_asks_first_when_an_application_would_be_lost(site, sample_jd):  # noqa: F811
    web, ai = site
    stopped = []
    web.app.state.stop = lambda: stopped.append(1)
    go = hold(ai)
    url = start_job(web, sample_jd, company="Example Corp")
    assert go.asked.wait(20)
    page = web.post("/quit").text
    assert not stopped and "Example Corp" in page and "still working" in page
    assert 'name="sure" value="yes"' in page and url in page
    go.set()
    wait(web, url)
    page = web.post("/quit").text
    assert not stopped and "not finished" in page
    web.post("/quit", data={"sure": "yes"})
    assert stopped == [1]


def test_quit_only_from_our_own_pages(web):
    web.app.state.stop = lambda: pytest.fail("stopped")
    assert web.post("/quit", headers={"Origin": "https://evil.example"}).status_code == 403
    assert web.get("/quit").status_code == 405


def test_a_real_server_starts_answers_and_quits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    port = free_port()
    t = threading.Thread(target=serve, args=({"history_file": "h.db"},), kwargs={"port": port, "open_browser": False})
    t.start()
    assert start.is_ours(port, seconds=10)
    assert "close this tab" in httpx.post(f"http://127.0.0.1:{port}/quit", timeout=10, headers={"origin": f"http://127.0.0.1:{port}"}).text
    t.join(15)
    assert not t.is_alive() and not start.is_ours(port, seconds=0)


# ------------------------------------------------------------------ start

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_server_says_what_it_is_and_nothing_else(web):
    assert web.get("/ping").json() == {"app": "resume-forge", "folder": start.FOLDER}
    assert not re.search(r"[\\/:]", start.FOLDER)               # not the path itself


def test_starting_twice_opens_the_page_that_is_already_there(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import webbrowser
    opened, port = [], free_port()
    monkeypatch.setattr(webbrowser, "open", opened.append)
    t = threading.Thread(target=serve, args=({"history_file": "h.db"},), kwargs={"port": port, "open_browser": False})
    t.start()
    try:
        assert start.is_ours(port, seconds=10)
        assert serve({"history_file": "h.db"}, port=port, more_ports=5) == 0         # returns at once
        assert opened == [f"http://127.0.0.1:{port}"]
    finally:
        httpx.post(f"http://127.0.0.1:{port}/quit", timeout=10, headers={"origin": f"http://127.0.0.1:{port}"})
        t.join(15)


def test_a_copy_that_is_still_starting_is_waited_for():
    """Its port is taken, but nobody listens yet. Windows then needs as long to say so as one try may take."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Ping(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"app": "resume-forge", "folder": start.FOLDER}).encode())

        def log_message(self, *args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Ping, bind_and_activate=False)
    server.server_bind()
    late = threading.Timer(3, lambda: (server.server_activate(), server.serve_forever()))
    late.start()
    try:
        sock, port = start.reserve(server.server_address[1], more=5, wait=15)        # the second click
        assert sock is None and port == server.server_address[1]
    finally:
        late.join(0.1)
        time.sleep(0 if sock is None else 3.5)
        server.shutdown()
        server.server_close()


def test_a_port_where_nobody_ever_answers_is_given_up_when_the_time_is_over():
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        began = time.monotonic()
        assert not start.is_ours(silent.getsockname()[1], seconds=4)
        assert 4 <= time.monotonic() - began < 10


def test_another_program_on_the_port_is_left_alone():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        sock, got = start.reserve(port, more=5, wait=1)
        sock.close()
        assert port < got <= port + 5
        with pytest.raises(SystemExit, match="already in use"):
            start.reserve(port, more=0, wait=1)


def test_hidden_start_logs_and_shows_errors_in_a_box(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(start, "ROOT", tmp_path)
    monkeypatch.setattr(start, "message_box", shown.append)
    monkeypatch.chdir(tmp_path)
    out, err = sys.stdout, sys.stderr
    try:
        monkeypatch.setattr(start, "run", lambda: print("hello from the server"))
        assert start.main() == 0 and shown == []

        def broken():
            raise ZeroDivisionError("made up")
        monkeypatch.setattr(start, "run", broken)
        assert start.main() == 1
    finally:
        sys.stdout, sys.stderr = out, err
    log = (tmp_path / "logs" / "ui.log").read_text(encoding="utf-8")
    assert "hello from the server" in log and "ZeroDivisionError" in log
    assert len(shown) == 1 and "made up" in shown[0] and "ui.log" in shown[0]


def test_the_log_does_not_grow_forever(tmp_path):
    log = tmp_path / "ui.log"
    log.write_text("old line\n" * 200_000, encoding="utf-8")
    start.trim(log)
    assert log.stat().st_size < 300_000 and log.read_text(encoding="utf-8").endswith("old line\n")


# ------------------------------------------------------------------ a missing or broken config.yaml

@pytest.fixture
def no_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    shutil.copy(ROOT / "config.example.yaml", tmp_path)

    def open_it():
        from resume_forge.cli import open_config
        cfg, problem = open_config("config.yaml")
        return TestClient(create_app(cfg, problem=problem), base_url=BASE, headers={"origin": BASE}), problem
    return open_it


@pytest.mark.parametrize("text,why", [(None, "not found"), ("llm: [\n  broken", "line"), ("just words", "settings"),
                                      ("word_timeout_seconds: -5\n", "word_timeout_seconds")])
def test_a_bad_config_opens_settings_and_can_be_replaced(no_config, text, why, tmp_path):
    cfg = tmp_path / "config.yaml"
    if text is not None:
        cfg.write_text(text, encoding="utf-8")
    web, problem = no_config()
    assert why in problem
    r = web.get("/new", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    page = web.get("/settings").text
    assert why in page and "config.example.yaml" in page and web.get("/static/style.css").status_code == 200
    web.post("/settings/config")
    assert cfg.read_bytes() == (tmp_path / "config.example.yaml").read_bytes()
    kept = [p for p in tmp_path.glob("config.*.yaml") if p.name != "config.example.yaml"]
    assert [p.read_text(encoding="utf-8") for p in kept] == ([] if text is None else [text])
    assert web.get("/new", follow_redirects=False).status_code == 200
    assert "GEMINI_API_KEY" in web.get("/settings").text


def test_a_good_config_is_never_replaced_from_the_page(no_config, tmp_path):
    shutil.copy(tmp_path / "config.example.yaml", tmp_path / "config.yaml")
    with (tmp_path / "config.yaml").open("a", encoding="utf-8") as f:
        f.write("# mine\n")
    web, problem = no_config()
    assert problem == ""
    web.post("/settings/config")
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8").endswith("# mine\n")
    assert "Start again from" not in web.get("/settings").text


def test_kept_copies_of_the_config_are_never_committed():
    import subprocess
    r = subprocess.run(["git", "check-ignore", "config.20261224_101500.yaml", "config.example.yaml"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.stdout.split() == ["config.20261224_101500.yaml"]


# ------------------------------------------------------------------ keys

def test_keys_are_set_or_missing_and_never_shown(web):
    page = web.get("/settings").text
    text = words(page)
    assert SECRET not in page and "RF_KEY_ONE" in page and "RF_KEY_TWO" in page
    assert re.search(r"Set\b.*main.*example/one", text) and re.search(r"Missing\b.*spare", text)
    assert 'setx RF_KEY_TWO "' in page.replace("&#34;", '"') and "setx RF_KEY_ONE" not in page
    assert "Edit environment variables for your account" in page
    assert not re.search(r'<input(?![^>]*type="hidden")', page)              # no way to type a key here
    p = Page(page)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    assert re.search(r'<a href="/settings"[^>]*aria-current="page"', page)


class Client:
    """Stands in for the openai client. Asking for an answer is an error here."""

    def __init__(self, models=("example/one",), error=None):
        self.error, self.paths = error, []
        self.models = SimpleNamespace(list=lambda: self._go("/models", [SimpleNamespace(id=m) for m in models]))
        self.chat = None

    def with_options(self, **kw):
        assert kw["timeout"] <= 20
        return self

    def get(self, path, **kw):
        return self._go(path, {})

    def _go(self, path, out):
        self.paths.append(path)
        if self.error:
            raise self.error
        return out


def refused(cls, status):
    req = httpx.Request("GET", "https://api.example.com/v1/models")
    return cls(f"Incorrect API key provided: {SECRET}", response=httpx.Response(status, request=req), body=None)


@pytest.mark.parametrize("client,says", [
    (Client(), "Connected"), (Client(models=("models/example/one",)), "Connected"),
    (Client(models=("other",)), "example/one is not on its list"),
    (Client(error=refused(openai.AuthenticationError, 401)), "refused the key"),
    (Client(error=refused(openai.BadRequestError, 400)), "refused the key"),
    (Client(error=refused(openai.NotFoundError, 404)), "404"),
    (Client(error=openai.APITimeoutError(httpx.Request("GET", "https://api.example.com"))), "did not answer"),
    (Client(error=openai.APIConnectionError(request=httpx.Request("GET", "https://api.example.com"))), "could not be reached")])
def test_connection_result_is_plain_and_hides_the_key(web, monkeypatch, client, says):
    from resume_forge import llm
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    page = web.post("/settings/test", data={"provider": "main"}).text
    assert says in words(page) and SECRET not in page and client.paths == ["/models"]


def test_openrouter_is_asked_about_the_key_because_its_model_list_is_public(web, monkeypatch):
    from resume_forge import llm
    monkeypatch.setenv("RF_KEY_TWO", SECRET)
    client = Client(models=("example/two:free",))
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    assert "Connected" in web.post("/settings/test", data={"provider": "spare"}).text
    assert client.paths == ["/key", "/models"]


def test_nothing_is_sent_without_a_key_or_for_an_unknown_provider(web, monkeypatch):
    from resume_forge import llm
    monkeypatch.setattr(llm, "make_client", lambda p: pytest.fail("a client was made"))
    assert "RF_KEY_TWO is missing" in words(web.post("/settings/test", data={"provider": "spare"}).text)
    assert web.post("/settings/test", data={"provider": "nobody"}).status_code == 404


@pytest.mark.parametrize("status,reason", [(402, "Needs a paid plan"), (404, "Model not found"), (401, "Key refused")])
def test_settings_shows_why_a_provider_refused_until_it_answers(web, monkeypatch, status, reason):
    from resume_forge import llm
    assert reason + "</span>" not in web.get("/settings").text
    main = llm.resolve_providers(CFG)[0]["main"]
    llm.SKIPS.refused(main, reason)
    assert web.get("/settings").text.count(reason + "</span>") == 1
    client, sent = Client(), []

    def create(**kw):
        sent.append(kw["messages"])
        if len(sent) == 1:
            raise refused(openai.AuthenticationError if status == 401 else openai.APIStatusError, status)
    client.chat = SimpleNamespace(completions=SimpleNamespace(create=create))
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    page = web.post("/settings/test", data={"provider": "main"}).text
    assert (f"{reason}. The key works" if status != 401 else "refused the key in RF_KEY_ONE") in words(page) and SECRET not in page
    assert "Connected" in web.post("/settings/test", data={"provider": "main"}).text and len(sent) == 2
    assert reason + "</span>" not in web.get("/settings").text


def test_a_key_that_the_test_finds_refused_is_shown_on_settings_with_what_to_do(web, monkeypatch):
    from resume_forge import llm
    monkeypatch.setattr(llm, "make_client", lambda p: Client(error=refused(openai.AuthenticationError, 401)))
    web.post("/settings/test", data={"provider": "main"})
    page = words(web.get("/settings").text)
    assert "Key refused" in page and "set RF_KEY_ONE in Windows to a key that works, then quit and start resume-forge again" in page


# ------------------------------------------------------------------ the desktop shortcut

@pytest.mark.skipif(sys.platform != "win32", reason="Windows shortcuts")
def test_the_shortcut_starts_python_without_a_window(web, tmp_path):
    assert "Create desktop shortcut" in web.get("/settings").text
    page = web.post("/settings/shortcut").text
    link = tmp_path / "Desktop" / "resume-forge.lnk"
    assert link.exists() and "is on your desktop" in page
    s = desktop.read(link)
    assert Path(s["target"]).name.lower() == "pythonw.exe" and s["arguments"] == "-m resume_forge.web.start"
    assert Path(s["folder"]) == ROOT and Path(s["icon"].rsplit(",", 1)[0]).suffix == ".ico"
    assert Path(s["icon"].rsplit(",", 1)[0]).exists()
    assert "with the desktop shortcut" in web.post("/quit").text
    web.post("/settings/shortcut")                              # again: still one
    assert len(list((tmp_path / "Desktop").iterdir())) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shortcuts")
def test_a_different_file_with_that_name_is_left_alone(web, tmp_path):
    link = tmp_path / "Desktop" / "resume-forge.lnk"
    link.write_bytes(b"something of yours")
    page = web.post("/settings/shortcut").text
    assert link.read_bytes() == b"something of yours" and 'role="alert"' in page


def test_the_icon_has_the_sizes_windows_uses():
    from PIL import Image
    with Image.open(ROOT / "resume_forge" / "web" / "static" / "icon.ico") as im:
        assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= im.info["sizes"]


def test_pages_use_the_icon(web):
    href = re.search(r'<link rel="icon" href="([^"]+)"', web.get("/").text).group(1)
    assert web.get(href).status_code == 200


def test_no_test_looks_at_your_own_desktop(tmp_path):
    """What Settings shows must not depend on whether you made the shortcut. Without this, a test sees your real one."""
    assert not desktop.folder().exists() and not desktop.is_there()
    page = TestClient(create_app({**CFG, "history_file": str(tmp_path / "h.db")}), base_url=BASE).get("/settings").text
    assert "Create desktop shortcut" in page
