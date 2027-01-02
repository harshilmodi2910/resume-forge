import pytest
from docx import Document
from docx.oxml.ns import qn

from resume_forge.build import RF_STYLES, Settings, build_docx
from resume_forge.measure import skill_lines
from resume_forge.selection import make_selection
from resume_forge.tailor import AIResult, all_bullets, build_plan


@pytest.fixture
def plan(sample_master):
    bullets = {b["id"]: {"action": "keep", "text": b["text"], "rank": 1, "reason": "", "status": "ok",
                         "merged_from": [], "bold": []}
               for _, _, b in all_bullets(sample_master)}
    bullets["exp1_b1"]["bold"] = ["Splunk"]
    ai = AIResult(summary=["Security analyst."], skills=[{**s, "rank": 1} for s in sample_master["skills"]],
                  bullets=bullets, meta={})
    sel = make_selection(sample_master, {"experience_bullets": {"exp1": 5, "exp2": 4},
                                         "projects": {"total": 6, "required": [], "preferred": []}})
    return build_plan(sample_master, ai, "on", "", sel)


def _texts(doc):
    from resume_forge.verify import _para_text
    return [_para_text(p) for p in doc.paragraphs]


def test_docx_follows_section_10(tmp_path, plan):
    path = build_docx(plan, Settings(), tmp_path / "r.docx", "Jordan Avery")
    doc = Document(str(path))
    texts = _texts(doc)
    styles = [p.style.name for p in doc.paragraphs]
    assert texts[0] == "Jordan Avery" and styles[0] == "RF Name"
    assert all(s in RF_STYLES for s in styles)
    assert all(t.strip() for t in texts)                      # no blank spacer paragraphs

    # Headings keep the master's text, in the one order of every resume (the sample uses capitals)
    heads = [t for t, s in zip(texts, styles) if s == "RF Section"]
    assert heads == ["SUMMARY", "EDUCATION", "CERTIFICATIONS", "TECHNICAL SKILLS", "EXPERIENCE", "PROJECTS",
                     "VOLUNTEER"]
    # Two-line experience entry; the first entry under a heading uses RF Entry First
    i = texts.index("Junior Security Analyst\tJun 2024 - Present")
    assert styles[i] == "RF Entry First"
    assert texts[i + 1] == "Northwind Data Systems\tReston, VA" and styles[i + 1] == "RF Sub"
    j = texts.index("IT Support Specialist\tAug 2022 - May 2024")
    assert styles[j] == "RF Entry"
    sub_runs = doc.paragraphs[i + 1].runs
    assert sub_runs[0].italic and not sub_runs[1].italic        # company italic, location regular

    # Project line: bold name, italic tech/label, link at the right as a hyperlink without https
    k = next(n for n, t in enumerate(texts) if t.startswith("Azure Sentinel Home Lab"))
    assert texts[k].endswith("\texample.com/jordan-avery/sentinel-lab")
    assert doc.paragraphs[k]._p.find(qn("w:hyperlink")) is not None

    # Bullets of one entry keep with next, except the last one (10.5)
    job_bullets = doc.paragraphs[i + 2:i + 7]
    assert all(p.style.name == "RF Bullet" for p in job_bullets)
    assert [bool(p.paragraph_format.keep_with_next) for p in job_bullets] == [True] * 4 + [False]

    # Fixed lines are exact
    for line in plan["education"] + plan["certifications"] + plan["header"]:
        assert line in texts

    # No direct size/spacing on paragraphs or runs; Calibri and black everywhere
    for p in doc.paragraphs:
        ppr = p._p.pPr
        if ppr is not None:
            assert ppr.find(qn("w:spacing")) is None and ppr.find(qn("w:numPr")) is None
        for r in p._p.iter(qn("w:r")):
            rpr = r.find(qn("w:rPr"))
            assert rpr.find(qn("w:sz")) is None
            assert rpr.find(qn("w:rFonts")).get(qn("w:ascii")) == "Calibri"
            assert rpr.find(qn("w:rFonts")).get(qn("w:eastAsia")) == "Calibri"
    st = doc.styles
    assert st["RF Name"].font.size.pt == 20 and st["RF Contact"].font.size.pt == 10.5
    assert st["RF Section"].font.size.pt == 12 and st["RF Bullet"].font.size.pt == 11
    assert st["RF Skill"].font.size.pt == 11 and st["RF Sub"].font.size.pt == 11
    assert st["RF Section"].paragraph_format.space_before.pt == 10
    assert st["RF Entry"].paragraph_format.space_before.pt == 6
    assert st["RF Entry First"].paragraph_format.space_before.pt == 0
    assert st["RF Bullet"].paragraph_format.keep_together
    bdr = st["RF Section"].element.pPr.find(qn("w:pBdr")).find(qn("w:bottom"))
    assert (bdr.get(qn("w:sz")), bdr.get(qn("w:space")), bdr.get(qn("w:color"))) == ("6", "1", "000000")
    assert doc.sections[0].left_margin.inches == pytest.approx(0.6)
    assert doc.core_properties.author == "Jordan Avery"
    assert [r.text for p in doc.paragraphs for r in p.runs if r.bold and p.style.name == "RF Bullet"] == ["Splunk"]


def test_font_scaling_keeps_hierarchy():
    s = Settings(font_step=2)
    assert (s.name, s.contact, s.heading, s.body) == (19.0, 10.0, 11.0, 10.0)
    assert s.heading >= s.body + 1


def test_skill_line_measure():
    s = Settings()
    assert skill_lines("Tools", ["Git", "Bash"], s) == 1
    assert skill_lines("Tools", ["Something Long"] * 20, s) >= 3


def test_author_comes_from_header(tmp_path, plan):
    from resume_forge.build import author_from_header
    plan["header"][0] = "Alex Rivera"
    author = author_from_header(plan["header"])
    path = build_docx(plan, Settings(), tmp_path / "r.docx", author)
    assert Document(str(path)).core_properties.author == "Alex Rivera"
    with pytest.raises(ValueError):
        author_from_header([])


def test_summary_off_has_no_heading(tmp_path, plan):
    plan["summary"] = []
    path = build_docx(plan, Settings(), tmp_path / "r.docx", "Jordan Avery")
    assert "SUMMARY" not in _texts(Document(str(path)))
