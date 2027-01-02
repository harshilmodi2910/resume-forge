"""Ranking the labs entry last, preferring role-specific bold terms, and page fitting with
tighter top and bottom margins. All people, companies and links are made up."""
from __future__ import annotations

import copy
import zipfile
from pathlib import Path

import pytest
from docx import Document

from test_regressions import CFG, keep_all_answer, make_master, tailor

LABS = "Hands-On Practice Labs (Cyber Range)"


def master_with_labs(others: int | None = None) -> dict:
    m = make_master()
    if others is not None:
        keep = [p for p in m["projects"] if p["id"] in ("proj1", "proj2", "proj3")]   # required + preferred
        rest = [p for p in m["projects"] if p not in keep]
        m["projects"] = keep + rest[: others - len(keep)]
    n = max(int(p["id"][4:]) for p in m["projects"]) + 1
    m["projects"].append({"id": f"proj{n}", "name": LABS, "context": "", "dates": "", "links": [],
                          "kind": "project", "inline": False,
                          "bullets": [{"id": f"proj{n}_b1", "text": "Completed guided range exercises on web "
                                       "attack detection and packet filtering in a simulated network."}]})
    return m


def cfg_rank_last() -> dict:
    cfg = copy.deepcopy(CFG)
    cfg["projects"]["rank_last"] = ["Hands-On Practice Labs"]
    return cfg


def labs_id(m):
    return next(p["id"] for p in m["projects"] if p["name"] == LABS)


def answer_ranking_labs_first(m):
    a = keep_all_answer(m)
    lid = labs_id(m)
    for p in a["projects"]:
        p["rank"] = 1 if p["id"] == lid else int(p["id"][4:]) + 1
    return a


# ---------------------------------------------------------------- 1. labs ranked last

def test_rank_last_is_read_from_config():
    from resume_forge.selection import make_selection
    m = master_with_labs()
    sel = make_selection(m, cfg_rank_last())
    assert sel.rank_last == [labs_id(m)]


def test_labs_not_shown_when_six_real_projects_exist(tmp_path):
    m = master_with_labs()                                   # 7 real projects + labs
    ai, plan, _ = tailor(answer_ranking_labs_first(m), tmp_path, m, cfg=cfg_rank_last())
    shown = [p["name"] for p in plan["projects"] if p["selected"]]
    assert LABS not in shown and len(shown) == 6


def test_labs_shown_only_when_fewer_than_six_real_projects(tmp_path):
    m = master_with_labs(others=5)                           # 5 real projects + labs
    ai, plan, _ = tailor(answer_ranking_labs_first(m), tmp_path, m, cfg=cfg_rank_last())
    sel = {p["id"]: p for p in plan["projects"] if p["selected"]}
    assert labs_id(m) in sel
    others = [p["rank"] for pid, p in sel.items() if pid != labs_id(m)]
    assert sel[labs_id(m)]["rank"] > max(others)             # so fitting drops it first


# ---------------------------------------------------------------- 2. bold preference

JD = ("We need SIEM, Splunk, MITRE ATT&CK and Incident Response skills, plus DNS, DHCP and HTTP. "
      "You will triage alerts.")
REQ = {"role_title": "SOC Analyst", "required_skills": ["SIEM", "Splunk", "MITRE ATT&CK", "Incident Response",
                                                        "DNS", "DHCP", "HTTP"],
       "preferred_skills": [], "duties": ["triage alerts"]}


def row(bid, text, bold, rank, pos=0):
    return {"id": bid, "text": text, "bold": list(bold), "rank": rank, "pos": pos, "action": "keep"}


def plan_of(*rows):
    return {"experience": [{"id": "exp1", "bullets": list(rows)}], "projects": []}


def matcher():
    import yaml
    from resume_forge.jdmatch import JDMatcher
    root = Path(__file__).resolve().parents[1]
    return JDMatcher.from_cfg(yaml.safe_load((root / "config.example.yaml").read_text(encoding="utf-8")))


