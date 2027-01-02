"""Bold only skill or tool names: names from the master's skills or the JD's extracted
required skills, never generic words from the duties ("logs", "scripts", "alerts").
All data is made up; no real API is called."""
from __future__ import annotations

import pytest

from test_regressions import JD, keep_all_answer, make_master, plan_bullet, tailor

REQUIRED = ["Splunk", "Wireshark", "Nessus", "Nmap", "Active Directory", "Python", "MITRE ATT&CK framework"]


def names():
    from resume_forge.jdmatch import BoldNames
    from resume_forge.validators import TruthRules
    truth = TruthRules.from_cfg({"truth": {"aliases": [["MITRE ATT&CK", "ATT&CK"]]}})
    return BoldNames.from_master(make_master(), {"required_skills": REQUIRED}, truth)


@pytest.mark.parametrize("term", ["Splunk", "Wireshark", "tcpdump", "Active Directory", "MITRE ATT&CK",
                                  "ATT&CK", "Python", "Burp Suite", "TCP/IP", "NIST CSF"])
def test_skill_and_tool_names_may_be_bold(term):
    assert names().allows(term)


@pytest.mark.parametrize("term", ["logs", "scripts", "alerts", "Analysis", "incidents", "accounts", "Logs"])
def test_generic_words_are_never_bold(term):
    assert not names().allows(term)


def test_check_bold_names_the_reason():
    from resume_forge.validators import check_bold
    text = "Searched proxy logs in Splunk for visits to blocked websites."
    fails = check_bold(["logs"], text, "Review logs in Splunk.", names())
    assert fails and "not a skill or tool name" in fails[0]
    assert check_bold(["Splunk"], text, "Review logs in Splunk.", names()) == []


def test_logs_and_scripts_are_never_bolded(tmp_path):
    """The AI asks for 'logs' and 'scripts' (both in the JD): code removes them and keeps the
    tool names, and the role-specific bold step never brings them back."""
    master = make_master()
    answer = keep_all_answer(master)
    answer["bold_terms"] = {"exp1_b4": ["logs", "Splunk"], "exp2_b4": ["scripts"], "exp1_b1": ["Wireshark"]}
    jd = JD + "Review logs and alerts, and maintain scripts for the team.\n"
    ai, plan, _ = tailor(answer, tmp_path, master, jd=jd)
    bolded = [t.lower() for e in plan["experience"] + plan["projects"] for b in e["bullets"] for t in b["bold"]]
    assert "logs" not in bolded and "scripts" not in bolded and "alerts" not in bolded
    assert plan_bullet(plan, "exp1_b4")["bold"] == ["Splunk"]
    assert plan_bullet(plan, "exp1_b1")["bold"] == ["Wireshark"]
    assert any("'logs'" in r and "not a skill or tool name" in r for r in ai.repairs)
    assert any("'scripts'" in r for r in ai.repairs)
