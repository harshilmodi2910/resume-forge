"""The New application wizard: posting, Skills, Tailor. Made-up sample, fake AI answers, and
stand-ins for Word and the PDF, so nothing is sent."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_same_engine import GOLDEN, loop_docx, loop_master, saved_run, set_up  # noqa: F401 (fixtures)
from test_web_design import Page

BASE = "http://127.0.0.1:8000"


@pytest.fixture
def site(tmp_path, monkeypatch, loop_docx, loop_master):  # noqa: F811
    """(browser, fake AI) with a converted master."""
    return open_site(tmp_path, monkeypatch, loop_docx, loop_master)


def open_site(tmp_path, monkeypatch, docx, master, save=True, **settings):
    from resume_forge.cli import load_config
    from resume_forge.web.app import create_app
    ai = set_up(tmp_path, monkeypatch, master, master_file=str(docx), master_json="master.json", **settings)
    if save:
        Path("master.json").write_text(json.dumps(master), encoding="utf-8")
    return TestClient(create_app(load_config("config.yaml")), base_url=BASE, headers={"origin": BASE}), ai


def wait(web, url):
    """Until the work behind this page ends: the last status."""
    end = time.monotonic() + 40
    while time.monotonic() < end:
        s = web.get(re.match(r"/new/[\w-]+", url).group() + "/status").json()
        if s["state"] != "working":
            return s
        time.sleep(0.2)                 # each look costs the work some time
    raise AssertionError("the work did not end")


def start(web, jd, **fields):
    r = web.post("/new", data={"jd": jd, **fields}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"]


def at_skills(web, jd, **fields):
    s = wait(web, start(web, jd, **fields))
    assert s["state"] == "ready", s
    assert s["next"].endswith("/skills")
    return s["next"]


def boxes(page):
    """{number: (checked, disabled)} for every skill."""
    return {int(re.search(r'value="(\d+)"', t).group(1)): (" checked" in t, " disabled" in t)
            for t in re.findall(r'<input type="checkbox" name="skill"[^>]*>', page)}


def ticked(page):
    return [n for n, (on, locked) in boxes(page).items() if on and not locked]


def finish(web, url):
    """Past Score: improve or skip, and save. The last status."""
    url = re.match(r"/new/[\w-]+", url).group()
    s = wait(web, url)
    assert s["state"] == "ready" and s["next"] == url + "/score", s
    r = web.post(url + "/improve", follow_redirects=False)
    assert r.headers["location"] == url + "/improve"
    return wait(web, url)


def hold(ai):
    """Make the AI wait until the returned event is set; .asked is set once it is waiting."""
    go, answer = threading.Event(), ai.chat.completions.create
    go.asked = threading.Event()

    def slow(**kw):
        go.asked.set()
        assert go.wait(30)
        return answer(**kw)
    ai.chat.completions.create = slow
    return go


# ------------------------------------------------------------------ the whole way

def test_the_wizard_gives_the_same_run_as_the_command_line(site, sample_jd, tmp_path):
    web, ai = site
    skills = at_skills(web, sample_jd)
    assert ai.steps() == ["job_requirements"]
    page = web.get(skills).text
    r = web.post(skills, data={"skill": ticked(page), "action": "continue"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/tailor")
    s = finish(web, r.headers["location"])
    assert s["state"] == "ready" and s["next"].endswith("/improve")
    assert "Truth check" in web.get("/runs/1").text
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))["loop_not_needed"]
    now = saved_run(tmp_path)
    assert ai.steps() == want["ai_calls"]                       # no new AI calls
    for part in ("company", "role", "requirements", "approved", "plan", "scores", "diff", "files", "status", "exit_code"):
        assert now[part] == want["run"][part], part
    assert "approved in the browser" in now["report"]
    assert sorted(p.name for p in (tmp_path / "output").iterdir()) == want["files"]


def test_company_and_role_you_type_are_used(site, sample_jd):
    web, _ = site
    skills = at_skills(web, sample_jd, company="Example Corp", role="Night Analyst")
    r = web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"}, follow_redirects=False)
    assert finish(web, r.headers["location"])["state"] == "ready"
    assert "Night Analyst, Example Corp" in web.get("/runs/1").text


def test_a_failed_truth_gate_ends_on_an_unverified_run(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    from resume_forge import verify
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    monkeypatch.setattr(verify, "verify_document", lambda *a, **kw: (["Page 2 is empty."], []))
    skills = at_skills(web, sample_jd)
    r = web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"}, follow_redirects=False)
    s = finish(web, r.headers["location"])
    assert "Truth check failed" in web.get("/runs/1").text
    assert {x["label"]: x["status"] for x in s["stages"]}["Improve weak wording"] == "skipped"


# ------------------------------------------------------------------ the posting

def test_posting_can_come_from_a_text_file(site, sample_jd):
    web, _ = site
    r = web.post("/new", data={"jd": ""}, files={"posting": ("job.txt", sample_jd.encode("utf-8-sig"), "text/plain")},
                 follow_redirects=False)
    assert r.status_code == 303 and wait(web, r.headers["location"])["state"] == "ready"


@pytest.mark.parametrize("name,body,words", [
    ("job.pdf", b"%PDF-1.7", ".txt"), ("job.txt", b"\xff\xfe\x00\x81bad", "read"), ("job.txt", b"x" * 300_001, "too long")])
def test_other_files_are_refused_with_a_reason(site, name, body, words):
    web, ai = site
    r = web.post("/new", data={"jd": "", "company": "Example Corp"}, files={"posting": (name, body, "text/plain")})
    assert r.status_code == 400 and words in r.text and 'value="Example Corp"' in r.text and ai.requests == []


def test_a_short_posting_keeps_what_you_typed(site):
    web, ai = site
    r = web.post("/new", data={"jd": "SOC <b>Analyst</b>", "company": "Example Corp"})
    assert r.status_code == 400 and "too short" in r.text and 'role="alert"' in r.text
    assert "SOC &lt;b&gt;Analyst" in r.text and 'value="Example Corp"' in r.text and ai.requests == []


# ------------------------------------------------------------------ the master

def test_a_new_master_is_shown_and_saved_only_when_you_agree(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    web, ai = open_site(tmp_path, monkeypatch, loop_docx, loop_master, save=False)
    page = web.get("/new").text
    assert "Experience:" in page and not Path("master.json").exists()
    token = re.search(r'name="convert" value="([0-9a-f]+)"', page).group(1)
    r = web.post("/new", data={"jd": sample_jd})
    assert r.status_code == 400 and "Tick the box" in r.text and "Northwind" in r.text
    assert not Path("master.json").exists() and ai.requests == []
    assert web.post("/new", data={"jd": sample_jd, "convert": "0" * 64}).status_code == 400    # not the one shown
    assert not Path("master.json").exists()
    at_skills(web, sample_jd, convert=token)
    assert json.loads(Path("master.json").read_text(encoding="utf-8"))["source_hash"] == token
    assert 'name="convert"' not in web.get("/new").text


def test_a_master_edited_by_hand_is_never_replaced_here(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    edited = {**loop_master, "edited_by_hand": True, "source_hash": "older"}
    Path("master.json").write_text(json.dumps(edited), encoding="utf-8")
    before = Path("master.json").read_bytes()
    page = web.get("/new").text
    assert "edited by hand" in page and '<a href="/master">Master page</a>' in page and 'name="convert"' not in page
    at_skills(web, sample_jd)
    assert Path("master.json").read_bytes() == before


def test_no_master_at_all_says_what_to_do(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    web, ai = open_site(tmp_path, monkeypatch, tmp_path / "missing.docx", loop_master, save=False)
    assert "missing.docx" in web.get("/new").text
    assert web.post("/new", data={"jd": sample_jd}).status_code == 400 and ai.requests == []


# ------------------------------------------------------------------ skills

def test_skills_match_the_terminal_and_locked_ones_stay(site, sample_jd, tmp_path):
    from resume_forge.cli import load_config
    from resume_forge.pipeline import TailorRun
    from resume_forge.progress import listen
    web, _ = site
    skills = at_skills(web, sample_jd)
    page = web.get(skills).text
    with listen(lambda m: None):
        run = TailorRun(load_config("config.yaml"), json.loads(Path("master.json").read_text(encoding="utf-8")))
        run.read_posting(sample_jd)
    rows = run.review.rows
    assert boxes(page) == {r.num: (r.include, r.locked) for r in rows} and any(r.locked for r in rows)
    assert all(g.term in page for g in run.review.gaps) and run.review.summary_lines()[-1] in page
    r = web.post(skills, data={"skill": [], "action": "continue"}, follow_redirects=False)      # a hand-made request
    finish(web, r.headers["location"])
    kept = {i for items in saved_run(tmp_path)["approved"].values() for i in items}
    assert kept == {r.item for r in rows if r.locked}


def test_choices_are_counted_kept_and_reset(site, sample_jd):
    web, _ = site
    skills = at_skills(web, sample_jd)
    first = web.get(skills).text
    on = ticked(first)
    r = web.post(skills + "/count", data={"skill": on[1:]}).json()
    assert "items included" in r["summary"] and r["summary"] not in first
    assert ticked(web.get(skills).text) == on[1:]
    web.post(skills, data={"skill": [], "action": "reset"})
    assert ticked(web.get(skills).text) == on
    web.post(skills + "/count", data={"skill": ["999", "x", str(on[0])]})       # nonsense changes nothing else
    assert ticked(web.get(skills).text) == on[:1]


# ------------------------------------------------------------------ order, one at a time, errors

def test_steps_cannot_be_skipped(site, sample_jd):
    web, ai = site
    go = hold(ai)
    url = start(web, sample_jd)
    assert go.asked.wait(20)
    for later in ("/skills", "/tailor"):
        r = web.get(url + later, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == url
    assert web.post(url + "/skills", data={"action": "continue"}).status_code == 409
    go.set()
    wait(web, url)
    assert web.get(url, follow_redirects=False).headers["location"] == url + "/skills"
    assert web.get(url + "/tailor", follow_redirects=False).headers["location"] == url + "/skills"
    assert web.get("/new/nothing-here").status_code == 404


def test_a_second_job_waits_its_turn(site, sample_jd):
    web, ai = site
    go = hold(ai)
    url = start(web, sample_jd)
    assert go.asked.wait(20)
    r = web.post("/new", data={"jd": sample_jd + " second", "company": "Example Corp"})
    assert r.status_code == 409 and "one at a time" in r.text and 'value="Example Corp"' in r.text
    s = web.get(url + "/status").json()
    assert s["state"] == "working" and s["stages"][0]["status"] == "working"
    assert url in web.get("/new").text                      # a way back to the one that is running
    go.set()
    assert wait(web, url)["state"] == "ready" and ai.steps() == ["job_requirements"]


def test_continue_pressed_twice_starts_one_run_and_skills_stay_put(site, sample_jd, tmp_path):
    web, ai = site
    skills = at_skills(web, sample_jd)
    on = ticked(web.get(skills).text)
    go = hold(ai)
    first = web.post(skills, data={"skill": on, "action": "continue"}, follow_redirects=False)
    assert go.asked.wait(20)
    again = web.post(skills, data={"skill": [], "action": "continue"}, follow_redirects=False)
    assert again.headers["location"] == first.headers["location"]
    assert web.post(skills + "/count", data={"skill": []}).status_code == 409           # they are in use
    assert web.get(skills, follow_redirects=False).headers["location"] == first.headers["location"]
    go.set()
    assert finish(web, skills)["state"] == "ready"
    assert len([i for items in saved_run(tmp_path)["approved"].values() for i in items]) == len(boxes(web.get(skills).text))
    assert web.get("/runs/2").status_code == 404


def test_closing_waits_for_the_current_step_and_starts_no_other(site, sample_jd, capsys):
    web, ai = site
    skills = at_skills(web, sample_jd)
    go = hold(ai)
    web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"}, follow_redirects=False)
    assert go.asked.wait(20)
    threading.Timer(0.3, go.set).start()
    web.app.state.wizard.close()
    s = web.get(skills.replace("/skills", "/status")).json()
    assert s["state"] == "failed" and [x["status"] for x in s["stages"]][:2] == ["done", "failed"]
    assert "Waiting for the current step" in capsys.readouterr().out and web.get("/runs/1").status_code == 404


def test_a_missing_key_is_explained_and_can_be_retried(site, sample_jd, monkeypatch):
    web, ai = site
    monkeypatch.delenv("RF_TEST_KEY")
    url = start(web, sample_jd, company="Example Corp")
    s = wait(web, url)
    page = web.get(url).text
    assert s["state"] == "failed" and "RF_TEST_KEY" in page and 'role="alert"' in page and ai.requests == []
    assert web.get("/new", params={"from": url.rsplit("/", 1)[1]}).text.count('value="Example Corp"') == 1
    monkeypatch.setenv("RF_TEST_KEY", "not-a-real-key")
    web.post(url + "/retry")
    assert wait(web, url)["next"].endswith("/skills")


def test_a_word_problem_leads_back_and_can_be_retried(site, sample_jd, monkeypatch):
    from resume_forge import fit
    from resume_forge.word import WordTimeout
    web, _ = site
    skills, works = at_skills(web, sample_jd), fit.make_converter

    def stuck(*a, **kw):
        raise WordTimeout("Microsoft Word did not start within 1 seconds.")
    monkeypatch.setattr(fit, "make_converter", stuck)
    tailor = web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"},
                      follow_redirects=False).headers["location"]
    s = wait(web, tailor)
    assert s["state"] == "failed" and [x["status"] for x in s["stages"]][:3] == ["done", "failed", "waiting"]
    page = web.get(tailor).text
    assert "did not start within" in page and skills in page and web.get("/runs/1").status_code == 404
    monkeypatch.setattr(fit, "make_converter", works)
    web.post(tailor.replace("/tailor", "/retry"))
    assert finish(web, tailor)["state"] == "ready" and web.get("/runs/1").status_code == 200


def test_an_unexpected_error_does_not_leave_the_wizard_stuck(site, sample_jd, monkeypatch, capsys):
    from resume_forge import jdextract
    web, _ = site
    works = jdextract.prepare_job

    def broken(*a, **kw):
        raise ZeroDivisionError("made up")
    monkeypatch.setattr(jdextract, "prepare_job", broken)
    url = start(web, sample_jd)
    assert wait(web, url)["state"] == "failed" and "this log</a>" in web.get(url).text
    assert "ZeroDivisionError" in capsys.readouterr().err
    monkeypatch.setattr(jdextract, "prepare_job", works)
    at_skills(web, sample_jd)


# ------------------------------------------------------------------ pages

def test_wizard_pages_are_labeled_and_guarded(site, sample_jd):
    web, ai = site
    go = hold(ai)
    url = start(web, sample_jd, company="<script>alert(1)</script>")
    pages = [web.get("/new").text, web.get(url).text]
    go.set()
    wait(web, url)
    pages.append(web.get(url + "/skills").text)
    for text in pages:
        page = Page(text)
        assert page.h1 == 1 and not page.unlabeled and not page.styles and not page.bare_icons
        assert "<script>alert" not in text and re.search(r'<a href="/new"[^>]*aria-current="page"', text)
        assert text.count('aria-current="step"') == 1
    r = web.post("/new", data={"jd": sample_jd}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_the_posting_page_ends_with_the_form(tmp_path, monkeypatch, loop_docx, loop_master):  # noqa: F811
    """The user asked for no notes about providers or free models under it."""
    open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    cfg = Path("config.yaml")
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("example/model", "example/model:free"), encoding="utf-8")
    from resume_forge.cli import load_config
    from resume_forge.web.app import create_app
    page = TestClient(create_app(load_config("config.yaml")), base_url=BASE, headers={"origin": BASE}).get("/new").text
    assert "Read the posting" in page and "free model" not in page and "AI providers" not in page


def test_the_app_opens_on_new_application_until_there_is_a_run(tmp_path):
    from resume_forge.web.app import first_page
    from test_web import add
    db = tmp_path / "history" / "history.db"
    assert first_page({"history_file": str(db)}) == "/new"
    add(db, tmp_path)
    assert first_page({"history_file": str(db)}) == "/"

# ------------------------------------------------------------------ over the line cap

def over_cap(web, sample_jd):
    """At Skills with every skill ticked, which is over a cap of 3 lines."""
    skills = at_skills(web, sample_jd)
    return skills, [n for n, (_, locked) in boxes(web.get(skills).text).items() if not locked]


@pytest.fixture
def small_cap(tmp_path, monkeypatch, loop_docx, loop_master):  # noqa: F811
    import yaml
    cfg = yaml.safe_load(Path(__file__).resolve().parents[1].joinpath("config.example.yaml").read_text(encoding="utf-8"))
    extra = {"id": "sk99", "label": "Hobbies", "items": [f"Woodworking Technique {n}" for n in range(1, 25)]}
    master = {**loop_master, "skills": [*loop_master["skills"], extra]}         # nothing the posting asks for
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, master, skills={**cfg["skills"], "max_lines": 3})
    return web


def test_going_over_the_line_cap_asks_first(small_cap, sample_jd):
    skills, every = over_cap(small_cap, sample_jd)
    assert 'value="keep"' not in small_cap.get(skills).text
    r = small_cap.post(skills, data={"skill": every, "action": "continue"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(skills)            # not to Tailor
    page = small_cap.get(r.headers["location"]).text
    assert 'role="alert"' in page and 'value="keep"' in page and re.search(r"lines.*limit is 3", page)
    assert ticked(page) == every                                                        # nothing was changed
    assert small_cap.get(skills.replace("/skills", "/status")).json()["next"].endswith("/skills")


def test_confirming_keeps_every_skill_you_ticked(small_cap, sample_jd, tmp_path):
    skills, every = over_cap(small_cap, sample_jd)
    total = len(boxes(small_cap.get(skills).text))
    small_cap.post(skills, data={"skill": every, "action": "continue"})
    r = small_cap.post(skills, data={"skill": every, "action": "keep"}, follow_redirects=False)
    assert r.headers["location"].endswith("/tailor")
    finish(small_cap, r.headers["location"])
    assert sum(len(i) for i in saved_run(tmp_path)["approved"].values()) == total


def test_going_back_restores_the_suggestion_and_does_not_ask(small_cap, sample_jd):
    skills = at_skills(small_cap, sample_jd)
    suggested = ticked(small_cap.get(skills).text)
    every = [n for n, (_, locked) in boxes(small_cap.get(skills).text).items() if not locked]
    assert len(every) > len(suggested)
    small_cap.post(skills, data={"skill": every, "action": "continue"})
    small_cap.post(skills, data={"skill": every, "action": "reset"})
    page = small_cap.get(skills).text
    assert ticked(page) == suggested and 'value="keep"' not in page
    r = small_cap.post(skills, data={"skill": suggested, "action": "continue"}, follow_redirects=False)
    assert r.headers["location"].endswith("/tailor")            # the suggestion never needs a confirmation
    wait(small_cap, skills)
