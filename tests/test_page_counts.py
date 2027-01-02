"""The functions that measure a finished PDF: its pages, how full the last one is, and how much must go when it is too long.
They run on small real PDFs with made-up text, and the numbers expected are worked out by hand. No Word."""
from __future__ import annotations

import pytest
from pdf_writer import HIGH, LEFT, SIZE, write_pdf
from test_pasted_letter import HEADER, MASTER, cfg  # noqa: F401 (fixture)

from resume_forge import fit, pasted_letter, pasted_resume

STEP = 12                                   # from one printed line to the next, in points
TEN = "one two three four five six seven eight nine ten"


def rows(texts, top=60, step=STEP) -> list[tuple[float, float, str]]:
    return [(LEFT, top + n * step, t) for n, t in enumerate(texts)]


@pytest.fixture
def pdf(tmp_path):
    return lambda *pages: write_pdf(tmp_path / "x.pdf", list(pages))


# ------------------------------------------------------------------ pages

@pytest.mark.parametrize("many", [1, 2, 3, 11])
def test_pages_are_counted(pdf, many):
    assert fit.pdf_pages(pdf(*[rows(["Text"])] * many)) == many


def test_an_empty_page_is_a_page(pdf):
    assert fit.pdf_pages(pdf(rows(["Text"]), [])) == 2


# ------------------------------------------------------------------ how full the last page is

NEAR = SIZE / 2 / (HIGH - 144)              # a letter hangs a little below its line: less than half its size


@pytest.mark.parametrize("share", [0.1, 0.25, 0.5, 0.9])
def test_fill_is_the_share_of_the_room_between_the_margins(pdf, share):
    """With margins of 1 inch, 648 of the 792 points can be used."""
    said = fit.last_page_fill(pdf([(LEFT, 72 + share * 648, "Text")]), 1.0)
    assert share <= said <= share + NEAR


def test_only_the_last_page_counts(pdf):
    full, short = [(LEFT, 700, "Text")], [(LEFT, 72 + 162, "Text")]
    assert fit.last_page_fill(pdf(full, short), 1.0) == pytest.approx(0.25, abs=NEAR)
    assert fit.last_page_fill(pdf(short, full), 1.0) > 0.9


def test_the_lowest_word_counts_and_not_the_last_one_written(pdf):
    assert fit.last_page_fill(pdf([(LEFT, 72 + 324, "Low"), (300, 100, "High")]), 1.0) == pytest.approx(0.5, abs=NEAR)


def test_a_smaller_margin_leaves_more_room(pdf):
    """The same line, 200 points down: 128 of 648 points with margins of 1 inch, and 164 of 720 with half an inch."""
    x = pdf([(LEFT, 200, "Text")])
    wide, narrow = fit.last_page_fill(x, 1.0), fit.last_page_fill(x, 0.5)
    assert wide == pytest.approx((200 - 72) / 648, abs=NEAR) and narrow == pytest.approx((200 - 36) / 720, abs=NEAR)


def test_fill_stays_between_nothing_and_full(pdf):
    assert fit.last_page_fill(pdf([(LEFT, 780, "In the bottom margin")]), 1.0) == 1.0
    assert fit.last_page_fill(pdf([(LEFT, 30, "In the top margin")]), 1.0) == 0.0
    assert fit.last_page_fill(pdf([(LEFT, 700, "Text")], []), 1.0) == 0.0, "an empty last page"


# ------------------------------------------------------------------ a resume: lines to cut

def test_lines_past_the_limit_are_counted_on_every_page(pdf):
    x = pdf(rows(["a"] * 9), rows(["b"] * 4), rows(["c"] * 3))
    assert [pasted_resume.lines_over(x, most) for most in (1, 2)] == [7, 3]


def test_a_date_on_the_right_is_no_line_of_its_own(pdf):
    assert pasted_resume.lines_over(pdf(rows(["a"]), [(LEFT, 60, "Analyst"), (480, 60, "May 2024"), (LEFT, 72, "Example Company")]), 1) == 2


def test_an_extra_page_without_text_is_still_one_line_too_many(pdf):
    assert pasted_resume.lines_over(pdf(rows(["a"]), []), 1) == 1


# ------------------------------------------------------------------ a letter: words to cut

HEAD = ["Alex Rivera", "Dear Hiring Manager,"]
SIGN = ["Sincerely,", "Alex Rivera"]


