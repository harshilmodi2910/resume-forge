"""The AI step and the code that checks it (resume_forge_spec.md Sections 5, 7, 9).

Code decides, AI suggests: every proposal is validated, retried with the exact list of
failures, and anything that still fails falls back to the master text.
"""
from __future__ import annotations

import copy
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from .progress import say
from . import agents, rules
from .convert import is_tool_term, skill_atoms
from .jdextract import JobInfo, prepare_job
from .jdmatch import GENERIC_STEMS, BoldNames, JDMatcher, _stem, _tokens, skill_relevance
from .llm import Chat, LLMError, parse_json
from .privacy import check_request, scan_text, sensitive_terms
from .selection import Selection, make_selection
from .textutil import clean_chars, segments
from .validators import (EditPolicy, TruthRules, check_bold, check_bullet, check_summary_line_chars, facts_in,
                         find_whole, first_verb, hidden_chars, synonym_for, tools_in)

_DEGREE = re.compile(r"^(Master|Bachelor|Associate|Doctor|Ph\.?\s?D|M\.?S\.?c?\b|B\.?S\.?c?\b|B\.?E\.?\b|"
                     r"M\.?B\.?A|B\.?Tech|M\.?Tech|B\.?A\.?\b|M\.?A\.?\b|Diploma)", re.I)


@dataclass
class AIResult:
    summary: list[str]
    skills: list[dict]                  # [{id, label, items, rank}], validated items only
    bullets: dict                       # id -> {text, action, rank, reason, merged_from, bold, status}
    meta: dict                          # jd_analysis, company, matched, missing, suggestions, ignored
    notes: list[str] = field(default_factory=list)                # fallbacks for the report
    validator_failures: list[str] = field(default_factory=list)   # failures of the last answer
    attempt_failures: list[list[str]] = field(default_factory=list)
    critic_flags: list[str] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)              # problems code fixed without a retry
    attempts: int = 0
    project_ranks: dict = field(default_factory=dict)
    project_reasons: dict = field(default_factory=dict)
    project_bullets: dict = field(default_factory=dict)           # project id -> bullet ids, AI order
    provider_log: list[dict] = field(default_factory=list)        # per AI call: step, provider, model
    critic_status: str = ""                                       # why the critic did or did not run
    project_choice: list | None = None                            # the projects a pasted answer lists; code does not pick then
    job: JobInfo | None = None                                    # the cleaned JD and its requirements
    jd_match: JDMatcher | None = None                             # matches requirements to skills (7.3, 13.1)


# ----------------------------------------------------------------- inputs

def resolve_summary_mode(setting: str, master: dict) -> str:
    setting = (setting or "auto").lower()
    if setting == "auto":
        return "on" if master.get("summary") else "off"
    return "on" if setting == "on" else "off"


def summary_context(master: dict) -> dict:
    certs = [c.split(" | ")[0].strip() for c in master.get("certifications", [])]
    degrees = []
    for line in master.get("education", []):
        segs = segments(line)
        if segs and _DEGREE.match(segs[0]):
            degrees.append(segs[0])
    return {"certifications": [c for c in certs if c], "degrees": degrees}


def all_bullets(master: dict):
    for kind in ("experience", "projects"):
        for e in master.get(kind, []):
            for b in e["bullets"]:
                yield kind, e, b


def master_tools(master: dict) -> list[str]:
    if master.get("tools"):
        return master["tools"]
    from .convert import build_tools_index
    master["tools"] = build_tools_index(master)
    return master["tools"]


def build_payload(master: dict, requirements: dict, summary_mode: str, sel: Selection) -> dict:
    """The user message (spec 5.1): the filtered requirements (never the JD text), and the
    candidate's content without header, titles, companies, locations, dates, schools or links."""
    payload: dict = {"requirements": requirements}
    if summary_mode == "on":
        payload["summary"] = [{"id": s["id"], "text": s["text"]} for s in master.get("summary", [])]
        payload["context"] = summary_context(master)
    payload["skills"] = [{"id": s["id"], "label": s["label"], "items": s["items"]}
                         for s in master.get("skills", [])]
    payload["experience"] = [{"id": e["id"], "bullet_count": sel.exp_counts.get(e["id"], len(e["bullets"])),
                              "bullets": [{"id": b["id"], "text": b["text"]} for b in e["bullets"]]}
                             for e in master.get("experience", [])]
    payload["projects"] = [{"id": p["id"], "name": p["name"], "required": p["id"] in sel.required,
                            "bullets": [{"id": b["id"], "text": b["text"]} for b in p["bullets"]]}
                           for p in master.get("projects", [])]
    payload["selection"] = sel.for_ai()
    return payload


def pid_num(pid: str) -> int:
    m = re.search(r"\d+", pid)
    return int(m.group()) if m else 0


RANK_LAST = 1000          # added to the AI rank of projects.rank_last entries


def project_rank(pid: str, ranks: dict, sel: Selection) -> int:
    """The AI's rank, except that projects.rank_last entries come after every other project."""
    return ranks.get(pid, 999) + (RANK_LAST if pid in sel.rank_last else 0)


def gap_proofs(projects: list[dict], requirements: dict | None, matcher: JDMatcher,
               exp_texts: list[str]) -> dict[str, list[str]]:
    """Project id -> the JD-required skills its title or bullets prove that no shown
    experience bullet proves (matched as Layer B matches evidence)."""
    req = list((requirements or {}).get("required_skills") or [])
    gaps = [r for r in req if not any(matcher.score(r, t, False) for t in exp_texts)]
    out = {}
    for p in projects:
        texts = [f"{p.get('name', '')} {p.get('context', '')}".strip()] + [b["text"] for b in p.get("bullets", [])]
        out[p["id"]] = [r for r in gaps if any(matcher.score(r, t, False) for t in texts if t)]
    return out


def choose_projects(master: dict, ranks: dict, sel: Selection, gaps: dict[str, list[str]] | None = None) -> list[str]:
    """Required + preferred + the best others, up to the total (spec 7.2). Among the others, a
    project that proves a JD-required skill no shown job bullet proves (gaps) comes first, then
    the AI's rank. A projects.rank_last entry is shown only if fewer other projects than the
    total exist."""
    gaps = gaps or {}
    order = sorted((p["id"] for p in master.get("projects", [])),
                   key=lambda pid: (pid in sel.rank_last, not gaps.get(pid),
                                    project_rank(pid, ranks, sel), pid_num(pid)))
    chosen = list(sel.required) + [p for p in sel.preferred if p not in sel.required]
    for pid in order:
        if len(chosen) >= sel.total_projects:
            break
        if pid not in chosen:
            chosen.append(pid)
    return chosen[: max(sel.total_projects, len(sel.required))]


def _int(v, default=99) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def bold_map(raw) -> dict[str, list[str]]:
    """bold_terms as {id: [terms]} from either the list form or the object form."""
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        items = [(x.get("id"), x.get("terms")) for x in raw if isinstance(x, dict)]
    else:
        items = []
    out: dict[str, list[str]] = {}
    for bid, terms in items:
        if bid and isinstance(terms, list):
            out[str(bid)] = [clean_chars(str(t)).strip() for t in terms if str(t).strip()]
    return out


# ------------------------------------------------------------- skills pairing

def tool_candidates(master: dict, shown_texts: list[str]) -> dict[str, list[tuple[str, str]]]:
    """Spec 7.3 pairing rule: each tool named in a shown bullet -> the skill items that name it.
    Only tool names count (Wazuh, Active Directory); a concept item such as "Data Privacy
    Policy" is never protected because a bullet uses the same words."""
    atom_owner: dict[str, list[tuple[str, str]]] = {}
    for sk in master.get("skills", []):
        for item in sk["items"]:
            for a in skill_atoms(item):
                if is_tool_term(a):
                    atom_owner.setdefault(a.lower(), []).append((sk["id"], item))
    terms = [t for t in master_tools(master) if t.lower() in atom_owner]
    return {t: atom_owner[t.lower()] for t in tools_in(" \n ".join(shown_texts), terms)}


