"""The honest improvement loop (v2 plan, Section 6). Made-up data and a fake AI.

The loop runs only when Layer A is below the target. It sends the AI only the bullets with a
deduction wording can fix, with their lost-point reasons. Every returned line must pass the
truth checks, raise Layer A and keep Layer B. It stops after max_rounds or when a round gains
less than min_gain. Ownership words (Supported, Assisted, Contributed) are never upgraded.
"""
from __future__ import annotations

import copy
import json

import pytest

from resume_forge.improve import PlanScorer, improve

JD = "SOC analyst: Splunk, phishing triage, Windows servers, firewall rules, help desk."

B = {
    "exp1_b1": "Reviewed 40 phishing alerts each week in a robust Splunk workflow and escalated 6 confirmed "
               "incidents to senior analysts.",
    "exp1_b2": "Analyzed 12 Windows servers each week, and the findings were documented in a shared report for "
               "the network team.",
    "exp1_b3": "Supported 300 users with password resets and account unlocks, and the requests were tracked in "
               "the help desk queue.",
    "exp1_b4": "Analyzed 8 firewall rule changes each month and flagged 2 risky rules for the senior network "
               "engineer.",
    "exp2_b1": "Assisted the network team with 15 switch upgrades across 3 office sites during planned weekend "
               "maintenance windows.",
    "exp2_b2": "Responsible for patching 20 laptops each month and recording 4 recurring update failures in the "
               "IT tracker.",
    "proj1_b1": "Built a home lab with Wazuh and Sysmon to practice detection rules and document alert triage "
                "steps.",
}
FIXED_B1 = ("Reviewed 40 phishing alerts each week in a Splunk workflow and escalated 6 confirmed incidents to "
            "senior analysts.")
FIXED_B2 = ("Analyzed 12 Windows servers each week, and documented the findings in a shared report for the "
            "network team.")
FIXED_B3 = ("Supported 300 users with password resets and account unlocks, and tracked the requests in the "
            "help desk queue.")

MASTER = {
    "header": ["Alex Rivera", "Austin, TX | alex.rivera@example.com | (555) 010-0199"],
    "experience": [
        {"id": "exp1", "title": "Network Analyst", "company": "Example Co", "dates": "Jan 2024 - Aug 2024",
         "bullets": [{"id": k, "text": B[k]} for k in ("exp1_b1", "exp1_b2", "exp1_b3", "exp1_b4")]},
        {"id": "exp2", "title": "IT Support Technician", "company": "Sample Inc", "dates": "Sep 2022 - Dec 2023",
         "bullets": [{"id": k, "text": B[k]} for k in ("exp2_b1", "exp2_b2")]}],
    "projects": [{"id": "proj1", "name": "Home SOC Lab | Wazuh, Sysmon", "dates": "Mar 2024",
                  "bullets": [{"id": "proj1_b1", "text": B["proj1_b1"]}]}],
    "skills": [{"id": "sk1", "label": "Tools", "items": ["Splunk", "Wazuh", "Sysmon"]}],
    "tools": ["Splunk", "Wazuh", "Sysmon", "Wireshark"],
    "certifications": [], "education": ["Bachelor of Science in Information Technology | May 2022"],
    "other_sections": [],
}


def make_plan():
    def rows(e):
        return [{"id": b["id"], "text": b["text"], "master": b["text"], "action": "keep", "bold": [],
                 "merged_from": [], "rank": n, "pos": n} for n, b in enumerate(e["bullets"])]
    return {
        "header": list(MASTER["header"]), "headings": {}, "summary": [],
        "experience": [{**{k: e[k] for k in ("id", "title", "company", "dates")}, "bullets": rows(e)}
                       for e in MASTER["experience"]],
        "projects": [{**{k: p[k] for k in ("id", "name", "dates")}, "bullets": rows(p), "selected": True}
                     for p in MASTER["projects"]],
        "skills": [], "certifications": [], "education": list(MASTER["education"]), "other_sections": [],
    }


def text_of(plan, bid):
    return next(b["text"] for e in plan["experience"] + plan["projects"] for b in e["bullets"] if b["id"] == bid)


class FakeAI:
    """Answers from a table, one table per round; records every payload it gets."""

    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.payloads = []

    def __call__(self, payload):
        self.payloads.append(copy.deepcopy(payload))
        table = self.rounds[min(len(self.payloads), len(self.rounds)) - 1] if self.rounds else {}
        return {i["id"]: table.get(i["id"], i["current"]) for i in payload["items"]}


class Scorer(PlanScorer):
    def __init__(self, match=None, render_problems=()):
        super().__init__(MASTER, {}, JD, requirements=None)
        self._match = match
        self.render_problems = list(render_problems)
        self.renders = 0

    def match(self, plan):
        return self._match(plan) if self._match else None

    def render(self, plan):
        self.renders += 1
        return plan, list(self.render_problems)


def run(ai, scorer=None, target=100, **kw):
    scorer = scorer or Scorer()
    return improve(make_plan(), MASTER, scorer, ai, target=target, **kw)


def start_score():
    return Scorer().quality(make_plan()).score


