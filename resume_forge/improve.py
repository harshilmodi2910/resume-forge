"""The honest improvement loop (v2 plan, Section 6).

Runs after scoring, only when the truth check passed and Layer A is below its target. Layer C
fails are reported, never fixed here, and never start the loop. One round:

1. Collect the shown bullets' lost points that wording can honestly fix.
2. Code swaps a repeated or banned opener for an approved equal-strength synonym (VERB_SYNONYMS).
3. One AI call gets only the other affected bullets: master text, current text and the
   lost-point reasons. Never the JD. Weak openers (Supported, Assisted, ...) and duty openers
   (Responsible for, ...) are never sent: ownership is never upgraded, and a verb outside the
   approved synonym list is a V6 failure.
4. Each line must pass the truth check, raise Layer A and keep Layer B, or it is dropped.
5. The resume is rebuilt once. If the gate fails or a score falls, the round is undone.
6. Stop after max_rounds, when a round gains less than min_gain, or at the target.

The report lists every kept change (with "Consider updating your master with this wording"),
every dropped line, and what cannot be fixed: needs a fact from you, needs a skill you do not
have, and not worth fixing."""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field

from .progress import say
from .rules import BANNED_WORDS, WEAK_OWNERSHIP
from .selection import project_head
from .validators import find_whole, first_verb, result_cut, synonym_for

AI_RULES = {"banned", "passive", "person", "ing", "marks", "long", "lines"}   # reworded by the AI
CODE_RULES = {"repeat"}                       # swapped by code, like a banned word that opens a bullet
FACT_RULES = {"number", "thin", "filler", "opener", }  # + range
OWNERSHIP_VERBS = {w for w in WEAK_OWNERSHIP if " " not in w}
EPS = 1e-9


@dataclass
class Change:
    bid: str
    label: str
    old: str
    new: str
    fixed: list[str]
    gain: float
    by: str                 # AI or code


@dataclass
class Rejected:
    bid: str
    label: str
    text: str
    why: str


@dataclass
class Round:
    n: int
    before: float
    after: float | None = None
    kept: list[Change] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)
    undone: str = ""


@dataclass
class LoopResult:
    plan: dict
    triggered: bool
    target: float
    start_score: float | None           # None: too few bullets for a number, and the loop does not run
    end_score: float | None
    start_match: float | None = None
    end_match: float | None = None
    rounds: list[Round] = field(default_factory=list)
    stop_reason: str = ""
    layer_c_fails: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    small: list[str] = field(default_factory=list)
    ceiling: float | None = None

    def kept(self) -> list[Change]:
        return [c for r in self.rounds if not r.undone for c in r.kept]

    def why_not(self) -> str:
        return "too few bullets for a Layer A number" if self.start_score is None else \
            f"Layer A {self.start_score:g} is at or above the target {self.target:g}"

    def console_line(self) -> str:
        if not self.triggered:
            return f"Improvement loop: not run ({self.why_not()})"
        return (f"Improvement loop: Layer A {self.start_score:g} -> {self.end_score:g} in {len(self.rounds)} "
                f"round(s), {len(self.kept())} change(s) kept; {self.stop_reason}")

    def report_lines(self) -> list[str]:
        L = ["## Improvement loop", ""]
        if not self.triggered:
            L.append(f"- Loop not run: {self.why_not()}.")
        else:
            L.append(f"- Layer A: {self.start_score:g} -> {self.end_score:g} (target {self.target:g})")
            if self.start_match is not None:
                L.append(f"- Layer B: {self.start_match:g} -> {self.end_match:g} (never allowed to fall)")
            for r in self.rounds:
                line = f"- Round {r.n}: {r.before:g} -> {r.after if r.after is not None else r.before:g}; " \
                       f"kept {len(r.kept)}, not kept {len(r.rejected)}"
                L.append(line + (f"; undone: {r.undone}" if r.undone else ""))
            L.append(f"- Stopped: {self.stop_reason}")
        if self.layer_c_fails:
            L.append("- Layer C fails are only reported, never fixed by the loop: " + "; ".join(self.layer_c_fails))
        kept = self.kept()
        if kept:
            L += ["", "### Changes kept", ""]
            for c in kept:
                L.append(f"- {c.label} ({c.bid}), by {c.by}, +{c.gain:g} points; fixed: {'; '.join(c.fixed) or 'see scores'}")
                L.append(f"  - Was: {c.old}")
                L.append(f"  - Now: {c.new}")
                L.append(f"  - Consider updating your master with this wording: {c.new}")
        rejected = [x for r in self.rounds for x in r.rejected]
        if rejected:
            L += ["", "### Lines not kept", ""]
            L += [f"- {x.label} ({x.bid}): {x.why}" for x in rejected]
        L += ["", "### What the loop could not fix", "", "Needs a fact from you:"]
        L += [f"- {t}" for t in self.facts] or ["- nothing"]
        L += ["", "Needs a skill you do not have:"]
        L += [f"- {t}" for t in self.skills] or ["- nothing"]
        L += ["", "Not worth fixing (small deductions under their cap):"]
        L += [f"- {t}" for t in self.small] or ["- nothing"]
        if self.ceiling is not None:
            L += ["", f"Score ceiling: the best Layer B score your current master allows here is {self.ceiling:g}."]
        return L + [""]