def protected_items(master: dict, shown_texts: list[str],
                    kept: list[dict] | None = None) -> dict[tuple[str, str], list[str]]:
    """One skill item per tool named in a shown bullet, (skill id, item) -> tools. One item per
    tool is enough: an item already kept wins, then the item that is the tool itself, then an
    item in a kept category, then the first in the master."""
    kept_pairs = {(s["id"], i) for s in (kept or []) for i in s["items"]}
    kept_cats = {s["id"] for s in (kept or [])}
    out: dict[tuple[str, str], list[str]] = {}
    for tool, cands in tool_candidates(master, shown_texts).items():
        def score(c):
            sid, item = c
            atoms = [a.lower() for a in skill_atoms(item)]
            return (c not in kept_pairs, item.lower() != tool.lower() and atoms[1:2] != [tool.lower()],
                    sid not in kept_cats)
        out.setdefault(min(cands, key=score), []).append(tool)
    return out


def _valid_item(item: str, master_items: list[str], skills_text: str) -> str | None:
    """The master item this AI item stands for, or None if it is not in that master category."""
    for it in master_items:
        if item.lower() == it.lower():
            return it
    if rules.valid_skill_item(item, master_items, skills_text):
        return item
    return None


# ---------------------------------------------------------------- evaluate

def check_edit(bid: str, raw_text, merged: list[str], src: dict, tools: list[str], jd: str,
               policy: EditPolicy, truth: TruthRules | None) -> tuple[str, str, list[str]]:
    """One bullet's text against the truth checks (V3 to V12, V18, V19).
    Returns (clean text, action, problems)."""
    raw_text = str(raw_text or "")
    problems = []
    if hidden_chars(raw_text):
        problems.append("V18: hidden characters " + ", ".join(hidden_chars(raw_text)))
    text = clean_chars(raw_text).strip()
    if text == src[bid] and not merged:
        return text, "keep", problems
    problems += check_bullet(text, src[bid], merged=[src[m] for m in merged], tools=tools, jd=jd,
                             policy=policy, truth=truth)
    return text, "merge" if merged else "light_edit", problems


def bullet_failures(bid: str, problems: list[str]) -> list[str]:
    """'V6: starting verb ...' -> 'V6 exp1_b2: starting verb ...'."""
    out = []
    for pr in problems:
        code, _, msg = pr.partition(": ")
        out.append(f"{code} {bid}: {msg}")
    return out


def check_summary_answer(raw_lines, master: dict) -> tuple[list[str], list[str]]:
    raw = [str(x) for x in (raw_lines or []) if str(x).strip()]
    lines = [clean_chars(x).strip() for x in raw]
    ctx = summary_context(master)
    probs = check_summary_line_chars(raw) + rules.check_summary(lines, master, ctx["certifications"] + ctx["degrees"])
    return lines, probs


def evaluate(data: dict, master: dict, jd: str, summary_mode: str, sel: Selection,
             policy: EditPolicy, truth: TruthRules | None = None,
             bold_names: BoldNames | None = None) -> tuple[dict, list[str]]:
    """Check one AI answer against Section 9. Return (accepted parts, failures).

    Code repairs some problems itself and lists them in accepted["repairs"] instead of the
    failures: bold terms that fail V16 are removed, skill items the pairing rule protects are
    restored (V15), and projects the AI did not rank are ranked last (V1). accepted["retry"]
    holds the bullets whose text failed a truth check ({id: problems}); only those, and a
    failed summary (accepted["summary_failures"]), are worth asking the AI again."""
    fails: list[str] = []
    repairs: list[str] = []
    tools = master_tools(master)
    src = {b["id"]: b["text"] for _, _, b in all_bullets(master)}
    entry_of = {b["id"]: e["id"] for _, e, b in all_bullets(master)}
    jobs = {e["id"]: e for e in master.get("experience", [])}
    projs = {p["id"]: p for p in master.get("projects", [])}
    accepted: dict[str, dict] = {}

    def take(bid, raw_text, rank, reason, merged):
        text, action, problems = check_edit(bid, raw_text, merged, src, tools, jd, policy, truth)
        fails.extend(bullet_failures(bid, problems))
        accepted[bid] = {"text": text, "action": action, "rank": rank, "reason": reason,
                         "merged_from": merged, "status": "failed" if problems else "ok",
                         "problems": problems}

    # Experience (V1, V13)
    seen: Counter = Counter()
    returned_jobs = set()
    for job in data.get("experience") or []:
        jid = str(job.get("id", ""))
        if jid not in jobs:
            fails.append(f"V1: unknown job id {jid!r}")
            continue
        returned_jobs.add(jid)
        rows = [b for b in job.get("bullets") or [] if isinstance(b, dict)]
        want = sel.exp_counts.get(jid, len(jobs[jid]["bullets"]))
        if len(rows) != want:
            fails.append(f"V13 {jid}: returned {len(rows)} bullets; it must show exactly {want}. "
                         f"Experience bullets are never dropped.")
        for b in rows:
            bid = str(b.get("id", ""))
            seen[bid] += 1
            if bid not in src or entry_of.get(bid) != jid:
                fails.append(f"V1 {bid}: not a bullet of {jid}")
                continue
            if seen[bid] > 1:
                fails.append(f"V1 {bid}: returned more than once")
                continue
            merged = []
            for m in b.get("merged_from") or []:
                m = str(m)
                if m == bid:
                    continue
                if m not in src or entry_of.get(m) != jid:
                    fails.append(f"V1 {bid}: merged_from may only name other bullets of {jid}: {m}")
                    continue
                seen[m] += 1
                if seen[m] > 1:
                    fails.append(f"V1 {m}: returned more than once (as a bullet and in merged_from)")
                    continue
                merged.append(m)
            take(bid, b.get("text"), _int(b.get("rank")), str(b.get("reason") or ""), merged)
    for jid, job in jobs.items():
        if jid not in returned_jobs:
            fails.append(f"V13 {jid}: job missing from the answer")
        missing = [b["id"] for b in job["bullets"] if not seen[b["id"]]]
        if missing:
            fails.append(f"V1 {jid}: missing bullet ids (return each exactly once): {', '.join(missing)}")

    # Projects (V1, V13 for project bullets, ranks)
    ranks, reasons, order = {}, {}, {}
    for pr in data.get("projects") or []:
        pid = str(pr.get("id", ""))
        if pid not in projs:
            fails.append(f"V1: unknown project id {pid!r}")
            continue
        ranks[pid] = _int(pr.get("rank"))
        reasons[pid] = str(pr.get("reason") or "")
        rows = [b for b in pr.get("bullets") or [] if isinstance(b, dict)]
        if len(rows) > sel.max_project_bullets:
            fails.append(f"V13 {pid}: {len(rows)} bullets; at most {sel.max_project_bullets}")
        order[pid] = []
        for b in rows:
            bid = str(b.get("id", ""))
            if bid not in src or entry_of.get(bid) != pid:
                fails.append(f"V1 {bid}: not a bullet of {pid}")
                continue
            if bid in order[pid]:
                fails.append(f"V1 {bid}: returned more than once")
                continue
            order[pid].append(bid)
            take(bid, b.get("text"), len(order[pid]), "", [])
    unranked = sorted(set(projs) - set(ranks), key=pid_num)
    if unranked:                       # repaired: ranked after every ranked project, in master order
        last = max(ranks.values(), default=0)
        for i, pid in enumerate(unranked, 1):
            ranks[pid] = last + i
            reasons[pid] = "not ranked by the AI; ranked last by code"
        repairs.append(f"V1: the AI did not rank {', '.join(unranked)}; ranked last, in master order")

    # Bold terms (V16): terms that fail are removed by code; the rest stand
    bold = {}
    for bid, terms in bold_map(data.get("bold_terms")).items():
        if bid not in src:
            repairs.append(f"V16: bold terms for an unknown bullet {bid!r} ignored")
            continue
        a = accepted.get(bid)
        text = a["text"] if a and a["status"] == "ok" else src[bid]
        good = []
        for t in terms:
            problems = check_bold([t], text, jd, bold_names)
            if problems:
                why = problems[0].partition(": ")[2]
                why = why[: -len(f": {t!r}")] if why.endswith(f": {t!r}") else why
                repairs.append(f"V16 {bid}: bold {t!r} removed ({why})")
            elif t not in good:
                good.append(t)
        if len(good) > 2:
            repairs.append(f"V16 {bid}: bold {', '.join(map(repr, good[2:]))} removed (at most 2 per bullet)")
            good = good[:2]
        if good:
            bold[bid] = good

    # Shown bullets: experience bullets not merged away, plus the chosen projects
    chosen = choose_projects(master, ranks, sel)
    consumed = {m for a in accepted.values() if a["status"] == "ok" for m in a["merged_from"]}

    def shown_text(bid):
        a = accepted.get(bid)
        return a["text"] if a and a["status"] == "ok" else src[bid]

    shown = [b["id"] for e in master.get("experience", []) for b in e["bullets"] if b["id"] not in consumed]
    for pid in chosen:
        ids = order.get(pid) or [b["id"] for b in projs[pid]["bullets"]]
        shown += ids[: sel.max_project_bullets]

    # V17 verb repetition caused by the AI's edits (repetition already in the master is fixed by
    # code with an approved synonym, or reported, since V6 would reject any other verb)
    verbs = Counter(first_verb(shown_text(b)) for b in shown)
    master_verbs = Counter(first_verb(src[b]) for b in shown)
    for verb, n in verbs.items():
        if verb and n > 2 and n > master_verbs[verb]:
            ids = [b for b in shown if first_verb(shown_text(b)) == verb]
            fails.append(f"V17: starting verb '{verb}' used {n} times (max 2): {', '.join(ids)}")

    # Skills (V15)
    master_sk = {s["id"]: s for s in master.get("skills", [])}
    skills_text = rules.master_skills_text(master)
    skills_out = []
    for sk in data.get("skills") or []:
        sid = str(sk.get("id", ""))
        if sid not in master_sk:
            fails.append(f"V15: unknown skill category id {sid!r}")
            continue
        good, bad = [], []
        for item in sk.get("items") or []:
            item = clean_chars(str(item)).strip()
            real = _valid_item(item, master_sk[sid]["items"], skills_text)
            if real is None:
                bad.append(item)
            elif real not in good:
                good.append(real)
        if bad:
            fails.append(f"V15 {sid}: items not in that category of the master: {', '.join(bad)}")
        if good:
            skills_out.append({"id": sid, "label": master_sk[sid]["label"], "items": good,
                               "rank": _int(sk.get("rank"))})
    kept = {s["id"]: s for s in skills_out}
    # Pairing rule (repaired): a skill item that a shown bullet names is put back
    for (sid, item), why in protected_items(master, [shown_text(b) for b in shown], skills_out).items():
        if item not in (kept.get(sid) or {}).get("items", []):
            if sid not in kept:
                kept[sid] = {"id": sid, "label": master_sk[sid]["label"], "items": [], "rank": 99}
                skills_out.append(kept[sid])
            kept[sid]["items"].append(item)
            repairs.append(f"V15 {sid}: '{item}' restored because a shown bullet names "
                           f"{', '.join(dict.fromkeys(why))}")
    if len(skills_out) > sel.max_categories:
        fails.append(f"V15: {len(skills_out)} skill categories; at most {sel.max_categories}")
    missing_cats = [master_sk[s]["label"] for s in sel.always_keep if s not in kept]
    if missing_cats:
        fails.append("V15: always keep these skill categories: " + ", ".join(missing_cats))
    n_master = sum(len(master_sk[s]["items"]) for s in kept)
    n_kept = sum(len(s["items"]) for s in skills_out)
    if kept and n_kept < math.ceil(sel.min_ratio * n_master):
        fails.append(f"V15: kept {n_kept} of {n_master} items in the kept categories; keep at least "
                     f"{math.ceil(sel.min_ratio * n_master)} ({sel.min_ratio:.0%})")

    # Summary
    summary_out, summary_fails, summary_lines = None, [], []
    if summary_mode == "on":
        summary_lines, summary_fails = check_summary_answer(data.get("summary"), master)
        if summary_fails:
            fails.extend(f"summary: {p}" for p in summary_fails)
        else:
            summary_out = summary_lines
    retry = {bid: a["problems"] for bid, a in accepted.items() if a["status"] == "failed"}
    return {"bullets": accepted, "skills": skills_out, "summary": summary_out, "bold": bold,
            "project_ranks": ranks, "project_reasons": reasons, "project_bullets": order,
            "repairs": repairs, "retry": retry, "summary_failures": summary_fails,
            "summary_lines": summary_lines}, fails


