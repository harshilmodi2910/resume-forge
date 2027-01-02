"""Just want file: score a pasted resume the way a normal run is scored. It uses the same three layers (scoring.alone.score_built, which a run uses too)
and the same saved readings of postings. The pasted text is never changed and never sent: only the posting is read by an AI."""
from __future__ import annotations

import copy
import re
from pathlib import Path

from .added_skills import join
from .build import Settings
from .convert import skill_atoms
from .pasted_resume import Pasted, make_plan, master_project, master_text, missing_in
from .validators import TruthRules


def _hide(terms: list[str], text: str, truth: TruthRules) -> str:
    """The text without these skills under any of their names."""
    for name in dict.fromkeys(n for t in terms for n in truth.names_for(t)):
        text = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", " ", text, flags=0 if truth.exact_case(name) else re.I)
    return text


def plan_to_score(pasted: Pasted, master: dict, cfg: dict) -> dict:
    """The plan as the job match sees it. A skill the master does not have counts as the skills line and nothing more, also when a
    pasted bullet names it, so it is taken out of this copy of the bullets. The files are made from the plan as pasted."""
    truth, have = TruthRules.from_cfg(cfg), master_text(master)
    plan, added = copy.deepcopy(make_plan(pasted, master)), []
    for s in plan["skills"]:
        items = []
        for item in s["items"]:
            missing = missing_in(item, have, truth)
            items += [a for a in skill_atoms(item)[1:] if a not in missing] if missing else [item]
            added += [{"term": t, "group": "", "sid": s["id"], "label": s["label"]} for t in missing if t not in {x["term"] for x in added}]
        s["items"] = items
    plan["skills"] = [s for s in plan["skills"] if s["items"]]
    gone = [x["term"] for x in added]
    for e in plan["experience"] + plan["projects"]:
        for key in ("name", "context"):
            if key in e:
                e[key] = _hide(gone, e[key], truth)
        for b in e["bullets"]:
            b["text"] = _hide(gone, b["text"], truth)
    for p, mine in zip(plan["projects"], pasted.projects):
        p["kind"] = (master_project(mine["name"], master, cfg) or {}).get("kind", "")      # course work counts as course work
    return join(plan, added)


def plan_as_shown(pasted: Pasted, master: dict) -> dict:
    """The plan of the files, with a name for each bullet so the lost points can say where they are."""
    plan = copy.deepcopy(make_plan(pasted, master))
    for e in plan["experience"] + plan["projects"]:
        for n, b in enumerate(e["bullets"], 1):
            b["id"] = f"{e['id']}_b{n}"
    return plan


def score(pasted: Pasted, master: dict, cfg: dict, job, *, files: dict[str, Path], look: dict, pages: int, to_look_at: int) -> dict:
    """The scores as a run keeps them. job: the posting as read. look: the sizes and spaces the files were made with."""
    from .scoring import alone
    quality, ats, match = alone.score_with_profile(
        plan_as_shown(pasted, master), Settings(**look), files["docx"], files["pdf"], pages, master, cfg, job,
        plan_to_match=plan_to_score(pasted, master, cfg), proven=not to_look_at)
    return {"truth_gate": {"passed": not to_look_at, "look": to_look_at}, "layer_a": quality.to_dict(), "layer_b": match.to_dict() if match else None,
            "layer_c": ats.to_dict()}
