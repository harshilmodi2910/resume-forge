"""The scoring rules agreed on December 27: job match is skills only, knockouts stand beside it, and every point has its
evidence. Made-up data only. The five cases at the top set the bands: change a weight only if a case misses its range."""
from __future__ import annotations

import copy
from datetime import date

import pytest

from resume_forge.scoring.match import score_match
from resume_forge.scoring.profile import Profile
from resume_forge.scoring.quality import Entry, ResumeText, score_quality

TODAY = date(2026, 12, 20)
SKILLS = ["Splunk", "phishing analysis", "Wireshark", "incident response", "Python", "Active Directory",
          "vulnerability scanning", "firewall rules", "log analysis", "Linux"]
NICE = ["Nessus", "PowerShell", "MITRE ATT&CK"]
JD = ("SOC Analyst\nLocation: Austin, TX\nYou need 1+ years of experience and a bachelor's degree.\n"
      f"Required: {', '.join(SKILLS)}.\nNice to have: {', '.join(NICE)}.\n")
REQS = {"required_skills": SKILLS, "preferred_skills": NICE, "years_required": 1, "degree": "bachelor", "clearance": None,
        "citizenship_required": False, "work_setup": "onsite"}
ME = Profile(locations=["Austin, TX"], work_setup=["any"], willing_to_relocate=True, clearance="none")
EDU = ["Bachelor of Science (BS) in Information Systems\tMay 2023", "Example Tech University\tAustin, Texas"]
STRONG = ["Searched Splunk for failed logins and led the log analysis for 12 cases.",
          "Handled incident response for 9 phishing emails and kept the phishing analysis notes.",
          "Captured traffic with Wireshark and tightened 14 firewall rules.",
          "Wrote Python scripts that clean Active Directory accounts on Linux hosts.",
          "Ran vulnerability scanning with Nessus on 40 servers and mapped the findings to MITRE ATT&CK."]
WEAK = ["Answered 30 calls a day at the front desk.", "Planned the weekly shifts of 6 people.", "Ordered office supplies and kept the budget.",
        "Trained 4 new colleagues.", "Wrote Python scripts for the monthly report."]


def plan(bullets, skills=(), projects=(), certs=(), dates="Jan 2024 - Dec 2025", title="Analyst"):
    return {"experience": [{"id": "exp1", "title": title, "dates": dates, "bullets": [{"id": f"exp1_b{n}", "text": t} for n, t in enumerate(bullets, 1)]}],
            "projects": [dict(p, selected=True) for p in projects], "skills": [{"id": "sk1", "label": "Tools", "items": list(skills)}],
            "certifications": list(certs), "education": EDU, "other_sections": []}


def project(name, *bullets, kind="project"):
    return {"id": "p1", "name": name, "context": "", "kind": kind, "bullets": [{"id": f"p1_b{n}", "text": t} for n, t in enumerate(bullets, 1)]}


def match(p, reqs=REQS, jd=JD, profile=ME, master=None):
    return score_match(p, master or p, reqs, jd, {}, profile, today=TODAY)


def only(*required, preferred=(), **more):
    return {"required_skills": list(required), "preferred_skills": list(preferred), "years_required": None, "degree": None, "clearance": None,
            "citizenship_required": False, "work_setup": None, **more}


def term(r, name):
    return next(t for t in r.terms if t.term == name)


# ------------------------------------------------------------------ the five cases that set the bands

def test_a_strong_match_is_80_or_more_with_nothing_to_check():
    r = match(plan(STRONG, skills=[*SKILLS, "Nessus"]))
    assert r.score >= 80 and r.verdict == "Strong match"
    assert [f.name for f in r.flags if f.status != "pass"] == []


def test_a_weak_match_is_under_35():
    r = match(plan(WEAK, skills=["Excel", "Linux"]))
    assert r.score < 35 and r.verdict == "Long shot"


def test_keyword_stuffing_is_30_at_most_and_repeating_it_adds_nothing():
    once = match(plan(WEAK[:4], skills=[*SKILLS, *NICE]))
    again = match(plan(WEAK[:4], skills=[*SKILLS, *NICE] * 10))
    assert once.score <= 30 and again.score == once.score and once.verdict == "Long shot"


def test_a_missing_knockout_changes_no_number_but_is_said():
    strong = match(plan(STRONG, skills=[*SKILLS, "Nessus"]))
    r = match(plan(STRONG, skills=[*SKILLS, "Nessus"]), reqs={**REQS, "clearance": "Secret"}, jd=JD + "An active Secret clearance is required.\n")
    assert r.score == strong.score and r.verdict == strong.verdict
    assert [(f.name, f.status) for f in r.flags if f.status != "pass"] == [("Clearance", "fail")]
    assert "Can't meet: Secret clearance" in r.summary and r.to_dict()["cant_meet"] == ["Clearance"]


