"""Nothing that is unused comes back: names that were taken out, imports nobody reads, and branches that can't show."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parent.parent / "resume_forge"
CODE = sorted(PACKAGE.rglob("*.py"))
TEMPLATES = sorted((PACKAGE / "web" / "templates").glob("*.html"))


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("name", ["as_dict", "_CONTEXT_WORDS", "has_real_metrics", "SUPERVISION", "THREE_LIST", "CHECK_NAMES", "KEY_SHAPE",
                                  "--accent-hover", "def bold_terms"])
def test_what_was_taken_out_stays_out(name):
    files = [*CODE, *TEMPLATES, *(PACKAGE / "web" / "static").glob("*.[cj]s*")]
    assert [p.name for p in files if re.search(rf"(?<![\w-]){re.escape(name)}(?!\w)", read(p))] == []


def test_every_import_is_used():
    """Lines marked noqa are kept on purpose: tests or other files read those names from there."""
    out = []
    for p in CODE:
        text = read(p)
        tree, lines = ast.parse(text), text.splitlines()
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        for n in ast.walk(tree):
            if not isinstance(n, (ast.Import, ast.ImportFrom)) or getattr(n, "module", "") == "__future__" or "noqa" in " ".join(lines[n.lineno - 1:n.end_lineno]):
                continue
            names = [(a.asname or a.name).split(".")[0] for a in n.names]
            out += [f"{p.name}: {x}" for x in names if x not in used and not ("__all__" in text and f'"{x}"' in text)]
    assert out == []


def test_every_macro_a_page_imports_is_used():
    out = []
    for p in TEMPLATES:
        text = read(p)
        for m in re.finditer(r'\{%-? *from "[^"]+" import ([^%]+?) *-?%\}', text):
            rest = text[:m.start()] + text[m.end():]
            names = [x.split(" as ")[-1].strip() for x in re.sub(r" with(out)? context", "", m[1]).split(",")]
            out += [f"{p.name}: {x}" for x in names if not re.search(rf"\b{x}\b", rest)]
    assert out == []


def test_no_branch_for_a_page_that_is_gone():
    """These values are always there. The checks that stay are for older History entries."""
    found = {f"{p.name}: {x}" for p in TEMPLATES for x in re.findall(r"([\w.]+) is defined", read(p))}
    assert found == {"files_done.html: m.data.not_scored", "history.html: r.not_scored", "scores.html: s.truth_gate.look", "scores.html: s.truth_gate.bullets"}
