"""Just want file is scored like a normal run: checks against the master, the three layers, the saved reading, the letter check,
Score again and the learning list. Made-up text and a fake AI that only ever reads the posting."""
from __future__ import annotations

import copy
import html
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from resume_forge import fit, llm
from resume_forge import pasted_resume as pr
from resume_forge.added_skills import status
from resume_forge.history import History
from resume_forge.pasted_letter import letter_check
from resume_forge.scoring import alone
from resume_forge.signs import in_letter
from test_just_want_file_pages import make, sound
from test_message_pages import done, site  # noqa: F401 (fixture)
from test_messages import MASTER, SOC, cfg  # noqa: F401 (fixture)
from test_pasted_letter import BODY
from test_pasted_letter_pages import web  # noqa: F401 (fixture)
from test_pasted_resume import RESUME
from test_wizard_results import words

POSTING = SOC["posting"]
ROOT = Path(__file__).resolve().parents[1]


class Reader:
    """An AI that reads postings, keeps what it was sent and can be down."""

    def __init__(self):
        self.calls, self.down = [], False
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        import httpx
        import openai
        self.calls.append(kw)
        if self.down:
            raise openai.RateLimitError("busy", response=httpx.Response(429, request=httpx.Request("POST", "http://x")), body=None)
        said = SOC["extraction"] if isinstance(SOC["extraction"], str) else json.dumps(SOC["extraction"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=said), finish_reason="stop")], model=kw["model"], usage=None)


@pytest.fixture
def scored(web, cfg, tmp_path, monkeypatch):  # noqa: F811
    """(browser, the reader, history file), with the saved readings on."""
    from fastapi.testclient import TestClient

    from resume_forge.web.app import create_app
    from test_wizard import BASE
    ai = Reader()
    monkeypatch.setattr(llm, "make_client", lambda p: ai)
    monkeypatch.setattr("time.sleep", lambda s, real=__import__("time").sleep: real(min(s, .02)))
    cfg.update(cache=True, profile_file=str(tmp_path / "profile.yaml"))
    return TestClient(create_app(cfg), base_url=BASE, headers={"origin": BASE}), ai, web[2]      # the app copies the settings when it starts


def entry(db, number=None):
    h = History(db)
    try:
        return h.made(number or h.all_made()[0]["id"])
    finally:
        h.close()


# ------------------------------------------------------------------ with a posting

def test_a_posting_gives_the_three_layers_in_the_usual_layout(scored):
    browser, ai, db = scored
    at = make(browser, posting=POSTING)
    said = sound(browser.get(at).text)
    for part in ("Resume quality", "Job match", "File check", "Lost points", "Best possible with this master", "Score again"):
        assert part in said, part
    m = entry(db)
    s = m["data"]["score"]
    assert s["layer_a"]["score"] is None and "Not enough bullets to score" in said          # this made-up resume has 5
    assert s["layer_b"]["score"] > 0 and s["layer_c"]["checks"] and m["form"]["posting"] == POSTING.strip()
    assert "Not scored" not in said and len(ai.calls) == 1


def test_only_the_posting_is_sent(scored):
    browser, ai, _ = scored
    make(browser, posting=POSTING, letter=BODY, resume=RESUME.replace("DNS", "Kubernetes"))
    sent = json.dumps([c["messages"] for c in ai.calls])
    assert len(ai.calls) == 1 and "Record every case" in sent
    for mine in ("Scanned 90 servers", "Example Networks", "Kubernetes", "Alex", "Sam Lee", BODY[:40]):
        assert mine not in sent, mine


def test_the_pasted_text_is_in_the_file_as_it_was(scored, tmp_path):
    from docx import Document
    browser, _, db = scored
    make(browser, posting=POSTING, resume=RESUME.replace("90 servers", "900 servers").replace("DNS", "Kubernetes"))
    m = entry(db)
    (tmp_path / "x.docx").write_bytes(next(f["data"] for f in m["files"] if f["kind"] == "resume_docx"))
    text = "\n".join(p.text for p in Document(str(tmp_path / "x.docx")).paragraphs)
    assert "900 servers" in text and "Kubernetes" in text and "DKIM, SPF" in text and m["data"]["score"]


