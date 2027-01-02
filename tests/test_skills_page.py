"""The Skills page: what proves each skill, with the same matching as the scores. Made-up data only."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from test_master_page import place, web, words  # noqa: F401

from resume_forge import evidence as ev
from resume_forge.cli import load_config
from resume_forge.convert import skill_atoms
from resume_forge.jdmatch import JDMatcher
from resume_forge.scoring.match import evidence_from_master, term_evidence

CFG = {"providers": {}}


def one(master, name, cfg=CFG):
    return next(r for r in ev.skills(master, cfg) if r.name == name)


def put(change):
    m = json.loads(Path("master.json").read_text(encoding="utf-8"))
    change(m)
    Path("master.json").write_text(json.dumps(m), encoding="utf-8")


# ------------------------------------------------------------------ the evidence

def test_the_texts_are_the_ones_the_score_reads(sample_master):
    """In the same order, so that equal evidence is picked alike; only the skills section itself is left out."""
    m = copy.deepcopy(sample_master)
    m["other_sections"] = [{"heading": "Relevant Coursework", "lines": ["Network Defense"]}, {"heading": "Languages", "lines": ["Splunk"]}]
    assert [(k, t) for k, t, _ in ev.texts(m)] == [(k, t) for k, t, _ in evidence_from_master(m) if k != "skills"]


def test_the_strongest_evidence_is_the_one_the_score_uses(sample_master):
    matcher, all_of_it = JDMatcher(), evidence_from_master(sample_master)
    rows = ev.skills(sample_master, CFG)
    assert [r.name for r in rows] == [i for s in sample_master["skills"] for i in s["items"]]
    for r in rows:
        want = max((term_evidence(n, all_of_it, matcher) for n in skill_atoms(r.name)), key=lambda e: e.earned)
        assert r.kind == want.kind, r.name
        assert r.kind == "skills" or want.text in [p.text for p in r.proofs if p.worth == r.best.worth], r.name
    assert {r.kind for r in rows} > {"job", "skills"}


def test_every_text_that_proves_it_is_there_strongest_first(sample_master):
    m = copy.deepcopy(sample_master)
    m["projects"][0]["bullets"][0]["text"] = "Built dashboards in Splunk for a small team."
    m["experience"][1]["bullets"][0]["text"] = "Searched Splunk for failed logins."
    m["certifications"].append("Splunk Core Certified User | Splunk - Issued Jan 2026")
    got = one(m, "Splunk").proofs
    texts = [t for _, t, _ in evidence_from_master(m)[:-1] if "splunk" in t.lower()]
    assert {p.text for p in got} == {t for t in texts if t != "Splunk"}
    assert [p.worth for p in got] == sorted((p.worth for p in got), reverse=True)
    assert got[0].where == f'{m["experience"][0]["title"]}, {m["experience"][0]["company"]}'
    assert next(p for p in got if p.kind == "cert").where == "Certifications"
    assert next(p for p in got if p.text.startswith("Built dashboards")).where == m["projects"][0]["name"].split(" | ")[0]
    titles = [w for _, t, w in ev.texts(m) if t.startswith(m["projects"][0]["name"])]
    assert titles == ["Project title"]


def lab(sample_master, title, bullets):
    m = copy.deepcopy(sample_master)
    m["skills"] = [{"id": "x", "label": "Tools", "items": ["Endpoint Security"]}]
    m["experience"], m["certifications"], m["education"] = [], [], []
    m["projects"] = [{**m["projects"][0], "name": title, "context": "", "bullets": [{"id": f"b{n}", "text": x} for n, x in enumerate(bullets)]}]
    return one(m, "Endpoint Security")


def test_a_bullet_comes_before_a_project_title(sample_master):
    done = "Wrote endpoint security rules."
    r = lab(sample_master, "Home Lab | Endpoint Security, Splunk", ["Set up a small network.", done, "Tested endpoint security again."])
    assert [p.where for p in r.proofs] == ["Home Lab", "Home Lab", "Project title"] and r.best.text == done
    only = lab(sample_master, "Home Lab | Endpoint Security, Splunk", ["Set up a small network."])
    assert only.best.where == "Project title"                   # nothing better to show
    shared = lab(sample_master, "Home Lab | Endpoint Security, Splunk", ["Kept 50+ endpoints up to date."])
    assert [p.where for p in shared.proofs] == ["Project title"]        # one shared word proves nothing


def test_a_part_in_brackets_and_an_alias_prove_the_skill_and_weights_come_from_the_config(sample_master):
    m = copy.deepcopy(sample_master)
    m["skills"] = [{"id": "x", "label": "Cloud", "items": ["Example Suite (Zeek, Suricata)"]}]
    m["experience"][0]["bullets"][0]["text"] = "Tuned Suricata rules."
    m["projects"][0]["bullets"][0]["text"] = "Read Zeek logs."
    assert one(m, "Example Suite (Zeek, Suricata)").best.text == "Tuned Suricata rules."
    cfg = {**CFG, "match": {"proof": {"job": 0.4, "lab": 1.0, "project": 1.0}}}
    assert one(m, "Example Suite (Zeek, Suricata)", cfg).best.text == "Read Zeek logs."


# ------------------------------------------------------------------ the page

def names(page):
    return re.findall(r"<h3>([^<]+)</h3>", page.text)


def test_the_page_lists_every_skill_with_its_proof_and_changes_nothing(web, place, sample_master):  # noqa: F811
    before = {p: p.read_bytes() for p in place.rglob("*") if p.is_file()}
    page = web.get("/skills")
    rows, text = ev.skills(sample_master, load_config("config.yaml")), words(page.text)
    assert page.status_code == 200 and len(names(page)) == len(rows)
    assert re.search(r'<a href="/skills" aria-current="page"', page.text)
    assert f"{len(rows)} skills in your master" in text and f"{sum(r.kind == 'skills' for r in rows)} are on the skills line only" in text
    for r in rows:
        assert all(p.text in text for p in r.proofs), r.name
    assert "No bullet, project, certification or course names it." in text
    assert before == {p: p.read_bytes() for p in place.rglob("*") if p.is_file()}
    assert web.post("/skills").status_code == 405


def test_search_and_filters_work_together(web, sample_master):  # noqa: F811
    rows = ev.skills(sample_master, load_config("config.yaml"))
    assert names(web.get("/skills?skill=%20SPLUNK")) == ["Splunk"]
    only = web.get("/skills?evidence=skills")
    assert len(names(only)) == sum(r.kind == "skills" for r in rows) and "Clear filters" in only.text
    cat = sample_master["skills"][0]
    got = web.get(f"/skills?category={cat['id']}&evidence=job")
    assert len(names(got)) == sum(r.kind == "job" and r.category == cat["id"] for r in rows)
    assert f'<option value="{cat["id"]}" selected' in got.text and '<option value="job" selected' in got.text
    none = web.get("/skills", params={"skill": "<b>zz"})
    assert names(none) == [] and "0 skills found" in words(none.text) and "<b>zz" not in none.text
    assert len(names(web.get("/skills?evidence=nonsense&category=nonsense"))) == len(rows)      # a made-up filter is no filter


def test_a_bullet_that_shares_one_word_is_not_shown_as_proof(web, place):  # noqa: F811
    def change(m):
        m["skills"] = [{"id": "x", "label": "Security", "items": ["Endpoint Security"]}]
        m["experience"][0]["bullets"][0]["text"] = "Kept 50+ endpoints up to date."
    put(change)
    text = words(web.get("/skills").text)
    assert "Kept 50+ endpoints" not in text and "Weak" not in text


def test_without_a_usable_master_the_page_says_what_to_do(web, place):  # noqa: F811
    put(lambda m: m.update(skills=[]))
    assert "no skills section" in words(web.get("/skills").text)
    Path("master.json").write_text("{broken", encoding="utf-8")
    broken = web.get("/skills")
    assert broken.status_code == 200 and "can't be read" in words(broken.text)
    Path("master.json").unlink()
    empty = web.get("/skills")
    assert "Upload your resume" in empty.text and 'href="/master"' in empty.text


def test_the_matching_runs_again_only_when_something_changed(web, place, monkeypatch):  # noqa: F811
    real, runs = ev.skills, []
    monkeypatch.setattr(ev, "skills", lambda *a: runs.append(1) or real(*a))
    for _ in range(3):
        web.get("/skills?skill=splunk")
    assert len(runs) == 1
    put(lambda m: m["skills"][0]["items"].append("Splunk Phantom"))
    assert "Splunk Phantom" in names(web.get("/skills?skill=splunk")) and len(runs) == 2


def test_an_edit_shows_at_once_and_text_is_escaped(web, place):  # noqa: F811
    web.get("/skills")
    put(lambda m: m["experience"][0]["bullets"][0].update(text="Used Splunk <script>alert(1)</script>."))
    page = web.get("/skills?skill=splunk")
    assert "&lt;script&gt;alert(1)" in page.text and "<script>alert" not in page.text
