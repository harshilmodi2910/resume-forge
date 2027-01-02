"""Hyperlinks: the master's link targets are kept exactly as written (header and project
links); a link is built from the visible text only when the master has none (https:// in
front, mailto: for an email). Every link is dark blue #1F4E79, not underlined, same font and
size as the text around it; all other text stays black. Fictional data, except the last test,
which reads master.json when it is on this machine and needs Microsoft Word."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
LINK_BLUE = "1F4E79"


def plan(header, header_links=(), projects=()):
    return {"header": list(header), "header_links": [dict(x) for x in header_links],
            "headings": {"projects": "Projects"}, "summary": [], "skills": [], "experience": [],
            "projects": [dict(p) for p in projects], "certifications": [], "education": [], "education_bold": [],
            "other_sections": [], "project_display_names": {}}


HEADER = ["Alex Rivera", "Austin, TX | +1 (555) 010-0199 | alex.rivera@example.com",
          "github.com/alexrivera | alexrivera.example.com | linkedin.com/in/alexrivera"]
HEADER_LINKS = [{"text": "linkedin.com/in/alexrivera", "url": "https://www.linkedin.com/in/alexrivera"},
                {"text": "github.com/alexrivera", "url": "https://github.com/alexrivera?tab=repositories"}]
PROJECT = {"id": "proj1", "name": "Home SOC Lab", "context": "", "dates": "", "selected": True,
           "links": [{"text": "github.com/alexrivera/soc-lab", "url": "http://github.com/alexrivera/soc-lab/"}],
           "bullets": [{"id": "proj1_b1", "text": "Built a home lab with 3 virtual machines to test detection "
                                                  "rules for the team.", "bold": []}]}


def build(tmp_path, p, name="links"):
    from resume_forge.build import Settings, build_docx
    return build_docx(p, Settings(), tmp_path / f"{name}.docx", "Alex Rivera")


def links_in(docx_path):
    """[(visible text, target, run properties element)] for every hyperlink in the body."""
    doc = Document(str(docx_path))
    out = []
    for h in doc.element.body.iter(qn("w:hyperlink")):
        text = "".join(t.text or "" for t in h.iter(qn("w:t")))
        target = doc.part.rels[h.get(qn("r:id"))].target_ref
        out.append((text, target, [r.find(qn("w:rPr")) for r in h.iter(qn("w:r"))]))
    return out


# ------------------------------------------------------------------ convert

def test_convert_keeps_header_link_targets():
    from resume_forge.convert import header_links
    from resume_forge.extract import Line
    lines = [Line("Alex Rivera", source="header"),
             Line("github.com/alexrivera | linkedin.com/in/alexrivera", source="header",
                  links=list(HEADER_LINKS)),
             Line("alex.rivera@example.com", links=[{"text": "alex.rivera@example.com",
                                                     "url": "mailto:alex.rivera@example.com"}])]
    assert header_links(lines) == HEADER_LINKS + [{"text": "alex.rivera@example.com",
                                                   "url": "mailto:alex.rivera@example.com"}]


def test_build_plan_carries_header_links():
    from resume_forge.tailor import AIResult, build_plan
    from test_regressions import make_master
    m = make_master()
    m["header_links"] = list(HEADER_LINKS)
    p = build_plan(m, AIResult(summary=[], skills=[], bullets={}, meta={}), "off")
    assert p["header_links"] == HEADER_LINKS


# ------------------------------------------------------------------ targets

def test_master_targets_are_kept_exactly(tmp_path):
    got = {t: u for t, u, _ in links_in(build(tmp_path, plan(HEADER, HEADER_LINKS, [PROJECT])))}
    assert got["linkedin.com/in/alexrivera"] == "https://www.linkedin.com/in/alexrivera"
    assert got["github.com/alexrivera"] == "https://github.com/alexrivera?tab=repositories"
    assert got["github.com/alexrivera/soc-lab"] == "http://github.com/alexrivera/soc-lab/"


def test_links_built_from_text_only_without_a_master_target(tmp_path):
    proj = dict(PROJECT, links=[{"text": "github.com/alexrivera/soc-lab", "url": ""}])
    got = {t: u for t, u, _ in links_in(build(tmp_path, plan(HEADER, [], [proj])))}
    assert got["linkedin.com/in/alexrivera"] == "https://linkedin.com/in/alexrivera"
    assert got["alexrivera.example.com"] == "https://alexrivera.example.com"
    assert got["alex.rivera@example.com"] == "mailto:alex.rivera@example.com"
    assert got["github.com/alexrivera/soc-lab"] == "https://github.com/alexrivera/soc-lab"
    assert not any("555" in t or "Austin" in t for t in got)          # phone and place are not links


def test_header_text_is_unchanged(tmp_path):
    from resume_forge.verify import _para_text
    doc = Document(str(build(tmp_path, plan(HEADER, HEADER_LINKS))))
    assert [_para_text(p) for p in doc.paragraphs[:3]] == HEADER


# ------------------------------------------------------------------ color

def test_every_link_is_dark_blue_not_underlined_same_font_and_size(tmp_path):
    links = links_in(build(tmp_path, plan(HEADER, HEADER_LINKS, [PROJECT])))
    assert len(links) == 5                      # email, github, site, linkedin, project
    for text, _, rprs in links:
        for rpr in rprs:
            assert rpr.find(qn("w:color")).get(qn("w:val")) == LINK_BLUE, text
            assert rpr.find(qn("w:u")).get(qn("w:val")) == "none", text
            assert rpr.find(qn("w:sz")) is None, text                 # size comes from the style
            assert rpr.find(qn("w:rFonts")).get(qn("w:ascii")) == "Calibri"


def test_all_other_text_stays_black(tmp_path):
    doc = Document(str(build(tmp_path, plan(HEADER, HEADER_LINKS, [PROJECT]))))
    for r in doc.element.body.iter(qn("w:r")):
        if r.getparent().tag == qn("w:hyperlink"):
            continue
        color = r.find(qn("w:rPr")).find(qn("w:color"))
        assert color is None or color.get(qn("w:val")) in ("000000", "auto")


def test_final_check_allows_link_blue_only_on_links(tmp_path):
    from resume_forge.verify import color_problems
    path = build(tmp_path, plan(HEADER, HEADER_LINKS, [PROJECT]))
    assert color_problems(Document(str(path))) == []

    doc = Document(str(path))                    # link blue on ordinary text fails
    run = next(r for r in doc.element.body.iter(qn("w:r")) if r.getparent().tag != qn("w:hyperlink"))
    run.find(qn("w:rPr")).find(qn("w:color")).set(qn("w:val"), LINK_BLUE)
    assert any("not black" in p for p in color_problems(doc))

    doc = Document(str(path))                    # any other color on a link fails
    h = next(doc.element.body.iter(qn("w:hyperlink")))
    h.find(".//" + qn("w:color")).set(qn("w:val"), "FF0000")
    assert any("link" in p and "FF0000" in p for p in color_problems(doc))

    doc = Document(str(path))                    # an underlined link fails
    next(doc.element.body.iter(qn("w:hyperlink"))).find(".//" + qn("w:u")).set(qn("w:val"), "single")
    assert any("underlined" in p for p in color_problems(doc))


# ------------------------------------------------------------------ real master, Word

def _word():
    from word_helper import timed_word
    return timed_word()


def test_linkedin_link_in_built_docx_and_pdf(tmp_path):
    path = ROOT / "master.json"
    if not path.exists():
        pytest.skip("needs master.json (never committed)")
    m = json.loads(path.read_text(encoding="utf-8"))
    # The master's own target, exactly as written (it may end with "/").
    want = next((lk["url"] for lk in m.get("header_links", []) if "linkedin.com/in/" in lk["url"]), None)
    assert want, "reconvert the master first"
    docx = build(tmp_path, plan(m["header"], m["header_links"]), "real")
    shown = re.sub(r"^https?://(www\.)?", "", want).rstrip("/")
    assert (shown, want) in [(t, u) for t, u, _ in links_in(docx)]
    conv = _word()
    try:
        pdf = tmp_path / "real.pdf"
        conv.convert(docx, pdf)
    finally:
        conv.close()
    import pdfplumber
    with pdfplumber.open(str(pdf)) as doc:
        uris = [h.get("uri") for pg in doc.pages for h in pg.hyperlinks]
    assert want in uris, uris