def _best_of(acc: dict) -> dict:
    return {"bullets": dict(acc["bullets"]), "skills": acc["skills"] or None, "summary": acc["summary"], "bold": acc["bold"],
            "ranks": acc["project_ranks"], "reasons": acc["project_reasons"], "order": acc["project_bullets"]}


def check_answer(data: dict, master: dict, job: JobInfo, cfg: dict, summary_mode: str, sel: Selection) -> tuple[dict, list[str]]:
    """evaluate() with the settings of a run."""
    truth = TruthRules.from_cfg(cfg)
    return evaluate(data, master, job.text, summary_mode, sel, EditPolicy.from_cfg(cfg), truth, BoldNames.from_master(master, job.requirements, truth))


def from_answer(data: dict, master: dict, job: JobInfo, cfg: dict, summary_mode: str, sel: Selection, by: dict) -> AIResult:
    """An answer that was not asked for here (external.py): the checks and the result of run_ai(), without an AI call.
    by: its entry in the list of AI calls."""
    acc, failures = check_answer(data, master, job, cfg, summary_mode, sel)
    ai = finalize(master, _best_of(acc), data, failures, summary_mode, 0, job)
    listed = [str(p.get("id")) for p in data["projects"]]
    ai.notes = [n for n in ai.notes if not n.endswith("not returned by the AI; master text used.")]     # left off on purpose
    ai.repairs = [r for r in acc["repairs"] if not r.startswith("V1:")]
    ai.project_reasons = {i: r if i in listed else "not in the pasted answer" for i, r in ai.project_reasons.items()}
    ai.project_choice = listed
    ai.attempt_failures = [list(failures)]
    ai.provider_log = [*job.provider_log, by]
    ai.jd_match = JDMatcher.from_cfg(cfg)
    ai.critic_status = "not called: the content was pasted"
    return ai


# ------------------------------------------------------------- the resume writer's tools

_WRITER_STEPS = """
- `find_evidence` shows which bullets, projects and skills of the candidate prove a requirement. Look up the required
  skills first, all in one call: it decides what to rank first, which projects to show, and what is really missing.
- `check_bullets` runs the truth checks on bullets you want to reword. Check every reworded bullet before you hand in. If
  one can't pass, keep its master text.
- After a failed `submit`, use `fix_bullets` when only the text of bullets has to change: it hands in the same answer with
  those bullets replaced. Use `submit` again when something else failed.
"""
_EDITS = rules._arr(rules._obj({"id": rules._STR, "text": rules._STR, "merged_from": rules._arr(rules._STR)}))
_FIXES = rules._arr(rules._obj({"id": rules._STR, "text": rules._STR}))


