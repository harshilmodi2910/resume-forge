"""The Letters tab (step 16a): a posting and a resume source, then the Messages page every run has. How
entries are stored, found and linked. Made-up data, fake AI: nothing is sent."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from resume_forge import jdextract, uploads
from resume_forge.convert import write_master
from resume_forge.history import MIGRATIONS, SCHEMA, History
from resume_forge.master import to_docx
from test_message_pages import GOOD, done, site, words, write  # noqa: F401 (fixture)
from test_message_rules import CERT, THANKS, WHO
from test_messages import ASK, COMPANY, MASTER, NESSUS, ROLE, SOC, FakeAI, cfg, made_run  # noqa: F401 (fixture)
from test_web_design import Page

ROOT = Path(__file__).resolve().parents[1]
POSTING = SOC["posting"]
REQ = made_run()["requirements"]


@pytest.fixture
def web(site, cfg, tmp_path, monkeypatch):  # noqa: F811
    """(browser, fake AI, how often a posting was read) with a master, run 1 verified and run 2 not."""
    _, ai = site
    cfg["master_json"] = str(tmp_path / "master.json")
    from resume_forge.web.app import create_app
    write_master(json.loads(json.dumps(MASTER)), cfg["master_json"])
    read = []

    def prepare(jd, *a, **k):
        read.append(jd)
        return SimpleNamespace(requirements=json.loads(json.dumps(REQ)), text=jd, provider_log=[])
    monkeypatch.setattr(jdextract, "prepare_job", prepare)
    from test_wizard import BASE
    return TestClient(create_app(cfg), base_url=BASE, headers={"origin": BASE}), ai, read


def read_posting(browser, jd=POSTING, **boxes) -> str:
    """The Resume source page's address."""
    r = browser.post("/letters", data={"jd": jd, **boxes}, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return done(browser, r.headers["location"])


def use(browser, source, jd=POSTING, files=None, **data) -> str:
    r = browser.post(read_posting(browser, jd), data={"source": source, **data}, files=files, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return r.headers["location"]


# ------------------------------------------------------------------ the pages

def test_the_letters_page_and_menu(web):
    browser, ai, _ = web
    page = browser.get("/letters").text
    p = Page(page)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    assert re.search(r'href="/letters" aria-current="page"', page) and "Read the posting" in page


def test_a_posting_can_come_from_a_text_file(web):
    browser, _, read = web
    r = browser.post("/letters", files={"posting": ("a.txt", POSTING.encode())}, data={"jd": ""}, follow_redirects=False)
    done(browser, r.headers["location"])
    assert len(read) == 1


def test_the_verified_run_is_the_default_and_unverified_runs_are_not_there(web):
    browser, _, _ = web
    page = browser.get(read_posting(browser)).text
    p = Page(page)
    assert p.h1 == 1 and not p.unlabeled and not p.bare_icons
    assert re.search(r'value="run" checked', page) and '<option value="1">' in page and '<option value="2">' not in page
    assert "this posting" in page


def test_without_a_run_for_the_company_the_master_is_the_default(web):
    browser, _, _ = web
    page = browser.get(read_posting(browser, POSTING + " Other text.", company="Somebody Else")).text
    assert re.search(r'value="master" checked', page) and '<option value="1">' in page


def test_an_unverified_run_is_refused_even_when_sent(web):
    browser, _, _ = web
    r = browser.post(read_posting(browser), data={"source": "run", "run": "2"})
    assert r.status_code == 400 and "passed its checks" in r.text


# ------------------------------------------------------------------ the three sources

def test_from_a_run(web, tmp_path):
    browser, ai, _ = web
    at = use(browser, "run", run="1")
    assert at == "/letters/1/messages" and "run 1" in words(browser.get(at).text)
    url = write(browser, base="/letters/1")
    assert url == "/letters/1/messages/1" and "Verified" in browser.get(url).text and len(ai.calls) == 1
    h = History(tmp_path / "h.db")
    try:
        assert h.messages(1) == [] and len(h.messages("L1")) == 1 and h.letter("L1")["run_id"] == 1
    finally:
        h.close()


def test_from_the_master_every_project_can_be_picked(web, tmp_path):
    browser, _, _ = web
    page = words(browser.get(use(browser, "master")).text)
    assert re.search(r"your master, version \d", page) and "Strongest matches the AI will get" in page and "Nessus" in page
    h = History(tmp_path / "h.db")
    try:
        assert all(p["selected"] for p in h.letter("L1")["plan"]["projects"]) and h.letter("L1")["source"] == "master"
    finally:
        h.close()


def resume_file(*extra) -> bytes:
    """The master as a .docx, with more bullets in the first job."""
    m = json.loads(json.dumps(MASTER))
    m["experience"][0]["bullets"] += [{"id": f"x{n}", "text": t} for n, t in enumerate(extra)]
    return to_docx(m)


FALSE = "Managed a team of 12 analysts and cut incidents by 40% across four countries."


def test_an_uploaded_line_that_is_not_in_the_master_is_no_proof(web, tmp_path):
    browser, ai, _ = web
    at = use(browser, "upload", files={"resume": ("My resume.docx", resume_file(FALSE))})
    assert at.endswith("/upload")
    page = browser.get(at).text
    p = Page(page)
    assert p.h1 == 1 and not p.bare_icons
    used, missing = page.split('id="missing"')
    assert "Scanned 90 servers with Nessus" in used and FALSE not in used and FALSE in missing.split("<details")[0]
    r = browser.post(at, follow_redirects=False)
    assert r.headers["location"] == "/letters/1/messages"
    h = History(tmp_path / "h.db")
    try:
        x = h.letter("L1")
        assert FALSE not in json.dumps(x["plan"]) and x["file_name"] == "My resume.docx" and x["source"] == "upload"
    finally:
        h.close()
    ai.sentences = [("I managed a team of 12 analysts.", "x0"), (ASK,)]
    page = browser.get(write(browser, base="/letters/1")).text
    assert "Unverified" in page and "no such source" in page.lower()
    raw = (tmp_path / "h.db").read_bytes()
    assert b"PK\x03\x04" not in raw and FALSE.encode() not in raw           # the file is not kept


def test_an_edited_line_counts_only_if_it_passes_the_bullet_checks(cfg):  # noqa: F811
    text = MASTER["experience"][0]["bullets"][1]["text"]
    edited = text.replace("Scanned", "Scanned", 1).replace("every quarter", "each quarter")
    u = uploads.compare("a.docx", [edited, text.replace("90", "900"), text.replace("Scanned", "Secured")], MASTER, cfg)
    assert u.used == [edited] and len(u.missing) == 2
    assert [b["text"] for e in u.plan["experience"] for b in e["bullets"]] == [edited]


def pdf_of(lines) -> bytes:
    """A PDF with these lines of text, made by hand."""
    text = "BT /F1 10 Tf 14 TL 40 760 Td " + " ".join(f"({x}) Tj T*" for x in lines) + " ET"
    parts = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
             "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             f"<</Length {len(text)}>>\nstream\n{text}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for n, x in enumerate(parts, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{x}\nendobj\n".encode()
    table = "".join(f"{x:010} 00000 n \n" for x in at)
    return out + f"xref\n0 6\n0000000000 65535 f \n{table}trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF".encode()


def test_a_pdf_is_read_like_a_word_file(cfg):  # noqa: F811
    true = MASTER["experience"][0]["bullets"][1]["text"]
    u = uploads.read("My resume.pdf", pdf_of([f"- {true}", f"- {FALSE}"]), MASTER, cfg)
    assert u.used == [true] and u.missing == [FALSE] and u.name == "My resume.pdf"


@pytest.mark.parametrize("name,data", [("a.txt", b"x"), ("a.docx", b"not a docx"), ("a.pdf", b"no"), ("", b"")])
def test_a_file_that_cannot_be_read_says_so(web, name, data):
    browser, _, _ = web
    r = browser.post(read_posting(browser), data={"source": "upload"}, files={"resume": (name, data)} if name else None)
    assert r.status_code == 400 and 'role="alert"' in r.text and re.search(r'value="upload" checked', r.text)


def test_no_line_found_is_no_source(web):
    browser, _, _ = web
    m = json.loads(json.dumps(MASTER))
    for e in m["experience"] + m["projects"]:
        e["bullets"] = [{"id": "q", "text": FALSE}]
    at = use(browser, "upload", files={"resume": ("a.docx", to_docx(m))})
    assert "Continue with" not in browser.get(at).text and browser.post(at, follow_redirects=False).headers["location"].endswith("/source")


def test_a_key_in_the_file_is_refused(web, tmp_path):
    browser, _, _ = web
    key = "sk-" + "a1B2c3D4" * 5
    r = browser.post(read_posting(browser), data={"source": "upload"}, files={"resume": ("a.docx", resume_file(f"Used {key} to log in to 3 servers."))})
    assert r.status_code == 400 and "looks like a key" in r.text and key not in r.text


# ------------------------------------------------------------------ one engine

def test_there_is_one_copy_of_the_messages_logic(web):
    """Runs and Letters entries have the same routes, made by the same functions, and the same pages."""
    browser, _, _ = web
    def of(prefix):
        return {(r.path.removeprefix(prefix), *r.methods): r.endpoint.__code__ for r in browser.app.routes
                if isinstance(r, APIRoute) and r.path.startswith(prefix + "/messages")}
    runs, letters = of("/runs/{rid}"), of("/letters/{lid}")
    assert len(runs) == 8 and runs == letters
    source = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "resume_forge").rglob("*.py"))
    makers = {p.name: len(re.findall(r"\bMaker\(", p.read_text(encoding="utf-8"))) for p in (ROOT / "resume_forge").rglob("*.py")}
    assert {k: n for k, n in makers.items() if n} == {"app.py": 1, "external.py": 1}      # the pages, and what comes from a chat
    assert len(re.findall(r"^class (?:Maker|MessageJob)\b", source, re.M)) == 2
    assert source.count("def message_prompt(") == source.count("def check_sentence(") == 1
    used = [p.name for p in (ROOT / "resume_forge/web/templates").glob("*.html") if 'name="why_company"' in p.read_text(encoding="utf-8") or "copy-text" in p.read_text(encoding="utf-8")]
    assert sorted(used) == ["answers.html", "converted.html", "message.html", "own_letter.html", "questions.html"]     # the others: a letter you bring, and your own answers


def test_no_strong_match_is_said(web, monkeypatch):
    browser, ai, _ = web
    monkeypatch.setitem(REQ, "required_skills", ["Kubernetes"])
    monkeypatch.setitem(REQ, "preferred_skills", [])
    page = words(browser.get(use(browser, "master")).text)
    assert "may not be worth sending" in page
    write(browser, base="/letters/1")
    assert "Scanned 90 servers" not in ai.sent() and MASTER["certifications"][0] in ai.sent()


def test_edit_sent_follow_up_and_delete(web, tmp_path):
    browser, ai, _ = web
    use(browser, "master")
    ai.sentences = [(WHO,), (NESSUS, "exp1_b2"), (ASK,), (THANKS,)]
    url = write(browser, base="/letters/1", to_name="Dana Whitlock")
    r = browser.post(url + "/edit", data={"body": WHO + " " + ASK, "base": "/letters/1"}, follow_redirects=False)
    assert r.headers["location"] == url and NESSUS not in browser.get(url).text.split("</pre>")[0]
    browser.post(url + "/sent", data={"date": "2026-12-20", "base": "/letters/1"})
    again = write(browser, "follow_up", base="/letters/1", earlier="1")
    assert "December 20, 2026" in ai.sent() and "It follows the" in browser.get(again).text
    page = browser.get("/").text
    assert 'href="/letters/1/messages/1"' in page and "to Dana Whitlock" in page and "sent 2026-12-20" in page
    assert browser.post(url + "/delete", data={"sure": "yes"}, follow_redirects=False).headers["location"] == "/letters/1/messages"
    assert browser.get(url).status_code == 404 and browser.get("/runs/1/messages/2").status_code == 404
    assert browser.post("/letters/1/delete").status_code == 400
    browser.post("/letters/1/delete", data={"sure": "yes"})
    assert browser.get("/letters/1/messages").status_code == 404 and browser.get("/runs/1").status_code == 200


# ------------------------------------------------------------------ History

def test_history_shows_and_filters_letters(web):
    browser, _, _ = web
    use(browser, "master")
    def shown(**q):
        page = browser.get("/", params=q).text
        return "/letters/1/messages" in page, 'href="/runs/1"' in page
    assert shown() == (True, True) and shown(show="letters") == (True, False) and shown(show="runs") == (False, True)
    assert shown(company="nobody") == (False, False) and shown(company=COMPANY[:9]) == (True, True)
    assert shown(status="applied", show="letters") == (False, False)


def test_the_same_posting_and_source_is_one_entry(web, tmp_path):
    browser, _, _ = web
    assert use(browser, "master") == use(browser, "master", POSTING.replace("\n", "\r\n") + "\n") == "/letters/1/messages"
    assert use(browser, "run", run="1") == "/letters/2/messages"


def test_runs_and_letters_of_one_posting_link_both_ways(web, tmp_path):
    browser, _, _ = web
    other = "\n" + POSTING + " It is a second posting."
    use(browser, "master", other)
    assert "Tailored for this posting" not in browser.get("/letters/1/messages").text
    h = History(tmp_path / "h.db")
    try:
        r = made_run()
        rid = h.record_run(master=MASTER, jd_raw=other.strip(), company=COMPANY, role=ROLE, requirements=r["requirements"], plan=r["plan"], scores={})
    finally:
        h.close()
    assert f'href="/runs/{rid}"' in browser.get("/letters/1/messages").text
    assert "/letters/1/messages" in browser.get(f"/runs/{rid}").text and "/letters/1/messages" not in browser.get("/runs/1").text


def test_deleting_a_run_keeps_its_letters(web, tmp_path):
    browser, _, _ = web
    use(browser, "run", run="1")
    write(browser, base="/letters/1")
    write(browser)
    h = History(tmp_path / "h.db")
    try:
        assert any("Letters entry" in x for x in h.deletion(1)[1])
        h.delete_run(1)
        h.delete_run(2)
        x = h.letter("L1")
        assert x["run_id"] is None and x["jd_raw"] and len(h.messages("L1")) == 1
        assert h.con.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1 and not h.con.execute("PRAGMA foreign_key_check").fetchall()
        h.delete_letter("L1")
        assert [h.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("jobs", "letters", "messages", "message_files")] == [0] * 4
    finally:
        h.close()


def test_old_messages_are_unchanged_by_the_upgrade(tmp_path):
    path = tmp_path / "h.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + "".join(sql + ";" for v, sql in MIGRATIONS if v <= 3) + "PRAGMA user_version = 3;"
                      "INSERT INTO masters VALUES (1, 'd', 'm.docx', '', 'h', '{}', '');"
                      "INSERT INTO jobs VALUES (1, 'd', 'Old Co', 'Analyst', 'posting', '', 'j');"
                      "INSERT INTO runs (id, created_at, master_id, job_id, status) VALUES (7, 'd', 1, 1, 'verified');"
                      "INSERT INTO messages VALUES (3, 7, 'c', 'e', 'cold_email', 'Dana', 'verified', '2026-12-20', NULL, '{}', 'dr', 're', 'x', 'y', 'z');"
                      "INSERT INTO messages VALUES (5, 7, 'c', '', 'follow_up', '', 'unverified', '', 3, '{}', 'dr2', 're2', '', '', '');"
                      "INSERT INTO message_files VALUES (1, 3, 'docx', 'p', 's', x'00FF');")
    old = [con.execute("SELECT * FROM messages ORDER BY id").fetchall(), con.execute("SELECT * FROM message_files").fetchall()]
    names = [d[1] for d in con.execute("PRAGMA table_info(messages)")]
    con.commit()
    con.close()
    h = History(path)
    try:
        assert [tuple(r) for r in h.con.execute(f"SELECT {', '.join(names)} FROM messages ORDER BY id")] == old[0]
        assert [tuple(r) for r in h.con.execute("SELECT * FROM message_files")] == old[1]
        assert h.con.execute("PRAGMA foreign_keys").fetchone()[0] == 1 and not h.con.execute("PRAGMA foreign_key_check").fetchall()
        with pytest.raises(sqlite3.IntegrityError):
            h.con.execute("INSERT INTO messages (created_at, kind, status, inputs, draft, report) VALUES ('', '', '', '', '', '')")
        with pytest.raises(sqlite3.IntegrityError):
            h.con.execute("DELETE FROM runs")
    finally:
        h.close()
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


