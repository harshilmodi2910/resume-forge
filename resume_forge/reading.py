"""Readings of a job posting: which saved one belongs to it, and what changed between two of them.

An AI model does not list the same requirements every time, and the job match counts them. So one
reading of a posting is kept and used again, whatever the providers, models or prompt are now,
until you ask for a new one."""
from __future__ import annotations

import hashlib
from pathlib import Path

GROUPS = (("required_skills", "required"), ("preferred_skills", "preferred"))
VALUES = (("role_title", "Job title"), ("years_required", "Years of experience"), ("degree", "Degree"), ("clearance", "Clearance"),
          ("citizenship_required", "Citizenship"), ("work_setup", "Work setup"))


def same_text(text: str) -> str:
    return " ".join(text.split())


def saved_name(posting: str) -> str:
    """The name of the saved reading. Line breaks and extra spaces do not make another posting."""
    return "posting_" + hashlib.sha256(same_text(posting).encode("utf-8")).hexdigest()


def changes(old: dict | None, new: dict | None) -> list[str]:
    """What the requirement list has now that it did not have, and the other way round."""
    if not old or not new:
        return []
    def listed(req):
        return {t.casefold(): (t, name) for key, name in GROUPS for t in req.get(key) or []}
    was, now, out = listed(old), listed(new), []
    for key, name in GROUPS:
        came = [t for k, (t, g) in now.items() if g == name and k not in was]
        gone = [t for k, (t, g) in was.items() if g == name and k not in now]
        moved = [t for k, (t, g) in now.items() if g == name and k in was and was[k][1] != name]
        out += [f"{label}: {', '.join(terms)}" for label, terms in (
            (f"New as {name}", came), (f"No longer listed as {name}", gone), (f"Now {name}, was {'preferred' if name == 'required' else 'required'}", moved)) if terms]
    def said(v):
        return "yes" if v is True else "not stated" if v in (None, "", False) else str(v)
    out += [f"{label}: {said(new.get(k))}, was {said(old.get(k))}" for k, label in VALUES if said(old.get(k)) != said(new.get(k))]
    return out


def how(log: list[dict] | None) -> dict:
    """Who read the posting for a run, from its list of AI calls."""
    calls = [c for c in log or [] if c.get("step") == "extraction" and c.get("provider")]
    if not calls:
        return {}
    c = calls[-1]
    return {"by": f"{c['provider']} ({c['model']})", "reused": bool(c.get("cached")), "saved": str(c.get("saved") or "")[:10]}


def compare(old_run: dict | None, requirements: dict, log: list[dict]) -> dict:
    """For the pages: who read the posting now, and what differs from an earlier run of it."""
    return {**how(log), "run": old_run["id"] if old_run else None,
            "counts": [[len((r or {}).get(k) or []) for k, _ in GROUPS] for r in ((old_run or {}).get("requirements"), requirements)],
            "changes": changes((old_run or {}).get("requirements"), requirements)}


def since_last(history_file, posting: str, requirements: dict, log: list[dict], parent: int | None = None) -> dict:
    """compare() with the run this one comes from, or else with the newest run of the same posting."""
    old = None
    if Path(history_file).exists():
        from .history import History
        h = History(history_file)
        try:
            rid = parent if parent and h.exists(parent) else h.last_run_of(posting)
            old = h.run(rid) if rid else None
        finally:
            h.close()
    return compare(old, requirements, log)