@pytest.mark.parametrize("skills", [[], ["Splunk", "Python"]])
def test_a_posting_with_fewer_than_3_skills_gets_no_number(skills):
    r = match(plan(STRONG), reqs={**REQS, "required_skills": skills, "preferred_skills": []})
    assert r.score is None and r.verdict == "Not enough in this posting to score"
    assert {f.name for f in r.flags} >= {"Years of experience", "Degree"}


# ------------------------------------------------------------------ skills only

def test_required_counts_80_and_preferred_20():
    r = match(plan([STRONG[0]]), reqs=only("Splunk", "Kafka", preferred=["Vault", "log analysis"]))
    assert {p.key: (p.earned, p.max) for p in r.parts} == {"required": (40.0, 80), "preferred": (10.0, 20)} and r.score == 50.0


@pytest.mark.parametrize("group", ["required_skills", "preferred_skills"])
def test_one_group_alone_counts_for_100_and_the_page_can_say_so(group):
    reqs = {**only(), group: ["Splunk", "Kafka", "Vault", "log analysis"]}
    r = match(plan([STRONG[0]]), reqs=reqs)
    assert r.score == 50.0 and [p.max for p in r.parts] == [100] and "count for all 100" in " ".join(r.remarks)


def test_years_and_degree_never_change_the_number():
    p = plan(STRONG)
    assert match(p).score == match(p, reqs={**REQS, "years_required": 9, "degree": "phd"}).score


# ------------------------------------------------------------------ what one text can prove

def test_one_bullet_proves_at_most_4_requirements():
    names = ["Splunk", "Wireshark", "Nessus", "Nmap", "Burp Suite", "Metasploit"]
    r = match(plan([f"Used {', '.join(names)} each week."]), reqs=only(*names))
    assert sorted(t.earned for t in r.terms) == [0.3, 0.3, 1, 1, 1, 1]
    assert sum(t.capped for t in r.terms) == 2 and all("a bullet of its own" in t.more for t in r.terms if t.capped)


def test_the_same_bullet_twice_is_one_bullet():
    names = ["Splunk", "Wireshark", "Nessus", "Nmap", "Burp Suite", "Metasploit"]
    line = f"Used {', '.join(names)} each week."
    assert match(plan([line] * 5), reqs=only(*names)).score == match(plan([line]), reqs=only(*names)).score


def test_a_full_bullet_gives_way_to_another_one():
    """The 4 places go to the requirements with no other proof, in whatever order the posting lists them."""
    names = ["Splunk", "Wireshark", "Nessus", "Nmap", "Burp Suite"]
    lines = [f"Used {', '.join(names)} each week.", "Searched Splunk for failed logins."]
    for order in (names, names[::-1]):
        assert match(plan(lines), reqs=only(*order)).score == 100


def test_a_projects_name_alone_is_worth_half():
    r = match(plan([], projects=[project("Splunk Dashboard", "Drew charts of login data.")]), reqs=only("Splunk", "Kafka", "Vault"))
    t = term(r, "Splunk")
    assert (t.earned, t.kind) == (0.5, "title") and "bullet" in t.more


def test_two_names_of_one_skill_count_once():
    from resume_forge.jdmatch import JDMatcher
    reqs = only("CompTIA Security+", "SIEM tools", "Kafka", preferred=["Security+", "SIEM platforms", "SIEM"])
    r = score_match(plan([], certs=["CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2026"]), plan([]), reqs, "", {}, ME, TODAY, JDMatcher())
    assert [t.term for t in r.terms] == ["CompTIA Security+", "SIEM tools", "Kafka"]
    assert term(r, "CompTIA Security+").also == ["Security+"] and term(r, "SIEM tools").also == ["SIEM platforms", "SIEM"]


def test_a_certification_the_posting_names_is_full_proof_and_0_7_for_a_skill():
    r = match(plan([], certs=["CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2026", "Splunk Core Certified User | Splunk - Issued Jan 2026"]),
              reqs=only("Security+", "Splunk", "CCNA"))
    assert [t.earned for t in r.terms] == [1.0, 0.7, 0.0]


def test_a_certification_still_in_progress_is_not_full_proof():
    r = match(plan([], certs=["CompTIA Security+ (SY0-701) (In progress) | CompTIA - Expected Mar 2027"]), reqs=only("Security+", "Splunk", "CCNA"))
    assert term(r, "Security+").earned == 0.3