def writer_tools(master: dict, job: JobInfo, cfg: dict, summary_mode: str, sel: Selection) -> agents.Toolbox:
    """The resume writer: the checks of a run, before the answer is handed in and not only after it."""
    src = {b["id"]: b["text"] for _, _, b in all_bullets(master)}
    entry_of = {b["id"]: e["id"] for _, e, b in all_bullets(master)}
    policy, truth, matcher = EditPolicy.from_cfg(cfg), TruthRules.from_cfg(cfg), JDMatcher.from_cfg(cfg)
    terms = sensitive_terms(master)

    def find_evidence(args):
        out = {}
        for r in [str(x) for x in args["requirements"]][:40]:
            out[r] = {"bullets": [i for i, t in src.items() if matcher.score(r, t, False, own_words=True)],
                      "skills": [f"{s['id']}: {i}" for s in master.get("skills", []) for i in s["items"] if matcher.score(r, i, own_words=True)]}
            if not any(out[r].values()):
                out[r] = "nothing in the resume proves this; never claim it"
        return out

    def check_bullets(args):
        out = {}
        for b in args["bullets"]:
            bid, merged = str(b["id"]), [str(m) for m in b.get("merged_from") or [] if str(m) != str(b["id"])]
            if bid not in src or any(entry_of.get(m) != entry_of[bid] for m in merged):
                out[bid] = ["no such bullet, or merged_from names a bullet of another entry"]
                continue
            out[bid] = check_edit(bid, b["text"], merged, src, master_tools(master), job.text, policy, truth)[2] or "ok"
        return out

    def fix_bullets(args):
        if box.best is None:
            return {"error": "Nothing was handed in yet. Use submit first."}
        fixes, answer = {str(b["id"]): b["text"] for b in args["bullets"]}, copy.deepcopy(box.best)
        rows = [b for part in ("experience", "projects") for e in answer.get(part) or [] for b in e.get("bullets") or []]
        unknown = set(fixes) - {b.get("id") for b in rows}
        if unknown:
            return {"error": f"Not in the answer you handed in: {', '.join(sorted(unknown))}."}
        for b in rows:
            if b.get("id") in fixes:
                b["text"] = fixes[b["id"]]
                if clean_chars(str(b["text"])).strip() == src.get(b["id"]):
                    b["action"] = "keep"
        return answer

    box = agents.Toolbox(
        [agents.Tool("find_evidence", "Which bullets and skills of the candidate prove each requirement.",
                     rules._obj({"requirements": rules._arr(rules._STR)}), find_evidence),
         agents.Tool("check_bullets", "Truth checks on reworded bullets: 'ok' or what is wrong with each. merged_from: [] unless "
                     "the text brings in a detail of another bullet of the same job.", rules._obj({"bullets": _EDITS}), check_bullets),
         agents.Tool("fix_bullets", "Hands in your best answer so far with the text of these bullets replaced.",
                     rules._obj({"bullets": _FIXES}), fix_bullets, submits=True)],
        rules.RESPONSE_SCHEMA, lambda data: check_answer(data, master, job, cfg, summary_mode, sel)[1],
        lambda text: bool(scan_text(text, terms, "agent")), _WRITER_STEPS, agents.max_turns(cfg))
    return box


# ------------------------------------------------------------------- run

def run_ai(master: dict, jd: str | JobInfo, cfg: dict, client, logs_dir: str, stamp: str,
           summary_mode: str, sel: Selection) -> AIResult:
    """jd: the raw job description (cleaned and extracted here first, spec 5.0) or a
    JobInfo already made by prepare_job. The tailoring call never sees the JD text."""
    job = jd if isinstance(jd, JobInfo) else prepare_job(jd, master, cfg, client, logs_dir, stamp)
    jd = job.text                    # used by code only (V16: bold terms must be in the JD)
    system = rules.build_system_prompt(cfg.get("spec_file", "resume_forge_spec.md"))
    payload = build_payload(master, job.for_tailoring(), summary_mode, sel)
    check_request(system, payload, master)
    policy = EditPolicy.from_cfg(cfg)
    truth = TruthRules.from_cfg(cfg)
    bold_names = BoldNames.from_master(master, job.requirements, truth)

    chat = Chat(client, cfg, logs_dir, stamp, role="tailoring")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)}]
    attempts = 1 + int(cfg.get("max_retries", 2))
    best: dict = {"bullets": {}, "skills": None, "summary": None, "bold": {}, "ranks": {}, "reasons": {},
                  "order": {}}
    meta, history, repairs, run_notes = None, [], [], []
    other: list[str] = []            # failures code handles when building (never worth a retry)
    retry: dict[str, list[str]] = {}  # bullet id -> truth-check problems still failing
    summary_fails: list[str] = []
    prev_summary: list[str] = []
    full = messages
    retry_system = rules.build_retry_prompt(cfg.get("spec_file", "resume_forge_spec.md"))
    src = {b["id"]: b["text"] for _, _, b in all_bullets(master)}
    n = 0
    box = writer_tools(master, job, cfg, summary_mode, sel) if agents.on(cfg, "tailoring") else None
    for n in range(1, attempts + 1):
        if meta is None:
            # The full request: the first attempt, or again after a reply that was not usable.
            say(f"  Asking the tailoring provider (attempt {n} of {attempts})...")
            content = _send(chat, full, box=box)       # no answer yet, so a refusal here stops the run
            try:
                data = parse_json(content)
                if not isinstance(data.get("experience"), list):
                    raise ValueError("no experience list")
            except (ValueError, json.JSONDecodeError) as e:
                history.append([f"reply was not valid JSON in the required shape ({e})"])
                say(f"  Reply was not valid JSON ({e}).")
                full = messages + [{"role": "user", "content": json.dumps({
                    "previous_failures": history[-1],
                    "instruction": "Your previous reply could not be used. Return the complete JSON object, "
                                   "following all rules."}, ensure_ascii=False)}]
                continue
            acc, failures = evaluate(data, master, jd, summary_mode, sel, policy, truth, bold_names)
            best = _best_of(acc)
            meta, repairs = data, acc["repairs"]
            retry, summary_fails, prev_summary = dict(acc["retry"]), acc["summary_failures"], acc["summary_lines"]
            retried = set(sum((bullet_failures(b, p) for b, p in retry.items()), [])) | \
                {f"summary: {p}" for p in summary_fails}
            other = [f for f in failures if f not in retried]
            history.append(list(failures))
            say(f"  {len(failures)} check(s) failed; repaired by code: {len(repairs)}; "
                  f"items to retry: {len(retry) + (1 if summary_fails else 0)}; "
                  f"handled when building: {len(other)}.")
        else:
            # A retry sends only the items that failed a truth check, with their failures.
            k = len(retry) + (1 if summary_fails else 0)
            say(f"  Asking the tailoring provider to fix {k} item(s) (attempt {n} of {attempts})...")
            rp = retry_payload(job.for_tailoring(), retry, best, src, summary_fails, prev_summary, master)
            check_request(retry_system, rp, master)
            try:
                content = _send(chat, [{"role": "system", "content": retry_system},
                                       {"role": "user", "content": json.dumps(rp, ensure_ascii=False, indent=1)}],
                                schema=rules.RETRY_SCHEMA, name="bullet_fixes")
            except LLMError as e:
                note = (f"Retry (attempt {n}) could not run ({e}); built from the best answer so far, with "
                        f"master text for bullets that still fail.")
                say(f"  {note}")
                run_notes.append(note)
                history.append([f"retry could not run: {e}"])
                break
            try:
                data = parse_json(content)
            except (ValueError, json.JSONDecodeError) as e:
                say(f"  Retry reply was not valid JSON ({e}).")
                data = {}
            fixes = {str(b.get("id", "")): b.get("text") for b in data.get("bullets") or [] if isinstance(b, dict)}
            still: dict[str, list[str]] = {}
            for bid, problems in retry.items():
                if bid not in fixes:
                    still[bid] = problems
                    continue
                prev = best["bullets"][bid]
                merged = [] if clean_chars(str(fixes[bid] or "")).strip() == src[bid] else prev["merged_from"]
                text, action, probs = check_edit(bid, fixes[bid], merged, src, master_tools(master), jd,
                                                 policy, truth)
                best["bullets"][bid] = {**prev, "text": text, "action": action, "merged_from": merged,
                                        "status": "failed" if probs else "ok", "problems": probs}
                if probs:
                    still[bid] = probs
            if summary_fails:
                lines, probs = check_summary_answer(data.get("summary"), master)
                if probs:
                    summary_fails = probs
                else:
                    best["summary"], summary_fails = lines, []
            retry = still
            history.append(sum((bullet_failures(b, p) for b, p in retry.items()), [])
                           + [f"summary: {p}" for p in summary_fails])
            say(f"  {len(retry) + (1 if summary_fails else 0)} item(s) still failing.")
        if not retry and not summary_fails:
            break
    if meta is None:
        raise LLMError("The AI never returned a usable JSON answer. Stopped; no resume was built.")

    failures = other + sum((bullet_failures(b, p) for b, p in retry.items()), []) \
        + [f"summary: {p}" for p in summary_fails]
    ai = finalize(master, best, meta, failures, summary_mode, n, job)
    ai.notes.extend(run_notes)
    ai.repairs = list(repairs)
    ai.attempt_failures = history
    ai.provider_log = list(job.provider_log) + list(chat.log)
    ai.jd_match = JDMatcher.from_cfg(cfg)
    if str(cfg.get("critic_pass", False)).lower() in ("true", "on", "yes", "1"):
        # never the model that wrote any of the draft
        critic = Chat(client, cfg, logs_dir, stamp, role="critic", not_models={c["model"] for c in chat.log if c["model"]})
        run_critic(ai, master, critic)
        ai.provider_log += critic.log
    else:
        ai.critic_status = "off in config.yaml"
    return ai


