"""profile.yaml: your own answers for the hard requirement checks of Layer B, and for the sentence on where
you can work that code adds to a cover letter (logistics.py).

The file is git-ignored and read by code only: it is never sent to an AI provider and never
copied into a prompt. A blank answer, or a missing file, makes that check show "check".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Profile:
    work_countries: list[str] = field(default_factory=list)   # where you may work without sponsorship
    needs_sponsorship: bool | None = None
    citizenship: list[str] = field(default_factory=list)
    clearance: str | None = None                               # the clearance you hold now, or "none"
    work_setup: list[str] = field(default_factory=list)        # onsite, hybrid, remote
    locations: list[str] = field(default_factory=list)         # cities, states or areas you can work in
    willing_to_relocate: bool | None = None
    relocate_within: list[str] = field(default_factory=list)   # countries; empty means any
    experience_share: dict = field(default_factory=dict)       # role id -> share of its months counted


def _list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v.strip()] if v.strip() else []
    return [str(x).strip() for x in v if x is not None and str(x).strip()]


def _bool(v) -> bool | None:
    return v if isinstance(v, bool) else None


def load_profile(path: str | Path) -> Profile:
    path = Path(path)
    if not path.exists():
        return Profile()
    return read_profile(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def read_profile(data: dict) -> Profile:
    clearance = data.get("clearance")
    share = data.get("experience_share") or {}
    return Profile(
        work_countries=_list(data.get("work_countries")),
        needs_sponsorship=_bool(data.get("needs_sponsorship")),
        citizenship=_list(data.get("citizenship")),
        clearance=str(clearance).strip() if clearance not in (None, "") else None,
        work_setup=[s.lower() for s in _list(data.get("work_setup"))],
        locations=_list(data.get("locations")),
        willing_to_relocate=_bool(data.get("willing_to_relocate")),
        relocate_within=_list(data.get("relocate_within")),
        experience_share={str(k): float(v) for k, v in share.items() if isinstance(v, (int, float))},
    )