def test_a_run_and_a_pasted_resume_use_one_scoring_function(scored, monkeypatch):
    import inspect

    from resume_forge import pasted_score, pipeline
    for where in (pipeline.TailorRun._score if hasattr(pipeline, "TailorRun") else pipeline, pasted_score):
        said = inspect.getsource(where)
        assert re.search(r"score_(?:built|with_profile)\(", said) and "score_quality(" not in said and "score_match(" not in said


# ------------------------------------------------------------------ without one, or when it can't be read

@pytest.mark.parametrize("posting", ["", "  \n "])
def test_no_posting_still_gives_the_files(scored, posting):
    browser, ai, db = scored
    at = make(browser, posting=posting)
    text = browser.get(at).text
    said = sound(text)
    assert "Not scored: no job posting" in said and "Resume quality" not in said and "Score again" not in said and "Verified" in said
    assert set(re.findall(r"/files/\d+/files/(\w+)\"", text)) == {"resume_docx", "resume_pdf"} and ai.calls == []
    assert "Not scored: no job posting" in words(browser.get("/?show=files").text) and entry(db)["data"]["score"] is None


def test_a_posting_that_cannot_be_read_still_gives_the_files(scored):
    browser, ai, db = scored
    ai.down = True
    at = make(browser, posting=POSTING, letter=BODY)
    said = sound(browser.get(at).text)
    assert "Not scored: the posting could not be read" in said and "Score again" in said and len(entry(db)["files"]) == 4
    ai.down = False
    before = entry(db)["files"]
    assert browser.post(at + "/score", follow_redirects=False).status_code == 303
    r = browser.post(at + "/score", follow_redirects=False)
    assert done(browser, r.headers["location"]) == at
    m = entry(db)
    assert m["data"]["score"]["layer_b"]["score"] > 0 and m["files"] == before and "Not scored" not in words(browser.get(at).text)


def test_a_bug_in_the_scoring_still_gives_the_files(scored, monkeypatch):
    browser, _, db = scored

    def broken(*a, **k):
        raise ZeroDivisionError("a bug")
    monkeypatch.setattr(alone, "score_built", broken)
    said = words(browser.get(make(browser, posting=POSTING)).text)
    assert "Not scored: the scoring did not work" in said and len(entry(db)["files"]) == 2


def test_a_letter_alone_has_nothing_to_score(scored):
    browser, ai, _ = scored
    said = sound(browser.get(make(browser, resume="", letter=BODY, posting=POSTING)).text)
    assert "Not scored: there is no resume" in said and "Score again" not in said and "Verified" not in said and ai.calls == []


# ------------------------------------------------------------------ the same posting, the same reading

def test_a_posting_that_was_read_is_not_read_again(scored):
    browser, ai, db = scored
    first = make(browser, posting=POSTING)
    a = entry(db)["data"]["score"]["layer_b"]
    make(browser, posting="\n" + POSTING.replace("\n", "\r\n") + "\n\n")
    assert len(ai.calls) == 1 and entry(db)["data"]["score"]["layer_b"] == a
    r = browser.post(first + "/score", follow_redirects=False)
    done(browser, r.headers["location"])
    assert len(ai.calls) == 1 and "saved reading" in words(browser.get(first).text).lower()


def test_it_shares_the_reading_of_a_normal_run(scored, cfg):  # noqa: F811
    browser, ai, _ = scored
    alone.read_posting(POSTING, MASTER, cfg)
    make(browser, posting=POSTING)
    assert len(ai.calls) == 1


def test_score_again_makes_no_file(scored, monkeypatch):
    browser, _, db = scored
    at = make(browser, posting=POSTING)
    was = entry(db)
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: pytest.fail("a file was made"))
    r = browser.post(at + "/score", follow_redirects=False)
    assert done(browser, r.headers["location"]) == at
    now = entry(db)
    assert now["files"] == was["files"] and now["form"] == was["form"] and now["data"]["score"] == was["data"]["score"]
    assert browser.post("/paste/files/99/score").status_code == 404


