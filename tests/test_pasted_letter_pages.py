"""Convert to cover letter on the website: from a run and alone, made again, deleted, and never sent to an AI. Made-up text."""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest

from resume_forge import fit
from resume_forge.history import CONVERTED, History
from resume_forge.convert import write_master
from resume_forge.messages import Inputs
from resume_forge.pasted_letter import MARK
from test_message_pages import done, site, write  # noqa: F401 (fixture)
from test_messages import COMPANY, MASTER, ROLE, cfg  # noqa: F401 (fixture)
from test_pasted_letter import BODY, ONE, TWO
from test_web_design import Page
from test_message_pages import words
from test_web_layout import small_pdf

KEY = "sk-or-" + "v1-" + "a1B2c3" * 8
PASTED = f"Dear Hiring Manager,\n\n{BODY}\n\nSincerely,\nAlex Rivera"


@pytest.fixture
def web(site, cfg, tmp_path, monkeypatch):  # noqa: F811
    """(browser, fake AI, history file), with a converter whose PDF has one page."""
    from fastapi.testclient import TestClient

    from resume_forge.web.app import create_app
    from test_same_engine import FakeConverter
    from test_wizard import BASE
    monkeypatch.setattr(FakeConverter, "convert", lambda self, docx, pdf: Path(pdf).write_bytes(small_pdf()))
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 1)
    cfg["master_json"] = str(tmp_path / "master.json")
    write_master(json.loads(json.dumps(MASTER)), cfg["master_json"])
    return TestClient(create_app(cfg), base_url=BASE, headers={"origin": BASE}), site[1], tmp_path / "h.db"


