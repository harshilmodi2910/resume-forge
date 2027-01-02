"""Layer B: job match, 0 to 100. Code only, no AI calls. The same resume and reading always give the same number.

The number is skills only: the required skills of the posting count for 80 points and the preferred ones for 20, split evenly
in each group (one group alone counts for all 100). A skill earns the worth of its best proof on the resume: a job bullet 1.0,
a project 0.8, a lab 0.7, a certification 0.7 (1.0 when the posting names that very certification), coursework 0.5, a
project's name alone 0.5, the skills line 0.3. Only the whole name of a skill or a known synonym matches
(jdmatch), never one shared word. One text proves at most 4 requirements; what else it names counts as listed only (0.3). Two names of one skill count once, and a text written twice is one text. Skills that code added to the
posting's list (also_named) are shown and not scored. With fewer than 3 skills there is no number.

Years, degree, clearance, citizenship, license, work authorization, work setup and location are knockouts: met (pass), check,
or can't meet (fail), from the resume and profile.yaml. They never change the number and always stand beside it. The ceiling
is the same score worked out on the whole master.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from ..added_skills import names
from ..jdmatch import JDMatcher, _compact, _stem, _tokens
from ..match_names import SYNONYMS
from ..validators import NUMBER_WORDS
from .areas import area, has
from .countries import SPELLINGS, country_name
from .profile import Profile

VERSION = 2                 # kept with every score, so numbers of the older rules are never compared with these
POINTS = {"required": 80, "preferred": 20}
PART_NAMES = {"required": "Required skills", "preferred": "Preferred skills"}
PROOF = {"job": 1.0, "project": 0.8, "lab": 0.7, "cert": 0.7, "coursework": 0.5, "title": 0.5, "skills": 0.3}
KIND_LABELS = {"job": "a job", "project": "a project", "lab": "a lab", "cert": "a certification",
               "coursework": "coursework", "title": "a project's name only", "skills": "the skills line only"}
IN_BULLETS = ("job", "project", "lab", "coursework")
MOST_PER_TEXT = 4           # requirements one text can prove
FEWEST_SKILLS = 3           # a posting with fewer skills gets no number
LEVELS = {"strong": 75, "good": 55, "stretch": 35}
TOO_FEW = "Not enough in this posting to score"
DEGREE_SOON_MONTHS = 6
INTERN_SHARE = 0.5

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"], 1)}
_MONTH_YEAR = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{4})\b", re.I)
_NOW = re.compile(r"\b(present|current|now|ongoing)\b", re.I)
_INTERN = re.compile(r"\bintern(ship)?\b", re.I)

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
_STATE_BY_NAME = {v.lower(): k for k, v in STATES.items()}
_STATE_BY_NAME["washington dc"] = _STATE_BY_NAME["washington d.c."] = "DC"
US_NAMES = {"united states", "united states of america", "us", "u.s.", "u.s", "usa", "u.s.a.", "u.s.a", "america"}
CLEARANCE_LEVELS = [("ts/sci", 5), ("sci", 5), ("top secret", 4), ("secret", 3), ("confidential", 2),
                    ("public trust", 1), ("none", 0), ("no", 0)]


# ------------------------------------------------------------------ results

@dataclass
class Part:
    key: str
    name: str
    earned: float
    max: float
    detail: str


@dataclass
class TermResult:
    term: str
    group: str                 # required or preferred
    earned: float              # 0 to 1
    kind: str                  # job, project, lab, cert, coursework, title, skills, or "" if missing
    text: str = ""             # the bullet, certification or skill that matched
    capped: bool = False       # its bullet already proves as many requirements as one bullet can
    share: float = 0.0         # the points this requirement can earn
    points: float = 0.0        # the points it earned
    more: str = ""             # what would earn more
    via: str = ""              # the synonym or field name it matched by, "" for its own name
    also: list[str] = field(default_factory=list)       # other names of this skill in the posting

    @property
    def proven(self) -> bool:
        return self.kind in IN_BULLETS and not self.capped


@dataclass
class Flag:
    name: str
    status: str                # pass, fail or check
    detail: str
    asks: str = ""             # what the posting asks for, in a few words


@dataclass
class MatchResult:
    score: float | None
    verdict: str
    parts: list[Part]
    terms: list[TermResult]
    flags: list[Flag]
    years: float = 0.0
    years_detail: list[str] = field(default_factory=list)
    degree_label: str = ""
    ceiling: float | None = None
    ceiling_gains: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)      # skills on this resume that the master does not have
    also_named: list[str] = field(default_factory=list)     # skills the posting names that code found: shown, not scored
    remarks: list[str] = field(default_factory=list)
    not_stated: list[str] = field(default_factory=list)     # knockouts the posting says nothing about: notes, never a check

    def asked(self, status: str) -> list[str]:
        return [f.asks or f.name.lower() for f in self.flags if f.status == status]

    @property
    def summary(self) -> str:
        """The result in one sentence."""
        said = []
        for key in POINTS:
            group = [t for t in self.terms if t.group == key]
            if not group:
                continue
            found = [t for t in group if t.kind]
            notes = [f"{sum(t.proven for t in found)} proven in bullets"] if key == "required" and found else []
            said.append(f"{len(found)} of {len(group)} {key}" + ("" if said else f" skill{'' if len(group) == 1 else 's'}")
                        + (f" ({', '.join(notes)})" if notes else ""))
        said[:1] = [f"Matches {said[0]}"] if said else ["This posting names no skills to score"]
        if check := self.asked("check"):
            said.append(f"{len(check)} requirement{'' if len(check) == 1 else 's'} to check: {'; '.join(check)}")
        out = ", ".join(said) + "."
        return out + (f" Can't meet: {'; '.join(no)}." if (no := self.asked("fail")) else "")

    def to_dict(self) -> dict:
        return {"version": VERSION, "score": self.score, "verdict": self.verdict, "ceiling": self.ceiling, "summary": self.summary,
                "remarks": list(self.remarks), "not_stated": list(self.not_stated),
                "cant_meet": [f.name for f in self.flags if f.status == "fail"],
                "to_check": [f.name for f in self.flags if f.status == "check"],
                "parts": [{"key": p.key, "name": p.name, "earned": p.earned, "max": p.max, "detail": p.detail}
                          for p in self.parts],
                "terms": [{"term": t.term, "group": t.group, "earned": t.earned, "evidence": t.kind or "missing", "text": t.text,
                           "points": t.points, "max": t.share, "more": t.more,
                           **({"capped": True} if t.capped else {}), **({"via": t.via} if t.via else {}), **({"also": t.also} if t.also else {})} for t in self.terms],
                "also_named": list(self.also_named),
                "hard_requirements": [{"name": f.name, "status": f.status, "detail": f.detail, "asks": f.asks} for f in self.flags],
                "years_of_experience": self.years, "degree": self.degree_label,
                "left_out_for_space": list(self.ceiling_gains), **({"added_without_proof": list(self.added)} if self.added else {})}

    def console(self) -> str:
        number = self.verdict if self.score is None else f"{_fmt(self.score)} / 100, {self.verdict} (best possible with your master: {_fmt(self.ceiling)})"
        return f"Layer B (job match): {number}. {self.summary}"


KNOCKOUTS = ("Years of experience", "Degree", "Clearance", "Citizenship", "License", "Work authorization", "Work setup", "Location")
STATUS_WORDS = {"pass": "Met", "check": "Check", "fail": "Can't meet"}


def _fmt(x) -> str:
    return "n/a" if x is None else f"{x:g}"


def verdict(score: float | None, levels: dict | None = None) -> str:
    """The number in words. A knockout never changes it: it is said beside it."""
    b = {**LEVELS, **(levels or {})}
    if score is None:
        return TOO_FEW
    if score >= b["strong"]:
        return "Strong match"
    if score >= b["good"]:
        return "Good match"
    if score >= b["stretch"]:
        return "Stretch"
    return "Long shot"


# ------------------------------------------------------------------ years

def _month_index(year: int, month: int) -> int:
    return year * 12 + month - 1


def _span(dates: str, today: date) -> tuple[int, int] | None:
    found = [(int(y), MONTHS[m.lower()[:3]]) for m, y in _MONTH_YEAR.findall(dates or "")]
    years = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", dates or "")]
    if found:
        start = _month_index(*found[0])
        end = _month_index(*found[1]) if len(found) > 1 else None
    elif years:
        start = _month_index(years[0], 1)
        end = _month_index(years[1], 12) if len(years) > 1 else None
    else:
        return None
    if end is None:
        if _NOW.search(dates):
            end = _month_index(today.year, today.month)
        else:
            end = start if found else _month_index(years[0], 12)
    return (start, end) if end >= start else None


def experience_years(roles: list[dict], today: date, shares: dict | None = None) -> tuple[float, list[str]]:
    """Years from role dates: overlapping months count once (at the highest share), a role
    with "Intern" in its title counts at half, and profile shares override either."""
    shares = shares or {}
    month_share: dict[int, float] = {}
    detail = []
    for r in roles:
        sp = _span(r.get("dates", ""), today)
        share = float(shares.get(r.get("id"), INTERN_SHARE if _INTERN.search(r.get("title", "")) else 1.0))
        if sp is None:
            detail.append(f"{r.get('id')}: no dates found, not counted")
            continue
        n = sp[1] - sp[0] + 1
        if share <= 0:
            detail.append(f"{r.get('id')} ({r.get('title', '')}): {n} months, not counted (profile.yaml)")
            continue
        note = "" if share == 1 else f" at {share:g}"
        detail.append(f"{r.get('id')} ({r.get('title', '')}): {n} months{note}")
        for m in range(sp[0], sp[1] + 1):
            month_share[m] = max(month_share.get(m, 0.0), share)
    return round(sum(month_share.values()) / 12, 2), detail


# ------------------------------------------------------------------ degree

DEGREE_LEVELS = {"associate": 1, "bachelor": 2, "master": 3, "phd": 4}
_DEGREE_PATTERNS = [
    (4, r"\b(?:ph\.?\s?d|doctor(?:ate)? of)\b"),
    (3, r"\b(?:master'?s?|m\.?s\.?c?|mba|m\.?tech|m\.?eng|m\.?a)\b"),
    (2, r"\b(?:bachelor'?s?|b\.?s\.?c?|b\.?e|b\.?a|b\.?tech|b\.?eng)\b"),
    (1, r"\bassociate'?s?\b"),
]
_EQUIVALENT = re.compile(r"or\s+(?:an?\s+)?equivalent\s+(?:combination\s+of\s+)?(?:practical\s+|work\s+|"
                         r"professional\s+|relevant\s+)?(?:experience|education)", re.I)


def _degree_level(line: str) -> int:
    head = line.split("\t")[0]
    for level, rx in _DEGREE_PATTERNS:
        if re.search(rx, head, re.I):
            return level
    return 0


def degree_credit(education: list[str], need: str | None, jd_text: str, today: date) -> tuple[float | None, str]:
    """(credit 0 to 1, label), or (None, "") when the JD states no degree."""
    need_level = DEGREE_LEVELS.get((need or "").lower())
    if not need_level:
        return None, ""
    equivalent = bool(_EQUIVALENT.search(jd_text or ""))
    now = _month_index(today.year, today.month)
    best, label = 0.0, "no degree found in the education lines"
    for line in education:
        level = _degree_level(line)
        if not level:
            continue
        name = line.split("\t")[0].strip()
        dates = _MONTH_YEAR.findall(line)
        end = _month_index(int(dates[-1][1]), MONTHS[dates[-1][0].lower()[:3]]) if dates else None
        if end is None or end <= now:
            status, timing = "completed", 1.0
        elif end - now <= DEGREE_SOON_MONTHS:
            status, timing = f"in progress, ends {dates[-1][0].title()} {dates[-1][1]}", 1.0
        else:
            status, timing = f"in progress, ends {dates[-1][0].title()} {dates[-1][1]} (over 6 months away)", 0.5
        if level >= need_level:
            base = 1.0
        elif level == need_level - 1:
            base = 1.0 if equivalent else 0.5
        else:
            base = 0.5 if equivalent else 0.0
        credit = base * timing
        if credit > best or (credit == best and best == 0.0):
            best, label = credit, f"{name} ({status})"
    return best, f"{label}; the JD asks for a {need.lower()}'s degree" + (" or equivalent experience" if equivalent else "")


# ------------------------------------------------------------------ evidence

def _project_kind(p: dict) -> str:
    kind = (p.get("kind") or "").lower()
    name = f"{p.get('name', '')} {p.get('context', '')}"
    if "lab" in kind or re.search(r"\blabs?\b|cyber range", name, re.I):
        return "lab"
    if "academic" in kind or "course" in kind:
        return "coursework"
    return "project"


def _evidence(experience, projects, certs, education, skills, other_sections) -> list[tuple[str, str, bool]]:
    ev: list[tuple[str, str, bool]] = []
    for e in experience:
        ev += [("job", b["text"], False) for b in e.get("bullets", [])]
    for p in projects:
        k = _project_kind(p)
        ev.append(("title", f"{p.get('name', '')} {p.get('context', '')}".strip(), False))
        ev += [(k, b["text"], False) for b in p.get("bullets", [])]
    ev += [("cert", c, False) for c in certs]
    ev += [("coursework", c, False) for c in education]
    for s in other_sections:
        if re.search(r"course", s.get("heading", ""), re.I):
            ev += [("coursework", ln, False) for ln in s.get("lines", [])]
    for s in skills:
        ev.append(("skills", s.get("label", ""), True))
        ev += [("skills", i, True) for i in s.get("items", [])]
    return [x for x in ev if x[1].strip()]


def evidence_from_plan(plan: dict) -> list[tuple[str, str, bool]]:
    """The resume as shown: projects not selected are left out."""
    return _evidence(plan.get("experience", []), [p for p in plan.get("projects", []) if p.get("selected", True)],
                     plan.get("certifications", []), plan.get("education", []), plan.get("skills", []),
                     plan.get("other_sections", []))


def evidence_from_master(master: dict) -> list[tuple[str, str, bool]]:
    return _evidence(master.get("experience", []), master.get("projects", []), master.get("certifications", []),
                     master.get("education", []), master.get("skills", []), master.get("other_sections", []))


_NOT_HELD_YET = re.compile(r"\b(?:in progress|expected|pending|planned|scheduled|studying)\b", re.I)


def _worth(term: str, kind: str, text: str, short: bool, matcher: JDMatcher, w: dict) -> tuple[float, str]:
    """(what this text is worth as proof of the term, the synonym or field name it matched by)."""
    hit = matcher.how(term, text, short)
    if hit.score > 0 and kind == "cert" and matcher.cert_choices(term):       # the posting names this certification: having it is the full proof
        return (w["skills"] if _NOT_HELD_YET.search(text) else 1.0), hit.via
    return round(w[kind] * hit.score, 3), hit.via


def term_evidence(term: str, evidence, matcher: JDMatcher, weights: dict | None = None,
                  group: str = "required") -> TermResult:
    """The best proof of one term by itself."""
    w = {**PROOF, **(weights or {})}
    best = TermResult(term, group, 0.0, "")
    for kind, text, short in evidence:
        worth, via = _worth(term, kind, text, short, matcher, w)
        if worth > best.earned or worth == best.earned > 0 and best.kind == "title" != kind:      # a bullet says more than a name
            best = TermResult(term, group, worth, kind, text, via=via)
    return best


def _same_text(text: str) -> str:
    return " ".join(sorted(set(re.findall(r"[a-z0-9+#&]+", text.lower()))))


def prove(terms: list[tuple[str, str]], evidence, matcher: JDMatcher, weights: dict | None = None) -> list[TermResult]:
    """The proof of each (term, group), when one text can prove only MOST_PER_TEXT of them. The best proof comes first; a text
    with more names than places gives them to required skills, and to those that have no other proof."""
    w = {**PROOF, **(weights or {})}
    found: list[list[tuple]] = []
    for term, _ in terms:
        rows = []
        for kind, text, short in evidence:
            worth, via = _worth(term, kind, text, short, matcher, w)
            if worth > 0:
                rows.append((worth, kind, text, None if short or worth <= w["skills"] else _same_text(text), via))
        found.append(sorted(rows, key=lambda r: (-r[0], r[1] == "title", r[4] != "")))      # its own name before a synonym
    load: dict[str, list[int]] = {}                 # text -> the terms it proves
    taken: dict[int, tuple] = {}
    for level in sorted({r[0] for rows in found for r in rows if r[3]}, reverse=True):
        def place(n: int, tried: set[str]) -> bool:
            for row in found[n]:
                if row[0] != level or not row[3] or row[3] in tried:
                    continue
                tried.add(row[3])
                there = load.setdefault(row[3], [])
                if len(there) >= MOST_PER_TEXT:     # can one of them move to another text that is worth the same?
                    moved = next((m for m in there if taken[m][0] == level and place(m, tried)), None)
                    if moved is None:
                        continue
                    there.remove(moved)
                there.append(n)
                taken[n] = row
                return True
            return False

        def next_best(n: int) -> float:
            return max((r[0] for r in found[n] if r[0] < level), default=0.0)
        for n in sorted((n for n in range(len(terms)) if n not in taken), key=lambda n: (terms[n][1] != "required", next_best(n), n)):
            place(n, set())
    out = []
    for n, (term, group) in enumerate(terms):
        if n in taken:
            out.append(TermResult(term, group, *taken[n][:3], via=taken[n][4]))
        elif full := next((r for r in found[n] if r[3]), None):         # named in a bullet that proves enough already
            out.append(TermResult(term, group, w["skills"], full[1], full[2], capped=True, via=full[4]))
        elif found[n]:
            out.append(TermResult(term, group, *found[n][0][:3], via=found[n][0][4]))
        else:
            out.append(TermResult(term, group, 0.0, ""))
    return out


# ------------------------------------------------------------------ hard requirements

@dataclass
class HardRequirements:
    work_country: str | None = None
    work_auth_required: bool = False
    no_sponsorship: bool = False
    citizenship_required: bool = False
    citizenship_country: str | None = None
    clearance: str | None = None
    work_setup: str | None = None
    locations: list[str] = field(default_factory=list)
    remote_areas: list[str] = field(default_factory=list)
    places: list[tuple[str, str | None]] = field(default_factory=list)    # (where the job is, its country or None if not clear)
    pick_one: bool = True          # the places are a choice; False when it is not clear which of them is the job's


def _country(text: str) -> str:
    t = text.strip().strip(".").lower()
    return "United States" if t in US_NAMES or t.rstrip(".") in US_NAMES else text.strip().strip(".").title()


def _places_in(text: str) -> list[str]:
    """US places named in a piece of text: "City, ST", "City, State", state names, DC."""
    out = []
    for m in re.finditer(r"\b([A-Z][a-zA-Z.]+(?:\s[A-Z][a-zA-Z.]+){0,2}),\s*([A-Z]{2})\b(?![a-zA-Z])", text):
        if m.group(2) in STATES:
            out.append(f"{m.group(1)}, {m.group(2)}")
    names = sorted(_STATE_BY_NAME, key=len, reverse=True)
    for n in names:
        if re.search(rf"\b{re.escape(n)}\b", text, re.I) and not any(STATES[_STATE_BY_NAME[n]] in o or
                                                                     o.endswith(", " + _STATE_BY_NAME[n]) for o in out):
            out.append(STATES[_STATE_BY_NAME[n]])
    if re.search(r"\bD\.?C\.?\b", text) and not any("DC" in o or "Columbia" in o for o in out):
        out.append("District of Columbia")
    return list(dict.fromkeys(out))


def scan_hard_requirements(jd_text: str, requirements: dict | None) -> HardRequirements:
    req = requirements or {}
    text = jd_text or ""
    h = HardRequirements()
    m = re.search(r"(?i:authori[sz](?:ed|ation)\s+to\s+work\s+in\s+(?:the\s+)?)(United States(?: of America)?|U\.S\.A?\.?|"
                  r"USA|US|[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)", text)
    if m:
        h.work_country, h.work_auth_required = _country(m.group(1)), True
    elif re.search(r"(?:legally\s+)?authori[sz]ed\s+to\s+work|work\s+authori[sz]ation\s+(?:is\s+)?required", text, re.I):
        h.work_auth_required = True
    h.no_sponsorship = bool(re.search(
        r"(?:unable|not able|will not|won't|cannot|can't|do(?:es)? not|not)\s+(?:to\s+)?(?:provide\s+|offer\s+)?"
        r"(?:visa\s+|immigration\s+|employment\s+)?sponsor|without\s+(?:the\s+need\s+for\s+)?(?:current\s+or\s+"
        r"future\s+|any\s+)?(?:visa\s+)?sponsorship|sponsorship\s+is\s+not\s+(?:available|offered|provided)"
        r"|no\s+(?:visa\s+)?sponsorship", text, re.I))
    us_citizen = re.search(r"\b(?:U\.?\s?S\.?|United States|American)\s+citizen", text, re.I)
    h.citizenship_required = bool(req.get("citizenship_required")) or bool(us_citizen)
    h.citizenship_country = "United States" if us_citizen else None
    clearance = (req.get("clearance") or "").strip()
    h.clearance = clearance or None
    setup = (req.get("work_setup") or "").lower()
    h.work_setup = setup if setup in ("onsite", "hybrid", "remote") else None

    locs: list[str] = []
    for lm in re.finditer(r"(?im)^\s*(?:job\s+|work\s+)?locations?\s*[:\-]\s*(.+)$", text):
        locs += _places_in(lm.group(1))
    for m in re.finditer(r"\b([A-Z][a-zA-Z.]+(?:\s[A-Z][a-zA-Z.]+){0,2}),\s*([A-Z]{2})\b(?![a-zA-Z])", text):
        if m.group(2) in STATES:
            locs.append(f"{m.group(1)}, {m.group(2)}")
    for sent in re.split(r"(?<=[.!?])\s+|\n", text):
        if re.search(r"\bremote\b", sent, re.I) and re.search(
                r"\b(reside|resident|residents|located|live|living|based|within|only|eligible)\b", sent, re.I):
            areas = _places_in(sent)
            if re.search(r"\b(?:U\.S\.|United States|USA)\b", sent) and not areas:
                areas = ["United States"]
            h.remote_areas += areas
    h.locations = list(dict.fromkeys(locs))
    h.remote_areas = list(dict.fromkeys(h.remote_areas))
    h.places, h.pick_one = _stated_places(text, h.work_setup)
    return h


SETUP_WORDS = re.compile(r"\b(?:fully|partly|\d+\s+days?[^,;/|]*|remote(?:ly)?|hybrid|on-?\s?site|in-?\s?(?:person|office)|telework|flexible|"
                         r"multiple|various|several|any(?:where)?|nationwide|locations?|office)\b", re.I)
US_CITY = re.compile(r"\b([A-Z][a-zA-Z.]+(?:\s[A-Z][a-zA-Z.]+){0,2}),\s*([A-Z]{2})\b(?![a-zA-Z])")
# Names that are also a state or a first name are read only where a place is expected.
_SURE = "|".join(re.escape(x) for x in sorted(set(SPELLINGS) - {"Georgia", "Jordan", "Chad", "America"}, key=len, reverse=True))
IN_COUNTRY = re.compile(rf"\b((?:[A-Z][\w.'-]+(?:\s[A-Z][\w.'-]+){{0,2}},\s*){{1,2}})({_SURE})(?!\w)")
COUNTRY = re.compile(rf"(?<![\w-])({_SURE})(?!\w)")


def _one_place(text: str, jd_text: str) -> tuple[str, str | None] | None:
    """(the place, its country or None) of one place in a location line."""
    parts = [x for x in (re.sub(r"\s+\d{5}(?:-\d{4})?$", "", p).strip(" .:()[]-\u2013\u2014") for p in text.split(",")) if x]
    if not parts or not re.search(r"[A-Z]", text):
        return None
    place, last = ", ".join(parts), parts[-1]
    if last in STATES or last.lower() in _STATE_BY_NAME or re.search(r"\bD\.?C\b", last):
        return place, "United States"
    if name := country_name(last):
        return place, name
    if m := COUNTRY.search(text):
        return place, country_name(m.group(1))
    # Georgia before another word may be the country
    if set(_places_in(text)) - {"Georgia"} or any(m.group(1).lower() == place.lower() and m.group(2) in STATES for m in US_CITY.finditer(jd_text)):
        return place, "United States"
    return place, None


def _stated_places(text: str, setup: str | None) -> tuple[list[tuple[str, str | None]], bool]:
    """Where the posting says the job is, with countries. A location line decides; without one, the places it names."""
    found = []
    for m in re.finditer(r"(?im)^\W*(?:[\w/]+[ \t]+){0,2}locations?(?:[ \t]*[:\-\u2013][ \t]*|[ \t]*:?[ \t]*\n\s*)(\S.*)$", text):
        for one in re.split(r"\s+(?:or|and)\s+|[/;|\u2022\u00b7]", SETUP_WORDS.sub(" ", m.group(1))):
            found.append(_one_place(one, text))
    if any(found):
        return list(dict.fromkeys(x for x in found if x)), True
    if setup == "remote":
        for s in re.split(r"(?<=[.!?])\s+|\n", text):
            limit = r"\b(?:reside|residents?|located|live|living|based|eligible" + (r"|within|only" if re.search(r"\bremote", s, re.I) else "") + r")\b"
            if re.search(limit, s, re.I):
                found += [(m.group(1), country_name(m.group(1))) for m in COUNTRY.finditer(s)] + [(x, "United States") for x in _places_in(s)]
        return list(dict.fromkeys(found)), True
    abroad = [(m.start(), m.end(), m.group(0), country_name(m.group(2))) for m in IN_COUNTRY.finditer(text)]
    found = [(a, place, name) for a, _, place, name in abroad]
    found += [(m.start(), m.group(0), "United States") for m in US_CITY.finditer(text)
              if m.group(2) in STATES and not any(a <= m.start() < b for a, b, _, _ in abroad)]
    return list(dict.fromkeys((place, name) for _, place, name in sorted(found))), False


def _place_key(text: str) -> tuple[str | None, str | None]:
    """(city, state abbreviation) of a place, either may be None."""
    t = text.strip()
    if t.lower() in US_NAMES:
        return None, "US"
    m = re.match(r"^(.+?),\s*([A-Za-z .]+)$", t)
    if m:
        city, st = m.group(1).strip().lower(), m.group(2).strip()
        st = "DC" if st.upper().replace(".", "") == "DC" else st
        abbr = st.upper() if st.upper() in STATES else _STATE_BY_NAME.get(st.lower())
        return city, abbr
    if t.upper() in STATES:
        return None, t.upper()
    if t.lower() in _STATE_BY_NAME:
        return None, _STATE_BY_NAME[t.lower()]
    return t.lower(), None


def _place_match(jd_place: str, mine: str) -> bool:
    here, there = area(mine), area(jd_place)
    if here and there:
        return bool(here & there)
    jc, js = _place_key(jd_place)
    mc, ms = _place_key(mine)
    if here or there:
        return has(here, jc, js) if here else has(there, mc, ms)
    if js == "US":
        return ms is not None
    if jc and mc:
        return jc == mc and (js == ms or not js or not ms)
    return bool(js) and js == ms


def _clearance_level(text: str | None) -> int | None:
    t = (text or "").lower()
    for name, level in CLEARANCE_LEVELS:
        if re.search(rf"\b{re.escape(name)}\b", t):
            return level
    return None


def _relocation(h: HardRequirements, p: Profile) -> tuple[str, str]:
    """(status, detail) of the location for someone who would relocate, but only within some countries."""
    allowed = [country_name(c) or c for c in p.relocate_within]
    mine, places, remote = " or ".join(allowed), h.places, h.work_setup == "remote"
    if not places:
        return "pass", "remote, with no area limit stated"
    names = ", ".join(place for place, _ in places)
    what = f"remote work limited to {names}" if remote else f"the job is in {names}"
    if h.pick_one and any(_place_match(place, x) for place, _ in places for x in p.locations):
        return "pass", f"{what}; matches your locations"
    inside = [country in allowed for _, country in places]
    if all(inside) or (h.pick_one and any(inside)):
        return "pass", f"{what}; open to relocation within {mine}"
    if any(inside):
        return "check", f"the JD names {names}; not all of them are in {mine}"
    if any(country is None for _, country in places):
        return "check", f"{what}; its country is not clear, and you would relocate within {mine}"
    return "check", f"{what} ({', '.join(dict.fromkeys(c for _, c in places))}), outside {mine}, where you would relocate"


def _optional(rx: str, jd_text: str) -> bool:
    """True when every line of the posting that has these words says they are optional."""
    from ..jdextract import only_optional
    return only_optional(lambda text: bool(re.search(rx, text, re.I)), jd_text)


_YEARS = re.compile(r"(?<![\d.])(?P<n>\d{1,2}|[a-z]+)\s*\+?\s*(?:(?:-|to|\u2013)\s*\d+\s*\+?\s*)?(?:\(\d+\)\s*)?(?:years?|yrs?)(?-i:(?![a-z]))'?"
                    r"(?P<rest>[^.;:,()\n\u2022]*)", re.I)
_FIELD = re.compile(r"(?:.{0,60}?\bexperience\b)?(?:\s*(?:in|with|as|of|working)\s+(?:(?!\band an?\b|\bor an?\b).)+)?", re.I)
_ANY_YEARS = set("of in a an the as and or with at least minimum more plus experience work working professional relevant related industry hands on "
                 "full time part paid prior previous proven practical similar role roles position field years year is are required needed must "
                 "have total overall job equivalent degree s".split())


def _years_asked(need: float, jd_text: str) -> tuple[str, bool]:
    """(the posting's words for the years, True if they are about one field), like ("2+ years SOC experience", True)."""
    first = ""
    for m in _YEARS.finditer(jd_text or ""):
        said = NUMBER_WORDS.get(m["n"].lower(), m["n"])
        if said != f"{need:g}":
            continue
        rest = _FIELD.match(m["rest"])          # "SOC experience", "experience in cloud security", "in a SOC", and nothing after that
        if not rest:
            continue
        words = " ".join((m.group(0)[:m.start("rest") - m.start()] + rest.group(0)).split()[:12])
        if any(w not in _ANY_YEARS for w in re.findall(r"[a-z]+", rest.group(0).lower())):
            return words, True
        first = first or words
    return first if "experience" in first.lower() else f"{need:g}+ years of experience", False


def years_flag(years: float, need: float | None, jd_text: str) -> Flag | None:
    if not isinstance(need, (int, float)) or need <= 0:
        return None
    asks, one_field = _years_asked(need, jd_text)
    detail = f"your jobs add up to {years:g} years (internships count half); the posting asks for {asks}"
    optional = _optional(rf"\b(?:{need:g}|{'|'.join(w for w, v in NUMBER_WORDS.items() if v == f'{need:g}') or need})\b.{{0,20}}(?:years?|yrs?)", jd_text)
    if years < need / 2 and not optional:
        return Flag("Years of experience", "fail", detail + ", more than twice as many", asks)
    if years < need:
        return Flag("Years of experience", "check", detail + (", as a plus" if optional else ""), asks)
    if one_field:
        return Flag("Years of experience", "check", detail + ". Code can't tell how many of yours are in that field", asks)
    return Flag("Years of experience", "pass", detail, asks)


def degree_flag(credit: float | None, label: str, need: str | None, jd_text: str) -> Flag | None:
    if credit is None:
        return None
    from ..jdextract import DEGREE_WORDS
    asks = "a PhD" if need.lower() == "phd" else f"a{'n' if need.lower() == 'associate' else ''} {need.lower()}'s degree"
    may = bool(_EQUIVALENT.search(jd_text or "")) or _optional(DEGREE_WORDS[need.lower()], jd_text)
    return Flag("Degree", "pass" if credit >= 1 else "check" if credit > 0 or may else "fail", label, asks)


_LICENSE = re.compile(r"\b(?:driver'?s?'?\s+licen[sc]e|(?:professional|state|active|current|valid)\s+(?:\w+\s+)?licen[sc]e(?!\s+(?:renewal|management|key))|"
                      r"licensure|must be licensed)\b", re.I)


def license_flag(jd_text: str) -> Flag | None:
    m = _LICENSE.search(jd_text or "")
    return Flag("License", "check", f"the posting says '{m.group()}'; your profile has no answer for it", m.group().lower()) if m else None


def hard_flags(h: HardRequirements, p: Profile) -> list[Flag]:
    """The knockouts that profile.yaml answers."""
    flags = _profile_flags(h, p)
    places = ", ".join(h.remote_areas if h.work_setup == "remote" else h.locations)
    asks = {"Clearance": h.clearance if "clearance" in (h.clearance or "").lower() else f"{h.clearance} clearance",
            "Citizenship": f"{h.citizenship_country} citizenship" if h.citizenship_country else "citizenship",
            "Work authorization": "; ".join(x for x in (f"authorization to work in {h.work_country}" if h.work_country else "work authorization"
                                                        if h.work_auth_required else "", "no visa sponsorship" if h.no_sponsorship else "") if x),
            "Work setup": f"{h.work_setup} work", "Location": f"location ({places})" if places else "location"}
    for f in flags:
        f.asks = asks[f.name]
    return flags


def _profile_flags(h: HardRequirements, p: Profile) -> list[Flag]:
    flags: list[Flag] = []
    mine = {_country(c) for c in p.work_countries}

    if h.work_country or h.work_auth_required or h.no_sponsorship:
        asks = (f"authorization to work in {h.work_country}" if h.work_country else
                "work authorization" if h.work_auth_required else "")
        asks = "; ".join(x for x in (asks, "no visa sponsorship" if h.no_sponsorship else "") if x)
        if h.no_sponsorship and p.needs_sponsorship is True:
            flags.append(Flag("Work authorization", "fail", f"the JD asks for {asks}; profile.yaml says you need sponsorship"))
        elif h.work_country and mine:
            ok = h.work_country in mine
            flags.append(Flag("Work authorization", "pass" if ok else "fail",
                              f"the JD asks for {asks}; profile.yaml lists {', '.join(sorted(mine))}"))
        elif h.no_sponsorship and p.needs_sponsorship is False and not h.work_country:
            flags.append(Flag("Work authorization", "pass", f"the JD asks for {asks}; you need no sponsorship"))
        elif not h.work_country and p.needs_sponsorship is False and mine:
            flags.append(Flag("Work authorization", "pass", f"the JD asks for {asks}; you need no sponsorship"))
        else:
            flags.append(Flag("Work authorization", "check", f"the JD asks for {asks}; answer it in profile.yaml"))

    if h.clearance:
        need, have = _clearance_level(h.clearance), _clearance_level(p.clearance)
        if p.clearance is None or need is None or have is None:
            flags.append(Flag("Clearance", "check", f"the JD asks for {h.clearance}"
                              + ("; answer it in profile.yaml" if p.clearance is None else "")))
        else:
            flags.append(Flag("Clearance", "pass" if have >= need else "fail",
                              f"the JD asks for {h.clearance}; profile.yaml: {p.clearance}"))

    if h.citizenship_required:
        mine_c = {_country(c) for c in p.citizenship}
        what = f"{h.citizenship_country} citizenship" if h.citizenship_country else "citizenship"
        if not mine_c or not h.citizenship_country:
            flags.append(Flag("Citizenship", "check", f"the JD asks for {what}"
                              + ("; answer it in profile.yaml" if not mine_c else "")))
        else:
            ok = h.citizenship_country in mine_c
            flags.append(Flag("Citizenship", "pass" if ok else "fail", f"the JD asks for {what}"))

    if h.work_setup:
        if not p.work_setup:
            flags.append(Flag("Work setup", "check", f"the job is {h.work_setup}; answer it in profile.yaml"))
        elif "any" in p.work_setup:
            flags.append(Flag("Work setup", "pass", f"the job is {h.work_setup}; you accept any setup"))
        else:
            ok = {"remote": {"remote"}, "hybrid": {"hybrid", "onsite"}, "onsite": {"onsite"}}[h.work_setup] & set(p.work_setup)
            flags.append(Flag("Work setup", "pass" if ok else "fail",
                              f"the job is {h.work_setup}; you accept {', '.join(p.work_setup)}"))

    if h.work_setup != "remote" and not (h.places or h.locations):       # no location stated: a note, and nothing to answer
        return flags
    if p.willing_to_relocate is True and p.relocate_within:
        flags.append(Flag("Location", *_relocation(h, p)))
    elif p.willing_to_relocate is True:
        where = (f"remote work limited to {', '.join(h.remote_areas)}" if h.work_setup == "remote" and h.remote_areas
                 else f"the job is in {', '.join(h.locations or [x for x, _ in h.places])}" if h.work_setup != "remote" else "remote, with no area limit stated")
        flags.append(Flag("Location", "pass", f"{where}; open to relocation"))
    elif h.work_setup == "remote" and not h.remote_areas:
        flags.append(Flag("Location", "pass", "remote, with no area limit stated"))
    else:
        places = h.remote_areas if h.work_setup == "remote" else h.locations or [x for x, _ in h.places]
        what = f"{'remote work limited to' if h.work_setup == 'remote' else 'the job is in'} {', '.join(places)}"
        if not p.locations:
            flags.append(Flag("Location", "check", f"{what}; add your locations to profile.yaml"))
        elif any(_place_match(a, b) for a in places for b in p.locations):
            flags.append(Flag("Location", "pass", f"{what}; matches your locations"))
        elif h.work_setup != "remote" and p.willing_to_relocate is None:
            flags.append(Flag("Location", "check", f"{what}; not in your locations, and relocation is unanswered"))
        else:
            flags.append(Flag("Location", "fail", f"{what}; not in your locations"))
    return flags


# ------------------------------------------------------------------ score

_KIND_OF_THING = {_stem(w) for w in ("tool", "platform", "solution", "software", "technology", "system", "product")}


# Synonyms that work both ways: two names of one skill
_BOTH_WAYS = [[a, b] for a, names in SYNONYMS.items() for b in names if a < b and a in SYNONYMS.get(b, [])]


def _skill_key(term: str, matcher: JDMatcher) -> str:
    """The same for two names of one skill."""
    if len(certs := matcher.cert_choices(term)) == 1:
        return "cert " + min(matcher._cert_names(certs[0]))
    words = _tokens(term)
    bare = [w for w in words if w not in _KIND_OF_THING] or words
    said = {_compact(term), "".join(bare)}
    key = "".join(bare)
    for kind, groups in (("alias ", matcher.truth.aliases), ("synonym ", _BOTH_WAYS)):
        for group in groups:
            if any(_compact(n) in said or "".join(_tokens(n)) in said for n in group):
                key, said = kind + _compact(group[0]), said | {_compact(n) for n in group}
                break
    return key


def posting_terms(requirements: dict | None, matcher: JDMatcher) -> tuple[list[tuple[str, str]], dict[str, list[str]], list[str]]:
    """(the skills to score with their group, other names of each, the ones code added to the list)."""
    req = requirements or {}
    named = {t.casefold() for t in req.get("also_named") or []}
    first: dict[str, str] = {}
    out, also, extra = [], {}, []
    for group in POINTS:
        for t in req.get(f"{group}_skills") or []:
            if t.casefold() in named:
                extra.append(t)
                continue
            key = _skill_key(t, matcher)
            if key in first:
                also[first[key]].append(t)
                continue
            first[key], also[t] = t, []
            out.append((t, group))
    return out, also, extra


def _score(evidence, terms, cfg, matcher) -> tuple[float | None, list[Part], list[TermResult]]:
    mcfg = (cfg or {}).get("match") or {}
    points = {**POINTS, **(mcfg.get("points") or {})}
    rows = prove(terms, evidence, matcher, mcfg.get("proof"))
    groups = {key: g for key in POINTS if (g := [t for t in rows if t.group == key])}
    if len(rows) < FEWEST_SKILLS:
        return None, [], rows
    total, parts, score = sum(points[k] for k in groups), [], 0.0
    for key, group in groups.items():
        most = points[key] / total * 100
        for t in group:
            t.share, t.points = round(most / len(group), 2), round(most / len(group) * t.earned, 2)
        earned = most * sum(t.earned for t in group) / len(group)
        score += earned
        n = sum(1 for t in group if t.kind)
        parts.append(Part(key, PART_NAMES[key], round(earned, 1), round(most, 1), f"{n} of {len(group)} on this resume, {most / len(group):.1f} points each"))
    return round(score, 1), parts, rows


def _more(t: TermResult, best: TermResult | None, w: dict) -> str:
    """What would earn more for this requirement, and never something that is not true."""
    if best and best.earned > t.earned and best.text != t.text:
        return f'Your master proves it better, in {KIND_LABELS[best.kind]}: "{best.text}"'
    if not t.kind:
        return "Your master doesn't have it. If you have really used it, write the true work in your master."
    if t.capped:
        return f"This bullet already proves {MOST_PER_TEXT} other requirements. If it is true, a bullet of its own would count in full."
    if t.earned >= 1:
        return ""
    if t.kind == "skills":
        return f"It is only listed. If you used it, a true bullet that says how earns {w['project']:.0%} of the points from a project and {w['job']:.0%} from a job."
    if t.kind == "title":
        return f"Only the project's name has it. A bullet that says how you used it earns up to {w['project']:.0%} of the points."
    if t.kind == "cert" and _NOT_HELD_YET.search(t.text):
        return "It counts in full once you have it."
    return "Only work in a job earns more."


def score_match(plan: dict, master: dict, requirements: dict | None, jd_text: str, cfg: dict | None = None,
                profile: Profile | None = None, today: date | None = None,
                matcher: JDMatcher | None = None, proven: bool = True) -> MatchResult:
    """Layer B on the shown resume, with the ceiling from the whole master. Skills added without proof count here as the
    skills line, and not at all in the ceiling. proven=False: the text is not all from the master (Just want file), so the
    ceiling is the master's alone and the score can be above it."""
    profile = profile or Profile()
    today = today or date.today()
    matcher = matcher or JDMatcher.from_cfg(cfg or {})
    mcfg, req = (cfg or {}).get("match") or {}, requirements or {}
    roles = plan.get("experience") or master.get("experience") or []
    education = plan.get("education") or master.get("education") or []
    wanted, also, extra = posting_terms(req, matcher)
    score, parts, terms = _score(evidence_from_plan(plan), wanted, cfg, matcher)
    ceil, _, c_terms = _score(evidence_from_master(master), wanted, cfg, matcher)
    w = {**PROOF, **(mcfg.get("proof") or {})}
    gains = []
    for t, c in zip(terms, c_terms):
        t.also, t.more = also[t.term], _more(t, c, w)
        if c.earned > t.earned:
            here = f"{KIND_LABELS[t.kind]} here ({t.earned:g})" if t.kind else "missing here"
            gains.append(f"{t.term}: {KIND_LABELS[c.kind]} in your master ({c.earned:g}), {here}")
    years, detail = experience_years(roles, today, profile.experience_share)
    credit, label = degree_credit(education, req.get("degree"), jd_text, today)
    flags = [f for f in (years_flag(years, req.get("years_required"), jd_text), degree_flag(credit, label, req.get("degree"), jd_text)) if f]
    asked = {f.name: f for f in hard_flags(scan_hard_requirements(jd_text, req), profile)}
    if lic := license_flag(jd_text):
        asked["License"] = lic
    flags += [asked[k] for k in KNOCKOUTS if k in asked]
    not_stated = [f"{k} not stated" for k in KNOCKOUTS if k not in {f.name for f in flags}]
    remarks = []
    if score is None:
        remarks.append(f"The posting names {len(wanted)} skill{'' if len(wanted) == 1 else 's'}. With fewer than {FEWEST_SKILLS}, a number would say nothing.")
    elif len(parts) == 1:
        remarks.append(f"The posting has only {parts[0].key} skills, so they count for all 100 points.")
    return MatchResult(score, verdict(score, mcfg.get("levels")), parts, terms, flags, years, detail, label,
                       max(ceil, score) if ceil is not None and score is not None and proven and not names(plan) else ceil, gains, names(plan),
                       extra, remarks, not_stated)


def score_ceiling(master: dict, requirements: dict | None, jd_text: str, cfg: dict | None = None,
                  profile: Profile | None = None, today: date | None = None) -> MatchResult:
    """The best match possible with the whole master (score --master --jd)."""
    m = dict(master)
    m["projects"] = [dict(p, selected=True) for p in master.get("projects", [])]
    r = score_match(m, master, requirements, jd_text, cfg, profile, today)
    r.ceiling, r.ceiling_gains = r.score, []
    return r


# ------------------------------------------------------------------ report

def match_lines(r: MatchResult, title: str = "Layer B: job match") -> list[str]:
    L = [f"### {title}: " + (r.verdict if r.score is None else f"{_fmt(r.score)} / 100, {r.verdict}"), "", r.summary, *r.remarks, ""]
    if r.ceiling is not None:
        L += [f"Best match possible with your master: {_fmt(r.ceiling)}", ""]
    if r.added:
        L += [f"This score can be above the best one possible with your master, because it counts skills you added without master proof "
              f"({', '.join(r.added)}) as the skills line. The best possible score counts only what your master has.", ""]
    L += [f"- {p.name}: {p.earned:g} / {p.max:g} ({p.detail})" for p in r.parts]
    if r.parts:
        L.append("")
    if r.flags:
        L.append("Requirements beside the score (they never change it):")
        L += [f"- {STATUS_WORDS[f.status].upper()} {f.name}: {f.detail}" for f in r.flags]
        if r.years_detail:
            L.append("- Years counted: " + "; ".join(r.years_detail))
        L.append("")
    if r.not_stated:
        L += ["Notes: " + "; ".join(r.not_stated), ""]
    if r.terms:
        L += ["Every skill in the posting, its points and its proof:", ""]
    for t in r.terms:
        proof = "missing" if not t.kind else f'{KIND_LABELS[t.kind]}: "{t.text}"'
        points = f"{t.points:g} of {t.share:g}" if t.share else f"worth {t.earned:g}"
        L.append(f"- {t.term} ({t.group}{', also ' + ', '.join(t.also) if t.also else ''}): {points}, {proof}")
        if t.via:
            L.append(f"  - matched via {t.via}")
        if t.more:
            L.append(f"  - {t.more}")
    if r.also_named:
        L += ["", f"Also named in the posting, found by code and not scored: {', '.join(r.also_named)}"]
    L.append("")
    if r.ceiling_gains:
        L.append("Covered better by your master than by this resume (left out for space):")
        L += [f"- {g}" for g in r.ceiling_gains]
        L.append("")
    return L
