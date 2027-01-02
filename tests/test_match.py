"""Layer B: job match (v2 plan 5.3). Fictional data only."""
from __future__ import annotations

import re
import json
import subprocess
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEC = date(2026, 12, 20)

JOBS = [{"id": "exp1", "title": "Network Analyst", "dates": "Jan 2023 - Oct 2023"},
        {"id": "exp2", "title": "Web Developer", "dates": "Nov 2021 - Jan 2023"},
        {"id": "exp3", "title": "Help Desk Intern", "dates": "Dec 2020 - Oct 2021"}]


# ------------------------------------------------------------------ years

def test_years_overlap_once_internship_at_half():
    from resume_forge.scoring.match import experience_years
    years, _ = experience_years(JOBS, DEC)
    assert years == pytest.approx((24 + 11 * 0.5) / 12, abs=0.01)        # Mar 2024 counted once


def test_present_means_today():
    from resume_forge.scoring.match import experience_years
    years, _ = experience_years([{"id": "e", "title": "Analyst", "dates": "Jun 2026 - Present"}], DEC)
    assert years == pytest.approx(7 / 12, abs=0.01)


def test_intern_months_inside_a_job_count_once_at_full():
    from resume_forge.scoring.match import experience_years
    jobs = [{"id": "a", "title": "Analyst", "dates": "Jan 2024 - Dec 2024"},
            {"id": "b", "title": "Security Intern", "dates": "Jun 2024 - Mar 2025"}]
    years, _ = experience_years(jobs, DEC)
    assert years == pytest.approx((12 + 3 * 0.5) / 12, abs=0.01)


def test_profile_overrides_how_much_a_role_counts():
    from resume_forge.scoring.match import experience_years
    years, detail = experience_years(JOBS, DEC, {"exp3": 1.0, "exp2": 0})
    assert years == pytest.approx((10 + 11) / 12, abs=0.01)
    assert any("exp2" in d and "not counted" in d for d in detail)


# ------------------------------------------------------------------ degree

EDU = ["Master of Science (MS) in Information Security\tGPA: 3.50 | Dec 2026",
       "Example University\tAustin, Texas",
       "Bachelor of Science (BS) in Software Engineering\tMay 2023",
       "Example Tech University\tAustin, Texas"]


def test_degree_ending_this_month_is_completed():
    from resume_forge.scoring.match import degree_credit
    credit, label = degree_credit(EDU[:1], "master", "", DEC)
    assert credit == 1.0 and "completed" in label


def test_degree_within_6_months_meets_but_is_in_progress():
    from resume_forge.scoring.match import degree_credit
    credit, label = degree_credit(EDU[:1], "master", "", date(2026, 7, 1))
    assert credit == 1.0 and "in progress" in label


def test_degree_later_than_6_months_earns_half():
    from resume_forge.scoring.match import degree_credit
    credit, label = degree_credit(EDU[:1], "master", "", date(2026, 5, 31))
    assert credit == 0.5 and "in progress" in label


def test_degree_levels_and_equivalent_experience():
    from resume_forge.scoring.match import degree_credit
    assert degree_credit(EDU, "bachelor", "", DEC)[0] == 1.0
    assert degree_credit(EDU[2:], "master", "", DEC)[0] == 0.5
    assert degree_credit(EDU[2:], "master", "Master's degree or equivalent practical experience.", DEC)[0] == 1.0
    assert degree_credit(EDU, "not stated", "", DEC)[0] is None
    assert degree_credit(EDU, None, "", DEC)[0] is None


# ------------------------------------------------------------------ evidence

def plan_with(job_bullets=(), projects=(), skills=(), certs=(), education=()):
    return {"experience": [{"id": "exp1", "title": "Analyst", "dates": "Jan 2024 - Dec 2024",
                            "bullets": [{"id": f"exp1_b{i}", "text": t} for i, t in enumerate(job_bullets, 1)]}],
            "projects": [dict(p, selected=True) for p in projects],
            "skills": [{"id": "sk1", "label": "Tools", "items": list(skills)}],
            "certifications": list(certs), "education": list(education), "other_sections": []}


def proj(kind, text, name="Project"):
    return {"id": "p1", "name": name, "context": "", "kind": kind, "bullets": [{"id": "p1_b1", "text": text}]}


