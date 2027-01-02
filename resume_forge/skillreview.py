"""Skills review before tailoring (v2 plan, Section 4, step 3). Code only, no AI.

Every master skill item is listed by category with its JD status, its strongest evidence,
whether it is locked and a suggested include or exclude. Only items the JD requires are locked.
A tool named in a bullet that is sure to be shown (every experience bullet, and the bullets of
required projects) is suggested as include, but can be left out. The approved items are shown
exactly in Skills: the AI only orders them."""
from __future__ import annotations

import copy
import json
import re
import shutil
import textwrap
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .jdmatch import JDMatcher, skill_relevance
from .convert import skill_atoms
from .scoring.match import evidence_from_master, term_evidence

# The reason column of the terminal table (the report and the JSON keep the full reason).
SHORT_REASON = {
    "the JD requires it": "JD requires",
    "the JD prefers it": "JD prefers",
    "named in a shown bullet": "in a shown bullet",
    "matches the job's duties": "job duties",
    "related to the JD": "JD-related",
    "removing it saves no line": "saves no line",
    "fits within the line cap": "fits line cap",
    "category left out to fit the line cap": "category over cap",
    "left out to fit the line cap": "over line cap",
}

EVIDENCE_LABEL = {"job": "job", "project": "project", "lab": "lab", "cert": "cert",
                  "coursework": "coursework", "title": "project name only", "skills": "skills line only", "": "skills line only"}


@dataclass
class SkillRow:
    num: int
    sid: str
    label: str
    item: str
    jd: str                 # required, preferred, related or not in JD
    jd_term: str
    evidence: str           # job, project, lab, cert, coursework or skills line only
    evidence_text: str
    locked: bool            # the JD requires it
    bullet_tool: bool       # a tool named in a bullet that is sure to be shown
    suggested: bool
    reason: str
    include: bool = True


@dataclass
class Gap:
    term: str
    group: str              # required or preferred
    sid: str = ""           # the category it would go in
    label: str = ""
    added: bool = False     # you put it on this resume, without proof (added_skills.py)