def test_skills_code_added_to_the_list_are_shown_and_not_scored():
    reqs = {**only("Splunk", "Kafka", "Vault", "Wireshark"), "also_named": ["Wireshark"]}
    r = match(plan([STRONG[0], STRONG[2]]), reqs=reqs)
    assert [t.term for t in r.terms] == ["Splunk", "Kafka", "Vault"] and r.also_named == ["Wireshark"]
    assert r.to_dict()["also_named"] == ["Wireshark"]


def test_the_posting_reader_marks_the_skills_that_code_added(tmp_path):
    from resume_forge.jdextract import add_named_skills
    master = {"skills": [{"id": "sk1", "label": "Tools", "items": ["Wireshark", "Splunk"]}]}
    reqs = only("Splunk")
    add_named_skills(reqs, "We use Splunk and Wireshark every day.", master, {})
    assert reqs["required_skills"] == ["Splunk", "Wireshark"] and reqs["also_named"] == ["Wireshark"]


def test_the_marker_is_never_sent_to_the_ai():
    from resume_forge.jdclean import clean_jd
    from resume_forge.jdextract import JobInfo
    reqs = {**only("Splunk"), "also_named": ["Splunk"], "role_title": "", "duties": []}
    assert "also_named" not in JobInfo(clean_jd("x" * 60), reqs).for_tailoring()


# ------------------------------------------------------------------ the evidence of every point

def test_every_requirement_says_its_points_its_proof_and_what_would_earn_more():
    p = plan([STRONG[0]], skills=["Splunk", "Python"], projects=[project("Packet Study", "Captured traffic with Wireshark.")])
    r = match(p, reqs=only("Splunk", "Wireshark", "Python", "Kafka", "Vault"))
    assert sum(t.points for t in r.terms) == pytest.approx(r.score, abs=0.1) and {t.share for t in r.terms} == {20.0}
    assert term(r, "Splunk").text == STRONG[0] and term(r, "Splunk").more == ""
    assert term(r, "Wireshark").text == "Captured traffic with Wireshark." and "job" in term(r, "Wireshark").more
    assert term(r, "Python").text == "Python" and "bullet" in term(r, "Python").more
    assert term(r, "Kafka").text == "" and term(r, "Kafka").more
    row = next(t for t in r.to_dict()["terms"] if t["term"] == "Splunk")
    assert row["text"] == STRONG[0] and row["points"] == 20.0 and row["max"] == 20.0


def test_a_requirement_that_only_the_master_proves_says_where():
    full = plan(STRONG)
    r = match(plan([STRONG[0]]), reqs=only("Splunk", "Wireshark", "Kafka"), master=full)
    assert STRONG[2] in term(r, "Wireshark").more and "true" in term(r, "Kafka").more
    assert r.ceiling > r.score


def test_the_summary_says_it_in_one_sentence():
    p = plan([STRONG[0]], skills=["Python"])
    reqs = {**only("Splunk", "log analysis", "Python", "Kafka", preferred=["Vault"]), "years_required": 1}
    r = match(p, reqs=reqs, jd="Location: Austin, TX\nYou bring 1+ years SOC experience.")
    assert r.summary == ("Matches 3 of 4 required skills (2 proven in bullets), 0 of 1 preferred, 1 requirement to check: 1+ years SOC experience.")


# ------------------------------------------------------------------ knockouts

def flag(jd, name, reqs=None, profile=ME, p=None):
    r = match(p or plan(STRONG), reqs={**REQS, **(reqs or {})}, jd=jd, profile=profile)
    return next((f for f in r.flags if f.name == name), None)


@pytest.mark.parametrize("asks,said,status", [
    ("2+ years of experience", 2, "pass"), ("2 years of relevant work experience", 2, "pass"),
    ("1-2 years of professional experience", 1, "pass"),
    ("2 years of experience and a bachelor's degree", 2, "pass"),
    ("2+ years SOC experience", 2, "check"), ("2 years in a SOC", 2, "check"), ("2 years of experience in incident response", 2, "check"),        # code can't tell the field
    ("3+ years of experience", 3, "check"),                          # 2 years held: short, but at least half
    ("5+ years of experience", 5, "fail"), ("5+ years of SOC experience", 5, "fail")])
def test_years(asks, said, status):
    f = flag(f"Location: Austin, TX\nYou have {asks}.", "Years of experience", {"years_required": said})
    assert f.status == status, f.detail


def test_an_internship_counts_half():
    p = plan(STRONG, title="Security Intern")
    assert flag("You have 2 years of experience.", "Years of experience", {"years_required": 2}, p=p).status == "check"


def test_years_that_are_only_preferred_are_never_a_cant_meet():
    assert flag("Preferred qualifications\n- 9 years of experience", "Years of experience", {"years_required": 9}).status == "check"


