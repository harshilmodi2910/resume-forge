"""What in the master proves each skill, for the Skills page. Code only, no AI calls.

The same matching and weights as the job match score: a job, a project, a lab, a certification,
coursework, a project's name alone, or the skills line only. Only the whole
name of a skill or a listed name for it (match_names.py) is proof, never one shared word."""
from __future__ import annotations

from dataclasses import dataclass, field

from .convert import skill_atoms
from .jdmatch import JDMatcher
from .scoring.match import evidence_from_master, term_evidence

TITLE = "Project title"
KINDS = {"job": "Job", "project": "Project", "lab": "Lab", "cert": "Certification", "coursework": "Coursework",
         "title": "Project name only", "skills": "Skills line only"}


@dataclass
class Proof:
    kind: str
    text: str
    where: str              # the job, project or section it stands in
    worth: float
    via: str = ""           # the synonym or field name it matched by


@dataclass
class Skill:
    name: str
    category: str           # the category's id
    proofs: list[Proof] = field(default_factory=list)       # the best one first

    @property
    def best(self) -> Proof | None:
        return self.proofs[0] if self.proofs else None

    @property
    def kind(self) -> str:
        return self.best.kind if self.best else "skills"


def texts(master: dict) -> list[tuple[str, str, str]]:
    """(kind, text, where) for every text that can prove a skill, in the order the score reads them."""
    out = []

    def take(part: dict, where: str = "", title: str = "") -> None:
        out.extend((kind, text, TITLE if text == title else where) for kind, text, _ in evidence_from_master(part))
    for e in master.get("experience", []):
        take({"experience": [e]}, ", ".join(x for x in (e.get("title"), e.get("company")) if x))
    for p in master.get("projects", []):
        name = p.get("name") or ""
        take({"projects": [p]}, name.split(" | ")[0], f"{name} {p.get('context') or ''}".strip())
    take({"certifications": master.get("certifications", [])}, "Certifications")
    take({"education": master.get("education", [])}, "Education")
    for s in master.get("other_sections", []):
        take({"other_sections": [s]}, s.get("heading", ""))
    return out


def in_order(proofs: list[Proof], bullets: set[str]) -> list[Proof]:
    """Strongest first, but a project's title (a list of tools) comes after the bullets that describe the work."""
    proofs = sorted(proofs, key=lambda p: -p.worth)
    titles, rest = [p for p in proofs if p.where == TITLE], [p for p in proofs if p.where != TITLE]
    last = max((n for n, p in enumerate(rest, 1) if p.text in bullets), default=0)
    return rest[:last] + titles + rest[last:] if last else proofs


def skills(master: dict, cfg: dict) -> list[Skill]:
    """Every skill in the master's order, with all that proves it."""
    matcher = JDMatcher.from_cfg(cfg)
    weights = (cfg.get("match") or {}).get("proof")
    found, out = texts(master), []
    bullets = {b["text"] for e in [*master.get("experience", []), *master.get("projects", [])] for b in e.get("bullets", [])}
    for s in master.get("skills", []):
        for item in s["items"]:
            names, proofs = skill_atoms(item), []
            for kind, text, where in found:
                best = max((term_evidence(n, [(kind, text, False)], matcher, weights) for n in names), key=lambda r: r.earned)
                if best.earned > 0:
                    proofs.append(Proof(kind, text, where, best.earned, best.via))
            out.append(Skill(item, s["id"], in_order(proofs, bullets)))
    return out


def pick(rows: list[Skill], name: str = "", kind: str = "", category: str = "") -> list[Skill]:
    """The skills whose name has the words typed, with this strongest evidence, in this category."""
    words = name.lower().split()
    return [r for r in rows if all(w in r.name.lower() for w in words) and kind in ("", r.kind) and category in ("", r.category)]
