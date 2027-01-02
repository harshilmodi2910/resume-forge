"""Reports saved next to the output files (resume_forge_spec.md Section 13)."""
from __future__ import annotations

import difflib
from pathlib import Path

from .added_skills import line as added_line, names, without
from .fit import page_limit
from .selection import project_head
from .textutil import pages_said


def _section(L: list[str], title: str, items) -> None:
    L.append(f"## {title}")
    items = [x for x in (items or []) if str(x).strip()]
    L.extend(f"- {x}" for x in items) if items else L.append("- none")
    L.append("")


def provider_lines(ai, cfg) -> list[str]:
    """Which provider and model handled each step, and any fallbacks (spec 5.4)."""
    from .llm import chain
    L = ["## AI providers"]
    for step in ("extraction", "tailoring", "critic"):
        calls = [c for c in ai.provider_log if c["step"] == step]
        order = " -> ".join(p["name"] for p in chain(cfg, step))
        if not calls:
            why = ai.critic_status if step == "critic" else "not called"
            L.append(f"- {step.capitalize()} ({order}): {why or 'not called'}")
            continue
        L.append(f"- {step.capitalize()} ({order}):")
        for c in calls:
            if c.get("model") == "pasted":
                L.append(f"  - Content from {c['provider']}, pasted. No AI was asked here.")
                continue
            who = f"`{c['provider']}` (`{c['model']}`)" if c["provider"] else "no provider answered"
            line = f"  - Call {c['call']}: {who}"
            if c.get("cached"):
                line += " (from cache)"
            if (a := c.get("agent") or {}).get("finished"):
                line += f"; agent, {_count(a['turns'], 'turn')}, {a['ended']}"
            if c["failed"]:
                line += "; fell back after: " + "; ".join(c["failed"])
            if c.get("notes"):
                line += "; " + "; ".join(c["notes"])
            L.append(line)
    L.append("")
    return L


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def job_lines(job) -> list[str]:
    """The Job description section: cleaning counts, the filtered requirements, and what
    code dropped from the extraction answer and why (M5, H4)."""
    c, r = job.clean, job.requirements
    L = ["## Job description",
         f"- Hidden text removed: {c.hidden_removed} characters (HTML comments, scripts, styles, hidden "
         f"elements, tags, zero-width characters)",
         f"- Contact details removed: {_count(len(c.emails), 'email')}, {_count(len(c.phones), 'phone number')}, "
         f"{_count(len(c.links), 'link')}",
         "- The tailoring call got only the requirements below, never the posting text.",
         f"- Role title: {r['role_title'] or 'not stated'}",
         f"- Company: {r['company'] or 'not stated'}",
         f"- Required skills: {', '.join(r['required_skills']) or 'none kept'}",
         f"- Preferred skills: {', '.join(r['preferred_skills']) or 'none kept'}",
         f"- Duties: {'; '.join(r['duties']) or 'none kept'}",
         f"- Years of experience: {r['years_required'] or 'not stated'}",
         f"- Degree: {r['degree'] or 'not stated'}",
         f"- Clearance: {r['clearance'] or 'not stated'}",
         f"- Citizenship required: {'yes' if r['citizenship_required'] else 'not stated'}",
         f"- Work setup: {r['work_setup'] or 'not stated'}",
         ""]
    _section(L, "Added by code (skills the JD names that the extraction missed)",
             getattr(job, "added", None) or ["nothing"])
    _section(L, "Dropped from the extracted requirements", job.dropped or ["nothing"])
    return L


def kept_reasons(paired: dict, jd: dict) -> list[str]:
    """Why skill items were protected: a shown bullet names them (pairing rule), or the JD asks
    for them. An item kept for both reasons is listed under the pairing rule."""
    L = []
    if paired:
        L.append("Kept because a shown bullet names them: " + ", ".join(item for _, item in paired))
    only_jd = [(k, why) for k, why in jd.items() if k not in paired]
    if only_jd:
        L.append("Kept because the JD asks for them: "
                 + ", ".join(f"{item} ({', '.join(why)})" for (_, item), why in only_jd))
    return L


