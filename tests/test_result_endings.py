"""A true result at the end of a line (", reducing ...") may be joined with "and reduced ...", and is
never cut. The second check also reads the summary. Made-up data and a fake AI."""
from __future__ import annotations

import copy
import json

import pytest

from resume_forge import rules
from resume_forge.improve import PlanScorer, improve
from resume_forge.rules import ING_TAILS, past_of
from resume_forge.validators import check_bullet, restructured_ending
from steps import step_of
from test_improve import MASTER, FakeAI, make_plan, text_of
from test_regressions import checked, CFG, JD, FakeClient, keep_all_answer, make_master, master_text, set_text

SOURCE = "Utilized Intune to push security patches and BitLocker settings to 200 laptops, reducing the number of overdue patches each month."
JOINED = "Used Intune to push security patches and BitLocker settings to 200 laptops and reduced the number of overdue patches each month."
CUT = "Used Intune to push security patches and BitLocker settings to 200 laptops."
TOOLS = ["Intune", "BitLocker"]


def problems(text, source=SOURCE):
    return check_bullet(text, source, tools=TOOLS)


def test_joining_the_result_passes_every_truth_check():
    assert problems(JOINED) == []


@pytest.mark.parametrize("text", [
    CUT,
    JOINED.replace(" overdue", ""),                                     # a word of the result is gone
    JOINED.replace(" each month", ""),
    JOINED.replace("security ", ""),                                    # a word before it is gone
    JOINED.replace("200 ", ""),
    JOINED.replace("and reduced", "to reduce"),                         # a result is not a purpose
    JOINED.replace("and reduced", "and lowered"),
])
def test_the_comma_may_go_only_when_nothing_else_does(text):
    assert any(p.startswith("V8: commas") for p in problems(text)), text


def test_another_comma_is_not_covered():
    source = "Tuned Splunk alerts for phishing, malware, and logins across 5 small offices, reducing the number of false alarms."
    good = source.replace(", reducing", " and reduced")
    assert problems(good, source) == []
    assert any("V8" in p for p in problems(good.replace("phishing,", "phishing"), source))


def test_a_line_without_such_an_ending_keeps_its_commas():
    source = "Reviewed 40 phishing alerts each week, and reduced the number of open cases for the night team."
    assert restructured_ending(source.replace("week,", "week"), source) is None
    assert any("V8" in p for p in problems(source.replace("week,", "week"), source))


def test_every_listed_ending_has_its_past_tense():
    assert {past_of(w) for w in ING_TAILS} == {
        "ensured", "improved", "enhanced", "increased", "reduced", "enabled", "strengthened", "drove", "boosted",
        "minimized", "maximized", "optimized", "facilitated", "contributed", "resulted", "allowed", "supported",
        "promoted", "bolstered", "elevated", "delivered", "provided"}


# ---------------------------------------------------------------- the improvement loop

def loop(answer):
    master, plan = copy.deepcopy(MASTER), make_plan()
    master["tools"] = [*master["tools"], *TOOLS]
    master["experience"][1]["bullets"][0]["text"] = SOURCE
    plan["experience"][1]["bullets"][0].update(text=SOURCE.replace("Utilized", "Used"), master=SOURCE, action="light_edit")
    ai = FakeAI({"exp2_b1": answer})
    return improve(plan, master, PlanScorer(master, {}, JD), ai, target=100, max_rounds=1), ai


def test_improve_keeps_the_joined_result():
    r, ai = loop(JOINED)
    assert text_of(r.plan, "exp2_b1") == JOINED
    change = next(c for c in r.kept() if c.bid == "exp2_b1")
    assert change.by == "AI" and change.gain > 0
    sent = next(i for i in ai.payloads[0]["items"] if i["id"] == "exp2_b1")
    assert "keep the whole result ('and reduced ...')" in " ".join(sent["problems"])


