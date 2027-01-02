"""Bring your own cover letter: the request to copy, the boxes kept per run, the letter you paste, and Export. Made-up data, no AI."""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from resume_forge import own_letter
from resume_forge.history import MIGRATIONS, SCHEMA, History
from resume_forge.pasted_letter import MARK
from tab import Tab, browser as find_browser
from test_message_pages import done, site, words, write  # noqa: F401 (fixture)
from test_messages import COMPANY, MASTER, ROLE, cfg, made_run  # noqa: F401 (fixture)
from test_pasted_letter import BODY
from test_pasted_letter_pages import KEY, web  # noqa: F401 (fixture)
from test_web_design import Page

WARNING = "This resume is unverified. Fix it before sending this letter with it."
BOXES = {"why_company": "It guards\n hospitals.", "why_role": "Night work suits me.", "to_name": "Dana Whitlock", "to_title": "SOC Manager"}


def run_with(jd="Pasted posting.\r\n\r\n- Watch alerts", setup="not stated", **plan):
    r = made_run(jd_raw=jd)
    return {**r, "requirements": {**r["requirements"], "work_setup": setup}, "plan": {**r["plan"], **plan}}


@pytest.fixture
def step(web):  # noqa: F811
    """The wizard's address of the finished run 1 (or another), without tailoring."""
    from resume_forge.web.wizard import Job

    def at(rid=1):
        job = Job({}, {}, "", {"jd": "", "company": COMPANY, "role": ROLE})
        job.id, job.part, job.run = f"done{rid}", "improving", SimpleNamespace(recorded=rid, job=SimpleNamespace(requirements={}), loop=None)
        web[0].app.state.wizard._jobs[job.id] = job
        return f"/new/{job.id}"
    return at


