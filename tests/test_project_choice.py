"""Project choice by proof, and distributions as evidence for Linux.

1. Optional projects (after the required and preferred ones) are ranked first when their
   title or shown bullets prove a JD-required skill that no shown experience bullet proves;
   the AI's rank decides among them and among the rest.
2. A Linux distribution (Ubuntu, Kali) named in a text is evidence for Linux, one way only.

Made-up data, including a whole run with saved fake AI answers (tests/golden/soc_posting_run.json).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from resume_forge.jdmatch import JDMatcher
from resume_forge.selection import make_selection

MASTER = {
    "header": ["Alex Doe", "Springfield | alex@example.com"],
    "experience": [{"id": "exp1", "title": "Analyst", "bullets": [
        {"id": "exp1_b1", "text": "Monitored alerts in Splunk and triaged phishing reports for 40 users."}]}],
    "projects": [
        {"id": "proj1", "name": "Detection Lab", "bullets": [{"id": "proj1_b1", "text": "Built a Wazuh lab."}]},
        {"id": "proj2", "name": "Subnet Calculator | Python",
         "bullets": [{"id": "proj2_b1", "text": "Wrote a Python subnet calculator for class exercises."}]},
        {"id": "proj3", "name": "Phishing Triage Notes",
         "bullets": [{"id": "proj3_b1", "text": "Documented phishing triage steps in Splunk."}]},
        {"id": "proj4", "name": "Hardening Checker",
         "bullets": [{"id": "proj4_b1", "text": "Checked Terraform plans against AWS guidance."}]},
    ],
    "skills": [{"id": "sk1", "label": "Tools", "items": ["Splunk", "Python", "Terraform", "AWS"]}],
    "certifications": [], "education": [], "other_sections": [],
}
REQS = {"role_title": "Analyst", "company": "", "required_skills": ["Splunk", "phishing", "Terraform"],
        "preferred_skills": [], "duties": []}
RANKS = {"proj1": 1, "proj2": 2, "proj3": 3, "proj4": 4}


def _plan(ranks=RANKS, reqs=REQS, total=2):
    from resume_forge.tailor import AIResult, build_plan
    sel = make_selection(MASTER, {"projects": {"total": total, "min_total": 1}})
    ai = AIResult(summary=[], skills=[], bullets={}, meta={}, project_ranks=dict(ranks),
                  job=SimpleNamespace(text="", requirements=reqs), jd_match=JDMatcher())
    return build_plan(MASTER, ai, "off", "", sel)


def _shown(plan):
    return [p["id"] for p in plan["projects"] if p["selected"]]


def test_project_proving_an_unproven_required_skill_goes_first():
    plan = _plan()
    # Splunk and phishing are proven by the job bullet; only proj4 proves Terraform.
    assert _shown(plan) == ["proj1", "proj4"]
    p4 = next(p for p in plan["projects"] if p["id"] == "proj4")
    assert p4["proves_gaps"] == ["Terraform"]


def test_skills_a_job_bullet_proves_do_not_count():
    plan = _plan(reqs=dict(REQS, required_skills=["Splunk", "phishing"]))
    assert _shown(plan) == ["proj1", "proj2"]            # AI rank only
    assert all(not p["proves_gaps"] for p in plan["projects"])


def test_ai_rank_orders_projects_that_prove_gaps():
    plan = _plan(reqs=dict(REQS, required_skills=["Terraform", "Python"]), total=3)
    assert _shown(plan) == ["proj1", "proj2", "proj4"]


def test_rank_last_still_comes_last():
    from resume_forge.tailor import AIResult, build_plan
    sel = make_selection(MASTER, {"projects": {"total": 2, "min_total": 1, "rank_last": ["Hardening Checker"]}})
    ai = AIResult(summary=[], skills=[], bullets={}, meta={}, project_ranks=dict(RANKS),
                  job=SimpleNamespace(text="", requirements=REQS), jd_match=JDMatcher())
    plan = build_plan(MASTER, ai, "off", "", sel)
    assert "proj4" not in _shown(plan)


def test_fitter_drops_projects_that_prove_gaps_last():
    from resume_forge.fit import drop_order
    projects = [{"id": "proj2", "rank": 2, "required": False, "preferred": False, "proves_gaps": []},
                {"id": "proj4", "rank": 4, "required": False, "preferred": False, "proves_gaps": ["Terraform"]}]
    assert [p["id"] for p in drop_order(projects)] == ["proj2", "proj4"]


# ------------------------------------------------------------------ Linux evidence

@pytest.mark.parametrize("text", ["Hosted a class wiki on an Ubuntu machine at home.",
                                  "Ran Nmap from a Kali VM against the lab network."])
def test_distribution_is_evidence_for_linux(text):
    m = JDMatcher()
    assert m.score("Linux", text, short=False) == 1.0
    assert m.score("Linux", text) == 1.0


def test_linux_is_not_evidence_for_a_distribution():
    m = JDMatcher()
    assert m.score("Ubuntu", "Hardened Linux servers.", short=False) == 0.0
    assert m.score("Kali", "Linux (Debian)") == 0.0


def test_implied_names_come_from_config_too():
    m = JDMatcher.from_cfg({"jd_match": {"implies": {"Linux": ["Debian"]}}})
    assert m.score("Linux", "Patched Debian hosts.", short=False) == 1.0
    assert m.score("Linux", "Ran Kali tools.", short=False) == 1.0       # built-in names are kept


def test_layer_b_credits_the_lab_bullet_for_linux():
    from resume_forge.scoring.match import term_evidence
    ev = [("lab", "Hosted a small class wiki on Ubuntu.", False),
          ("skills", "Linux (Debian, Ubuntu)", True)]
    r = term_evidence("Linux", ev, JDMatcher())
    assert r.kind == "lab" and r.earned == 0.7


# ------------------------------------------------------------------ the sample SOC posting

def _soc_plan(tmp_path):
    from test_skills_cap import _sample_soc_inputs
    from resume_forge.tailor import build_plan, run_ai
    cfg, master, jd, client = _sample_soc_inputs()
    sel = make_selection(master, cfg)
    ai = run_ai(master, jd, cfg, client, str(tmp_path), "test", "off", sel)
    return build_plan(master, ai, "off", ai.job.text, sel), ai, cfg, master


def test_sample_soc_posting_shows_the_cis_linux_audit_tool(tmp_path):
    plan, ai, cfg, master = _soc_plan(tmp_path)
    m = ai.jd_match
    need = "server and network device hardening"
    assert need in ai.job.requirements["required_skills"]
    exp = [b["text"] for e in plan["experience"] for b in e["bullets"]]
    assert not any(m.score(need, t, False) for t in exp)
    cis = next(p for p in plan["projects"] if p["name"].startswith("Server-Baseline-Audit-Automation"))
    assert cis["selected"], [(p["id"], p["rank"], p["proves_gaps"]) for p in plan["projects"]]
    assert need in cis["proves_gaps"]
    # it is the only shown project that proves it
    others = [p for p in plan["projects"] if p["selected"] and p is not cis]
    assert not any(need in p["proves_gaps"] for p in others)


def test_sample_soc_posting_detection_home_lab_proves_linux(tmp_path):
    from resume_forge.scoring.match import evidence_from_plan, term_evidence
    plan, ai, cfg, master = _soc_plan(tmp_path)
    lab = next(p for p in plan["projects"] if p["name"].startswith("Detection Home Lab"))
    assert any("Wazuh on Ubuntu" in b["text"] for b in lab["bullets"])
    assert any(ai.jd_match.score("Linux", b["text"], False) for b in lab["bullets"])
    r = term_evidence("Linux", evidence_from_plan(plan), ai.jd_match)
    assert r.kind in ("job", "project", "lab") and r.earned >= 0.7


# ------------------------------------------------------------------ report wording

def test_project_ranked_last_by_config_is_not_shown_as_a_big_number():
    from resume_forge.report import project_lines
    from resume_forge.tailor import AIResult, build_plan
    sel = make_selection(MASTER, {"projects": {"total": 2, "min_total": 1, "rank_last": ["Hardening Checker"]}})
    ai = AIResult(summary=[], skills=[], bullets={}, meta={}, project_ranks=dict(RANKS),
                  project_reasons={"proj4": "not ranked by the AI; ranked last by code"},
                  job=SimpleNamespace(text="", requirements=REQS), jd_match=JDMatcher())
    plan = build_plan(MASTER, ai, "off", "", sel)
    lines = project_lines(plan)
    line = next(ln for ln in lines if "Hardening Checker" in ln)
    assert "ranked last by config" in line
    assert "1004" not in line and "AI rank" not in line
    assert any("Subnet Calculator, AI rank 2" in ln for ln in lines)
