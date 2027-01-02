"""Dashes, exclamation marks, emoji and banned words are counted in one place (rules.marks_in), for bullets, summaries, a pasted
resume and a pasted letter. Each of them keeps its own words for it."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from resume_forge import pasted_letter, rules
from resume_forge.pasted_resume import Pasted, notes

PACKAGE = Path(__file__).parent.parent / "resume_forge"
TEXT = "Leveraged a \u2013 b \u2014 c! Robust!"


def test_the_count():
    m = rules.marks_in(TEXT)
    assert (m.dashes, m.exclamations, m.emoji, [w.lower() for w in m.banned]) == (2, 2, False, [w.lower() for w in rules.find_banned(TEXT)]) and m.banned
    assert rules.marks_in("Fixed it \U0001F600").emoji
    m = rules.marks_in("A plain-text line with a hyphen.")
    assert (m.dashes, m.exclamations, m.emoji, m.banned) == (0, 0, False, [])


@pytest.mark.parametrize("module,name", [("rules", "wording_issues"), ("rules", "check_summary"), ("pasted_resume", "notes"), ("pasted_letter", "marks_check")])
def test_each_check_uses_it(module, name):
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8-sig"))
    f = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    names = {n.id for n in ast.walk(f) if isinstance(n, ast.Name)}
    assert "marks_in" in names and not names & {"DASHES", "EMOJI", "find_banned"}
    assert "!" not in {n.value for n in ast.walk(f) if isinstance(n, ast.Constant)}


def test_each_one_keeps_its_own_words():
    banned = ", ".join(rules.find_banned(TEXT))
    assert rules.wording_issues(TEXT) == ["contains an em or en dash", "has an exclamation mark or emoji", f"banned words: {banned}"]
    assert rules.check_summary([TEXT], {}, ["A B C"])[:3] == ["summary contains an em or en dash", "summary has an exclamation mark or emoji",
                                                              f"summary uses banned words or cliches: {banned}"]
    assert [x["said"] for x in pasted_letter.marks_check(TEXT)] == ["2 em or en dashes", "2 exclamation marks"]
    resume = Pasted([{"text": TEXT}], [], [], [])
    assert notes(resume, {}, {"projects": {"total": 0}})[1] == ["2 em or en dashes", "2 exclamation marks", f"Banned words: {banned}"]
