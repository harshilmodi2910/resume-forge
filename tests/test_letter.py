"""The cover letter's .docx and .pdf (step 6b): the resume's own header, and any length. Made-up data."""
from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.shared import Inches

from resume_forge import fit
from resume_forge.build import Settings, build_docx, build_letter
from resume_forge.messages import Inputs, Maker, Sentence, make_letter
from test_messages import all_lines, ASK, MASTER, NESSUS, cfg, made_run  # noqa: F401 (fixture)
from test_same_engine import FakeConverter

HEADER = ["Alex Rivera", "Larkspur Hollow, OR | alex.rivera@example.com | github.com/alex-example"]


@pytest.fixture
def letter(cfg, tmp_path):  # noqa: F811
    run = made_run()
    run["plan"] = {**run["plan"], "header": HEADER, "header_links": [{"text": "github.com/alex-example",
                                                                       "url": "https://github.com/alex-example"}]}
    cfg.update(output_dir=str(tmp_path / "out"))
    m = Maker(run, {**MASTER, "header": HEADER}, Inputs("cover_letter"), cfg)
    return m, m.draft([Sentence(NESSUS, ["exp1_b2"]), Sentence(ASK, [], 2)])


def head(path, n=2):
    """What the first lines look like: text, style, size, weight and links."""
    doc = Document(str(path))
    links = [r.target_ref for r in doc.part.rels.values() if r.reltype.endswith("/hyperlink")]
    return [("".join(p._p.itertext()), p.style.name, p.style.font.size, p.style.font.bold, p.alignment, p.style.paragraph_format.alignment)
            for p in doc.paragraphs[:n]], links


def test_the_letter_has_the_header_of_the_resume(letter, tmp_path):
    m, d = letter
    resume = build_docx({"header": HEADER, "header_links": m.run["plan"]["header_links"], "summary": [], "skills": [],
                         "experience": [], "projects": [], "certifications": [], "education": []}, Settings(),
                        tmp_path / "resume.docx", "Alex Rivera")
    out = build_letter(m.run["plan"], d, tmp_path / "letter.docx", "Alex Rivera")
    assert head(out) == head(resume) and "https://github.com/alex-example" in head(out)[1]


def test_the_letter_reads_in_order_and_is_a_clean_file(letter, tmp_path):
    m, d = letter
    doc = Document(str(build_letter(m.run["plan"], d, tmp_path / "letter.docx", "Alex Rivera")))
    lines = [p.text for p in doc.paragraphs if p.text][2:]
    assert lines[1:] == ["Dear Hiring Manager,", NESSUS, ASK, "Sincerely,", "Alex Rivera"]
    assert lines[0].split()[-1].isdigit()                       # the date
    assert doc.core_properties.author == "Alex Rivera" and doc.core_properties.title == ""
    assert doc.sections[0].left_margin == Inches(1) and doc.sections[0].page_width == Inches(8.5)


def test_files_are_named_and_marked(letter, monkeypatch, tmp_path):
    m, d = letter
    closed = []
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: FakeConverter())
    monkeypatch.setattr(FakeConverter, "convert", lambda self, docx, pdf: Path(pdf).write_bytes(b"%PDF fake"))
    monkeypatch.setattr(FakeConverter, "close", lambda self: closed.append(1), raising=False)
    files = make_letter(m, d)
    assert [p.name for p in files.values()] == ["Alex_Rivera_Cover_Letter_Example_Harbor_Services.docx",
                                                "Alex_Rivera_Cover_Letter_Example_Harbor_Services.pdf"]
    assert all(p.exists() for p in files.values()) and closed == [1]
    bad = m.draft([Sentence("I scanned 900 servers with Nessus.", ["exp1_b2"])])
    assert all(p.stem.endswith("_UNVERIFIED") for p in make_letter(m, bad).values())


def test_word_is_closed_when_a_letter_fails(letter, monkeypatch):
    m, d = letter
    closed = []

    def stuck(self, docx, pdf):
        raise fit.PdfError("Word stopped")
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: FakeConverter())
    monkeypatch.setattr(FakeConverter, "convert", stuck)
    monkeypatch.setattr(FakeConverter, "close", lambda self: closed.append(1), raising=False)
    with pytest.raises(fit.PdfError):
        make_letter(m, d)
    assert closed == [1]


def test_a_two_page_letter_in_real_word(letter, tmp_path):
    from pypdf import PdfReader

    from word_helper import timed_word
    m, _ = letter
    long = m.draft([Sentence(NESSUS, ["exp1_b2"], n) for n in range(1, 26)])
    docx, pdf = build_letter(m.run["plan"], long, tmp_path / "l.docx", "Alex Rivera"), tmp_path / "l.pdf"
    conv = timed_word()
    try:
        conv.convert(docx, pdf)
    finally:
        conv.close()
    pages = [" ".join(p.extract_text().split()) for p in PdfReader(pdf).pages]
    assert len(pages) == 2 and pages[0].startswith("Alex Rivera") and pages[1].endswith("Sincerely, Alex Rivera")
    assert sum(p.count("90 servers with Nessus") for p in pages) == 25


def test_a_header_made_smaller_to_fit_is_the_same_size_here(letter, tmp_path):
    m, d = letter
    small = build_docx({"header": HEADER, "header_links": [], "summary": [], "skills": [], "experience": [], "projects": [],
                        "certifications": [], "education": []}, Settings(font_step=2), tmp_path / "resume.docx", "Alex Rivera")
    m.run["plan"]["header_links"] = []
    out = build_letter(m.run["plan"], d, tmp_path / "letter.docx", "Alex Rivera", small.read_bytes())
    assert head(out) == head(small)
