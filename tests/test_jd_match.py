"""JD requirement matching: skill trimming keeps what the job asks for, and report.md sorts
every requirement into shown, in the master but not shown, and missing.

The skill list and requirements below are made up. Matching rules (aliases and requirement categories) come from config.example.yaml.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))

SOC_ITEMS = [
    "SIEM Monitoring (Splunk, Wazuh)", "Windows Event Log Analysis", "Endpoint Logging (Sysmon)",
    "Alert Triage & Escalation", "Incident Response (NIST SP 800-61)",
    "Evidence Handling (Chain of Custody)", "MITRE ATT&CK Mapping",
    "Attack Replay (Atomic Red Team)", "Detection Gap Analysis", "Packet Capture Review (tcpdump, Wireshark)",
    "File Integrity Monitoring", "Phishing & Mail Header Review (DMARC, DKIM, SPF)",
    "Data Loss Prevention (DLP) Rules",
]
OTHER_SKILLS = [
    ("sk3", "Cloud & Identity", ["AWS (Lambda, RDS, Route 53, GuardDuty, Config, S3, IAM, Backup)",
                                 "Cloud Cost Tracking", "Cloud Backup Plans", "Active Directory",
                                 "Microsoft Entra ID", "Microsoft 365 Administration",
                                 "Access Reviews (Single Sign-On, MFA)", "Zero Trust"]),
    ("sk4", "Information Assurance", ["Information System Audits", "Risk Assessment"]),
    ("sk7", "Systems & Virtualization", ["Windows Server", "Windows 11", "Linux (Debian, Ubuntu)",
                                         "Linux Hardening", "macOS", "VirtualBox"]),
    ("sk8", "Development & Tools", ["Python (pandas, pytest, Web Scraping)", "Bash", "PowerShell", "Git",
                                    "Ticket Queues (Zendesk, Jira Service Desk)"]),
    ("sk9", "Databases", ["SQL", "PostgreSQL", "MySQL", "MongoDB"]),
]
# A made-up posting that asks for many things.
REQUIRED = [
    "Windows", "Linux", "Mac OS", "Security Event logs", "SIEM", "Splunk", "QRadar", "Security Operations", "EDR",
    "firewalls", "IDS/IPS", "Incident Response", "MITRE ATT&CK framework", "phishing attacks", "malware", "AWS", "GCP",
    "server and network device hardening", "DNS", "DHCP", "HTTPS", "SFTP", "SharePoint", "JIRA", "Microsoft Office", "Excel", "Tableau",
    "query languages", "scripting languages", "security orchestration, automation, and response tools",
    "Information Security Technology", "clear written communication",
]
DUTIES = ["Sort and rank new alerts", "Escalate complex cases", "Review and prioritize alerts", "Write up findings for the next shift",
          "Suggest better detection rules"]
REQUIREMENTS = {"role_title": "Security Monitoring Associate", "required_skills": REQUIRED, "preferred_skills": [],
                "duties": DUTIES}
# Shown bullets name these tools, so the pairing rule protects their skill items too.
SHOWN = [
    "Compared Splunk and Wazuh on the same Sysmon events, using a Windows 11 laptop and Atomic Red Team tests.",
    "Captured traffic with Wireshark and tcpdump; checked SPF, DKIM and DMARC on suspicious mail.",
]


def matcher():
    from resume_forge.jdmatch import JDMatcher
    return JDMatcher.from_cfg(EXAMPLE)


def master():
    skills = [{"id": "sk1", "label": "Security Operations & Detection", "items": list(SOC_ITEMS)}]
    skills += [{"id": sid, "label": label, "items": list(items)} for sid, label, items in OTHER_SKILLS]
    return {"header": ["Alex Rivera", "alex.rivera@example.com"], "summary": [], "experience": [],
            "projects": [], "skills": skills, "certifications": [], "education": []}


# ---------------------------------------------------------------- matching

@pytest.mark.parametrize("req,item", [
    ("Windows event logs", "Windows Event Log Analysis"),
    ("JIRA", "Ticket Queues (Zendesk, Jira Service Desk)"),
    ("MITRE ATT&CK framework", "MITRE ATT&CK Mapping"),
    ("scripting languages", "Python (pandas, pytest, Web Scraping)"),
    ("scripting languages", "Bash"),
    ("scripting languages", "PowerShell"),
    ("query languages", "SQL"),
    ("Microsoft Office", "Microsoft 365 Administration"),
    ("Incident Response", "Incident Response (NIST SP 800-61)"),
    ("phishing attacks", "Phishing & Mail Header Review (DMARC, DKIM, SPF)"),
    ("Mac OS", "macOS"),
    ("firewalls", "Firewalls"),
])
def test_requirement_matches_skill_item(req, item):
    assert matcher().score(req, item) > 0


@pytest.mark.parametrize("req,item", [
    ("HTTPS", "HTTP"),                                            # a different protocol
    ("Information Security Technology", "Information System Audits"),   # only generic words shared
    ("query languages", "MySQL"),                                 # the category lists SQL, as a whole word
    ("Excel", "excel at triage"),                                 # English lookalike needs exact capitals
    ("malware", "Endpoint Logging (Sysmon)"),
    ("Security Event logs", "Windows Event Log Analysis"),        # not the whole name
    ("M365 Security tools", "Microsoft 365 Administration"),
    ("security orchestration, automation, and response tools", "Python (pandas, pytest, Web Scraping)"),
])
def test_requirement_does_not_match(req, item):
    assert matcher().score(req, item) == 0


def test_a_match_is_all_or_nothing():
    m = matcher()
    assert m.score("Windows event logs", "Windows Event Log Analysis") == 1
    assert m.score("Windows event logs", "SIEM Monitoring (Splunk, Wazuh)") == 0


def test_long_text_needs_every_word():
    """Bullets are long, so a requirement matches one only if all its words are there."""
    m = matcher()
    bullet = "Checked proxy, firewall, and server logs to spot password guessing by outsiders."
    assert m.score("Security Event logs", bullet, short=False) == 0
    assert m.score("firewalls", bullet, short=False) > 0


def test_example_config_has_office_alias_and_categories():
    groups = [[n.lower() for n in g] for g in EXAMPLE["truth"]["aliases"]]
    assert any("microsoft office" in g and "microsoft 365" in g for g in groups)
    cats = {k.lower(): v for k, v in EXAMPLE["jd_match"]["categories"].items()}
    assert {"Python", "Bash", "PowerShell"} <= set(cats["scripting languages"])
    assert "SQL" in cats["query languages"]


# ---------------------------------------------------------------- skill trimming

def test_skill_trimming_keeps_jd_items():
    """The two-line rule once dropped Incident Response, MITRE ATT&CK Mapping,
    Alert Triage & Escalation and Windows Event Log Analysis while keeping less relevant items."""
    from resume_forge.jdmatch import skill_relevance
    from resume_forge.selection import make_selection
    from resume_forge.tailor import build_skills
    m = master()
    cfg = {"skills": {"max_categories": 8, "always_keep_categories": ["Security Operations & Detection"],
                      "min_items_kept_ratio": 0.3}}
    sel = make_selection(m, cfg)
    # The AI kept the category in master order without File Integrity Monitoring and DLP.
    ai_skills = [{"id": "sk1", "label": "Security Operations & Detection",
                  "items": [i for i in SOC_ITEMS if not i.startswith(("File Integrity", "Data Loss"))]}]
    protected, scores = skill_relevance(m, REQUIREMENTS, matcher())
    notes: list[str] = []
    skills, _ = build_skills(m, ai_skills, sel, SHOWN, notes, jd_protected=protected, jd_scores=scores)
    soc = next(s for s in skills if s["id"] == "sk1")["items"]
    for item in ("Incident Response (NIST SP 800-61)", "MITRE ATT&CK Mapping", "Alert Triage & Escalation",
                 "Windows Event Log Analysis"):
        assert item in soc, notes
    # what goes first is what the job does not ask for
    assert "Evidence Handling (Chain of Custody)" not in soc, notes


def test_skill_relevance_protects_one_item_per_requirement():
    from resume_forge.jdmatch import skill_relevance
    protected, scores = skill_relevance(master(), REQUIREMENTS, matcher())
    assert ("sk1", "Windows Event Log Analysis") in protected
    assert ("sk1", "Alert Triage & Escalation") in protected            # from the duties
    assert ("sk9", "SQL") in protected and ("sk9", "MySQL") not in protected
    assert ("sk1", "Evidence Handling (Chain of Custody)") not in protected
    assert scores[("sk1", "Evidence Handling (Chain of Custody)")] < \
        scores[("sk1", "Detection Gap Analysis")] or \
        scores[("sk1", "Evidence Handling (Chain of Custody)")] == 0


# ---------------------------------------------------------------- report groups

def test_requirement_groups():
    from resume_forge.jdmatch import requirement_groups
    m = master()
    shown_items = ["SIEM Monitoring (Splunk, Wazuh)", "Windows Event Log Analysis", "Incident Response (NIST SP 800-61)",
                   "MITRE ATT&CK Mapping", "Windows 11", "Python (pandas, pytest, Web Scraping)",
                   "Ticket Queues (Zendesk, Jira Service Desk)", "Microsoft 365 Administration"]
    master_texts = [i for s in m["skills"] for i in s["items"]]
    g = requirement_groups(REQUIREMENTS, shown_items, master_texts, matcher())
    shown = dict(g["shown"])
    not_shown = dict(g["master"])
    assert "Security Event logs" not in shown and "Security Event logs" in g["missing"]        # only two of its words are there
    assert shown["JIRA"] == "Ticket Queues (Zendesk, Jira Service Desk)"
    assert shown["MITRE ATT&CK framework"] == "MITRE ATT&CK Mapping"
    assert shown["scripting languages"].startswith("Python")
    assert shown["Microsoft Office"] == "Microsoft 365 Administration"
    assert not_shown["query languages"] == "SQL"
    assert not_shown["AWS"].startswith("AWS")
    assert not_shown["Mac OS"] == "macOS"
    for missing in ("malware", "Excel", "SharePoint", "EDR", "HTTPS", "Information Security Technology", "GCP"):
        assert missing in g["missing"]
    every = set(shown) | set(not_shown) | set(g["missing"])
    assert every == set(REQUIRED)                      # each requirement in exactly one group
    assert len(g["shown"]) + len(g["master"]) + len(g["missing"]) == len(REQUIRED)


def test_report_lists_the_three_groups(tmp_path):
    from resume_forge.report import requirement_lines
    from test_regressions import keep_all_answer, make_master, tailor
    mm = make_master()
    ai, plan, _ = tailor(keep_all_answer(mm), tmp_path, mm)
    text = "\n".join(requirement_lines(plan, mm, ai))
    assert "## JD requirements shown on this resume" in text
    assert "## JD requirements in your master but not shown" in text
    assert "## JD requirements missing from your master" in text
    assert "Splunk" in text.split("## JD requirements in your master")[0]


def test_gemini_timeout_is_180_seconds():
    for path in ("config.example.yaml",):
        cfg = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))
        gem = [p for name, p in cfg["llm"]["providers"].items() if "gemini" in name]
        assert gem and all(p.get("timeout_seconds") == 180 for p in gem)


@pytest.mark.parametrize("duty", ["Check the alerts escalated by the night shift",
                                  "Escalate complex cases and review alerts", "Escalating alerts"])
def test_duty_wording_variants_protect_alert_triage(duty):
    """Second live run: the extraction wrote 'alerts escalated', which must still match
    'Alert Triage & Escalation' (escalated, escalate, escalating, escalation)."""
    from resume_forge.jdmatch import skill_relevance
    req = dict(REQUIREMENTS, duties=[duty])
    protected, _ = skill_relevance(master(), req, matcher())
    assert ("sk1", "Alert Triage & Escalation") in protected


def test_report_says_why_each_skill_was_kept():
    from resume_forge.report import kept_reasons
    lines = kept_reasons({("sk1", "SIEM Monitoring (Splunk, Wazuh)"): ["Splunk"]},
                         {("sk1", "Windows Event Log Analysis"): ["Security Event logs"],
                          ("sk1", "SIEM Monitoring (Splunk, Wazuh)"): ["SIEM"]})
    text = "\n".join(lines)
    assert "Kept because a shown bullet names them: SIEM Monitoring (Splunk, Wazuh)" in text
    assert "Kept because the JD asks for them: Windows Event Log Analysis (Security Event logs)" in text


@pytest.mark.parametrize("item", ["Linux Hardening", "CIS Benchmarks"])
def test_hardening_category_matches(item):
    assert matcher().score("server and network device hardening", item) > 0


def test_hardening_category_does_not_match_other_items():
    assert matcher().score("server and network device hardening", "Network Segmentation") == 0


def test_tailoring_has_a_free_model_only_last_and_critic_keeps_it():
    roles, providers = EXAMPLE["llm"]["roles"], EXAMPLE["llm"]["providers"]
    assert roles["tailoring"] == ["qwen", "groq", "gemini", "gemini_backup", "nemotron"]
    assert not any(str(providers[n]["model"]).endswith(":free") for n in roles["tailoring"][:-1])
    assert "nemotron" in roles["critic"]