@pytest.mark.parametrize("plan,want", [
    (plan_with(job_bullets=["Tuned Splunk searches for the SOC team."], skills=["Splunk"]), 1.0),
    (plan_with(projects=[proj("project (not paid work)", "Built a Splunk dashboard for login data.")]), 0.8),
    (plan_with(projects=[proj("home lab project", "Fed lab logs into Splunk.", "Detection Home Lab")]), 0.7),
    (plan_with(certs=["Splunk Core Certified User | Splunk - Issued Jan 2026"]), 0.7),
    (plan_with(projects=[proj("academic project", "Compared Splunk and Elastic for a course paper.")]), 0.5),
    (plan_with(skills=["Splunk"]), 0.3),
    (plan_with(skills=["Wireshark"]), 0.0),
])
def test_evidence_weights(plan, want):
    from resume_forge.scoring.match import evidence_from_plan, term_evidence
    from resume_forge.jdmatch import JDMatcher
    got = term_evidence("Splunk", evidence_from_plan(plan), JDMatcher())
    assert got.earned == pytest.approx(want)


REQS = {"required_skills": ["Splunk", "Wireshark"], "preferred_skills": [], "years_required": None,
        "degree": "not stated", "clearance": None, "citizenship_required": False, "work_setup": None}


def master_from(plan):
    m = json.loads(json.dumps({k: v for k, v in plan.items()}))
    m["header"], m["summary"] = ["Alex Rivera"], []
    m["projects"] = [{k: v for k, v in p.items() if k != "selected"} for p in m["projects"]]
    return m


def test_parts_the_jd_does_not_mention_are_left_out():
    from resume_forge.scoring.match import score_match
    p = plan_with(job_bullets=["Tuned Splunk searches for the SOC team."])
    r = score_match(p, master_from(p), dict(REQS, required_skills=["Splunk", "Wireshark", "Nessus", "Kafka"]), "", today=DEC)
    assert [x.key for x in r.parts] == ["required"]
    assert r.score == 25.0                         # 1 of 4


def test_years_and_degree_are_no_parts_of_the_number():
    from resume_forge.scoring.match import score_match
    p = plan_with(job_bullets=["Tuned Splunk searches for the SOC team."], skills=["Wireshark"],
                  education=EDU[2:3])
    reqs = dict(REQS, preferred_skills=["Python"], years_required=2, degree="bachelor")
    r = score_match(p, master_from(p), reqs, "", today=DEC)
    assert {x.key: (x.earned, x.max) for x in r.parts} == {"required": (52.0, 80), "preferred": (0.0, 20)}
    assert r.score == 52.0 and r.verdict == "Stretch"
    assert [(f.name, f.status) for f in r.flags][:2] == [("Years of experience", "check"), ("Degree", "pass")]


# ------------------------------------------------------------------ hard flags

AUTH = "This role needs authorization to work in the United States."


def flags_for(jd, profile, reqs=None):
    from resume_forge.scoring.match import hard_flags, scan_hard_requirements
    from resume_forge.scoring.profile import Profile
    return {f.name: f for f in hard_flags(scan_hard_requirements(jd, reqs or REQS), Profile(**profile))}


def test_work_authorization():
    assert flags_for(AUTH, {"work_countries": ["United States"]})["Work authorization"].status == "pass"
    assert flags_for(AUTH, {"work_countries": ["USA"]})["Work authorization"].status == "pass"
    assert flags_for(AUTH, {"work_countries": ["Canada"]})["Work authorization"].status == "fail"
    assert flags_for(AUTH, {})["Work authorization"].status == "check"
    jd = "We are unable to sponsor visas for this position."
    assert flags_for(jd, {"needs_sponsorship": True})["Work authorization"].status == "fail"
    assert flags_for(jd, {"needs_sponsorship": False})["Work authorization"].status == "pass"


def test_clearance():
    reqs = dict(REQS, clearance="Secret")
    jd = "An active Secret clearance is required."
    assert flags_for(jd, {"clearance": "Top Secret"}, reqs)["Clearance"].status == "pass"
    assert flags_for(jd, {"clearance": "none"}, reqs)["Clearance"].status == "fail"
    assert flags_for(jd, {}, reqs)["Clearance"].status == "check"


def test_citizenship():
    reqs = dict(REQS, citizenship_required=True)
    jd = "Must be a U.S. citizen."
    assert flags_for(jd, {"citizenship": ["United States"]}, reqs)["Citizenship"].status == "pass"
    assert flags_for(jd, {"citizenship": ["India"]}, reqs)["Citizenship"].status == "fail"
    assert flags_for(jd, {}, reqs)["Citizenship"].status == "check"


