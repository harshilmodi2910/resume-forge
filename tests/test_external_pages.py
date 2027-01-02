"""Write in an AI chat, through the site: copy, paste, fix, build, letter, History, Export. Made-up sample,
stand-ins for Word, and an AI that may only read the posting."""
from __future__ import annotations

import json
import re

import pytest

from resume_forge import external, llm
from resume_forge.history import MIGRATIONS, SCHEMA, History
from test_same_engine import loop_docx, loop_master  # noqa: F401 (fixtures)
from tab import Tab, browser
from test_wizard import at_skills, finish, open_site, ticked, wait

BOX = "You run a security operations center for county hospitals."


@pytest.fixture
def site(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    """(browser, the Skills address), after which every AI call fails the test."""
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    skills = at_skills(web, sample_jd)

    def refuse(*a, **k):
        raise AssertionError("the AI was asked")
    monkeypatch.setattr(llm, "make_client", refuse)
    monkeypatch.setattr(llm.Chat, "send", refuse)
    return web, skills


def db():
    return History("history/history.db")


def copy(web, skills, **boxes) -> str:
    r = web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "chat", **boxes}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"]


def data_in(at) -> dict:
    h = db()
    c = h.chat(int(at.rsplit("/", 1)[1]))
    h.close()
    return {**json.loads(c["block"].rsplit("```json\n", 1)[1].rsplit("```", 1)[0]), "made_for": c["code"]}


def answer_to(at, letter=True) -> dict:
    """What the AI could answer: every line kept."""
    d = data_in(at)
    projects = sorted(d["projects"], key=lambda p: p.get("rule") == "only if too few others")
    projects.sort(key=lambda p: p.get("rule") != "always shown")
    job = d["experience"][0]
    first = job["bullets"][0]
    return {"made_for": d["made_for"],
            "experience": [{"id": e["id"], "bullets": e["bullets"][:e["bullets_to_show"]]} for e in d["experience"]],
            "projects": [{"id": p["id"], "bullets": p["bullets"][:d["bullets_per_project"]]} for p in projects[:d["projects_to_show"]]],
            "skills": [{"id": s["id"], "items": s["items"]} for s in d["skills"]],
            **({"cover_letter": [
                {"paragraph": 1, "text": f"I'm currently a {job['title']}.", "sources": ["job_now"]},
                {"paragraph": 2, "text": f"At [job 1], I {first['text'][0].lower()}{first['text'][1:]}", "sources": [first["id"]]},
                {"paragraph": 3, "text": "Could we set up a time to talk about the role?", "sources": []},
                {"paragraph": 3, "text": "Thank you for your time.", "sources": []}]} if letter else {})}


def paste(web, at, answer, **kw):
    return web.post(at, data={"answer": answer if isinstance(answer, str) else json.dumps(answer), "action": "paste"}, **kw)


def fields(page) -> dict:
    """Every box of the lines, as a browser sends them."""
    from html import unescape
    out = {k: unescape(v) for k, v in re.findall(r'<textarea name="(text\.[^"]+)"[^>]*>(.*?)</textarea>', page, re.S)}
    out |= {k: unescape(v) for k, v in re.findall(r'<input name="(sources\.[^"]+)" value="([^"]*)"', page)}
    return {**out, "seen": re.search(r'name="seen" value="(\w+)"', page).group(1)}