def _send(chat: Chat, messages: list[dict], **kw) -> str:
    try:
        return chat.send(messages, **kw)
    finally:
        if chat.log and chat.log[-1]["provider"] and not chat.log[-1].get("cached"):
            say(f"  Answered by {chat.log[-1]['provider']} ({chat.log[-1]['model']})")


def retry_payload(requirements: dict, retry: dict, best: dict, src: dict, summary_fails: list[str],
                  prev_summary: list[str], master: dict) -> dict:
    """The user message of a retry: the requirements and only the failed items."""
    items = []
    for bid, problems in retry.items():
        a = best["bullets"][bid]
        items.append({"id": bid, "master": src[bid],
                      "merged_from": [{"id": m, "text": src[m]} for m in a.get("merged_from") or []],
                      "previous": a["text"], "failures": list(problems)})
    out: dict = {"requirements": requirements, "items": items}
    if summary_fails:
        out["summary"] = {"master": [s["text"] for s in master.get("summary", [])], "previous": list(prev_summary),
                          "failures": list(summary_fails), "context": summary_context(master)}
    return out


# Words that say what a suggestion asks for, not which bullet it is about.
_SUGGESTION_WORDS = {
    "add", "adding", "include", "specify", "state", "mention", "say", "show", "give", "quantify", "number",
    "numbers", "concrete", "real", "clear", "clearer", "impact", "metric", "metrics", "average", "how", "many",
    "much", "per", "bullet", "stronger", "would", "could", "confirm", "example", "result", "results", "month",
    "week", "year", "time", "saved", "size", "count", "percent", "percentage", "you", "your", "that", "this",
    "were", "was", "is", "be", "by",
}
_SUGGESTION_STEMS = {_stem(w) for w in _SUGGESTION_WORDS}


def _number_facts(text: str) -> set[str]:
    """Numbers, number words and multiples in text (dates are not numbers here)."""
    return {k for k in facts_in(text) if not k.startswith(("month:", "quarter:"))}


def _suggestion_targets(sug: str, bullets: dict[str, str]) -> list[str]:
    """The bullets a suggestion is about: those it names by id, else those sharing the most
    (at least 2) of its meaningful words."""
    named = [bid for bid in bullets if re.search(rf"\b{re.escape(bid)}\b", sug)]
    if named:
        return named
    want = {w for w in _tokens(sug) if w not in GENERIC_STEMS and w not in _SUGGESTION_STEMS and not w.isdigit()}
    overlap = {bid: len(want & set(_tokens(text))) for bid, text in bullets.items()}
    best = max(overlap.values(), default=0)
    return [bid for bid, n in overlap.items() if n == best] if best >= 2 else []


def filter_suggestions(suggestions: list, master: dict) -> tuple[list[str], list[str]]:
    """The AI's suggestions worth showing, and a note for each one left out. Left out: one that
    asks for a certification the master lists, one about a bullet that already has a number
    (every bullet it could be about has one), and one that repeats a number a bullet states."""
    held = [c.split(" | ")[0].split(" (")[0].strip().lower() for c in master.get("certifications", [])]
    bullets = {b["id"]: b["text"] for _, _, b in all_bullets(master)}
    kept, notes = [], []
    for raw in suggestions:
        sug = str(raw)
        hit = next((h for h in held if h and h in sug.lower()), None)
        if hit:
            notes.append(f"Suggestion left out: it asks for {hit!r}, which the master already lists.")
            continue
        ids = r"\b(?:" + "|".join(map(re.escape, bullets)) + r")\b" if bullets else None
        nums = _number_facts(re.sub(ids, " ", sug) if ids else sug)      # exp1_b5 is not a number
        targets = _suggestion_targets(sug, bullets)
        repeat_in = targets or list(bullets)
        repeated = next(((n, bid) for bid in repeat_in for n in sorted(nums & _number_facts(bullets[bid]))), None)
        if repeated:
            n, bid = repeated
            notes.append(f"Suggestion left out: it repeats {facts_in(bullets[bid]).get(n, n)}, which {bid} "
                         f"already states ({sug})")
            continue
        if targets and all(_number_facts(bullets[bid]) for bid in targets):
            notes.append(f"Suggestion left out: {', '.join(targets)} already has a number ({sug})")
            continue
        kept.append(sug)
    return kept, notes


def _fallback(text, rank, reason):
    return {"text": text, "action": "fallback", "rank": rank, "reason": reason, "merged_from": [],
            "status": "fallback", "bold": []}


def finalize(master, best, meta, last_failures, summary_mode, attempts, job: JobInfo) -> AIResult:
    notes: list[str] = []
    bullets = {}
    for kind, e, b in all_bullets(master):
        a = best["bullets"].get(b["id"])
        if a is None:
            if kind == "experience":
                bullets[b["id"]] = _fallback(b["text"], 99, "not returned by the AI")
                notes.append(f"{b['id']}: not returned by the AI; master text used.")
            continue
        if a["status"] != "ok":
            bullets[b["id"]] = _fallback(b["text"], a["rank"], a["reason"])
            notes.append(f"{b['id']}: AI version failed checks ({'; '.join(a['problems'])}); master text used.")
        else:
            bullets[b["id"]] = {k: v for k, v in a.items() if k != "problems"}
        terms = best["bold"].get(b["id"], [])
        bullets[b["id"]]["bold"] = [t for t in terms if find_whole(t, bullets[b["id"]]["text"]) >= 0]

    skills = sorted(best["skills"] or [], key=lambda s: s["rank"])
    if not skills:
        skills = [{"id": s["id"], "label": s["label"], "items": list(s["items"]), "rank": i}
                  for i, s in enumerate(master.get("skills", []), 1)]
        notes.append("No usable skills answer from the AI; master skills used in their original order.")

    summary = []
    if summary_mode == "on":
        if best["summary"]:
            summary = best["summary"]
        elif master.get("summary"):
            summary = [s["text"] for s in master["summary"]]
            notes.append("The AI summary failed checks; the master summary was used.")
        else:
            notes.append("The AI summary failed checks and there is no master summary; summary left out.")

    suggestions, sug_notes = filter_suggestions(meta.get("suggestions") or [], master)
    notes.extend(sug_notes)
    req = job.requirements
    analysis = {"role_type": req["role_title"], "company": req["company"],
                "must_have": list(req["required_skills"]), "nice_to_have": list(req["preferred_skills"])}
    return AIResult(summary=summary, skills=skills, bullets=bullets, notes=notes,
                    validator_failures=list(last_failures), attempts=attempts,
                    project_ranks=best["ranks"], project_reasons=best["reasons"],
                    project_bullets=best["order"],
                    meta={"jd_analysis": analysis, "company": analysis.get("company", ""),
                          "matched": meta.get("jd_keywords_matched") or [],
                          "missing": meta.get("jd_keywords_missing") or [],
                          "suggestions": suggestions,
                          "ignored": list(job.ignored)},
                    job=job)


# ---------------------------------------------------------------- critic

SUMMARY_ID = "summary"


def summary_facts(master: dict) -> list[str]:
    """What a summary may say besides the master's own summary (as rules.check_summary allows)."""
    ctx = summary_context(master)
    return ([e["title"] for e in master.get("experience", []) if e.get("title")] + ctx["certifications"] + ctx["degrees"]
            + [f"{s['label']}: {', '.join(s['items'])}" for s in master.get("skills", [])]
            + [b["text"] for _, _, b in all_bullets(master)])


