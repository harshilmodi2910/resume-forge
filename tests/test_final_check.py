"""The last check of the finished Word and PDF files (verify.verify_document), on real files. It decides Verified or Unverified.
Each test takes a good resume, breaks one thing in it and expects the check to name that. Made-up resume, no AI."""
from __future__ import annotations

import copy
import re

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor
from pdf_sample import PLAN
from pdf_writer import lines_of, print_docx, write_pdf
from test_same_engine import FakeConverter, loop_docx, loop_master  # noqa: F401 (fixtures)
from test_wizard import at_skills, finish, open_site, ticked

from resume_forge import fit
from resume_forge.build import Settings, build_docx
from resume_forge.selection import Selection
from resume_forge.verify import verify_document

NAME, LINK = "Alex Rivera", "github.com/alex-example/lab"
REAL = verify_document, fit.pdf_pages, fit.last_page_fill           # other helpers put stand-ins in their place


def sample(link=False) -> dict:
    plan = copy.deepcopy(PLAN)
    if link:
        plan["projects"][0]["links"] = [{"text": LINK, "url": "https://" + LINK}]
    return plan


def built(tmp_path, plan, settings=None):
    return build_docx(plan, settings or Settings(), tmp_path / "resume.docx", NAME)


def check(tmp_path, docx, plan, pdf=None, settings=None, author=NAME, most=2):
    return verify_document(docx, pdf or print_docx(docx, tmp_path / "resume.pdf"), plan, author, settings or Settings(), most)


class Small(Settings):
    """Settings stop at 10 pt by themselves. The check would also catch it if they did not."""
    body = 9.5


def paragraph(doc, start):
    return next(p for p in doc.paragraphs if p.text.startswith(start))


def test_a_good_resume_has_no_problem(tmp_path):
    for link in (False, True):
        plan = sample(link)
        assert check(tmp_path, built(tmp_path, plan), plan) == ([], [])


# ------------------------------------------------------------------ the Word file

def _replace(start, old, new):
    def change(doc):
        run = next(r for r in paragraph(doc, start).runs if old in r.text)
        run.text = run.text.replace(old, new)
    return change


def _run(start, do):
    return lambda doc: do(paragraph(doc, start).runs[0])


def _move_projects_first(doc):
    head = next(p for p in doc.paragraphs if p.text == "Projects")
    first = next(p for p in doc.paragraphs if p.text == "Education")
    first._p.addprevious(head._p)


def _three_bold(doc):
    p = paragraph(doc, "Resolved 12+")
    for word in (" one", " two", " three"):
        copy_ = copy.deepcopy(p.runs[0]._r)
        p._p.append(copy_)
        p.runs[-1].text, p.runs[-1].bold = word, True


def _header(doc):
    doc.sections[0].header.paragraphs[0].text = "Page 1"


def _no_line(doc):
    ppr = doc.styles["RF Section"].element.pPr
    ppr.remove(next(x for x in ppr if x.tag.endswith("}pBdr")))


