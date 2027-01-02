"""The skills block is capped at skills.max_lines rendered lines (Calibri), and the pairing
rule protects only tool items, never concept items such as "Data Privacy Policy".

Skill names are generic, not personal data. The last test runs a made-up SOC posting and master
resume with saved fake AI answers (tests/golden/soc_posting_run.json), so nothing is sent.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _master(skills, bullets=()):
    from resume_forge.convert import build_tools_index
    m = {"header": ["Alex Rivera"], "summary": [],
         "skills": [{"id": sid, "label": label, "items": list(items)} for sid, label, items in skills],
         "experience": [{"id": "exp1", "title": "T", "company": "C", "location": "", "dates": "",
                         "bullets": [{"id": f"exp1_b{i}", "text": t} for i, t in enumerate(bullets, 1)]}],
         "projects": [], "certifications": [], "education": []}
    m["tools"] = build_tools_index(m)
    return m


# ------------------------------------------------------------ tools vs concepts

@pytest.mark.parametrize("term", ["Wazuh", "Active Directory", "TCP/IP", "pytest", "Windows 11", "Atomic Red Team",
                                  "Microsoft Entra ID", "PostgreSQL", "GitHub Actions", "NIST CSF"])
def test_tool_names(term):
    from resume_forge.convert import is_tool_term
    assert is_tool_term(term)


@pytest.mark.parametrize("term", ["Data Privacy Policy", "Prompt Safety Awareness", "Defense in Depth",
                                  "Root Cause Analysis", "Incident Triage", "Least Privilege", "Port Scanning",
                                  "Chatbot Answer Review", "Threat Intel Tools", "Linux Hardening"])
def test_concept_names(term):
    from resume_forge.convert import is_tool_term
    assert not is_tool_term(term)


def test_pairing_protects_tools_but_not_concepts():
    """A project bullet that says "Data Privacy Policy" does not protect the concept item;
    a bullet naming Wazuh still protects the item that lists Wazuh."""
    from resume_forge.tailor import protected_items
    bullet = "Co-wrote a Data Privacy Policy for a bakery chain and monitored alerts in Wazuh."
    m = _master([("sk1", "Security Operations", ["SIEM Monitoring (Splunk, Wazuh)", "Incident Triage"]),
                 ("sk5", "AI Tools & Privacy", ["Data Privacy Policy", "Prompt Safety Awareness"])],
                [bullet])
    prot = protected_items(m, [bullet])
    assert ("sk1", "SIEM Monitoring (Splunk, Wazuh)") in prot
    assert ("sk5", "Data Privacy Policy") not in prot


def test_concept_category_can_be_dropped_by_the_category_limit():
    """With the concept no longer protected, the category limit may drop its category."""
    from resume_forge.selection import make_selection
    from resume_forge.tailor import build_skills
    bullet = "Co-wrote a Data Privacy Policy for a bakery chain and monitored alerts in Wazuh."
    skills = [("sk1", "Security Operations", ["SIEM Monitoring (Splunk, Wazuh)", "Incident Triage"]),
              ("sk2", "Networking", ["TCP/IP", "DNS"]),
              ("sk5", "AI Tools & Privacy", ["Data Privacy Policy", "Prompt Safety Awareness"])]
    m = _master(skills, [bullet])
    sel = make_selection(m, {"skills": {"max_categories": 2, "min_items_kept_ratio": 0.5}})
    ai = [{"id": sid, "label": lab, "items": list(it), "rank": n} for n, (sid, lab, it) in enumerate(skills, 1)]
    out, _ = build_skills(m, ai, sel, [bullet], [])
    assert "sk5" not in [s["id"] for s in out]


def test_category_term_protects_the_item_named_for_it():
    """"scripting languages" lists Python: the item named Python is protected, not an item in
    another category that only mentions Python in its parentheses."""
    from resume_forge.jdmatch import JDMatcher, skill_relevance
    m = _master([("sk5", "AI Tools & Privacy", ["LLM API Scripting (Python)", "Data Privacy Policy"]),
                 ("sk8", "Development & Tools", ["Python (pandas, pytest, Web Scraping)", "Bash"])])
    matcher = JDMatcher(categories={"scripting languages": ["Python", "Bash"]})
    req = {"required_skills": ["scripting languages"], "preferred_skills": [], "duties": []}
    kept = [{"id": s["id"], "items": list(s["items"])} for s in m["skills"]]
    protected, _ = skill_relevance(m, req, matcher, kept)
    assert ("sk8", "Python (pandas, pytest, Web Scraping)") in protected
    assert ("sk5", "LLM API Scripting (Python)") not in protected


# ------------------------------------------------------------------ line cap

LONG = ["Alpha Item Number One Long", "Beta Item Number Two Long", "Gamma Item Number Three Long",
        "Delta Item Number Four Long", "Epsilon Item Number Five Long", "Zeta Item Number Six Long",
        "Eta Item Number Seven Long", "Theta Item Number Eight Long", "Iota Item Number Nine Long"]


def _cap_case(max_lines, scores=None, jd=None, always=()):
    from resume_forge.selection import make_selection
    from resume_forge.tailor import build_skills
    skills = [(f"sk{i}", f"Category {i}", [f"{w} {i}" for w in LONG]) for i in range(1, 9)]
    m = _master(skills)
    sel = make_selection(m, {"skills": {"max_categories": 8, "min_items_kept_ratio": 0.7, "max_lines": max_lines,
                                        "always_keep_categories": list(always)}})
    ai = [{"id": sid, "label": lab, "items": list(it), "rank": n} for n, (sid, lab, it) in enumerate(skills, 1)]
    notes: list[str] = []
    out, _ = build_skills(m, ai, sel, [], notes, jd_protected=jd or {}, jd_scores=scores or {})
    return out, notes, sel


def test_block_lines_counts_every_category():
    from resume_forge.build import Settings
    from resume_forge.measure import skill_block_lines, skill_lines
    cats = [{"label": "Networking", "items": ["TCP/IP", "DNS"]}, {"label": "Cloud", "items": LONG}]
    s = Settings()
    assert skill_block_lines(cats, s) == sum(skill_lines(c["label"], c["items"], s) for c in cats)


def test_block_is_capped_dropping_categories_the_jd_does_not_ask_for_first():
    from resume_forge.build import Settings
    from resume_forge.measure import skill_block_lines
    jd = {("sk1", f"{LONG[0]} 1"): ["req a"], ("sk2", f"{LONG[0]} 2"): ["req b"], ("sk3", f"{LONG[0]} 3"): ["req c"]}
    scores = {k: 1.0 for k in jd}
    scores[("sk4", f"{LONG[3]} 4")] = 0.5                    # some JD relevance, but nothing it asks for
    out, notes, sel = _cap_case(9, scores, jd, always=["Category 8"])
    ids = [s["id"] for s in out]
    assert skill_block_lines(out, Settings()) <= 9, notes
    assert {"sk1", "sk2", "sk3", "sk8"} <= set(ids)          # JD-asked and always-kept stay
    assert len(ids) == sel.min_categories                    # categories go down to the minimum, no further
    assert "sk4" in ids                                      # the most relevant of the unasked ones is last to go
    assert "sk7" not in ids and "sk6" not in ids             # dropped first: the JD does not ask for them
    assert any("9 lines" in n for n in notes)


def test_cap_never_removes_jd_items_but_bullet_tools_give_way():
    """Over the cap a tool named in a shown bullet may leave Skills (reported); an item the JD
    asks for never does, even if the cap is then missed."""
    from resume_forge.build import Settings
    from resume_forge.measure import skill_block_lines
    from resume_forge.selection import make_selection
    from resume_forge.tailor import build_skills
    tools = ["Wazuh", "Splunk", "Sysmon", "Wireshark", "Nessus", "Nmap", "Metasploit", "Burp Suite"]
    asked = [f"{w} Concept Practice" for w in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta")]
    skills = [("sk1", "Security Operations", asked + tools)] + \
        [(f"sk{i}", f"Category {i}", [f"{w} {i}" for w in LONG[:3]]) for i in range(2, 7)]
    bullet = "Monitored " + ", ".join(tools) + " alerts for the team."
    m = _master(skills, [bullet])
    sel = make_selection(m, {"skills": {"max_categories": 8, "min_items_kept_ratio": 0.3, "max_lines": 6}})
    ai = [{"id": sid, "label": lab, "items": list(it), "rank": n} for n, (sid, lab, it) in enumerate(skills, 1)]
    jd = {("sk1", a): ["req"] for a in asked} | {(f"sk{i}", f"{LONG[0]} {i}"): ["req"] for i in range(2, 7)}
    notes: list[str] = []
    out, prot = build_skills(m, ai, sel, [bullet], notes, jd_protected=jd, jd_scores={k: 1.0 for k in jd})
    sk1 = next(s for s in out if s["id"] == "sk1")["items"]
    assert all(a in sk1 for a in asked), notes                # JD-asked items all stay
    assert any(t not in sk1 for t in tools), notes            # some bullet tools gave way
    assert any(n.startswith("Left out of Skills") for n in notes)
    assert all(tuple(p) in {("sk1", i) for i in sk1} for p in prot if p[0] == "sk1")  # never checked as missing
    assert skill_block_lines(out, Settings()) >= 6


def test_cap_then_trims_least_relevant_unprotected_items():
    from resume_forge.build import Settings
    from resume_forge.measure import skill_block_lines
    # every category is asked for, so items go instead; the least relevant first
    jd = {(f"sk{i}", f"{LONG[0]} {i}"): ["req"] for i in range(1, 9)}
    scores = {(f"sk{i}", f"{w} {i}"): (0.9 if w == LONG[1] else 0.0) for i in range(1, 9) for w in LONG}
    scores.update({k: 1.0 for k in jd})
    out, notes, _ = _cap_case(9, scores, jd)
    assert skill_block_lines(out, Settings()) <= 9, notes
    for s in out:
        assert f"{LONG[0]} {s['id'][2:]}" in s["items"]       # protected items stay
    kept_beta = sum(f"{LONG[1]} {s['id'][2:]}" in s["items"] for s in out)
    kept_iota = sum(f"{LONG[8]} {s['id'][2:]}" in s["items"] for s in out)
    assert kept_beta >= kept_iota                             # more relevant items outlast the rest


def test_block_under_the_cap_is_left_alone():
    out, notes, _ = _cap_case(100)
    assert len(out) == 8 and not any("lines" in n and "cap" in n for n in notes)


def test_final_check_flags_a_block_over_the_cap():
    from resume_forge.build import Settings
    from resume_forge.verify import skills_block_problem
    cats = [{"label": f"Category {i}", "items": LONG} for i in range(6)]
    assert "skills block" in skills_block_problem(cats, Settings(), 9)
    assert skills_block_problem(cats[:1], Settings(), 9) is None


# ------------------------------------------------------------- a whole run

def _sample_soc_inputs():
    """(config, master, posting, AI): a made-up run saved in tests/golden, with fake AI answers."""
    from test_regressions import FakeClient
    from resume_forge.cli import load_config
    run = json.loads((ROOT / "tests" / "golden" / "soc_posting_run.json").read_text(encoding="utf-8"))
    cfg = load_config(ROOT / "config.example.yaml")
    cfg.update(cache=False, critic_pass=False, spec_file=str(ROOT / cfg["spec_file"]))
    return cfg, run["master"], run["posting"], FakeClient(run["answer"], extraction=run["extraction"])


def test_sample_soc_posting_run_drops_data_privacy_and_caps_skills(tmp_path):
    cfg, master, jd, client = _sample_soc_inputs()
    from resume_forge.build import Settings
    from resume_forge.measure import skill_block_lines
    from resume_forge.selection import make_selection
    from resume_forge.tailor import build_plan, run_ai
    sel = make_selection(master, cfg)
    ai = run_ai(master, jd, cfg, client, str(tmp_path), "test", "off", sel)
    plan = build_plan(master, ai, "off", ai.job.text, sel)
    labels = [s["label"] for s in plan["skills"]]
    assert "AI Tools & Privacy" not in labels, ai.notes
    # 9 is the cap, but items the JD asks for are never removed for it; on this run that
    # leaves 12 lines (was 20). The report says why the cap was missed.
    assert skill_block_lines(plan["skills"], Settings()) <= 12, ai.notes
    shown = {(s["id"], i) for s in plan["skills"] for i in s["items"]}
    assert all((sid, item) in shown for sid, item, _ in plan["jd_protected_skills"])
    assert any(n.startswith("The Skills block is still") for n in ai.notes)
