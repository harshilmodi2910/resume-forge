"""Approved verb synonyms (spec 9.3) and the made-up sample resume's openers.

"Wrote" may become Developed, Built or Created. A verb that starts a third shown bullet is
swapped by code for an approved synonym (spec 8.1, V17). The sample resume starts at most two
bullets with any verb, so it passes the truth check with master text alone."""
from __future__ import annotations

from collections import Counter

from resume_forge.validators import VERB_SYNONYMS, check_bullet, equal_verb, first_verb


def test_wrote_has_equal_strength_synonyms():
    assert VERB_SYNONYMS["wrote"] == ["developed", "built", "created"]
    assert all(equal_verb("wrote", v) for v in ("developed", "built", "created"))
    assert not equal_verb("wrote", "led")


def test_v6_accepts_wrote_to_developed():
    src = "Wrote PowerShell scripts to pull disabled Active Directory accounts for monthly access reviews."
    new = src.replace("Wrote", "Developed", 1)
    assert not [f for f in check_bullet(new, src, tools=["PowerShell"]) if f.startswith("V6")]


def _row(bid, text, rank):
    return {"id": bid, "text": text, "master": text, "action": "keep", "bold": [], "rank": rank, "pos": 0,
            "merged_from": []}


def test_third_wrote_is_swapped_by_code():
    from resume_forge.tailor import fix_verb_repetition
    plan = {"experience": [{"id": "exp1", "bullets": [
                _row("exp1_b1", "Wrote PowerShell scripts to pull stale group memberships for monthly reviews.", 1),
                _row("exp1_b2", "Wrote KQL queries and a workbook to map attacker IP addresses by country.", 2)]}],
            "projects": [{"id": "proj1", "selected": True, "bullets": [
                _row("proj1_b1", "Wrote a Python script that sorts saved newsletters by sender.", 9)]}]}
    notes: list[str] = []
    fix_verb_repetition(plan, notes)
    texts = [b["text"] for e in plan["experience"] + plan["projects"] for b in e["bullets"]]
    assert texts[2].startswith("Developed a Python script")          # the lowest-ranked one
    assert sum(t.startswith("Wrote") for t in texts) == 2
    assert any("instead of 'wrote'" in n for n in notes)


def test_sample_resume_starts_at_most_two_bullets_with_any_verb(sample_master):
    bullets = [b["text"] for e in sample_master["experience"] + sample_master["projects"] for b in e["bullets"]]
    counts = Counter(first_verb(t) for t in bullets)
    assert counts["wrote"] == 2
    assert max(counts.values()) <= 2, counts.most_common(3)


def test_sample_resume_passes_the_truth_gate_on_its_own(sample_master):
    """Every bullet shown as master text, no AI: no V17 swap is needed and the gate passes."""
    from resume_forge.scoring.gate import truth_gate
    from resume_forge.selection import make_selection
    from resume_forge.tailor import AIResult, build_plan
    sel = make_selection(sample_master, {"projects": {"total": len(sample_master["projects"])}})
    ai = AIResult(summary=[], skills=[], bullets={}, meta={})
    plan = build_plan(sample_master, ai, "off", "", sel)
    assert all(p["selected"] for p in plan["projects"])
    assert not [n for n in ai.notes if n.startswith("V17")]
    gate = truth_gate(plan, sample_master, {})
    assert gate.passed, gate.failures


# ------------------------------------------------------------------ Utilized -> Used

UTILIZED = "Utilized Intune to push 12 security patches and BitLocker settings to 200 laptops for the IT team."


def _improve(text, answer=None):
    """One made-up bullet through the improvement loop. Returns (result, what the AI was sent)."""
    import copy
    from resume_forge.improve import improve
    import test_improve as t
    master = copy.deepcopy(t.MASTER)
    master["experience"][0]["bullets"][3]["text"] = text
    master["tools"] = [*master["tools"], "Intune", "BitLocker"]
    plan = t.make_plan()
    row = plan["experience"][0]["bullets"][3]
    row["text"] = row["master"] = text
    scorer = t.PlanScorer(master, {}, t.JD)
    sent = []

    def ask(payload):
        sent.extend(copy.deepcopy(payload["items"]))
        return {row["id"]: answer} if answer else {}
    return improve(plan, master, scorer, ask, target=100), [i for i in sent if i["id"] == row["id"]]


def test_used_is_the_only_synonym_for_utilized():
    assert VERB_SYNONYMS["utilized"] == ["used"]
    assert not [f for f in check_bullet(UTILIZED.replace("Utilized", "Used"), UTILIZED, tools=["Intune"])
                if f.startswith("V6")]
    assert not equal_verb("utilized", "deployed") and not equal_verb("used", "utilized")


def test_a_utilized_bullet_is_improved_to_used_without_the_ai():
    r, sent = _improve(UTILIZED)
    kept = [c for c in r.kept() if c.old == UTILIZED]
    assert [(c.new, c.by) for c in kept] == [(UTILIZED.replace("Utilized", "Used"), "code")]
    assert kept[0].gain > 0 and sent == []


def test_a_utilized_bullet_with_another_problem_goes_to_the_ai_as_used():
    """The AI is told to keep the first word, so it must get the line with the approved one."""
    text = "Utilized Intune to push 12 security patches to 200 laptops, and the settings were checked by hand."
    fixed = "Used Intune to push 12 security patches to 200 laptops, and checked the settings by hand."
    r, sent = _improve(text, fixed)
    assert sent[0]["current"].startswith("Used Intune") and sent[0]["master"] == text
    assert not any("utilized" in p for p in sent[0]["problems"])
    assert any(c.new == fixed for c in r.kept())


def test_used_scores_as_an_action_verb_like_utilized():
    from resume_forge.scoring.quality import _is_action
    assert _is_action("utilized") and _is_action("used")