@dataclass
class SkillReview:
    rows: list[SkillRow]
    gaps: list[Gap]
    line_cap: int
    labels: dict[str, str] = field(default_factory=dict)

    # -------------------------------------------------------------- choices
    def toggle(self, nums: list[int]) -> list[str]:
        msgs = []
        for n in nums:
            r = self.rows[n - 1]
            if r.locked:
                msgs.append(f"{n}. {r.item} is locked: the JD requires it ({r.jd_term}).")
                continue
            r.include = not r.include
            msgs.append(f"{n}. {r.item}: {'include' if r.include else 'exclude'}")
        return msgs

    def choose(self, nums) -> None:
        """Include exactly these numbers, and every locked item whatever was sent."""
        nums = set(nums)
        for r in self.rows:
            r.include = r.locked or r.num in nums

    def reset(self) -> None:
        for r in self.rows:
            r.include = r.suggested

    def _chosen(self, pick) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in self.rows:
            if pick(r):
                out.setdefault(r.sid, []).append(r.item)
        return out

    def approved(self) -> dict[str, list[str]]:
        """Skill id -> approved items, in master order."""
        return self._chosen(lambda r: r.include)

    def added(self) -> list[dict]:
        """The skills you added without proof. They are never part of approved(), which is what the AI gets."""
        return [{"term": g.term, "group": g.group, "sid": g.sid, "label": g.label} for g in self.gaps if g.added]

    def suggested_approved(self) -> dict[str, list[str]]:
        return self._chosen(lambda r: r.suggested)

    def lines(self, chosen: dict[str, list[str]] | None = None) -> int:
        """Printed lines of the Skills block with these items, at the starting font sizes."""
        from .build import Settings
        from .measure import skill_block_lines
        shown = [{"id": sid, "label": self.labels[sid], "items": list(items)} for sid, items in (self.approved() if chosen is None else chosen).items()]
        if chosen is None:
            from .added_skills import join
            join({"skills": shown}, self.added())
        return skill_block_lines(shown, Settings())

    def over_cap(self) -> tuple[int, int] | None:
        """(lines now, lines of the suggestion) when your choices pass the line cap. None when they
        fit, or are no longer than the suggestion, which can pass it with locked skills alone."""
        now, suggested = self.lines(), self.lines(self.suggested_approved())
        return (now, suggested) if self.line_cap and now > max(self.line_cap, suggested) else None

    def line_only_required(self) -> list[str]:
        return [r.item for r in self.rows if r.locked and r.evidence == "skills line only"]

    def changed(self) -> list[SkillRow]:
        return [r for r in self.rows if r.include != r.suggested]

    # -------------------------------------------------------------- output
    def table_lines(self, width: int | None = None) -> list[str]:
        """The review table, every line shorter than width (default: the terminal's width), so
        nothing wraps. Long skill names and JD terms are cut to fit; reasons are short."""
        width = width or shutil.get_terminal_size((120, 24)).columns
        limit = max(width - 1, 40)

        def cut(text, n):
            return text if len(text) <= n else text[:max(n - 3, 0)] + "..."
        sugs = [f"{'include' if r.suggested else 'exclude'}: {SHORT_REASON.get(r.reason, r.reason)}"
                for r in self.rows]
        sug_w = max([len("Suggested")] + [len(s) for s in sugs])
        ev_w = max([len("Evidence")] + [len(r.evidence) for r in self.rows])
        fixed = 11 + 1 + 1 + ev_w + 1 + 6 + 1       # "  NNN. [x] ", gaps, evidence, lock
        room = max(limit - fixed - sug_w, 24)
        jds = [f"{r.jd}: {r.jd_term}" if r.jd_term else r.jd for r in self.rows]
        skill_need = max([len("Skill")] + [len(r.item) for r in self.rows])
        jd_need = max([len("JD (matched term)")] + [len(j) for j in jds])
        if skill_need + jd_need <= room:            # wide enough: nothing is cut
            skill_w, jd_w = skill_need, jd_need
        else:                                       # share the room, about 55% for the skill name
            skill_w = max(14, min(skill_need, round(room * 0.55)))
            jd_w = max(10, min(jd_need, room - skill_w))
            skill_w = max(14, min(skill_need, room - jd_w))
        out = [f"       {'':3} {'Skill':<{skill_w}} {cut('JD (matched term)', jd_w):<{jd_w}} {'Evidence':<{ev_w}} "
               f"{'Lock':<6} Suggested"]
        label = None
        for r, sug in zip(self.rows, sugs):
            if r.label != label:
                label = r.label
                out.append(f"\n{cut(label, limit)}")
            box = "[x]" if r.include else "[ ]"
            lock = "LOCKED" if r.locked else ("bullet" if r.bullet_tool else "")
            jd = f"{r.jd}: {r.jd_term}" if r.jd_term else r.jd
            line = (f"  {r.num:>3}. {box} {cut(r.item, skill_w):<{skill_w}} {cut(jd, jd_w):<{jd_w}} "
                    f"{r.evidence:<{ev_w}} {lock:<6} {sug}")
            out.append(cut(line.rstrip(), limit))
        legend = ("Lock: LOCKED = the JD requires it (can't be left out); bullet = a tool named in a bullet "
                  "that is sure to be shown (can be left out).")
        out.append("\n" + "\n".join(textwrap.wrap(legend, limit)))
        return out

    def summary_lines(self) -> list[str]:
        out = []
        if self.gaps:
            out.append("Gaps (in the JD, not in your master; not on the resume unless you add them): "
                       + ", ".join(f"{g.term} ({g.group})" for g in self.gaps))
        line_only = self.line_only_required()
        if line_only:
            out.append("JD-required, proven only by the skills line (be ready to talk about them): "
                       + ", ".join(line_only))
        n = self.lines()
        cap = f" of {self.line_cap}" if self.line_cap else ""
        warn = ("  Over the cap: every approved item is still shown." if self.line_cap and n > self.line_cap
                else "")
        out.append(f"Skills block: about {n}{cap} lines; {sum(r.include for r in self.rows)} of "
                   f"{len(self.rows)} items included{f', and {len(self.added())} added without proof' if self.added() else ''}.{warn}")
        return out

    def to_dict(self, mode: str = "review") -> dict:
        return {"mode": mode, "line_cap": self.line_cap, "lines": self.lines(),
                "approved": self.approved(), "rows": [asdict(r) for r in self.rows],
                "gaps": [{"term": g.term, "group": g.group, **({"added_to": g.label} if g.added else {})} for g in self.gaps], "line_only_required": self.line_only_required()}

    def report_lines(self, mode: str = "review") -> list[str]:
        how = {"review": "approved in the terminal", "browser": "approved in the browser"}.get(
            mode, "the suggestions, used with --skills auto")
        L = ["## Skills review", "",
             f"Skills shown are exactly the approved items ({how}); the AI only ordered them.", ""]
        for sid, items in self.approved().items():
            L.append(f"- {self.labels[sid]}: {', '.join(items)}")
        changed = self.changed()
        if changed:
            L += ["", "You changed from the suggestion:"]
            L += [f"- {r.item}: {'included' if r.include else 'excluded'} (suggested "
                  f"{'include' if r.suggested else 'exclude'}: {r.reason})" for r in changed]
        excluded = [r.item for r in self.rows if not r.include]
        if excluded:
            L += ["", "Left out: " + ", ".join(excluded)]
        if self.added():
            L += ["", "Skills you added without master proof (only in the skills section of this resume):"]
            L += [f"- {x['term']} ({x['group']}), in {x['label']}" for x in self.added()]
        if not all(g.added for g in self.gaps):
            L += ["", "JD skills you do not have (learn or skip; not on this resume):"]
            L += [f"- {g.term} ({g.group})" for g in self.gaps if not g.added]
        if self.line_only_required():
            L += ["", "JD-required skills proven only by the skills line (an interviewer may ask about them): "
                  + ", ".join(self.line_only_required())]
        return L + [""]


