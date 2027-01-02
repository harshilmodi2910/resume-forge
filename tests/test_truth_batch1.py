"""Batch 1 truth checks: number words, multiples and dates (H1), new names (H2),
invented results (H3), and aliases with the English-lookalike case rule (M1).

The word lists come from config.example.yaml (the committed copy of the candidate's
truth: block), so these tests check the real lists, not copies. Everything else here is
made up.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from test_regressions import JD, make_master, master_text

ROOT = Path(__file__).resolve().parents[1]


def truth_rules(**over):
    from resume_forge.validators import TruthRules
    block = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))["truth"]
    block.update(over)
    return TruthRules.from_cfg({"truth": block})


def run(text: str, source: str, *, tools=None, merged=(), truth=None) -> list[str]:
    from resume_forge.validators import EditPolicy, check_bullet
    return check_bullet(text, source, merged=list(merged), tools=tools if tools is not None else make_master()["tools"],
                        jd=JD, policy=EditPolicy(min_similarity=0.6, max_new_words=6),
                        truth=truth if truth is not None else truth_rules())


def codes(fails: list[str]) -> set[str]:
    return {f.split(":")[0] for f in fails}


def src(bid: str) -> str:
    return master_text(make_master(), bid)


SCAN_WORDS = ("Conducted Nessus scans of two school networks each term, "
              "listing missing patches for the technicians.")


# ------------------------------------------------------------------ H1 numbers and dates

def test_number_word_changed_is_a_new_number():
    """'two subnets' becomes 'three subnets': a new count, so V3 fails."""
    assert "V3" in codes(run(SCAN_WORDS.replace("two", "three"), SCAN_WORDS))


def test_number_word_to_digit_is_the_same_number():
    """'two' becomes '2': the same fact, so neither V3 nor V5 fails."""
    fails = run(SCAN_WORDS.replace("two", "2"), SCAN_WORDS)
    assert not {"V3", "V5"} & codes(fails), fails


def test_dropped_number_word_is_a_lost_detail():
    """The master says 'two'; a rewrite that drops the count fails V5, as a dropped digit would."""
    assert "V5" in codes(run(SCAN_WORDS.replace("of two school networks", "of school networks"),
                             SCAN_WORDS))


@pytest.mark.parametrize("added", ["doubled", "twice", "halved"])
def test_added_multiplier_is_a_new_number(added):
    base = src("exp1_b2")
    text = base.replace("who installed them.", f"who {added} them.") if added != "twice" \
        else base.replace("Nmap scans", "Nmap scans twice")
    assert text != base
    assert "V3" in codes(run(text, base))


@pytest.mark.parametrize("added", ["in March", "in Q3", "in 2024"])
def test_added_date_is_a_new_fact(added):
    base = src("exp1_b2")
    text = base.replace("Nmap scans", f"Nmap scans {added}")
    assert text != base
    assert "V3" in codes(run(text, base))


def test_lowercase_may_is_not_a_date():
    base = src("exp1_b2")
    text = base.replace("who installed them.", "so they may be installed.")
    assert text != base
    assert "V3" not in codes(run(text, base))


# ------------------------------------------------------------------ H2 new names

@pytest.mark.parametrize("name", ["CrowdStrike", "SentinelOne"])
def test_added_product_name_fails_v4(name):
    base = src("exp1_b4")
    text = base.replace("in Splunk", f"in Splunk and {name}")
    assert "V4" in codes(run(text, base))


def test_first_word_and_words_already_in_the_line_are_not_names():
    base = src("exp1_b1")
    text = "Monitored Network traffic" + base[len("Monitored network traffic"):]
    assert "V4" not in codes(run(text, base))


def test_name_from_a_merged_line_is_allowed():
    base, other = src("exp1_b4"), src("exp1_b3")
    text = base.replace("in Splunk", "in Splunk and Burp Suite")
    assert "V4" not in codes(run(text, base, merged=[other]))


# ------------------------------------------------------------------ H3 invented results

def test_added_result_word_at_the_end_fails_v19():
    base = src("exp1_b2")
    text = base.replace("installed them.", "installed them, which reduced exposure.")
    assert "V19" in codes(run(text, base))


def test_added_result_word_mid_line_fails_v19():
    base = src("exp1_b2")
    text = base.replace("Nmap scans", "Nmap scans that improved coverage")
    assert "V19" in codes(run(text, base))


TUNING = ("Tuned Splunk correlation rules to cut false positives across 3 shifts, reducing analyst alert fatigue "
          "for the SOC team.")


def test_result_word_of_the_same_family_as_the_master_passes():
    text = TUNING.replace("reducing analyst alert fatigue", "reduced analyst alert fatigue")
    assert "V19" not in codes(run(text, TUNING))


def test_different_result_than_the_master_fails_v19():
    text = TUNING.replace("reducing analyst alert fatigue", "improving analyst alert fatigue")
    assert "V19" in codes(run(text, TUNING))


@pytest.mark.parametrize("added", ["reduces", "eliminated", "results in"])
def test_present_tense_and_other_result_words_fail_v19(added):
    base = src("exp1_b2")
    text = base.replace("installed them.", f"installed them, which {added} exposure.")
    assert "V19" in codes(run(text, base))


@pytest.mark.parametrize("master_word,rewrite_word", [("cut", "cutting"), ("resulting", "results in"),
                                                      ("reduced", "reduces")])
def test_other_forms_of_the_masters_result_word_pass(master_word, rewrite_word):
    master = f"Tuned Splunk correlation rules across 3 shifts, {master_word} false positives for the SOC team on call."
    fails = run(master.replace(master_word, rewrite_word), master)
    assert "V19" not in codes(fails), fails


def test_led_to_does_not_borrow_from_the_verb_led():
    master = "Led weekly triage reviews of Splunk alerts across 3 shifts with the SOC team and wrote the summaries."
    text = master.replace("and wrote the summaries.", "which led to faster summaries.")
    assert "V19" in codes(run(text, master))


def test_outcome_words_come_from_config():
    """With an empty list in config there is nothing to check against."""
    base = src("exp1_b2")
    text = base.replace("installed them.", "installed them, which reduced exposure.")
    assert "V19" not in codes(run(text, base, truth=truth_rules(outcome_words=[])))


# ------------------------------------------------------------------ M1 aliases and lookalikes

def test_alias_from_config_passes_v4_and_v5():
    base = src("exp1_b3")
    text = base.replace("Active Directory", "AD")
    fails = run(text, base)
    assert not {"V4", "V5"} & codes(fails), fails


def test_alias_missing_from_config_fails_v5():
    base = src("exp1_b3")
    text = base.replace("Active Directory", "AD")
    assert "V5" in codes(run(text, base, truth=truth_rules(aliases=[])))


@pytest.mark.parametrize("bid,old,new", [
    ("exp3_b2", "Microsoft 365", "Office 365"),
    ("exp3_b2", "Microsoft 365", "M365"),
])
def test_three_name_alias_groups(bid, old, new):
    base = src(bid)
    fails = run(base.replace(old, new), base)
    assert not {"V4", "V5"} & codes(fails), fails


def test_acronym_expands_to_its_alias():
    base = ("Enforced MFA for 30 staff accounts in the office tenant and documented the enrollment steps "
            "for new hires.")
    text = base.replace("MFA", "Multi-Factor Authentication")
    fails = run(text, base, tools=["MFA", "Multi-Factor Authentication"])
    assert not {"V4", "V5"} & codes(fails), fails


LOOKALIKE = ("Coordinated the go live of 3 internal Python services with the platform team and wrote the "
             "rollback checklist for each release.")


def test_lowercase_lookalike_in_source_does_not_count_as_the_tool():
    """The master says 'go live'; a rewrite that adds the language Go adds a new tool."""
    text = LOOKALIKE.replace("Python services", "Python and Go services")
    assert "V4" in codes(run(text, LOOKALIKE, tools=["Go", "Python"]))


def test_lowercase_lookalike_in_rewrite_does_not_keep_the_tool():
    base = ("Wrote 3 internal services in Go with the platform team to go live on schedule and documented "
            "the rollback checklist for each.")
    text = base.replace("services in Go with", "services with")
    assert "V5" in codes(run(text, base, tools=["Go"]))


# ------------------------------------------------------------------ wired into a run

def test_run_uses_truth_block_from_config(tmp_path):
    """A full (fake) AI run reads truth: from config, and a failing bullet falls back to master text."""
    import copy

    from test_regressions import CFG, failures, keep_all_answer, plan_bullet, set_text, tailor
    master = make_master()
    base = master_text(master, "exp1_b2")
    answer = keep_all_answer(master)
    set_text(answer, "exp1_b2", base.replace("installed them.", "installed them, which reduced exposure."))
    cfg = copy.deepcopy(CFG)
    cfg["truth"] = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))["truth"]
    ai, plan, _ = tailor(answer, tmp_path, master=master, cfg=cfg)
    assert failures(ai, "V19")
    assert plan_bullet(plan, "exp1_b2")["text"] == base
