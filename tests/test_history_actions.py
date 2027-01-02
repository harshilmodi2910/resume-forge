"""History in the browser: retailor, export as .zip and delete. Made-up runs, fake AI answers, no Word."""
from __future__ import annotations

import html
import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_history import JD_RAW, MASTER, record, scores  # noqa: F401
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_wizard import finish, ticked, wait
from test_wizard_results import at_score, improved, loop_site  # noqa: F401

from resume_forge.history import History

BASE = "http://127.0.0.1:8000"


def words(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page.replace("<wbr>", ""))))


@pytest.fixture
def h(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    h = History("history.db")
    yield h
    h.close()


@pytest.fixture
def web(h, tmp_path):
    from resume_forge.web.app import create_app
    return TestClient(create_app({"history_file": "history.db", "providers": {}, "backup_dir": "backups", "output_dir": "output",
                                  "master_json": "master.json", "master_file": "none.docx"}), base_url=BASE, headers={"origin": BASE})


def write_letter(h, rid, name="Dana", files=None):
    from resume_forge.messages import Draft, Inputs, Sentence, Source
    line = "I reviewed Windows event logs."
    d = Draft("cover_letter", "Dear Hiring Manager,", "Sincerely,\nAlex Rivera", "", [Sentence(line, ["exp1_b1"], 1)],
              {"exp1_b1": Source("Analyst", line, "job")})
    return h.save_message(rid, Inputs("cover_letter", to_name=name), d, files)


def ask(web, rid):
    """The delete page: (its words, what the form sends)."""
    page = web.get(f"/runs/{rid}/delete")
    assert page.status_code == 200, page.text
    return words(page.text), dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page.text))


# ------------------------------------------------------------------ export

