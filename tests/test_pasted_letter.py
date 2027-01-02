"""Convert to cover letter: cleaning, notes, the fitting order and the files. Made-up text, no AI and no Word."""
from __future__ import annotations

import json

import pytest
from docx import Document
from docx.shared import Inches, Pt

from resume_forge import fit
from resume_forge import pasted_letter as pl
from resume_forge.messages import Draft
from resume_forge.pasted_letter import LOOKS, START, adjustments, check_lightly, clean, greeting, make_files, prepare
from test_messages import MASTER, cfg  # noqa: F401 (fixture)

HEADER = ["Alex Rivera", "Larkspur Hollow, OR | (555) 010-0100 | alex.rivera@example.com | linkedin.com/in/alex-example"]
ONE = "I am applying for the SOC Analyst role at Example Harbor Services. My work covers alert review."
TWO = "At my analyst job I scanned 90 servers with Nessus every quarter."
ASK = "Could we talk about the role? Thank you for your time."
BODY = "\n\n".join((ONE, TWO, ASK))
EMPLOYERS = {**MASTER, "experience": [{"company": "Northwind Data Services, Inc.", "bullets": []}, {"company": "Contoso", "bullets": []}]}


def form(body=BODY, **k):
    return {"body": body, "company": "Example Harbor Services", "role": "SOC Analyst I", "to_name": "", **k}


# ------------------------------------------------------------------ cleaning

def test_a_plain_body_is_left_as_it_is():
    c = clean(BODY, HEADER)
    assert c.paragraphs == [ONE, TWO, ASK] and c.removed == [] and not c.kept_above


@pytest.mark.parametrize("top,what", [
    ("Dear Hiring Manager,", ["Greeting"]), ("Dear Ms. Lee:", ["Greeting"]), ("Dear Hiring Manager", ["Greeting"]), ("To Whom It May Concern:", ["Greeting"]), ("Hello Sam,", ["Greeting"]),
    ("December 26, 2026\n\nDear Hiring Team,", ["Date", "Greeting"]), ("26 Dec 2026\nDear Sam Lee,", ["Date", "Greeting"]), ("12/26/2026", ["Date"]), ("[Date]", ["Date"]),
    ("Alex Rivera\nLarkspur Hollow, OR | (555) 010-0100 | alex.rivera@example.com\n\nDecember 26, 2026\n\nDear Hiring Manager,", ["Contact details"] * 2 + ["Date", "Greeting"]),
    ("ALEX RIVERA\nPhone: 555.010.0100\nEmail: alex.rivera@example.com\nhttps://www.linkedin.com/in/alex-example", ["Contact details"] * 4)])
def test_what_code_adds_itself_is_removed_from_the_top(top, what):
    c = clean(f"{top}\n\n{BODY}", HEADER)
    assert c.paragraphs == [ONE, TWO, ASK] and [w for w, _ in c.removed] == what


@pytest.mark.parametrize("end", [
    "Sincerely,\nAlex Rivera", "Sincerely,\n\nAlex Rivera\nalex.rivera@example.com", "Best regards,\nAlex", "Sincerely, Alex Rivera", "Thank you,\nAlex Rivera",
    "Yours truly,", "Alex Rivera", "Respectfully,\n[Your Name]", "Kind regards,\nAlex Rivera\n(555) 010-0100 | linkedin.com/in/alex-example"])
def test_a_sign_off_is_removed(end):
    c = clean(f"{BODY}\n\n{end}", HEADER)
    assert c.paragraphs == [ONE, TWO, ASK] and c.removed and {w for w, _ in c.removed} <= {"Sign-off", "Contact details"}


@pytest.mark.parametrize("text", [
    "Dear to me is the idea of careful work. I bring it to every shift.", "Thank you for your time.", "Best of all, I like night shifts.",
    "I started on May 5, 2024 and still work there.", "You can reach me at alex.rivera@example.com any day.", "Regards for detail matter in this work."])
def test_sentences_that_look_similar_stay(text):
    assert clean(f"{ONE}\n\n{text}", HEADER).paragraphs == [ONE, text] and clean(f"{text}\n\n{ONE}", HEADER).paragraphs == [text, ONE]


