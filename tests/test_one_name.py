"""One name for each thing, on the pages, in new reports and in the documents; and the same look for the same button."""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

import pytest
from tab import Tab, browser
from test_messages import cfg, make  # noqa: F401 (fixtures)
from test_web_layout import PAGES, make_site

ROOT = Path(__file__).parent.parent
PACKAGE = ROOT / "resume_forge"
DOCS = [ROOT / "README.md", ROOT / "resume_forge_spec.md"]
SAID = [*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.html"), *DOCS]
TEMPLATES = sorted((PACKAGE / "web" / "templates").glob("*.html"))


def found(pattern: str, files) -> list[str]:
    return [f"{p.name}: {line.strip()[:90]}" for p in files for line in p.read_text(encoding="utf-8-sig").splitlines() if re.search(pattern, line)]


def test_the_check_of_the_final_text_is_the_truth_check():
    assert found(r"[Tt]ruth gate", SAID) == []
    from resume_forge.scoring.gate import GateResult
    assert GateResult(True, [], bullets=3).summary().startswith("Truth check: passed")


def test_a_letter_that_passed_is_verified():
    assert found(r"(?i)\bchecks passed\b", TEMPLATES) == []


def test_the_page_is_letters_and_messages():
    assert found(r'"Messages"|>Messages<|Back to Messages', TEMPLATES) == [] and found(r"^### Messages$|same Messages page", DOCS) == []
    for name in ("messages.html", "message.html", "converted.html", "run.html", "writing.html"):
        assert "etters and messages" in (PACKAGE / "web" / "templates" / name).read_text(encoding="utf-8-sig"), name


def test_the_recipient_has_a_title():
    from resume_forge.messages import BOXES
    assert BOXES["to_role"] == "Recipient's title" and found(r"[Rr]ecipient's role", [*TEMPLATES, *DOCS]) == []


def test_the_message_ai_gets_the_same_words_as_before(make):  # noqa: F811
    """A new name on the page is no reason to ask the AI again."""

    m = make(to_role="Recruiter")
    notes = m.payload()["notes"]
    assert {"id": "to_role", "box": "Recipient's role", "text": "Recruiter", "use": "only to choose the ask; do not write it"} in notes


def test_the_box_for_answers_has_its_own_name():
    said = (PACKAGE / "web" / "templates" / "questions.html").read_text(encoding="utf-8-sig")
    assert "<summary>Paste answers from AI chat</summary>" in said and "<summary>Paste from AI chat</summary>" not in said


def test_every_delete_button_is_red():
    buttons = [(p.name, b) for p in TEMPLATES for b in re.findall(r"<button[^>]*>(?:\{\{[^}]*\}\})?Delete it</button>", p.read_text(encoding="utf-8-sig"))]
    assert len(buttons) == 6 and [x for x in buttons if 'class="danger"' not in x[1]] == []


@pytest.fixture(scope="module")
def tab(tmp_path_factory):
    folder = tmp_path_factory.mktemp("names")
    t = Tab(make_site(folder), folder)
    yield t
    t.close()


@pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform != "win32" or browser() is None, reason="needs Edge or Chrome on this computer")
@pytest.mark.parametrize("width", [420, 1280])
def test_the_title_and_the_copy_button_look_like_the_others(tab, width):
    tab.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
    seen = {}
    for name in ("delete", "run", "settings"):
        tab.do("Page.navigate", url=tab.base + PAGES[name])
        tab.at(PAGES[name].split("?")[0])
        time.sleep(.1)
        seen[name] = tab.js("""(() => { const of = (q, k) => { const e = document.querySelector(q); return e && getComputedStyle(e)[k]; };
          return {title: of("h1", "fontSize"), copy: of(".command .copy", "borderRadius"), other: of("main button.primary, main button:not(.copy)", "borderRadius")}; })()""")
    assert seen["delete"]["title"] == seen["run"]["title"]          # a main page like Settings has a larger one
    assert seen["settings"]["copy"] == seen["settings"]["other"] == "2px", seen
