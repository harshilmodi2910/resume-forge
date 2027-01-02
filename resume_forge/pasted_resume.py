"""Just want file: a resume written in an AI chat, built as it is. Code only: no AI ever sees it.

read() takes the text apart and never guesses: a line it can't read is a problem that names the line. make_plan() adds what
always comes from the master (header, certifications, education). make_files() fits it to the page limit and drops nothing. check()
compares it with the master, and pasted_score.py scores it; neither changes or stops anything."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from . import fit
from .build import MAX_FONT_STEP, Settings, author_from_header, build_docx
from .convert import skill_atoms
from .rules import BULLET_WORDS, first_verb, marks_in
from .scoring.match import MONTHS
from .selection import approved_names, name_parts, project_head
from .textutil import clean_line, split_top_level

LABEL = "Just want file"
MARK = "Content from AI chat (Just want file), not source-checked"         # entries from before the check and the scores
MAX_TEXT = 60_000
FACTS = ("V3", "V4", "V5", "V6", "V7", "V12", "V18", "V19")      # the bullet checks about truth. The others are rules for how the AI may edit
CLOSE = 0.4                 # below this, no master bullet is close enough to compare with

HEADINGS = {"summary": "Summary", "professional summary": "Summary", "skills": "Skills", "technical skills": "Skills",
            "experience": "Experience", "professional experience": "Experience", "work experience": "Experience", "projects": "Projects"}
FROM_MASTER = {"certifications", "certification", "education", "contact", "contact information"}
_BULLET = re.compile(r"[-*\u2022\u25cf\u25aa]\s+(.+)")
_DOMAIN = r"(?:[\w-]+\.)+[a-z]{2,}"
_LINK = re.compile(rf"(?:https?://\S+|{_DOMAIN}(?:/\S*)?)", re.I)
_SURE_LINK = re.compile(rf"(?:https?://\S+|www\.\S+|{_DOMAIN}/\S*|(?:[\w-]+\.)+(?:com|org|net|dev|app|edu))", re.I)   # not "Node.js"
_MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\((\S+?)\)")


@dataclass
class Problem:
    number: int             # of the line, 0 for the whole text
    section: str
    text: str
    why: str


class PasteError(ValueError):
    def __init__(self, problems: list[Problem]):
        super().__init__("; ".join(f"Line {p.number}: {p.why}" if p.number else p.why for p in problems))
        self.problems = problems


@dataclass
class Pasted:
    summary: list[dict] = field(default_factory=list)           # {"text", "spans"}: spans are the bold parts
    skills: list[dict] = field(default_factory=list)            # {"label", "items"}
    experience: list[dict] = field(default_factory=list)        # {"title", "company", "location", "dates", "bullets"}
    projects: list[dict] = field(default_factory=list)          # {"name", "context", "url", "bullets"}
    ignored: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ reading

def _marked(text: str) -> dict:
    """The text without ** and where its bold parts are."""
    parts = text.split("**")
    if len(parts) % 2 == 0:
        raise ValueError("A ** has no partner, so it is not clear what is bold.")
    out, spans = "", []
    for n, part in enumerate(parts):
        if n % 2 and part:
            spans.append([len(out), len(out) + len(part)])
        out += part
    return {"text": out, "spans": spans}


def _parts(line: str) -> list[str]:
    return [x.strip() for x in _marked(line)["text"].split("|")]


def _skill(line: str) -> dict:
    m = _BULLET.fullmatch(line)
    label, colon, items = _marked(m[1] if m else line)["text"].partition(":")
    found = split_top_level(items)
    if not colon or not label.strip() or not found:
        raise ValueError("A skills line needs the form Category: item, item.")
    return {"label": label.strip(), "items": found}


def _job(line: str) -> dict:
    parts = _parts(line)
    if len(parts) == 1:
        raise ValueError("This is neither a job line (Title | Employer | Location | Dates) nor a bullet that starts with -.")
    if len(parts) != 4 or not all(parts):
        raise ValueError(f"A job needs 4 parts: Title | Employer | Location | Dates. This line has {sum(map(bool, parts))}.")
    return {**dict(zip(("title", "company", "location", "dates"), parts)), "bullets": []}


def _project(line: str) -> dict:
    parts = _parts(_MARKDOWN_LINK.sub(r"\1", line))
    if len(parts) > 3 or not parts[0]:
        raise ValueError("A project needs the form Name | label or tools | link.")
    if len(parts) == 1:
        raise ValueError("This is neither a project line (Name | label or tools | link) nor a bullet that starts with -.")
    context, url = parts[1], parts[2] if len(parts) == 3 else ""
    if len(parts) == 2 and _SURE_LINK.fullmatch(context):
        context, url = "", context
    if url and not _LINK.fullmatch(url):
        raise ValueError("The third part of a project line has to be a link.")
    return {"name": parts[0], "context": context, "url": url, "bullets": []}


def _heading(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip("#*:_ \t")).lower()


def read(text: str) -> Pasted:
    """PasteError names every line that can't be read."""
    out, problems = Pasted(), []
    section, entry, fenced, seen = "", None, False, {}
    if len(text) > MAX_TEXT:
        raise PasteError([Problem(0, "", "", f"This text is too long. A resume can have at most {MAX_TEXT:,} characters.")])

    def close() -> None:                        # a project without bullets would not be on the page
        if section == "Projects" and entry and not entry["bullets"] and entry.get("line"):
            problems.append(Problem(entry["line"], section, entry["said"], "This project has no bullets under it."))

    for number, raw in enumerate(text.splitlines(), 1):
        line = clean_line(raw).replace("\t", " ")
        if not line:
            continue
        if line.startswith("```"):
            fenced = not fenced
            if not fenced:                      # what follows the closing fence is the AI talking
                close()
                section, entry = "", None
            continue
        head = _heading(line)
        if head in HEADINGS or head in FROM_MASTER:
            close()
            section, entry = HEADINGS.get(head, ""), None
            if section in seen:
                problems.append(Problem(number, section, line, f"There is a second {section} section. The first is on line {seen[section]}."))
            elif section:
                seen[section] = number
            continue
        if not section:
            out.ignored.append(line)
            continue
        try:
            if section == "Summary":
                m = _BULLET.fullmatch(line)
                out.summary.append(_marked(m[1] if m else line))
            elif section == "Skills":
                out.skills.append(_skill(line))
            elif m := _BULLET.fullmatch(line):
                if entry is None:
                    raise ValueError(f"This bullet comes before any {'job' if section == 'Experience' else 'project'} line.")
                entry["bullets"].append(None)   # it has one, even if this one can't be read
                entry["bullets"][-1] = _marked(m[1])
            else:
                close()
                entry = {"bullets": []}         # so the bullets of a line that can't be read are not problems too
                if section == "Experience":
                    entry = _job(line)
                    out.experience.append(entry)
                else:
                    entry = {**_project(line), "line": number, "said": line}
                    out.projects.append(entry)
        except ValueError as e:
            problems.append(Problem(number, section, line, str(e)))
    close()
    found = {"Summary": out.summary, "Skills": out.skills, "Experience": out.experience, "Projects": out.projects}
    problems += [Problem(n, s, s.upper(), "This section is empty.") for s, n in seen.items() if not found[s] and not any(p.section == s for p in problems)]
    if not {"Skills", "Experience", "Projects"} & set(seen):
        problems.append(Problem(0, "", "", "No section was found. The text needs the lines SKILLS, EXPERIENCE and PROJECTS above its sections."))
    if problems:
        raise PasteError(sorted(problems, key=lambda p: p.number))
    for p in out.projects:
        del p["line"], p["said"]
    return out