def test_basic_terms_are_in_the_example_config():
    m = matcher()
    for t in ("DNS", "DHCP", "HTTP"):
        assert m.is_basic(t)
    for t in ("SIEM", "MITRE ATT&CK", "Incident Response", "Splunk"):
        assert not m.is_basic(t)


def test_specific_required_skill_replaces_a_basic_protocol():
    from resume_forge.tailor import prefer_specific_bold
    b = row("exp1_b1", "Resolved DNS and DHCP tickets and tuned Splunk alerts for the SIEM.", ["DNS", "DHCP"], 1)
    notes = prefer_specific_bold(plan_of(b), REQ, JD, matcher())
    assert b["bold"] == ["Splunk", "SIEM"]
    assert notes


def test_one_basic_term_kept_beside_a_specific_one_when_only_one_specific_fits():
    from resume_forge.tailor import prefer_specific_bold
    b = row("exp1_b1", "Resolved DNS and DHCP tickets and tuned Splunk alerts.", ["DNS", "DHCP"], 1)
    prefer_specific_bold(plan_of(b), REQ, JD, matcher())
    assert b["bold"] == ["Splunk", "DNS"]                 # same number of terms; the specific one first


def test_bold_is_never_invented():
    from resume_forge.tailor import prefer_specific_bold
    plain = row("exp1_b1", "Tuned Splunk alerts for the SIEM.", [], 1)
    lower = row("exp1_b2", "Reviewed siem dashboards and DNS logs.", ["DNS"], 2)
    prefer_specific_bold(plan_of(plain, lower), REQ, JD, matcher())
    assert plain["bold"] == []                            # no AI bold, none added
    assert lower["bold"] == ["DNS"]                       # "siem" is not written as SIEM (V16 is case exact)


def test_specific_bold_is_kept_over_basic_bold_when_trimming():
    from resume_forge.tailor import strip_excess_bold
    basic = row("exp1_b1", "Resolved DNS tickets.", ["DNS"], 1, 0)
    specific = row("exp1_b2", "Tuned SIEM rules.", ["SIEM"], 2, 1)
    strip_excess_bold(plan_of(basic, specific), matcher())          # 2 bullets: at most 1 with bold
    assert specific["bold"] == ["SIEM"] and basic["bold"] == []


def test_prompt_tells_the_ai_the_preference():
    from resume_forge import rules
    assert "basic protocols" in rules._OUTPUT_INSTRUCTIONS


# ---------------------------------------------------------------- 3. margins and header/footer

def build(tmp_path, **settings):
    from resume_forge.build import Settings, build_docx
    from resume_forge.selection import make_selection
    from resume_forge.tailor import AIResult, all_bullets, build_plan
    m = make_master()
    bullets = {b["id"]: {"action": "keep", "text": b["text"], "rank": 1, "reason": "", "merged_from": [],
                         "bold": []} for _, _, b in all_bullets(m)}
    ai = AIResult(summary=[], skills=[{**s, "rank": 1} for s in m["skills"]], bullets=bullets, meta={})
    plan = build_plan(m, ai, "off", "", make_selection(m, CFG))
    return build_docx(plan, Settings(**settings), tmp_path / "r.docx", "Alex Rivera")


def test_header_and_footer_distance_and_empty_areas(tmp_path):
    path = build(tmp_path, margin=0.5, margin_tb=0.4)
    sec = Document(str(path)).sections[0]
    assert sec.header_distance.inches == pytest.approx(0.3)
    assert sec.footer_distance.inches == pytest.approx(0.3)
    assert sec.top_margin.inches == pytest.approx(0.4) and sec.bottom_margin.inches == pytest.approx(0.4)
    assert sec.left_margin.inches == pytest.approx(0.5) and sec.right_margin.inches == pytest.approx(0.5)
    names = zipfile.ZipFile(path).namelist()
    assert not [n for n in names if "header" in n or "footer" in n]      # nothing in the header or footer


