"""Scoring without a tailor run, for the score command and the Score page: the master alone, the
master against a posting, and a finished .docx and .pdf. Nothing here writes a result file."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..privacy import hide_keys
from .match import MatchResult
from .quality import QualityResult, ResumeText


def score_master(master: dict, cfg: dict) -> tuple[ResumeText, QualityResult]:
    """Layer A on every bullet of the master, so verb repeats count across the whole pool."""
    from .quality import from_master, score_quality
    resume = from_master(master)
    return resume, score_quality(resume, cfg.get("scoring") or {})


def read_posting(jd: str, master: dict, cfg: dict):
    """The posting's requirements, by the same AI step as a tailor run (so from its cache when it can)."""
    from .. import jdextract
    return jdextract.prepare_job(hide_keys(jd.strip()), master, cfg, None, cfg["logs_dir"], datetime.now().strftime("%Y%m%d_%H%M%S"))


def score_posting(job, master: dict, cfg: dict) -> MatchResult:
    """The best Layer B match possible with the whole master."""
    from .match import score_ceiling
    from .profile import load_profile
    return score_ceiling(master, job.requirements, job.text, cfg, load_profile(cfg.get("profile_file") or "profile.yaml"))


def score_with_profile(plan: dict, settings, docx, pdf, pages: int, master: dict, cfg: dict, job, **how):
    """score_built() with your profile, for a resume that is scored outside a run (Just want file)."""
    from .profile import load_profile
    return score_built(plan, settings, docx, pdf, pages, master, cfg, job, load_profile(cfg.get("profile_file") or "profile.yaml"), **how)


def score_built(plan: dict, settings, docx: str | Path, pdf: str | Path, pages: int, master: dict, cfg: dict, job=None, profile=None, *,
                matcher=None, plan_to_match: dict | None = None, proven: bool = True):
    """(Layer A, Layer C, Layer B or None without a posting) of a resume that was just built: the one place where a normal run
    and Just want file are scored. plan_to_match: another copy for Layer B. proven: see score_match."""
    from ..fit import last_page_fill, page_limit
    from .ats import audit_files
    from .match import score_match
    from .quality import from_plan, score_quality
    scoring = cfg.get("scoring") or {}
    ats = audit_files(docx, pdf, float(scoring.get("max_file_mb", 2)))
    fill = last_page_fill(pdf, settings.top_bottom) if pages == 2 else None
    quality = score_quality(from_plan(plan, settings, pages, fill, page_limit(cfg)), scoring)
    match = None if job is None else score_match(plan_to_match or plan, master, job.requirements, job.text, cfg, profile, matcher=matcher, proven=proven)
    return quality, ats, match


def score_files(docx: str | Path, pdf: str | Path, cfg: dict):
    """(Layer C on the pair, the .docx text, Layer A on it). The last two are None if a file does not open."""
    from .ats import audit_files
    from .quality import from_docx, score_quality
    scoring = cfg.get("scoring") or {}
    ats = audit_files(docx, pdf, float(scoring.get("max_file_mb", 2)))
    if not ats.checks or ats.checks[0].status != "pass":
        return ats, None, None
    resume = from_docx(docx)
    return ats, resume, score_quality(resume, scoring)


def by_place(resume: ResumeText, q: QualityResult) -> list[dict]:
    """The lost points of each bullet beside its text, in the resume's order; the rest first."""
    names = {e.id: (e.title, "") for e in resume.entries}
    names.update({b["id"]: (e.title, b["text"]) for e in resume.entries for b in e.bullets})
    order = {k: n for n, k in enumerate(names)}
    places: dict[str, dict] = {}
    for x in sorted(q.losses, key=lambda x: order.get(x.where, -1)):
        title, text = names.get(x.where, (x.where, ""))
        p = places.setdefault(x.where, {"title": title[:1].upper() + title[1:], "text": text, "points": 0.0, "reasons": []})
        p["points"] = round(p["points"] + x.points, 2)
        p["reasons"].append(x.reason)
    return list(places.values())