# ------------------------------------------------------------------ the plan

def _same(a: str, b: str) -> bool:
    return " ".join(a.lower().split()) == " ".join(b.lower().split())


def _master_link(name: str, master: dict) -> str:
    """Where the master's project of this name links to. A similar name is not enough."""
    for p in master.get("projects") or []:
        if _same(name, p["name"]) or _same(name, project_head(p["name"])):
            return next((x.get("url") or x.get("text") or "" for x in p.get("links") or [] if not (x.get("url") or "").startswith("mailto:")), "")
    return ""


def _links(url: str) -> list[dict]:
    return [{"text": url, "url": url if re.match(r"https?://", url, re.I) else f"https://{url}"}] if url else []


def make_plan(pasted: Pasted, master: dict) -> dict:
    """What the resume builder needs. The builder sets the order of the sections."""
    layout = master.get("layout") or {}
    return {
        "header": list(master["header"]), "header_links": list(master.get("header_links") or []), "headings": dict(layout.get("headings") or {}),
        "summary": [x["text"] for x in pasted.summary], "summary_spans": [x["spans"] for x in pasted.summary],
        "skills": [{"id": f"s{n}", **s} for n, s in enumerate(pasted.skills, 1)],
        "experience": [{"id": f"job{n}", **e} for n, e in enumerate(pasted.experience, 1)],
        "projects": [{"id": f"project{n}", "name": p["name"], "context": p["context"], "links": _links(p["url"] or _master_link(p["name"], master)),
                      "bullets": p["bullets"], "selected": True} for n, p in enumerate(pasted.projects, 1)],
        "whole_project_lines": True,
        "certifications": list(master.get("certifications") or []), "education": list(master.get("education") or []),
        "education_bold": list(layout.get("education_bold") or [])}