def run_critic(ai: AIResult, master: dict, chat: Chat) -> None:
    """Spec 5.5: show master and approved text side by side for every edited bullet and the
    summary, and ask only for flags. A flagged one falls back to master text."""
    src = {b["id"]: b["text"] for _, _, b in all_bullets(master)}
    items = [{"id": bid, "master": " ".join([src[bid]] + [src[m] for m in a["merged_from"]]),
              "edited": a["text"]}
             for bid, a in ai.bullets.items() if a["status"] == "ok" and a["text"] != src[bid]]
    n, own = len(items), [s["text"] for s in master.get("summary", [])]
    with_summary = bool(ai.summary) and " ".join(ai.summary) != " ".join(own)
    if with_summary:
        items.append({"id": SUMMARY_ID, "master": " ".join(own), "facts": summary_facts(master),
                      "edited": " ".join(ai.summary)})
    what = " and ".join(([f"{n} edited bullet(s)"] if n else []) + (["the summary"] if with_summary else []))
    if not items:
        ai.critic_status = "not called: the AI made no edits that passed the checks"
        return
    if not chat.providers:
        ai.critic_status = "not called: the only models set for it also wrote the draft"
        ai.notes.append("The second check did not run: its only models also wrote the draft. Give it another model in Settings.")
        return
    payload = {"items": items}
    check_request(rules.CRITIC_PROMPT, payload, master)
    say(f"  Critic pass on {what}...")
    try:
        content = chat.send([{"role": "system", "content": rules.CRITIC_PROMPT},
                             {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)}],
                            schema=rules.CRITIC_SCHEMA, name="critic")
        flags = parse_json(content).get("flags") or []
    except (LLMError, ValueError, json.JSONDecodeError) as e:
        ai.notes.append(f"Critic pass could not run ({e}); edits stand as validated.")
        ai.critic_status = "failed; edits stand as validated"
        return
    ai.critic_status = f"ran on {what}"
    edited = {i["id"] for i in items}
    for f in flags:
        bid = str(f.get("id", ""))
        if bid not in edited:
            continue
        problem, detail = str(f.get("problem") or "flagged"), str(f.get("detail") or "")
        ai.critic_flags.append(f"{bid}: {problem}" + (f" ({detail})" if detail else ""))
        if bid == SUMMARY_ID:
            ai.summary = own
            ai.notes.append(f"summary: critic flagged '{problem}'; "
                            + ("the master summary was used." if own else "there is no master summary, so it was left out."))
            continue
        a = ai.bullets[bid]
        ai.bullets[bid] = {**_fallback(src[bid], a["rank"], a["reason"]),
                           "bold": [t for t in a.get("bold", []) if find_whole(t, src[bid]) >= 0],
                           "critic": problem}
        ai.notes.append(f"{bid}: critic flagged '{problem}'; master text used.")


# -------------------------------------------------------------- the plan

def cap_skill_block(skills: list[dict], master_sk: dict, sel: Selection, protected: dict, jd_protected: dict,
                    jd_scores: dict, settings, notes: list[str], info: dict | None = None) -> None:
    """Keep the whole Skills block within sel.max_skill_lines printed lines (Calibri, at the
    starting sizes; fitting only shrinks text, so the final block is never longer).

    Items the JD asks for are never removed here. A tool named in a shown bullet (the pairing
    rule) gives way to the cap, after every other item.

    1. Drop whole categories the JD does not ask for (no JD-protected item), lowest JD
       relevance first, even if they hold a tool named in a bullet. Always-kept categories
       and the minimum number of categories stay.
    2. Then trim the least relevant items the JD does not ask for, plain items before
       bullet-named tools, taking each time the cheapest set of items that saves a line.
    The cap is best effort: if only JD-asked items are left, the report says so. Trimming
    may go below min_items_kept_ratio; the report says that too."""
    from .measure import skill_block_lines, skill_lines
    cap = int(sel.max_skill_lines or 0)
    if not cap or skill_block_lines(skills, settings) <= cap:
        return
    start_lines = skill_block_lines(skills, settings)
    removed_tools: list[str] = []

    def paired(sid, item):
        return bool(protected.get((sid, item)))

    def asked(s):
        return any((s["id"], i) in jd_protected for i in s["items"])

    def relevance(s):
        return sum(jd_scores.get((s["id"], i), 0.0) for i in s["items"])

    droppable = [s for s in skills if s["id"] not in sel.always_keep and not asked(s)]
    for s in sorted(droppable, key=lambda s: (relevance(s), -skills.index(s))):
        if skill_block_lines(skills, settings) <= cap or len(skills) <= sel.min_categories:
            break
        skills.remove(s)
        removed_tools += [i for i in s["items"] if paired(s["id"], i)]
        notes.append(f"Skill category '{s['label']}' dropped to keep the Skills block within {cap} lines "
                     f"(the JD does not ask for it).")

    def cheapest_cut(s):
        """The fewest least-relevant items the JD does not ask for whose removal saves a line, and
        their cost: (most relevant item removed, bullet-named tools removed, items removed)."""
        cands = [i for i in reversed(s["items"]) if (s["id"], i) not in jd_protected]
        cands.sort(key=lambda i: (paired(s["id"], i), jd_scores.get((s["id"], i), 0.0)))   # stable on ties
        before, gone = skill_lines(s["label"], s["items"], settings), []
        for i in cands:
            gone.append(i)
            rest = [x for x in s["items"] if x not in gone]
            if rest and skill_lines(s["label"], rest, settings) < before:
                return gone, (sum(paired(s["id"], x) for x in gone),
                              max(jd_scores.get((s["id"], x), 0.0) for x in gone), len(gone))
        return None

    trimmed: dict[str, list[str]] = {}
    while skill_block_lines(skills, settings) > cap:
        cuts = [(c[1], skills.index(s), s, c[0]) for s in skills if (c := cheapest_cut(s))]
        if not cuts:
            break
        _, _, s, gone = min(cuts, key=lambda c: (c[0], -c[1]))
        s["items"] = [x for x in s["items"] if x not in gone]
        removed_tools += [x for x in gone if paired(s["id"], x)]
        trimmed.setdefault(s["label"], []).extend(gone)
    for label, gone in trimmed.items():
        notes.append(f"'{label}': dropped {', '.join(gone)} to keep the Skills block within {cap} lines.")
    if removed_tools:
        notes.append(f"Left out of Skills to keep the block within {cap} lines, though a shown bullet names "
                     f"them: {', '.join(removed_tools)}.")
        if info is not None:
            info.setdefault("cap_removed", []).extend(removed_tools)
    end_lines = skill_block_lines(skills, settings)
    notes.append(f"Skills block: {start_lines} lines -> {end_lines} (cap {cap} lines).")
    if end_lines > cap:
        notes.append(f"The Skills block is still {end_lines} lines (cap {cap}): no remaining category can be "
                     f"dropped and no line can be saved without removing items the JD asks for.")
        if info is not None:
            info["cap_missed"] = end_lines
    floor = math.ceil(sel.min_ratio * sum(len(master_sk[s["id"]]["items"]) for s in skills))
    if trimmed and sum(len(s["items"]) for s in skills) < floor:
        notes.append(f"Fewer than {sel.min_ratio:.0%} of the items in the kept categories remain, to keep "
                     f"the Skills block within {cap} lines.")
        if info is not None:
            info["ratio_waived"] = True


