"""Convert to PDF, count pages, and fit to 2 pages (resume_forge_spec.md Section 12).

One converter does every fitting render and the final PDF, so pages are always counted
with the engine that produced the file the candidate sends."""
from __future__ import annotations

import copy
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .progress import say
from .build import MAX_FONT_STEP, Settings, build_docx
from .measure import skill_lines
from .tailor import order_projects
from .textutil import pages_said
from .word import LimitedWord, PdfError, WordConverter, WordTimeout

# ------------------------------------------------------------ converters

class LibreOfficeConverter:
    name = "LibreOffice"

    def __init__(self):
        self.exe = shutil.which("soffice") or shutil.which("libreoffice")
        for cand in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                     r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                     "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
            if not self.exe and os.path.exists(cand):
                self.exe = cand
        if not self.exe:
            raise PdfError("LibreOffice was not found.")
        self.profile = tempfile.mkdtemp(prefix="rf_lo_")

    def convert(self, docx: Path, pdf: Path) -> None:
        outdir = tempfile.mkdtemp(prefix="rf_out_")
        profile_url = Path(self.profile).resolve().as_uri()
        cmd = [self.exe, f"-env:UserInstallation={profile_url}", "--headless", "--norestore",
               "--convert-to", "pdf", "--outdir", outdir, str(docx.resolve())]
        subprocess.run(cmd, check=True, capture_output=True, timeout=180)
        produced = Path(outdir) / (docx.stem + ".pdf")
        if not produced.exists():
            raise PdfError("LibreOffice did not produce a PDF.")
        shutil.move(str(produced), str(pdf))
        shutil.rmtree(outdir, ignore_errors=True)

    def close(self):
        shutil.rmtree(self.profile, ignore_errors=True)


def make_converter(engine: str = "word", word_timeout: float = 120):
    """pdf_engine: word (default) or libreoffice. If Word cannot start, fall back to
    LibreOffice and say so; the same converter is then used for every render. A Word that takes
    longer than word_timeout seconds stops the run (WordTimeout) instead."""
    engine = (engine or "word").lower()
    if engine == "auto":
        engine = "word"
    errors = []
    if engine == "word":
        if sys.platform == "win32":
            try:
                return LimitedWord(WordConverter, word_timeout)
            except WordTimeout:
                raise
            except Exception as e:
                errors.append(f"Word: {e}")
        else:
            errors.append("Word: only available on Windows")
        say("Note: Microsoft Word is not available; using LibreOffice for page counting and the PDF.")
    try:
        return LibreOfficeConverter()
    except Exception as e:
        errors.append(f"LibreOffice: {e}")
    raise PdfError("No PDF converter available (install Microsoft Word or LibreOffice). " + "; ".join(errors))


# ---------------------------------------------------------------- measure

def page_limit(cfg: dict) -> int:
    """The most pages of a resume (max_pages in Settings), for tailored and for pasted ones."""
    return int(cfg.get("max_pages") or 2)


def pdf_pages(pdf: Path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(str(pdf)).pages)


def last_page_fill(pdf: Path, margin_in: float) -> float:
    """Fraction of the usable height used on the last page."""
    import pdfplumber
    with pdfplumber.open(str(pdf)) as doc:
        page = doc.pages[-1]
        words = page.extract_words()
        if not words:
            return 0.0
        top_margin = margin_in * 72
        usable = page.height - 2 * top_margin
        bottom = max(w["bottom"] for w in words)
        return max(0.0, min(1.0, (bottom - top_margin) / usable))



# -------------------------------------------------------------------- fit
# resume_forge_spec.md 12.1

NUMERIC_STEPS = [
    ("bullet_after", 0.0, 0.5),     # 1. space after bullets and skill lines, 2 -> 0 pt
    ("heading_before", 6.0, 0.5),   # 2. space before section headings, 10 -> 6 pt
    ("entry_before", 3.0, 0.5),     # 3. space before entry lines, 6 -> 3 pt
    ("margin", 0.5, 0.05),          # 4. margins, 0.6 -> 0.5 in
    ("margin_tb", 0.4, 0.05),       # 5. top and bottom margins only, 0.5 -> 0.4 in
]


def _value(settings: Settings, attr: str) -> float:
    return settings.top_bottom if attr == "margin_tb" else getattr(settings, attr)


def drop_order(projects: list[dict]) -> list[dict]:
    """Optional projects in the order fitting drops them: those that prove no JD-required skill
    missing from the job bullets first, each group from the lowest AI rank up."""
    return sorted([p for p in projects if not p["required"] and not p["preferred"]],
                  key=lambda p: (not p.get("proves_gaps"), p["rank"], p["id"]), reverse=True)


def first_that_fits(looks: list, pages: Callable[[Any], int], most: int) -> tuple[Any, int]:
    """(the least tight of looks that takes at most this many pages, its pages), or the tightest one. looks: each one a small step
    tighter than the one before. Each step only saves room, so half of them can be skipped."""
    n = pages(looks[0])
    if n <= most:
        return looks[0], n
    low, high, count = 0, len(looks) - 1, pages(looks[-1])
    if count > most:
        return looks[-1], count
    while high - low > 1:
        mid = (low + high) // 2
        n = pages(looks[mid])
        if n <= most:
            high, count = mid, n
        else:
            low = mid
    return looks[high], count


