"""Each rule has one place. The prompts, the checks, the pages and the documents all follow it."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from test_messages import cfg  # noqa: F401 (fixture)
from test_pasted_letter import word  # noqa: F401 (fixture)
from test_pasted_resume import RESUME, plan_of

from resume_forge import fit, pasted_resume, rules
from resume_forge.messages import DEFAULT_LIMITS

ROOT = Path(__file__).parent.parent
SPEC = ROOT / "resume_forge_spec.md"
PACKAGE = ROOT / "resume_forge"


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8-sig")


# ------------------------------------------------------------------ banned words

@pytest.mark.parametrize("make", [rules.build_system_prompt, rules.build_retry_prompt])
def test_the_tailoring_ai_is_told_every_banned_word(make):
    prompt = make(SPEC)
    line = next(x for x in prompt.splitlines() if x.startswith("- Words: "))
    assert line == "- Words: " + ", ".join(rules.BANNED_WORDS) + "."
    assert "BANNED_WORDS" not in prompt


def test_the_list_is_not_written_a_second_time():
    assert "leveraged" not in read("resume_forge_spec.md") and "BANNED_WORDS" in read("resume_forge_spec.md")
    assert len(set(rules.BANNED_WORDS)) == len(rules.BANNED_WORDS)


def test_a_spec_without_the_line_is_refused(tmp_path):
    """Else the AI would be told nothing, without a word about it."""
    other = tmp_path / "spec.md"
    other.write_text(re.sub(r"(?m)^- Words: .*(\n  .*)*", "", read("resume_forge_spec.md")), encoding="utf-8")
    with pytest.raises(ValueError, match="banned words"):
        rules.build_system_prompt(other)


# ------------------------------------------------------------------ page limit

@pytest.mark.parametrize("most", [1, 2, 3])
def test_just_want_file_follows_the_page_limit(cfg, tmp_path, word, monkeypatch, most):  # noqa: F811
    cfg.update(output_dir=str(tmp_path), max_pages=most)
    built = []
    real = pasted_resume.build_docx
    monkeypatch.setattr(pasted_resume, "build_docx", lambda plan, s, *a: built.append(s) or real(plan, s, *a))
    monkeypatch.setattr(fit, "pdf_pages", lambda p: most if pasted_resume.LOOKS.index(built[-1]) >= 4 else most + 1)
    m = pasted_resume.make_files(plan_of(), cfg, "X")
    assert (m.pages, m.limit, m.cut) == (most, most, 0) and built[-1] == pasted_resume.LOOKS[4]


def test_what_is_over_is_counted_from_the_limit(tmp_path):
    from pdf_writer import write_pdf
    pdf = write_pdf(tmp_path / "x.pdf", [[(44, 60, "One")], [(44, 60, "Two"), (44, 80, "Three")], [(44, 60, "Four")]])
    assert [pasted_resume.lines_over(pdf, n) for n in (1, 2)] == [3, 1]


def test_the_limit_is_read_in_one_place():
    assert fit.page_limit({}) == fit.page_limit({"max_pages": None}) == 2 and fit.page_limit({"max_pages": 1}) == 1
    for p in PACKAGE.rglob("*.py"):
        said = p.read_text(encoding="utf-8-sig")
        assert not re.search(r'cfg(\.get\(|\[)"max_pages"', said) or p.name == "fit.py", p.name
        assert "MAX_PAGES" not in said and "fit 2 pages" not in said and "fit in 2 pages" not in said, p.name


@pytest.mark.parametrize("limit,said", [(1, "To fit one page"), (2, "To fit two pages"), (3, "To fit 3 pages"), (None, "To fit two pages")])
def test_the_page_names_the_limit(tmp_path, limit, said):
    """None: an entry from before the limit was kept with it."""
    from fastapi.testclient import TestClient

    from resume_forge.history import History
    from resume_forge.web.app import create_app
    from test_messages import MASTER
    form = {"company": "", "role": "", "to_name": "", "resume": RESUME, "letter": ""}
    resume = {"missing": [], "notes": [], "ignored": [], "pages": 4, "cut": 3, "adjustments": [], **({"limit": limit} if limit else {})}
    file = tmp_path / "x.pdf"
    file.write_bytes(b"%PDF-1.4")
    h = History(tmp_path / "h.db")
    h.save_made(master=MASTER, form=form, data={"resume": resume}, files={"resume_docx": file, "resume_pdf": file})
    h.close()
    web = TestClient(create_app({"history_file": str(tmp_path / "h.db"), "providers": {}, "master_json": str(tmp_path / "m.json"),
                                 "output_dir": str(tmp_path)}), base_url="http://127.0.0.1:8000")
    page = web.get("/paste/files/1").text
    assert said in page and f"too long for {said.removeprefix('To fit ')}." in page


# ------------------------------------------------------------------ word counts

def test_the_length_of_a_bullet():
    low, high = rules.BULLET_WORDS
    assert (low, high) == (12, 30)
    text = lambda n: "Reviewed " + " ".join(f"item{x}" for x in range(n - 1)) + "."  # noqa: E731
    for n, bad in ((low - 1, True), (low, False), (high, False), (high + 1, True)):
        assert any(f"{low} to {high}" in x for x in rules.bullet_issues(text(n))) is bad, n
    assert f"{low} to {high} words" in read("resume_forge_spec.md") and f"- {low} to {high} words" in rules.build_system_prompt(SPEC)
    assert f"over {high}" in " ".join(read("README.md").split())


def test_the_length_of_a_bullet_is_not_typed_again():
    for name in ("rules.py", "validators.py", "pasted_resume.py", "scoring/quality.py"):
        said = (PACKAGE / name).read_text(encoding="utf-8-sig")
        assert not re.search(r"n [<>] (12|30)\b|12 to 30|LONG_BULLET|\(under 12\)|\(over 30\)", said), name


def test_the_word_counts_of_letters_are_the_same_everywhere():
    example = yaml.safe_load(read("config.example.yaml"))["messages"]
    assert {k: example[k] for k in DEFAULT_LIMITS} == DEFAULT_LIMITS
    letter = "{} to {} words".format(*DEFAULT_LIMITS["cover_letter"])
    for name in ("docs/cover_letter_rules.md", "README.md"):
        found = set(re.findall(r"\b\d{3} to \d{3} words", read(name))) - {"275 to 300 words"}      # the aim with one strong match
        assert found == {letter}, name
    kinds = {"Cold email": "cold_email", "LinkedIn message": "linkedin_message", "Referral ask": "referral_ask", "Follow-up": "follow_up"}
    for said, key in kinds.items():
        assert "- {}: {} to {} words".format(said, *DEFAULT_LIMITS[key]) in read("docs/message_rules.md"), said