def test_an_older_score_is_not_lost_when_the_ai_is_down(scored, cfg):  # noqa: F811
    import shutil
    browser, ai, db = scored
    at = make(browser, posting=POSTING)
    was = entry(db)["data"]["score"]
    shutil.rmtree(cfg["cache_dir"])
    ai.down = True
    done(browser, browser.post(at + "/score", follow_redirects=False).headers["location"])
    said = sound(browser.get(at).text)
    assert entry(db)["data"]["score"] == was and "Scoring again did not work: the posting could not be read" in said and "Not scored" not in said


# ------------------------------------------------------------------ skills without proof

def test_added_skills_are_counted_in_the_status(scored):
    browser, _, db = scored
    at = make(browser, posting=POSTING, resume=RESUME.replace("Wireshark, DNS", "Wireshark, DNS, Kubernetes, ServiceNow Pro"))
    said = sound(browser.get(at).text)
    assert entry(db)["data"]["added"] == ["Kubernetes", "ServiceNow Pro"]
    assert "Verified 2 skills added without proof Kubernetes ServiceNow Pro" in said and "Verified 2 skills added without proof" in words(browser.get("/").text)
    assert entry(db)["data"]["score"]["layer_b"]["added_without_proof"] == ["Kubernetes", "ServiceNow Pro"]


def test_a_skill_in_a_master_bullet_has_proof(cfg):  # noqa: F811
    master = copy.deepcopy(MASTER)
    master["experience"][1]["bullets"][0]["text"] = "Wrote 12 Flask endpoints in Python and tested them with pytest."
    pasted = pr.read(RESUME.replace("DNS", "Flask"))
    assert pr.missing_skills(pasted, master, cfg) == [] and pr.missing_skills(pasted, MASTER, cfg) == ["Flask"]


def match_of(text, cfg, req):  # noqa: F811
    from resume_forge.pasted_score import plan_to_score
    from resume_forge.scoring.match import score_match
    pasted = pr.read(text)
    plan = plan_to_score(pasted, MASTER, cfg)
    return {t.term: t.earned for t in score_match(plan, MASTER, req, "", cfg).terms}


def test_a_missing_skill_never_counts_more_than_the_skills_line(cfg):  # noqa: F811
    req = {"required_skills": ["Kubernetes", "Nessus"], "preferred_skills": []}
    text = RESUME.replace("DNS", "Kubernetes").replace("Kept network diagrams current", "Ran Kubernetes clusters")
    got = match_of(text, cfg, req)
    assert got["Kubernetes"] == .3 and got["Nessus"] == 1.0


def test_only_the_missing_part_of_a_group_is_without_proof(cfg):  # noqa: F811
    from resume_forge.added_skills import names, without
    from resume_forge.pasted_score import plan_to_score
    plan = plan_to_score(pr.read(RESUME.replace("DNS", "SIEM (Splunk, QRadar)")), MASTER, cfg)
    assert names(plan) == ["QRadar"]
    left = [i for s in without(plan)["skills"] for i in s["items"]]
    assert "Splunk" in left and not any("QRadar" in i for i in left)


def test_the_best_possible_score_counts_only_the_master(scored):
    browser, _, db = scored
    make(browser, posting=POSTING)
    plain = entry(db)["data"]["score"]["layer_b"]["ceiling"]
    make(browser, posting=POSTING, resume=RESUME.replace("Kept network diagrams current", "Led ServiceNow, Docker, Git and SQL work"))
    m = entry(db)
    assert m["data"]["look"] and m["data"]["score"]["layer_b"]["ceiling"] <= plain


def test_the_learning_list_only_when_asked(scored):
    browser, _, db = scored
    at = make(browser, posting=POSTING, resume=RESUME.replace("DNS", "Kubernetes"))
    h = History(db)
    assert h.to_learn() == []
    assert "Add these to my learning list" in words(browser.get(at).text)
    for _ in range(2):
        assert browser.post(at + "/learn", follow_redirects=False).status_code == 303
    assert [(x["term"], x["postings"]) for x in h.to_learn()] == [("Kubernetes", 1)]
    said = words(browser.get(at).text)
    assert "On your learning list" in said and "Add these to my learning list" not in said
    h.close()