def approved_skills(master: dict, ai_skills: list[dict], sel: Selection, shown_texts: list[str],
                    notes: list[str], approved: dict[str, list[str]], info: dict | None = None
                    ) -> tuple[list[dict], list[list[str]]]:
    """Skills after the skills review: exactly the approved items. The AI's answer only sets the
    order (its categories and items first, then the rest in master order). Nothing excluded
    comes back, not even a tool a shown bullet names, and nothing approved is trimmed for the
    line cap; a cap that is missed is reported."""
    from .build import Settings
    from .measure import skill_block_lines
    master_sk = {s["id"]: s for s in master.get("skills", [])}
    ai_order = [s for s in ai_skills if s["id"] in approved]
    ids = list(dict.fromkeys([s["id"] for s in ai_order] + [s["id"] for s in master.get("skills", [])
                                                            if s["id"] in approved]))
    skills = []
    for sid in ids:
        ai_items = next((s["items"] for s in ai_order if s["id"] == sid), [])
        items = list(dict.fromkeys([i for i in ai_items if i in approved[sid]] + list(approved[sid])))
        skills.append({"id": sid, "label": master_sk[sid]["label"], "items": items})
    cap = int(sel.max_skill_lines or 0)
    n = skill_block_lines(skills, Settings())
    if cap and n > cap:
        notes.append(f"The Skills block is about {n} lines (cap {cap}): every approved item is kept.")
        if info is not None:
            info["cap_missed"] = n
    shown = {(s["id"], i) for s in skills for i in s["items"]}
    paired = protected_items(master, shown_texts, skills)
    return skills, [list(k) for k in paired if k in shown]


def build_skills(master: dict, ai_skills: list[dict], sel: Selection, shown_texts: list[str],
                 notes: list[str], jd_protected: dict | None = None,
                 jd_scores: dict | None = None, info: dict | None = None,
                 approved: dict[str, list[str]] | None = None) -> tuple[list[dict], list[list[str]]]:
    """Spec 7.3: category limit, always-keep, pairing rule, JD protection, the items ratio,
    two lines per category, and the line cap on the whole block. jd_protected: (sid, item) ->
    JD requirements it covers; those items are kept like paired tools (restored in kept
    categories, never trimmed). jd_scores: each item's JD relevance; trimming drops the least
    relevant unprotected items first. info, if given, gets "ratio_waived" when the line cap
    left fewer items than min_items_kept_ratio.
    Returns (skills, protected [sid, item] pairs)."""
    from .build import Settings
    from .measure import skill_lines
    master_sk = {s["id"]: s for s in master.get("skills", [])}
    if approved is not None:
        return approved_skills(master, ai_skills, sel, shown_texts, notes, approved, info)
    skills = [{"id": s["id"], "label": s["label"], "items": list(s["items"])} for s in ai_skills]
    protected = protected_items(master, shown_texts, skills)

    def cat(sid):
        return next((s for s in skills if s["id"] == sid), None)

    for sid in sel.always_keep:
        if cat(sid) is None:
            skills.append({"id": sid, "label": master_sk[sid]["label"], "items": list(master_sk[sid]["items"])})
            notes.append(f"Skill category '{master_sk[sid]['label']}' restored (always kept).")
    for (sid, item), why in protected.items():
        s = cat(sid)
        if s is None:
            s = {"id": sid, "label": master_sk[sid]["label"], "items": []}
            skills.append(s)
        if item not in s["items"]:
            s["items"].append(item)
            notes.append(f"V15: skill '{item}' restored in '{s['label']}' because a shown bullet names "
                         f"{', '.join(dict.fromkeys(why))}.")
    jd_scores = jd_scores or {}
    for (sid, item), why in (jd_protected or {}).items():
        s = cat(sid)
        if s is None:                      # the JD alone never brings back a whole category
            continue
        if (sid, item) not in protected:
            protected[(sid, item)] = []
        if item not in s["items"]:
            s["items"].append(item)
            notes.append(f"Skill '{item}' restored in '{s['label']}' because the JD asks for "
                         f"{', '.join(dict.fromkeys(why))}.")

    def has_protected(s):
        return any((s["id"], i) in protected for i in s["items"])

    # Category limit: drop the least relevant categories that are not always kept or protected
    if len(skills) > sel.max_categories:
        for s in reversed(list(skills)):
            if len(skills) <= sel.max_categories:
                break
            if s["id"] in sel.always_keep or has_protected(s):
                continue
            skills.remove(s)
            notes.append(f"V15: skill category '{s['label']}' dropped to keep at most {sel.max_categories}.")
        if len(skills) > sel.max_categories:
            notes.append(f"{len(skills)} skill categories kept (limit {sel.max_categories}) because each "
                         f"one holds a tool named in a shown bullet.")

    def floor():
        return math.ceil(sel.min_ratio * sum(len(master_sk[s["id"]]["items"]) for s in skills))

    def total():
        return sum(len(s["items"]) for s in skills)

    start = Settings()

    def lines(s, extra=()):
        return skill_lines(s["label"], s["items"] + list(extra), start)

    # Items ratio: restore master items in kept categories, first ones that keep two lines
    if total() < floor():
        before = total()
        for respect_lines in (True, False):
            for s in skills:
                for item in master_sk[s["id"]]["items"]:
                    if total() >= floor():
                        break
                    if item in s["items"] or (respect_lines and lines(s, [item]) > 2):
                        continue
                    s["items"].append(item)
        notes.append(f"Skill items restored from {before} to {total()} to keep {sel.min_ratio:.0%} of the "
                     f"items in the kept categories.")
    # Two lines per category: drop least relevant unprotected items while the ratio allows
    for s in skills:
        trimmed = []
        while lines(s) > 2 and total() > floor():
            cand = [i for i in reversed(s["items"]) if (s["id"], i) not in protected]
            if not cand:
                break
            drop = min(cand, key=lambda i: jd_scores.get((s["id"], i), 0.0))   # stable: last-ranked on ties
            s["items"].remove(drop)
            trimmed.append(drop)
        if trimmed:
            notes.append(f"'{s['label']}': dropped {', '.join(trimmed)} to fit in two lines.")
    over = [s["label"] for s in skills if lines(s) > 2]
    if over:
        notes.append("Skill lines longer than two lines (the items ratio or pairing rule keeps them): "
                     + ", ".join(over))
    cap_skill_block(skills, master_sk, sel, protected, jd_protected or {}, jd_scores, start, notes, info)
    shown = {(s["id"], i) for s in skills for i in s["items"]}
    # pairing rule only; a tool the line cap left out is reported as such, not checked as missing
    return skills, [list(k) for k, why in protected.items() if why and k in shown]


