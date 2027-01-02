"""What the pages and the documents say about the site is still so."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_history_actions import h, web  # noqa: F401 (fixtures)

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
SPEC = (ROOT / "resume_forge_spec.md").read_text(encoding="utf-8")


def test_the_paste_page_says_what_just_want_file_does(web):  # noqa: F811
    page = " ".join(re.sub(r"<[^>]+>", " ", web.get("/paste").text).split())
    assert "without checking them" not in page
    assert "checked against your master" in page and "scored" in page
    assert "Just want file sends only the posting" in page


def test_the_readme_lists_every_page_of_the_menu():
    table = README[README.index("| Page | What it is for |"):README.index("### New application")]
    for name in ("New application", "Letters", "Paste from AI chat", "Convert to cover letter", "Just want file", "History", "Tracker",
                 "Master", "Skills", "Answer bank", "Score", "Settings"):
        assert f"| **{name}** |" in table, name


def test_the_readme_names_every_private_file():
    said = README[README.index("## Files that are never committed"):README.index("## Tests")]
    assert "`answers.yaml`" in said and "`profile.yaml`" in said


def test_the_readme_describes_history_and_skills_as_they_are():
    assert "show runs, letters or both" not in README and "**Skills** is read only" not in README


def test_the_spec_names_the_steps_like_the_site():
    steps = re.search(r'names = \[([^\]]+)\]', (ROOT / "resume_forge/web/templates/steps.html").read_text(encoding="utf-8"))[1]
    names = re.findall(r'"([^"]+)"', steps)
    said = " ".join(SPEC[SPEC.index("New application (`/new`) has the steps"):].split())[:200]
    assert said.startswith(f"New application (`/new`) has the steps {', '.join(names[:-1])} and {names[-1]}")


def test_old_plans_say_first_that_they_are_history():
    """The spec is the one that counts. An old plan still says that it wins over the spec."""
    for name, spec in (("resume_forge_v2_plan.md", "resume_forge_spec.md"), ("docs/ui_plan_v2.md", "../resume_forge_spec.md"),
                       ("docs/archive/format_and_selection_rules.md", "../../resume_forge_spec.md"), ("docs/archive/resume_tailor_prompt.md", "../../resume_forge_spec.md")):
        first = (ROOT / name).read_text(encoding="utf-8-sig").splitlines()[0]
        assert first.startswith("> **History only.**") and f"({spec})" in first and ((ROOT / name).parent / spec).is_file(), name


def test_the_readme_shows_the_skills_step_of_the_website():
    assert "docs/images/skills_step.png" in README and "skills_review.png" not in README
