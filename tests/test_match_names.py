"""The names that count as one another in the matching: one list in code, the same in the docs, shown with the proof, and
never a reason to write one name for the other. Made-up texts."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from resume_forge import match_names
from resume_forge.jdmatch import CERTIFICATIONS, JDMatcher, skill_relevance
from resume_forge.scoring.match import PROOF, match_lines, score_match

ROOT = Path(__file__).resolve().parents[1]
CFG = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
M = JDMatcher.from_cfg(CFG)
SWITCHES = "Backed up switch and router configurations for 14 offices."
LAN = "Gave first-line IT support to 30 people at a school and solved LAN connectivity problems."
TICKETS = "Answered tickets about DHCP for a school, 30 a month."


# ---------------------------------------------------------------- a shortened name

@pytest.mark.parametrize("req,text", [
    ("AWS", "Built 3 client web applications."), ("Amazon Web Services", "Parsed web access logs."), ("Web Services", "Parsed web access logs."),
    ("Google Cloud", "Moved 4 cloud backups to Azure."), ("Google Cloud Platform", "Cloud Security"), ("IBM Cloud", "Cloud Security"),
    ("Microsoft 365", "Kept 365 days of logs."), ("Microsoft 365", "Microsoft Sentinel"), ("Microsoft Office", "Set up the office network."),
    ("Microsoft Teams", "Trained 3 teams."), ("Microsoft Word", "Checked every word of the policy."), ("Microsoft Access", "Reviewed access rights."),
    ("Microsoft Project", "Led the project."), ("Microsoft Exchange", "Set up a key exchange."), ("Google Drive", "Replaced a hard drive."),
    ("Google Analytics", "Built an analytics page."), ("Oracle Database", "Designed a PostgreSQL database."), ("Cisco networking", "Networking"),
    ("Cisco routers", "Backed up router settings."), ("Fortinet firewalls", "Reviewed firewall alerts."), ("AWS security", "Security Operations"),
    ("AWS IAM", "IAM"), ("AWS cloud security", "Cloud Security"), ("IT systems", "Wrote a tool and tested it with 20 tests."),
    ("Information Technology", "Kept customer information safe."), ("web technologies", "Parsed web access logs."), ("network tools", "Set up network printers."),
    ("security tools", "Wrote a security policy."), ("cloud services", "Moved 4 cloud backups to Azure."),
    ("service management", "Vulnerability Management"), ("software development", "Security Policy Development"),
    ("SIEM", "Sent event information to the managers.")])
@pytest.mark.parametrize("short", [True, False])
def test_a_shortened_name_is_never_one_common_word(req, text, short):
    assert M.score(req, text, short) == 0


def test_the_maker_stands_beside_its_product_in_a_bullet():
    assert M.score("Microsoft 365 Administration", "Administered mail and calendars for 12 shops in Microsoft 365.", False) == 1
    assert M.score("Microsoft 365 Administration", "Wrote a guide to Microsoft 365.", False) == 0
    assert M.score("Microsoft Access", "Moved a school to Microsoft 365, then wrote its door access controls.", False) == 0
    assert M.score("Microsoft Access", "Built a Microsoft Access database.", False) == 1


@pytest.mark.parametrize("req,text", [
    ("AWS", "Amazon Web Services"), ("Amazon Web Services", "Moved backups to AWS."), ("AWS cloud", "AWS (EC2, S3)"), ("Google Cloud", "Google Cloud Platform"),
    ("Microsoft 365", "Set up mail in Office 365."), ("Microsoft Sentinel", "Sentinel (KQL)"), ("Microsoft Windows", "Windows 11"), ("Microsoft Azure", "Azure"),
    ("Cisco Packet Tracer", "Packet Tracer"), ("Microsoft Active Directory", "Active Directory"), ("Oracle VirtualBox", "VirtualBox"), ("Linux systems", "Linux"),
    ("Cisco routers", "Backed up 4 Cisco routers."), ("Web Services", "Built REST web services.")])
def test_a_product_keeps_its_own_short_name(req, text):
    assert M.score(req, text, False) == 1


# ---------------------------------------------------------------- synonyms and field names

@pytest.mark.parametrize("req,text,via", [
    ("incident management", "Incident Response (NIST SP 800-61)", "synonym: incident management = incident response"),
    ("Threat intelligence", "Threat Intel Tools (VirusTotal)", "synonym: threat intelligence = threat intel"),
    ("Digital forensics and incident response (DFIR)", "Incident Response (NIST SP 800-61)", "synonym: DFIR = incident response"),
    ("switching technologies", SWITCHES, "synonym: switching = switch and router"), ("routing", SWITCHES, "synonym: routing = router"),
    ("vulnerability management", "Ran monthly vulnerability scans.", "synonym: vulnerability management = vulnerability scans"),
    ("network troubleshooting", LAN, "synonym: network troubleshooting = LAN connectivity"),
    ("network troubleshooting", TICKETS, "synonym: network troubleshooting = DHCP tickets"),
    ("technical support", "End-User Support", "synonym: technical support = end-user support"),
    ("technical support", LAN, "synonym: technical support = first-line IT support"),
    ("operating systems", "Patched 40 Windows servers.", "field name: operating systems = Windows"),
    ("networking fundamentals", "Read TCP/IP packets.", "field name: networking = TCP/IP"),
    ("network security fundamentals", "Reviewed 90 firewall alerts.", "field name: network security = firewall"),
    ("Linux", "Hardened 6 Ubuntu servers.", "field name: Linux = Ubuntu"), ("scripting languages", "Bash", "field name: scripting languages = Bash"),
    ("AD administration", "Active Directory Administration", "synonym: AD = Active Directory"), ("SIEM", "SIEM (Splunk)", ""), ("operating systems", "Operating Systems", "")])
def test_how_a_name_matched_is_said(req, text, via):
    hit = M.how(req, text, False)
    assert hit.score == 1 and hit.via == via


@pytest.mark.parametrize("req,text", [
    ("endpoint security", "Scanned 90+ endpoints for missing patches."), ("endpoint security", "Endpoint Logging (Sysmon)"),
    ("operating systems", "Security Operations & Detection"), ("operating systems", "Planned 3 maintenance windows."), ("switching", "Helped 40 people switch to a new laptop."),
    ("network troubleshooting", "Closed 20 weekly tickets on printers."), ("network troubleshooting", "DNS"), ("network troubleshooting", "Set up network printers."),
    ("technical support", "Wrote technical documentation for 3 audits."), ("DNS", "Networking"), ("firewalls", "Network Security"), ("Windows", "Operating Systems"),
    ("vulnerability scanning", "Vulnerability Management"), ("security operations management", "Managed operations for 3 shops."),
    ("security project management", "Managed 2 project teams.")])
def test_what_is_still_no_match(req, text):
    assert M.score(req, text, False) == 0 and (M.score(req, text, True) == 0)


def test_security_or_the_activity_may_be_left_out_when_two_other_words_are_there():
    assert M.score("security alert monitoring", "Kept monitoring a school gateway and answered 90 firewall alerts.", False) == 1
    assert M.score("Wireless Security Assessment", "Ran 3 wireless assessments for a school.", False) == 1
    assert M.score("Password Security & Vault Analysis", "pass-box: Password & Vault Helper", False) == 1
    assert M.score("Detection Gap Analysis", "Found a detection gap in the lab.", False) == 1
    assert M.score("CIS Benchmarks", "Compared 8 servers with the CIS Debian 11 Benchmark.", False) == 1


# ---------------------------------------------------------------- points

def _plan(job=(), project=(), skills=()):
    return {"experience": [{"id": "e", "title": "Analyst", "company": "Made Up", "dates": "Jan 2024 - Present", "bullets": [{"id": f"e{n}", "text": t} for n, t in enumerate(job)]}],
            "projects": [{"id": "p", "name": "Tool", "selected": True, "bullets": [{"id": f"p{n}", "text": t} for n, t in enumerate(project)]}],
            "skills": [{"id": "s", "label": "Tools", "items": list(skills)}], "certifications": [], "education": []}


def _term(plan, name="operating systems"):
    r = score_match(plan, plan, {"required_skills": [name, "Splunk", "Nessus"]}, "", CFG)
    return next(t for t in r.terms if t.term == name), r


@pytest.mark.parametrize("plan,kind", [
    (_plan(job=["Patched 40 Windows servers."]), "job"), (_plan(project=["Checks Linux settings."]), "project"), (_plan(skills=["macOS"]), "skills")])
def test_a_field_name_is_worth_the_proof_that_matched(plan, kind):
    t, _ = _term(plan)
    assert (t.kind, t.earned) == (kind, PROOF[kind]) and t.via.startswith("field name: operating systems = ")


def test_a_requirement_counts_once_however_many_items_match_it():
    one, r1 = _term(_plan(job=["Patched 40 Windows servers."]))
    many, r2 = _term(_plan(job=["Patched 40 Windows servers.", "Hardened 6 Ubuntu servers."], project=["Checks macOS settings."], skills=["Windows 11", "Linux", "macOS"]))
    assert one.points == many.points == one.share and r1.score == r2.score and len(r2.terms) == 3


def test_two_names_of_one_skill_count_once():
    p = _plan(skills=["Incident Response"])
    r = score_match(p, p, {"required_skills": ["incident management", "Incident Response", "Splunk", "Nessus"]}, "", CFG)
    assert [t.term for t in r.terms] == ["incident management", "Splunk", "Nessus"] and r.terms[0].also == ["Incident Response"]


def test_the_plain_name_is_shown_before_a_synonym_that_is_worth_the_same():
    t, _ = _term(_plan(job=["Handled incident response for 9 offices.", "Handled incident management for 9 shops."]), "incident management")
    assert t.via == "" and "shops" in t.text


def test_the_way_it_matched_is_in_the_report_the_saved_result_and_the_page():
    from jinja2 import Environment, FileSystemLoader
    _, r = _term(_plan(skills=["Incident Response"]), "incident management")
    said = "matched via synonym: incident management = incident response"
    saved = r.to_dict()
    assert any(said in x for x in match_lines(r)) and saved["terms"][0]["via"] in said and "via" not in saved["terms"][1]
    env = Environment(loader=FileSystemLoader(ROOT / "resume_forge" / "web" / "templates"), autoescape=True)
    env.filters.update(score=str, linked=str, upper_first=str)
    page = env.from_string('{% from "match.html" import every %}{{ every(b) }}').render(b=saved)
    assert page.lower().count(said) == 1


def test_a_field_name_locks_no_skill():
    master = _plan(skills=["Windows 11", "macOS", "Incident Response"])
    locked, _ = skill_relevance(master, {"required_skills": ["operating systems", "incident management"]}, M)
    assert set(locked) == {("s", "Incident Response")}


# ---------------------------------------------------------------- never for rewording

def test_the_truth_checks_do_not_know_these_names():
    source = (ROOT / "resume_forge" / "validators.py").read_text(encoding="utf-8")
    assert "match_names" not in source
    for name, others in match_names.SYNONYMS.items():
        assert not {o.lower() for o in others} & {n.lower() for n in M.truth.names_for(name)[1:]}, name
    assert not M.truth.present("incident management", "Incident Response")


def test_a_letter_gets_the_words_of_your_line_and_not_the_synonym():
    from resume_forge.matches import find, for_subject
    plan = _plan(job=["Led incident response for 9 offices.", "Reviewed 90 firewall alerts.", "Kept Splunk running."])
    found = {m.requirement: m for m in find(plan, {"required_skills": ["incident management", "network security", "Splunk"]}, M)}
    assert {k: m.named for k, m in found.items()} == {"incident management": "incident response", "network security": "firewall", "Splunk": "Splunk"}
    assert for_subject([found["incident management"]]) == "incident response"
    for f in ("messages.py", "external.py"):               # all that is sent uses the words of the line
        text = (ROOT / "resume_forge" / f).read_text(encoding="utf-8")
        assert not re.search(r'"requirement": m\.requirement', text), f


def test_the_writer_is_not_told_that_a_synonym_is_proof():
    assert M.score("incident management", "Incident Response", False, own_words=True) == 0
    assert M.score("operating systems", "Windows 11", own_words=True) == 0 and M.score("AD", "Active Directory", own_words=True) == 1
    assert (ROOT / "resume_forge" / "tailor.py").read_text(encoding="utf-8").count("own_words=True") == 2


# ---------------------------------------------------------------- one list

def _table(heading):
    text = (ROOT / "docs" / "matching_names.md").read_text(encoding="utf-8")
    part = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)[1]
    rows = [[c.strip() for c in line.strip("|\n").split("|")] for line in part.splitlines() if line.startswith("|")][2:]
    return {a: [x.strip() for x in b.split(";")] for a, b in rows}


def test_the_docs_list_the_same_names_as_the_code():
    cats = CFG["jd_match"]["categories"]
    assert _table("Synonyms") == match_names.SYNONYMS
    assert _table("Field names") == {**match_names.FIELDS, **match_names.IMPLIES, **{k: list(v) for k, v in cats.items()}}
    assert _table("Products known without their maker") == match_names.PRODUCTS
    assert _table("Names the AI may also swap") == {g[0]: g[1:] for g in CFG["truth"]["aliases"]}
    assert _table("Certifications") == {g[0]: g[1:] for g in CERTIFICATIONS}


def test_the_names_are_in_one_place_in_the_code():
    for f in (ROOT / "resume_forge").rglob("*.py"):
        if f.name not in ("match_names.py", "added_skills.py"):         # that one has categories of skills, not names
            assert not re.search(r"^(?:SYNONYMS|FIELDS|IMPLIES|PRODUCTS|CERTIFICATIONS)\s*(?::[^=]+)?=", f.read_text(encoding="utf-8"), re.M), f.name
