"""The Messages step and page (step 6b): write, read beside the sources, copy, open in email, edit and
mark as sent. Made-up run, fake AI and a stand-in for Word: nothing is sent."""
from __future__ import annotations

import html
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from resume_forge import fit, llm
from resume_forge.history import History
from test_messages import ASK, COMPANY, MASTER, NESSUS, ROLE, FakeAI, cfg, made_run  # noqa: F401 (fixture)
from test_same_engine import FakeConverter, loop_docx, loop_master  # noqa: F401 (fixtures)
from test_web_design import Page
from test_wizard import BASE, hold
from test_wizard_results import at_score, improved, loop_site, words  # noqa: F401 (fixture)

GOOD = [(NESSUS, "exp1_b2"), (ASK,)]
WRONG = [("I scanned 900 servers with Nessus.", "exp1_b2"), (ASK,)]


def save_run(path, status="verified"):
    r = made_run()
    h = History(path)
    try:
        return h.record_run(master=MASTER, jd_raw=r["jd_raw"], company=COMPANY, role=ROLE, requirements=r["requirements"],
                            plan={**r["plan"], "header_links": []}, status=status, scores={})
    finally:
        h.close()


@pytest.fixture
def site(cfg, tmp_path, monkeypatch):  # noqa: F811
    """(browser, fake AI) with run 1 verified and run 2 not."""
    from resume_forge.web.app import create_app
    ai = FakeAI(*GOOD)
    monkeypatch.setattr(llm, "make_client", lambda p: ai)
    monkeypatch.setenv("RF_TEST_KEY", "not-a-real-key")
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: FakeConverter())
    cfg.update(history_file=str(tmp_path / "h.db"), output_dir=str(tmp_path / "out"), roles={}, cache=False, providers={
        "fake": {"base_url": "https://api.example.com/v1", "api_key_env": "RF_TEST_KEY", "model": "example/model"}})
    save_run(tmp_path / "h.db")
    save_run(tmp_path / "h.db", "unverified")
    return TestClient(create_app(cfg), base_url=BASE, headers={"origin": BASE}), ai


def done(web, url):
    """The address of the written message, once the work ends."""
    end = time.monotonic() + 30
    while time.monotonic() < end:
        s = web.get(url + "/status").json()
        if s["state"] != "working":
            assert s["state"] == "ready", s
            return s["next"]
        time.sleep(0.05)
    raise AssertionError("the work did not end")