# ------------------------------------------------------------------ the page limit

START = Settings(margin_tb=Settings().margin)       # the look of a tailored resume; the sides can shrink alone
LOOKS = [START]                                     # each one a small step tighter, in the order of the plan


def _steps(name: str, low: float, step: float) -> None:
    while getattr(LOOKS[-1], name) - step >= low - 1e-9:
        LOOKS.append(replace(LOOKS[-1], **{name: round(getattr(LOOKS[-1], name) - step, 2)}))


for _name, _low in (("bullet_after", 0.0), ("entry_before", 3.0), ("heading_before", 6.0)):
    _steps(_name, _low, 0.5)
_steps("margin", 0.5, 0.05)
_steps("margin_tb", 0.4, 0.05)
LOOKS += [replace(LOOKS[-1], font_step=n) for n in range(1, MAX_FONT_STEP + 1)]


def adjustments(s: Settings) -> list[str]:
    said = (("bullet_after", "Space after bullets and skills", "pt"), ("entry_before", "Space before a job or project", "pt"),
            ("heading_before", "Space before a section", "pt"), ("margin", "Margins left and right", "inch"),
            ("top_bottom", "Margins top and bottom", "inch"), ("body", "Text size", "pt, with the headings"))
    return [f"{what}: {getattr(START, k):g} to {getattr(s, k):g} {unit}" for k, what, unit in said if getattr(s, k) != getattr(START, k)]


def lines_over(pdf: Path, most: int) -> int:
    """How many printed lines are past the last page that is allowed."""
    import pdfplumber
    with pdfplumber.open(str(pdf)) as doc:
        return max(1, sum(len(p.extract_text_lines()) for p in doc.pages[most:]))


@dataclass
class Made:
    files: dict[str, Path]
    pages: int
    cut: int                    # lines to cut, 0 if it fits
    adjustments: list[str]
    look: dict = field(default_factory=dict)        # the Settings it was made with, so that it can be scored again
    limit: int = 2              # the most pages it could have


def free_name(base: Path) -> Path:
    """base, or base_2 and so on if its .docx or .pdf is there: a tailored resume of this name is not overwritten."""
    n, out = 1, base
    while any(out.with_name(out.name + x).exists() for x in (".docx", ".pdf")):
        n += 1
        out = base.with_name(f"{base.name}_{n}")
    return out


def make_files(plan: dict, cfg: dict, company: str) -> Made:
    from .pipeline import safe_name
    name = author_from_header(plan["header"])
    base = free_name(Path(cfg["output_dir"]) / f"{safe_name(name)}_Resume_{safe_name(company or 'Company')}")
    docx, pdf = base.with_name(base.name + ".docx"), base.with_name(base.name + ".pdf")
    most = fit.page_limit(cfg)
    look, count = fit.make_fitted(docx, pdf, LOOKS, most, lambda x: build_docx(plan, x, docx, name), cfg)
    return Made({"docx": docx, "pdf": pdf}, count, lines_over(pdf, most) if count > most else 0, adjustments(look), asdict(look), most)


# ------------------------------------------------------------------ notes: none of them stops anything

def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def master_text(master: dict) -> str:
    """Everything in the master that proves a skill: its skills, tools, certifications, project names and bullets."""
    have = [i for s in master.get("skills") or [] for i in s["items"]] + list(master.get("tools") or []) + list(master.get("certifications") or [])
    have += [x for e in (master.get("experience") or []) + (master.get("projects") or []) for x in (e.get("name", ""), *(b["text"] for b in e["bullets"]))]
    return "\n".join(have)


