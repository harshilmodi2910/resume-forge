"""The Writing check box, the question before files with leftovers are made, and the pill in History. Made-up data, a fake AI."""
from __future__ import annotations

import html
import re
import time

import pytest

from resume_forge.history import History
from test_just_want_file_pages import BOXES, make, sound
from test_message_pages import done, site, write  # noqa: F401 (fixture)
from test_messages import cfg  # noqa: F401 (fixture)
from test_pasted_letter import BODY
from test_pasted_letter_pages import web  # noqa: F401 (fixture)
from test_pasted_resume import RESUME
from test_wizard_results import words

SIGNED = BODY.replace("My work covers", "My vital work covers")
LEFT = BODY.replace("alert review", "alert review at [Company Name]")
ASK = "This text still has leftovers"


def box(text):
    m = re.search(r'<section class="sheet[^"]*" aria-labelledby="signs">.*?</section>', text, re.S)
    return words(m[0]) if m else ""


def asks(browser, url):
    """The page that waits for you, once the work stopped to ask."""
    end = time.monotonic() + 30
    while browser.get(url + "/status").json()["state"] == "working":
        assert time.monotonic() < end
        time.sleep(.05)
    assert browser.get(url + "/status").json()["state"] == "asking"
    return browser.get(url).text


def send(browser, path, **data):
    r = browser.post(path, data=data, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return r.headers["location"]


def pills(browser):
    return re.findall(r"\d+ writing signs?", words(browser.get("/").text))


# ------------------------------------------------------------------ the box

def test_just_want_file_shows_the_box_and_the_pill(web):  # noqa: F811
    browser, *_ = web
    resume = RESUME.replace("Kept network diagrams current", "Enhanced network diagrams")
    at = make(browser, resume=resume, letter=SIGNED)
    text = browser.get(at).text
    said = box(text)
    sound(text)
    for part in ("Writing check", "AI wording", "vital", "My vital work covers alert review.", "Enhanced", "Notes", "Resume", "Cover letter"):
        assert part in said, part
    assert "Leftovers" not in said and "Banned phrases" not in words(text)
    assert pills(browser) == ["2 writing signs"]


def test_a_clean_text_says_so(web):  # noqa: F811
    browser, *_ = web
    at = make(browser, letter="")
    assert "Nothing found" in box(browser.get(at).text) and pills(browser) == []


def test_banned_phrases_are_in_the_box(web):  # noqa: F811
    browser, *_ = web
    text = browser.get(make(browser, resume="", letter=BODY.replace("My work", "My robust work"))).text
    assert "robust" in box(text) and "robust" not in words(text.replace(re.search(r'<section class="sheet[^"]*" aria-labelledby="signs">.*?</section>', text, re.S)[0], "").split("<textarea")[0])


# ------------------------------------------------------------------ the question

def test_leftovers_wait_for_you_and_nothing_is_lost(web):  # noqa: F811
    browser, _, db = web
    url = send(browser, "/paste/files", **{**BOXES, "resume": RESUME, "letter": LEFT})
    text = asks(browser, url)
    said = sound(text)
    for part in (ASK, "[Company Name]", "Go back and fix", "Build the files anyway"):
        assert part in said, part
    h = History(db)
    assert h.all_made() == []
    assert re.search(r'<a class="button primary" href="/paste/files\?job=\w+">.{0,200}?Go back and fix', text, re.S)
    back = html.unescape(re.search(r'href="(/paste/files\?job=\w+)"', text)[1])
    assert "[Company Name]" in browser.get(back).text
    assert send(browser, url + "/build") == url
    at = done(browser, url)
    assert len(h.all_made()) == 1 and "Leftovers" in box(browser.get(at).text) and "1 writing sign" in " ".join(pills(browser))
    h.close()
    url = send(browser, "/paste/files", **{**BOXES, "resume": RESUME, "letter": LEFT + " Thanks."})
    asks(browser, url)                                          # another text: it asks again


def test_placeholders_in_the_boxes_and_the_resume_count_too(web):  # noqa: F811
    browser, *_ = web
    assert "[Company]" in asks(browser, send(browser, "/paste/files", **{**BOXES, "company": "[Company]", "resume": RESUME, "letter": ""}))
    assert "XX" in asks(browser, send(browser, "/paste/files", **{**BOXES, "resume": RESUME.replace("90 servers", "XX servers"), "letter": ""}))


def test_convert_asks_too(web):  # noqa: F811
    browser, *_ = web
    url = send(browser, "/convert", body="Here's your letter:\n\n" + BODY, company="Example Harbor Services", role="SOC Analyst")
    assert "Here's" in html.unescape(asks(browser, url))
    send(browser, url + "/build")
    text = browser.get(done(browser, url)).text
    assert "Leftovers" in box(text) and sound(text)


def test_a_letter_the_tool_writes_waits_too(site, monkeypatch):  # noqa: F811
    browser, _ = site
    from resume_forge.messages import Maker
    real = Maker.write

    def with_leftover(self):
        d = real(self)
        d.sentences[-1].text += " Call [Your Name]."
        return d
    monkeypatch.setattr(Maker, "write", with_leftover)
    url = send(browser, "/runs/1/messages", kind="cover_letter")
    assert "[Your Name]" in asks(browser, url)
    at = send(browser, url + "/fix")                            # kept without files, to be edited
    text = browser.get(at).text
    assert "[Your Name]" in text and "/files/docx" not in text
    body = html.unescape(re.search(r'<textarea name="body"[^>]*>(.*?)</textarea>', text, re.S)[1])
    url = send(browser, at + "/edit", body=body + " Really.")
    asks(browser, url)
    r = browser.post(url + "/fix", follow_redirects=False)
    assert "Really." in r.text                                  # what was typed is still there
    send(browser, url + "/build")
    assert "/files/docx" in browser.get(done(browser, url)).text


def test_a_short_message_only_shows_the_warning(site, monkeypatch):  # noqa: F811
    browser, _ = site
    from resume_forge.messages import Maker
    real = Maker.write

    def with_leftover(self):
        d = real(self)
        d.sentences[-1].text += " Call [Your Name]."
        return d
    monkeypatch.setattr(Maker, "write", with_leftover)
    assert "[Your Name]" in box(browser.get(write(browser)).text)


def test_the_run_page_has_the_box(site):  # noqa: F811
    browser, _ = site
    text = browser.get("/runs/1").text
    assert "Writing check" in box(text) and sound(text)


def test_only_a_job_that_asks_can_be_answered(web):  # noqa: F811
    browser, *_ = web
    at = send(browser, "/paste/files", **{**BOXES, "resume": RESUME, "letter": ""})
    done(browser, at)
    assert send(browser, at + "/build") != at                   # it is done: its result is shown
    assert browser.post("/messages/nothing/build", follow_redirects=False).status_code == 404


@pytest.mark.parametrize("path", ["/paste/files", "/convert"])
def test_quit_says_that_a_text_waits(web, path):  # noqa: F811
    browser, *_ = web
    data = {**BOXES, "resume": "", "letter": LEFT} if path == "/paste/files" else {"body": LEFT, "company": "A", "role": "B"}
    asks(browser, send(browser, path, **data))
    assert "Quit resume-forge?" in browser.post("/quit").text


def test_no_new_word_is_a_failed_check():
    """What fails a letter, starts a retry or refuses an edit reads the banned words, and only seven words are on both lists."""
    from resume_forge.rules import banned_in_message, wording_issues
    from resume_forge.signs import SIGNS
    both = {w for w in SIGNS if banned_in_message(f"It is {w} this.", "", True)}
    assert both == {"pivotal", "showcase", "landscape", "tapestry", "meticulous", "foster", "align with"}
    assert [w for w in SIGNS if w not in both and wording_issues(f"Wrote {w} the rules.")] == []