def convert(browser, body=PASTED, **boxes) -> str:
    r = browser.post("/convert", data={"body": body, **boxes}, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return done(browser, r.headers["location"])


def test_the_form_is_reached_from_two_pages_and_filled_from_the_run(web):
    browser, _, _ = web
    for page, link in (("/paste", "/convert"), ("/letters", "/convert")):
        assert f'href="{link}"' in browser.get(page).text, page
    text = browser.get("/convert?run=1").text
    p = Page(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    assert f'name="company" value="{html.escape(COMPANY)}"' in text and f'name="role" value="{ROLE}"' in text and 'name="run" value="1"' in text
    assert 'name="company" value=""' in browser.get("/convert").text and browser.get("/convert?run=99").status_code == 404


def test_a_letter_with_a_run(web):
    browser, ai, db = web
    at = convert(browser, run="1", company=COMPANY, role=ROLE, to_name="Sam Lee")
    assert at.startswith("/runs/1/messages/") and ai.calls == []
    text = browser.get(at).text
    said, p = words(text), Page(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    for part in (MARK, "Greeting", "Dear Hiring Manager,", "Sign-off", "Nothing had to change", "the aim is 275 to 375", "Dear Sam Lee,"):
        assert part in said, part
    assert "erified" not in said
    assert browser.get(re.search(r'<img src="([^"]+)"', text)[1]).headers["content-type"] == "image/png"
    file = browser.get(at + "/files/docx")
    assert file.status_code == 200 and file.headers["content-disposition"].endswith("Alex_Rivera_Cover_Letter_Example_Harbor_Services.docx")
    for page in ("/", "/runs/1", "/runs/1/messages", "/runs/1/delete"):
        assert MARK in words(browser.get(page).text), page
    h = History(db)
    m = h.messages(1)[0]
    assert m["status"] == CONVERTED and m["draft"].pasted["text"] == PASTED and [s.text for s in m["draft"].sentences][:2] == [ONE, TWO]
    assert any(name.endswith("_report.md") and b"not source-checked" in data for name, data in h.export_files(1))
    assert h.message_before(COMPANY, "Sam Lee") == "", "its words must not go into a request"
    h.close()


def test_a_letter_of_its_own_is_made_again_and_deleted(web):
    browser, ai, db = web
    at = convert(browser, company=COMPANY, role=ROLE)
    other = convert(browser, company=COMPANY, role=ROLE)            # the same boxes, and still a letter of its own
    assert at.startswith("/letters/") and at != other and at.split("/")[2] != other.split("/")[2]
    own = "/".join(at.split("/")[:3])
    for page in ("/letters", "/"):
        assert MARK in words(browser.get(page).text)
    assert browser.get(own + "/messages", follow_redirects=False).headers["location"] == at
    assert browser.post(own + "/messages", data={"kind": "cold_email"}, follow_redirects=False).headers["location"] == at
    assert browser.post(own + "/copy").status_code == 404 and ai.calls == []
    page = browser.get(at).text
    hidden = dict(re.findall(r'<input type="hidden" name="(letter|message)" value="(\d+)"', page))
    assert html.escape(PASTED) in page or PASTED in html.unescape(page)
    again = convert(browser, body=PASTED.replace("90 servers", "91 servers"), company="Another Place", role="Analyst", to_name="Dana", **hidden)
    assert again == at and "91 servers" in browser.get(at).text
    h = History(db)
    m, entry = h.messages("L" + hidden["letter"])[0], h.letter("L" + hidden["letter"])
    assert (entry["company"], entry["role"], m["recipient"], m["inputs"].to_name) == ("Another Place", "Analyst", "Dana", "Dana") and m["edited_at"]
    assert any("Another_Place" in f["path"] for f in m["files"]) and len(h.letters()) == 2
    h.close()
    assert browser.post(at + "/sent", data={"date": "2026-12-26"}).status_code == 200 and "Sent 2026-12-26" in words(browser.get(at).text)
    assert browser.post(at + "/delete", data={"sure": "yes"}, follow_redirects=False).headers["location"] == "/letters"
    h = History(db)
    assert [x["number"] for x in h.letters()] == [int(other.split("/")[2])]
    h.close()


def test_only_the_name_or_company_changed(web):
    browser, _, db = web
    at = convert(browser, run="1", company=COMPANY)
    mid = at.rsplit("/", 1)[1]
    assert convert(browser, run="1", company="Another Place", message=mid) == at
    h = History(db)
    m = h.message(1, int(mid))
    assert m["draft"].pasted["company"] == "Another Place" and m["original"] is None and len(h.messages(1)) == 1
    h.close()


@pytest.mark.parametrize("box", ["body", "company", "role", "to_name"])
def test_a_key_is_refused_and_the_rest_stays(web, box, tmp_path):
    browser, _, db = web
    r = browser.post("/convert", data={"body": BODY, "run": "1", box: f"some words {KEY}"})
    assert r.status_code == 400 and "looks like a key" in r.text and "some words" in r.text and KEY not in r.text
    assert KEY.encode() not in db.read_bytes()


def test_what_cannot_be_made_is_said(web):
    browser, _, _ = web
    for body in ("", "Dear Sam,\n\nSincerely,\nAlex Rivera"):
        r = browser.post("/convert", data={"body": body, "company": "Kept Company"})
        assert r.status_code == 400 and "Paste the letter first." in r.text and "Kept Company" in r.text
    at = write(browser, "cold_email")
    assert browser.post("/convert", data={"body": BODY, "run": "1", "message": at.rsplit("/", 1)[1]}).status_code == 404, "another kind of message"
    assert browser.post("/convert", data={"body": BODY, "letter": "1"}).status_code == 404


def test_the_form_of_checked_letters_does_not_change_it(web):
    browser, ai, _ = web
    at = convert(browser, run="1")
    r = browser.post(at + "/edit", data={"body": "Something else.", "base": "/runs/1"}, follow_redirects=False)
    assert r.status_code == 303 and "Something else." not in browser.get(at).text and ai.calls == []


def test_the_text_is_kept_when_word_stops(web, monkeypatch):
    from test_same_engine import FakeConverter
    browser, _, db = web

    def stuck(self, docx, pdf):
        raise fit.PdfError("Word stopped")
    good = FakeConverter.convert
    monkeypatch.setattr(FakeConverter, "convert", stuck)
    url = browser.post("/convert", data={"body": BODY, "role": "Kept Role"}, follow_redirects=False).headers["location"]
    import time
    while browser.get(url + "/status").json()["state"] == "working":
        time.sleep(.05)
    page = browser.get(url).text
    back = html.unescape(re.search(r'href="(/convert\?job=[^"]+)"', page)[1])
    assert "Word stopped" in page and TWO in html.unescape(browser.get(back).text) and "Kept Role" in browser.get(back).text
    monkeypatch.setattr(FakeConverter, "convert", good)
    assert browser.post(url + "/retry", follow_redirects=False).status_code == 303
    assert done(browser, url).startswith("/letters/")


def test_history_keeps_the_letter_or_nothing(web, monkeypatch):
    _, _, db = web
    h = History(db)
    from resume_forge.cli import load_config
    from resume_forge.pasted_letter import prepare
    d = prepare({"body": BODY, "company": "", "role": "", "to_name": ""}, MASTER["header"], MASTER, load_config("config.example.yaml"))
    monkeypatch.setattr(h, "save_message", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        h.save_pasted(None, Inputs("cover_letter"), d, {}, master=MASTER, plan={"header": MASTER["header"]})
    assert h.letters() == []
    h.close()
