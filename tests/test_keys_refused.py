"""Text that looks like a key is refused or hidden wherever it comes in: every form of the site, the
engine behind the commands, provider errors and the logs. The keys here are made up."""
from __future__ import annotations

import io
import json
import re
import sqlite3
import time
from pathlib import Path

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from test_same_engine import loop_docx, loop_master  # noqa: F401 (fixtures)
from test_messages import cfg  # noqa: F401 (fixture)
from test_message_pages import site as message_site  # noqa: F401 (fixture)
from test_web_layout import make_site
from test_wizard import BASE, at_skills, open_site, start, wait

from resume_forge import privacy
from resume_forge.privacy import HIDDEN, has_key, hide_keys

KEY = "sk-or-" + "v1-" + "a1B2c3" * 8
OTHERS = ["AI" + "za" + "Sy4k" * 9, "gs" + "k_" + "x7Yz" * 10, "AQ" + "." + "Ab8R" * 9, "0f1e" * 10]


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("keys")
    app = make_site(tmp).apps["/full"]
    return app, TestClient(app, base_url=BASE, headers={"origin": BASE}, follow_redirects=False), tmp


def stored(folder) -> list[str]:
    """Files that hold the key, also inside a database."""
    return [p.name for p in Path(folder).rglob("*") if p.is_file() and KEY.encode() in p.read_bytes()]


# ------------------------------------------------------------------ the shapes

@pytest.mark.parametrize("key", [KEY, *OTHERS])
@pytest.mark.parametrize("around", ["{}", "my note {} end", "line\n{}", "line\\n{}", '"{}"', "key={}"])
def test_shapes_are_found_and_hidden(key, around):
    if key == OTHERS[-1] and around in ("line\\n{}", "key={}"):
        return          # a long code with no known start counts only as a word of its own
    text = around.format(key)
    assert has_key(text) and key not in hide_keys(text) and HIDDEN in hide_keys(text)


@pytest.mark.parametrize("text", [
    "https://drive.example.com/file/d/" + "1aB2" * 9 + "/view", "https://jobs.example.com/?keywords=cybersecurity&trk=abc",
    "Monitored 600 endpoints with SentinelOne", "CompTIA Security+ (SY0-701)", "disk-encryption-and-hardening", ""])
def test_ordinary_text_is_left_alone(text):
    assert not has_key(text) and hide_keys(text) == text


def test_only_the_secret_part_of_a_link_is_hidden():
    assert hide_keys("https://x.example/a?api_key=abcdef123456&b=1") == f"https://x.example/a?api_key={HIDDEN}&b=1"
    assert "pw12345" not in hide_keys("https://me:pw12345@x.example/")


# ------------------------------------------------------------------ every form there is

def boxes_of(route) -> set[str]:
    found, rest = set(), [route.dependant]
    while rest:
        d = rest.pop()
        found |= {p.alias for p in d.body_params}
        rest += d.dependencies
    return found


def address(route) -> str:
    known = {"rid": "1", "lid": "1", "mid": "1", "number": "1", "kind": "profile"}
    if route.path.startswith("/letters"):
        known["mid"] = "3"                          # the entry's message in make_site
    return re.sub(r"\{(\w+)[^}]*\}", lambda m: known.get(m[1], "none"), route.path)


def test_every_box_of_every_form(full):
    """Found from the site itself, so a form added later is tried too."""
    app, web, tmp = full
    tried = 0
    for route in (r for r in app.routes if isinstance(r, APIRoute) and "POST" in r.methods):
        for box in sorted(boxes_of(route) | {"a_box_that_is_not_there"}):
            if box in ("posting", "docx", "pdf", "resume"):
                r = web.post(address(route), files={box: (f"{KEY}.txt", b"x")})
            else:
                r = web.post(address(route), data={box: KEY})
            tried += 1
            assert KEY not in r.text and KEY not in r.headers.get("location", ""), (route.path, box)
            if "none" not in address(route) and route.path not in ("/new", "/score/posting", "/letters"):      # those hide it and go on
                assert r.status_code == 400 or route.path == "/master/edit/notes", (route.path, box, r.status_code)
    assert tried > 80
    assert stored(tmp) == []