def preview(page: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", re.search(r'<pre class="[^"]*copy-block[^>]*>(.*?)</pre>', page, re.S)[1]))


# ------------------------------------------------------------------ the text of the request

def test_the_request_has_exactly_this_layout():
    text = own_letter.request_text(run_with("Location: Salem, OR\r\nWatch alerts."), BOXES)
    top, _, resume = text.partition("My resume:\n")
    assert top == (f"Company: {COMPANY} | Role: {ROLE} | Location: Salem, OR\nWhy this company: It guards hospitals.\nWhy this role: Night work suits me.\n"
                   "Recipient: Dana Whitlock, SOC Manager\nPosting:\nLocation: Salem, OR\nWatch alerts.\n")
    assert resume == own_letter.resume_text(run_with()["plan"])


def test_empty_boxes_stay_empty():
    lines = own_letter.request_text(run_with(), {}).split("\n")
    assert [x.strip() for x in lines[1:5]] == ["Why this company:", "Why this role:", "Recipient:", "Posting:"]
    assert "Recipient: SOC Manager" in own_letter.request_text(run_with(), {"to_title": "SOC Manager"})


@pytest.mark.parametrize("jd,setup,said", [
    ("Location: Salem, OR", "onsite", "Salem, OR"), ("We are in Salem, OR.", "hybrid", "Salem, OR"), ("Work from anywhere.", "remote", "remote"),
    ("Location: Remote", "not stated", "remote"), ("Watch alerts.", "not stated", "not stated"), ("Location: Toronto, Canada", "not stated", "Toronto, Canada")])
def test_the_location(jd, setup, said):
    assert own_letter.job_location(run_with(jd, setup)) == said


def test_the_resume_is_plain_text_in_page_order_without_the_contact_header():
    header = ["Alex Rivera", "Larkspur Hollow, OR | (555) 010-0100 | alex.rivera@example.com | linkedin.com/in/alex-example"]
    skills = [{"id": "s", "label": "Tools", "items": ["Nessus", "Wireshark"]}]
    plan = {**run_with(header=header, skills=skills)["plan"], "header_links": [{"text": "x", "url": "https://github.com/alex-example"}]}
    plan["experience"] = json.loads(json.dumps(plan["experience"]))
    plan["experience"][0]["bullets"][0].update(text="Scanned **90** servers.", bold=["90"])
    text = own_letter.resume_text(plan)
    heads = ["Education", "Certifications", "Technical Skills", "Professional Experience", "Projects"]
    assert [x for x in text.split("\n") if x in heads] == heads
    for part in ("Tools: Nessus, Wireshark", "Scanned 90 servers.", *(f"{j['title']}, {j['company']}, {j['dates']}" for j in plan["experience"])):
        assert part in text.split("\n"), part
    for gone in ("Alex Rivera", "555", "@", "linkedin", "github.com", "**", "\u2022", "\t"):
        assert gone not in text, gone
    kept = {p["id"]: p["name"].split(" |")[0] for p in plan["projects"]}
    assert kept["proj1"] in text and all(name not in text for i, name in kept.items() if i not in ("proj1", "proj3"))


# ------------------------------------------------------------------ the step

def test_the_step_shows_the_choice(web, step):  # noqa: F811
    browser, _, _ = web
    url = step()
    text = browser.get(url + "/messages").text
    p, said = Page(text), words(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons and "Step 7 of 8: Cover letter" in said
    for part in ("resume-forge cover letter", "Bring your own cover letter", "Skip cover letter", "Short messages"):
        assert part in said, part
    assert f'href="{url}/messages?write=cover_letter"' in text and f'href="{url}/own-letter"' in text
    assert re.search(rf'<a[^>]*href="{url}/export"[^>]*>\s*Skip cover letter', text)
    kinds = re.findall(r'<option value="(\w+)"', text)
    assert "cover_letter" not in kinds and {"cold_email", "linkedin_message", "connection_note"} <= set(kinds)
    ai = browser.get(url + "/messages?write=cover_letter").text
    assert '<option value="cover_letter" selected>' in ai and "For a cover letter" in ai
    assert "Bring your own cover letter" not in words(browser.get("/runs/1/messages").text), "that page stays as it was"


def test_the_ai_letter_still_works_from_the_step(web, step):  # noqa: F811
    browser, ai, _ = web
    url = step()
    r = browser.post(url + "/messages", data={"kind": "cover_letter", "to_name": KEY})
    assert r.status_code == 400 and '<option value="cover_letter" selected>' in r.text
    assert write(browser, "cover_letter", base=url).startswith(url + "/messages/") and ai.calls


# ------------------------------------------------------------------ screen 1

@pytest.mark.parametrize("base", ["run", "wizard"])
def test_the_request_page_and_its_boxes(web, step, base):  # noqa: F811
    browser, ai, db = web
    base = "/runs/1" if base == "run" else step()
    text = browser.get(base + "/own-letter").text
    p = Page(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons and WARNING not in words(text)
    r = browser.post(base + "/own-letter", data={**BOXES, "do": "copy"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == base + "/own-letter"
    page = browser.get(base + "/own-letter").text
    h = History(db)
    assert preview(page) == own_letter.request_text(h.run(1), BOXES)
    h.close()
    assert "Dana Whitlock" in browser.get("/runs/1/own-letter").text, "kept with the run"
    assert "Dana Whitlock" not in browser.get("/runs/2/own-letter").text
    r = browser.post(base + "/own-letter", data={"find_one": "yes", "why_company": "My own reason.", "do": "continue"}, follow_redirects=False)
    assert r.headers["location"] == base + "/own-letter/text"
    page = browser.get(base + "/own-letter").text
    assert "Why this company: find one\n" in preview(page) and re.search(r'name="find_one"[^>]* checked', page) and ai.calls == []
    assert re.search(r'name="why_company"[^>]* readonly>My own reason\.</textarea>', page), "greyed out, with the words that were typed"
    browser.post(base + "/own-letter", data={"why_company": "My own reason.", "do": "copy"})
    page = browser.get(base + "/own-letter").text
    assert "Why this company: My own reason.\n" in preview(page) and not re.search(r'name="why_company"[^>]* readonly', page)


def test_find_one_saved_the_old_way_is_a_tick(web):  # noqa: F811
    browser, _, db = web
    h = History(db)
    h.save_letter_boxes(1, {"why_company": "find one", "why_role": "", "to_name": "", "to_title": ""})
    h.close()
    page = browser.get("/runs/1/own-letter").text
    assert "Why this company: find one\n" in preview(page) and re.search(r'name="find_one"[^>]* checked', page)
    assert re.search(r'name="why_company"[^>]* readonly></textarea>', page)


@pytest.mark.parametrize("box", ["why_company", "why_role", "to_name", "to_title"])
def test_a_key_is_refused_in_each_box(web, step, box):  # noqa: F811
    browser, _, db = web
    for base in ("/runs/1", step()):
        r = browser.post(base + "/own-letter", data={"why_role": "kept words", box: f"some words {KEY}", "do": "copy"})
        assert r.status_code == 400 and "looks like a key" in r.text and "some words" in r.text and KEY not in r.text
    assert KEY.encode() not in db.read_bytes() and b"some words" not in db.read_bytes()


def test_long_boxes_are_refused(web):  # noqa: F811
    r = web[0].post("/runs/1/own-letter", data={"why_role": "x" * 2001, "do": "continue"})
    assert r.status_code == 400 and "too long" in r.text


# ------------------------------------------------------------------ screen 2, and after it

def paste(browser, base, body=BODY):
    page = browser.get(base + "/own-letter/text").text
    p = Page(page)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and page.count("<textarea") == 1
    hidden = {k: html.unescape(v) for k, v in re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page)}
    r = browser.post("/convert", data={**hidden, "body": body}, follow_redirects=False)
    return r, hidden


def test_the_letter_goes_through_convert_and_comes_back_to_the_step(web, step):  # noqa: F811
    browser, ai, db = web
    url = step()
    browser.post(url + "/own-letter", data={**BOXES, "do": "continue"})
    assert "Dear Dana Whitlock," in browser.get(url + "/own-letter/text").text
    r, _ = paste(browser, url, f"Dear Team,\n\n{BODY}\n\nSincerely,\nAlex Rivera")
    at = done(browser, r.headers["location"])
    assert at.startswith(url + "/messages/")
    page = browser.get(at).text
    assert "Step 7 of 8" in words(page) and "Dear Dana Whitlock," in page and "Dear Team," in page and MARK in page and f'href="{url}/export"' in page
    export = browser.get(url + "/export").text
    mid = at.rsplit("/", 1)[1]
    for part in (f'href="/runs/1/messages/{mid}/files/docx"', f'href="/runs/1/messages/{mid}/files/pdf"', MARK):
        assert part in export, part
    assert MARK in browser.get("/").text and MARK in browser.get("/runs/1").text and ai.calls == []
    edit = dict(re.findall(r'<input type="hidden" name="(run|message|base)" value="([^"]*)"', page.split("Edit the text", 1)[1]))
    r = browser.post("/convert", data={**edit, "body": BODY + "\n\nOne more line."}, follow_redirects=False)
    assert done(browser, r.headers["location"]) == at and "One more line." in browser.get(f"/runs/1/messages/{mid}").text


def test_outside_the_wizard_it_ends_on_the_run(web):  # noqa: F811
    browser, _, _ = web
    r, _ = paste(browser, "/runs/2")
    assert done(browser, r.headers["location"]).startswith("/runs/2/messages/")


def test_errors_stay_on_the_second_screen(web, step):  # noqa: F811
    browser, _, _ = web
    url = step()
    r, hidden = paste(browser, url, "")
    assert r.status_code == 400 and "Paste the letter first." in r.text and "Step 7 of 8" in words(r.text) and r.text.count("<textarea") == 1
    r, _ = paste(browser, url, f"kept words {KEY}")
    assert r.status_code == 400 and "looks like a key" in r.text and "kept words" in r.text and KEY not in r.text
    hidden["base"] = "/new/gone"                                # the application was closed: the letter is still made, for the run
    r = browser.post("/convert", data={**hidden, "body": BODY}, follow_redirects=False)
    assert done(browser, r.headers["location"]).startswith("/runs/1/messages/")


def test_an_unverified_run_gets_a_warning_on_both_screens_and_is_not_blocked(web, step):  # noqa: F811
    browser, ai, _ = web
    for base in ("/runs/2", step(2)):
        for screen in ("/own-letter", "/own-letter/text"):
            assert WARNING in words(browser.get(base + screen).text), base + screen
        r, _ = paste(browser, base)
        assert done(browser, r.headers["location"]).startswith(base)
    assert WARNING not in words(browser.get("/runs/1/own-letter/text").text) and ai.calls == []
    page = words(browser.get(step(2) + "/messages").text)
    assert "Bring your own cover letter" in page and "did not pass its checks" in page


def test_a_run_has_one_button_for_your_own_letter(web):  # noqa: F811
    for rid, status in ((1, "verified"), (2, "not")):
        text = web[0].get(f"/runs/{rid}").text
        assert text.count(f'href="/runs/{rid}/own-letter"') == 1 and "/convert" not in text and "Convert to cover letter" not in text
        assert ("You can still bring your own cover letter." in text) is (status == "not")


@pytest.mark.parametrize("base", ["run", "step"])
def test_the_first_screen_goes_straight_to_the_paste_box(web, step, base):  # noqa: F811
    base = "/runs/1" if base == "run" else step()
    text = web[0].get(base + "/own-letter").text
    said = re.search(r'<button form="own" name="do" value="continue"[^>]*>I already have the letter', text)
    assert said and text.index('<form id="own"') > said.start(), "in the title, above the boxes"


@pytest.mark.skipif(find_browser() is None, reason="needs Edge or Chrome")
def test_i_already_have_the_letter_keeps_what_was_typed(web, tmp_path):  # noqa: F811
    t = Tab(web[0].app, tmp_path)
    try:
        t.do("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"], origin=t.base)
        t.do("Emulation.setFocusEmulationEnabled", enabled=True)
        t.go("/runs/1/own-letter")
        t.click("[name=to_name]")
        t.type("Dana Whitlock")
        t.click(".title button[value=continue]")
        t.at("/runs/1/own-letter/text")
        assert t.asked == 0 and "Dear Dana Whitlock," in t.js("document.body.textContent")
        t.go("/runs/1/own-letter")
        t.click("[name=to_title]")
        t.type("Manager")
        t.press("Enter")                                    # in a box it still copies, as before
        t.until("!document.getElementById('copied').hidden")
        assert t.js("location.pathname") == "/runs/1/own-letter"
        t.leave('nav a[href="/new"]')
        t.at("/new")
        assert t.asked == 0                                 # and it is saved, so leaving doesn't ask
    finally:
        t.close()


def test_every_place_it_is_offered(web):  # noqa: F811
    browser, _, _ = web
    for rid in (1, 2):
        assert f'href="/runs/{rid}/own-letter"' in browser.get(f"/runs/{rid}").text
    page = browser.get("/letters").text
    assert 'action="/own-letter"' in page and re.findall(r'<option value="(\d)">Run', page) == ["2", "1"]
    assert browser.get("/own-letter?run=2", follow_redirects=False).headers["location"] == "/runs/2/own-letter"
    assert browser.get("/own-letter?run=99").status_code == browser.get("/own-letter?run=x").status_code == browser.get("/runs/99/own-letter").status_code == 404


# ------------------------------------------------------------------ History

def test_the_boxes_go_with_the_run(web):  # noqa: F811
    browser, _, db = web
    browser.post("/runs/1/own-letter", data={**BOXES, "do": "copy"})
    assert "Bring your own cover letter" in words(browser.get("/runs/1/delete").text)
    h = History(db)
    h.delete_run(1)
    assert h.letter_boxes(1) == {} and h.con.execute("SELECT COUNT(*) FROM letter_boxes").fetchone()[0] == 0
    h.close()


def test_a_version_5_file_is_backed_up_and_upgraded(tmp_path):
    import sqlite3
    con = sqlite3.connect(tmp_path / "h.db")
    con.executescript(SCHEMA + "".join(sql + ";" for v, sql in MIGRATIONS if v <= 5) + "PRAGMA user_version = 5;")
    con.close()
    h = History(tmp_path / "h.db")
    assert h._version() == 10 and h.letter_boxes(1) == {} and len(list((tmp_path / "backups").glob("*version5.db"))) == 1
    h.close()


# ------------------------------------------------------------------ in a real browser

@pytest.mark.skipif(find_browser() is None, reason="needs Edge or Chrome")
def test_the_preview_follows_the_boxes_and_copy_copies_it(web, tmp_path):  # noqa: F811
    browser, ai, db = web
    t = Tab(browser.app, tmp_path)
    typed = "const type=(n,v)=>{const b=document.querySelector(`[name=${n}]`); b.value=v; b.dispatchEvent(new Event('input',{bubbles:true}))};"
    seen = "document.querySelector('.copy-block').textContent"
    try:
        t.do("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"], origin=t.base)
        t.do("Emulation.setFocusEmulationEnabled", enabled=True)
        t.go("/runs/1/own-letter")
        t.js(typed + "type('why_company',' It  guards\\n hospitals. '); type('why_role','Nights.'); type('to_name','Dana'); type('to_title','Manager')")
        assert "\nWhy this company: It guards hospitals.\nWhy this role: Nights.\nRecipient: Dana, Manager\nPosting:\n" in t.js(seen)
        t.click("[name=find_one]")
        assert "Why this company: find one\n" in t.js(seen)
        assert t.js("(b => [b.readOnly, b.value.trim()])(document.querySelector('[name=why_company]'))") == [True, "It  guards\n hospitals."]
        t.click("[name=why_company]")
        t.type("nothing")
        assert "nothing" not in t.js("document.querySelector('[name=why_company]').value")
        t.click("[name=find_one]")
        assert "Why this company: It guards hospitals.\n" in t.js(seen)
        t.click("button[data-copies]:not([hidden])")
        t.until("!document.getElementById('copied').hidden")
        h = History(db)
        assert t.js("navigator.clipboard.readText()").replace("\r\n", "\n") == t.js(seen) == own_letter.request_text(h.run(1), h.letter_boxes(1))
        h.close()
        t.click("#copied a")
        t.at("/runs/1/own-letter/text")
        assert ai.calls == []
    finally:
        t.close()


@pytest.mark.skipif(find_browser() is None, reason="needs Edge or Chrome")
def test_leaving_the_request_asks_only_with_unsaved_boxes(web, tmp_path):  # noqa: F811
    t = Tab(web[0].app, tmp_path)
    box, away = "[name=why_role]", 'nav a[href="/new"]'
    value = f"document.querySelector('{box}').value"

    def here(path):
        assert t.js("location.pathname") == path
    try:
        t.do("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"], origin=t.base)
        t.do("Emulation.setFocusEmulationEnabled", enabled=True)
        t.go("/runs/1/own-letter")
        t.click(box)
        t.leave(away)
        t.at("/new")
        assert t.asked == 0                                 # nothing was typed
        t.go("/runs/1/own-letter")
        t.click(box)
        t.type("Nights.")
        t.answer = False
        t.leave(away)
        assert t.asked == 1 and t.js(value) == "Nights."    # stayed, with the text
        here("/runs/1/own-letter")
        t.click("button[data-copies]:not([hidden])")
        t.until("!document.getElementById('copied').hidden")
        t.leave(away)
        t.at("/new")
        assert t.asked == 1                                 # Copy saved it
        t.go("/runs/1/own-letter")
        t.click("[name=find_one]")
        t.leave(away)
        assert t.asked == 2                                 # the tick is kept too
        t.click("button[value=continue]")
        t.at("/runs/1/own-letter/text")
        t.js("history.back()")
        t.at("/runs/1/own-letter")
        assert t.js("document.querySelector('[name=find_one]').checked")
        t.click("#request")
        t.leave(away)
        t.at("/new")
        assert t.asked == 2                                 # Continue saved it, also after Back
        t.go("/runs/1/own-letter")
        t.click(box)
        t.type(" " + KEY)
        t.click("button[value=continue]")
        t.until("document.querySelector('.error') !== null")
        t.click("#request")
        t.leave(away)
        assert t.asked == 3                                 # refused, so nothing was saved
        here("/runs/1/own-letter")
    finally:
        t.answer = True
        t.close()