def _project_texts(p: dict) -> list[str]:
    return [t for t in (p.get("name", ""), p.get("context", "")) if t]


def requirement_lines(plan: dict, master: dict, ai) -> list[str]:
    """Every JD requirement in one of three groups, matched by code (listed names, requirement
    categories): on this resume, in the master but not shown, or missing."""
    from .jdmatch import JDMatcher, requirement_groups
    plan = without(plan)                    # a skill you added is still missing from your master
    shown = [i for s in plan["skills"] for i in s["items"]] + [s["label"] for s in plan["skills"]]
    shown += [t for p in plan["projects"] if p.get("selected") for t in _project_texts(p)]
    shown += list(plan.get("certifications", []))
    long_shown = [b["text"] for e in plan["experience"] for b in e["bullets"]]
    long_shown += [b["text"] for p in plan["projects"] if p.get("selected") for b in p["bullets"]]
    long_shown += list(plan.get("summary", []))
    short_master = [i for s in master.get("skills", []) for i in s["items"]] + \
                   [s["label"] for s in master.get("skills", [])]
    short_master += [t for p in master.get("projects", []) for t in _project_texts(p)]
    short_master += list(master.get("certifications", []))
    long_master = [b["text"] for e in master.get("experience", []) + master.get("projects", [])
                   for b in e["bullets"]]
    long_master += [x["text"] if isinstance(x, dict) else str(x) for x in master.get("summary", [])]
    long_master += [str(x) for x in master.get("education", [])]
    g = requirement_groups(ai.job.requirements if ai.job else {}, shown, short_master,
                           ai.jd_match or JDMatcher(), long_shown, long_master)
    L: list[str] = []
    _section(L, f"JD requirements shown on this resume ({len(g['shown'])})",
             [f"{r} (as: {t})" if r.lower() != t.lower() else r for r, t in g["shown"]])
    _section(L, f"JD requirements in your master but not shown ({len(g['master'])})",
             [f"{r} (as: {t})" if r.lower() != t.lower() else r for r, t in g["master"]])
    _section(L, f"JD requirements missing from your master ({len(g['missing'])})", g["missing"])
    return L


def repair_lines(ai) -> list[str]:
    """Problems in the AI answer that code fixed itself, without asking the AI again."""
    L: list[str] = []
    _section(L, "Repaired by code (no retry)", getattr(ai, "repairs", None))
    return L


def fallback_ids(plan: dict) -> list[str]:
    """Shown bullets that use the master text because the AI version was rejected."""
    out = [b["id"] for e in plan["experience"] for b in e["bullets"] if b.get("action") == "fallback"]
    out += [b["id"] for p in plan["projects"] if p.get("selected", True)
            for b in p["bullets"] if b.get("action") == "fallback"]
    return out


def _rank_text(p: dict) -> tuple[str, str]:
    """(rank wording, reason) for a project. A projects.rank_last entry says so instead of a
    large rank number, and the code's "ranked last" reason is not repeated."""
    reason = p.get("rank_reason") or ""
    if p.get("rank_last"):
        return "ranked last by config", "" if reason.startswith("not ranked by the AI") else reason
    return f"AI rank {p.get('rank', '-')}", reason


def project_lines(plan: dict) -> list[str]:
    """The Projects section of report.md: each shown project and why, then those not shown."""
    out = []
    shown = [p for p in plan["projects"] if p.get("selected", True) and p["bullets"]]
    for n, p in enumerate(shown, 1):
        tag = " (required)" if p.get("required") else " (preferred)" if p.get("preferred") else ""
        rank, reason = _rank_text(p)
        why = f": {reason}" if reason else ""
        if p.get("proves_gaps") and not tag:
            why = (f"; ranked first among optional projects: proves {', '.join(p['proves_gaps'])}, "
                   f"which no shown job bullet proves{why.replace(': ', '; AI: ', 1)}")
        out.append(f"{n}. {project_head(p['name'])}{tag}, {rank}{why}")
    for p in plan["projects"]:
        if not p.get("selected", True):
            rank, reason = _rank_text(p)
            why = f" ({reason})" if reason else ""
            out.append(f"Not shown: {project_head(p['name'])}, {rank}: {p.get('drop_reason') or 'not selected'}{why}")
    return out