def test_every_page_with_a_key_in_the_address(full):
    app, web, _ = full
    for path in ("/", "/skills", "/score", "/letters", "/paste", "/convert", "/new", "/master", "/settings/profile", "/settings/maintenance"):
        r = web.get(path, params={k: KEY for k in ("company", "skill", "status", "from", "again", "saved", "name", "evidence", "run", "x")})
        assert KEY not in r.text, path
    for path in ("/", "/skills"):
        r = web.get(path, params={"company": KEY, "skill": KEY})
        assert "looks like a key" in r.text


# ------------------------------------------------------------------ the boxes that say it on their own page

def test_tag(full):
    _, web, tmp = full
    r = web.post("/runs/1/tag", data={"tag": KEY})
    assert r.status_code == 400 and "looks like a key" in r.text and stored(tmp) == []


def test_status_note_keeps_the_rest(full):
    _, web, tmp = full
    r = web.post("/runs/1/status", data={"status": "applied", "date": "2026-12-26", "note": f"called them {KEY}"})
    assert r.status_code == 400 and "looks like a key" in r.text and 'value="called them"' in r.text
    assert KEY not in r.text and stored(tmp) == []


def test_messages_boxes_and_edited_text(message_site, tmp_path):  # noqa: F811
    web, ai = message_site
    for box in ("why_company", "why_role", "anything", "to_name", "to_role", "how"):
        r = web.post("/runs/1/messages", data={"kind": "cover_letter", box: f"some words {KEY}"})
        assert r.status_code == 400 and "looks like a key" in r.text and "some words" in r.text and KEY not in r.text, box
    assert ai.calls == []
    from test_message_pages import done
    at = done(web, web.post("/runs/1/messages", data={"kind": "linkedin_message"}, follow_redirects=False).headers["location"])
    r = web.post(at + "/edit", data={"body": f"My own text. {KEY}", "base": ""})
    assert r.status_code == 400 and "looks like a key" in r.text and "My own text." in r.text and KEY not in r.text
    assert stored(tmp_path) == []


def test_master_editor(full):
    _, web, tmp = full
    page = web.get("/master/edit").text
    seen = re.search(r'name="seen" value="([^"]*)"', page)[1]
    for box in ("header.1.text", "links.1.url", "skills.sk1.items", "experience.exp1.title", "experience.exp1.bullets.exp1_b1.text",
                "projects.proj1.name", "education.1.text", "certifications.1.text", "other.1.lines"):
        for do in ("review", "preview", "check", "add:header"):
            r = web.post("/master/edit", data={"experience.exp1.dates": "2024", box: f"before {KEY} after", "seen": seen, "do": do})
            assert r.status_code == 400 and "looks like a key" in r.text and KEY not in r.text, (box, do)
            assert "before  after" in r.text, (box, do)
    assert KEY not in web.post("/master/edit/notes", data={"links.1.url": KEY}).text
    assert stored(tmp) == []


def test_note_of_a_master_version(full):
    from resume_forge import editing
    app, web, tmp = full
    seen = re.search(r'name="seen" value="([^"]*)"', web.get("/master/edit").text)[1]
    master = json.loads((tmp / "full.json").read_text(encoding="utf-8"))
    boxes = dict(editing.pairs(editing.open_form(master)))
    boxes["header.1.text"] += " Jr"
    at = web.post("/master/edit", data={**boxes, "seen": seen, "do": "review"}).headers["location"]
    r = web.post(at.replace("/review", "/save"), data={"note": f"why {KEY}"})
    assert r.status_code == 400 and "looks like a key" in r.text and 'value="why"' in r.text and KEY not in r.text
    assert stored(tmp) == []


def docx_with(text) -> bytes:
    from docx import Document
    d = Document(str(Path(__file__).parents[1] / "examples" / "sample_resume.docx"))
    next(p for p in d.paragraphs if p.text.startswith("Monitored")).add_run(" " + text)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_uploaded_master(full):
    _, web, tmp = full
    r = web.post("/master/upload", files={"resume": ("mine.docx", docx_with(KEY))})
    assert r.status_code == 400 and "looks like a key" in r.text and KEY not in r.text and stored(tmp) == []