def test_a_greeting_on_the_line_of_the_first_paragraph():
    c = clean(f"Dear Hiring Manager, {ONE}\n\n{TWO}", HEADER)
    assert c.paragraphs == [ONE, TWO] and c.removed == [["Greeting", "Dear Hiring Manager,"]]


def test_other_text_above_the_greeting_is_kept_and_said():
    c = clean(f"Re: SOC Analyst I\n\nDear Hiring Manager,\n\n{BODY}", HEADER)
    assert c.paragraphs[0] == "Re: SOC Analyst I" and c.kept_above
    assert any("above the greeting" in x for x in prepare(form(f"Re: SOC Analyst I\n\nDear Hiring Manager,\n\n{BODY}"), HEADER, MASTER, pl_cfg()).style_notes)


def test_only_spaces_and_line_breaks_change():
    odd = f"  {ONE.replace(' ', '  ', 2)}\r\n\r\n\r\n{TWO.replace(' ', chr(160), 1)}\t\r\n \r\n\u200b{ASK}"
    assert clean(odd, HEADER).paragraphs == [ONE, TWO, ASK]
    kept = "**Bold**, \"quotes\" \u2014 a dash & <b>tags</b>!"
    assert clean(kept, HEADER).paragraphs == [kept]


def test_lines_cut_by_a_mail_program_become_one_paragraph_again():
    assert clean(f"{ONE[:40]}\n{ONE[40:].strip()}\n\n{TWO}", HEADER).paragraphs == [" ".join(f"{ONE[:40]} {ONE[40:]}".split()), TWO]
    assert clean(f"{ONE}\n{TWO}\n{ASK}", HEADER).paragraphs == [ONE, TWO, ASK]                 # no empty line at all


@pytest.mark.parametrize("name,said", [("", "Dear Hiring Manager,"), ("Sam Lee", "Dear Sam Lee,"), ("  Dear Ms. Lee, ", "Dear Ms. Lee,")])
def test_the_greeting(name, said):
    assert greeting(name) == said


@pytest.mark.parametrize("body", ["", "  \n\n ", "Dear Hiring Manager,\n\nSincerely,\nAlex Rivera", "x" * 20_001])
def test_nothing_to_build_from_is_said(body):
    with pytest.raises(pl.LetterError):
        prepare(form(body), HEADER, MASTER, pl_cfg())


def pl_cfg():
    from resume_forge.cli import load_config
    from test_messages import ROOT
    return load_config(ROOT / "config.example.yaml")


# ------------------------------------------------------------------ notes

def notes(text, master=EMPLOYERS, company="Example Harbor Services"):
    return " | ".join(check_lightly([text], master, company, "SOC Analyst I", pl_cfg()))


@pytest.mark.parametrize("text,said", [
    ("One \u2014 two \u2013 three", "2 em or en dashes"), ("Great!", "1 exclamation mark"),
    ("Too short.", "2 words; the aim is 275 to 375"), ("word " * 376, "376 words"), ("word " * 274, "274 words"),
    ("At NorthWind data services I worked.", "\"Northwind Data Services\" on your master"), ("I left Northwnd Data Services in May.", "\"Northwnd Data Services\" is"),
    ("At Northwind, I watched alerts.", "\"Northwind\" is \"Northwind Data Services\""), ("At Fabrikam, I watched alerts.", "\"Fabrikam\" is not an employer"),
    ("At [job 1], I watched alerts.", "[job 1] stands for an employer")])
def test_each_note(text, said):
    assert said in notes(text)


@pytest.mark.parametrize("text", ["At Northwind Data Services, I watched alerts.", "At Northwind Data Services, Inc., I watched alerts.", "At Contoso, I watched alerts.",
                                  "I want to join Example Harbor Services as a SOC Analyst.", "I keep data and services running.", "With data in mind, I watch services.", "I left Contoso's team in May."])
def test_a_right_name_gets_no_note(text):
    assert "master" not in notes(text) and "employer" not in notes(text)


def test_a_good_length_has_no_notes():
    assert notes("word " * 300) == ""