# ------------------------------------------------------------------ scoring

class PlanScorer:
    """Scores a plan without rendering it (the last render's settings and pages are reused).
    The CLI overrides render() to rebuild and fit with Word; tests use it as it is."""

    def __init__(self, master: dict, cfg: dict, jd: str, requirements: dict | None = None, settings=None,
                 pages: int | None = None, page2_fill: float | None = None, max_pages: int = 2, match_fn=None):
        self.master, self.cfg, self.jd, self.requirements = master, cfg, jd, requirements
        self.settings, self.pages, self.page2_fill, self.max_pages = settings, pages, page2_fill, max_pages
        self.match_fn = match_fn

    def quality(self, plan: dict):
        from .scoring.quality import from_plan, score_quality
        return score_quality(from_plan(plan, self.settings, self.pages, self.page2_fill, self.max_pages),
                             self.cfg.get("scoring") or {})

    def match(self, plan: dict) -> float | None:
        return self.match_fn(plan) if self.match_fn else None

    def gate(self, plan: dict, check_problems=()):
        from .scoring.gate import truth_gate
        return truth_gate(plan, self.master, self.cfg, self.jd, self.requirements, check_problems)

    def render(self, plan: dict) -> tuple[dict, list[str]]:
        """Rebuild and fit; returns (the fitted plan, final-check problems)."""
        return plan, []


# ------------------------------------------------------------------ the loop

def _rows(plan: dict) -> dict[str, dict]:
    rows = {}
    for e in plan.get("experience") or []:
        rows.update({b["id"]: b for b in e["bullets"]})
    for p in plan.get("projects") or []:
        if p.get("selected", True):
            rows.update({b["id"]: b for b in p["bullets"]})
    return rows


def _labels(plan: dict) -> dict[str, str]:
    out = {}
    for e in plan.get("experience") or []:
        out.update({b["id"]: f"{e.get('title', e['id'])} bullet {n}" for n, b in enumerate(e["bullets"], 1)})
    for p in plan.get("projects") or []:
        if p.get("selected", True):
            out.update({b["id"]: f"{project_head(p.get('name', p['id']))} bullet {n}"
                        for n, b in enumerate(p["bullets"], 1)})
    return out


def _with_text(plan: dict, bid: str, text: str) -> dict:
    new = copy.deepcopy(plan)
    row = _rows(new)[bid]
    row["text"] = text
    row["bold"] = [t for t in row.get("bold") or [] if find_whole(t, text) >= 0]
    row["action"] = "improved"
    return new


