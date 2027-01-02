"""The Score page: the master alone, the master against a posting, and a finished .docx and .pdf.
Made-up data and fake AI answers. The numbers must be the ones of the score command."""
from __future__ import annotations

import html
import json
import re
import tempfile
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_scoring import SAMPLE, make_pair, master_dict
from test_wizard import BASE, at_skills, open_site, site  # noqa: F401

DOCX, PDF = "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/pdf"


def words(page):
    page = re.sub(r"<head>.*?</head>", "", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def plain_site(tmp_path, monkeypatch, master=None, **cfg):
    from resume_forge.web.app import create_app
    monkeypatch.chdir(tmp_path)
    if master is not None:
        Path("master.json").write_text(json.dumps(master), encoding="utf-8")
    return TestClient(create_app({"history_file": "history.db", "providers": {}, "master_json": "master.json",
                                  "master_file": "none.docx", **cfg}), base_url=BASE, headers={"origin": BASE})


def match_of(web, jd):
    """(the result page, its address) after the work ends."""
    r = web.post("/score/posting", data={"jd": jd}, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    url, end = r.headers["location"], time.monotonic() + 30
    while (s := web.get(url + "/status").json())["state"] == "working":
        assert time.monotonic() < end
        time.sleep(0.1)
    return web.get(url), url


def send(web, docx, pdf, names=("My resume.docx", "My resume.pdf")):
    return web.post("/score/files", files={"docx": (names[0], docx, DOCX), "pdf": (names[1], pdf, PDF)})


# ------------------------------------------------------------------ the master alone

def test_the_master_score_is_the_one_of_the_command_and_names_each_bullet(tmp_path, monkeypatch, capsys):
    from resume_forge.cli import main
    m = master_dict()
    m["experience"][0]["bullets"].append({"id": "exp1_b5", "text": "Wrote notes."})
    web = plain_site(tmp_path, monkeypatch, m)
    before = sorted(p.name for p in tmp_path.iterdir())
    text = words(web.get("/score").text)
    assert sorted(p.name for p in tmp_path.iterdir()) == before             # looking writes nothing
    root = Path(__file__).resolve().parents[1]
    Path("config.yaml").write_text((root / "config.example.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["score", "--master", "--master-json", "master.json"]) == 0
    q = json.loads(Path("output/master_scores.json").read_text(encoding="utf-8"))
    assert f"Resume quality {q['score']:g} {q['band']}" in text
    for c in q["categories"]:
        assert f"{c['name']} {c['score']:g} / {c['max']:g}" in text
    bullets = {b["id"]: b["text"] for k in ("experience", "projects") for e in m[k] for b in e["bullets"]}
    lost = [x for x in q["lost_points"] if x["where"] in bullets]
    assert lost and all(bullets[x["where"]] in text and x["reason"][1:] in text for x in lost)
    assert "proj1_b1" not in text and "Layer" not in text                    # names, not ids
    assert f"{len(bullets)} bullets" in text


def test_score_is_in_the_menu_between_skills_and_settings(tmp_path, monkeypatch):
    web = plain_site(tmp_path, monkeypatch, master_dict())
    menu = re.search(r"<nav.*?</nav>", web.get("/score").text, re.S).group()
    assert words(menu).split() == "Letters Paste History Master Skills Answers Score Settings New application".split()
    assert re.findall(r'href="([^"]+)" aria-current="page"', menu) == ["/score"]


def test_without_a_master_the_files_can_still_be_scored(tmp_path, monkeypatch):
    web = plain_site(tmp_path, monkeypatch)
    page = web.get("/score")
    assert page.status_code == 200 and "Upload your resume" in page.text and 'action="/score/files"' in page.text
    assert 'action="/score/posting"' not in page.text
    r = web.post("/score/posting", data={"jd": "We need Splunk skills. " * 9})
    assert r.status_code == 400 and "Upload your resume" in words(r.text)
    Path("master.json").write_text("{broken", encoding="utf-8")
    page = web.get("/score")
    assert page.status_code == 200 and "can't be read" in words(page.text) and 'action="/score/files"' in page.text


# ------------------------------------------------------------------ against a posting

def test_a_posting_gives_the_best_match_of_the_whole_master(site, sample_jd, capsys):
    from resume_forge.cli import main
    web, ai = site
    page, url = match_of(web, sample_jd)
    assert ai.steps() == ["job_requirements"]                               # one AI step: nothing is tailored
    assert not Path("output").exists() and "Example" not in words(web.get("/").text).split("History", 2)[-1]
    text = words(page.text)
    Path("jd.txt").write_text(sample_jd, encoding="utf-8")
    assert main(["score", "--master", "--master-json", "master.json", "--jd", "jd.txt"]) == 0
    r = json.loads(Path("output/jd_ceiling.json").read_text(encoding="utf-8"))
    assert f"Job match {r['score']:g} {r['verdict']}" in text
    for p in r["parts"]:
        assert f"{p['name']} {p['earned']:g} / {p['max']:g}" in text and p["detail"] in text
    for t in r["terms"]:
        assert t["term"] in text
    for f in r["hard_requirements"]:
        assert f["detail"].replace("profile.yaml", "your profile")[1:] in text
    assert "Layer" not in text and web.get(url).status_code == 200


def test_every_requirement_has_its_points_and_its_proof_and_preferred_ones_say_so(site):
    from types import SimpleNamespace
    from resume_forge.scoring.match import Flag, MatchResult, TermResult
    from resume_forge.web.wizard import ScoreJob
    web, _ = site
    job = ScoreJob({}, {}, "")
    job.posting = SimpleNamespace(requirements={})
    job.result = MatchResult(50, "Stretch", [], [TermResult("Splunk", "required", 1, "job", "Tuned Splunk.", share=40, points=40),
                                                 TermResult("KQL", "preferred", 0.3, "skills", "KQL", share=20, points=6, more="Only listed.")],
                             [Flag("Clearance", "fail", "the posting asks for Secret", "Secret clearance")], also_named=["DNS"])
    web.app.state.wizard._jobs["x"] = job
    text = words(web.get("/score/x").text)
    assert "Job 40 of 40 Splunk Tuned Splunk." in text and "Listed only 6 of 20 KQL preferred KQL Only listed." in text
    assert "Matches 1 of 1 required skill (1 proven in bullets), 1 of 1 preferred. Can't meet: Secret clearance." in text
    assert "found by code and not scored: DNS" in text and "Can't meet: clearance" in text


def test_too_few_skills_give_no_number(site):
    from types import SimpleNamespace
    from resume_forge.scoring.match import TOO_FEW, score_match
    from resume_forge.web.wizard import ScoreJob
    web, _ = site
    job = ScoreJob({}, {}, "")
    job.posting = SimpleNamespace(requirements={})
    m = {"experience": [], "projects": [], "skills": [], "certifications": [], "education": []}
    job.result = score_match(m, m, {"required_skills": ["Splunk"], "years_required": 3}, "")
    web.app.state.wizard._jobs["x"] = job
    text = words(web.get("/score/x").text)
    assert TOO_FEW in text and "Years of experience" in text and "None" not in text


def test_tailoring_the_same_posting_later_does_not_ask_again(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    from resume_forge.cli import load_config
    from resume_forge.web.app import create_app
    _, ai = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    cfg.update(cache=True, cache_dir="cache")
    Path("config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    web = TestClient(create_app(load_config("config.yaml")), base_url=BASE, headers={"origin": BASE})
    match_of(web, sample_jd)
    match_of(web, sample_jd)
    at_skills(web, sample_jd)
    assert ai.steps() == ["job_requirements"]


def test_a_posting_that_cannot_be_used_is_said_and_kept(site):
    web, ai = site
    r = web.post("/score/posting", data={"jd": "Too short <b>"})
    assert r.status_code == 400 and "too short" in r.text and "Too short &lt;b&gt;" in r.text
    r = web.post("/score/posting", data={"jd": "x" * 80}, files={"posting": ("jd.txt", b"y" * 80, "text/plain")})
    assert r.status_code == 400 and "Use one of them" in r.text
    assert ai.steps() == []


def test_a_picked_text_file_works_and_the_posting_can_be_changed(site, sample_jd):
    web, ai = site
    r = web.post("/score/posting", files={"posting": ("jd.txt", sample_jd.encode(), "text/plain")}, follow_redirects=False)
    assert r.status_code == 303
    page, url = match_of_open(web, r.headers["location"])
    back = re.search(r'href="(/score\?from=\w+)"', page.text).group(1)
    assert sample_jd.strip().splitlines()[0] in html.unescape(web.get(back).text)
    assert web.get("/score/nothing").status_code == web.get("/score?from=nothing").status_code == 404


def match_of_open(web, url):
    end = time.monotonic() + 30
    while web.get(url + "/status").json()["state"] == "working":
        assert time.monotonic() < end
        time.sleep(0.1)
    return web.get(url), url


def test_a_failed_reading_is_explained_and_can_be_tried_again(site, sample_jd, monkeypatch):
    from resume_forge import jdextract
    from resume_forge.llm import LLMError
    web, ai = site
    real = jdextract.prepare_job

    def down(*a, **kw):
        raise LLMError("The provider did not answer.")
    monkeypatch.setattr(jdextract, "prepare_job", down)
    page, url = match_of(web, sample_jd)
    assert "The provider did not answer." in page.text and f'action="{url}/retry"' in page.text
    monkeypatch.setattr(jdextract, "prepare_job", real)
    web.post(url + "/retry")
    page, _ = match_of_open(web, url)
    assert "Job match" in words(page.text)


def test_one_at_a_time_keeps_the_posting(site, sample_jd):
    web, ai = site
    from resume_forge.web.wizard import Work
    other = Work("making")
    other.state = "working"
    web.app.state.wizard._jobs["x"] = other
    r = web.post("/score/posting", data={"jd": sample_jd})
    assert r.status_code == 409 and sample_jd.strip().splitlines()[0] in html.unescape(r.text) and ai.steps() == []


# ------------------------------------------------------------------ a finished pair

def test_a_pair_gets_the_checks_and_the_score_of_the_command(tmp_path, monkeypatch, capsys):
    from resume_forge.scoring.ats import audit_files
    from resume_forge.scoring.quality import from_docx, score_quality
    web = plain_site(tmp_path, monkeypatch)
    docx, pdf = make_pair(tmp_path)
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    r = send(web, docx.read_bytes(), pdf.read_bytes(), ("Dana <b>.docx", "Dana.pdf"))
    text, ats = words(r.text), audit_files(docx, pdf, 2)
    q = score_quality(from_docx(docx), {})
    assert r.status_code == 200 and ats.overall == "pass"
    assert all(c.name in text and c.detail in text for c in ats.checks)
    assert "File check Pass" in text and f"Resume quality No number {q.band}" in text and q.score is None
    assert "truth check is not done" in text and "Dana &lt;b&gt;.docx" in r.text and "Layer" not in text
    assert list(temp.iterdir()) == [] and not Path("output").exists()      # nothing is kept


def test_problems_in_a_pair_are_shown(tmp_path, monkeypatch):
    web = plain_site(tmp_path, monkeypatch, scoring={"max_file_mb": 0.001})
    docx, pdf = make_pair(tmp_path, contact_in_header=True)
    text = words(send(web, docx.read_bytes(), pdf.read_bytes()).text)
    assert "File check Fail" in text and "contact details are only in the Word header" in text and "(max 0.001 MB)" in text
    text = words(send(web, docx.read_bytes(), b"%PDF-1.4 broken").text)
    assert "Files open" in text and "could not open" in text and "Resume quality" not in text


@pytest.mark.parametrize("names, data, why", [
    (("", ""), (b"", b""), "Pick both files"),
    (("r.docx", ""), (None, b""), "Pick both files"),
    (("r.pdf", "r.docx"), (b"%PDF-1", b"PK"), "Word file (.docx) in the first box"),
    (("r.docx", "r.pdf"), (b"not a zip", b"%PDF-1.4"), "not a Word file"),
    (("r.docx", "r.pdf"), (None, b"<html>"), "not a PDF"),
    (("r.docx", "r.pdf"), (b"PK" + b"0" * 5 * 1_048_576, b"%PDF-1.4"), "larger than 5 MB"),
])
def test_files_that_cannot_be_used_are_refused(tmp_path, monkeypatch, names, data, why):
    web = plain_site(tmp_path, monkeypatch, master_dict())
    good = make_pair(tmp_path)[0].read_bytes()
    r = send(web, good if data[0] is None else data[0], data[1], names)
    assert r.status_code == 400 and why in words(r.text), words(r.text)[:900]


def test_the_scores_need_no_history_and_another_site_cannot_send_files(tmp_path, monkeypatch):
    web = plain_site(tmp_path, monkeypatch, master_dict())
    docx, pdf = make_pair(tmp_path, rows=SAMPLE)
    r = web.post("/score/files", files={"docx": ("a.docx", docx.read_bytes(), DOCX), "pdf": ("a.pdf", pdf.read_bytes(), PDF)},
                 headers={"origin": "http://evil.example"})
    assert r.status_code == 403 and not Path("history.db").exists()
