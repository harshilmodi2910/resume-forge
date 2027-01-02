"""What counts as proof of a JD requirement: exact certifications, no shared vendor names, more
than half the words, weak evidence, no junk words from the posting, and years written without a
space after them. Made-up data only."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))

SECURITY = "CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2025"
AWS = "AWS Certified Cloud Practitioner (CLF-C02) | AWS - Issued Apr 2025"
SCAN = "Conducted yearly vulnerability scans using Nmap across 5 branch offices (90+ endpoints), listing missing patches."
PARSER = "Engineered threshold rules to group failed logins and export structured incident reports."
LOGS = "Analyzed proxy, firewall, and VPN logs to spot password guessing by outsiders."


def matcher(**jd_match):
    from resume_forge.jdmatch import JDMatcher
    return JDMatcher.from_cfg({**EXAMPLE, "jd_match": {**EXAMPLE["jd_match"], **jd_match}})


# ------------------------------------------------------------------ certifications

@pytest.mark.parametrize("short", [True, False])
@pytest.mark.parametrize("req,text", [
    ("CompTIA Network+", SECURITY), ("Network+", SECURITY), ("CompTIA CySA+", SECURITY), ("CySA+", SECURITY),
    ("Fortinet Certified Fundamentals", AWS), ("AWS Certified Security Specialty", AWS), ("CompTIA A+", SECURITY),
    ("Cisco CCNA", "Cisco Certified CyberOps Associate | Cisco"),
    ("Security+", "Studied Security+ topics and Network+ labs."),            # a sentence is not the certification
])
def test_a_certification_never_proves_another(req, text, short):
    assert matcher().score(req, text, short) == 0


@pytest.mark.parametrize("short", [True, False])
@pytest.mark.parametrize("req,text", [
    ("Security+", SECURITY), ("CompTIA Security+", SECURITY), ("Security+ certification", SECURITY),
    ("CompTIA Security+ (SY0-601)", SECURITY), ("Security+ or Network+", SECURITY), ("Security+/CySA+", SECURITY),
    ("AWS Certified Cloud Practitioner", AWS), ("AWS Cloud Practitioner", AWS),
    ("CCNA", "Cisco Certified Network Associate (CCNA) | Cisco - Issued May 2025"),
    ("Splunk Core Certified User", "Splunk Core Certified User | Splunk - Issued Jan 2026"),
])
def test_the_exact_certification_or_a_listed_alias_matches(req, text, short):
    assert matcher().score(req, text, short) == 1


def test_certification_aliases_can_be_added_in_the_config():
    text = "Example Defense Badge | Example Org - Issued Jan 2026"
    assert matcher().score("EDB certification", text) == 0
    assert matcher(certifications=[["Example Defense Badge", "EDB"]]).score("EDB certification", text) == 1


def test_a_certification_still_proves_the_tool_it_is_about():
    assert matcher().score("Splunk", "Splunk Core Certified User | Splunk - Issued Jan 2026", False) == 1


# ------------------------------------------------------------------ vendors and half matches

@pytest.mark.parametrize("req,text", [
    ("Microsoft Defender", "Microsoft Entra ID"), ("Microsoft Defender", "Microsoft 365 Administration"),
    ("Microsoft Defender", "Microsoft Office (Word, Excel, Outlook)"), ("Microsoft Sentinel", "Microsoft Azure"),
    ("Cisco ASA", "Cisco Meraki"), ("AWS Lambda", "AWS (EC2, S3, IAM)"), ("Google Chronicle", "Google Workspace"),
])
def test_a_shared_vendor_name_is_not_proof(req, text):
    assert matcher().score(req, text) == 0


@pytest.mark.parametrize("req,text", [
    ("Microsoft Office", "Microsoft 365 Administration"),
    ("Microsoft Sentinel", "Microsoft Sentinel"), ("AWS", "AWS (EC2, S3, IAM)"), ("AWS cloud", "AWS (EC2, S3, IAM)"),
    ("Amazon Web Services", "AWS (EC2, S3, IAM)"), ("Azure AD", "Microsoft Entra ID"),
])
def test_the_same_product_still_matches(req, text):
    assert matcher().score(req, text) > 0


@pytest.mark.parametrize("req,text", [
    ("authentication logs", "Multi-Factor Authentication"), ("network troubleshooting", "Networking"),
    ("network monitoring", "Networking"), ("Linux server patching", "Linux Patching"), ("M365 Security tools", "Microsoft 365 Administration")])
def test_some_of_the_words_is_not_enough(req, text):
    assert matcher().score(req, text) == 0


def test_report_and_score_agree_on_certifications_and_vendors():
    from resume_forge.jdmatch import requirement_groups
    from resume_forge.scoring.match import evidence_from_plan, term_evidence
    plan = {"skills": [{"id": "sk1", "label": "Cloud", "items": ["Microsoft Entra ID"]}],
            "certifications": [SECURITY, AWS]}
    reqs = ["CompTIA Network+", "Fortinet Certified Fundamentals", "Microsoft Defender", "Security+"]
    texts = ["Microsoft Entra ID", "Cloud", SECURITY, AWS]
    groups = requirement_groups({"preferred_skills": reqs}, texts, texts, matcher())
    scored = {r for r in reqs if term_evidence(r, evidence_from_plan(plan), matcher()).earned}
    assert scored == {r for r, _ in groups["shown"]} == {"Security+"}
    assert groups["missing"] == reqs[:3]


# ------------------------------------------------------------------ one shared word

def evidence(job=(), project=(), skills=()):
    return [("job", t, False) for t in job] + [("project", t, False) for t in project] + \
        [("skills", t, True) for t in skills]


@pytest.mark.parametrize("req,ev", [
    ("endpoint security", evidence(job=[SCAN])), ("incident management", evidence(project=[PARSER])),
    ("cloud security", evidence(job=["Moved 3 file shares to the cloud."]))])
def test_one_shared_word_earns_nothing(req, ev):
    from resume_forge.scoring.match import term_evidence
    t = term_evidence(req, ev, matcher())
    assert (t.earned, t.kind, t.text) == (0, "", "")


@pytest.mark.parametrize("req,text", [
    ("endpoint security", "Managed endpoint security for 200 laptops."),
    ("incident management", "Managed 12 incidents a month with the on-call team."),
    ("log analysis", LOGS), ("firewall concepts", LOGS), ("Windows", "Patched 40 Windows servers."),
    ("Windows systems", "Patched 40 Windows servers."),
])
def test_real_evidence_keeps_full_credit(req, text):
    from resume_forge.scoring.match import term_evidence
    t = term_evidence(req, evidence(job=[text]), matcher())
    assert t.earned == 1.0


def test_a_shared_word_is_missing_on_the_score_page_too():
    from datetime import date

    from resume_forge.scoring.match import match_lines, score_match
    plan = {"experience": [{"id": "exp1", "title": "Analyst", "dates": "Jan 2024 - Dec 2024",
                            "bullets": [{"id": "exp1_b1", "text": SCAN}]}],
            "projects": [], "skills": [], "certifications": [], "education": []}
    reqs = {"required_skills": ["endpoint security", "Nmap", "Kafka"], "preferred_skills": []}
    r = score_match(plan, plan, reqs, "", EXAMPLE, today=date(2026, 12, 20))
    assert r.score == 33.3 and "Matches 1 of 3 required" in r.summary
    assert "missing" in next(x for x in match_lines(r) if x.startswith("- endpoint security"))


def test_a_run_saved_with_weak_evidence_still_opens():
    from fastapi.templating import Jinja2Templates

    from resume_forge.web import app as web
    from resume_forge.web.wording import linked
    env = Jinja2Templates(directory=str(Path(web.__file__).parent / "templates")).env
    env.filters.update(score=lambda v: v, linked=linked, upper_first=lambda v: v)
    old = {"score": 50, "verdict": "Stretch", "ceiling": 50, "terms": [{"term": "Nmap", "earned": 0.3, "evidence": "job", "weak": True}]}
    assert "Stretch" in env.get_template("scores.html").render(s={"layer_b": old}, scores_note="")


# ------------------------------------------------------------------ junk words

def added(jd, items=("Digital Signatures", "Configuration Management")):
    from resume_forge.jdextract import add_named_skills
    req = {"required_skills": [], "preferred_skills": []}
    add_named_skills(req, jd, {"skills": [{"id": "sk1", "label": "Tools", "items": list(items)}]}, EXAMPLE)
    return req["required_skills"]


def test_company_blurb_and_duty_words_add_no_skill():
    assert added("Our mission is guarding digital assets. Support simple network security configurations.") == []


def test_the_full_skill_name_is_still_found():
    assert added("Experience with digital signatures and configuration management.") == \
        ["digital signatures", "configuration management"]


def test_an_alias_is_added_in_the_words_the_posting_uses():
    assert added("Review identity events in Microsoft Entra ID.", ["Microsoft Entra ID"]) == ["Entra ID"]
    assert added("Manage users in Azure AD.", ["Microsoft Entra ID"]) == ["Azure AD"]


def test_nist_publications_match_with_or_without_sp():
    assert added("Follow procedures based on NIST SP 800-61.", ["NIST 800-61"]) == ["NIST SP 800-61"]
    assert added("Follow procedures based on NIST SP 800-61.", ["NIST 800-53"]) == []


def test_nist_with_sp_earns_the_same_as_without():
    from resume_forge.scoring.match import term_evidence
    bullet = "Documented incidents following NIST 800-61."
    assert matcher().score("NIST SP 800-61", "NIST 800-61") == 1
    assert term_evidence("NIST SP 800-61", evidence(job=[bullet], skills=["NIST 800-61"]), matcher()).earned == 1.0


@pytest.mark.parametrize("jd,group", [
    ("Required qualifications\n- Work with Docker.\n\nPreferred qualifications\n- Exposure to AWS.", "required_skills"),
    ("Preferred qualifications\n- Exposure to Docker or AWS.\n- A degree.", "preferred_skills"),
    ("Preferred qualifications\n- Exposure to Docker.\n\nWhat you will do\n- Run Docker hosts.", "required_skills"),
    ("What you will do\n- Docker experience is a plus.", "preferred_skills"),
    ("You must know Docker. AWS is preferred.", "required_skills"),
    ("You must know AWS. Docker is preferred.", "preferred_skills"),
    ("We use Docker every day.", "required_skills")])
def test_a_skill_named_only_as_optional_is_added_as_preferred(jd, group):
    from resume_forge.jdextract import add_named_skills
    req = {"required_skills": [], "preferred_skills": []}
    add_named_skills(req, jd, {"skills": [{"id": "sk1", "label": "Tools", "items": ["Docker"]}]}, EXAMPLE)
    assert [k for k, v in req.items() if v == ["Docker"]] == [group, "also_named"]


# ------------------------------------------------------------------ years

def years(jd, said=0):
    from resume_forge.jdextract import filter_requirements
    return filter_requirements({"years_required": said}, jd)[0]["years_required"]


@pytest.mark.parametrize("said", [0, 1, None])
def test_years_joined_to_the_next_word_are_read(said):
    assert years("Company: Example Corp.Experience: 1\u20132 yearsCompensation: $60,000", said) == 1


@pytest.mark.parametrize("jd,want", [
    ("Experience: 3-5 years", 3), ("At least 3+ years of relevant security experience.", 3),
    ("Two years of experience in a SOC.", 2), ("Minimum 4 yrs experience", 4),
    ("Experience: 0-2 years", None), ("No experience needed.", None),
    ("Example Corp has 20 years in business.", None), ("We have over 20 years of experience serving clients.", None),
    ("5 years of experience preferred.", None), ("Compensation is reviewed after 1 year.", None),
])
def test_years_are_found_when_the_ai_says_none(jd, want):
    assert years(jd) == want


def test_years_are_found_in_a_header_pasted_as_one_line():
    jd = ("Company: Example Corp Inc.Experience: 1\u20132 yearsCompensation: $60,000 per year (Negotiable)Work "
          "AuthorizationApplicants need a valid work permit.Job Summary"
          "Example Corp has 20 years in business.")
    assert years(jd) == 1
    assert years("Experience: 5 years preferred") is None


def test_a_year_count_the_posting_does_not_say_is_still_dropped():
    assert years("Great benefits after one yearly review.", 1) is None