def write(web, kind="cold_email", base="/runs/1", **boxes):
    r = web.post(f"{base}/messages", data={"kind": kind, **boxes}, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return done(web, r.headers["location"])


def copied(page):
    """What the Copy button copies."""
    return html.unescape(re.search(r'<pre class="copy-text"[^>]*>(.*?)</pre>', page, re.S).group(1))


# ------------------------------------------------------------------ the form

def test_the_form_has_every_box_and_says_what_is_sent(site):
    web, ai = site
    page = web.get("/runs/1/messages").text
    p = Page(page)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    text = words(page)
    for part in ("Cover letter", "Cold email", "LinkedIn connection note", "LinkedIn message", "Referral ask", "Follow-up",
                 "Why this company", "Why this role", "Anything else", "Recipient's name", "Recipient's title",
                 "For a cover letter", "For the other types", "code adds one sentence on where you can work",
                 "Short facts only, like recruiter or met at a job fair.", "stay on this computer"):
        assert part in text, part
    assert not ai.calls and "still to come" not in text and "every bullet" not in text


def test_one_strong_match_says_a_letter_may_not_be_worth_sending(site, monkeypatch):
    from resume_forge.matches import Match
    web, _ = site
    one = [Match("exp1_b2", "Nessus", "required", "job", "Analyst", "Scanned 90 servers.", more=("exp1_b1", "A second line of this job."))]
    monkeypatch.setattr("resume_forge.web.app.for_letter", lambda *a: one)
    text = words(web.get("/runs/1/messages").text)
    assert "a cover letter may not be worth sending" in text and "Also: A second line of this job." in text
    monkeypatch.setattr("resume_forge.web.app.for_letter", lambda *a: one * 2)
    assert "may not be worth sending" not in words(web.get("/runs/1/messages").text)


def test_a_message_is_written_once_and_saved_with_the_run(site):
    web, ai = site
    url = write(web, why_role="I like log work.", to_name="Dana Whitlock", to_role="Recruiter", how="Met at a job fair")
    assert url == "/runs/1/messages/1" and len(ai.calls) == 1
    page = web.get(url).text
    for part in ("Cold email", "to Dana Whitlock", "Hi Dana,", NESSUS, "Scanned 90 servers with Nessus every quarter",
                 "Style notes", "example/model"):
        assert part in words(page), part
    assert copied(page).startswith("Hi Dana,\n\n" + NESSUS) and copied(page).endswith("Best regards,\nAlex Rivera")
    for _ in range(2):
        web.get(url)
    assert len(ai.calls) == 1
    for place in ("/runs/1", "/runs/1/messages", "/"):
        assert f'href="{url}"' in web.get(place).text, place


def test_pressed_twice_it_asks_once(site):
    web, ai = site
    go = hold(ai)
    first = web.post("/runs/1/messages", data={"kind": "cold_email"}, follow_redirects=False).headers["location"]
    assert go.asked.wait(10)
    again = web.post("/runs/1/messages", data={"kind": "cold_email"}, follow_redirects=False)
    other = web.post("/runs/1/messages", data={"kind": "cover_letter", "why_role": "Mine to keep."})
    go.set()
    done(web, first)
    assert again.headers["location"] == first and other.status_code == 409 and "Mine to keep." in other.text
    assert len(ai.calls) == 1


def test_a_box_with_a_name_keeps_what_you_typed(site):
    web, ai = site
    r = web.post("/runs/1/messages", data={"kind": "cold_email", "to_name": "Dana Whitlock", "how": "Dana spoke at my school"})
    assert r.status_code == 400 and "Nothing was sent" in r.text and "Dana spoke at my school" in r.text and not ai.calls


def test_an_unverified_resume_gets_no_messages(site):
    web, ai = site
    page = words(web.get("/runs/2/messages").text)
    assert "did not pass" in page and "Why this company" not in page
    assert web.post("/runs/2/messages", data={"kind": "cold_email"}).status_code == 400 and not ai.calls


def test_a_failed_call_is_explained_and_can_be_tried_again(site, monkeypatch):
    web, ai = site
    ai.sentences = []
    url = web.post("/runs/1/messages", data={"kind": "cold_email"}, follow_redirects=False).headers["location"]
    while web.get(url + "/status").json()["state"] == "working":
        time.sleep(0.05)
    page = web.get(url).text
    assert "returned no text" in page and "Try again" in page
    ai.sentences = GOOD
    web.post(url + "/retry", follow_redirects=False)
    assert done(web, url) == "/runs/1/messages/1"


# ------------------------------------------------------------------ unverified, copy and email

def test_an_unverified_message_is_labeled_everywhere(site):
    web, ai = site
    ai.sentences = WRONG
    page = web.get(write(web)).text
    text = words(page)
    assert "900" in text and "Copy (unverified)" in text and "Open in email (unverified)" in text
    assert "Unverified" in words(web.get("/runs/1/messages").text) and "(unverified)" in words(web.get("/").text)


def test_a_connection_note_that_is_too_long_cannot_be_copied(site):
    web, ai = site
    ai.sentences = [(NESSUS + " " + NESSUS + " " + NESSUS + " " + NESSUS, "exp1_b2")]
    page = web.get(write(web, "connection_note")).text
    assert 'class="copy"' not in page and "too long to copy" in words(page) and "Open in email" not in page
    ai.sentences = [("At my analyst job I scanned 90 servers with Nessus.", "exp1_b2"), ("Could we connect?",)]
    page = web.get(write(web, "connection_note")).text
    assert 'class="copy"' in page and "Copy (unverified)" not in page and "Open in email" not in page


def test_open_in_email_keeps_every_character_and_no_address(site):
    web, ai = site
    page = web.get(write(web, anything="50% & more? \u00e9 #1")).text
    web.post("/runs/1/messages/1/edit", data={"body": NESSUS + "\n\n50% & more? \u00e9 #1 + 2. " + ASK})
    page = web.get("/runs/1/messages/1").text
    link = html.unescape(re.search(r'href="(mailto:[^"]*)"', page).group(1))
    parts = urlsplit(link)
    assert parts.path == "" and "@" not in link
    sent = parse_qs(parts.query, strict_parsing=True)
    assert sent["subject"] == [f"{ROLE} role: Nessus and Wireshark"]
    assert sent["body"][0].replace("\r\n", "\n") == copied(page) and "50% & more? \u00e9 #1 + 2." in copied(page)


def test_stored_text_is_escaped(site):
    web, ai = site
    url = write(web, to_name="<script>alert(1)</script>")
    for page in (web.get(url).text, web.get("/runs/1/messages").text, web.get("/").text):
        assert "<script>alert" not in page and "&lt;script&gt;" in page


# ------------------------------------------------------------------ your edits, and sent

def test_your_edit_is_checked_without_the_ai(site):
    web, ai = site
    url = write(web)
    r = web.post(url + "/edit", data={"body": NESSUS + " I leverage Python daily. " + ASK}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == url
    page = words(web.get(url).text)
    assert "Added by you" in page and "leverage" in page and "Unverified" in page and len(ai.calls) == 1
    r = web.post(url + "/edit", data={"body": "  "})
    assert r.status_code == 400 and "empty" in r.text and NESSUS in words(r.text)


def test_mark_as_sent_is_shown_in_history(site):
    web, ai = site
    url = write(web, to_name="Dana Whitlock")
    web.post(url + "/sent", data={"date": "2026-12-26"})
    for place in (url, "/runs/1/messages", "/runs/1", "/"):
        text = words(web.get(place).text)
        assert "ent" in text and "2026-12-26" in text, place
    assert "Cold email to Dana Whitlock" in words(web.get("/").text)
    assert web.post(url + "/sent", data={"date": "soon"}).status_code == 400


def test_a_follow_up_uses_the_earlier_message(site):
    web, ai = site
    write(web)
    web.post("/runs/1/messages/1/sent", data={"date": "2026-12-20"})
    assert "Cold email" in words(re.search(r'<select name="earlier".*?</select>', web.get("/runs/1/messages").text, re.S).group())
    ai.sentences = [("I wrote to you on December 20 about the role.", "sent"), (ASK,)]
    page = words(web.get(write(web, "follow_up", earlier="1")).text)
    assert NESSUS in ai.sent() and "follows" in page and "Unverified" not in page


def test_a_message_is_deleted_only_when_confirmed(site):
    web, ai = site
    url = write(web)
    assert "Delete this message" in words(web.get(url).text)
    assert web.post(url + "/delete").status_code == 400 and web.get(url).status_code == 200
    r = web.post(url + "/delete", data={"sure": "yes"}, follow_redirects=False)
    assert r.headers["location"] == "/runs/1/messages" and web.get(url).status_code == 404


# ------------------------------------------------------------------ cover letters

def test_a_cover_letter_has_its_files(site, tmp_path):
    web, ai = site
    url = write(web, "cover_letter")
    page = web.get(url).text
    assert "Dear Hiring Manager," in page and "Download .docx" in page and "Open in email" not in page
    r = web.get(url + "/files/pdf")
    assert r.content.startswith(b"%PDF") and "Alex_Rivera_Cover_Letter_Example_Harbor_Services.pdf" in r.headers["content-disposition"]
    ai.sentences = WRONG
    bad = web.get(write(web, "cover_letter")).text
    assert "Download .docx (unverified)" in bad and "Download .pdf (unverified)" in bad


def test_editing_a_letter_makes_its_files_again(site):
    web, ai = site
    url = write(web, "cover_letter")
    before = web.get(url + "/files/docx").content
    r = web.post(url + "/edit", data={"body": NESSUS + "\n\nThis part is mine."}, follow_redirects=False)
    assert done(web, r.headers["location"]) == url
    assert "This part is mine." in web.get(url).text and web.get(url + "/files/docx").content != before
    assert len(ai.calls) == 1


# ------------------------------------------------------------------ in the wizard

def test_messages_is_a_step_between_review_and_export(loop_site, sample_jd):  # noqa: F811
    web, ai = loop_site
    url = at_score(web, sample_jd)
    improved(web, url)
    assert f'href="{url}/messages"' in web.get(url + "/review").text
    page = web.get(url + "/messages").text
    assert "Step 7 of 8: Cover letter" in words(page) and f'href="{url}/export"' in page
    assert page.count('aria-current="step"') == 1 and "Why this company" in page
    assert "Step 8 of 8: Export" in words(web.get(url + "/export").text)


def test_the_wizard_and_the_run_page_share_the_message(site, monkeypatch):
    """Written from the wizard, it comes back to the wizard and is on the run's page too."""
    from types import SimpleNamespace

    from resume_forge.web.wizard import Job
    web, ai = site
    job = Job({}, {}, "", {"jd": "", "company": COMPANY, "role": ROLE})
    job.id, job.part, job.run = "done", "improving", SimpleNamespace(recorded=1, job=SimpleNamespace(requirements={}))
    web.app.state.wizard._jobs["done"] = job
    url = write(web, base="/new/done")
    assert url == "/new/done/messages/1"
    here, there = web.get(url).text, web.get("/runs/1/messages/1").text
    assert copied(here) == copied(there) and "Step 7 of 8" in words(here) and "Step 7 of 8" not in words(there)
    assert 'href="/new/done/export"' in here