@pytest.mark.parametrize("text", [
    CUT,
    "Used Intune to push security patches, BitLocker settings, to 200 laptops for the office staff.",       # as many commas
    JOINED.replace("reduced the number of overdue patches each month", "reduced overdue patches, each month"),
])
def test_improve_never_cuts_a_result(text):
    r, _ = loop(text)
    assert text_of(r.plan, "exp2_b1") == SOURCE.replace("Utilized", "Used")
    assert any(x.bid == "exp2_b1" and "cuts the result" in x.why for rd in r.rounds for x in rd.rejected)


def test_improve_is_told_to_join_and_not_to_cut():
    text = " ".join(rules.IMPROVE_PROMPT.split())
    assert "never cut or shorten it" in text and '"and" and the past tense' in text
    before, after = ("Moved 40 sites to a new firewall, reducing the number of open ports.",
                     "Moved 40 sites to a new firewall and reduced the number of open ports.")
    assert before in text and after in text and restructured_ending(after, before) == before


# ---------------------------------------------------------------- the second check and the summary

OWN = "Security analyst with two years of help desk and monitoring experience."
WRITTEN = ["Security analyst with two years of monitoring experience, using Splunk for alert triage."]


def tailored(tmp_path, critic=None, own=OWN, edit=False, written=WRITTEN):
    from resume_forge.selection import make_selection
    from resume_forge.tailor import build_plan, run_ai
    master = make_master()
    master["summary"] = [{"id": "sum1", "text": own}] if own else []
    answer = {**keep_all_answer(master), "summary": written}
    if edit:
        set_text(answer, "exp1_b4", master_text(master, "exp1_b4").replace("Analyzed", "Investigated", 1))
    cfg = copy.deepcopy(checked(CFG))
    sel, client = make_selection(master, cfg), FakeClient(answer, critic)
    ai = run_ai(master, JD, cfg, client, str(tmp_path / "logs"), "test", "on", sel)
    sent = [json.loads(r["messages"][1]["content"]) for r in client.requests
            if step_of(r) == "critic"]
    return ai, build_plan(master, ai, "on", ai.job.text, sel), sent, master


def test_the_summary_is_in_the_second_check(tmp_path):
    ai, plan, sent, master = tailored(tmp_path)
    [item] = sent[0]["items"]
    assert (item["id"], item["master"], item["edited"]) == ("summary", OWN, WRITTEN[0])
    assert master_text(master, "exp1_b1") in item["facts"] and master["experience"][0]["title"] in item["facts"]
    assert not any(e["company"] in f for e in master["experience"] for f in item["facts"])
    assert ai.critic_status == "ran on the summary" and plan["summary"] == WRITTEN


def test_it_goes_with_the_edited_bullets(tmp_path):
    ai, _, sent, _ = tailored(tmp_path, edit=True)
    assert [i["id"] for i in sent[0]["items"]] == ["exp1_b4", "summary"] and len(sent) == 1
    assert ai.critic_status == "ran on 1 edited bullet(s) and the summary"


def test_a_flagged_summary_falls_back_to_the_master(tmp_path):
    from resume_forge.scoring.gate import truth_gate
    flag = {"flags": [{"id": "summary", "problem": "changed meaning", "detail": "test flag"}]}
    ai, plan, _, master = tailored(tmp_path, flag)
    assert plan["summary"] == [OWN] and ai.critic_flags == ["summary: changed meaning (test flag)"]
    assert truth_gate(plan, master, CFG, critic_flags=ai.critic_flags).passed
    plan["summary"] = WRITTEN
    assert any("the summary still shows AI text" in f for f in truth_gate(plan, master, CFG, critic_flags=ai.critic_flags).failures)


def test_a_flagged_summary_with_no_master_summary_is_left_out(tmp_path):
    ai, plan, _, _ = tailored(tmp_path, {"flags": [{"id": "summary", "problem": "changed meaning", "detail": ""}]}, own="")
    assert plan["summary"] == [] and any("left out" in n for n in ai.notes)


def test_the_masters_own_summary_is_not_sent(tmp_path):
    ai, _, sent, _ = tailored(tmp_path, written=[OWN])
    assert sent == [] and ai.critic_status.startswith("not called")
