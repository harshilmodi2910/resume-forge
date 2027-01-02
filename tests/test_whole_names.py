"""A requirement matches a whole skill name or a known synonym, never one shared word. Made-up texts."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from resume_forge.jdmatch import JDMatcher

CFG = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.example.yaml").read_text(encoding="utf-8"))
M = JDMatcher.from_cfg(CFG)


@pytest.mark.parametrize("req,text,short", [
    ("operating systems", "Security Operations & Detection", True), ("Operating Systems", "System Operations", True),
    ("security operations", "Operating Systems (Windows, Linux)", True), ("security operations", "Network Operations", True),
    ("network security", "Monitored network traffic for 12 offices.", False),
    ("network security fundamentals", "Set up network printers, and basic security settings for new laptops.", False),
    ("endpoint security", "Scanned 90+ endpoints for missing patches.", False), ("incident management", "Isolated repeat incidents in the logs.", False),
    ("cloud security engineering", "Cloud Security", True),
    ("networking", "Monitored network traffic for 12 offices.", False),
    ("SIEM rule tuning", "SIEM", True), ("Active Directory migration", "Reviewed AD accounts each month.", False)])
def test_shared_words_are_not_the_same_skill(req, text, short):
    assert M.score(req, text, short) == 0


@pytest.mark.parametrize("req,text,short", [
    ("operating systems", "Operating Systems (Windows, Linux)", True), ("security operations", "Security Operations & Detection", True),
    ("network security", "Network Security", True), ("log analysis", "Analyzed printer and door logs for a school.", False),
    ("network monitoring", "Monitored network traffic for 12 offices.", False), ("network traffic analysis", "Analyzed network traffic in Wireshark.", False),
    ("incident response", "Responded to 9 incidents with the on-call team.", False), ("Python scripting", "Wrote Python scripts for log cleanup.", False),
    ("VPNs", "Fixed VPN access for 40 people.", False), ("databases", "Database", True), ("routers", "Backed up router settings.", False),
    ("SIEM platforms", "SIEM Monitoring (Splunk, Wazuh)", True), ("Security Information and Event Management", "SIEM", True),
    ("AD administration", "Active Directory Administration", True), ("Digital forensics and incident response (DFIR)", "DFIR", True), ("Digital forensics and incident response (DFIR)", "Incident Response (NIST SP 800-61)", True),
    ("switching technologies", "Backed up the configuration of 14 switches.", False), ("vulnerability management", "Ran monthly vulnerability scans.", False),
    ("Windows systems", "Patched 40 Windows servers.", False), ("Linux", "Hardened 6 Ubuntu servers.", False), ("Microsoft Sentinel", "Sentinel (KQL)", True)])
def test_the_whole_name_or_a_known_synonym_matches(req, text, short):
    assert M.score(req, text, short) > 0


def test_a_knockout_the_posting_does_not_state_is_a_note_and_no_check():
    from resume_forge.scoring.match import score_match
    from resume_forge.scoring.profile import Profile
    p = {"experience": [], "projects": [], "skills": [{"id": "s", "label": "Tools", "items": ["Splunk", "Nessus", "Python"]}], "certifications": [], "education": []}
    req = {"required_skills": ["Splunk", "Nessus", "Python"], "work_setup": "onsite"}
    for me in (Profile(work_setup=["any"]), Profile(work_setup=["any"], willing_to_relocate=True), Profile(work_setup=["any"], willing_to_relocate=True, relocate_within=["United States"])):
        r = score_match(p, p, req, "Work is done in the office.", {}, me, today=date(2026, 12, 20))
        assert "to check" not in r.summary and "Location" not in [f.name for f in r.flags], me
        assert "Location not stated" in r.not_stated and "Location not stated" in r.to_dict()["not_stated"]
    stated = score_match(p, p, req, "Location: Austin, TX", {}, Profile(work_setup=["any"]), today=date(2026, 12, 20))
    assert "Location not stated" not in stated.not_stated and "1 requirement to check" in stated.summary


@pytest.mark.parametrize("req,text", [
    ("Schema Design & Indexing", "Planned and designed the database schemas of a ticket shop, with an indexed table for seats."),
    ("Database Schema Design", "Planned or designed large database schemas for 3 teams.")])
def test_and_between_two_action_words_does_not_push_the_words_apart(req, text):
    assert M.score(req, text, False) > 0


@pytest.mark.parametrize("req,text", [
    ("network security", "Set up network printers, and basic security settings for new laptops."),
    ("network security", "Cleaned network closets and wrote basic security posters."),
    ("Schema Design & Indexing", "Designed posters and optimized the database schemas of 3 teams."),
    ("Schema Design & Indexing", "Designed and printed posters for the team that owns the schemas.")])
def test_any_other_and_still_counts_as_distance(req, text):
    assert M.score(req, text, False) == 0


def test_the_skills_page_finds_the_job_bullet():
    from resume_forge.scoring.match import evidence_from_master, term_evidence
    master = {"experience": [{"id": "job", "title": "Developer", "company": "Acme", "dates": "2024 - 2025", "bullets": [
        {"id": "j1", "text": "Planned and designed the database schemas of a ticket shop, with an indexed table for seats."}]}],
        "projects": [], "skills": [{"id": "db", "label": "Databases", "items": ["Schema Design & Indexing"]}], "certifications": [], "education": []}
    best = term_evidence("Schema Design & Indexing", evidence_from_master(master), M)
    assert (best.kind, best.earned) == ("job", 1.0) and best.text.startswith("Planned and designed")
