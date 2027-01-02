"""Convert and Just want file fit their pages with one function (fit.py). Made-up looks, no Word."""
from __future__ import annotations

from pathlib import Path

import pytest

from resume_forge import fit, pasted_letter, pasted_resume

PACKAGE = Path(__file__).parent.parent / "resume_forge"


@pytest.mark.parametrize("most", [1, 2, 3])
@pytest.mark.parametrize("looks", [pasted_letter.LOOKS, pasted_resume.LOOKS], ids=["letter", "resume"])
def test_every_place_to_stop_is_found(looks, most):
    for need in range(len(looks)):
        tried = []
        look, n = fit.first_that_fits(looks, lambda x: tried.append(x) or (most if looks.index(x) >= need else most + 1), most)
        assert (look, n) == (looks[need], most) and len(tried) <= 8, need
    assert fit.first_that_fits(looks, lambda x: most + 2, most) == (looks[-1], most + 2), "the tightest one, and it is too long"
    assert fit.first_that_fits(looks, lambda x: 1, most) == (looks[0], 1), "the count is the real one, not the limit"


class Paper:
    """Stands in for Word: the PDF holds the look it was made with."""
    closed = 0

    def convert(self, docx, pdf):
        if docx.read_text() == "broken":
            raise fit.PdfError("no")
        pdf.write_text(docx.read_text())

    def close(self):
        Paper.closed += 1


@pytest.fixture
def paper(monkeypatch, tmp_path):
    Paper.closed = 0
    monkeypatch.setattr(fit, "make_converter", lambda *a: Paper())
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 1 if int(p.read_text()) >= 5 else 2)
    return tmp_path / "x.docx", tmp_path / "x.pdf"


@pytest.mark.parametrize("looks,want,pages", [(list(range(12)), 5, 1), (list(range(5, 9)), 5, 1), (list(range(4)), 3, 2)])
def test_the_files_that_stay_are_of_the_look_it_names(paper, looks, want, pages):
    docx, pdf = paper
    assert fit.make_fitted(docx, pdf, looks, 1, lambda look: docx.write_text(str(look)), {}) == (want, pages)
    assert docx.read_text() == pdf.read_text() == str(want) and Paper.closed == 1


def test_word_is_closed_after_a_problem(paper):
    docx, pdf = paper
    with pytest.raises(fit.PdfError):
        fit.make_fitted(docx, pdf, [0], 1, lambda look: docx.write_text("broken"), {})
    assert Paper.closed == 1


def test_there_is_no_second_copy():
    for name in ("pasted_letter.py", "pasted_resume.py"):
        said = (PACKAGE / name).read_text(encoding="utf-8-sig")
        assert "def first_that_fits" not in said and "make_converter" not in said and said.count("make_fitted(") == 1, name