def write_report(path: Path, *, fit, ai, master, cfg, summary_mode, check_problems, check_notes,
                 converter_name, other_notes, score_lines=None, review_lines=None,
                 improve_lines=None, status="") -> Path:
    """13.1 report.md."""
    s = fit.settings
    plan = fit.plan
    L = [f"# Resume report: {fit.docx.stem}", ""]
    if status:
        L.append(f"- Status: {status}")
    if names(plan):
        L.append(f"- {added_line(names(plan))}")
    L.append(f"- Tailoring attempts: {ai.attempts}; critic pass: {ai.critic_status or 'off'}")
    L.append(f"- Pages: {fit.pages} (about {fit.length} pages of content)"
             + ("" if fit.fits else f"  **(does not fit in {pages_said(page_limit(cfg))})**"))
    L.append(f"- PDF and page counting: {converter_name}")
    L.append(f"- Summary: {summary_mode}" + (" (dropped to fit)" if fit.summary_dropped else ""))
    L.append("- Before sending, read the diff file next to this report: it shows every bullet's master "
             "and final text.")
    L.append("")
    L.extend(score_lines or [])
    L.extend(improve_lines or [])
    L.extend(review_lines or [])

    L.extend(provider_lines(ai, cfg))

    L.append("## Final settings")
    L.append("- Font: Calibri, black, single line spacing")
    L.append(f"- Sizes: name {s.name} pt, contact {s.contact} pt, section headings {s.heading} pt, "
             f"body (entry lines, sublines, bullets, skills) {s.body} pt")
    L.append(f"- Margins: {s.margin} in left and right, {s.top_bottom} in top and bottom")
    L.append(f"- Space before section headings: {s.heading_before} pt (after: {s.heading_after} pt)")
    L.append(f"- Space before entry lines: {s.entry_before} pt (first entry under a heading: 0 pt)")
    L.append(f"- Space after bullets and skill lines: {s.bullet_after} pt; after company/school lines: "
             f"{s.sub_after} pt")
    L.append("- Fitting steps: " + ("; ".join(fit.log) if fit.log else "none"))
    L.append("")

    L.extend(job_lines(ai.job))
    L.extend(requirement_lines(plan, master, ai))

    # Skills
    master_sk = {x["id"]: x for x in master.get("skills", [])}
    shown = {x["id"]: x for x in plan["skills"]}
    sk_lines = [f"Kept ({len(shown)}): " + ", ".join(x["label"] for x in plan["skills"])]
    dropped_cats = [m["label"] for sid, m in master_sk.items() if sid not in shown]
    sk_lines.append("Categories dropped: " + (", ".join(dropped_cats) or "none")
                    + (f" (dropped to fit: {', '.join(fit.skills_dropped)})" if fit.skills_dropped else ""))
    for sid, x in shown.items():
        gone = [i for i in master_sk.get(sid, {"items": []})["items"] if i not in x["items"]]
        if gone:
            sk_lines.append(f"Items dropped from {x['label']}: {', '.join(gone)}")
    sk_lines += kept_reasons({tuple(k): [] for k in plan.get("protected_skills", [])},
                             {(sid, item): why for sid, item, why in plan.get("jd_protected_skills", [])})
    _section(L, "Skills", sk_lines)

    _section(L, "Projects", project_lines(plan))

    _section(L, "Experience", [f"{job['title']}: {len(job['bullets'])} bullets" for job in plan["experience"]])

    vf = []
    for n, fails in enumerate(ai.attempt_failures, 1):
        what = "full answer" if n == 1 else "retry of the failed items only"
        vf.append(f"Attempt {n} ({what}): " + ("passed" if not fails else f"{len(fails)} failure(s)"))
        vf.extend(f"  {f}" for f in fails)
    _section(L, "Validator failures (after code repairs)", vf)
    L.extend(repair_lines(ai))
    fb = fallback_ids(plan)
    _section(L, f"Bullets that use your master text ({len(fb)})", fb)
    _section(L, "Fallbacks and fixes", list(ai.notes) + list(other_notes))
    _section(L, "Critic pass flags", ai.critic_flags)
    _section(L, "Suggestions (real numbers you could add to the master)", ai.meta.get("suggestions"))
    _section(L, "Instructions found in the JD and ignored", ai.meta.get("ignored"))
    _section(L, "Final document checks", (check_problems or ["all passed"]) + list(check_notes))
    others = [o["heading"] for o in master.get("other_sections", [])]
    if others:
        _section(L, "Other sections kept as is", others)
    path.write_text("\n".join(L), encoding="utf-8")
    return path


