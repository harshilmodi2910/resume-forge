"""The pages of Just want file. Made-up text, a stand-in for Word, and a fake AI that must never be asked."""
from __future__ import annotations

import html
import re

import pytest
from tab import Tab
from tab import browser as find_browser

from resume_forge.history import History
from resume_forge.pasted_resume import LABEL
from test_message_pages import done, site  # noqa: F401 (fixture)
from test_messages import cfg  # noqa: F401 (fixture)
from test_pasted_letter import BODY
from test_pasted_letter_pages import web  # noqa: F401 (fixture)
from test_pasted_resume import RESUME
from test_web_design import Page
from test_wizard_results import words

BOXES = {"company": "Example Harbor Services", "role": "Analyst", "to_name": "Sam Lee"}


def make(browser, **boxes):
    r = browser.post("/paste/files", data={**BOXES, "resume": RESUME, "letter": "", **boxes}, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return done(browser, r.headers["location"])


def sound(text):
    p = Page(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    return words(text)


def test_the_form(web):  # noqa: F811
    browser, _, _ = web
    assert 'href="/paste/files"' in browser.get("/paste").text
    said = sound(browser.get("/paste/files").text)
    for part in ("Just want file", "Company", "Role", "Recipient's name (optional)", "Job posting", "Resume", "Cover letter", "Make the files"):
        assert part in said, part


def test_a_letter_alone_is_sent_to_convert(web):  # noqa: F811
    assert '<p>Only a letter? Use <a href="/convert">Convert to cover letter</a>.</p>' in web[0].get("/paste/files").text


def test_both_files_are_made_without_the_ai(web):  # noqa: F811
    browser, ai, db = web
    at = make(browser, letter=f"Dear X,\n\n{BODY}\n\nSincerely,\nAlex Rivera")
    text = browser.get(at).text
    said = sound(text)
    for part in (LABEL, "Notes", "To fit two pages", "Checked against your master", "These are only notes"):
        assert part in said, part
    names = [browser.get(f"{at}/files/{k}").headers["content-disposition"].rsplit("''")[1] for k in ("resume_docx", "resume_pdf", "letter_docx", "letter_pdf")]
    assert names == [f"Alex_Rivera_{k}_Example_Harbor_Services.{e}" for k in ("Resume", "Cover_Letter") for e in ("docx", "pdf")]
    shown = re.findall(r'<img src="([^"]+)"', text)
    assert len(shown) == 4 and all(browser.get(x).headers["content-type"] == "image/png" for x in shown)
    row = f'<td role="cell" class="margin">{LABEL}</td>'
    assert row in browser.get("/").text and row in browser.get("/?show=files").text and row not in browser.get("/?show=runs").text
    assert ai.calls == []
    h = History(db)
    assert len(h.all_made()) == 1 and len(h.runs()) == 2
    h.close()


@pytest.mark.parametrize("boxes,kinds", [({}, {"resume_docx", "resume_pdf"}), ({"resume": "", "letter": BODY}, {"letter_docx", "letter_pdf"})])
def test_either_box_can_be_empty(web, boxes, kinds):  # noqa: F811
    browser, _, _ = web
    text = browser.get(make(browser, **boxes)).text
    assert set(re.findall(r"/files/\d+/files/(\w+)\"", text)) == kinds


def test_both_empty_and_a_line_that_cannot_be_read(web):  # noqa: F811
    browser, _, db = web
    r = browser.post("/paste/files", data={**BOXES, "resume": "", "letter": " "})
    assert r.status_code == 400 and "Paste a resume, a cover letter or both" in words(r.text)
    bad = RESUME.replace(" | Larkspur Hollow, OR | Jun 2023", " | Jun 2023")
    r = browser.post("/paste/files", data={**BOXES, "resume": bad, "letter": BODY})
    said = sound(r.text)
    assert r.status_code == 400 and "Line 5" in said and "4 parts" in said and bad in html.unescape(r.text) and BODY in html.unescape(r.text)
    h = History(db)
    assert h.all_made() == []
    h.close()


def test_skills_that_are_not_in_the_master_stand_first(web):  # noqa: F811
    browser, _, _ = web
    said = words(browser.get(make(browser, resume=RESUME.replace("DNS", "Kubernetes"))).text)
    assert "Not in your master Kubernetes" in said and said.index("Not in your master") < said.index("To fit two pages")


def test_it_is_checked_at_once_and_again_when_asked(web):  # noqa: F811
    browser, ai, db = web
    at = make(browser, resume=RESUME.replace("90 servers", "900 servers"))
    assert "Closest in your master" in words(browser.get(at).text)
    assert browser.post(at + "/check", follow_redirects=False).headers["location"].startswith(at)
    said = sound(browser.get(at).text)
    assert "Closest in your master" in said and "900" in said and "The files stay as they are" in said and ai.calls == []


def test_edit_and_make_again_keeps_the_old_one(web):  # noqa: F811
    browser, _, db = web
    at = make(browser)
    page = browser.get(at).text
    assert RESUME in html.unescape(page)
    earlier = re.search(r'name="earlier" value="(\d+)"', page).group(1)
    again = make(browser, resume=RESUME.replace("DNS", "DHCP"), earlier=earlier)
    assert again != at and browser.get(at).status_code == 200 and "DHCP" in browser.get(again).text
    h = History(db)
    assert [x["earlier_id"] for x in h.all_made()] == [int(earlier), None]
    h.close()


def test_deleting_asks_first(web):  # noqa: F811
    browser, _, _ = web
    at = make(browser)
    assert browser.post(at + "/delete").status_code == 400 and browser.get(at).status_code == 200
    assert browser.post(at + "/delete", data={"sure": "yes"}, follow_redirects=False).headers["location"] == "/"
    assert browser.get(at).status_code == 404 and browser.get(at + "/files/resume_docx").status_code == 404


def test_a_key_is_refused_and_not_kept(web):  # noqa: F811
    browser, _, db = web
    key = "sk-" + "a1B2" * 12
    for box in ("resume", "letter", "company", "role", "to_name"):
        r = browser.post("/paste/files", data={**BOXES, "resume": RESUME, "letter": BODY, box: f"text {key}"})
        assert r.status_code == 400 and key not in r.text and "looks like a key" in r.text, box
    assert key.encode() not in db.read_bytes()


def test_markup_in_the_text_is_only_text(web):  # noqa: F811
    browser, _, _ = web
    at = make(browser, resume=RESUME.replace("DNS", "<script>alert(1)</script>"))
    assert "<script>alert" not in browser.get(at).text


@pytest.mark.skipif(find_browser() is None, reason="needs Edge or Chrome")
def test_one_of_the_two_pdfs_is_shown_at_a_time(web, tmp_path):  # noqa: F811
    browser, _, _ = web
    at = make(browser, letter=BODY)
    seen = "[...document.querySelectorAll('[data-file]')].filter(x => x.offsetHeight).map(x => x.dataset.file).join()"
    t = Tab(browser.app, tmp_path)
    try:
        t.go(at)
        assert t.js(seen) == "resume"
        t.click("[data-shows=letter]")
        assert t.js(seen) == "letter" and t.js("document.querySelector('[data-shows=letter]').getAttribute('aria-pressed')") == "true"
    finally:
        t.close()
