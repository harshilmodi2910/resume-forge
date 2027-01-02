"""Bring your own cover letter (docs/ui_plan_v2.md, section 12): the request you copy into a chat of yours.

It holds your boxes, the posting and the run's resume as plain text, without your contact header. Nothing is sent from
here. The letter you paste afterwards goes through pasted_letter.py, like every letter you convert."""
from __future__ import annotations

import re

from .added_skills import without
from .build import SECTION_ORDER, Settings, heading_of, shown_projects
from .measure import project_line_layout
from .scoring.match import scan_hard_requirements
from .textutil import SEP

FIND = "find one"
LIMITS = {"why_company": 2000, "why_role": 2000, "to_name": 120, "to_title": 120}
WARNING = "This resume is unverified. Fix it before sending this letter with it."


def one_line(text: str) -> str:
    return " ".join((text or "").split())


def filled(boxes: dict) -> dict:
    """The boxes as they are shown. "find one" was once saved as the reason itself: it is a tick now."""
    old = one_line(boxes.get("why_company")) == FIND
    return {**boxes, "why_company": "", "find_one": "yes"} if old else boxes


def recipient(boxes: dict) -> str:
    return ", ".join(x for x in (one_line(boxes.get("to_name")), one_line(boxes.get("to_title"))) if x)


def company_of(run: dict) -> str:
    return "" if run.get("company") == "Company" else run.get("company") or ""        # that word stands for an unknown one


def posting(run: dict) -> str:
    return re.sub(r"\r\n?", "\n", run.get("jd_raw") or "").strip("\n")


def job_location(run: dict) -> str:
    """Where the posting says the job is, "remote" or "not stated"."""
    text = posting(run)
    h = scan_hard_requirements(text, run.get("requirements") or {})
    if h.work_setup == "remote":
        return "remote"
    if h.places:
        return " or ".join([place for place, _ in h.places][:3])
    return "remote" if re.search(r"(?im)^\W*(?:[\w/]+[ \t]+){0,2}locations?[ \t]*[:\-]?\s*(?:\w+[ \t]+)?remote\b", text) else "not stated"


def resume_text(plan: dict) -> str:
    """The skills, experience, projects, certifications and education of a finished resume, in page order. No contact header,
    no links, no bold, no bullet symbols, and no skills that were added without proof."""
    plan = without(plan)
    plain = lambda x: one_line(x.replace("**", "").replace(SEP, ", ")).lstrip("\u2022\u25aa\u25cf ")         # noqa: E731
    out: dict[str, str] = {}

    def section(key: str, blocks: list[list[str]]) -> None:
        if blocks:
            out[key] = "\n".join([heading_of(key, plan.get("headings")), "\n\n".join("\n".join(plain(x) for x in b if x) for b in blocks)])

    skills = [(f"{s['label']}: " if s.get("label") else "") + ", ".join(s["items"]) for s in plan.get("skills") or []]
    section("skills", [skills] if skills else [])
    section("experience", [[", ".join(x for x in (j["title"], j["company"], j["dates"]) if x), *(b["text"] for b in j["bullets"])]
                           for j in plan.get("experience") or []])
    projects = []
    for p in shown_projects(plan):
        lay = p.get("_layout") or vars(project_line_layout(p, Settings(), plan.get("project_display_names"), plan.get("project_labels")))
        day = "" if p.get("links") else lay["link"]             # on the right of the line is a link, or else the date
        projects.append([" | ".join(x for x in (lay["name"], *lay["tech"], *lay["labels"], day) if x), *(b["text"] for b in p["bullets"])])
    section("projects", projects)
    for key in ("certifications", "education"):
        section(key, [plan[key]] if plan.get(key) else [])
    return "\n\n".join(out[k] for k in SECTION_ORDER if k in out)


def questions_text(questions: list[dict], master: dict) -> tuple[str, str]:
    """(the application questions for the request, why they can't go in). No answers, and no private question."""
    from .answers import block
    from .privacy import own_data_found
    text = block(questions)
    if text and (found := own_data_found(text, master, "questions")):
        return "", "Your application questions can't be added, because they hold details of yours: " + "; ".join(dict.fromkeys(found)) + "."
    return f"\n\n{text}" if text else "", ""


def request_parts(run: dict, boxes: dict, questions: str = "") -> list[tuple[str, str]]:
    """The request in pieces: (box, its text). The box is "" for what does not change while you type."""
    return [("", f"Company: {company_of(run) or 'not stated'} | Role: {run.get('role') or 'not stated'} | Location: {job_location(run)}\nWhy this company: "),
            ("why_company", FIND if boxes.get("find_one") else one_line(boxes.get("why_company"))), ("", "\nWhy this role: "), ("why_role", one_line(boxes.get("why_role"))),
            ("", "\nRecipient: "), ("recipient", recipient(boxes)), ("", f"\nPosting:\n{posting(run)}\nMy resume:\n{resume_text(run.get('plan') or {})}"),
            *([("questions", questions if boxes.get("with_questions") else "")] if questions else [])]


def request_text(run: dict, boxes: dict, questions: str = "") -> str:
    return "".join(text for _, text in request_parts(run, boxes, questions))