def diff_words(old: str, new: str) -> list[tuple[str, str]]:
    """The change from old to new, word by word: ("same" | "removed" | "added", words)."""
    a, b = old.split(), new.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes():
        if op == "equal":
            out.append(("same", " ".join(b[j1:j2])))
        if op in ("delete", "replace"):
            out.append(("removed", " ".join(a[i1:i2])))
        if op in ("insert", "replace"):
            out.append(("added", " ".join(b[j1:j2])))
    return out


def marked_diff(old: str, new: str) -> str:
    """The new text with removed words as ~~struck~~ and added words in **bold**."""
    mark = {"same": "", "removed": "~~", "added": "**"}
    return " ".join(f"{mark[kind]}{words}{mark[kind]}" for kind, words in diff_words(old, new))


def change_groups(plan: dict) -> list[tuple[str, list[dict]]]:
    """Every shown bullet by job and project, with its master text and what happened to it."""
    groups = [(job["title"], job["bullets"]) for job in plan.get("experience", [])]
    groups += [(project_head(p["name"]), p["bullets"]) for p in plan.get("projects", [])
               if p.get("selected", True) and p["bullets"]]
    out = []
    for title, bullets in groups:
        rows = []
        for b in bullets:
            master, action = b.get("master", b["text"]), b.get("action", "keep")
            if action == "keep" and b["text"] != master:
                action = "light_edit"
            rows.append({"id": b["id"], "action": action, "master": master, "text": b["text"],
                         "merged_from": b.get("merged_from") or [], "critic": b.get("critic") or ""})
        out.append((title, rows))
    return out


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def write_diff(path: Path, plan: dict) -> Path:
    """13.2 diff.md: master and final text side by side for every bullet in the output."""
    L = [f"# Bullet changes: {path.stem.removesuffix('_diff')}", "",
         "Removed words are ~~struck through~~, added words are **bold**. "
         "Actions: keep, light_edit, merge, fallback (AI version rejected, master text used), "
         "improved (improvement loop: a wording fix kept because it raised Layer A and passed every "
         "truth check).", ""]
    counts: dict[str, int] = {}
    body: list[str] = []
    for title, rows in change_groups(plan):
        body += [f"## {title}", "", "| Id | Action | Master | Final |", "|---|---|---|---|"]
        for r in rows:
            master, action = r["master"], r["action"]
            counts[action] = counts.get(action, 0) + 1
            final = r["text"] if r["text"] == master else marked_diff(master, r["text"])
            if r["merged_from"]:
                action += " (from " + ", ".join(r["merged_from"]) + ")"
            if r["critic"]:
                action += f" (critic: {r['critic']})"
            body.append(f"| {r['id']} | {action} | {_cell(master)} | {_cell(final)} |")
        body.append("")
    L.append("Totals: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    L.append("")
    path.write_text("\n".join(L + body), encoding="utf-8")
    return path