def test_a_skill_can_be_learned_without_a_posting(scored):
    browser, _, db = scored
    at = make(browser, resume=RESUME.replace("DNS", "Zabbix"))
    browser.post(at + "/learn")
    h = History(db)
    assert [(x["term"], x["postings"]) for x in h.to_learn()] == [("Zabbix", 0)]
    h.close()


# ------------------------------------------------------------------ titles, employers, dates and project names

LONG = {"id": "proj9", "name": "Policy-Checker: Rules & Audit Tool | Python", "bullets": [{"id": "proj9_b1", "text": "Wrote 9 audit rules in Python and tested each one."}]}
TEAM = {"id": "proj8", "name": "Team Policy Project: A Long Subtitle | Graduate Academic Project", "bullets": [{"id": "proj8_b1", "text": "Compared 3 frameworks for a course on policy writing."}]}


def look(text, cfg, *projects):  # noqa: F811
    rows = pr.check(pr.read(text), {**MASTER, "projects": [*MASTER["projects"], *projects]}, cfg)
    return [f"{r['where']}: {'; '.join(r['problems'])}" for r in rows if r["status"] != "pass"]


def test_a_true_resume_has_nothing_to_look_at(cfg):  # noqa: F811
    assert look(RESUME, cfg) == []


@pytest.mark.parametrize("old,new,said", [
    ("Junior Security Analyst |", "Senior Security Analyst |", "Junior Security Analyst"), ("| Example Networks |", "| Example Network Group |", "Example Networks"),
    ("Jun 2023 - Present", "Jun 2021 - Present", "Jun 2023 - Present"), ("Detection Home Lab", "Enterprise SOC", "No project in your master has this name"),
    ("Subnet Calculator | Python", "Subnet Calculator | Rust", "Rust")])
def test_a_wrong_fact_in_a_line_is_said(cfg, old, new, said):  # noqa: F811
    assert said in " | ".join(look(RESUME.replace(old, new), cfg))


@pytest.mark.parametrize("dates", ["Jun 2023 \u2013 Present", "June 2023 to Present", "jun 2023-present", "June 2023 - Current"])
def test_dates_may_be_written_another_way(cfg, dates):  # noqa: F811
    assert look(RESUME.replace("Jun 2023 - Present", dates), cfg) == []


@pytest.mark.parametrize("line", [
    "CIS Rules Tool | Python", "Policy-Checker | Python", "Policy-Checker: Rules & Audit Tool | Python", "Policy-Checker |"])
def test_the_approved_names_match_the_master(cfg, line):  # noqa: F811
    cfg["project_display_names"] = {"Policy-Checker: Rules & Audit Tool": "CIS Rules Tool"}
    assert look(f"{RESUME}\n{line}\n- Wrote 9 audit rules in Python and tested each one.", cfg, LONG) == []


def test_the_approved_labels_match_the_master(cfg):  # noqa: F811
    text = f"{RESUME}\nTeam Policy Project | Graduate Project\n- Compared 3 frameworks for a course on policy writing."
    cfg["project_labels"] = {}
    assert "Graduate Project" in " ".join(look(text, cfg, TEAM))
    cfg["project_labels"] = {"Team Policy Project: A Long Subtitle": "Graduate Project"}
    assert look(text, cfg, TEAM) == []
    assert look(text.replace("Graduate Project", "Graduate Academic Project"), cfg, TEAM) == []


def test_a_bullet_under_the_other_job_at_the_same_employer_is_said(cfg):  # noqa: F811
    master = copy.deepcopy(MASTER)
    master["experience"][1]["company"] = "Example Networks"
    text = RESUME.replace("Kept network diagrams current for 12 office sites.", "Tuned SQL queries behind 6 internal reports.")
    rows = [r for r in pr.check(pr.read(text), master, cfg) if r["status"] == "look"]
    assert len(rows) == 1 and "Automation Technician" in rows[0]["problems"][0]


