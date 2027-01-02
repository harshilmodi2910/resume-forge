"""The Answers page, the questions of each entry, Paste from AI chat and Copy for AI chat, in the browser. Made-up data, no AI."""
from __future__ import annotations

import html
import json
import logging
import re

import pytest
from tab import Tab
from tab import browser as find_browser

from resume_forge import external, own_letter, privacy
from resume_forge.history import History
from test_answers import COUNTS, MINE, SCHOOL
from test_external_pages import answer_to, copy, db, fields, finish, paste, site  # noqa: F401 (fixture)
from test_history import record
from test_history_actions import h, web, words  # noqa: F401 (fixtures)
from test_same_engine import loop_docx, loop_master  # noqa: F401 (fixtures)
from test_tracker import made
from test_web_design import Page

SECRET = "Zebra-Quartz-77"


@pytest.fixture
def bank(web, tmp_path):  # noqa: F811
    (tmp_path / "master.json").write_text(json.dumps(SCHOOL), encoding="utf-8")
    (tmp_path / "profile.yaml").write_text("work_setup: [hybrid]\nwilling_to_relocate: true\nlocations: [\"Austin, TX\"]\n", encoding="utf-8")
    return web


def sound(text):
    p = Page(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    return words(text)


def boxes(text) -> dict:
    """Every box of the Answers page as a browser sends it."""
    form = re.search(r'<form[^>]*action="/answers".*?</form>', text, re.S)[0]
    out = {n: html.unescape(v) for n, v in re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', form) if not n.startswith("extra_private") and n != "extra_remove"}
    return out | {n: html.unescape(v).removeprefix("\n") for n, v in re.findall(r'<textarea[^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', form, re.S)}


# ------------------------------------------------------------------ the bank

def test_the_answers_page(bank):
    text = bank.get("/answers").text
    said = sound(text)
    for part in ("Answer bank", "Total professional years", "Security or network years", "Python development years", "Junior Security Analyst", "Jan 2024 - Aug 2024", "Notice period",
                 "hybrid", "LinkedIn", "GPA: 3.85", "SY0-701", "Work authorization", "Sponsorship", "Clearance", "Salary expectations", "Voluntary questions", "Private", "Add answer"):
        assert part in said, part
    assert re.search(r'<a href="/answers" aria-current="page">Answers', text) and 'href="/master/edit"' in text
    assert text.count('class="copy"') == 6                              # the lines from the master; nothing else is filled in


def test_saving_and_copying(bank, tmp_path):
    sent = {**boxes(bank.get("/answers").text), "total_years": "3", "total_years.note": "since 2023", "salary": SECRET, "extra_label": "Favorite tool", "extra_answer": "Splunk"}
    r = bank.post("/answers", data=sent, follow_redirects=False)
    assert r.status_code == 303 and (tmp_path / "answers.yaml").exists()
    text = bank.get("/answers").text
    assert text.count('class="copy"') == 9 and "Favorite tool" in text and "since 2023" in text
    hidden = [x for x in re.findall(r"<details[^>]*>.*?</details>", text, re.S) if SECRET in x]
    assert hidden and "open" not in hidden[0].split(">")[0] and SECRET not in re.sub(r"<details.*?</details>", "", text, flags=re.S)
    r = bank.post("/answers", data=sent)
    assert r.status_code == 409 and "changed" in words(r.text) and "Favorite tool" in r.text      # made for an older file: nothing is lost
    sent = {**boxes(bank.get("/answers").text), "extra_remove": "0"}
    bank.post("/answers", data=sent)
    assert "Favorite tool" not in bank.get("/answers").text


def test_a_damaged_file_is_left_alone(bank, tmp_path):
    (tmp_path / "answers.yaml").write_text("a: [", encoding="utf-8")
    r = bank.get("/answers")
    assert "could not be read" in words(r.text) and 'action="/answers"' not in r.text
    assert (tmp_path / "answers.yaml").read_text() == "a: ["


# ------------------------------------------------------------------ the section of an entry

def add(web, key, **q):  # noqa: F811
    return web.post(f"/questions/{key}", data={"question": "Why us?", "unit": "characters", "most": "20", "answer": "I like clinics.", **q}, follow_redirects=False)


@pytest.fixture
def entries(h, tmp_path):  # noqa: F811
    rid, mid = record(h, tmp_path, master=SCHOOL), made(h, tmp_path)
    job = h.con.execute("SELECT job_id, master_id FROM runs").fetchone()
    h.con.execute("INSERT INTO letters (created_at, master_id, job_id, company, role, source, run_id, requirements, plan) SELECT created_at, master_id, job_id, company, role, 'run', id, requirements, plan FROM runs")
    h.con.commit()
    assert job
    return {"R": (f"R{rid}", f"/runs/{rid}"), "M": (f"M{mid}", f"/paste/files/{mid}"), "L": ("L1", "/letters/1/messages")}


@pytest.mark.parametrize("kind", ["R", "L", "M"])
def test_every_entry_has_the_section(web, entries, kind):  # noqa: F811
    key, at = entries[kind]
    assert "Application questions" in words(web.get(at).text)
    r = add(web, key)
    assert r.status_code == 303 and r.headers["location"] == f"{at}#questions"
    text = web.get(at).text
    said = sound(text)
    assert "Why us?" in said and "15 / 20 characters" in said and "some forms count it as 2" in said and "\nI like clinics." in text
    r = add(web, key, answer="I like clinics, a lot of them.\r\nYes.", id="1")
    text = web.get(at).text
    assert "35 / 20 characters" in words(text) and "cut 15 characters" in words(text)
    assert "1 answer over the limit" in words(web.get("/").text)
    web.post(f"/questions/{key}/1/delete", data={"sure": "yes"})
    assert "Why us?" not in web.get(at).text


def test_a_wrong_limit_keeps_what_was_typed(web, entries):  # noqa: F811
    r = add(web, "R1", most="many", answer="Kept <b>text</b>")
    assert r.status_code == 400 and "Kept &lt;b&gt;text" in r.text and "number" in words(r.text)
    sound(r.text)
    assert add(web, "R1", question=" ").status_code == 400 and add(web, "R9").status_code == 404 and add(web, "X1").status_code == 404


def test_a_private_answer_is_hidden_and_asks_you_to_check(web, entries, h):  # noqa: F811
    add(web, "R1", question="Do you need sponsorship?", answer=SECRET + " is crucial")
    add(web, "R1", question="Something else?", answer="Plain", private="yes")
    text = web.get("/runs/1").text
    assert words(text).count("Check this one yourself") == 2
    outside = text
    while (cut := re.sub(r"<details(?:(?!<details).)*?</details>", "", outside, flags=re.S)) != outside:
        outside = cut
    assert SECRET not in outside and "crucial" not in words(outside)
    assert SECRET not in web.get("/").text and SECRET not in web.get("/tracker").text and "crucial" not in web.get("/").text


def test_the_checks_are_beside_the_answer(web, entries, tmp_path):  # noqa: F811
    (tmp_path / "answers.yaml").write_text("fields:\n  python_years: {answer: '4'}\n", encoding="utf-8")
    add(web, "R1", most="", unit="", answer="I have 6 years of Python. It is crucial work at [Company Name]. My GPA was 3.2.")
    said = words(web.get("/runs/1").text)
    for part in ("6 years", "Answer bank: 4", "crucial", "[Company Name]", "3.2", "3.85"):
        assert part in said, part
    assert "2 writing signs" in words(web.get("/").text)


# ------------------------------------------------------------------ Paste from AI chat

def test_pasting_my_chats_list(web, entries, h):  # noqa: F811
    add(web, "R1", question="Describe your Splunk experience", unit="words", most="30", answer="Old text")
    r = web.post("/questions/R1/paste", data={"text": MINE})
    said = sound(r.text)
    assert r.status_code == 200 and "3 answers found" in said and "replaces" in said and len(h.questions(1)) == 1
    form = re.search(r'<form[^>]*action="/questions/R1/paste/save".*?</form>', r.text, re.S)[0]
    sent = {n: html.unescape(v) for n, v in re.findall(r'<input[^>]*type="(?:hidden|text|number)"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', form)}
    sent |= {n: html.unescape(v).removeprefix("\n") for n, v in re.findall(r'<textarea[^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', form, re.S)}
    sent |= {n: re.search(r'value="(\w*)" selected', s)[1] for n, s in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', form, re.S)}
    r = web.post("/questions/R1/paste/save", data={**sent, "use.0": "yes", "use.1": "yes"}, follow_redirects=False)
    assert r.status_code == 303
    rows = h.questions(1)
    assert [(x["question"], x["unit"], x["most"], x["answer"]) for x in rows] == [
        ("Describe your Splunk experience", "words", 30, "I reviewed 40 alerts a week in Splunk."),
        ("Why do you want to work at Example Harbor?", "characters", 500, "I like clinic work, and I ran alert review for one year.\n\nI also wrote the runbook: 12 steps.")]


def test_text_that_cannot_be_split_is_kept(web, entries):  # noqa: F811
    r = web.post("/questions/R1/paste", data={"text": "No list <here>"})
    assert r.status_code == 400 and "No list &lt;here&gt;" in r.text
    sound(r.text)


# ------------------------------------------------------------------ the Tracker

def test_the_tracker_links_to_the_answers(web, entries):  # noqa: F811
    add(web, "R1")
    add(web, "R1", question="Next?")
    text = web.get("/tracker").text
    assert re.search(r'data-label="Answers"><a [^>]*href="/runs/1#questions"[^>]*>2 answers</a>', text)
    assert web.get("/tracker?sort=answers").status_code == 200


# ------------------------------------------------------------------ Copy for AI chat

ROWS = {"q_question": ["Why this company, in short?", "Do you need sponsorship?", ""], "q_unit": ["characters", "", ""], "q_most": ["500", "", ""]}


def test_questions_go_with_the_copied_text_and_into_the_entry(site):  # noqa: F811
    browser, skills = site
    assert "Application questions" in words(browser.get(skills).text)
    at = copy(browser, skills, **ROWS)
    text = browser.get(at).text
    block = html.unescape(re.search(r'copy-block"[^>]*>(.*?)</pre>', text, re.S)[1])
    assert "1. Why this company, in short?\n   Limit: 500 characters including spaces" in block and "sponsorship" not in block and "own code block" in block
    assert "and nothing else" not in block.split("# Cover letter rules")[0]
    assert "Do you need sponsorship?" in words(text)                    # said on the page: it was left out
    paste(browser, at, json.dumps(answer_to(at)) + "\n\n1. Why this company, in short?\n```\nText.\n```\nCharacters: 5 / 500")
    r = browser.post(at, data={**fields(browser.get(at).text), "action": "build"}, follow_redirects=False)
    assert finish(browser, r.headers["location"])["state"] == "ready"
    history = db()
    assert [(q["question"], q["most"]) for q in history.questions(1)] == [("Why this company, in short?", 500), ("Do you need sponsorship?", 0)]
    history.close()


def test_a_question_with_my_name_stops_the_copy(site):  # noqa: F811
    browser, skills = site
    name = db().master(db().latest_master_id())["content"]["header"][0] if db().latest_master_id() else json.load(open("master.json", encoding="utf-8"))["header"][0]
    from test_wizard import ticked
    r = browser.post(skills, data={"skill": ticked(browser.get(skills).text), "action": "chat", "q_question": f"Why should we hire {name}?", "q_unit": "", "q_most": ""})
    assert r.status_code == 400 and "Nothing was copied" in words(r.text) and "Why should we hire" in r.text


def test_the_request_for_my_own_letter_can_have_them(web, h, tmp_path):  # noqa: F811
    rid = record(h, tmp_path, master=SCHOOL)
    add(web, "R1")
    add(web, "R1", question="Salary expectations?", answer=SECRET)
    page = lambda: html.unescape(re.search(r'copy-block"[^>]*>(.*?)</pre>', web.get(f"/runs/{rid}/own-letter").text, re.S)[1])      # noqa: E731
    web.post(f"/runs/{rid}/own-letter", data={"with_questions": "yes", "do": "copy"})
    assert "Why us?" in page() and "I like clinics" not in page() and "Salary" not in page() and SECRET not in page()
    assert "Left out, because they are private: Salary expectations?" in words(web.get(f"/runs/{rid}/own-letter").text)
    web.post(f"/runs/{rid}/own-letter", data={"do": "copy"})
    assert not re.search(r'data-box="questions">[^<]*Why us', web.get(f"/runs/{rid}/own-letter").text)


# ------------------------------------------------------------------ private stays private

def test_no_answer_is_in_any_copy_request_or_log(site, monkeypatch, tmp_path, caplog):  # noqa: F811
    """The bank and a saved Private answer, against every text that is made for an AI, and everything that is written."""
    browser, skills = site
    caplog.set_level(logging.DEBUG)
    with open("answers.yaml", "w", encoding="utf-8") as f:
        f.write(f"fields:\n  salary: {{answer: {SECRET}}}\n  python_years: {{answer: '4', note: {SECRET}}}\nextra:\n- {{label: x, answer: {SECRET}, note: '', private: true}}\n")
    at = copy(browser, skills, **ROWS)
    assert SECRET not in browser.get(at).text
    paste(browser, at, json.dumps(answer_to(at)))
    r = browser.post(at, data={**fields(browser.get(at).text), "action": "build"}, follow_redirects=False)
    finish(browser, r.headers["location"])
    browser.post("/questions/R1", data={"question": "Your salary?", "unit": "", "most": "", "answer": SECRET})
    assert SECRET in browser.get("/runs/1").text                        # it is saved
    h2 = db()
    r = h2.run(1)
    sent = [own_letter.request_text(r, {"with_questions": "yes"}, own_letter.questions_text(h2.questions(1), h2.master(1)["content"])[0]), json.dumps(external.facts(external.letter_maker(r, h2.master(1)["content"], {}, {"messages": {}})), default=str)]
    exported = b"\n".join(d for _, d in h2.export_files(1)).decode("utf-8", "replace")
    h2.close()
    assert not any(SECRET in x for x in (*sent, exported, caplog.text))
    for p in tmp_path.rglob("*"):
        if p.is_file() and p.suffix in (".log", ".json", ".md", ".txt"):
            assert SECRET not in p.read_text(encoding="utf-8", errors="replace"), p


def test_nothing_that_talks_to_an_ai_reads_the_bank():
    """The only readers of the file are the page and the checks."""
    from pathlib import Path
    home = Path(privacy.__file__).parent
    readers = {p.relative_to(home).as_posix() for p in home.rglob("*.py") if re.search(r"answers\.(?:load|bank_path)|import answers|from \.answers|answers\.yaml", p.read_text(encoding="utf-8"))}
    assert readers <= {"answers.py", "own_letter.py", "external.py", "history.py", "settings.py", "signs.py", "web/app.py", "web/answer_pages.py", "web/wizard.py"}
    loads = {p.relative_to(home).as_posix() for p in home.rglob("*.py") if re.search(r"answers\.(?:load|bank_path)\(", p.read_text(encoding="utf-8"))}
    assert loads == {"web/answer_pages.py"}
    where = {p.relative_to(home).as_posix() for p in home.rglob("*.py") if "answers_path" in p.read_text(encoding="utf-8")}
    assert where == {"settings.py", "web/app.py"}                       # where the file is, handed to that page only
    assert all("answer_pages" not in p.read_text(encoding="utf-8") for p in home.glob("*.py"))


# ------------------------------------------------------------------ the live counter

@pytest.mark.skipif(not find_browser(), reason="needs Edge or Chrome")
def test_the_live_counter_counts_like_the_code(web, entries, tmp_path):  # noqa: F811
    t = Tab(web.app, tmp_path)
    try:
        t.go("/runs/1")
        t.js("document.querySelector('#questions-add').open = true")
        for unit, n in (("characters", 1), ("words", 2)):
            for row in COUNTS:
                said = t.js(f"""(() => {{ const f = document.querySelector('#questions-add form'), type = (x, v) => {{ x.value = v; x.dispatchEvent(new Event('input', {{bubbles: true}})); }};
                    type(f.elements.unit, '{unit}'); type(f.elements.most, '1000'); type(f.elements.answer, {json.dumps(row[0])}); return f.querySelector('[data-count]').textContent; }})()""")
                assert f"{row[n]} / 1000 {unit}" in said, row
        over = t.js("""(() => { const f = document.querySelector('#questions-add form'); f.elements.unit.value = 'characters'; f.elements.most.value = '10'; f.elements.answer.value = 'x'.repeat(14);
            f.elements.answer.dispatchEvent(new Event('input', {bubbles: true})); const c = f.querySelector('[data-count]'); return c.className + ' ' + c.textContent; })()""")
        assert "fail" in over and "14 / 10 characters" in over and "cut 4" in over
        assert t.js("document.documentElement.scrollWidth <= innerWidth")
    finally:
        t.close()


@pytest.mark.skipif(not find_browser(), reason="needs Edge or Chrome")
def test_copy_takes_exactly_the_answer_also_a_hidden_one(web, entries, tmp_path):  # noqa: F811
    add(web, "R1", answer="\n  Two\nlines & <b> ")
    add(web, "R1", question="Need a visa?", answer=SECRET)
    (tmp_path / "answers.yaml").write_text(f"fields:\n  salary: {{answer: '{SECRET}'}}\n", encoding="utf-8")
    t = Tab(web.app, tmp_path)
    try:
        copies = """(async () => { window.got = []; Object.defineProperty(navigator, 'clipboard', {value: {writeText: async x => { got.push(x); }}, configurable: true});
            for (const b of document.querySelectorAll('%s .copy')) b.click(); await new Promise(r => setTimeout(r, 100)); return got; })()"""
        t.go("/runs/1")
        assert t.js(copies % ".asked") == ["\n  Two\nlines & <b> ", SECRET]
        assert not t.js("document.querySelector('.hidden-answer').open")
        t.go("/answers")
        assert t.js(copies % ".private-answer") == [SECRET]
        for width in (340, 480, 960, 1280):
            t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
            for page in ("/answers", "/runs/1", "/tracker"):
                t.go(page)
                t.js("document.querySelectorAll('main details').forEach(d => d.open = true)")
                assert t.js("document.documentElement.scrollWidth <= innerWidth"), (page, width)
    finally:
        t.close()