def test_files_to_score(full, monkeypatch):
    from resume_forge.scoring import alone
    from resume_forge.scoring.quality import from_docx
    _, web, tmp = full

    def scored(docx, pdf, cfg):         # what the check reads, without a real PDF of the same text
        return alone_ats, from_docx(docx), None
    alone_ats = object()
    monkeypatch.setattr(alone, "score_files", scored)
    r = web.post("/score/files", files={"docx": ("a.docx", docx_with(KEY)), "pdf": ("a.pdf", b"%PDF-1.4")})
    assert r.status_code == 400 and "looks like a key" in r.text and KEY not in r.text


# ------------------------------------------------------------------ the posting: hidden, and the page says so

def test_posting_is_hidden_before_the_ai_and_the_page_says_so(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    web, ai = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    jd = f"{sample_jd}\nInternal token: {KEY}\n"
    said = "The posting has text that looks like a key"
    for send in ({"data": {"jd": jd}}, {"files": {"posting": ("p.txt", jd.encode())}}):
        r = web.post("/new", follow_redirects=False, **send)
        assert r.status_code == 303
        assert said in web.get(r.headers["location"]).text or said in web.get(wait(web, r.headers["location"])["next"]).text
        page = web.get(wait(web, r.headers["location"])["next"]).text
        assert said in page and KEY not in page
    assert stored(tmp_path) == []
    r = web.post("/score/posting", data={"jd": jd}, follow_redirects=False)
    assert said in web.get(r.headers["location"]).text


def test_requests_are_checked_once_more(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    """Whatever is missed before, Chat.send hides: the provider gets no key."""
    from resume_forge import llm
    sent = []

    class Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    sent.append(kw)
                    raise httpx.ConnectError("stop here")
    p = {"name": "fake", "base_url": "https://api.example.com/v1", "api_key_env": "RF_X", "model": "m"}
    chat = llm.Chat(Client(), {"providers": {"fake": p}, "roles": {}, "cache": False}, str(tmp_path / "logs"), "20260101_120000")
    with pytest.raises(Exception):      # noqa: B017
        chat.send([{"role": "user", "content": json.dumps({"jd": f"a\n{KEY}"})}])
    assert sent and KEY not in json.dumps(sent, default=str) and stored(tmp_path) == []


@pytest.mark.parametrize("box", ["company", "role", "tag"])
def test_company_role_and_tag_of_a_new_application(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd, box):  # noqa: F811
    web, ai = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    r = web.post("/new", data={"jd": sample_jd, box: f"x {KEY}"}, follow_redirects=False)
    assert r.status_code == 400 and "looks like a key" in r.text and KEY not in r.text and stored(tmp_path) == []


# ------------------------------------------------------------------ the engine, for the commands

def test_engine_refuses_too(tmp_path, loop_master):  # noqa: F811
    from resume_forge import master as masters
    from resume_forge.history import History
    from resume_forge.pipeline import RunError, TailorRun
    h = History(tmp_path / "h.db")
    for call in (lambda: h.set_tag(1, KEY), lambda: h.mark(1, "applied", None, KEY), lambda: h.mark(1, "applied", KEY)):
        with pytest.raises(ValueError) as e:
            call()
        assert KEY not in str(e.value)
    h.close()
    with pytest.raises(RunError):
        TailorRun({}, loop_master, tag=KEY)
    bad = json.loads(json.dumps(loop_master))
    bad["experience"][0]["bullets"][0]["text"] += " " + KEY
    with pytest.raises(masters.Problem):
        masters.save(tmp_path / "h.db", tmp_path / "m.json", tmp_path / "none.docx", bad, note="x")
    assert not (tmp_path / "m.json").exists()


# ------------------------------------------------------------------ provider errors and logs

def test_provider_error_is_hidden():
    import openai
    from resume_forge import llm
    e = openai.PermissionDeniedError(f"Error code: 403 - key {KEY} is not allowed",
                                     response=httpx.Response(403, request=httpx.Request("POST", "https://x.example")), body=None)
    assert KEY not in llm._short(e) and "403" in llm._short(e)
    cut = openai.PermissionDeniedError("x" * 280 + " " + KEY, response=e.response, body=None)
    assert KEY[:12] not in llm._short(cut), "hidden before the text is shortened, or half a key would stay"


def test_logs_are_written_without_keys(tmp_path):
    p = privacy.log_exchange(tmp_path, "call1_x", {"content": f'{{"a": "b\\n{KEY}"}}', KEY: [KEY, 3, None]})
    assert KEY not in p.read_text(encoding="utf-8") and json.loads(p.read_text(encoding="utf-8"))


def test_ui_log_is_written_without_keys(tmp_path):
    log = privacy.KeylessLog((tmp_path / "ui.log").open("w", encoding="utf-8"))
    print("start", KEY[:9], end="", file=log)       # a key that comes in two pieces
    print(KEY[9:], "end", file=log)
    print("no line end", KEY, end="", file=log)
    log.close()
    text = (tmp_path / "ui.log").read_text(encoding="utf-8")
    assert KEY[9:] not in text and "end" in text and "no line end" in text


# ------------------------------------------------------------------ unexpected errors link to their log

def test_unexpected_error_links_to_its_log(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    from resume_forge.pipeline import TailorRun
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)

    def broken(self, jd):
        raise ZeroDivisionError(f"secret {KEY}")
    monkeypatch.setattr(TailorRun, "read_posting", broken)
    url = start(web, sample_jd)
    assert wait(web, url)["state"] == "failed"
    page = web.get(url).text
    link = re.search(r'The details are in <a href="(/settings/maintenance/logs/\d{8}_\d{6}_error\.json)">this log</a>', page)
    assert link and "terminal" not in page and "ui.log" not in page and "ZeroDivisionError" not in page
    log = web.get(link[1])
    assert log.status_code == 200 and "ZeroDivisionError" in log.text and KEY not in log.text and stored(tmp_path) == []


def test_a_page_that_fails_links_to_its_log(tmp_path, monkeypatch, loop_docx, loop_master):  # noqa: F811
    from resume_forge.history import History
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    web = TestClient(web.app, base_url=BASE, headers={"origin": BASE}, raise_server_exceptions=False)
    monkeypatch.setattr(History, "runs", lambda *a, **k: 1 / 0)
    r = web.get("/")
    assert r.status_code == 500 and "Something went wrong" in r.text and "Content-Security-Policy" in r.headers
    assert "ZeroDivisionError" in web.get(re.search(r'href="(/settings/maintenance/logs/[^"]+)"', r.text)[1]).text


# ------------------------------------------------------------------ where a form came from, and its size

@pytest.mark.parametrize("headers,status", [
    ({}, 403), ({"referer": f"{BASE}/x"}, 303), ({"referer": "http://evil.example/"}, 403), ({"origin": "null"}, 403),
    ({"origin": "null", "referer": f"{BASE}/x"}, 403), ({"origin": "http://evil.example", "referer": f"{BASE}/x"}, 403),
    ({"referer": "http://["}, 403), ({"origin": BASE}, 303), ({"origin": "https://127.0.0.1:8000"}, 403)])
def test_a_form_needs_to_come_from_our_own_page(full, headers, status):
    web = TestClient(full[0], base_url=BASE, follow_redirects=False)
    assert web.post("/theme", data={"theme": "dark"}, headers=headers).status_code == status


def test_long_posting_and_large_files(full):
    _, web, _ = full
    r = web.post("/new", data={"jd": "word " * 70_000})
    assert r.status_code == 400 and "at most 300 KB" in r.text
    r = web.post("/new", data={"jd": "word " * 300_000})
    assert r.status_code == 400 and "at most 300 KB" in r.text and "text/html" in r.headers["content-type"]
    t = time.monotonic()
    r = web.post("/master/upload", files={"resume": ("a.pdf", b"%PDF" + b"0" * 40_000_000)})
    assert r.status_code == 413 and "Too large" in r.text and time.monotonic() - t < 10
    r = web.post("/theme", content=iter([b"a", b"b"]))          # no length given
    assert r.status_code == 413


@pytest.mark.parametrize("path", ["/nope", "/runs/abc", "/runs/<script>alert(1)</script>", "/static/none.css"])
def test_bad_addresses_get_a_page(full, path):
    r = full[1].get(path)
    assert r.status_code == 404 and "There is no such page." in r.text and "<script>alert" not in r.text


def test_nothing_was_stored_by_all_this(full):
    with sqlite3.connect(full[2] / "full.db") as c:
        assert not any(has_key(x) for row in c.execute("SELECT tag, report FROM runs") for x in row)