def make_fitted(docx: Path, pdf: Path, looks: list, most: int, build: Callable[[Any], object], cfg: dict) -> tuple[Any, int]:
    """Make the two files with the first look that fits, and drop nothing. For pasted text: a resume of Just want file and a letter.
    build writes the .docx with a look. A tailored resume has the Fitter below, which can also leave things out."""
    converter, built = make_converter(cfg.get("pdf_engine", "word"), cfg.get("word_timeout_seconds", 120)), []

    def pages(look) -> int:
        build(look)
        converter.convert(docx, pdf)
        built.append(look)
        return pdf_pages(pdf)
    try:
        say(f"Making the PDF of {docx.name}")
        look, count = first_that_fits(looks, pages, most)
        if built[-1] != look:                   # the last one tried was a step too tight or too loose
            count = pages(look)
    finally:
        converter.close()
    return look, count


@dataclass
class FitResult:
    settings: Settings
    plan: dict
    pages: int
    docx: Path
    pdf: Path
    fits: bool
    engine: str = ""
    length: float = 0.0             # pages used, e.g. 1.6
    log: list[str] = field(default_factory=list)
    dropped_for_space: list[dict] = field(default_factory=list)
    skills_dropped: list[str] = field(default_factory=list)
    summary_dropped: bool = False


