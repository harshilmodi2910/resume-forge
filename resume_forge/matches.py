"""The one or two strongest matches between a posting and a resume, for messages (docs/message_rules.md).

Code only, no AI: required before preferred; job evidence and certifications before projects, labs and
coursework."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .jdmatch import JDMatcher
from .rules import frameworks_in
from .scoring.match import _project_kind
from .selection import project_head

RANK = {"cert": 0, "job": 0, "project": 1, "lab": 2, "coursework": 3}
GROUPS = ("required", "preferred")
MOST = 2
HELP_DESK = re.compile(r"\bhelp[\s-]?desk\b", re.I)
OPEN_ROLE = "the open role"
_ID_WORD = r"(?:job|requisition|req|posting|position|vacancy|reference|ref)"
_JOB_ID = re.compile(rf"\b({_ID_WORD}\.?\s*(?:id|number|no\.?|num|code|#)|requisition|req\.?)\s*[:#\-]*\s*"
                     r"((?=[\w./-]*\d)[A-Za-z0-9][\w./-]{1,30})", re.I)


@dataclass
class Match:
    id: str                         # the bullet, or cert_1
    requirement: str
    group: str                      # required or preferred
    kind: str                       # job, project, lab, coursework or cert
    label: str                      # the job title, project name or certification
    text: str
    via: str = ""                   # the synonym or field name it matched by, for the page
    words: str = ""                 # then the name the line itself has: a letter may use only this one
    more: tuple[str, str] | None = None     # for a cover letter: (id, text) of a second bullet of the same job or project

    @property
    def named(self) -> str:
        """What the AI and the subject line get: never a name that only counts in the matching."""
        return self.words or self.requirement

    @property
    def short(self) -> str:
        """What the subject line says."""
        if self.kind == "cert":
            return cert_short(self.text)
        return self.label if self.kind in ("project", "lab", "coursework") else self.named


def cert_short(line: str) -> str:
    """ "CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2025" -> "Security+". """
    name = re.split(r"\||\t|\s[-\u2013]\s", line, maxsplit=1)[0]
    code = re.search(r"\(([A-Z]{2,4}\d?-[A-Z]?\d{2,4})\)", name)
    name = re.sub(r"\s*\([^)]*\)", "", name).strip(" .,;:")
    return code[1] if code and len(name.split()) > 5 else re.sub(r"^CompTIA\s+", "", name)


def proofs(plan: dict) -> list[tuple[str, str, str, str]]:
    """(id, kind, label, text) of all a match can come from, in resume order."""
    out = [(b["id"], "job", e.get("title") or "Job", b["text"]) for e in plan.get("experience") or [] for b in e["bullets"]]
    out += [(b["id"], _project_kind(p), project_head(p["name"]), b["text"]) for p in plan.get("projects") or []
            if p.get("selected", True) for b in p["bullets"]]
    return out + [(f"cert_{n}", "cert", cert_short(c), c) for n, c in enumerate(plan.get("certifications") or [], 1)]


def find(plan: dict, requirements: dict | None, matcher: JDMatcher) -> list[Match]:
    """The best proof of each requirement that has a strong one, strongest first."""
    out, all_proofs = [], proofs(plan)
    for g, group in enumerate(GROUPS):
        for n, term in enumerate((requirements or {}).get(f"{group}_skills") or []):
            best = None
            for k, (pid, kind, label, text) in enumerate(all_proofs):
                hit = matcher.how(term, text, False)
                if hit.score <= 0:
                    continue
                key = (RANK[kind], hit.kind in ("synonym", "field"), k)
                if best is None or key < best[0]:
                    best = key, Match(pid, term, group, kind, label, text, via=hit.via, words=hit.name if hit.kind in ("synonym", "field") else "")
            if best:
                out.append(((g, best[0][0], n), best[1]))
    return [m for _, m in sorted(out, key=lambda x: x[0])]


def pick(found: list[Match], used: set[str] = frozenset(), most: int = MOST) -> list[Match]:
    """The strongest ones, each from another line of the resume. Of equals, a certification and a bullet
    say more than two of a kind."""
    left, out = [m for m in found if m.id not in used], []
    while left and len(out) < most:
        level = (left[0].group, RANK[left[0].kind])
        equals = [m for m in left if (m.group, RANK[m.kind]) == level]
        kinds = {m.kind for m in out}
        out.append(next((m for m in equals if m.kind not in kinds), equals[0]))
        left = [m for m in left if m.id != out[-1].id]
    return out


def strongest(run: dict, master: dict, cfg: dict, used: set[str] = frozenset(), most: int = MOST) -> list[Match]:
    """What the AI gets for a message from this run or Letters entry. Certifications are the master's."""
    plan = {**(run.get("plan") or {}), "certifications": master.get("certifications") or []}
    return pick(find(plan, run.get("requirements"), JDMatcher.from_cfg(cfg)), used, most)


def for_letter(run: dict, master: dict, cfg: dict, most: int = 3) -> list[Match]:
    """What the AI gets for a cover letter (docs/cover_letter_rules.md): two or three matches, at most one of them a
    certification, each with a second bullet of the same job or project that proves the same requirement. Of equals,
    one whose framework the posting names too goes first."""
    plan = {**(run.get("plan") or {}), "certifications": master.get("certifications") or []}
    req, matcher = run.get("requirements") or {}, JDMatcher.from_cfg(cfg)
    asked = set(frameworks_in(" ".join([run.get("jd_raw") or "", *(t for g in GROUPS for t in req.get(f"{g}_skills") or [])])))
    found = sorted(find(plan, req, matcher),
                   key=lambda m: (GROUPS.index(m.group), RANK[m.kind], not asked & set(frameworks_in(m.text))))
    first = next((m for m in found if m.kind == "cert"), None)
    picked = pick([m for m in found if m.kind != "cert" or m is first], most=most)
    work = [{b["id"]: b["text"] for b in e["bullets"]} for e in [*(plan.get("experience") or []), *(plan.get("projects") or [])]]
    used, out = {m.id for m in picked}, []
    for m in picked:
        near = [(-matcher.score(m.requirement, text, False), n, i, text) for w in work if m.id in w for n, (i, text) in enumerate(w.items())
                if i not in used and matcher.score(m.requirement, text, False) > 0]
        if near:
            _, _, i, text = min(near)
            used.add(i)
            m = replace(m, more=(i, text))
        out.append(m)
    return out


def for_subject(picked: list[Match]) -> str:
    """ "Security+ and Wazuh home lab": the certification first."""
    names = [m.short for m in sorted(picked, key=lambda m: m.kind != "cert") if not HELP_DESK.search(m.short)]
    return " and ".join(dict.fromkeys(names))


def job_id(posting: str) -> str:
    """The posting's own number, as "Job ID 12345", or ""."""
    for m in _JOB_ID.finditer(posting or ""):
        name = " ".join(m[1].split()).rstrip(".:#")
        number = m[2].rstrip(".-/")
        if len(number) > 1:
            word = "Requisition" if re.match(r"req", name, re.I) else "Job ID"
            return f"{word} {number}"
    return ""