def test_export_is_one_zip_with_what_the_command_writes(web, h, tmp_path):
    rid = record(h, tmp_path)
    write_letter(h, rid)
    r = web.get(f"/runs/{rid}/export.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert f"run_{rid}_Example_Corp.zip" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        got = {n: z.read(n) for n in z.namelist()}
        assert z.testzip() is None
    folder = tmp_path / "command"
    want = {p.relative_to(folder).as_posix(): p.read_bytes().replace(b"\r\n", b"\n") for p in h.export(rid, folder)}
    assert {n: b.replace(b"\r\n", b"\n") for n, b in got.items()} == want
    assert {"report.md", "diff.md", "scores.json", "master.json", "jd_raw.txt"} < set(got)
    assert json.loads(got["master.json"]) == json.loads(json.dumps(MASTER)) and got["jd_raw.txt"].decode() == JD_RAW
    assert not [n for n in got if n.startswith(("/", "..")) or ":" in n or "\\" in n]
    assert "export.zip" in web.get(f"/runs/{rid}").text and web.get("/runs/99/export.zip").status_code == 404


# ------------------------------------------------------------------ delete

def test_the_dialog_lists_everything_that_goes(web, h, tmp_path):
    keep = record(h, tmp_path)
    changed = json.loads(json.dumps(MASTER))
    changed["certifications"] = []
    gone = record(h, tmp_path, master=changed, company="Sample Bank", jd="GRC Analyst at Sample Bank. NIST CSF, risk registers.", tag="second try")
    h.save_master(MASTER, "", "newest", again=True)
    h.mark(gone, "applied", "2026-01-05", "by email")
    write_letter(h, gone, files={"docx": h.run(gone)["files"][0]["path"]})
    text, _ = ask(web, gone)
    goes, stays = text.split("What stays")
    names = [Path(f["path"]).name for f in h.run(gone)["files"]]
    for part in (f"Run {gone}", "Sample Bank", "report", "scores", *names, "second try", "applied on 2026-01-05", "by email", "Cover letter to Dana",
                 "The job posting"):
        assert part in goes, part
    version = f"Master version {h.run(gone)['master_id']}"          # no other run uses it, and it is not the latest
    assert version not in goes and version in stays
    assert "can't be undone" in text and f"Run {keep}" not in goes
    assert [r["id"] for r in h.runs()] == [gone, keep]              # looking deletes nothing


def test_the_dialog_lists_what_stays(web, h, tmp_path):
    first = record(h, tmp_path)
    second = record(h, tmp_path, parent=first)
    out = Path("output")
    out.mkdir()
    for f in h.run(first)["files"]:
        h.con.execute("UPDATE files SET path=? WHERE run_id=? AND kind=?", (str(out / Path(f["path"]).name), first, f["kind"]))
        (out / Path(f["path"]).name).write_bytes(b"x")
    h.con.commit()
    stem = Path(h.run(first)["files"][0]["path"]).stem
    (out / f"{stem}_report.md").write_text("x", encoding="utf-8")
    (out / "another_file.docx").write_text("x", encoding="utf-8")
    from resume_forge import maintenance
    maintenance.back_up("history.db", "backups")
    text, form = ask(web, first)
    goes, stays = text.split("What stays")
    for part in (f"The job posting, which run {second} also uses", "Master version 1", f"Run {second}", "re-tailored", f"{stem}.docx", f"{stem}_report.md",
                 "backup", "Saved AI answers"):
        assert part in stays, part
    assert "another_file" not in text and "The job posting" not in goes and "Master version" not in goes
    web.post(f"/runs/{first}/delete", data=form)
    assert len(list(out.iterdir())) == 4 and len(list(Path("backups").iterdir())) == 1
    left = h.run(second)
    assert left["parent_id"] is None and left["jd_raw"] == JD_RAW and h.master(left["master_id"])


def test_a_status_is_warned_about_before_everything_else(web, h, tmp_path):
    rid = record(h, tmp_path)
    text, _ = ask(web, rid)
    assert "This run is marked" not in text
    h.mark(rid, "interview", "2026-01-19")
    h.mark(rid, "applied", "2026-01-05", "entered later")           # the latest date counts, not the last entry
    text, _ = ask(web, rid)
    warning = "This run is marked Interview (2026-01-19). Deleting it removes that record."
    assert text.index("Delete run") < text.index(warning) < text.index("What goes")


def test_file_names_can_wrap_only_after_underscores_dots_and_hyphens(web, h, tmp_path):
    rid = record(h, tmp_path, company="A_<b>_Co")
    page = web.get(f"/runs/{rid}/delete").text
    name = Path(h.run(rid)["files"][0]["path"]).name
    assert re.sub(r"([_.-])(?=.)", r"\1<wbr>", name) in page and "<b>" not in page and "&lt;b&gt;" in page
    assert "2026-<wbr>" not in page                                 # a date is not a file name


def test_deleting_removes_exactly_what_was_listed_and_says_so(web, h, tmp_path):
    keep, gone = record(h, tmp_path), record(h, tmp_path, company="Sample Bank")
    _, form = ask(web, gone)
    r = web.post(f"/runs/{gone}/delete", data=form)
    assert r.url.path == "/" and f"Run {gone} was deleted" in words(r.text)
    assert [x["id"] for x in h.runs()] == [keep] and web.get(f"/runs/{gone}").status_code == 404
    assert web.get(f"/runs/{gone}/delete").status_code == web.post(f"/runs/{gone}/delete", data=form).status_code == 404


def test_nothing_is_deleted_without_the_list_that_was_shown(web, h, tmp_path):
    rid = record(h, tmp_path)
    assert web.post(f"/runs/{rid}/delete").status_code == 409
    _, form = ask(web, rid)
    h.mark(rid, "interview", "2026-02-01")                          # in another tab
    again = web.post(f"/runs/{rid}/delete", data=form)
    assert again.status_code == 409 and "changed" in words(again.text) and "interview on 2026-02-01" in words(again.text)
    assert h.run(rid) and web.post(f"/runs/{rid}/delete", data=form, headers={"origin": "http://evil.example"}).status_code == 403
    _, form = ask(web, rid)
    web.post(f"/runs/{rid}/delete", data=form)
    assert h.runs() == []


def test_the_list_is_escaped(web, h, tmp_path):
    rid = record(h, tmp_path, company="<script>alert(1)</script>")
    page = web.get(f"/runs/{rid}/delete").text
    assert "<script>alert" not in page and "&lt;script&gt;alert(1)" in page


def test_a_run_is_not_deleted_while_something_is_worked_on(web, h, tmp_path):
    from resume_forge.web.wizard import Job
    rid = record(h, tmp_path)
    _, form = ask(web, rid)
    job = Job({}, {}, "", {"jd": "", "company": "", "role": ""})
    job.state = "working"
    web.app.state.wizard._jobs["busy"] = job
    assert web.post(f"/runs/{rid}/delete", data=form).status_code == 409 and h.run(rid)


def test_a_parent_that_is_gone_does_not_stop_a_run_from_being_saved(h, tmp_path):
    old = record(h, tmp_path)
    h.delete_run(old)
    assert h.run(record(h, tmp_path, parent=99))["parent_id"] is None


# ------------------------------------------------------------------ retailor

def retailored(web, rid, **more):
    r = web.post(f"/runs/{rid}/retailor", data=more, follow_redirects=False)
    assert r.status_code == 303, r.text
    s = wait(web, r.headers["location"])
    assert s["state"] == "ready" and s["next"].endswith("/skills"), s
    return s["next"].removesuffix("/skills")


def test_retailor_uses_the_stored_posting_and_the_current_master_and_compares(loop_site, sample_jd, tmp_path):  # noqa: F811
    web, ai = loop_site
    improved(web, at_score(web, sample_jd, company="Example Corp", role="My Own Title"))
    db = next(tmp_path.rglob("history.db"))
    h = History(db)
    before = h.run(1)
    master = json.loads(Path("master.json").read_text(encoding="utf-8"))
    master["certifications"].append("Splunk Core Certified User | Splunk - Issued Jan 2026")
    Path("master.json").write_text(json.dumps(master), encoding="utf-8")
    url = retailored(web, 1)
    skills = web.get(url + "/skills").text
    assert "run 1" in words(skills)
    web.post(url + "/skills", data={"skill": ticked(skills), "action": "keep"})
    assert wait(web, url)["next"] == url + "/score"
    improved(web, url)
    new = h.run(2)
    assert (new["parent_id"], new["tag"], new["company"], new["role"]) == (1, "retailor", "Example Corp", "My Own Title")
    assert new["jd_raw"] == before["jd_raw"] and new["job_id"] == before["job_id"]
    assert "Splunk Core Certified User | Splunk - Issued Jan 2026" in h.master(new["master_id"])["content"]["certifications"]
    assert h.run(1) == before                                       # the old run and its files stay as they were
    assert {Path(f["path"]).name for f in new["files"]}.isdisjoint(Path(f["path"]).name for f in before["files"])
    for page in (web.get(url + "/review").text, web.get("/runs/2").text):
        table = words(re.search(r'<table class="table versus".*?</table>', page, re.S).group())
        for r in (before, new):
            assert f"Run {r['id']}" in table and f"{r['scores']['layer_a']['score']:g}" in table and f"{r['scores']['layer_b']['score']:g}" in table
    assert 'class="table versus"' not in web.get("/runs/1").text
    h.close()


def test_retailor_asks_before_a_changed_resume_file_is_converted(loop_site, sample_jd, tmp_path):  # noqa: F811
    web, ai = loop_site
    improved(web, at_score(web, sample_jd))
    Path("master.json").unlink()
    calls = len(ai.steps())
    page = web.post("/runs/1/retailor")
    assert page.status_code == 200 and "Re-tailoring run 1" in words(page.text) and len(ai.steps()) == calls
    assert not Path("master.json").exists()
    token = re.search(r'name="convert" value="([^"]+)"', page.text).group(1)
    again = re.search(r'name="again" value="([^"]+)"', page.text).group(1)
    jd = html.unescape(re.search(r'<textarea name="jd"[^>]*>(.*?)</textarea>', page.text, re.S).group(1))
    r = web.post("/new", data={"jd": jd, "convert": token, "again": again}, follow_redirects=False)
    s = wait(web, r.headers["location"])
    assert s["state"] == "ready" and web.app.state.wizard.job(s["next"].split("/")[2]).run.parent == 1


def test_retailor_of_nothing_and_with_a_made_up_parent(loop_site, sample_jd):  # noqa: F811
    web, _ = loop_site
    assert web.post("/runs/9/retailor").status_code == 404
    assert web.post("/runs/9/retailor", headers={"origin": "http://evil.example"}).status_code == 403
    s = wait(web, web.post("/new", data={"jd": sample_jd, "again": "77"}, follow_redirects=False).headers["location"])
    assert web.app.state.wizard.job(s["next"].split("/")[2]).run.parent is None


def test_deleting_the_old_run_meanwhile_does_not_link_to_another_one(loop_site, sample_jd, tmp_path):  # noqa: F811
    """Its number can be given out again."""
    web, _ = loop_site
    first = at_score(web, sample_jd)
    improved(web, first)
    url = retailored(web, 1)
    _, form = ask(web, 1)
    web.post("/runs/1/delete", data=form)
    assert web.get(first + "/review").status_code == 404            # the finished application that was that run
    web.post(url + "/skills", data={"skill": ticked(web.get(url + "/skills").text), "action": "keep"})
    wait(web, url)
    finish(web, url)
    h = History(next(tmp_path.rglob("history.db")))
    assert [(r["id"], r["parent_id"]) for r in h.runs()] == [(1, None)]
    h.close()


def test_scores_side_by_side_with_an_unverified_run(web, h, tmp_path):
    old = record(h, tmp_path, passed=False)
    new = record(h, tmp_path, parent=old, a=91.0)
    table = words(re.search(r'<table class="table versus".*?</table>', web.get(f"/runs/{new}").text, re.S).group())
    assert "Unverified" in table and "91" in table


def test_an_old_score_is_never_compared_with_a_new_one():
    from pathlib import Path

    from fastapi.templating import Jinja2Templates

    from resume_forge.web import app as web
    env = Jinja2Templates(directory=str(Path(web.__file__).parent / "templates")).env
    env.filters.update(score=lambda v: "-" if v is None else f"{v:g}")

    def run(number, version, **match):
        mark = {"version": version} if version else {}
        return {"id": number, "master_id": 1, "status": "verified", "scores": {
            "layer_a": {"score": 90, "band": "Strong", **mark}, "layer_b": {"score": 80, "verdict": "Strong match", **mark, **match}, "layer_c": {"overall": "pass"}}}
    def shown(*pair):
        return " ".join(re.sub(r"<[^>]+>", " ", env.get_template("versus.html").render(pair=pair)).split()).replace("&#39;", "'")
    mixed = shown(run(1, None), run(2, 2, cant_meet=["Clearance"]))
    assert mixed.count("old scoring") == 3 and "These numbers can't be compared." in mixed and "Can't meet: clearance" in mixed
    assert "can't be compared" not in shown(run(1, 2), run(2, 2)) and "can't be compared" not in shown(run(1, None), run(2, None))