# ------------------------------------------------------------------ build

def sure_bullet_texts(master: dict, sel) -> list[str]:
    """Bullets that are shown whatever the AI picks: every experience bullet, and the bullets of
    required projects."""
    texts = [b["text"] for e in master.get("experience", []) for b in e["bullets"]]
    texts += [b["text"] for p in master.get("projects", []) if p["id"] in sel.required for b in p["bullets"]]
    return texts


def build_review(master: dict, requirements: dict | None, sel, matcher: JDMatcher | None = None) -> SkillReview:
    from .tailor import build_skills, tool_candidates
    matcher = matcher or JDMatcher()
    req = requirements or {}
    required = list(req.get("required_skills", []))
    preferred = [t for t in req.get("preferred_skills", []) if t not in required]
    locks, _ = skill_relevance(master, {"required_skills": required}, matcher)
    pref_hits, _ = skill_relevance(master, {"preferred_skills": preferred}, matcher)
    protect, scores = skill_relevance(master, req, matcher)
    evidence = evidence_from_master(master)
    sure = sure_bullet_texts(master, sel)
    tools = {k for cands in tool_candidates(master, sure).values() for k in cands}

    # Suggestions: the same trimming as the Skills cap, categories ordered by JD relevance
    cats = [{"id": s["id"], "label": s["label"], "items": list(s["items"])} for s in master.get("skills", [])]
    order = {s["id"]: n for n, s in enumerate(cats)}
    cats.sort(key=lambda s: (-sum(scores.get((s["id"], i), 0.0) for i in s["items"]), order[s["id"]]))
    notes: list[str] = []
    kept, _ = build_skills(master, cats, sel, sure, notes, jd_protected=protect, jd_scores=scores)
    suggested = {(s["id"], i) for s in kept for i in s["items"]} | set(locks)
    kept_cats = {s["id"] for s in kept}
    from .build import Settings
    from .measure import skill_block_lines
    over = bool(sel.max_skill_lines) and skill_block_lines(kept, Settings()) > int(sel.max_skill_lines)

    def related(item):
        best = max(((matcher.score(t, item, fields=False), t) for t in required + preferred), default=(0.0, ""))
        return best[1] if best[0] > 0 else ""

    rows: list[SkillRow] = []
    for s in master.get("skills", []):
        for item in s["items"]:
            k = (s["id"], item)
            if k in locks:
                jd, term = "required", locks[k][0]
            elif k in pref_hits:
                jd, term = "preferred", pref_hits[k][0]
            elif (term := related(item)):
                jd = "related"
            else:
                jd, term = "not in JD", ""
            ev = max((term_evidence(a, evidence, matcher) for a in dict.fromkeys([item, *skill_atoms(item)])),
                     key=lambda e: e.earned)
            locked, tool, sug = k in locks, k in tools, k in suggested
            if locked:
                reason = "the JD requires it"
            elif sug:
                reason = ("the JD prefers it" if jd == "preferred" else "named in a shown bullet" if tool
                          else "matches the job's duties" if "the job's duties" in protect.get(k, [])
                          else "related to the JD" if jd == "related"
                          else "removing it saves no line" if over else "fits within the line cap")
            elif s["id"] not in kept_cats:
                reason = "category left out to fit the line cap"
            else:
                reason = "left out to fit the line cap"
            rows.append(SkillRow(len(rows) + 1, s["id"], s["label"], item, jd, term,
                                 EVIDENCE_LABEL.get(ev.kind, ev.kind), ev.text if ev.kind != "skills" else "",
                                 locked, tool, sug, reason, include=sug))
    from .added_skills import category
    gaps = [Gap(t, g, *category(t, master.get("skills") or [], matcher)) for g, terms in (("required", required), ("preferred", preferred)) for t in terms
            if term_evidence(t, evidence, matcher).earned == 0]
    return SkillReview(rows, gaps, int(sel.max_skill_lines or 0),
                       {s["id"]: s["label"] for s in master.get("skills", [])})