def test_work_setup():
    reqs = dict(REQS, work_setup="hybrid")
    assert flags_for("Hybrid role.", {"work_setup": ["onsite", "hybrid"]}, reqs)["Work setup"].status == "pass"
    assert flags_for("Hybrid role.", {"work_setup": ["remote"]}, reqs)["Work setup"].status == "fail"
    assert flags_for("Hybrid role.", {}, reqs)["Work setup"].status == "check"


def test_location_onsite_or_hybrid():
    reqs = dict(REQS, work_setup="hybrid")
    jd = "Location: Austin, TX\nHybrid, 3 days in the office."
    assert flags_for(jd, {"locations": ["Texas"]}, reqs)["Location"].status == "pass"
    assert flags_for(jd, {"locations": ["Austin, TX"]}, reqs)["Location"].status == "pass"
    assert flags_for(jd, {"locations": ["Virginia"], "willing_to_relocate": False}, reqs)["Location"].status == "fail"
    assert flags_for(jd, {"locations": ["Virginia"], "willing_to_relocate": True}, reqs)["Location"].status == "pass"
    assert flags_for(jd, {}, reqs)["Location"].status == "check"


def test_no_location_in_the_jd_is_no_check():
    reqs = dict(REQS, work_setup="hybrid")
    f = flags_for("Hybrid. You work onsite for at least 4 days a week.", {"locations": ["VA"]}, reqs)
    assert "Location" not in f and "Work setup" in f


def test_remote_passes_unless_limited_to_areas():
    reqs = dict(REQS, work_setup="remote")
    assert flags_for("Fully remote role.", {"locations": ["Texas"]}, reqs)["Location"].status == "pass"
    jd = "This is a remote role; you must reside in Virginia, Maryland or DC."
    assert flags_for(jd, {"locations": ["Roanoke, VA"]}, reqs)["Location"].status == "pass"
    assert flags_for(jd, {"locations": ["Texas"]}, reqs)["Location"].status == "fail"
    assert flags_for(jd, {}, reqs)["Location"].status == "check"


def test_work_setup_any_always_passes():
    for setup in ("onsite", "hybrid", "remote"):
        f = flags_for(f"{setup} role.", {"work_setup": ["any"]}, dict(REQS, work_setup=setup))
        assert f["Work setup"].status == "pass", setup


def test_willing_to_relocate_always_passes_location():
    p = {"willing_to_relocate": True}
    assert flags_for("Location: Austin, TX", p, dict(REQS, work_setup="onsite"))["Location"].status == "pass"
    jd = "This is a remote role; you must reside in Virginia, Maryland or DC."
    assert flags_for(jd, p, dict(REQS, work_setup="remote"))["Location"].status == "pass"


def test_blank_answers_load_and_give_check_only_when_the_jd_asks(tmp_path):
    from resume_forge.scoring.match import hard_flags, scan_hard_requirements
    from resume_forge.scoring.profile import load_profile
    path = tmp_path / "profile.yaml"
    path.write_text("work_countries:\nneeds_sponsorship:\ncitizenship:\nclearance:\nwork_setup: any\n"
                    "locations:\nwilling_to_relocate: true\nexperience_share:\n", encoding="utf-8")
    p = load_profile(path)
    assert p.work_setup == ["any"] and p.willing_to_relocate is True
    assert p.work_countries == [] and p.needs_sponsorship is None and p.clearance is None
    asks = dict(REQS, clearance="Secret", work_setup="hybrid")
    flags = hard_flags(scan_hard_requirements(AUTH + " Active Secret clearance required.", asks), p)
    status = {f.name: f.status for f in flags}
    assert status == {"Work authorization": "check", "Clearance": "check", "Work setup": "pass"}
    quiet = hard_flags(scan_hard_requirements("A great team.", REQS), p)
    assert quiet == []


def test_requirements_the_jd_does_not_state_are_not_shown():
    f = flags_for("A great team.", {"clearance": "Secret"})
    assert "Clearance" not in f and "Citizenship" not in f and "Work authorization" not in f


def test_verdict_levels():
    from resume_forge.scoring.match import TOO_FEW, verdict
    assert [verdict(s) for s in (100, 75, 74.9, 55, 54.9, 35, 34.9, 0, None)] == \
        ["Strong match", "Strong match", "Good match", "Good match", "Stretch", "Stretch", "Long shot", "Long shot", TOO_FEW]