# ------------------------------------------------------------------ one page

def test_the_order_and_the_limits_of_the_steps():
    fields = ("after", "line", "margin", "body")
    changed = [next(f for f in fields if getattr(a, f) != getattr(b, f)) for a, b in zip(LOOKS, LOOKS[1:])]
    assert list(dict.fromkeys(changed)) == list(fields) and changed == sorted(changed, key=fields.index)
    assert all(getattr(b, f) <= getattr(a, f) for a, b in zip(LOOKS, LOOKS[1:]) for f in fields)
    last = LOOKS[-1]
    assert (last.line, last.margin, last.body) == (1.0, 0.6, 10.5) and last.after > 0


@pytest.mark.parametrize("need", range(len(LOOKS)))
def test_it_stops_as_soon_as_it_fits(need):
    tried = []
    look, n = fit.first_that_fits(LOOKS, lambda x: tried.append(x) or (1 if LOOKS.index(x) >= need else 2), 1)
    assert look == LOOKS[need] and n == 1 and len(tried) <= 6


def test_at_the_limits_it_stays_readable():
    assert fit.first_that_fits(LOOKS, lambda x: 2, 1) == (LOOKS[-1], 2)


def test_what_was_adjusted_is_said():
    assert adjustments(START) == [] and [x.split(":")[0] for x in adjustments(LOOKS[-1])] == ["Space between paragraphs", "Line spacing", "Margins", "Text size"]
    assert adjustments(LOOKS[1]) == ["Space between paragraphs: 10 to 9 pt"] and "1.15 to single" in adjustments(LOOKS[-1])[1]


class Converter:
    """Stands in for Word: the PDF is not read, and the page count comes from the test."""
    def __init__(self):
        self.closed = 0

    def convert(self, docx, pdf):
        pdf.write_bytes(b"%PDF fake")

    def close(self):
        self.closed += 1


@pytest.fixture
def word(monkeypatch):
    c = Converter()
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: c)
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 1)
    return c


def test_the_files(cfg, tmp_path, word):  # noqa: F811
    cfg["output_dir"] = str(tmp_path)
    d = prepare(form(f"Dear X,\n\n{BODY}\n\nSincerely,\nAlex Rivera", to_name="Sam Lee"), HEADER, MASTER, cfg)
    files = make_files(d, {"header": HEADER}, cfg)
    assert [p.name for p in files.values()] == ["Alex_Rivera_Cover_Letter_Example_Harbor_Services.docx", "Alex_Rivera_Cover_Letter_Example_Harbor_Services.pdf"]
    lines = [p.text for p in Document(str(files["docx"])).paragraphs]
    assert lines[3:] == ["Dear Sam Lee,", ONE, TWO, ASK, "Sincerely,", "Alex Rivera"] and lines[0] == "Alex Rivera" and word.closed == 1
    assert d.pasted["pages"] == 1 and d.pasted["adjustments"] == [] and Draft.from_dict(json.loads(json.dumps(d.to_dict()))) == d
    assert "not source-checked" in d.report() and "Greeting: Dear X," in d.report() and "Too long" not in d.report()


def test_the_header_scales_with_the_text(cfg, tmp_path, word, monkeypatch):  # noqa: F811
    cfg["output_dir"] = str(tmp_path)
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 2)
    monkeypatch.setattr(pl, "words_over", lambda *a: 40)
    d = prepare(form(), HEADER, MASTER, cfg)
    doc = Document(str(make_files(d, {"header": HEADER}, cfg)["docx"]))
    size = {p.style.name: p.style.font.size.pt for p in doc.paragraphs}
    assert size == {"RF Name": 19.0, "RF Contact": 10.0, "RF Body": 10.5}
    assert doc.sections[0].left_margin == doc.sections[0].top_margin == Inches(0.6) and doc.styles["RF Body"].paragraph_format.line_spacing == 1.0
    assert doc.styles["RF Body"].paragraph_format.space_after == Pt(4)
    assert d.style_notes[0] == "Too long for one page. Cut about 40 words." and d.pasted["pages"] == 2 and len(d.pasted["adjustments"]) == 4