# ------------------------------------------------------------------ terminal

HELP = ("Type a number, a list or a range to switch include on or off (5, 3,7-9 or 2 4); "
        "r resets to the suggestions; c confirms and continues to tailoring; q stops the run. "
        "Locked items (the JD requires them) can't be switched off.")


def parse_command(text: str, n: int) -> tuple[str, object]:
    t = text.strip().lower()
    if not t:
        return "show", None
    words = {"c": "confirm", "confirm": "confirm", "q": "quit", "quit": "quit", "r": "reset", "reset": "reset",
             "?": "help", "h": "help", "help": "help"}
    if t in words:
        return words[t], None
    nums: list[int] = []
    for part in re.split(r"[,\s]+", t):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            return "error", f"Not understood: {part!r}. {HELP}"
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a > b:
            return "error", f"The range {part} runs backwards."
        if a < 1 or b > n:
            return "error", f"{part} is not a number from 1 to {n}."
        nums += [x for x in range(a, b + 1) if x not in nums]
    return "toggle", nums


def run_review(review: SkillReview, read=input, out=print) -> dict[str, list[str]] | None:
    """The terminal review. Returns the approved items, or None if you stop the run."""
    def show():
        out("\nSkills review: [x] = include. JD, evidence, lock and the suggestion are shown for each item.")
        for line in review.table_lines() + [""] + review.summary_lines():
            out(line)
        out(HELP)

    show()
    while True:
        kind, arg = parse_command(read("Change (numbers), r, c or q: "), len(review.rows))
        if kind == "confirm":
            return review.approved()
        if kind == "quit":
            return None
        if kind == "show":
            show()
        elif kind == "help":
            out(HELP)
        elif kind == "error":
            out(str(arg))
        elif kind == "reset":
            review.reset()
            out("Back to the suggestions.")
            for line in review.summary_lines():
                out(line)
        else:
            for msg in review.toggle(arg):
                out(msg)
            for line in review.summary_lines():
                out(line)


def choose_skills(review: SkillReview, mode: str, is_tty: bool, read=input, out=print) -> dict[str, list[str]]:
    if mode == "auto":
        return review.suggested_approved()
    if not is_tty:
        raise SystemExit("The skills review needs a terminal. Run in a terminal, or add --skills auto "
                         "to use the suggestions.")
    try:
        approved = run_review(review, read, out)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nThe skills review got no answer, so nothing was tailored. Run it in a terminal, "
                         "or add --skills auto to use the suggestions.") from None
    if approved is None:
        raise SystemExit("Stopped at the skills review. Nothing was tailored.")
    return approved


def restrict_skills(master: dict, approved: dict[str, list[str]]) -> dict:
    """A copy of the master whose skills are only the approved items (for the tailoring call)."""
    out = copy.deepcopy(master)
    out["skills"] = [dict(s, items=[i for i in s["items"] if i in approved.get(s["id"], [])])
                     for s in out.get("skills", []) if approved.get(s["id"])]
    return out


def write_review(path: Path, review: SkillReview, mode: str = "review") -> Path:
    path = Path(path)
    path.write_text(json.dumps(review.to_dict(mode), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