# ------------------------------------------------------------------ ceiling

def test_ceiling_uses_the_whole_master_and_lists_what_was_left_out():
    from resume_forge.scoring.match import score_match
    p = plan_with(job_bullets=["Tuned Splunk searches for the SOC team."], skills=["Splunk"])
    m = master_from(p)
    m["projects"] = [proj("project (not paid work)", "Captured traffic with Wireshark to find a DNS issue.")]
    r = score_match(p, m, dict(REQS, required_skills=["Splunk", "Wireshark", "Kafka"]), "", today=DEC)
    assert r.score == 33.3 and r.ceiling == pytest.approx(60.0)
    assert any("Wireshark" in g for g in r.ceiling_gains)
    assert r.ceiling >= r.score


# ------------------------------------------------------------------ profile

def test_profile_example_loads_with_every_answer_blank():
    from resume_forge.scoring.profile import Profile, load_profile
    p = load_profile(ROOT / "profile.example.yaml")
    assert p == Profile()


def test_missing_profile_means_every_flag_is_check(tmp_path):
    from resume_forge.scoring.profile import Profile, load_profile
    assert load_profile(tmp_path / "nope.yaml") == Profile()


def test_profile_yaml_is_git_ignored():
    out = subprocess.run(["git", "check-ignore", "profile.yaml"], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, "profile.yaml must be git-ignored"


def test_profile_is_never_read_by_ai_code():
    for f in (ROOT / "resume_forge").rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if f.name != "app.py":                                      # the Settings page shows it, nothing else may
            assert "profile_form" not in text or f.name == "settings.py", f.name
            assert not re.search(r"from \.+settings import|import settings", text), f.name
        # Layer B, Settings, and the sentence code adds to a cover letter after the AI has answered
        if f.parent.name == "scoring" or f.name in ("cli.py", "pipeline.py", "settings.py", "logistics.py"):
            continue
        assert "load_profile" not in text and "read_profile" not in text and "profile.yaml" not in text, f.name


# ------------------------------------------------------------------ report and command

def test_report_lines_and_json():
    from resume_forge.scoring.gate import GateResult
    from resume_forge.scoring.match import score_match
    from resume_forge.scoring.scorecard import Scorecard
    p = plan_with(job_bullets=["Tuned Splunk searches for the SOC team."])
    card = Scorecard(GateResult(True, [], 1, 0, 0), match=score_match(p, master_from(p), dict(REQS, required_skills=["Splunk", "Wireshark", "Kafka"]), AUTH, today=DEC))
    text = "\n".join(card.lines())
    assert "Layer B: job match" in text and "best match possible with your master" in text.lower()
    assert "CHECK Work authorization" in text
    assert card.to_dict()["layer_b"]["verdict"] == "Long shot"         # 33.3; a check does not change it


def test_score_master_with_jd_prints_the_ceiling(tmp_path, capsys, monkeypatch):
    from resume_forge import cli
    from resume_forge.jdclean import clean_jd
    from resume_forge.jdextract import JobInfo
    p = plan_with(job_bullets=["Tuned Splunk searches for the SOC team."])
    mpath = tmp_path / "master.json"
    mpath.write_text(json.dumps(master_from(p)), encoding="utf-8")
    jd = tmp_path / "jd.txt"
    jd.write_text("We need Splunk and Wireshark skills for this analyst role. " * 3, encoding="utf-8")
    monkeypatch.setattr("resume_forge.jdextract.prepare_job",
                        lambda raw, master, cfg, client, logs, stamp: JobInfo(clean_jd(raw), dict(REQS, required_skills=["Splunk", "Wireshark", "Kafka"])))
    cfg = tmp_path / "config.yaml"
    cfg.write_text((ROOT / "config.example.yaml").read_text(encoding="utf-8")
                   + f"\noutput_dir: {(tmp_path / 'out').as_posix()}\nprofile_file: {(tmp_path / 'p.yaml').as_posix()}\n",
                   encoding="utf-8")
    code = cli.main(["--config", str(cfg), "score", "--master", "--master-json", str(mpath), "--jd", str(jd)])
    out = capsys.readouterr().out
    assert code == 0
    assert "Best match possible with your master: 33.3" in out and "Wireshark" in out