# ------------------------------------------------------------------ the posting is read as New application reads it

def test_letters_and_new_application_share_the_reading(cfg, tmp_path, monkeypatch):  # noqa: F811
    """Both hand the same text to jdextract.prepare_job, whose saved answer is found by the posting."""
    from resume_forge.pipeline import TailorRun
    from resume_forge.web.wizard import LetterJob
    seen = []
    monkeypatch.setattr(jdextract, "prepare_job", lambda jd, *a, **k: seen.append(jd) or (_ for _ in ()).throw(SystemExit("stop")))
    monkeypatch.setattr("resume_forge.llm.check_keys", lambda *a: [])
    cfg["history_file"] = str(tmp_path / "h.db")
    with pytest.raises(SystemExit):
        LetterJob(cfg, MASTER, {"jd": POSTING + "\n", "company": "", "role": ""}).reading()[0].run()
    with pytest.raises(SystemExit):
        TailorRun(cfg, MASTER).read_posting(POSTING + "\n")
    assert len(seen) == 2 and seen[0].split() == seen[1].split()


# ------------------------------------------------------------------ the cover letter alone, written in an AI chat

def test_a_letter_from_a_chat(web, tmp_path, monkeypatch):
    from resume_forge import llm
    browser, _, _ = web
    base = use(browser, "master").removesuffix("/messages")

    def refuse(*a, **k):
        raise AssertionError("the AI was asked")
    monkeypatch.setattr(llm.Chat, "send", refuse)
    r = browser.post(base + "/copy", data={"why_company": "You run a security operations center."}, follow_redirects=False)
    at = r.headers["location"]
    h = History(tmp_path / "history.db") if (tmp_path / "history.db").exists() else History(next(tmp_path.rglob("*.db")))
    c = h.chat(int(at.rsplit("/", 1)[1]))
    data = json.loads(c["block"].rsplit("```json\n", 1)[1].rsplit("```", 1)[0])
    assert "skills" not in data and '"cover_letter"' in c["block"] and all(e["company"] not in c["block"] for e in MASTER["experience"])
    rows = [{"paragraph": 1, "text": "I led a team of 90 people.", "sources": ["cert_1"]}, {"paragraph": 2, "text": "Could we talk about the role?", "sources": []},
            {"paragraph": 2, "text": "Thank you for your time.", "sources": []}]
    page = browser.post(at, data={"action": "paste", "answer": json.dumps({"made_for": c["code"], "cover_letter": rows})}).text
    assert "Make the letter (unverified)" in page and "90" in page
    seen = re.search(r'name="seen" value="(\w+)"', page).group(1)
    page = browser.post(at, data={"action": "remove:cover_letter.0", "seen": seen}).text
    seen = re.search(r'name="seen" value="(\w+)"', page).group(1)
    r = browser.post(at, data={"action": "build", "seen": seen}, follow_redirects=False)
    where = done(browser, r.headers["location"])
    assert where.startswith(base + "/messages/") and "Content from AI chat" in browser.get(where).text
    assert h.chats() == [] and h.chat(c["id"])["message_id"]
    h.delete_letter(c["owner"])
    assert h.con.execute("SELECT COUNT(*) FROM chats").fetchone()[0] == 0
    h.close()