@pytest.mark.parametrize("change,said", [
    (lambda d: d.add_table(1, 1), "document contains a table"),
    (_header, "header or footer area is not empty"),
    (lambda d: d.add_paragraph("More", style="Normal"), "not an RF style"),
    (lambda d: d.add_paragraph("", style="RF Body"), "is blank"),
    (lambda d: setattr(paragraph(d, "Resolved 12+").paragraph_format, "space_after", Pt(3)), "direct w:spacing"),
    (lambda d: setattr(paragraph(d, "Resolved 12+"), "alignment", WD_ALIGN_PARAGRAPH.CENTER), "direct w:jc"),
    (_run("Resolved 12+", lambda r: setattr(r.font, "size", Pt(9))), "direct w:sz"),
    (_run("Resolved 12+", lambda r: setattr(r.font, "name", "Arial")), "not set to Calibri"),
    (_run("Resolved 12+", lambda r: setattr(r, "italic", True)), "italics inside a bullet"),
    (_run("Resolved 12+", lambda r: setattr(r.font.color, "rgb", RGBColor(200, 0, 0))), "is not black"),
    (_run("Resolved 12+", lambda r: setattr(r, "underline", True)), "underlined text"),
    (_three_bold, "more than 2 bold terms"),
    (_replace("Resolved 12+", "weekly", "week\u200bly"), "invisible characters"),
    (_replace("Resolved 12+", "weekly", "\u201cweekly\u201d"), "curly quotes"),
    (_no_line, "0.75 pt black bottom line"),
    (_replace("Projects", "Projects", "Things I built"), "section heading 'Projects' missing or changed"),
    (_move_projects_first, "wrong order"),
    (_replace("Alex Rivera", "Alex", "Alec"), "header line changed or missing"),
    (_replace("Example State University", "State", "Town"), "education line changed or missing"),
    (_replace("CompTIA Security+", "SY0-701", "SY0-601"), "certification line changed or missing"),
    (_replace("Security Analyst Intern", "Intern", "Lead"), "job title line changed or missing"),
    (_replace("Security Analyst Intern", "Jan 2024", "Jan 2022"), "job title line changed or missing"),
    (_replace("Example Networks", "Networks", "Works"), "company line changed or missing"),
    (_replace("Log Checker", "Checker", "Reader"), "project line changed or missing"),
    (lambda d: setattr(d.core_properties, "author", "python-docx"), "document author"),
])
def test_a_changed_word_file_is_caught(tmp_path, change, said):
    """The PDF is made from the good file, so only the Word file can be to blame."""
    plan = sample()
    docx = built(tmp_path, plan)
    pdf = print_docx(docx, tmp_path / "resume.pdf")
    doc = Document(str(docx))
    change(doc)
    doc.save(str(docx))
    problems, _ = check(tmp_path, docx, plan, pdf)
    assert any(said in p for p in problems), problems


@pytest.mark.parametrize("old,new,said", [("Resolved", "Resolved \u2013", "dash in tailored text"), ("Resolved", "**Resolved**", "bold markup left")])
def test_marks_in_the_text_are_caught(tmp_path, old, new, said):
    plan = sample()
    bullet = plan["experience"][0]["bullets"][0]
    bullet["text"] = bullet["text"].replace(old, new, 1)
    assert any(said in p for p in check(tmp_path, built(tmp_path, plan), plan)[0])


@pytest.mark.parametrize("settings,said", [
    (Settings(margin=0.45), "left and right margins"), (Settings(margin_tb=0.3), "top and bottom margins"), (Small(), "minimum 10")])
def test_a_layout_that_is_too_tight_is_caught(tmp_path, settings, said):
    plan = sample()
    assert any(said in p for p in check(tmp_path, built(tmp_path, plan, settings), plan, settings=settings)[0])


# ------------------------------------------------------------------ what was agreed: counts, projects and skills

def picked(**changes) -> Selection:
    return Selection(**{"exp_counts": {"exp1": 3, "exp2": 1}, "required": ["proj1"], "preferred": [], "total_projects": 2, "min_projects": 2,
                        "max_project_bullets": 2, "always_keep": ["s1"], "max_categories": 6, "min_ratio": 0.7, **changes})


@pytest.mark.parametrize("changes,said", [
    ({}, None), ({"exp_counts": {"exp1": 4}}, "exp1 shows 3 bullets, should be exactly 4"), ({"required": ["proj9"]}, "required project proj9 is missing"),
    ({"total_projects": 3}, "2 projects shown, should be 3"), ({"always_keep": ["s9"]}, "always-kept skill category s9 is missing"),
    ({"max_categories": 2}, "3 skill categories (max 2)"), ({"max_skill_lines": 1}, "skills block is")])
def test_the_agreed_counts(tmp_path, changes, said):
    plan = {**sample(), "selection": picked(**changes)}
    problems, _ = check(tmp_path, built(tmp_path, plan), plan)
    assert problems == [] if said is None else any(said in p for p in problems), problems


def test_a_project_dropped_to_fit_is_a_note(tmp_path):
    plan = {**sample(), "selection": picked()}
    plan["projects"][1].update(selected=False, drop_reason="dropped to fit 2 pages")
    problems, notes = check(tmp_path, built(tmp_path, plan), plan)
    assert problems == [] and any("1 dropped to fit" in n for n in notes)


def test_too_few_skills_and_a_skill_a_bullet_names(tmp_path):
    plan = {**sample(), "selection": picked(), "skill_master_counts": {"s1": 30}, "protected_skills": [("s1", "Splunk ES")]}
    problems, _ = check(tmp_path, built(tmp_path, plan), plan)
    assert any("skill items kept" in p for p in problems) and any("'Splunk ES' is named in a shown bullet" in p for p in problems)
    plan["skills_approved"] = True                          # what you ticked is shown as it is
    assert not any("skill items kept" in p for p in check(tmp_path, built(tmp_path, plan), plan)[0])


