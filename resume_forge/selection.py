"""Content selection rules (format_and_selection_rules.md, Part B)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LABEL_WORDS = re.compile(r"\b(academic|graduate|undergraduate|team project|course|capstone|personal|home lab|"
                         r"homelab|lab project|thesis|class|hackathon|volunteer|freelance|project)\b", re.I)


def project_head(name: str) -> str:
    """The project's name without its tech stack or label (text before the first ' | ')."""
    return name.split(" | ")[0].strip()


def approved_names(project: dict, display_names: dict | None = None) -> list[str]:
    """Every way this project's name may be written: in full, the short name in your settings (project_display_names, the only
    list of them), and the part before the colon, which is what a tailored resume falls back to."""
    full, head, short = project["name"], project_head(project["name"]), display_names or {}
    return [n for n in dict.fromkeys((full, head, short.get(head), short.get(full), head.split(":", 1)[0].strip())) if n]


def name_parts(project: dict) -> tuple[str, list[str], list[str]]:
    """Split a project title into (name, tech-stack segments, label segments)."""
    segs = [s.strip() for s in project["name"].split(" | ")]
    head, tech, labels = segs[0], [], []
    for s in segs[1:]:
        (labels if LABEL_WORDS.search(s) else tech).append(s)
    if project.get("context"):
        labels.append(project["context"])
    return head, tech, labels


def _match(name: str, wanted: str) -> bool:
    w = wanted.strip().lower()
    head = project_head(name).lower()
    return head == w or name.lower().startswith(w)


MIN_PROJECTS = 5          # spec 12.1 step 10: keep at least 5 projects, required ones included
MIN_SKILL_CATEGORIES = 6  # spec 12.1 step 7
MAX_SKILL_LINES = 9       # skills.max_lines


@dataclass
class Selection:
    exp_counts: dict[str, int]
    required: list[str]               # project ids
    preferred: list[str]              # project ids
    total_projects: int
    min_projects: int
    max_project_bullets: int
    always_keep: list[str]            # skill category ids
    max_categories: int
    min_ratio: float
    min_categories: int = MIN_SKILL_CATEGORIES
    max_skill_lines: int = MAX_SKILL_LINES   # printed lines of the whole Skills block (0: no cap)
    rank_last: list[str] = field(default_factory=list)   # project ids shown only after every other project
    display_names: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def for_ai(self) -> dict:
        """The selection limits sent to the AI (ids and numbers only)."""
        return {
            "projects_total": self.total_projects,
            "max_project_bullets": self.max_project_bullets,
            "max_skill_categories": self.max_categories,
            "always_keep_skill_ids": self.always_keep,
            "min_items_kept_ratio": self.min_ratio,
        }


def make_selection(master: dict, cfg: dict) -> Selection:
    warnings = []
    exp_cfg = cfg.get("experience_bullets") or {}
    counts = {}
    for job in master.get("experience", []):
        n = len(job["bullets"])
        want = exp_cfg.get(job["id"])
        if want is None:
            counts[job["id"]] = n
            continue
        want = int(want)
        if want > n:
            warnings.append(f"{job['id']} should show {want} bullets but the master has only {n}; all {n} are used.")
            want = n
        counts[job["id"]] = want

    pcfg = cfg.get("projects") or {}
    projects = master.get("projects", [])

    def ids_for(names, kind):
        out = []
        for wanted in names or []:
            hit = [p["id"] for p in projects if _match(p["name"], wanted)]
            if hit:
                out.append(hit[0])
            else:
                warnings.append(f"{kind} project {wanted!r} is not in the master resume.")
        return out

    required = ids_for(pcfg.get("required"), "Required")
    preferred = [i for i in ids_for(pcfg.get("preferred"), "Preferred") if i not in required]
    rank_last = [i for i in ids_for(pcfg.get("rank_last"), "Rank-last") if i not in required + preferred]
    total = min(int(pcfg.get("total", 6)), len(projects))
    min_total = max(min(int(pcfg.get("min_total", MIN_PROJECTS)), total), len(required))

    scfg = cfg.get("skills") or {}
    labels = {s["label"].strip().lower(): s["id"] for s in master.get("skills", [])}
    always = []
    for name in scfg.get("always_keep_categories") or []:
        sid = labels.get(name.strip().lower())
        if sid is None:
            warnings.append(f"Always-keep skill category {name!r} is not in the master resume.")
        elif sid not in always:
            always.append(sid)
    max_cat = int(scfg.get("max_categories", 8))
    if len(always) > max_cat:
        warnings.append("More always-keep skill categories than max_categories; all of them are kept.")
    return Selection(exp_counts=counts, required=required, preferred=preferred,
                     total_projects=total, min_projects=min_total,
                     max_project_bullets=int(pcfg.get("max_bullets", 2)),
                     always_keep=always, max_categories=max_cat,
                     min_ratio=float(scfg.get("min_items_kept_ratio", 0.7)),
                     max_skill_lines=int(scfg.get("max_lines", MAX_SKILL_LINES) or 0),
                     rank_last=rank_last,
                     display_names=dict(cfg.get("project_display_names") or {}),
                     labels=dict(cfg.get("project_labels") or {}),
                     warnings=warnings)