def build(web, at) -> str:
    r = web.post(at, data={**fields(web.get(at).text), "action": "build"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"]


# ------------------------------------------------------------------ the whole way

def test_from_copy_to_export_without_the_ai(site):
    web, skills = site
    page = web.get(skills).text
    assert "data-copies" in page and 'name="why_company"' in page and "Microsoft account" in page
    at = copy(web, skills, why_company=BOX)
    page = web.get(at).text
    assert "copy-block" in page and BOX in page and "Nothing is sent from here" in page
    a = answer_to(at)
    a["experience"][0]["bullets"][0] = {**a["experience"][0]["bullets"][0], "text": a["experience"][0]["bullets"][0]["text"].rstrip(".") + " on 4,321 hosts."}
    page = paste(web, at, a).text
    assert "4,321" in page and "Use master text" in page and re.search(r'value="build" disabled', page)
    r = web.post(at, data={**fields(page), "action": "build"})
    assert r.status_code == 400 and "Nothing was built" in r.text
    page = web.post(at, data={**fields(web.get(at).text), "action": "master:experience.0.0"}).text
    assert not re.search(r'value="build" disabled', page)
    url = build(web, at)
    assert wait(web, url)["next"].endswith("/score")
    score = web.get(url.rsplit("/", 1)[0] + "/score").text
    assert "The AI is not asked" in score and f'href="{at}"' in score and "/skills\">" not in score.split("<main")[1]
    s = finish(web, url)
    assert s["state"] == "ready", s
    base = url.rsplit("/", 1)[0]
    assert "Your cover letter" in web.get(base + "/improve").text
    assert web.get(base + "/review").status_code == 200 and web.get(base + "/export").status_code == 200
    h = db()
    r, m = h.run(1), h.messages(1)
    assert r["status"] == "verified" and external.made_in_chat(r["providers"]) and not h.chats() and h.runs()[0]["chat"]
    assert [x["kind"] for x in m] == ["cover_letter"] and {f["kind"] for f in m[0]["files"]} == {"docx", "pdf"} and m[0]["draft"].provider["provider"] == external.CHAT
    assert "[job" not in m[0]["draft"].body and r["plan"]["experience"][0]["bullets"][0]["text"] == r["plan"]["experience"][0]["bullets"][0]["master"]
    assert "Content from AI chat, pasted" in r["report"]
    h.close()
    assert "content from AI chat" in web.get("/").text and "Content from AI chat" in web.get("/runs/1").text
    page = web.get("/runs/1/messages/1").text
    assert "Content from AI chat" in page and "Rechecked" not in page
    assert web.get("/runs/1/export.zip").status_code == 200


def test_an_answer_can_be_pasted_after_a_restart(site):
    from fastapi.testclient import TestClient

    from resume_forge.cli import load_config
    from resume_forge.web.app import create_app
    from test_wizard import BASE
    web, skills = site
    at = copy(web, skills)
    a = answer_to(at, letter=False)
    web = TestClient(create_app(load_config("config.yaml")), base_url=BASE, headers={"origin": BASE})
    assert at in web.get("/paste").text and at in web.get("/new").text
    r = web.post("/paste", data={"answer": "Here you are:\n```json\n" + json.dumps(a) + "\n```"}, follow_redirects=False)
    assert r.headers["location"] == at
    assert finish(web, build(web, at))["state"] == "ready"
    assert "Nothing copied yet" in web.get("/paste").text


def test_a_changed_master_asks_for_a_new_block(site, loop_master):  # noqa: F811
    from pathlib import Path
    web, skills = site
    at = copy(web, skills, why_role="I want to grow into incident response.")
    a = answer_to(at)
    loop_master["experience"][0]["bullets"][0]["text"] = "Watched 12 servers in Splunk and wrote a ticket for each alert that needed a second look."
    Path("master.json").write_text(json.dumps({**loop_master, "edited_by_hand": True}), encoding="utf-8")
    assert "out of date" in web.get(at).text and "out of date" in paste(web, at, a).text
    r = web.post(at + "/new", follow_redirects=False)
    page = web.get(r.headers["location"]).text
    assert "I want to grow into incident response." in page
    new = copy(web, r.headers["location"])
    assert new != at and "Watched 12 servers" in web.get(new).text


def test_a_letter_that_fails_is_saved_as_unverified(site):
    web, skills = site
    at = copy(web, skills)
    a = answer_to(at)
    a["cover_letter"][1]["text"] = "At [job 1], I led the whole security team."
    page = paste(web, at, a).text
    assert "stays marked as unverified" in page and not re.search(r'value="build" disabled', page)
    assert finish(web, build(web, at))["state"] == "ready"
    h = db()
    assert h.run(1)["status"] == "verified" and h.messages(1)[0]["status"] == "unverified"
    assert all("_UNVERIFIED" in f["path"] for f in h.messages(1)[0]["files"])
    h.close()


def test_an_unverified_resume_gets_no_letter(site, monkeypatch):
    from resume_forge import verify
    web, skills = site
    at = copy(web, skills)
    paste(web, at, answer_to(at))
    monkeypatch.setattr(verify, "verify_document", lambda *a, **kw: (["Page 2 is empty."], []))
    url = build(web, at)
    assert finish(web, url)["state"] == "ready"
    assert "no letter is made from it" in web.get(url.rsplit("/", 1)[0] + "/improve").text
    h = db()
    assert h.run(1)["status"] == "unverified" and not h.messages(1)
    h.close()


# ------------------------------------------------------------------ what goes wrong

def test_a_paste_that_cannot_be_used_is_kept_and_explained(site):
    web, skills = site
    at = copy(web, skills)
    r = paste(web, at, json.dumps(answer_to(at))[:400])
    assert r.status_code == 400 and "cut off" in r.text and "made_for" in r.text
    r = web.post("/paste", data={"answer": '{"made_for": "00000000"}'})
    assert r.status_code == 400 and "No copied text has the code" in r.text
    r = paste(web, at, {**answer_to(at), "note": "sk-" + "a1" * 12})
    assert r.status_code == 400 and "looks like a key" in r.text and "a1a1a1" not in r.text


def test_two_windows_do_not_undo_each_other(site):
    web, skills = site
    at = copy(web, skills)
    paste(web, at, answer_to(at))
    old = fields(web.get(at).text)
    web.post(at, data={**old, "text.cover_letter.3": "Thank you for reading this.", "action": "check"})
    r = web.post(at, data={**old, "action": "remove:cover_letter.0"})
    assert r.status_code == 409 and "Thank you for reading this." in r.text and "currently a" in r.text


def test_nothing_from_the_answer_becomes_html(site):
    web, skills = site
    at = copy(web, skills)
    a = answer_to(at)
    a["cover_letter"][0]["text"] = "</textarea><script>alert(1)</script>"
    a["experience"][0]["id"] = "<b>x</b>"
    page = paste(web, at, a).text
    assert "<script>alert" not in page and "<b>x</b>" not in page


def test_copying_and_then_tailoring_with_the_ai_leaves_the_block(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    skills = at_skills(web, sample_jd)
    copy(web, skills)
    r = web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"}, follow_redirects=False)
    assert finish(web, r.headers["location"])["state"] == "ready"
    h = db()
    assert len(h.chats()) == 1 and not external.made_in_chat(h.run(1)["providers"])
    h.close()


# ------------------------------------------------------------------ History

def test_deleting_a_run_deletes_its_block_and_says_so(site):
    web, skills = site
    at = copy(web, skills)
    paste(web, at, answer_to(at))
    finish(web, build(web, at))
    h = db()
    assert any("text block copied for an AI chat" in x for x in h.deletion(1)[0])
    h.delete_run(1)
    assert [h.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("chats", "runs", "messages")] == [0, 0, 0]
    h.close()


def test_a_block_can_be_deleted(site):
    web, skills = site
    at = copy(web, skills)
    assert web.post(at + "/delete").status_code == 400
    web.post(at + "/delete", data={"sure": "yes"})
    assert web.get(at).status_code == 404 and "Nothing copied yet" in web.get("/paste").text


def test_the_upgrade_only_adds_tables_and_keeps_a_copy(tmp_path):
    import sqlite3
    path = tmp_path / "h.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + "".join(sql + ";" for v, sql in MIGRATIONS if v <= 4) + "PRAGMA user_version = 4;"
                      "INSERT INTO masters VALUES (1, 'd', 'm.docx', '', 'h', '{}', '');")
    tables = "SELECT name FROM sqlite_master WHERE type='table'"
    old, dump = {r[0] for r in con.execute(tables)}, list(con.iterdump())
    con.commit()
    con.close()
    h = History(path)
    assert {r[0] for r in h.con.execute(tables)} - old == {"chats", "letter_boxes", "made", "made_files", "learning", "learning_postings", "applications", "tracker", "questions"}
    grown = ("CREATE TABLE runs", "CREATE TABLE letters")           # each has the number of its row in the Tracker now
    new = ("chats", "letter_boxes", "made", "learning", "applications", "tracker", "questions")
    assert [x for x in h.con.iterdump() if not x.startswith(grown) and not any(n in x for n in new)] == [x for x in dump if not x.startswith(grown)]
    assert [r[1] for t in ("runs", "letters") for r in h.con.execute(f"PRAGMA table_info({t})")].count("application_id") == 2
    h.close()
    assert len(list((tmp_path / "backups").glob("*_version4.db"))) == 1


# ------------------------------------------------------------------ in a real browser

@pytest.mark.skipif(browser() is None, reason="needs Edge or Chrome")
def test_one_click_copies_the_block_and_stays_on_the_page(site, tmp_path):
    web, skills = site
    t = Tab(web.app, tmp_path)
    try:
        t.do("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"], origin=t.base)
        t.do("Emulation.setFocusEmulationEnabled", enabled=True)
        t.go(skills)
        t.click("button[data-copies]")
        t.until("document.getElementById('copied')?.hidden === false")
        at = t.js("new URL(document.querySelector('#copied a').href).pathname")
        h = db()
        assert t.js("navigator.clipboard.readText()").replace("\r\n", "\n") == h.chat(int(at.rsplit("/", 1)[1]))["block"]
        h.close()
        assert t.js("location.pathname") == skills
    finally:
        t.close()


def test_leftovers_in_an_answer_are_asked_about_before_anything_is_built(site):
    web, skills = site
    at = copy(web, skills)
    a = answer_to(at)
    a["cover_letter"][-1]["text"] = "Thank you for your time. I hope this helps."
    paste(web, at, a)
    page = web.post(at, data={**fields(web.get(at).text), "action": "build"}).text
    assert "This text still has leftovers" in page and "I hope this helps" in page and "[job 1]</b>" not in page
    h = db()
    assert not h.runs()
    h.close()
    r = web.post(at, data={"action": "build", "seen": fields(page)["seen"], "sure": "another text"})
    assert "This text still has leftovers" in r.text                    # it was sure of another text
    seen = fields(page)["seen"]
    r = web.post(at, data={"action": "build", "seen": seen, "sure": seen}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/new/")
    wait(web, r.headers["location"])
