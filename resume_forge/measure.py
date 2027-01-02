"""Measure rendered text width with the real Calibri font metrics (spec 7.3, 10.3).

Uses Pillow and the Calibri .ttf files when they are installed (Windows always has
them). Without them it falls back to an average-character estimate, so tests still
run in CI; the final PDF checks catch anything the estimate gets wrong.
"""
from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

from .selection import name_parts

FONT_FILES = {(False, False): "calibri.ttf", (True, False): "calibrib.ttf",
              (False, True): "calibrii.ttf", (True, True): "calibriz.ttf"}
FONT_DIRS = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
             os.path.expanduser("~/Library/Fonts"), "/Library/Fonts",
             "/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts")]
FALLBACK_EM = 0.47          # average Calibri character width, in em, when the font is missing
SAFETY = 1.0                # measured against Word's PDFs: Pillow widths match Calibri closely
MIN_TAB_GAP_PT = 6.0        # space kept between the left text and a right-aligned link
SHORT_LABEL_DROP = {"team", "academic", "course", "class", "group"}


@lru_cache(maxsize=None)
def _font_path(bold: bool, italic: bool) -> str | None:
    name = FONT_FILES[(bold, italic)]
    for d in FONT_DIRS:
        for path in [os.path.join(d, name)] + glob.glob(os.path.join(d, "**", name), recursive=True):
            if os.path.isfile(path):
                return path
    return None


@lru_cache(maxsize=None)
def _font(bold: bool, italic: bool):
    path = _font_path(bold, italic)
    if not path:
        return None
    try:
        from PIL import ImageFont
        return ImageFont.truetype(path, 1000)
    except Exception:
        return None


def text_width_pt(text: str, size: float, bold: bool = False, italic: bool = False) -> float:
    font = _font(bold, italic)
    if font is None:
        return len(text) * size * FALLBACK_EM * (1.06 if bold else 1.0)
    return font.getlength(text) * size / 1000.0 * SAFETY


def count_lines(runs: list[tuple[str, bool, bool]], width_pt: float, size: float) -> int:
    """Printed lines for a paragraph made of (text, bold, italic) runs, wrapping at spaces."""
    tokens: list[tuple[str, bool, bool]] = []
    for text, bold, italic in runs:
        for piece in re.findall(r"\S+\s*|\s+", text):
            tokens.append((piece, bold, italic))
    lines, used = 1, 0.0
    for piece, bold, italic in tokens:
        word = piece.rstrip()
        w_word = text_width_pt(word, size, bold, italic)
        w_full = text_width_pt(piece, size, bold, italic)
        if used > 0 and used + w_word > width_pt:
            lines += 1
            used = 0.0
        used += w_full
    return lines


def skill_lines(label: str, items: list[str], settings) -> int:
    runs = [(label + ": ", True, False)] if label else []
    runs.append((", ".join(items), False, False))
    return count_lines(runs, settings.text_width_in * 72, settings.body)


def skill_block_lines(skills: list[dict], settings) -> int:
    """Printed lines of the whole Skills block: every category line, wrapped."""
    return sum(skill_lines(s["label"], s["items"], settings) for s in skills)


# ----------------------------------------------------------- project lines

@dataclass
class ProjectLayout:
    name: str
    tech: list[str]
    labels: list[str]
    link: str                       # visible link text (or the dates if there is no link)
    url: str | None
    fits: bool
    width_pt: float
    steps: list[str] = field(default_factory=list)


def link_text(link: dict) -> str:
    """Visible link text: the URL without https:// or www., no trailing slash (spec 10.3)."""
    text = link.get("text") or ""
    if not re.match(r"^(https?://)?[\w.-]+\.[a-z]{2,}(/\S*)?$", text, re.I):
        text = link.get("url") or text
    return re.sub(r"^https?://(www\.)?", "", text).rstrip("/")


def project_line_width(name: str, tech: list[str], labels: list[str], right: str, size: float) -> float:
    w = text_width_pt(name, size, bold=True)
    for seg in tech + labels:
        w += text_width_pt(" | ", size) + text_width_pt(seg, size, italic=True)
    if right:
        w += MIN_TAB_GAP_PT + text_width_pt(right, size)
    return w


def short_label(label: str) -> str:
    """'Graduate Team Project' -> 'Graduate Project'."""
    words = [w for w in label.split() if w.lower() not in SHORT_LABEL_DROP]
    return " ".join(words) if words else label


def project_line_layout(project: dict, settings, display_names: dict | None = None,
                        labels_cfg: dict | None = None, whole: bool = False) -> ProjectLayout:
    """Fit a project title line on one line with the link right-aligned (spec 10.3).

    On overflow, in order: drop the tech stack, shorten the label, use the short display
    name from config.yaml (project_display_names), then the part of the name before its
    colon. The link itself is never shortened or wrapped. whole: nothing is shortened, and a long
    line wraps (Just want file)."""
    display_names = display_names or {}
    labels_cfg = labels_cfg or {}
    head, tech, labels = name_parts(project)
    fixed_label = labels_cfg.get(head) or labels_cfg.get(project["name"])
    if fixed_label:
        labels = [fixed_label]           # set in config.yaml: shown as is, never shortened
    # The master's target exactly as written; a link with text but no target gets https:// + text.
    links = [lk for lk in project.get("links", [])
             if (lk.get("url") or re.fullmatch(r"(?:https?://)?[\w.-]+\.[a-z]{2,}(?:/\S*)?", lk.get("text") or "", re.I))
             and not (lk.get("url") or "").startswith("mailto:")]
    right = link_text(links[0]) if links else (project.get("dates") or "")
    url = (links[0].get("url") or f"https://{link_text(links[0])}") if links else None
    if links and project.get("dates"):
        labels = labels + [project["dates"]]
    size, width = settings.body, settings.text_width_in * 72
    steps: list[str] = []

    def w():
        return project_line_width(head, tech, labels, right, size)

    if whole:
        return ProjectLayout(name=head, tech=tech, labels=labels, link=right, url=url, fits=w() <= width, width_pt=round(w(), 1))
    if w() > width and tech:
        tech = []
        steps.append("dropped the tech stack")
    if w() > width and labels:
        shorter = [x if x == fixed_label else short_label(x) for x in labels]
        if shorter != labels:
            steps.append("shortened the label: " + ", ".join(f"'{a}' to '{b}'" for a, b in zip(labels, shorter) if a != b))
            labels = shorter
    if w() > width:
        full = project["name"]
        short = display_names.get(head) or display_names.get(full)
        if short and short != head:
            steps.append(f"used the display name '{short}' from config.yaml")
            head = short
    if w() > width and ":" in head:
        short = head.split(":", 1)[0].strip()
        if short:
            steps.append(f"shortened the name to '{short}' (text before the colon)")
            head = short
    return ProjectLayout(name=head, tech=tech, labels=labels, link=right, url=url,
                         fits=w() <= width, width_pt=round(w(), 1), steps=steps)