# ------------------------------------------------------------------ the PDF

def test_too_many_pages(tmp_path):
    plan = sample()
    docx = built(tmp_path, plan)
    pdf = print_docx(docx, tmp_path / "long.pdf", breaks=("Professional Experience", "Projects"))
    assert check(tmp_path, docx, plan, pdf)[0] == ["PDF has 3 pages (max 2)"]
    assert check(tmp_path, docx, plan, pdf, most=3)[0] == []
    assert check(tmp_path, docx, plan, print_docx(docx, tmp_path / "two.pdf", breaks=("Projects",)), most=1)[0] == ["PDF has 2 pages (max 1)"]


def test_a_pdf_without_text(tmp_path):
    plan = sample()
    problems, _ = check(tmp_path, built(tmp_path, plan), plan, write_pdf(tmp_path / "empty.pdf", [[]]))
    assert "PDF text is not selectable or the name is missing" in problems


def test_a_job_split_across_pages(tmp_path):
    plan = sample()
    docx = built(tmp_path, plan)
    pdf = print_docx(docx, tmp_path / "split.pdf", breaks=("Separated guest",))
    assert check(tmp_path, docx, plan, pdf)[0] == ["'Security Analyst Intern' is split across pages 1 and 2"]


@pytest.mark.parametrize("way,said", [("two lines", "broken across lines"), ("past the margin", "past the right margin"), ("own line", "onto its own line")])
def test_a_project_link_that_does_not_fit(tmp_path, way, said):
    plan = sample(link=True)
    docx = built(tmp_path, plan)
    pages = lines_of(docx)
    at = next(i for i, x in enumerate(pages[0]) if x[2] == LINK)
    x, y, _ = pages[0][at]
    pages[0][at:at + 1] = {"two lines": [(x, y, LINK[:12]), (x, y + 6, LINK[12:])], "past the margin": [(520, y, LINK)], "own line": [(x, y + 6, LINK)]}[way]
    problems, _ = check(tmp_path, docx, plan, write_pdf(tmp_path / "link.pdf", pages))
    assert len(problems) == 1 and said in problems[0]


def test_an_almost_empty_second_page_is_a_note(tmp_path):
    plan = sample()
    docx = built(tmp_path, plan)
    problems, notes = check(tmp_path, docx, plan, print_docx(docx, tmp_path / "two.pdf", breaks=("Projects",)))
    assert problems == [] and len(notes) == 1 and re.fullmatch(r"page 2 is only \d+% full", notes[0])


# ------------------------------------------------------------------ the whole way

def test_files_made_by_word_pass(tmp_path):
    """The same resume, with the PDF that Microsoft Word makes."""
    try:
        word = fit.WordConverter()
    except Exception as e:      # noqa: BLE001
        pytest.skip(f"Microsoft Word is not here: {e}")
    try:
        plan = sample(link=True)
        docx = built(tmp_path, plan)
        word.convert(docx, tmp_path / "word.pdf")
        assert check(tmp_path, docx, plan, tmp_path / "word.pdf")[0] == []
    finally:
        word.close()


@pytest.mark.parametrize("broken", [False, True])
def test_the_check_decides_verified_or_unverified(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd, broken):  # noqa: F811
    """Through the website, with the real check in its place. Broken: the PDF has no text."""
    from resume_forge import verify
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    monkeypatch.setattr(verify, "verify_document", REAL[0])
    monkeypatch.setattr(fit, "pdf_pages", REAL[1])
    monkeypatch.setattr(fit, "last_page_fill", REAL[2])
    monkeypatch.setattr(FakeConverter, "convert", lambda self, docx, pdf: write_pdf(pdf, [[]]) if broken else print_docx(docx, pdf, breaks=("NIST CSF Gap Assessment",)))
    skills = at_skills(web, sample_jd)
    r = web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"}, follow_redirects=False)
    finish(web, r.headers["location"])
    page = web.get("/runs/1").text
    assert ("Truth check failed" in page) is broken
    assert ("PDF text is not selectable" in page) is broken