def test_top_bottom_follow_the_margin_until_their_own_step():
    from resume_forge.build import Settings
    assert Settings().top_bottom == 0.6
    assert Settings(margin=0.5).top_bottom == 0.5
    assert Settings(margin=0.5, margin_tb=0.4).top_bottom == 0.4
    assert Settings(margin=0.5, margin_tb=0.4).text_width_in == pytest.approx(7.5)


def test_tb_step_comes_right_after_the_margin_step():
    from resume_forge.fit import NUMERIC_STEPS
    attrs = [s[0] for s in NUMERIC_STEPS]
    assert attrs.index("margin_tb") == attrs.index("margin") + 1
    attr, low, step = NUMERIC_STEPS[attrs.index("margin_tb")]
    assert low == 0.4 and step == 0.05


class PagesByTopMargin:
    """Stands in for Word: reads the built .docx and reports 3 pages until the top and bottom
    margins are at most `fits_at` inches, as a resume just over 2 pages would."""
    name = "fake"

    def __init__(self, fits_at: float):
        self.fits_at = fits_at
        self.seen: list[tuple[float, float, float]] = []

    def convert(self, docx: Path, pdf: Path):
        from pypdf import PdfWriter
        doc = Document(str(docx))
        sec = doc.sections[0]
        size = doc.styles["RF Bullet"].font.size.pt
        self.seen.append((round(sec.top_margin.inches, 3), round(sec.left_margin.inches, 3), size))
        pages = 2 if sec.top_margin.inches <= self.fits_at + 1e-6 else 3
        w = PdfWriter()
        for _ in range(pages):
            w.add_blank_page(612, 792)
        with open(pdf, "wb") as f:
            w.write(f)


def fit_with(tmp_path, monkeypatch, fits_at):
    from resume_forge import fit as fitmod
    from resume_forge.selection import make_selection
    from resume_forge.tailor import AIResult, all_bullets, build_plan
    monkeypatch.setattr(fitmod, "last_page_fill", lambda pdf, margin_in: 0.9)   # page two well used
    m = make_master()
    bullets = {b["id"]: {"action": "keep", "text": b["text"], "rank": 1, "reason": "", "merged_from": [],
                         "bold": []} for _, _, b in all_bullets(m)}
    ai = AIResult(summary=[], skills=[{**s, "rank": 1} for s in m["skills"]], bullets=bullets, meta={})
    plan = build_plan(m, ai, "off", "", make_selection(m, CFG))
    conv = PagesByTopMargin(fits_at)
    res = fitmod.Fitter(plan, "Alex Rivera", tmp_path / "r.docx", tmp_path / "r.pdf", conv, "off").run()
    return res, conv


def test_just_over_two_pages_fits_by_top_bottom_margins_without_font_changes(tmp_path, monkeypatch):
    res, conv = fit_with(tmp_path, monkeypatch, fits_at=0.45)
    assert res.fits and res.pages == 2
    assert res.settings.font_step == 0                        # no font size changed
    assert all(size == 11 for _, _, size in conv.seen)
    assert res.settings.margin == pytest.approx(0.5)          # left and right stay at 0.5
    assert res.settings.top_bottom == pytest.approx(0.45)
    assert all(left >= 0.5 - 1e-6 for _, left, _ in conv.seen)
    assert not res.dropped_for_space and not res.skills_dropped
    assert any("margin_tb" in line for line in res.log)


def test_top_bottom_never_below_point_four(tmp_path, monkeypatch):
    res, conv = fit_with(tmp_path, monkeypatch, fits_at=0.3)      # never fits by margins alone
    assert min(top for top, _, _ in conv.seen) == pytest.approx(0.4)
    assert min(left for _, left, _ in conv.seen) == pytest.approx(0.5)


def test_margin_checks():
    from resume_forge.build import Settings
    from resume_forge.verify import margin_problems
    assert margin_problems(Settings(margin=0.5, margin_tb=0.4)) == []
    assert margin_problems(Settings(margin=0.45))
    assert margin_problems(Settings(margin=0.5, margin_tb=0.35))