def missing_in(item: str, text: str, truth) -> list[str]:
    """The names in one skill that are nowhere in the master's text."""
    return [] if truth.present(item, text) else [a for a in skill_atoms(item)[1:] or [item] if not truth.present(a, text)]


def missing_skills(pasted: Pasted, master: dict, cfg: dict) -> list[str]:
    """Skills whose name, or an alias of it, is nowhere in the master. For "SIEM (Splunk, QRadar)" each name is looked up."""
    from .validators import TruthRules
    truth, text = TruthRules.from_cfg(cfg), master_text(master)
    return list(dict.fromkeys(a for s in pasted.skills for item in s["items"] for a in missing_in(item, text, truth)))


def _master_job(n: int, job: dict, jobs: list[dict]) -> dict | None:
    for same in (lambda j: _same(j["company"], job["company"]) and _same(j["title"], job["title"]), lambda j: _same(j["company"], job["company"])):
        found = [j for j in jobs if same(j)]
        if len(found) == 1:
            return found[0]
    return jobs[n] if n < len(jobs) else None


def notes(pasted: Pasted, master: dict, cfg: dict) -> tuple[list[str], list[str]]:
    """(skills that are not in the master, everything else worth a look)."""
    entries = pasted.experience + pasted.projects
    bullets = [b["text"] for e in entries for b in e["bullets"]]
    text = "\n".join([*(x["text"] for x in pasted.summary), *(f"{s['label']}: {', '.join(s['items'])}" for s in pasted.skills),
                      *(" | ".join(v for v in e.values() if isinstance(v, str)) for e in entries), *bullets])
    marks, out = marks_in(text), []
    if n := marks.dashes:
        out.append(f"{n} em or en dash{'' if n == 1 else 'es'}")
    if marks.exclamations:
        out.append(_n(marks.exclamations, "exclamation mark"))
    if marks.banned:
        out.append("Banned words: " + ", ".join(marks.banned))
    out += [f"A bullet has {len(b.split())} words, over {BULLET_WORDS[1]} words: {' '.join(b.split()[:6])}..." for b in bullets if len(b.split()) > BULLET_WORDS[1]]
    verbs = Counter(first_verb(b) for b in bullets)
    out += [f'"{v.capitalize()}" starts {n} bullets' for v, n in verbs.items() if v and n > 2]
    want = cfg.get("experience_bullets") or {}
    for n, job in enumerate(pasted.experience):
        mine = _master_job(n, job, master.get("experience") or [])
        count = want.get(mine["id"]) if mine else None
        if count is not None and int(count) != len(job["bullets"]):
            out.append(f"{job['title']}, {job['company']} has {_n(len(job['bullets']), 'bullet')}, your setting is {count}")
    total = int((cfg.get("projects") or {}).get("total", 6))
    if len(pasted.projects) != total:
        out.append(f"{_n(len(pasted.projects), 'project')}, your setting is {total}")
    return missing_skills(pasted, master, cfg), out


# ------------------------------------------------------------------ the check against the master: it never changes or stops anything

def master_project(name: str, master: dict, cfg: dict) -> dict | None:
    """The master's project of this name, in full or as an approved short name."""
    return next((p for p in master.get("projects") or [] if any(_same(name, n) for n in approved_names(p, cfg.get("project_display_names")))), None)


def _dates(text: str) -> str:
    """The dates with one spelling, so "June 2023 to Current" is "Jun 2023 - Present"."""
    text = re.sub(r"\s*(?:[\u2010-\u2015-]|\bto\b)\s*", "-", " ".join(text.lower().split()))
    text = re.sub(rf"\b({'|'.join(MONTHS)})[a-z]*\.?", lambda m: m[1][:3], text, flags=re.I)
    return re.sub(r"\b(?:current|now|today)\b", "present", text)