def test_a_summary_may_only_say_what_the_master_has(cfg):  # noqa: F811
    assert look(f"SUMMARY\nAnalyst who scanned 90 servers with Nessus.\n{RESUME}", cfg) == []
    assert "12000" in " ".join(look(f"SUMMARY\nAnalyst who scanned 12000 servers with Nessus.\n{RESUME}", cfg))


def test_it_is_scored_with_the_unverified_status_above(scored):
    browser, _, db = scored
    at = make(browser, posting=POSTING, resume=RESUME.replace("90 servers", "900 servers").replace("DNS", "Kubernetes"))
    said = sound(browser.get(at).text)
    at_status = said.index("Unverified, 1 line to check 1 skill added without proof")
    assert at_status < said.index("Job match") < said.index("Resume quality") and "900" in said
    assert entry(db)["data"]["score"]["layer_b"]["score"] > 0
    listed = words(browser.get("/").text)
    assert "Unverified, 1 line to check 1 skill added without proof" in listed


@pytest.mark.parametrize("run,n,lines,said", [
    ("verified", 0, 0, "Verified"), ("verified", 1, 0, "Verified, 1 skill added without proof"), ("unverified", 0, 0, "Unverified"),
    ("unverified", 2, 1, "Unverified, 1 line to check, 2 skills added without proof"), ("unverified", 0, 3, "Unverified, 3 lines to check")])
def test_the_status_in_words(run, n, lines, said):
    assert status(run, n, lines) == said


def test_checking_again_says_when_the_scores_are_older(scored):
    browser, _, db = scored
    at = make(browser, posting=POSTING)
    assert "checked again after" not in words(browser.get(at).text)
    browser.post(at + "/check")
    assert "checked again after" in words(browser.get(at).text)
    done(browser, browser.post(at + "/score", follow_redirects=False).headers["location"])
    assert "checked again after" not in words(browser.get(at).text)


# ------------------------------------------------------------------ the letter check

def check_of(text, cfg):  # noqa: F811
    return {c["name"]: c for c in letter_check(text.split("\n\n"), "Example Harbor Services", "Analyst", cfg)}


@pytest.mark.parametrize("n,ok", [(274, False), (275, True), (375, True), (376, False)])
def test_the_word_count(cfg, n, ok):  # noqa: F811
    c = check_of("word " * n, cfg)["Words"]
    assert c["ok"] is ok and str(n) in c["said"]


@pytest.mark.parametrize("n,ok", [(3, False), (4, True), (5, True), (6, False)])
def test_the_paragraph_count(cfg, n, ok):  # noqa: F811
    assert check_of("\n\n".join(["some words here"] * n), cfg)["Paragraphs"]["ok"] is ok


@pytest.mark.parametrize("name,text", [("Dashes", "One \u2014 two"), ("Dashes", "One \u2013 two"), ("Exclamation marks", "Great!")])
def test_the_other_checks(cfg, name, text):  # noqa: F811
    assert not check_of(text, cfg)[name]["ok"] and check_of("Plain words.", cfg)[name]["ok"]


def test_every_banned_phrase_of_the_rules_is_found(cfg):  # noqa: F811
    rules = (ROOT / "docs" / "cover_letter_rules.md").read_text(encoding="utf-8")
    line = next(x for x in rules.splitlines() if x.startswith('- "I am writing to"'))
    phrases = [p for q in re.findall(r'"([^"]+)"', line) for p in ([q.replace("excited/thrilled", w) for w in ("excited", "thrilled")] if "/" in q else [q])]
    assert len(phrases) >= 20
    for p in phrases:
        assert in_letter(f"Here {p} stands: so.", banned=True), p


def test_the_letter_check_only_warns(scored):
    browser, ai, db = scored
    letter = "I am passionate \u2014 truly!\n\nTwo."
    said = sound(browser.get(make(browser, letter=letter)).text)
    for part in ("Letter check", "the aim is 275 to 375", "the aim is 4 or 5", "1 em or en dash", "1 exclamation mark", "passionate"):
        assert part in said, part
    assert len(entry(db)["files"]) == 4 and entry(db)["form"]["letter"] == letter and ai.calls == []