def _swap_verb(text: str, verb: str, synonym: str) -> str:
    words = text.split(" ")
    n = len(verb.split())
    first = synonym[0].upper() + synonym[1:]
    return " ".join([first] + words[n:])


def _ownership_problem(row: dict, new: str) -> str:
    mv, nv = first_verb(row.get("master", row["text"])), first_verb(new)
    if mv in OWNERSHIP_VERBS and nv != mv:
        return f"ownership word '{mv.capitalize()}' would become '{nv.capitalize()}'; it is never upgraded"
    return ""


def improve(plan: dict, master: dict, scorer, ask, *, target: float = 85, max_rounds: int = 2,
            min_gain: float = 1.0, layer_c_fails=(), missing_terms=(), ceiling: float | None = None) -> LoopResult:
    """Run the loop. ask(payload) -> {bullet id: text}; payload is {"items": [...]}."""
    q = scorer.quality(plan)
    m = scorer.match(plan)
    res = LoopResult(plan, q.score is not None and q.score < target, float(target), q.score, q.score, m, m,
                     layer_c_fails=list(layer_c_fails), ceiling=ceiling)
    if not res.triggered:
        res.stop_reason = "too few bullets to score" if q.score is None else "at or above the target"
        res.facts, res.skills, res.small = gap_groups(plan, q, missing_terms)
        return res

    for n in range(1, max_rounds + 1):
        start_plan, start_q, start_m = plan, q.score, m
        rnd = Round(n, start_q)
        res.rounds.append(rnd)
        labels = _labels(plan)
        losses: dict[str, list] = {}
        for x in q.losses:
            losses.setdefault(x.where, []).append(x)
        rows = _rows(plan)
        cur_q, cur_m, now = start_q, start_m, q

        def judge(bid, text):
            """(why the line can't be used or "", the plan with it, its scores)."""
            row = _rows(plan)[bid]
            old, cq, cm = row["text"], None, None
            why = _ownership_problem(row, text)
            cut = result_cut(text, old)
            if cut and not why:
                why = "it cuts the result at the end of the line: " + ", ".join(cut)
            cand = None if why else _with_text(plan, bid, text)
            if cand is not None:
                g = scorer.gate(cand)
                if not g.passed:
                    mine = [f for f in g.failures if bid in f] or g.failures
                    why = "truth check failed: " + "; ".join(mine)
            if not why:
                cq = scorer.quality(cand)
                cm = scorer.match(cand)
                if cq.score <= cur_q + EPS:
                    why = f"no Layer A gain ({cur_q:g} -> {cq.score:g})"
                elif cur_m is not None and cm is not None and cm < cur_m - EPS:
                    why = f"Layer B would drop ({cur_m:g} -> {cm:g})"
            return why, cand, cq, cm

        def trial(bid, text, by):
            nonlocal plan, cur_q, cur_m, now
            old = _rows(plan)[bid]["text"]
            why, cand, cq, cm = judge(bid, text)
            if why:
                rnd.rejected.append(Rejected(bid, labels.get(bid, bid), text, why))
                return
            before = {x.reason for x in now.losses if x.where == bid}
            after = {x.reason for x in cq.losses if x.where == bid}
            rnd.kept.append(Change(bid, labels.get(bid, bid), old, text, sorted(before - after),
                                   round(cq.score - cur_q, 2), by))
            plan, cur_q, cur_m, now = cand, cq.score, cm, cq

        # Code: repeated and banned openers, swapped for an approved equal-strength synonym
        for bid, xs in losses.items():
            if bid not in rows:
                continue
            text = _rows(plan)[bid]["text"]
            verb = first_verb(text)
            banned = verb in BANNED_WORDS
            if banned or any(x.rule in CODE_RULES for x in xs):
                # a banned opener may go to a word one other bullet starts with; three is a repeat
                verbs = [first_verb(r["text"]) for r in _rows(plan).values()]
                in_use = {v for v in verbs if verbs.count(v) >= (2 if banned else 1)}
                syn = synonym_for(verb, in_use)
                if syn:
                    trial(bid, _swap_verb(text, verb, syn), "code")

        # AI: only the affected bullets, with the problems still left on them; never the JD
        losses = {}
        for x in now.losses:
            losses.setdefault(x.where, []).append(x)
        items = [{"id": bid, "master": rows[bid].get("master", rows[bid]["text"]),
                  "current": _rows(plan)[bid]["text"],
                  "problems": [x.reason for x in xs if x.rule in AI_RULES]}
                 for bid, xs in losses.items() if bid in rows and any(x.rule in AI_RULES for x in xs)]
        if items:
            if hasattr(ask, "judge"):           # an agent tries its lines here before it answers
                ask.judge = lambda bid, text: judge(bid, text)[0]
            answers = ask({"items": items}) or {}
            for it in items:
                text = answers.get(it["id"])
                if isinstance(text, str) and text.strip() and text.strip() != it["current"]:
                    trial(it["id"], text.strip(), "AI")

        if not rnd.kept:
            rnd.after = start_q
            res.stop_reason = f"round {n} kept no change"
            break
        rendered, problems = scorer.render(plan)
        g = scorer.gate(rendered, problems)
        rq, rm = scorer.quality(rendered), scorer.match(rendered)
        undo = ("the rebuilt resume failed the truth check: " + "; ".join(g.failures) if not g.passed
                else f"Layer A fell to {rq.score:g} after rebuilding" if rq.score < start_q - EPS
                else f"Layer B fell to {rm:g} after rebuilding" if start_m is not None and rm is not None
                and rm < start_m - EPS else "")
        if undo:
            rnd.undone, rnd.after = undo, start_q
            plan, q, m = start_plan, scorer.quality(start_plan), start_m
            scorer.render(start_plan)       # put the files back the way they were
            res.stop_reason = f"round {n} undone"
            break
        plan, q, m = rendered, rq, rm
        rnd.after = q.score
        gain = q.score - start_q
        if q.score >= target:
            res.stop_reason = f"reached the target {target:g}"
            break
        if gain < min_gain:
            res.stop_reason = f"round {n} gained {gain:.2f} points, less than {min_gain:g}"
            break
    else:
        res.stop_reason = f"after {max_rounds} rounds"

    res.plan, res.end_score, res.end_match = plan, q.score, m
    res.facts, res.skills, res.small = gap_groups(plan, q, missing_terms)
    return res