def _job_row(n: int, job: dict, master: dict) -> tuple[dict, dict | None]:
    """(the row of a job line, the master's job it was compared with)."""
    same = lambda j: (_same(j["title"], job["title"]), _same(j["company"], job["company"]), _dates(j["dates"]) == _dates(job["dates"]))      # noqa: E731
    jobs = master.get("experience") or []
    best = max(jobs, key=lambda j: (sum(same(j)), jobs.index(j) == n), default=None)
    row = {"where": f"{job['title']}, {job['company']}", "number": 0, "text": " | ".join((job["title"], job["company"], job["dates"])), "source": "", "problems": [], "status": "none"}
    if best is None or not any(same(best)):
        return row, None
    said = [f"{what} is \"{job[key]}\", your master has \"{best[key]}\"" for ok, what, key in zip(same(best), ("The title", "The employer", "The dates"), ("title", "company", "dates")) if not ok]
    return {**row, "source": " | ".join((best["title"], best["company"], best["dates"])), "problems": said, "status": "look" if said else "pass"}, best


def _project_row(project: dict, master: dict, cfg: dict, truth) -> tuple[dict, dict | None]:
    mine = master_project(project["name"], master, cfg)
    row = {"where": project["name"], "number": 0, "text": " | ".join(x for x in (project["name"], project["context"]) if x), "source": "", "problems": [], "status": "none"}
    if mine is None:
        return {**row, "problems": ["No project in your master has this name"]}, None
    head, tech, labels = name_parts(mine)
    approved = cfg.get("project_labels") or {}
    known = [*tech, *labels, approved.get(head) or approved.get(mine["name"]) or ""]
    said = []
    if project["context"] and not any(_same(project["context"], k) for k in known):
        has = "\n".join([mine["name"], *known, *(b["text"] for b in mine["bullets"])])
        other = [x for x in split_top_level(project["context"]) if not truth.present(x, has)]
        said = [f"{', '.join(other)}: not with this project in your master"] if other else []
    return {**row, "source": mine["name"], "problems": said, "status": "look" if said else "pass"}, mine


def check(pasted: Pasted, master: dict, cfg: dict) -> list[dict]:
    """Each bullet beside its closest master bullet, with what the usual bullet checks say, then the job and project lines and the
    summary (number 0). status: pass, look or none."""
    from .validators import EditPolicy, TruthRules, check_bullet, new_fact_problems, similarity
    truth, policy, tools = TruthRules.from_cfg(cfg), EditPolicy.from_cfg(cfg), list(master.get("tools") or [])
    where = lambda e: e.get("company") or project_head(e["name"])               # noqa: E731
    jobs = master.get("experience") or []
    twice = {c for c, n in Counter(j["company"] for j in jobs).items() if n > 1}
    known = [(b["text"], e) for e in jobs + (master.get("projects") or []) for b in e["bullets"]]
    out, lines = [], []
    for n, e in enumerate(pasted.experience + pasted.projects):
        row, mine = _job_row(n, e, master) if "company" in e else _project_row(e, master, cfg, truth)
        lines.append(row)
        for k, b in enumerate(e["bullets"], 1):
            row = {"where": where(e), "number": k, "text": b["text"], "source": "", "problems": [], "status": "none"}
            near, _, source, at = max(((similarity(t, b["text"]), m is mine, t, m) for t, m in known), default=(0, False, "", None), key=lambda x: x[:2])
            if near >= CLOSE:
                said = [re.sub(r"^V\d+: ", "", x).replace("the source bullet", "your master bullet") for x in check_bullet(b["text"], source, tools=tools, policy=policy, truth=truth) if x.split(":")[0] in FACTS]
                if at is not mine:
                    said.insert(0, f"in your master this is under {at['title'] + ', ' if at.get('company') in twice else ''}{where(at)}")
                row.update(source=source, problems=[x[:1].upper() + x[1:] for x in said], status="look" if said else "pass")
            out.append(row)
    has = [master_text(master), *(x["text"] if isinstance(x, dict) else str(x) for x in master.get("summary") or []), *(str(x) for x in master.get("education") or []),
           *(f"{j['title']} {j['company']} {j['location']} {j['dates']}" for j in jobs)]
    for x in pasted.summary:
        said = [f"{what[:1].upper()}{what[1:]} not in your master: {', '.join(items)}" for what, items in new_fact_problems(x["text"], has, tools, truth)]
        lines.append({"where": "Summary", "number": 0, "text": x["text"], "source": "", "problems": said, "status": "look" if said else "pass"})
    order = {"look": 0, "none": 1, "pass": 2}
    return [{**r, "order": order[r["status"]]} for r in out + lines]


def to_look_at(rows: list[dict]) -> int:
    return sum(r["status"] != "pass" for r in rows)
