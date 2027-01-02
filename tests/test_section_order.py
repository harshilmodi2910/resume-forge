"""One order for the sections of every resume, and what the page fitter may take away (resume_forge_spec.md 10.2 and 12.1)."""
import copy

import pytest
from docx import Document
from pypdf import PdfWriter

from resume_forge import fit as fitmod
from resume_forge import own_letter
from resume_forge.build import SECTION_ORDER, Settings, build_docx
from resume_forge.master import to_docx
from resume_forge.selection import MIN_PROJECTS, make_selection
from resume_forge.tailor import AIResult, all_bullets, build_plan
from resume_forge.verify import order_problems
from test_regressions import CFG, make_master

HEADS = ["Summary", "Education", "Certifications", "Technical Skills", "Professional Experience", "Projects"]


def heads(path) -> list[str]:
    return [p.text for p in Document(str(path)).paragraphs if p.style.name == "RF Section"]


def full_master() -> dict:
    m = make_master()
    m["summary"] = [{"id": "sum1", "text": "Security analyst with two years of alert triage."}]
    m["certifications"] = m["certifications"] or ["CompTIA Security+ | CompTIA - Issued Mar 2025"]
    m["other_sections"] = [{"heading": "Awards", "lines": ["Dean's list, 2023"]}]
    m["layout"]["headings"]["skills"] = "Skills"
    return m


def plan_of(m, summary=True, **cfg):
    bullets = {b["id"]: {"action": "keep", "text": b["text"], "rank": 1, "reason": "", "merged_from": [], "bold": []} for _, _, b in all_bullets(m)}
    ai = AIResult(summary=[x["text"] for x in m["summary"]] if summary else [], skills=[{**s, "rank": 1} for s in m["skills"]], bullets=bullets, meta={})
    return build_plan(m, ai, "on" if summary else "off", "", make_selection(m, {**CFG, **cfg}))


def test_the_order_is_in_one_place():
    assert SECTION_ORDER == ("summary", "education", "certifications", "skills", "experience", "projects")


@pytest.mark.parametrize("summary", [True, False])
def test_a_resume_has_the_new_order_and_other_sections_last(tmp_path, summary):
    path = build_docx(plan_of(full_master(), summary), Settings(), tmp_path / "a.docx", "Alex Rivera")
    assert heads(path) == [*(HEADS if summary else HEADS[1:]), "Awards"]


def test_the_heading_is_technical_skills_whatever_the_master_says(tmp_path):
    m = full_master()
    for name in ("Skills", "Core Competencies"):
        m["layout"]["headings"]["skills"] = name
        assert "Technical Skills" in heads(build_docx(plan_of(m), Settings(), tmp_path / "a.docx", "A"))
    m["layout"]["headings"]["skills"] = "SKILLS"          # a master whose headings are in capitals
    assert "TECHNICAL SKILLS" in heads(build_docx(plan_of(m), Settings(), tmp_path / "a.docx", "A"))


def test_the_master_download_keeps_its_own_heading(tmp_path):
    (tmp_path / "m.docx").write_bytes(to_docx(full_master()))
    assert "Skills" in heads(tmp_path / "m.docx") and "Technical Skills" not in heads(tmp_path / "m.docx")


def test_the_final_check_sees_a_wrong_order():
    assert order_problems(["Education", "Technical Skills", "Projects"], {}) == []
    said = order_problems(["Education", "Projects", "Technical Skills"], {})
    assert len(said) == 1 and "Projects" in said[0] and "Technical Skills" in said[0]


def test_the_text_for_chat_chat_has_the_same_order():
    lines = own_letter.resume_text(plan_of(full_master())).split("\n")
    assert [x for x in lines if x in HEADS] == HEADS[1:]


# ------------------------------------------------------------------ the page fitter

class Pages:
    """Stands in for Word: 3 pages until ok(document) is true. Keeps what each version looked like."""
    name = "fake"

    def __init__(self, ok):
        self.ok, self.seen = ok, []

    def convert(self, docx, pdf):
        doc = Document(str(docx))
        size = doc.styles["RF Bullet"].font.size.pt
        lines = [p.text for p in doc.paragraphs]
        titles = [p.text for p in doc.paragraphs if p.style.name.startswith("RF Entry")]
        self.seen.append({"size": size, "lines": lines, "titles": titles})
        w = PdfWriter()
        for _ in range(2 if self.ok(self.seen[-1]) else 3):
            w.add_blank_page(612, 792)
        with open(pdf, "wb") as f:
            w.write(f)


def fitted(tmp_path, monkeypatch, ok, m=None, summary_setting="auto"):
    monkeypatch.setattr(fitmod, "last_page_fill", lambda pdf, margin: 0.9)
    m = m or many_projects()
    conv = Pages(ok)
    res = fitmod.Fitter(plan_of(m, projects={"total": 7, "required": ["Kept One", "Kept Two"], "max_bullets": 2}), "A", tmp_path / "a.docx", tmp_path / "a.pdf",
                        conv, summary_setting).run()
    return res, conv


def many_projects():
    m = full_master()
    first = m["projects"][0]
    m["projects"] = []
    for n, name in enumerate(("Side A", "Side B", "Side C", "Side D", "Side E", "Kept One", "Kept Two"), 1):
        p = copy.deepcopy(first)
        p.update(id=f"proj{n}", name=f"{name} | Python", context="", dates="")
        p["bullets"] = [{"id": f"proj{n}_b1", "text": f"Built tool number {n} in Python for a class of 20 students."}]
        m["projects"].append(p)
    return m


def shown(res):
    return [p["name"].split(" |")[0] for p in res.plan["projects"] if p["selected"]]


def test_at_least_five_projects_stay_and_required_ones_always(tmp_path, monkeypatch):
    assert MIN_PROJECTS == 5
    res, _ = fitted(tmp_path, monkeypatch, lambda d: False)
    assert len(shown(res)) == 5 and {"Kept One", "Kept Two"} <= set(shown(res))


def test_a_project_goes_before_the_text_gets_smaller(tmp_path, monkeypatch):
    res, conv = fitted(tmp_path, monkeypatch, lambda d: sum(t.startswith(("Side", "Kept")) for t in d["titles"]) <= 6)
    assert res.fits and len(shown(res)) == 6 and res.settings.body == 11
    assert all(x["size"] == 11 for x in conv.seen)


def test_the_text_never_goes_below_ten_and_the_summary_goes_last(tmp_path, monkeypatch):
    res, conv = fitted(tmp_path, monkeypatch, lambda d: False)
    assert min(x["size"] for x in conv.seen) == 10 and res.summary_dropped
    gone = next(n for n, x in enumerate(conv.seen) if "Summary" not in x["lines"])
    assert gone == len(conv.seen) - 1 and conv.seen[gone - 1]["size"] == 10


def test_education_certifications_and_job_bullets_are_never_touched(tmp_path, monkeypatch):
    m = many_projects()
    res, conv = fitted(tmp_path, monkeypatch, lambda d: False, m)
    fixed = [x.replace("\t", "") for x in m["education"] + m["certifications"]] + [b["text"] for e in res.plan["experience"] for b in e["bullets"]]
    for x in conv.seen:
        have = [t.replace("\t", "") for t in x["lines"]]
        assert not [f for f in fixed if f not in have]