@pytest.mark.parametrize("need,jd,status", [("bachelor", "A bachelor's degree is required.", "pass"),
                                            ("master", "A master's degree is required.", "check"),
                                            ("phd", "A PhD is required.", "fail"), ("phd", "A PhD is preferred.", "check")])
def test_degree(need, jd, status):
    assert flag(jd, "Degree", {"degree": need}).status == status


@pytest.mark.parametrize("jd,there", [("A valid driver's license is required.", True), ("Must be a licensed engineer; professional license required.", True),
                                      ("You manage software license renewals and Microsoft 365 licensing.", False)])
def test_a_license_is_always_check(jd, there):
    f = flag(jd, "License")
    assert (f is not None) == there and (not f or f.status == "check")


# ------------------------------------------------------------------ resume quality

GOOD = ["Investigated 40 phishing alerts each week with the security team and escalated 6 confirmed incidents to senior analysts.",
        "Automated weekly log reviews across 12 Windows servers with a Python script and cut manual review time by 3 hours.",
        "Resolved 25 help desk tickets per week for 300 users and coordinated with network staff on recurring access problems.",
        "Assessed 15 laptops for missing patches and presented a monthly status summary to the department manager.",
        "Built a home lab with 3 virtual machines to test detection rules, and trained 2 classmates to use it.",
        "Designed 8 detection rules mapped to MITRE ATT&CK techniques across the organization's sample event data with one teammate."]


def resume(bullets):
    return ResumeText(["Alex Rivera"], ["My Journey"], [Entry("e1", "experience", "Analyst", "", [{"id": f"e1_b{n}", "text": t} for n, t in enumerate(bullets, 1)])])


def test_quality_has_three_parts_and_file_problems_are_not_one_of_them():
    r = score_quality(resume(GOOD))
    assert [(c.name, c.max) for c in r.categories] == [("Impact", 45), ("Clear wording", 35), ("Range", 20)]
    assert r.score == 100.0 and r.losses == []             # no email, no dates and an odd heading belong to the file check


@pytest.mark.parametrize("n", [0, 1, 5])
def test_fewer_than_6_bullets_get_no_number(n):
    r = score_quality(resume(GOOD[:n]))
    assert r.score is None and r.band == "Not enough bullets to score"


def test_no_number_and_no_result_costs_a_little_and_never_asks_for_one():
    import re
    plain = [re.sub(r"\b\d+\b ?", "", t) for t in GOOD]
    plain = [t.replace("cut manual review time by hours", "checked the output with the server owners") .replace("Resolved", "Answered") for t in plain]
    r = score_quality(resume(plain))
    lost = [x for x in r.losses if x.rule == "number"]
    assert lost and sum(x.points for x in lost) <= 6.01
    assert not any(re.search(r"\badd|\binclude|quantif|metric|percent|measur|should|could", x.reason, re.I) for x in lost)


def test_a_result_without_a_number_costs_nothing():
    bullets = [*GOOD[:5], "Rewrote the access request guide with the service desk, which reduced repeat questions from new employees."]
    assert [x for x in score_quality(resume(bullets)).losses if x.rule == "number"] == []


def test_the_quality_number_tells_resumes_apart():
    """All 4 saved runs had 96 before: the points for bullets without a number ran out after 8 bullets."""
    plain = "Reviewed firewall change requests with the network team and documented each decision for auditors in the shared log."
    few, many = resume([*GOOD, *[plain] * 1]), resume([*GOOD, *[plain.replace("firewall", w) for w in ("router", "switch", "server", "email", "cloud", "badge")]])
    lost = [sum(x.points for x in score_quality(r).losses if x.rule == "number") for r in (few, many)]
    assert 0 < lost[0] < lost[1] < 6


# ------------------------------------------------------------------ old scores

def test_new_scores_are_marked_and_old_settings_are_ignored():
    p, old = plan(STRONG), {"match": {"weights": {"required": 1, "preferred": 99}, "evidence": {"job": 0.1}, "bands": {"strong": 1}},
                            "scoring": {"weights": {"impact": 1}, "bands": {"strong": 1}}}
    r = score_match(p, p, REQS, JD, old, ME, today=TODAY)
    assert r.score == match(p).score and r.to_dict()["version"] == 2
    q = score_quality(resume(GOOD), old["scoring"])
    assert q.score == 100.0 and q.to_dict()["version"] == 2


def test_the_same_input_gives_the_same_score():
    p = plan(STRONG, skills=SKILLS)
    assert match(p).to_dict() == match(copy.deepcopy(p)).to_dict()