# ------------------------------------------------------------------ History

def test_history_has_the_label_and_the_scores(scored):
    browser, _, db = scored
    make(browser, posting=POSTING)
    s = entry(db)["data"]["score"]
    text = browser.get("/?show=files").text
    said = words(text)
    assert re.search(r'<td role="cell" class="margin">Just want file</td>', text) and "Verified" in said
    assert f"{s['layer_b']['score']:g}" in said and "old scoring" not in said
    assert s["layer_b"]["verdict"] in said and "not source-checked" not in said and "Just want file</td>" not in browser.get("/?show=runs").text


def test_an_older_entry_stays_as_it_was(scored):
    browser, _, db = scored
    at = make(browser)
    m, h = entry(db), History(db)
    old = {k: v for k, v in m["data"].items() if k in ("resume", "letter")}
    old["resume"].pop("look", None)
    with h.con:
        h.con.execute("UPDATE made SET data=?, form=?, checked=''", (json.dumps(old), json.dumps({k: v for k, v in m["form"].items() if k != "posting"})))
    h.close()
    said = sound(browser.get(at).text)
    assert pr.MARK in said and "Not scored" not in said and pr.MARK in words(browser.get("/").text)
    browser.post(at + "/check")
    said = sound(browser.get(at).text)
    assert "Checked against your master" in said and pr.MARK in said


def test_a_key_in_the_posting_is_refused(scored):
    browser, ai, db = scored
    key = "sk-" + "a1B2" * 12
    r = browser.post("/paste/files", data={"company": "X", "role": "Y", "resume": RESUME, "posting": f"{POSTING} {key}"})
    assert r.status_code == 400 and key not in r.text and "looks like a key" in r.text and RESUME in html.unescape(r.text)
    assert ai.calls == [] and key.encode() not in db.read_bytes()


# ------------------------------------------------------------------ scores by the older rules

OLD = {"truth_gate": {"passed": True, "look": 0}, "layer_a": {"score": 96, "band": "Exceptional", "categories": [], "lost_points": []},
       "layer_b": {"score": 81.5, "verdict": "Strong match", "ceiling": 81.5, "parts": [], "terms": [], "hard_requirements": []},
       "layer_c": {"overall": "pass", "checks": []}}


def with_old_score(db):
    m, h = entry(db), History(db)
    with h.con:
        h.con.execute("UPDATE made SET data=? WHERE id=?", (json.dumps({**m["data"], "score": OLD}), m["id"]))
    h.close()


def test_an_old_score_is_named_and_kept_below_the_new_one(scored):
    browser, _, db = scored
    at = make(browser, posting=POSTING)
    with_old_score(db)
    said = words(browser.get(at).text)
    assert "Resume quality old scoring" in said and "Job match old scoring" in said and "81.5" in said
    assert "96 old scoring" in words(browser.get("/").text)
    done(browser, browser.post(at + "/score", follow_redirects=False).headers["location"])
    data, said = entry(db)["data"], words(browser.get(at).text)
    assert data["old_score"] == OLD and data["score"]["layer_b"]["version"] == 2
    assert said.index("Matches ") < said.index("The earlier scores, by the old scoring") < said.index("81.5")
    assert "old scoring" not in words(browser.get("/").text)
    done(browser, browser.post(at + "/score", follow_redirects=False).headers["location"])
    assert entry(db)["data"]["old_score"] == OLD                                # a second new score does not replace it


def test_an_old_score_stays_when_scoring_again_does_not_work(scored):
    browser, ai, db = scored
    at = make(browser, posting=POSTING + " One more line.")
    with_old_score(db)
    import unittest.mock as mock
    with mock.patch.object(alone, "read_posting", side_effect=ValueError("down")):
        done(browser, browser.post(at + "/score", follow_redirects=False).headers["location"])
    data = entry(db)["data"]
    assert data["score"] == OLD and "old_score" not in data
