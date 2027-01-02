"""The Master page: upload with a review first, wording checks, versions, compare and download.
The made-up sample resume only, in a temporary folder."""
from __future__ import annotations

import copy
import html
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from resume_forge import master as m
from resume_forge.cli import load_config
from resume_forge.convert import ensure_master, master_status
from resume_forge.history import History, content_hash
from resume_forge.web import desktop
from resume_forge.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FACTS = ("header", "header_links", "summary", "skills", "experience", "projects", "education", "certifications", "other_sections")


def words(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def facts(master):
    """The content, without ids of the way it was written down."""
    out = {k: copy.deepcopy(master[k]) for k in FACTS}
    for p in out["projects"]:
        p.pop("inline", None)
    return out


@pytest.fixture
def place(tmp_path, monkeypatch, sample_docx, sample_master):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(desktop, "folder", lambda: tmp_path / "Desktop")
    (tmp_path / "config.yaml").write_bytes((ROOT / "config.example.yaml").read_bytes())
    shutil.copyfile(sample_docx, tmp_path / "master_resume.docx")
    ensure_master("master_resume.docx", "master.json", assume_yes=True)
    return tmp_path


@pytest.fixture
def web(place):
    return TestClient(create_app(load_config("config.yaml")), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"})


def changed_docx(path="master_resume.docx", old=None, new="Documented 40 incident tickets for the example help desk team during every evening shift."):
    """The sample with one bullet's text changed. (bytes, the old text)"""
    doc = Document(path)
    texts = [b["text"] for b in json.loads(Path("master.json").read_text(encoding="utf-8"))["experience"][0]["bullets"]]
    old = old or texts[0]
    p = next(p for p in doc.paragraphs if p.text.strip() == old)
    p.runs[0].text = new
    for r in p.runs[1:]:
        r.text = ""
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), old


def upload(web, data, name="new resume.docx", kind=DOCX):
    return web.post("/master/upload", files={"resume": (name, data, kind)})


def token(page):
    return re.search(r'action="/master/upload/([\w-]+)/save"', page.text).group(1)


def versions():
    h = History("history/history.db")
    try:
        return h.masters()
    finally:
        h.close()


# ------------------------------------------------------------------ upload

def test_an_upload_is_shown_and_nothing_is_saved_until_you_say_so(web, place):
    before = {p.name: p.read_bytes() for p in place.iterdir() if p.is_file()}
    data, old = changed_docx()
    page = upload(web, data)
    text = words(page.text)
    assert page.status_code == 200 and "Nothing is saved yet" in text
    assert "Documented 40 incident tickets" in text and "Added" in text and "Removed" in text and "new resume.docx" in text
    assert "What was read" in text and "Wording to look at" in text
    for job in json.loads(before["master.json"])["experience"]:
        assert job["title"] in text and job["company"] in text
    assert {p.name: p.read_bytes() for p in place.iterdir() if p.is_file()} == before


def test_saving_makes_it_the_current_version_and_keeps_the_old_one(web, place):
    was = json.loads(Path("master.json").read_text(encoding="utf-8"))
    source = Path("master_resume.docx").read_bytes()
    data, old = changed_docx()
    page = web.post(f"/master/upload/{token(upload(web, data))}/save")
    assert "Saved as the current version" in words(page.text)
    now = json.loads(Path("master.json").read_text(encoding="utf-8"))
    assert now["experience"][0]["bullets"][0]["text"].startswith("Documented 40")
    kept = versions()
    h = History("history/history.db")
    assert [facts(h.master(v["id"])["content"]) for v in kept] == [facts(was), facts(now)]
    h.close()
    assert json.loads(Path("master.backup.json").read_text(encoding="utf-8")) == was
    assert Path("master_resume.docx").read_bytes() == source         # your own file is not touched
    assert master_status("master_resume.docx", "master.json")[0] == "ready"      # and does not win over the upload
    assert "Save this as" not in web.get("/new").text


def test_the_old_file_changing_later_is_noticed_again(web, place):
    data, old = changed_docx()
    web.post(f"/master/upload/{token(upload(web, data))}/save")
    Path("master_resume.docx").write_bytes(changed_docx(old=old, new="Answered 90 calls for the example help desk team during every single evening shift.")[0])
    assert master_status("master_resume.docx", "master.json")[0] == "convert"


def test_a_run_after_an_upload_makes_no_extra_version(web, place):
    data, _ = changed_docx()
    web.post(f"/master/upload/{token(upload(web, data))}/save")
    n = len(versions())
    h = History("history/history.db")
    master = ensure_master("master_resume.docx", "master.json")
    assert h.save_master(master, "master_resume.docx") == (n, False)
    h.close()


def test_the_same_file_again_says_so(web, place):
    page = upload(web, Path("master_resume.docx").read_bytes())
    assert "Nothing differs from your current version" in words(page.text)
    assert "nothing to save" in words(page.text) and "Save this version" not in page.text
    token = page.url.path.rsplit("/", 1)[1]
    assert "already the current version" in words(web.post(f"/master/upload/{token}/save").text)
    assert not Path("history/history.db").exists() and not Path("master.backup.json").exists()


def test_edits_made_here_are_mentioned_before_they_are_replaced(web, place):
    now = json.loads(Path("master.json").read_text(encoding="utf-8"))
    now["edited_by_hand"] = True
    Path("master.json").write_text(json.dumps(now), encoding="utf-8")
    data, _ = changed_docx()
    page = upload(web, data)
    assert "edited by hand" in words(page.text) and "would be replaced" in words(page.text)
    web.post(f"/master/upload/{token(page)}/save")
    h = History("history/history.db")
    assert h.master(1)["content"]["edited_by_hand"] is True          # your edits are a version now
    h.close()


def test_a_master_changed_meanwhile_is_not_replaced_unseen(web, place):
    data, _ = changed_docx()
    t = token(upload(web, data))
    now = json.loads(Path("master.json").read_text(encoding="utf-8"))
    now["summary"] = []
    Path("master.json").write_text(json.dumps(now), encoding="utf-8")
    page = web.post(f"/master/upload/{t}/save")
    assert page.status_code == 409 and "changed after" in words(page.text)
    assert json.loads(Path("master.json").read_text(encoding="utf-8")) == now
    assert "Saved" in web.post(f"/master/upload/{token(page)}/save").text       # after looking again


def test_the_first_master_can_be_uploaded(web, place):
    data = Path("master_resume.docx").read_bytes()
    for name in ("master_resume.docx", "master.json"):
        Path(name).unlink()
    assert "no master resume yet" in words(web.get("/master").text)
    assert 'href="/master"' in web.get("/new").text
    page = upload(web, data)
    assert "Saved" in web.post(f"/master/upload/{token(page)}/save").text and len(versions()) == 1


def test_a_job_that_gets_another_id_is_pointed_out(place):
    a = json.loads(Path("master.json").read_text(encoding="utf-8"))
    b = copy.deepcopy(a)
    b["experience"].insert(0, {"id": "", "title": "New Role", "company": "New Firm", "location": "", "dates": "2026", "bullets": []})
    for n, j in enumerate(b["experience"], 1):
        j["id"] = f"exp{n}"
    notes = m.moved_ids(a, b)
    assert notes and "exp1" in notes[0] and "New Role" in notes[0] and not m.moved_ids(a, copy.deepcopy(a))


def bomb():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", b"0" * 80_000_000)
    return out.getvalue()


@pytest.mark.parametrize("name, data, says", [
    ("cv.txt", b"text", "Pick a .docx or .pdf"), ("cv.docx", b"%PDF-1.4 not a docx", "not a Word file"), ("cv.pdf", b"PK\x03\x04", "not a PDF"),
    ("cv.docx", b"PK\x03\x04broken", "not a Word file"), ("cv.docx", b"", "not a Word file"), ("cv.docx", b"PK" + b"0" * 5_300_000, "larger than 5 MB"),
    ("cv.pdf", b"%PDF-" + b"0" * 10_600_000, "larger than 10 MB"), ("cv.docx", "bomb", "too large when it is unpacked"),
    ("cv.pdf", b"%PDF-1.4\nbroken", "could not be read"), ("cv.exe.docx", "zip", "not a Word file"), ("", b"", "Pick a")])
def test_a_wrong_file_is_refused(web, place, name, data, says):
    if data == "bomb":
        data = bomb()
    if data == "zip":
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("a.txt", "x")
        data = out.getvalue()
    before = Path("master.json").read_bytes()
    page = upload(web, data, name, "application/octet-stream") if name else web.post("/master/upload", data={"x": "1"})
    assert page.status_code == 400 and 'role="alert"' in page.text and says in words(page.text)
    assert Path("master.json").read_bytes() == before and not Path("history/history.db").exists()


def test_a_resume_without_sections_says_what_is_wrong(web, place):
    doc = Document()
    doc.add_paragraph("Only one line of text here")
    out = io.BytesIO()
    doc.save(out)
    page = upload(web, out.getvalue())
    assert page.status_code == 400 and "No section headings found" in words(page.text)


def test_text_in_a_resume_is_never_markup(web, place):
    data, _ = changed_docx(new="Wrote <script>alert(1)</script> filters for the example help desk team during every evening shift.")
    page = upload(web, data)
    assert "<script>alert" not in page.text and "&lt;script&gt;alert(1)" in page.text


def test_only_from_our_own_pages_and_only_a_known_upload(web, place):
    assert web.post("/master/upload", files={"resume": ("a.docx", b"x", DOCX)}, headers={"origin": "http://evil.example"}).status_code == 403
    assert web.get("/master/upload/nothing").status_code == 404
    assert web.post("/master/upload/nothing/save").status_code == 404


# ------------------------------------------------------------------ wording checks

def test_lint_names_the_line_and_never_changes_it(place, sample_master):
    master = copy.deepcopy(sample_master)
    master["experience"][0]["bullets"][0]["text"] = "Was responsible for things."
    before = copy.deepcopy(master)
    found = m.lint(master, {})
    row = next(r for r in found if r["text"] == "Was responsible for things.")
    assert row["place"].startswith(master["experience"][0]["title"]) and any("words" in x for x in row["issues"])
    assert master == before


# ------------------------------------------------------------------ versions and compare

def three_versions(web):
    first, old = changed_docx()
    web.post(f"/master/upload/{token(upload(web, first))}/save")
    second, _ = changed_docx(old=old, new="Escalated 15 alerts to the example network team during every weekend evening shift.")
    web.post(f"/master/upload/{token(upload(web, second))}/save")
    return old


def test_versions_are_listed_and_any_two_can_be_compared(web, place):
    old = three_versions(web)
    page = web.get("/master")
    text = words(page.text)
    assert "Version 3" in text and "Version 1" in text and text.count("Current") == 1
    diff = words(web.get("/master/compare?a=1&b=3").text)
    assert "Version 1" in diff and "Version 3" in diff and "Escalated 15 alerts" in diff
    assert "No differences" in words(web.get("/master/compare?a=2&b=2").text)
    assert web.get("/master/compare?a=1&b=99").status_code == 404
    assert web.get("/master/compare?a=x&b=1").status_code in (404, 422)


def test_an_older_version_can_be_made_current_again(web, place):
    three_versions(web)
    ask = web.post("/master/versions/1/use")
    assert "Make version 1 the current one?" in words(ask.text) and len(versions()) == 3
    before = json.loads(Path("master.json").read_text(encoding="utf-8"))
    done = web.post("/master/versions/1/use", data={"sure": "yes"})
    assert "current version" in words(done.text)
    now = json.loads(Path("master.json").read_text(encoding="utf-8"))
    kept = versions()
    h = History("history/history.db")
    assert facts(now) == facts(h.master(1)["content"]) and len(kept) == 4 and h.latest_master_id() == 4      # nothing newer was removed
    assert facts(h.master(3)["content"]) == facts(before) and h.master(4)["content"] == now
    h.close()
    assert master_status("master_resume.docx", "master.json")[0] == "ready"
    page = web.post("/master/versions/4/use", data={"sure": "yes"})
    assert "already the current version" in words(page.text) and len(versions()) == 4


def test_the_same_content_saved_again_is_the_latest_version(tmp_path):
    h = History(tmp_path / "h.db")
    a, b = {"header": ["A"]}, {"header": ["B"]}
    assert h.save_master(a) == (1, True) and h.save_master(b) == (2, True)
    assert h.save_master(a) == (1, False)                            # a run with an older version: no new one
    assert h.save_master(a, again=True) == (3, True) and h.latest_master_id() == 3
    assert h.save_master(a, again=True) == (3, False) and h.save_master(a) == (3, False)
    assert h.save_master(b, again=True) == (4, True) and h.master(3)["content"] == a
    h.close()


def test_every_difference_is_listed(sample_master):
    """Change each part in turn: it must show up. Ids and the way it was written down don't count."""
    def edits():
        yield "header", lambda x: x["header"].append("New line")
        yield "summary", lambda x: x["summary"].append({"id": "s9", "text": "New summary line"})
        yield "skill", lambda x: x["skills"][0]["items"].append("New Tool")
        yield "label", lambda x: x["skills"][0].update(label="New Label")
        yield "skill order", lambda x: x["skills"].reverse()
        for k in ("title", "company", "location", "dates"):
            yield k, lambda x, k=k: x["experience"][0].update({k: "Something New"})
        yield "job gone", lambda x: x["experience"].pop()
        yield "job order", lambda x: x["experience"].reverse()
        yield "bullet", lambda x: x["experience"][0]["bullets"][0].update(text="Something new")
        yield "bullet order", lambda x: x["experience"][0]["bullets"].reverse()
        for k in ("name", "context", "dates"):
            yield k, lambda x, k=k: x["projects"][0].update({k: "Something New"})
        yield "links", lambda x: x["projects"][0].update(links=[{"text": "new", "url": "https://example.com/new"}])
        yield "project gone", lambda x: x["projects"].pop()
        yield "education", lambda x: x["education"].append("New School")
        yield "certifications", lambda x: x["certifications"].append("New Certificate")
        yield "other", lambda x: x["other_sections"].append({"heading": "Awards", "lines": ["New award"]})
        yield "contact links", lambda x: x["header_links"].append({"text": "x", "url": "https://example.com/x"})
    for name, edit in edits():
        b = copy.deepcopy(sample_master)
        edit(b)
        assert m.changes(sample_master, b) and m.changes(b, sample_master), name
    same = copy.deepcopy(sample_master)
    same["source_hash"] = same["source_file"] = "other"
    for j in same["experience"]:
        j["id"] = "x" + j["id"]
        for x in j["bullets"]:
            x["id"] = "x" + x["id"]
    assert m.changes(sample_master, same) == []


def test_a_new_bullet_on_top_is_one_difference(sample_master):
    b = copy.deepcopy(sample_master)
    b["experience"][0]["bullets"].insert(0, {"id": "exp1_b0", "text": "A new first bullet"})
    rows = [r for _, rows in m.changes(sample_master, b) for r in rows]
    assert [(r["kind"], r["new"]) for r in rows] == [("Added", "A new first bullet")]


# ------------------------------------------------------------------ download

def test_the_docx_holds_everything_and_reads_back_the_same(web, place, sample_master):
    r = web.get("/master/download/docx")
    assert r.headers["content-type"] == DOCX and "attachment" in r.headers["content-disposition"] and ".docx" in r.headers["content-disposition"]
    again = m.read_upload("master.docx", r.content)
    assert facts(again) == facts(json.loads(Path("master.json").read_text(encoding="utf-8")))


def test_odd_parts_survive_the_docx(sample_master):
    master = copy.deepcopy(sample_master)
    master["projects"][0].update(name="A Very Long Project Name: With A Subtitle | Python, Splunk, Wireshark, Sysmon, Zeek and Suricata",
                                 context="Graduate Team Project", dates="Jan 2026 - Mar 2026",
                                 links=[{"text": "github.com/example/one", "url": "https://github.com/example/one"}])
    master["projects"][1]["bullets"] = master["projects"][1]["bullets"][:1]
    master["other_sections"].append({"heading": "AWARDS", "lines": ["Example Award, 2025"]})
    again = m.read_upload("master.docx", m.to_docx(master))
    a, b = facts(again), facts(master)
    for x in (a, b):
        for p in x["projects"]:
            p.pop("kind")
    assert a == b


def test_the_json_is_the_file_itself(web, place):
    r = web.get("/master/download/json")
    assert json.loads(r.content) == json.loads(Path("master.json").read_text(encoding="utf-8"))
    assert web.get("/master/download/exe").status_code == 404


# ------------------------------------------------------------------ the page

def test_the_page_shows_the_current_master(web, place, sample_master):
    page = web.get("/master")
    text = words(page.text)
    assert re.search(r'<a href="/master" aria-current="page"', page.text)
    for b in (b for j in sample_master["experience"] + sample_master["projects"] for b in j["bullets"]):
        assert re.sub(r"\s+", " ", b["text"]) in text
    assert "Wording to look at" in text and "never changed" in text


def test_a_broken_master_file_does_not_break_the_page(web, place):
    Path("master.json").write_text("{broken", encoding="utf-8")
    page = web.get("/master")
    assert page.status_code == 200 and "can't be read" in words(page.text)
    data = Path("master_resume.docx").read_bytes()
    assert "Saved" in web.post(f"/master/upload/{token(upload(web, data))}/save").text
    assert Path("master.backup.json").read_text(encoding="utf-8") == "{broken"


def test_a_failed_write_keeps_the_old_master(web, place, monkeypatch):
    import os
    before = Path("master.json").read_bytes()
    t = token(upload(web, changed_docx()[0]))
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("in use")))
    page = web.post(f"/master/upload/{t}/save")
    assert page.status_code == 400 and "could not be written" in words(page.text) and Path("master.json").read_bytes() == before


def test_new_application_leads_here_not_to_the_terminal(web, place):
    now = json.loads(Path("master.json").read_text(encoding="utf-8"))
    now["edited_by_hand"], now["source_hash"] = True, "other"
    Path("master.json").write_text(json.dumps(now), encoding="utf-8")
    page = web.get("/new").text
    assert 'href="/master"' in re.search(r"<main.*</main>", page, re.S).group(0) and "resume_forge convert" not in page


def test_hash_of_a_version_is_its_content(tmp_path):
    h = History(tmp_path / "h.db")
    h.save_master({"header": ["A"]})
    assert h.con.execute("SELECT content_hash FROM masters").fetchone()[0] == content_hash({"header": ["A"]})
    h.close()