class Fitter:
    def __init__(self, plan: dict, author: str, docx_path: Path, pdf_path: Path, converter,
                 summary_mode_setting: str, max_pages: int = 2):
        self.sel = plan["selection"]
        self.plan = copy.deepcopy({k: v for k, v in plan.items() if k != "selection"})
        self.plan["selection"] = self.sel
        self.author = author
        self.docx_path = Path(docx_path)
        self.pdf_path = Path(pdf_path)
        self.conv = converter
        self.summary_setting = summary_mode_setting
        self.max_pages = max_pages
        self.settings = Settings()
        self.history: list[dict] = []
        self.log: list[str] = []
        self.builds = 0
        self.pages = 0
        self.protected = {tuple(x) for x in plan.get("protected_skills", [])}
        if plan.get("skills_approved"):         # the skills review: approved items are never trimmed
            self.protected |= {(s["id"], i) for s in plan.get("skills", []) for i in s["items"]}
        self.master_counts = dict(plan.get("skill_master_counts", {}))

    # ------------------------------------------------------------ render
    def render(self) -> int:
        build_docx(self.plan, self.settings, self.docx_path, self.author)
        self.conv.convert(self.docx_path, self.pdf_path)
        self.builds += 1
        self.pages = pdf_pages(self.pdf_path)
        return self.pages

    def length(self) -> float:
        return self.pages - 1 + last_page_fill(self.pdf_path, self.settings.top_bottom)

    def over(self) -> bool:
        return self.pages > self.max_pages

    def apply(self, h: dict, msg: str):
        self.history.append(h)
        self._redo(h)
        self.render()
        self.log.append(f"step {h['step']}: {msg}: {self.pages} page(s)")

    # ------------------------------------------------------------ skills
    def skill_floor(self) -> int:
        skills = self.plan["skills"]
        n = sum(self.master_counts.get(s["id"], len(s["items"])) for s in skills)
        return math.ceil(self.sel.min_ratio * n)

    def trim_skills_once(self) -> bool:
        """Step 6: drop the least relevant unprotected items that save a printed line."""
        skills = self.plan["skills"]
        total = sum(len(s["items"]) for s in skills)
        floor = self.skill_floor()
        for s in reversed(skills):                  # least relevant category first
            lines = skill_lines(s["label"], s["items"], self.settings)
            if lines <= 1:
                continue
            free = [i for i in reversed(s["items"]) if (s["id"], i) not in self.protected]
            for k in range(1, len(free) + 1):
                if total - k < floor:
                    break
                remaining = [i for i in s["items"] if i not in free[:k]]
                if remaining and skill_lines(s["label"], remaining, self.settings) < lines:
                    removed = free[:k]
                    self.apply({"kind": "skills", "id": s["id"], "items": removed,
                                "before": list(s["items"]), "step": 6},
                               f"trimmed {', '.join(removed)} from '{s['label']}'")
                    return True
        return False

    def drop_category_once(self) -> bool:
        """Step 7: drop the least relevant category that is not always kept and holds no
        tool named in a shown bullet; keep at least six."""
        skills = self.plan["skills"]
        if len(skills) <= self.sel.min_categories:
            return False
        for i in range(len(skills) - 1, -1, -1):
            s = skills[i]
            if s["id"] in self.sel.always_keep or any((s["id"], it) in self.protected for it in s["items"]):
                continue
            self.apply({"kind": "category", "cat": copy.deepcopy(s), "index": i, "step": 7},
                       f"dropped skill category '{s['label']}'")
            return True
        return False

    # ---------------------------------------------------------- projects
    def selected_projects(self):
        return [p for p in self.plan["projects"] if p["selected"]]

    def drop_project(self, project, step_no, why):
        self.apply({"kind": "project", "id": project["id"], "why": why, "step": step_no},
                   f"dropped project {project['id']} ({project['name'].split(' | ')[0]})")

    # --------------------------------------------------------------- run
    def run(self) -> FitResult:
        self.render()
        self.log.append(f"start: {self.pages} page(s)")
        for step_no, (attr, low, step) in enumerate(NUMERIC_STEPS, 1):
            while self.over() and _value(self.settings, attr) - step >= low - 1e-9:
                old = getattr(self.settings, attr)          # raw value, so undo restores it exactly
                new = round(_value(self.settings, attr) - step, 2)
                self.apply({"kind": "setting", "attr": attr, "old": old, "new": new, "step": step_no},
                           f"{attr} {old} -> {new}")
        while self.over() and self.trim_skills_once():
            pass
        while self.over() and self.drop_category_once():
            pass

        def optional():
            return drop_order(self.selected_projects())

        def room():
            return len(self.selected_projects()) > self.sel.min_projects

        limit = pages_said(self.max_pages)
        if self.over() and room() and optional():
            self.drop_project(optional()[0], 8, f"lowest-ranked optional project, dropped to fit {limit}")
        if self.over() and room():
            for p in self.selected_projects():
                if p["preferred"]:
                    self.drop_project(p, 9, f"preferred project, dropped to fit {limit}")
                    break
        while self.over() and room() and optional():
            self.drop_project(optional()[0], 10, f"optional project, dropped to fit {limit}")
        while self.over() and self.settings.font_step < MAX_FONT_STEP:
            old = self.settings.font_step
            self.apply({"kind": "setting", "attr": "font_step", "old": old, "new": old + 1, "step": 11},
                       f"all fonts 0.5 pt smaller (body {Settings(font_step=old + 1).body} pt)")
        if self.over() and self.plan["summary"] and self.summary_setting == "auto":
            self.apply({"kind": "summary", "old": list(self.plan["summary"]), "step": 12}, "summary dropped")
        if self.over():
            self.log.append("still over the page limit after step 12; stopped")
        else:
            self.fill_page_two()

        dropped = [{"id": p["id"], "name": p["name"], "reason": p["drop_reason"]}
                   for p in self.plan["projects"] if not p["selected"] and "fit" in p["drop_reason"]]
        return FitResult(settings=self.settings, plan=self.plan, pages=self.pages, docx=self.docx_path,
                         pdf=self.pdf_path, fits=not self.over(), engine=getattr(self.conv, "name", ""),
                         length=round(self.length(), 2), log=self.log, dropped_for_space=dropped,
                         skills_dropped=[h["cat"]["label"] for h in self.history if h["kind"] == "category"],
                         summary_dropped=any(h["kind"] == "summary" for h in self.history))

    # ------------------------------------------------------ apply / undo
    def _redo(self, h):
        if h["kind"] == "setting":
            self.settings = replace(self.settings, **{h["attr"]: h["new"]})
        elif h["kind"] == "skills":
            for s in self.plan["skills"]:
                if s["id"] == h["id"]:
                    s["items"] = [i for i in s["items"] if i not in h["items"]]
        elif h["kind"] == "category":
            self.plan["skills"] = [s for s in self.plan["skills"] if s["id"] != h["cat"]["id"]]
        elif h["kind"] == "summary":
            self.plan["summary"] = []
        elif h["kind"] == "project":
            for p in self.plan["projects"]:
                if p["id"] == h["id"]:
                    p["selected"], p["drop_reason"] = False, h["why"]
            self.plan["projects"] = order_projects(self.plan["projects"])

    def _undo(self, h):
        if h["kind"] == "setting":
            self.settings = replace(self.settings, **{h["attr"]: h["old"]})
        elif h["kind"] == "skills":
            for s in self.plan["skills"]:
                if s["id"] == h["id"]:
                    s["items"] = list(h["before"])
        elif h["kind"] == "category":
            self.plan["skills"].insert(h["index"], copy.deepcopy(h["cat"]))
        elif h["kind"] == "summary":
            self.plan["summary"] = h["old"]
        elif h["kind"] == "project":
            for p in self.plan["projects"]:
                if p["id"] == h["id"]:
                    p["selected"], p["drop_reason"] = True, ""
            self.plan["projects"] = order_projects(self.plan["projects"])

    def fill_page_two(self):
        """Spec 12.3: under about 1.4 pages, undo fitting steps in reverse order until page 2
        is at least half full or the starting values are back."""
        if self.length() >= 1.4 or not self.history:
            return
        self.log.append(f"only {self.length():.2f} pages used; undoing fitting steps in reverse order")
        while self.history and self.length() < 1.5:
            h = self.history.pop()
            self._undo(h)
            self.render()
            if self.over():
                self._redo(h)
                self.history.append(h)
                self.render()
                self.log.append(f"undoing step {h['step']} would go over the page limit; stopped")
                break
            self.log.append(f"undid step {h['step']} ({h.get('attr') or h['kind']}): {self.length():.2f} pages")