def build_plan(master: dict, ai: AIResult, summary_mode: str, jd: str = "",
               sel: Selection | None = None, approved: dict[str, list[str]] | None = None) -> dict:
    """Assemble the content to render. Fixed fields are copied from the master. approved: the
    skill items approved in the skills review, shown exactly (the AI only orders them)."""
    notes = ai.notes
    sel = sel or make_selection(master, {})
    plan = {
        "header": list(master["header"]),
        "header_links": [dict(x) for x in master.get("header_links", [])],
        "headings": dict(master.get("layout", {}).get("headings", {})),
        "summary": list(ai.summary),
        "summary_mode": summary_mode,
        "experience": [], "projects": [],
        "certifications": list(master.get("certifications", [])),
        "education": list(master.get("education", [])),
        "education_bold": list(master.get("layout", {}).get("education_bold", [])),
        "other_sections": copy.deepcopy(master.get("other_sections", [])),
        "selection": sel,
        "project_display_names": dict(sel.display_names),
        "project_labels": dict(sel.labels),
        "skill_master_counts": {s["id"]: len(s["items"]) for s in master.get("skills", [])},
    }

    def row(b, pos):
        a = ai.bullets.get(b["id"]) or _fallback(b["text"], 99, "")
        return {"id": b["id"], "text": a["text"], "bold": list(a.get("bold") or []), "action": a["action"],
                "rank": a["rank"], "pos": pos, "reason": a.get("reason", ""),
                "merged_from": list(a.get("merged_from") or []), "master": b["text"],
                "critic": a.get("critic", "")}

    # Experience: exactly N bullets per job (spec 7.1)
    for e in master.get("experience", []):
        entry = {k: copy.deepcopy(v) for k, v in e.items() if k != "bullets"}
        want = sel.exp_counts.get(e["id"], len(e["bullets"]))
        rows = [row(b, i) for i, b in enumerate(e["bullets"])]
        consumed = {m for r in rows for m in r["merged_from"]}
        live = sorted([r for r in rows if r["id"] not in consumed], key=lambda r: (r["rank"], r["pos"]))
        merged_away = [r for r in rows if r["id"] in consumed]
        if len(live) < want:            # too many merges: put merged-away bullets back as master text
            for r in merged_away[: want - len(live)]:
                live.append({**r, "text": r["master"], "action": "fallback", "bold": []})
                notes.append(f"{e['id']}: {r['id']} restored so the job shows exactly {want} bullets.")
        if len(live) > want:
            notes.append(f"{e['id']}: lowest-ranked {', '.join(r['id'] for r in live[want:])} not shown "
                         f"(the job shows {want} bullets).")
        entry["bullets"] = live[:want]
        plan["experience"].append(entry)

    # Projects: exactly the chosen set, up to max_bullets each (spec 7.2)
    for e in master.get("projects", []):
        entry = {k: copy.deepcopy(v) for k, v in e.items() if k != "bullets"}
        by_id = {b["id"]: b for b in e["bullets"]}
        ids = [i for i in ai.project_bullets.get(e["id"], []) if i in by_id] or list(by_id)
        entry["bullets"] = [row(by_id[i], n) for n, i in enumerate(ids[: sel.max_project_bullets])]
        entry["rank"] = project_rank(e["id"], ai.project_ranks, sel)   # fitting drops the highest first
        entry["rank_reason"] = ai.project_reasons.get(e["id"], "")
        entry["required"] = e["id"] in sel.required
        entry["preferred"] = e["id"] in sel.preferred
        entry["rank_last"] = e["id"] in sel.rank_last
        plan["projects"].append(entry)
    gaps = {}
    if ai.job is not None:
        gaps = gap_proofs(plan["projects"], ai.job.requirements, ai.jd_match or JDMatcher(),
                          [b["text"] for e in plan["experience"] for b in e["bullets"]])
    chosen = ai.project_choice or choose_projects(master, ai.project_ranks, sel, gaps)
    for entry in plan["projects"]:
        entry["proves_gaps"] = list(gaps.get(entry["id"], []))
        entry["selected"] = entry["id"] in chosen
        entry["drop_reason"] = "" if entry["selected"] else "not among the top-ranked projects for this JD"
    plan["projects"] = order_projects(plan["projects"])

    fix_verb_repetition(plan, notes)
    jd_protected, jd_scores = None, None
    if ai.job is not None:
        jd_protected, jd_scores = skill_relevance(master, ai.job.requirements, ai.jd_match or JDMatcher(),
                                                  ai.skills)
    info: dict = {}
    plan["skills"], plan["protected_skills"] = build_skills(
        master, ai.skills, sel, [b["text"] for b in shown_bullets(plan)], notes, jd_protected, jd_scores, info,
        approved=approved)
    plan["skills_approved"] = approved is not None
    plan["skill_ratio_waived"] = bool(info.get("ratio_waived"))
    plan["skill_cap_missed"] = bool(info.get("cap_missed"))         # best effort: JD-asked items kept
    plan["skill_cap_removed"] = list(info.get("cap_removed") or [])
    final = {(x["id"], i) for x in plan["skills"] for i in x["items"]}
    plan["jd_protected_skills"] = [[sid, item, list(dict.fromkeys(why))]
                                   for (sid, item), why in (jd_protected or {}).items() if (sid, item) in final]
    if ai.job is not None:
        names = BoldNames.from_master(master, ai.job.requirements, (ai.jd_match or JDMatcher()).truth)
        notes.extend(prefer_specific_bold(plan, ai.job.requirements, jd or ai.job.text, ai.jd_match or JDMatcher(),
                                          names))
    notes.extend(strip_excess_bold(plan, ai.jd_match))
    return plan


def shown_bullets(plan: dict) -> list[dict]:
    out = [b for e in plan["experience"] for b in e["bullets"]]
    out += [b for p in plan["projects"] if p.get("selected", True) for b in p["bullets"]]
    return out


def fix_verb_repetition(plan: dict, notes: list[str]) -> None:
    """Spec 8.1: when a verb starts a third bullet, the lowest-ranked one gets an approved
    equal-strength synonym."""
    bullets = shown_bullets(plan)
    counts = Counter(first_verb(b["text"]) for b in bullets)
    for verb, n in list(counts.items()):
        if not verb or n <= 2:
            continue
        users = sorted([b for b in bullets if first_verb(b["text"]) == verb],
                       key=lambda b: (b["rank"], b["pos"]), reverse=True)
        for b in users[: n - 2]:
            syn = synonym_for(verb, {v for v, c in counts.items() if c >= 2})
            if not syn:
                notes.append(f"V17: '{verb}' starts {n} bullets and has no approved synonym; reword one "
                             f"in the master ({b['id']}).")
                break
            rest = b["text"].split(" ")[len(verb.split()):]
            b["text"] = " ".join([syn[0].upper() + syn[1:]] + rest)
            if b["action"] in ("keep", "fallback"):
                b["action"] = "light_edit"
            b["bold"] = [t for t in b["bold"] if find_whole(t, b["text"]) >= 0]
            counts[verb] -= 1
            counts[syn] += 1
            notes.append(f"V17: {b['id']} starts with '{syn}' instead of '{verb}' (used more than twice).")


def order_projects(projects: list[dict]) -> list[dict]:
    """Selected projects by JD relevance; a required project is never last (spec 7.2)."""
    sel = sorted([p for p in projects if p["selected"]], key=lambda p: (p["rank"], pid_num(p["id"])))
    if len(sel) > 1 and sel[-1]["required"]:
        for i in range(len(sel) - 2, -1, -1):
            if not sel[i]["required"]:
                sel.append(sel.pop(i))
                break
    rest = [p for p in projects if not p["selected"]]
    return sel + rest


def _bold_tier(term: str, requirements: dict | None, matcher: JDMatcher | None) -> int:
    """0: a required skill specific to the role; 1: another term; 2: a basic protocol."""
    if matcher is not None and matcher.is_basic(term):
        return 2
    req = (requirements or {}).get("required_skills") or []
    if matcher is not None and any(matcher.score(r, term) > 0 for r in req):
        return 0
    return 1


def prefer_specific_bold(plan: dict, requirements: dict | None, jd: str, matcher: JDMatcher,
                         names: BoldNames | None = None) -> list[str]:
    """Spec 11: in each bullet that has bold, prefer the JD's required skills most specific to
    the role over basic protocols. Keeps the bullet's number of bold terms; only terms that
    pass V16 (a whole word in the bullet, in the JD) are used, and a bullet with no bold gets none."""
    notes = []
    req = list((requirements or {}).get("required_skills") or [])
    for b in shown_bullets(plan):
        if names is not None:              # only skill and tool names, never generic duty words
            b["bold"] = [t for t in b["bold"] if names.allows(t)]
        if not b["bold"]:
            continue
        cands = list(dict.fromkeys(b["bold"] + [r for r in req if find_whole(r, b["text"]) >= 0]))
        cands = [t for t in cands if not check_bold([t], b["text"], jd, names)]
        if not cands:
            continue

        def key(t):
            pos = find_whole(t, b["text"])
            return (_bold_tier(t, requirements, matcher), pos if pos >= 0 else 10 ** 6)
        best = sorted(cands, key=key)[: len(b["bold"])]
        if [key(t)[0] for t in best] < sorted(key(t)[0] for t in b["bold"]):
            notes.append(f"{b['id']}: bold {', '.join(b['bold'])} -> {', '.join(best)} (role-specific "
                         f"skills before basic protocols).")
            b["bold"] = best
    return notes


def strip_excess_bold(plan: dict, matcher: JDMatcher | None = None) -> list[str]:
    """Spec 11: about half of shown bullets or fewer get bold. Strip first from bullets whose
    bold is only basic protocols, then from the least relevant."""
    notes = []
    items = shown_bullets(plan)
    bolded = [b for b in items if b["bold"]]
    limit = len(items) // 2

    def basic_only(b):
        return matcher is not None and all(matcher.is_basic(t) for t in b["bold"])
    if len(bolded) > limit:
        for b in sorted(bolded, key=lambda b: (not basic_only(b), -b["rank"], b["pos"]))[: len(bolded) - limit]:
            b["bold"] = []
            notes.append(f"{b['id']}: bold removed to keep bold to about half the bullets.")
    return notes