# ------------------------------------------------------------------ when it runs

def test_no_run_at_or_above_the_target():
    ai = FakeAI()
    r = run(ai, target=start_score())
    assert not r.triggered and ai.payloads == []
    assert "not run" in "\n".join(r.report_lines())


def test_layer_c_fail_is_only_reported_and_does_not_trigger():
    ai = FakeAI()
    r = run(ai, target=start_score(), layer_c_fails=["Tables: 1 table found"])
    assert not r.triggered and ai.payloads == []
    text = "\n".join(r.report_lines())
    assert "Tables: 1 table found" in text and "only reported" in text


# ------------------------------------------------------------------ what is sent

def test_only_affected_bullets_and_their_reasons_are_sent():
    ai = FakeAI({})
    run(ai, max_rounds=1)
    items = ai.payloads[0]["items"]
    assert set(ai.payloads[0]) == {"items"}
    assert {i["id"] for i in items} == {"exp1_b1", "exp1_b2", "exp1_b3"}
    for i in items:
        assert set(i) == {"id", "master", "current", "problems"} and i["problems"]
    b1 = next(i for i in items if i["id"] == "exp1_b1")
    assert any("robust" in p for p in b1["problems"])
    assert JD not in json.dumps(ai.payloads[0]) and "SOC analyst" not in json.dumps(ai.payloads[0])


def test_weak_and_duty_openers_are_never_sent():
    ai = FakeAI({})
    run(ai, max_rounds=1)
    sent = {i["id"] for i in ai.payloads[0]["items"]}
    assert "exp2_b1" not in sent          # Assisted: only the ownership deduction
    assert "exp2_b2" not in sent          # Responsible for: no approved verb replaces it


# ------------------------------------------------------------------ what is kept

def test_a_fix_that_raises_layer_a_is_kept_and_reported():
    r = run(FakeAI({"exp1_b1": FIXED_B1}), max_rounds=1)
    assert text_of(r.plan, "exp1_b1") == FIXED_B1
    kept = [c for rd in r.rounds for c in rd.kept]
    assert any(c.bid == "exp1_b1" and c.by == "AI" and c.gain > 0 for c in kept)
    assert r.end_score > r.start_score
    text = "\n".join(r.report_lines())
    assert "Consider updating your master with this wording" in text and FIXED_B1 in text
    row = next(b for e in r.plan["experience"] for b in e["bullets"] if b["id"] == "exp1_b1")
    assert row["action"] == "improved" and row["master"] == B["exp1_b1"]


def test_truth_failure_keeps_the_previous_line():
    bad = FIXED_B1.replace("each week", "each week in 2023")
    r = run(FakeAI({"exp1_b1": bad}), max_rounds=1)
    assert text_of(r.plan, "exp1_b1") == B["exp1_b1"]
    rej = [x for rd in r.rounds for x in rd.rejected if x.bid == "exp1_b1"]
    assert rej and "V3" in rej[0].why


def test_new_tool_is_rejected():
    bad = FIXED_B1.replace("Splunk workflow", "Splunk and Wireshark workflow")
    r = run(FakeAI({"exp1_b1": bad}), max_rounds=1)
    assert text_of(r.plan, "exp1_b1") == B["exp1_b1"]


@pytest.mark.parametrize("verb", ["Led", "Managed"])
def test_supported_never_becomes_a_stronger_verb(verb):
    upgraded = FIXED_B3.replace("Supported", verb)
    r = run(FakeAI({"exp1_b3": upgraded}), max_rounds=1)
    assert text_of(r.plan, "exp1_b3").startswith("Supported")
    rej = [x for rd in r.rounds for x in rd.rejected if x.bid == "exp1_b3"]
    assert rej and "ownership" in rej[0].why


def test_supported_bullet_may_still_lose_its_passive_wording():
    r = run(FakeAI({"exp1_b3": FIXED_B3}), max_rounds=1)
    assert text_of(r.plan, "exp1_b3") == FIXED_B3


def test_a_line_that_does_not_raise_layer_a_is_dropped():
    # passes the truth checks, but the passive wording (the deduction) is still there
    same = B["exp1_b2"].replace("each week", "every week")
    r = run(FakeAI({"exp1_b2": same}), max_rounds=1)
    assert text_of(r.plan, "exp1_b2") == B["exp1_b2"]
    rej = [x for rd in r.rounds for x in rd.rejected if x.bid == "exp1_b2"]
    assert rej and "Layer A" in rej[0].why


def test_a_line_that_lowers_layer_b_is_dropped():
    def match(plan):
        return 60.0 if "phishing" in text_of(plan, "exp1_b1") else 55.0
    no_term = FIXED_B1.replace("phishing alerts", "alerts")
    r = run(FakeAI({"exp1_b1": no_term}), scorer=Scorer(match=match), max_rounds=1)
    assert text_of(r.plan, "exp1_b1") == B["exp1_b1"]
    rej = [x for rd in r.rounds for x in rd.rejected if x.bid == "exp1_b1"]
    assert rej and "Layer B" in rej[0].why