def letter(over: int, first: int = 20, line: str = TEN):
    """A letter of one paragraph. over: its lines past page 1, with the two of the sign-off. -> (pages, paragraphs)"""
    body = [line] * (first + over - len(SIGN))
    text = HEAD + body + SIGN
    cut = len(HEAD) + first
    return [rows(text[:cut]), rows(text[cut:])], [" ".join(body)]


@pytest.mark.parametrize("over,words", [(2, 40), (3, 50), (6, 80), (10, 120)])
def test_words_to_cut_are_the_lines_past_page_one_and_a_little_more(pdf, over, words):
    """10 words in each line. The height of the lines past page 1, rounded up to a whole line, is one line more than they are,
    and one more is added to be safe: so 2 lines more than there are."""
    pages, paragraphs = letter(over)
    assert pasted_letter.words_over(pdf(*pages), paragraphs) == words == 10 * (over + 2)


def test_cutting_that_many_words_makes_it_fit(pdf):
    for over in range(2, 16):
        pages, paragraphs = letter(over)
        room = len(pages[0])
        left = len(paragraphs[0].split()) - pasted_letter.words_over(pdf(*pages), paragraphs)
        assert len(HEAD) + -(-left // 10) + len(SIGN) <= room, over


def test_words_are_rounded_up_to_five(pdf):
    """7 words in a line, 3 lines over: 5 lines of 7 are 35. With 8 in a line it is 40, and with 9 it is 45. 6 make 30."""
    for many, words in ((6, 30), (7, 35), (8, 40), (9, 45)):
        pages, paragraphs = letter(3, line=" ".join(TEN.split()[:many]))
        assert pasted_letter.words_over(pdf(*pages), paragraphs) == words
    pages, paragraphs = letter(2, line=" ".join(TEN.split()[:3]))           # 4 lines of 3 words are 12
    assert pasted_letter.words_over(pdf(*pages), paragraphs) == 15


def test_the_header_and_sign_off_do_not_change_the_words_of_a_line(pdf):
    """Lines without a word of the letter would make a usual line look shorter, and the cut too small."""
    pages, paragraphs = letter(3)
    more = [[(LEFT, 20 + 6 * n, "Header") for n in range(5)] + pages[0], pages[1]]
    assert pasted_letter.words_over(pdf(*more), paragraphs) == pasted_letter.words_over(pdf(*pages), paragraphs) == 50


def test_the_space_between_paragraphs_is_not_taken_for_a_line(pdf):
    """Four paragraphs of 5 lines, 24 points apart. The lines in them are 12 points apart, and that is what counts."""
    first, y = rows(HEAD), 60 + len(HEAD) * STEP
    for _ in range(4):
        y += STEP
        first += rows([TEN] * 5, y)
        y += 5 * STEP
    assert pasted_letter.words_over(pdf(first, rows([TEN] + SIGN)), [" ".join([TEN] * 5)] * 4 + [TEN]) == 50


def test_every_page_past_the_first_counts(pdf):
    """20 lines on page 2 are 21 with the rounding, and 3 on page 3 make 24 and a half: 25, and one more to be safe."""
    pages, paragraphs = letter(23)
    x = pdf(pages[0], pages[1][:20], rows([t for _, _, t in pages[1][20:]]))
    assert pasted_letter.words_over(x, paragraphs) == 250


def test_there_is_always_something_to_cut(pdf):
    assert pasted_letter.words_over(pdf(rows(["Hello"]), []), ["Hello"]) == 5
    assert pasted_letter.words_over(pdf([], []), []) == 5, "a PDF without text is no reason to stop"


# ------------------------------------------------------------------ the number on the page is the one that was measured

def test_a_letter_that_is_too_long_says_the_measured_number(pdf, monkeypatch, tmp_path, cfg):  # noqa: F811
    pages, paragraphs = letter(6)

    def made(docx, out, looks, most, build, cfg):
        build(looks[-1])
        write_pdf(out, pages)
        return looks[-1], fit.pdf_pages(out)
    monkeypatch.setattr(fit, "make_fitted", made)
    draft = pasted_letter.prepare({"body": paragraphs[0], "company": "Example", "role": "", "to_name": ""}, HEADER, MASTER, cfg)
    pasted_letter.make_files(draft, {"header": HEADER}, {**cfg, "output_dir": str(tmp_path)})
    assert (draft.pasted["pages"], draft.pasted["cut"]) == (2, 80) and "Too long for one page. Cut about 80 words." in draft.style_notes
