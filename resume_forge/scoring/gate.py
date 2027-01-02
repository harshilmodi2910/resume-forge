"""5.1 Truth check: re-checks the final shown text, not the AI's answers. Pass or fail.

Every shown bullet whose text differs from its master bullet is checked again with
check_bullet (V3 to V12, V18, V19). Bold terms are checked against the allowed names (V16),
starting verbs against the repeat rule (V17). Final-check problems from verify.py (which
include the V15 pairing rule) and critic flags still showing AI text also fail the gate.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from ..validators import EditPolicy, TruthRules, check_bold, check_bullet, first_verb


@dataclass
class GateResult:
    passed: bool
    failures: list[str] = field(default_factory=list)
    bullets: int = 0
    edited: int = 0
    fallbacks: int = 0

    def summary(self) -> str:
        if self.passed:
            return (f"Truth check: passed ({self.bullets} bullets, {self.edited} AI edits, "
                    f"{self.fallbacks} fallbacks to master text)")
        return f"Truth check: failed ({len(self.failures)} problem{'s' if len(self.failures) != 1 else ''})"

    def to_dict(self) -> dict:
        return {"passed": self.passed, "summary": self.summary(), "failures": list(self.failures),
                "bullets": self.bullets, "ai_edits": self.edited, "fallbacks": self.fallbacks}


def _shown(plan: dict) -> list[dict]:
    out = [b for e in plan.get("experience", []) for b in e["bullets"]]
    out += [b for p in plan.get("projects", []) if p.get("selected", True) for b in p["bullets"]]
    return out


def _tag(bid: str, problems: list[str]) -> list[str]:
    out = []
    for pr in problems:
        code, _, msg = pr.partition(": ")
        out.append(f"{code} {bid}: {msg}")
    return out


def _flag_id(flag) -> str:
    if isinstance(flag, dict):
        return str(flag.get("id", ""))
    return str(flag).split(":", 1)[0].strip()


def truth_gate(plan: dict, master: dict, cfg: dict, jd: str = "", requirements: dict | None = None,
               check_problems=(), critic_flags=()) -> GateResult:
    truth = TruthRules.from_cfg(cfg)
    policy = EditPolicy.from_cfg(cfg)
    src = {b["id"]: b["text"] for e in master.get("experience", []) + master.get("projects", [])
           for b in e["bullets"]}
    tools = list(master.get("tools") or [])
    names = None
    if requirements is not None:
        from ..jdmatch import BoldNames
        names = BoldNames.from_master(master, requirements, truth)

    failures: list[str] = []
    shown = _shown(plan)
    edited = fallbacks = 0
    by_id = {}
    for b in shown:
        bid, text = b["id"], b["text"].strip()
        by_id[bid] = b
        if bid not in src:
            failures.append(f"V9 {bid}: bullet is not in the master")
            continue
        merged = [m for m in b.get("merged_from") or [] if m in src]
        if b.get("action") == "fallback":
            fallbacks += 1
        if text != src[bid] or merged:
            edited += 1
            failures += _tag(bid, check_bullet(text, src[bid], merged=[src[m] for m in merged], tools=tools,
                                               jd=jd, policy=policy, truth=truth))
        if b.get("bold") and names is not None:
            failures += _tag(bid, check_bold(list(b["bold"]), text, jd, names))

    counts = Counter(first_verb(b["text"]).lower() for b in shown)
    for verb, n in counts.items():
        if verb and n > 2:
            failures.append(f"V17: '{verb}' starts {n} shown bullets (max 2)")

    for f in critic_flags or ():
        bid = _flag_id(f)
        if bid == "summary" and plan.get("summary") and " ".join(plan["summary"]) != " ".join(
                s["text"] for s in master.get("summary", [])):
            failures.append(f"critic flag not resolved, the summary still shows AI text: "
                            f"{f if isinstance(f, str) else f.get('problem', '')}")
        b = by_id.get(bid)
        if b is not None and bid in src and b["text"].strip() != src[bid]:
            failures.append(f"critic flag not resolved, {bid} still shows AI text: {f if isinstance(f, str) else f.get('problem', '')}")

    failures += [f"final check: {p}" for p in check_problems or ()]
    return GateResult(not failures, failures, len(shown), edited, fallbacks)