def test_repeated_opener_is_swapped_by_code_with_an_approved_synonym():
    r = run(FakeAI({}), max_rounds=1)
    assert text_of(r.plan, "exp1_b4").startswith("Investigated 8 firewall rule changes")
    assert any(c.bid == "exp1_b4" and c.by == "code" for rd in r.rounds for c in rd.kept)


# ------------------------------------------------------------------ when it stops

def test_stops_after_max_rounds():
    ai = FakeAI({"exp1_b1": FIXED_B1}, {"exp1_b2": FIXED_B2}, {"exp1_b3": FIXED_B3})
    r = run(ai, max_rounds=2, min_gain=0.1)
    assert len(ai.payloads) == 2 and len(r.rounds) == 2
    assert text_of(r.plan, "exp1_b3") == B["exp1_b3"]


def test_stops_when_a_round_gains_too_little():
    ai = FakeAI({"exp1_b1": FIXED_B1}, {"exp1_b2": FIXED_B2})
    r = run(ai, max_rounds=2, min_gain=50)
    assert len(ai.payloads) == 1 and "less than 50" in r.stop_reason
    assert text_of(r.plan, "exp1_b1") == FIXED_B1        # the round's gains are kept


def test_round_is_undone_when_the_rebuilt_resume_fails_the_truth_gate():
    scorer = Scorer(render_problems=["the PDF has 3 pages"])
    r = run(FakeAI({"exp1_b1": FIXED_B1}), scorer=scorer, max_rounds=2)
    assert text_of(r.plan, "exp1_b1") == B["exp1_b1"]
    assert r.rounds[0].undone and "3 pages" in r.rounds[0].undone
    assert len(r.rounds) == 1           # no second round
    assert scorer.renders == 2          # the round's render, then one to put the files back


# ------------------------------------------------------------------ the honest report

def test_report_groups_what_cannot_be_fixed():
    r = run(FakeAI({"exp1_b1": FIXED_B1}), max_rounds=1, missing_terms=["Microsoft Sentinel"])
    text = "\n".join(r.report_lines())
    fact = text.split("Needs a fact from you")[1].split("Needs a skill you do not have")[0]
    assert "Home SOC Lab bullet 1 has no number or result. That can stay. Only if you know a true one, add it to your master." in fact
    assert "IT Support Technician bullet 2" in fact and "Responsible for" in fact
    skill = text.split("Needs a skill you do not have")[1].split("Not worth fixing")[0]
    assert "Microsoft Sentinel" in skill and "Learn it or skip this job." in skill
    small = text.split("Not worth fixing")[1]
    assert "IT Support Technician bullet 1" in small and "ownership" in small


# ------------------------------------------------------------------ wiring

def test_each_lost_point_names_its_rule():
    q = Scorer().quality(make_plan())
    rules = {(x.where, x.rule) for x in q.losses}
    assert ("exp1_b1", "banned") in rules and ("exp1_b2", "passive") in rules and ("exp2_b1", "weak") in rules
    assert all(x["rule"] for x in q.to_dict()["lost_points"])


def test_config_defaults_and_flag():
    from resume_forge.cli import DEFAULTS, ai_steps
    assert DEFAULTS["improve"] == {"enabled": True, "target": 85, "max_rounds": 2, "min_gain": 1}
    assert "improve" in ai_steps({"improve": {"enabled": True}})
    assert "improve" not in ai_steps({"improve": {"enabled": False}})


def test_improve_step_uses_the_tailoring_providers_unless_set():
    from resume_forge.llm import resolve_providers
    cfg = {"providers": {"a": {"base_url": "https://a.example", "model": "m1", "api_key_env": "A_KEY"},
                         "b": {"base_url": "https://b.example", "model": "m2", "api_key_env": "B_KEY"}},
           "roles": {"tailoring": ["b", "a"]}}
    assert resolve_providers(cfg)[1]["improve"] == ["b", "a"]
    cfg["roles"]["improve"] = ["a"]
    assert resolve_providers(cfg)[1]["improve"] == ["a"]


def test_no_improve_flag_is_accepted(capsys):
    from resume_forge.cli import main
    with pytest.raises(SystemExit):
        main(["tailor", "--help"])
    assert "--no-improve" in capsys.readouterr().out


def test_diff_marks_loop_changes(tmp_path):
    from resume_forge.report import write_diff
    r = run(FakeAI({"exp1_b1": FIXED_B1}), max_rounds=1)
    text = write_diff(tmp_path / "x_diff.md", r.plan).read_text(encoding="utf-8")
    assert "| exp1_b1 | improved |" in text and "improved (improvement loop" in text


def test_missing_growth_signal_needs_a_fact_not_a_small_fix():
    r = run(FakeAI({}), max_rounds=1)
    text = "\n".join(r.report_lines())
    fact = text.split("Needs a fact from you")[1].split("Needs a skill you do not have")[0]
    small = text.split("Not worth fixing")[1]
    growth = [x for x in Scorer().quality(make_plan()).losses if x.category == "range"]
    assert growth
    for x in growth:
        assert x.reason[1:] in fact and x.reason[1:] not in small
    assert "If you have a real example, add it to your master." in fact
