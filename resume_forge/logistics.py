"""The one sentence of a cover letter about where you can work, from profile.yaml (docs/cover_letter_rules.md).

Code writes it and adds it after the AI has answered: your profile is never sent."""
from __future__ import annotations

import re

from .scoring.areas import _MARYLAND, _NOVA
from .scoring.countries import country_name
from .scoring.match import US_NAMES, _place_key, _place_match, _places_in, scan_hard_requirements
from .scoring.profile import Profile, load_profile

_COVERS = re.compile(r"\b(?:relocat\w*|commut\w*|on[\s-]?site|in[\s-]person|remote(?:ly)?|hybrid|locat(?:ed|ion)|local|based (?:in|near)|"
                     r"(?:live|living|reside|move|moving) (?:in|near|to|close)|northern virginia|nova|dmv)\b", re.I)
_TOWN = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in sorted((_NOVA + "|" + _MARYLAND).replace("\n", "|").split("|"), key=len, reverse=True))
                   + r")\b", re.I)


def covers_location(text: str, places: list[str] = ()) -> bool:
    """Does what you typed already say where you can work?"""
    towns = [c for c in (_place_key(p)[0] for p in places) if c]
    return bool(_COVERS.search(text) or _TOWN.search(text) or _places_in(text)
                or any(re.search(rf"\b{re.escape(t)}\b", text, re.I) for t in towns))


def for_letter(run: dict, cfg: dict, typed: str) -> tuple[str, str] | None:
    return logistics(run.get("jd_raw") or "", run.get("requirements"), load_profile(cfg.get("profile_file") or "profile.yaml"), typed)


def logistics(posting: str, requirements: dict | None, profile: Profile, typed: str = "") -> tuple[str, str] | None:
    """(the sentence, the answers it comes from), or None when the posting's place makes none useful or is not clear."""
    h = scan_hard_requirements(posting, requirements)
    if h.work_setup == "remote" or not h.places or covers_location(typed, [p for p, _ in h.places]):
        return None
    if not h.pick_one and len(h.places) > 1:                    # it names places, but not which one is the job's
        return None
    if profile.work_setup and not {"any", "onsite", "hybrid"} & set(profile.work_setup):
        return None
    clear = [(p, c) for p, c in h.places if c and _place_key(p)[0] and p.lower() not in US_NAMES and not country_name(p)]
    for place, _ in clear:
        mine = [x for x in profile.locations if _place_match(place, x)]
        if mine:
            return f"I can work on site in {place}.", "Places you can work in: " + ", ".join(mine)
    allowed = [country_name(c) or c for c in profile.relocate_within]
    if profile.willing_to_relocate is True:
        for place, country in clear:
            if not allowed or country in allowed:
                return (f"I am open to relocating to {place} for this role.",
                        "Would you relocate for a job: yes" + (f", within {' or '.join(allowed)}" if allowed else ""))
    return None
