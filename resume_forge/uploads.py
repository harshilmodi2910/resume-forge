"""A finished resume you upload as the source of a message: which of its lines are in the master.

Every line is compared with the master. A bullet can be proof only if it is a master bullet, or passes all the
bullet truth checks against its closest one. Titles, skills and other lines made only of master text are known,
but prove nothing. All other lines are listed, and never used. The file itself is not kept."""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from pathlib import Path

from . import master as masters
from .convert import _all_values, _covered, skill_atoms
from .extract import ExtractError, extract
from .privacy import has_key
from .scoring.common import standard_heading
from .validators import EditPolicy, TruthRules, check_bullet, similarity


@dataclass
class Upload:
    name: str
    plan: dict                      # the master with only the bullets this file has, in its words
    used: list[str]                 # lines that can be proof
    known: list[str]                # other lines that are on the master
    missing: list[str]              # not in the master: never used


def _flat(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').split())


def read(name: str, data: bytes, master: dict, cfg: dict) -> Upload:
    """master.Problem says why a file can't be used."""
    name = Path(name).name
    masters.check_file(name, data)
    try:
        lines = [_flat(x.text) for x in extract(name, data)]
    except ExtractError as e:
        raise masters.Problem(str(e)) from None
    except Exception:       # noqa: BLE001 (the readers raise many kinds for a damaged file)
        raise masters.Problem("This file could not be read. Is it damaged or locked with a password?") from None
    if has_key([name, lines]):
        raise masters.Problem("This file has text that looks like a key, so it was not used. Take it out and try again.")
    return compare(name, lines, master, cfg)


def compare(name: str, lines: list[str], master: dict, cfg: dict) -> Upload:
    truth, policy, tools = TruthRules.from_cfg(cfg), EditPolicy.from_cfg(cfg), list(master.get("tools") or [])
    bullets = {b["id"]: _flat(b["text"]) for kind in ("experience", "projects") for e in master.get(kind) or [] for b in e["bullets"]}
    values = [_flat(v) for v in _all_values({k: v for k, v in master.items() if k not in ("tools", "layout")})]
    values += [_flat(x) for v in values for x in re.split(r"\s\|\s|\t", v)] + [a for v in values for a in skill_atoms(v)]
    values = [v for v in dict.fromkeys(values) if v]
    found: dict[str, str] = {}
    out = Upload(name, {}, [], [], [])
    for line in lines:
        bid = next((i for i, text in bullets.items() if text == line), None)
        if bid is None and bullets and len(line.split()) > 4:
            near = max(bullets, key=lambda i: similarity(bullets[i], line))
            if not check_bullet(line, bullets[near], tools=tools, policy=policy, truth=truth):
                bid = near
        if bid is not None:
            found.setdefault(bid, line)
            out.used.append(line)
        elif _covered(line, values):
            out.known.append(line)
        elif not (standard_heading(line) and len(line.split()) <= 4):
            out.missing.append(line)
    plan = copy.deepcopy({k: master.get(k) or [] for k in ("header", "header_links", "experience", "projects", "education", "certifications")})
    for kind in ("experience", "projects"):
        for e in plan[kind]:
            e["bullets"] = [{**b, "text": found[b["id"]]} for b in e["bullets"] if b["id"] in found]
    plan["projects"] = [{**p, "selected": True} for p in plan["projects"] if p["bullets"]]
    out.plan = plan
    return out