# ------------------------------------------------------------------ the honest report

def rewordable(plan: dict, q) -> list:
    """The lost points a round of the loop may take on: wording problems on the shown bullets."""
    rows = _rows(plan)
    return [x for x in q.losses if x.where in rows and x.rule in AI_RULES | CODE_RULES]


def describe(plan: dict, losses) -> list[str]:
    labels = _labels(plan)
    return [f"{labels.get(x.where, x.where)}: {x.reason}." for x in losses]


def gap_groups(plan: dict, q, missing_terms, skip=()) -> tuple[list[str], list[str], list[str]]:
    """What wording cannot fix: needs a fact from you, needs a skill you do not have, and not
    worth fixing. skip: lost points the loop is about to take on (rewordable)."""
    facts: list[str] = []
    small: list[str] = []
    labels, rows = _labels(plan), _rows(plan)
    for x in q.losses:
        if x in skip:
            continue
        label = labels.get(x.where, x.where)
        text = rows[x.where]["text"] if x.where in rows else ""
        if x.rule == "number":
            facts.append(f"{label} has no number or result. That can stay. Only if you know a true one, add it to your master.")
        elif x.rule == "thin":
            facts.append(f"{label} is short ({x.reason}). If you have more real detail, add it to your master.")
        elif x.rule in ("filler", "opener"):
            m = re.search(r"'([^']+)'", x.reason)
            opening = text[:len(m.group(1))] if m and text.lower().startswith(m.group(1).lower()) else \
                (m.group(1) if m else text.split(" ")[0])
            facts.append(f"{label} starts with '{opening}', and no approved equal-strength verb replaces it. "
                             f"Rewrite it in your master with the verb that honestly says what you did.")
        elif x.category == "range":      # rule is the signal (teamwork, scope, ...)
            facts.append(f"{x.reason[0].upper()}{x.reason[1:]}. If you have a real example, add it to your master.")
        elif x.rule in FACT_RULES:
            facts.append(f"{label}: {x.reason}. Fix it in your master.")
        elif x.rule == "weak":
            verb = first_verb(text).capitalize() if text else ""
            small.append(f"{label} starts with '{verb}': kept at your ownership level, never upgraded "
                             f"(-{x.points:g}).")
        else:
            small.append(f"{label}: {x.reason} (-{x.points:g}).")
    skills = [f"{t}: no evidence in your master. Learn it or skip this job." for t in missing_terms]
    return facts, skills, small


