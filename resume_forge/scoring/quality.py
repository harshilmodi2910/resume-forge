"""Layer A: resume quality, 0 to 100. Code only. It never sees the job description.

Three parts: Impact 45, Clear wording 35, Range 20. Each part is split into rules, and each rule has a cap, so the caps of a
part add up to its points. A lost point always names where it was lost (a bullet id or "whole resume") and why. With fewer
than 6 bullets there is no number. File problems (contact details, headings, dates, bullet signs) belong to the file check.

A bullet with no number and no result costs a share of a small cap, and its reason asks for nothing: many true bullets have
no number, and one that is not true must never be added.

The inputs hold resume text only. from_plan reads only the resume parts of a built plan
(header, headings, summary, experience, projects, certifications, education), never the
Skills choice, the requirements or the JD.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..rules import (BANNED_WORDS, BULLET_WORDS, DASHES, EMOJI, FILLERS, FIRST_PERSON, ING_TAIL, NUMBER, PLACEHOLDER,
                     first_verb, past_of)
from ..textutil import words_said
from ..validators import NUMBER_WORDS

VERSION = 2                 # see match.VERSION
CATEGORIES = [("impact", "Impact", 45), ("wording", "Clear wording", 35), ("range", "Range", 20)]
LEVELS = {"strong": 90, "good": 75}
FEWEST_BULLETS = 6
TOO_FEW = "Not enough bullets to score"

# Past-tense forms that do not end in -ed, and present-tense verbs for a current role.
ACTION_VERBS = {
    "used",     # the approved plain word for "utilized", which counts through its -ed ending
    "built", "rebuilt", "led", "ran", "wrote", "rewrote", "set up", "set", "reset", "drove", "cut", "made", "won", "taught",
    "oversaw", "held", "began", "kept", "met", "found", "sold", "spoke", "brought", "chose", "took", "grew",
    "shut", "split", "spun", "put", "read", "sent", "spent", "upheld", "withdrew", "overcame",
    "build", "lead", "run", "write", "monitor", "manage", "analyze", "develop", "design", "create",
    "maintain", "configure", "investigate", "triage", "automate", "resolve", "deploy", "implement",
    "document", "test", "review", "coordinate", "administer", "secure", "audit", "assess", "train",
}
# -ed words that describe a situation, not an action taken.
NOT_ACTION = {"tasked", "involved", "exposed", "interested", "experienced", "required", "assigned",
              "needed", "expected", "allowed", "skilled", "detailed", "dedicated", "motivated"}
WEAK_OPENERS = {"supported", "assisted", "helped", "contributed", "participated", "shadowed"}
PASSIVE = re.compile(r"\b(?:was|were|is|are|been|being)\s+(?:\w+ed|built|made|done|given|taken|written|run|led|"
                     r"kept|held|sent|set)\b", re.I)
# A result said in words counts as much as a number.
RESULT = re.compile(r"\b(?:reduc|cut(?:s|ting)?\b|improv|increas|decreas|sav(?:ed|es|ing)\b|prevent|eliminat|restor|resolv|sped\b|speed|shorten|"
                    r"strengthen|lower(?:ed|ing|s)\b|fix(?:ed|es|ing)\b|clos(?:ed|es|ing)\b|so that\b|result|led to\b|enabl|allow)", re.I)
NUMBER_WORD = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)

# Signs of range, looked for in the bullets (entry-level weighting: labs,
# projects and teamwork count as much as scope).
RANGE_SIGNALS = [
    ("teamwork", "teamwork",
     r"\b(team|collaborat|partner|coordinat|cross-functional|liaison|alongside|jointly|paired)"),
    ("communication", "communication",
     r"\b(document|present|report|train|taught|teach|escalat|communicat|brief|wrote|written|explain|mentor"
     r"|tutor|walkthrough)"),
    ("analysis", "analysis and problem solving",
     r"\b(analy[sz]|investigat|troubleshoot|diagnos|assess|evaluat|root cause|triag|audit|review|research"
     r"|identif)"),
    ("initiative", "initiative and ownership",
     r"\b(automat|built|build|design|creat|develop|launch|initiat|implement|improv|introduc|establish"
     r"|propos|redesign)"),
    ("scope", "scope and reach",
     r"\b(across|organization|enterprise|company-wide|campus|department|multiple|global|end-to-end"
     r"|\d[\d,]*\s+(?:users|endpoints|systems|servers|devices|sites|clients|employees|machines|laptops"
     r"|workstations|hosts|accounts|customers|students|staff))"),
]


@dataclass
class Entry:
    id: str
    kind: str                          # experience or project
    title: str
    dates: str
    bullets: list[dict]                # [{"id", "text"}]


@dataclass
class ResumeText:
    """Resume text only: nothing from a job description."""
    header: list[str]
    headings: list[str]
    entries: list[Entry]
    other_dates: list[str] = field(default_factory=list)      # education and certification lines
    pages: int | None = None
    page2_fill: float | None = None
    max_pages: int = 2
    settings: object = None            # build.Settings, for measuring bullet lines


@dataclass
class Loss:
    category: str
    points: float
    where: str
    reason: str
    rule: str = ""          # the rule that took the points (banned, passive, weak, ...)

    def __str__(self) -> str:
        return f"-{self.points:g} {self.where}: {self.reason}"


@dataclass
class Category:
    key: str
    name: str
    score: float
    max: float


@dataclass
class QualityResult:
    score: float | None         # None when there are too few bullets
    band: str
    categories: list[Category]
    losses: list[Loss]

    def to_dict(self) -> dict:
        return {"version": VERSION, "score": self.score, "band": self.band,
                "categories": [{"key": c.key, "name": c.name, "score": c.score, "max": c.max}
                               for c in self.categories],
                "lost_points": [{"category": x.category, "points": x.points, "where": x.where,
                                 "reason": x.reason, "rule": x.rule} for x in self.losses]}


def band(score: float | None, levels: dict | None = None) -> str:
    b = {**LEVELS, **(levels or {})}
    return TOO_FEW if score is None else "Strong" if score >= b["strong"] else "Good" if score >= b["good"] else "Needs work"


class _Tally:
    """Lost points, rule by rule, never past a rule's cap (scaled to the category's weight)."""

    def __init__(self, scale: dict[str, float]):
        self.scale = scale
        self.losses: list[Loss] = []
        self.used: Counter = Counter()

    def take(self, cat: str, rule: str, cap: float, points: float, where: str, reason: str) -> None:
        s = self.scale[cat]
        p = min(points * s, cap * s - self.used[(cat, rule)])
        if p > 1e-9:
            p = round(p, 2)
            self.used[(cat, rule)] += p
            self.losses.append(Loss(cat, p, where, reason, rule))

    def lost(self, cat: str) -> float:
        return sum(x.points for x in self.losses if x.category == cat)


def _bullets(resume: ResumeText) -> list[tuple[Entry, dict]]:
    return [(e, b) for e in resume.entries for b in e.bullets if b.get("text", "").strip()]


def _is_action(verb: str) -> bool:
    return verb in ACTION_VERBS or (verb.endswith("ed") and len(verb) > 4 and verb not in NOT_ACTION)


def _impact(resume: ResumeText, t: _Tally) -> None:
    action_users: list[tuple[Entry, dict, str]] = []
    total = len(_bullets(resume))
    for e, b in _bullets(resume):
        text, bid = b["text"].strip(), b["id"]
        low = text.lower()
        verb = first_verb(text)
        filler = next((f for f in FILLERS if low.startswith(f)), None)
        if filler:
            t.take("impact", "filler", 8, 4, bid, f"starts with the duty phrase '{filler}'")
        elif verb in WEAK_OPENERS:
            t.take("impact", "weak", 3, 1, bid, f"starts with '{verb}'; keep it only if that is the honest level")
            action_users.append((e, b, verb))
        elif _is_action(verb):
            action_users.append((e, b, verb))
        else:
            t.take("impact", "opener", 12, 4, bid, f"starts with '{text.split()[0]}', not an action verb")
        n = len(text.split())
        if n < BULLET_WORDS[0]:
            t.take("impact", "thin", 8, 2, bid, f"{words_said(n)} (under {BULLET_WORDS[0]})")
        if not (NUMBER.search(text) or NUMBER_WORD.search(text) or RESULT.search(text)):
            t.take("impact", "number", 6, 6 / total, bid, "no number or result in this bullet (counted only, no change suggested)")

    for e in resume.entries:                        # the same verb twice inside one entry
        seen: Counter = Counter()
        for ee, b, verb in action_users:
            if ee is e:
                seen[verb] += 1
                if seen[verb] > 1:
                    t.take("impact", "repeat", 8, 1, b["id"], f"'{verb}' already starts a bullet in this entry")
    totals = Counter(v for _, _, v in action_users)
    count: Counter = Counter()
    for _, b, verb in action_users:                 # more than 2 across the resume
        count[verb] += 1
        if count[verb] > 2:
            t.take("impact", "repeat", 8, 2, b["id"], f"'{verb}' starts {totals[verb]} bullets (max 2)")


def _line_count(text: str, settings) -> int:
    from ..build import BULLET_TEXT_IN, Settings
    from ..measure import count_lines
    s = settings or Settings()
    return count_lines([(text, False, False)], (s.text_width_in - BULLET_TEXT_IN) * 72, s.body)


def _wording(resume: ResumeText, t: _Tally) -> None:
    banned = [(w, re.compile(rf"(?<![\w-]){re.escape(w)}(?![\w-])", re.I)) for w in BANNED_WORDS]
    for _, b in _bullets(resume):
        text, bid = b["text"].strip(), b["id"]
        n = len(text.split())
        if n > BULLET_WORDS[1]:
            t.take("wording", "long", 7, 2, bid, f"{words_said(n)} (over {BULLET_WORDS[1]})")
        lines = _line_count(text, resume.settings)
        if lines > 2:
            t.take("wording", "lines", 5, 2, bid, f"takes {lines} lines (max 2)")
        for w, rx in banned:
            if rx.search(text):
                t.take("wording", "banned", 7, 1.5, bid, f"uses '{w}'")
        m = PASSIVE.search(text)
        if m:
            t.take("wording", "passive", 5, 1.5, bid, f"passive wording '{m.group()}'")
        if FIRST_PERSON.search(text):
            t.take("wording", "person", 3, 1.5, bid, "uses first person")
        m = ING_TAIL.search(text)
        if m:
            t.take("wording", "ing", 3, 1, bid, f"the result is tacked on with ', {m.group(1)}': restructure the ending and keep the "
                   f"whole result ('and {past_of(m.group(1))} ...')")
        if DASHES.search(text) or "!" in text or EMOJI.search(text) or PLACEHOLDER.search(text):
            t.take("wording", "marks", 3, 1.5, bid, "has a long dash, exclamation mark, emoji or placeholder")
    if resume.pages is not None:
        if resume.pages > resume.max_pages:
            t.take("wording", "pages", 2, 2, "whole resume", f"{resume.pages} pages (max {resume.max_pages})")
        elif resume.pages == 2 and resume.page2_fill is not None and resume.page2_fill < 0.25:
            t.take("wording", "pages", 2, 1, "whole resume", f"page 2 is only {resume.page2_fill:.0%} full")


def _range(resume: ResumeText, t: _Tally) -> None:
    texts = [b["text"] for _, b in _bullets(resume)]
    for key, label, pattern in RANGE_SIGNALS:
        rx = re.compile(pattern, re.I)
        n = sum(1 for x in texts if rx.search(x))
        if n == 0:
            t.take("range", key, 4, 4, "whole resume", f"no bullet shows {label}")
        elif n == 1:
            t.take("range", key, 4, 2, "whole resume", f"only one bullet shows {label}")


def score_quality(resume: ResumeText, scoring: dict | None = None) -> QualityResult:
    """Layer A. `scoring` is the scoring: block of config.yaml (points, levels)."""
    scoring = scoring or {}
    points = {k: float((scoring.get("points") or {}).get(k, w)) for k, _, w in CATEGORIES}
    t = _Tally({k: points[k] / w for k, _, w in CATEGORIES})
    _impact(resume, t)
    _wording(resume, t)
    _range(resume, t)
    cats = [Category(k, name, round(max(0.0, points[k] - t.lost(k)), 1), points[k]) for k, name, _ in CATEGORIES]
    if len(_bullets(resume)) < FEWEST_BULLETS:
        return QualityResult(None, TOO_FEW, [], t.losses)
    total = round(sum(c.score for c in cats), 1)
    return QualityResult(total, band(total, scoring.get("levels")), cats, t.losses)


# ------------------------------------------------------------------ inputs

def _headings(heads: dict, present: list[tuple[str, bool]]) -> list[str]:
    from ..build import heading_of
    return [heading_of(k, heads) for k, shown in present if shown]


def _own_headings(heads: dict, present: list[tuple[str, bool]]) -> list[str]:
    """For the master, which may call its skills what it likes."""
    return [heads.get(k) or h for (k, shown), h in zip(present, _headings(heads, [(k, True) for k, _ in present])) if shown]


def from_plan(plan: dict, settings=None, pages: int | None = None, page2_fill: float | None = None,
              max_pages: int = 2) -> ResumeText:
    """The resume parts of a built plan, as shown (projects not selected are left out)."""
    exp = plan.get("experience") or []
    projects = [p for p in plan.get("projects") or [] if p.get("selected", True)]
    entries = [Entry(e["id"], "experience", e.get("title", ""), e.get("dates", ""),
                     [{"id": b["id"], "text": b["text"]} for b in e["bullets"]]) for e in exp]
    entries += [Entry(p["id"], "project", p.get("name", ""), p.get("dates", ""),
                      [{"id": b["id"], "text": b["text"]} for b in p["bullets"]]) for p in projects]
    heads = _headings(plan.get("headings") or {},
                      [("summary", bool(plan.get("summary"))), ("experience", bool(exp)),
                       ("projects", bool(projects)), ("certifications", bool(plan.get("certifications"))),
                       ("education", bool(plan.get("education")))])
    return ResumeText(list(plan.get("header") or []), heads, entries,
                      list(plan.get("education") or []) + list(plan.get("certifications") or []),
                      pages, page2_fill, max_pages, settings)


def from_master(master: dict) -> ResumeText:
    """Every bullet of the master (master.json), for `score --master`."""
    entries = [Entry(e["id"], "experience", e.get("title", ""), e.get("dates", ""), list(e["bullets"]))
               for e in master.get("experience", [])]
    entries += [Entry(p["id"], "project", p.get("name", ""), p.get("dates", ""), list(p["bullets"]))
                for p in master.get("projects", [])]
    heads = _own_headings((master.get("layout") or {}).get("headings") or {},
                      [("summary", bool(master.get("summary"))), ("skills", bool(master.get("skills"))),
                       ("experience", bool(master.get("experience"))), ("projects", bool(master.get("projects"))),
                       ("certifications", bool(master.get("certifications"))),
                       ("education", bool(master.get("education")))])
    heads += [s.get("heading", "") for s in master.get("other_sections", []) if s.get("heading")]
    return ResumeText(list(master.get("header", [])), heads, entries,
                      list(master.get("education", [])) + list(master.get("certifications", [])))


# Sections whose bullets are not work: a bulleted course or certification is no job without dates.
NOT_WORK = re.compile(r"\b(?:education|certificat|coursework|skills|summary|profile|objective|languages|awards)", re.I)


def from_docx(path: str | Path) -> ResumeText:
    """Any exported .docx: headings are heading-styled paragraphs, bullets are bullet-styled or
    numbered paragraphs, and an entry is the lines above a run of bullets. As in a run, only jobs,
    projects and the like are scored bullet by bullet."""
    from docx import Document
    from .ats import is_bullet, is_heading
    doc = Document(str(path))
    header, heads, entries, other = [], [], [], []
    section, cur, lines_above = "", None, []
    for p in doc.paragraphs:
        text = p.text.strip()
        if not text:
            continue
        if is_heading(p):
            heads.append(text)
            section, cur, lines_above = text.lower(), None, []
        elif not heads:
            header.append(text)
        elif is_bullet(p) and not NOT_WORK.search(section):
            if cur is None:
                n = len(entries) + 1
                above = " | ".join(lines_above)
                cur = Entry(f"entry{n}", "project" if "project" in section else "experience",
                            lines_above[0] if lines_above else "",
                            above if re.search(r"\b(?:19|20)\d{2}\b", above) else "", [])
                entries.append(cur)
                lines_above = []
            cur.bullets.append({"id": f"{cur.id}_b{len(cur.bullets) + 1}", "text": text})
        else:
            cur = None
            lines_above.append(text)
            other.append(text)
    return ResumeText(header, heads, entries, other)
