"""The PDF text check: what a program reads in the finished PDF, against the text the file was built from (scoring/pdftext.py)."""
import pytest
from docx import Document

from pdf_sample import BROKEN, PLAN
from test_messages import cfg  # noqa: F401 (fixture)
from test_pasted_letter import word  # noqa: F401 (fixture)
from resume_forge import fit
from resume_forge.build import Settings, build_docx
from resume_forge.scoring import pdftext
from resume_forge.scoring.ats import audit_files

NAMES = ["PDF headings", "PDF contact details", "PDF characters", "PDF bullets", "PDF reading order"]


@pytest.fixture(scope="module")
def word_files(tmp_path_factory):
    """(docx, pdf) of the good and the broken sample, made by Word."""
    folder = tmp_path_factory.mktemp("word")
    try:
        c = fit.WordConverter()
    except Exception as e:      # noqa: BLE001
        pytest.skip(f"Microsoft Word is not here: {e}")
    try:
        out = {}
        for name, plan in (("good", PLAN), ("broken", BROKEN)):
            docx = build_docx(plan, Settings(), folder / f"{name}.docx", "Alex Rivera")
            c.convert(docx, docx.with_suffix(".pdf"))
            out[name] = docx, docx.with_suffix(".pdf")
        return out
    finally:
        c.close()


def rows(checks) -> dict[str, tuple[str, str]]:
    return {c.name: (c.status, c.detail) for c in checks}


def test_a_word_export_passes_every_item(word_files):
    got = rows(pdftext.check(*word_files["good"]))
    assert list(got) == NAMES and all(s == "pass" for s, _ in got.values()), got
    assert "5 headings" in got["PDF headings"][1] and "7 bullets" in got["PDF bullets"][1]
    for part in ("name", "email", "phone", "3 links", "location"):
        assert part in got["PDF contact details"][1]


def test_the_file_check_holds_the_five_items(word_files):
    r = audit_files(*word_files["good"])
    assert r.overall == "pass", rows(r.checks)
    assert [c.name for c in r.checks][-5:] == NAMES and "Reading order" not in [c.name for c in r.checks]


def test_a_broken_word_export_names_the_exact_text(word_files):
    got = rows(pdftext.check(word_files["good"][0], word_files["broken"][1]))
    status, said = got["PDF characters"]
    assert status == "warn"
    for part in ('"1/2" reads as "$1/2"', '"AI-written" reads as "Al-written"', "U+E0A1", "(CI/CD)"):
        assert part in said, part
    assert [got[n][0] for n in ("PDF headings", "PDF contact details", "PDF bullets")] == ["pass"] * 3, got


# ------------------------------------------------------------------ one mistake at a time, in the text itself

@pytest.fixture(scope="module")
def source(tmp_path_factory):
    return pdftext.source_of(Document(str(build_docx(PLAN, Settings(), tmp_path_factory.mktemp("s") / "a.docx", "A"))))


def as_read(source, change=lambda lines: lines) -> str:
    """The text of a good PDF, line by line, after a change."""
    return "\n".join(change([("\u2022 " if p.kind == "bullet" else "") + p.text.replace("\t", " ") for p in source]))


def said(source, change):
    return {k: v for k, v in rows(pdftext.compare(source, [as_read(source, change)])).items() if v[0] != "pass"}


def swap(a, b):
    return lambda lines: [x.replace(a, b) for x in lines]


def test_a_good_text_has_nothing_to_say(source):
    assert said(source, lambda x: x) == {}


@pytest.mark.parametrize("a, b, item, part", [
    ("alex.rivera@example.com", "alex.rivera", "PDF contact details", "email"), ("(555) 010-0199", "", "PDF contact details", "phone"),
    ("Larkspur Hollow, OR (Open to Relocation)", "Larkspur", "PDF contact details", "location"),
    ("linkedin.com/in/alex-example", "", "PDF contact details", "linkedin.com/in/alex-example"),
    ("Alex Rivera", "A1ex Rivera", "PDF contact details", "name"), ("Technical Skills", "", "PDF headings", "Technical Skills"),
    ("IOCs", "lOCs", "PDF characters", "lOCs"), ("VLANs", "VLAN5", "PDF characters", "VLAN5"), ("(CI/CD)", "(CI/ CD)", "PDF characters", "(CI/CD)"),
    ("30%", "$30%", "PDF characters", "$30%"), ("802.1X", "802.lX", "PDF characters", "802.lX"),
    ("Tier 1/2 tickets", "Tier1/2 tickets", "PDF characters", "Tier1/2"), ("emails", "ema\ufffdls", "PDF characters", "U+FFFD"),
    ("gateway", "gateway (cid:12)", "PDF characters", "(cid:12)")])