# ------------------------------------------------------------------ the AI call

_IMPROVER_STEPS = """
- `check_bullets` tries your lines on the resume and says why one can't be used. Try all of them in one call, change the ones that
  fail, and try again. A line that can't pass goes back as its `current` text.
"""


def make_ask(cfg: dict, logs_dir: str, stamp: str, master: dict, notes: list[str] | None = None):
    """ask(payload) for the improve step: its own providers (default: the tailoring ones),
    cached like every other step. A failed call fixes nothing and is noted."""
    from . import agents, rules
    from .llm import Chat, LLMError, parse_json
    from .privacy import check_request, scan_text, sensitive_terms
    chat = Chat(None, cfg, logs_dir, stamp, role="improve")

    def ask(payload: dict) -> dict[str, str]:
        check_request(rules.IMPROVE_PROMPT, payload, master)
        say(f"  Asking the improve provider to fix {len(payload['items'])} bullet(s)...")
        try:
            content = chat.send([{"role": "system", "content": rules.IMPROVE_PROMPT},
                                 {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)}],
                                schema=rules.IMPROVE_SCHEMA, name="bullet_improvements",
                                box=tools(payload["items"]) if agents.on(cfg, "improve") and ask.judge else None)
            data = parse_json(content)
        except (LLMError, ValueError) as e:
            if notes is not None:
                notes.append(f"Improvement loop: the AI call failed ({e}); nothing was changed in that round.")
            return {}
        return {str(b.get("id")): str(b.get("text", "")) for b in data.get("bullets") or [] if isinstance(b, dict)}

    def tools(items: list[dict]) -> agents.Toolbox:
        now, terms = {i["id"]: i["current"] for i in items}, sensitive_terms(master)

        def look(rows) -> dict[str, str]:
            out = {}
            for b in rows:
                bid, text = str(b["id"]), str(b["text"]).strip()
                out[bid] = "not one of the items" if bid not in now else "" if text == now[bid] else ask.judge(bid, text)
            return out

        def problems(answer):
            found = look(answer["bullets"])
            return [f"{i}: {why}" for i, why in found.items() if why] + [f"{i}: missing" for i in now if i not in found]
        return agents.Toolbox(
            [agents.Tool("check_bullets", "Tries new lines on the resume: 'ok', or why a line can't be used. A line has to pass the truth "
                         "checks and raise the score.", rules.IMPROVE_SCHEMA, lambda args: {i: why or "ok" for i, why in look(args["bullets"]).items()})],
            rules.IMPROVE_SCHEMA, problems, lambda text: bool(scan_text(text, terms, "agent")), _IMPROVER_STEPS, agents.max_turns(cfg))

    ask.chat, ask.judge = chat, None
    return ask