def test_each_mistake_is_named(source, a, b, item, part):
    found = said(source, swap(a, b))
    assert item in found and part in found[item][1], found


def test_a_dollar_or_al_that_the_source_has_is_fine(source):
    import copy
    mine = copy.deepcopy(source)
    mine[-1].text = "Saved $40 a month for Al Smith."
    assert rows(pdftext.compare(mine, [as_read(mine)]))["PDF characters"][0] == "pass"


def test_headings_in_the_wrong_order(source):
    def change(lines):
        a, b = lines.index("Education"), lines.index("Projects")
        return lines[:a] + lines[b:] + lines[a:b]
    found = said(source, change)
    assert "PDF headings" in found and "PDF reading order" in found


def test_a_bullet_without_a_marker(source):
    found = said(source, lambda lines: [x.removeprefix("\u2022 ") if "help desk calls" in x else x for x in lines])
    assert list(found) == ["PDF bullets"] and "Answered 20 help desk calls" in found["PDF bullets"][1]


def test_skill_lines_need_no_marker(source):
    assert not any(p.kind == "bullet" and p.text.startswith("Networks") for p in source)


def test_a_date_inside_a_bullet_is_a_reading_order_problem(source):
    found = said(source, swap("on the mail gateway", "on the Jan 2024 - Present mail gateway"))
    assert list(found) == ["PDF reading order"] and "Jan 2024 - Present" in found["PDF reading order"][1]


def test_lines_that_wrap_anywhere_a_word_ends_are_fine(source):
    def change(lines):
        text = "\n".join(lines)
        for a in ("network ", "end-to-", "Tier 1/", "least-"):
            text = text.replace(a, a.rstrip() + "\n")
        return text.split("\n")
    assert said(source, change) == {}


def test_what_only_the_second_reader_sees_is_told_too(source):
    got = rows(pdftext.compare(source, [as_read(source), as_read(source, swap("IOCs", "lOCs"))]))
    assert got["PDF characters"][0] == "warn" and "second reader" in got["PDF characters"][1]


def test_a_letter_gets_three_items(tmp_path):
    from resume_forge.build import build_letter
    from types import SimpleNamespace
    draft = SimpleNamespace(greeting="Dear Sam Lee,", paragraphs=["I scanned 90 servers for IOCs.", "Thank you."], closing="Sincerely,\nAlex Rivera")
    docx = build_letter(PLAN, draft, tmp_path / "l.docx", "Alex Rivera")
    src = pdftext.source_of(Document(str(docx)))
    got = rows(pdftext.compare(src, ["\n".join(p.text for p in src)], letter=True))
    assert list(got) == ["PDF contact details", "PDF characters", "PDF reading order"] and all(s == "pass" for s, _ in got.values()), got


def test_pdfium_writes_a_mark_for_a_hyphen_at_the_end_of_a_line(source):
    assert said(source, swap("least-privilege", "least\ufffeprivilege")) == {}


# ------------------------------------------------------------------ letters

def test_a_letter_keeps_the_check_apart_from_the_notes_the_ai_gets(cfg, tmp_path, word):  # noqa: F811
    from resume_forge.messages import Draft, Inputs, Maker, Sentence
    from test_messages import ASK, MASTER, NESSUS, made_run
    row = {"name": "PDF contact details", "ok": False, "said": "the location \"Larkspur Hollow, OR\" can't be read as written"}
    m = Maker(made_run(), MASTER, Inputs("cover_letter"), cfg)
    d = m.draft([Sentence(NESSUS, ["exp1_b2"]), Sentence(ASK, [], 2)])
    d.pdf_check = [row]
    assert "Larkspur" not in str(m.failed_checks(d)) and Draft.from_dict(d.to_dict()).pdf_check == [row] and m.recheck(d).pdf_check == [row]


def test_a_damaged_pdf_never_stops_a_letter(tmp_path):
    (tmp_path / "x.pdf").write_bytes(b"%PDF-1.4 broken")
    docx = build_docx(PLAN, Settings(), tmp_path / "x.docx", "A")
    assert pdftext.letter_rows(docx, tmp_path / "x.pdf") == [{"name": "PDF text", "ok": False, "said": "the PDF could not be read"}]
