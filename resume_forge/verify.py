"""Final checks on the built .docx and .pdf (resume_forge_spec.md Sections 4, 10, 15)."""
from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from .build import RF_STYLES, S_BULLET, S_HEADING, SECTION_ORDER, Settings, heading_of
import math

from .textutil import ZERO_WIDTH, norm_ws, pages_said

FORBIDDEN_TAGS = ["w:drawing", "w:pict", "w:txbxContent", "w:object", "w:tbl", "w:ins", "w:del",
                  "w:vanish", "w:commentReference", "w:webHidden"]



def margin_problems(settings) -> list[str]:
    """Spec 12.1: left and right at least 0.5 in, top and bottom at least 0.4 in."""
    out = []
    if settings.margin < 0.5 - 1e-9:
        out.append(f"left and right margins are {settings.margin} in (minimum 0.5)")
    if settings.top_bottom < 0.4 - 1e-9:
        out.append(f"top and bottom margins are {settings.top_bottom} in (minimum 0.4)")
    return out

def skills_block_problem(skills: list[dict], settings, cap: int) -> str | None:
    """The Skills block measured at the final sizes, against skills.max_lines."""
    from .measure import skill_block_lines
    if not cap:
        return None
    n = skill_block_lines(skills, settings)
    return f"skills block is {n} lines (max {cap})" if n > cap else None


def color_problems(doc) -> list[str]:
    """Spec 10.1 and 10.6: all text black and not underlined, except hyperlink text, which
    must be dark blue #1F4E79 and not underlined. Any other color anywhere fails."""
    from .build import LINK_COLOR
    out = []
    for i, p in enumerate(doc.paragraphs):
        for r in p._p.iter(qn("w:r")):
            text = "".join(t.text or "" for t in r.iter(qn("w:t")))
            if not text:
                continue
            in_link = r.getparent().tag == qn("w:hyperlink")
            rpr = r.find(qn("w:rPr"))
            color = rpr.find(qn("w:color")) if rpr is not None else None
            val = (color.get(qn("w:val")) or "").upper() if color is not None else None
            if in_link:
                if val != LINK_COLOR:
                    out.append(f"paragraph {i}: link text is {val or 'not colored'}, should be "
                               f"#{LINK_COLOR}: {text[:30]!r}")
            elif val not in (None, "000000", "AUTO"):
                out.append(f"paragraph {i}: run is not black ({val}): {text[:30]!r}")
            u = rpr.find(qn("w:u")) if rpr is not None else None
            if u is not None and u.get(qn("w:val")) not in ("none", None):
                out.append(f"paragraph {i}: underlined text: {text[:30]!r}")
    return out


def _para_text(p) -> str:
    """Paragraph text including hyperlink text, with tabs."""
    out = []
    for el in p._p.iter():
        if el.tag == qn("w:t"):
            out.append(el.text or "")
        elif el.tag == qn("w:tab") and el.getparent().tag == qn("w:r"):
            out.append("\t")
    return "".join(out)


def order_problems(found: list[str], heads: dict) -> list[str]:
    """The sections that are in the document, against the order of every resume (build.SECTION_ORDER)."""
    order = {heading_of(key, heads): n for n, key in enumerate(SECTION_ORDER)}
    known = [order.get(x, len(order)) for x in found]
    return [f"section {a!r} comes before {b!r}, which is the wrong order" for a, b, i, j in zip(found, found[1:], known, known[1:]) if i > j]


def verify_document(docx_path: Path, pdf_path: Path, plan: dict, author: str,
                    settings: Settings | None = None, max_pages: int = 2) -> tuple[list[str], list[str]]:
    """Return (problems, notes). Problems are rule breaks; notes are worth knowing."""
    problems: list[str] = []
    notes: list[str] = []
    sel = plan.get("selection")
    doc = Document(str(docx_path))
    body = doc.element.body
    paras = doc.paragraphs
    texts = [_para_text(p) for p in paras]

    for tag in FORBIDDEN_TAGS:
        if body.find(".//" + qn(tag)) is not None:
            problems.append(f"document contains {tag}")
    if doc.tables:
        problems.append("document contains a table")
    for section in doc.sections:
        for hf in (section.header, section.footer, section.first_page_header, section.first_page_footer):
            if not hf.is_linked_to_previous and any(p.text.strip() for p in hf.paragraphs):
                problems.append("Word header or footer area is not empty")
    for part in doc.part.package.parts:
        if re.search(r"/(header|footer|comments)\d*\.xml$", str(part.partname)):
            problems.append(f"document has a {part.partname} part")

    # D: styles only, no direct size or spacing, no blank paragraphs
    for i, p in enumerate(paras):
        if p.style.name not in RF_STYLES:
            problems.append(f"paragraph {i} uses style {p.style.name!r}, not an RF style: {texts[i][:40]!r}")
        if not texts[i].strip():
            problems.append(f"paragraph {i} is blank (spacing must come from styles)")
        ppr = p._p.pPr
        if ppr is not None:
            for tag in ("w:spacing", "w:ind", "w:jc", "w:numPr", "w:tabs"):
                if ppr.find(qn(tag)) is not None:
                    problems.append(f"paragraph {i} has direct {tag} formatting: {texts[i][:40]!r}")
        for r in p._p.iter(qn("w:r")):
            rpr = r.find(qn("w:rPr"))
            text = "".join(t.text or "" for t in r.iter(qn("w:t")))
            if not text:
                continue
            if rpr is None:
                problems.append(f"paragraph {i}: run without Calibri setting: {text[:30]!r}")
                continue
            for tag in ("w:sz", "w:szCs", "w:spacing", "w:position"):
                if rpr.find(qn(tag)) is not None:
                    problems.append(f"paragraph {i}: run has direct {tag}: {text[:30]!r}")
            rf = rpr.find(qn("w:rFonts"))
            if rf is None or any(rf.get(qn(a)) != "Calibri" for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs")):
                problems.append(f"paragraph {i}: run not set to Calibri: {text[:30]!r}")
            if p.style.name == S_BULLET and rpr.find(qn("w:i")) is not None \
                    and rpr.find(qn("w:i")).get(qn("w:val")) not in ("0", "false"):
                problems.append(f"paragraph {i}: italics inside a bullet")
    problems += color_problems(doc)
    all_text = "\n".join(texts)
    if any(ch in all_text for ch in ZERO_WIDTH):
        problems.append("invisible characters found")
    if re.search("[\u2018\u2019\u201c\u201d]", all_text):
        problems.append("curly quotes found")

    # Every heading has the same bottom border, via its style
    heading_style = doc.styles[S_HEADING]
    bdr = heading_style.element.pPr.find(qn("w:pBdr")) if heading_style.element.pPr is not None else None
    bottom = bdr.find(qn("w:bottom")) if bdr is not None else None
    if bottom is None or bottom.get(qn("w:val")) != "single" or bottom.get(qn("w:color")) != "000000" \
            or bottom.get(qn("w:sz")) != "6":
        problems.append("section heading style lacks the 0.75 pt black bottom line")

    # Heading text matches the master exactly (the skills have one name on every resume), in the one order
    heads = plan.get("headings") or {}
    found_heads = [texts[i] for i, p in enumerate(paras) if p.style.name == S_HEADING]
    for key in SECTION_ORDER:
        present = {"summary": plan["summary"], "skills": plan["skills"], "experience": plan["experience"],
                   "projects": [p for p in plan["projects"] if p.get("selected", True)],
                   "certifications": plan["certifications"], "education": plan["education"]}[key]
        if present:
            want = heading_of(key, heads)
            if want not in found_heads:
                problems.append(f"section heading {want!r} missing or changed")
    problems += order_problems(found_heads, heads)

    # Fixed blocks must match exactly
    def has(expected: str) -> bool:
        return expected in texts

    for line in [h for h in plan["header"] if h.strip()]:
        if not has(line):
            problems.append(f"header line changed or missing: {line!r}")
    for line in plan["education"]:
        if not has(line):
            problems.append(f"education line changed or missing: {line!r}")
    for line in plan["certifications"]:
        if not has(line):
            problems.append(f"certification line changed or missing: {line!r}")
    for job in plan["experience"]:
        title = job["title"] + "\t" + job["dates"]
        sub = job["company"] + ("\t" + job["location"] if job.get("location") else "")
        if not has(title):
            problems.append(f"job title line changed or missing: {title!r}")
        if not has(sub):
            problems.append(f"company line changed or missing: {sub!r}")
    shown_projects = [p for p in plan["projects"] if p.get("selected", True) and p["bullets"]]
    for pr in shown_projects:
        lay = pr.get("_layout") or {}
        line = lay.get("name", "")
        for seg in lay.get("tech", []) + lay.get("labels", []):
            line += " | " + seg
        if lay.get("link"):
            line += "\t" + lay["link"]
        if not has(line):
            problems.append(f"project line changed or missing: {line!r}")
        if lay and not lay.get("fits"):
            notes.append(f"project line for {lay['name']!r} measures slightly too long; the PDF check "
                         f"below decides. A short name under project_display_names in config.yaml would help.")
        for step in lay.get("steps", []):
            notes.append(f"project line '{lay['name']}': {step}")
    for other in plan.get("other_sections", []):
        for line in other["lines"]:
            if not has(line):
                problems.append(f"line in {other['heading']} changed or missing: {line!r}")

    # Part B counts
    if sel is not None:
        for job in plan["experience"]:
            want = sel.exp_counts.get(job["id"], len(job["bullets"]))
            if len(job["bullets"]) != want:
                problems.append(f"{job['id']} shows {len(job['bullets'])} bullets, should be exactly {want}")
        shown_ids = [p["id"] for p in shown_projects]
        for rid in sel.required:
            if rid not in shown_ids:
                problems.append(f"required project {rid} is missing")
        if len(shown_ids) != sel.total_projects:
            dropped = [p for p in plan["projects"] if not p.get("selected", True) and "fit" in p.get("drop_reason", "")]
            if len(shown_ids) < sel.total_projects and dropped:
                notes.append(f"{len(shown_ids)} projects shown instead of {sel.total_projects}: "
                             f"{len(dropped)} dropped to fit {pages_said(max_pages)} (see report).")
            else:
                problems.append(f"{len(shown_ids)} projects shown, should be {sel.total_projects}")
        approved = bool(plan.get("skills_approved"))   # the skills review: shown exactly as approved
        counts = plan.get("skill_master_counts") or {}
        kept = sum(len(x["items"]) for x in plan["skills"])
        need = math.ceil(sel.min_ratio * sum(counts.get(x["id"], len(x["items"])) for x in plan["skills"]))
        if kept < need and not approved:
            msg = f"only {kept} skill items kept in the shown categories (need {need}, {sel.min_ratio:.0%})"
            if plan.get("skill_ratio_waived"):
                notes.append(msg + ", to keep the Skills block within its line cap")
            else:
                problems.append(msg)
        block = skills_block_problem(plan["skills"], settings or Settings(), getattr(sel, "max_skill_lines", 0))
        if block and approved:
            notes.append(block + ", kept because every approved item is shown")
        elif block:   # a cap missed only to keep JD-asked items is a note (see the report's notes)
            (notes if plan.get("skill_cap_missed") else problems).append(
                block + (", kept to hold items the JD asks for" if plan.get("skill_cap_missed") else ""))
        if len(plan["skills"]) > sel.max_categories and not plan.get("protected_skills") and not approved:
            problems.append(f"{len(plan['skills'])} skill categories (max {sel.max_categories})")
        labels = {x["id"] for x in plan["skills"]}
        for sid in sel.always_keep:
            if sid not in labels and not approved:
                problems.append(f"always-kept skill category {sid} is missing")
        shown_skill = {(x["id"], i) for x in plan["skills"] for i in x["items"]}
        for sid, item in plan.get("protected_skills", []):
            if (sid, item) not in shown_skill:
                problems.append(f"skill '{item}' is named in a shown bullet but missing from Skills")
        if shown_projects and shown_projects[-1].get("required") and len(shown_projects) > 1 \
                and not all(p.get("required") for p in shown_projects):
            problems.append("a required project is placed last")

    # Tailored text: dashes and bold limits
    tailored = [b["text"] for e in plan["experience"] for b in e["bullets"]]
    tailored += [b["text"] for p in shown_projects for b in p["bullets"]]
    tailored += plan["summary"] + [", ".join(s["items"]) for s in plan["skills"]]
    for t in tailored:
        if re.search("[\u2013\u2014]", t):
            problems.append(f"dash in tailored text: {t[:50]!r}")
        if "**" in t:
            problems.append(f"bold markup left in text: {t[:50]!r}")
    bullet_paras = [p for p in paras if p.style.name == S_BULLET and _para_text(p) not in plan["certifications"]]
    with_bold = 0
    for p in bullet_paras:
        bold_runs = [r.text for r in p.runs if r.bold and r.text.strip()]
        if len(bold_runs) > 2:
            problems.append(f"bullet has more than 2 bold terms: {_para_text(p)[:50]!r}")
        with_bold += bool(bold_runs)
    if bullet_paras and with_bold > len(bullet_paras) // 2 + 1:
        problems.append(f"{with_bold} of {len(bullet_paras)} bullets have bold (about half or fewer)")

    if doc.core_properties.author != author:
        problems.append("document author is not set to the first line of the resume header")

    if settings is not None:
        if settings.body < 10:
            problems.append(f"body text is {settings.body} pt (minimum 10)")
        problems += margin_problems(settings)

    # PDF checks
    from .fit import last_page_fill, pdf_pages
    import pdfplumber
    pages = pdf_pages(pdf_path)
    if pages > max_pages:
        problems.append(f"PDF has {pages} pages (max {max_pages})")
    with pdfplumber.open(str(pdf_path)) as pdf:
        page_texts = [norm_ws(pg.extract_text() or "") for pg in pdf.pages]
        page_words = [pg.extract_words() for pg in pdf.pages]
        right_edge = pdf.pages[0].width - (settings.margin if settings else 0.6) * 72
    text = "\n".join(page_texts)
    if norm_ws(plan["header"][0]) not in text:
        problems.append("PDF text is not selectable or the name is missing")
    # Project links on one line, inside the right margin
    for pr in shown_projects:
        link = (pr.get("_layout") or {}).get("link")
        if not link or " " in link:
            continue
        hits = [(words, w) for words in page_words for w in words if w["text"] == link]
        if not hits:
            problems.append(f"project link {link!r} is broken across lines in the PDF")
            continue
        words, w = hits[0]
        if w["x1"] > right_edge + 1.5:
            problems.append(f"project link {link!r} runs past the right margin")
        if not any(abs(o["top"] - w["top"]) < 3 and o["x1"] < w["x0"] for o in words):
            problems.append(f"project link {link!r} wrapped onto its own line instead of sharing the "
                            f"project's line")
    # No job or project split across pages
    def page_of(fragment):
        frag = norm_ws(fragment)
        for n, t in enumerate(page_texts, 1):
            if frag and frag in t:
                return n
        return None

    for entry, title in [(e, e["title"]) for e in plan["experience"]] + \
            [(p, (p.get("_layout") or {}).get("name", "")) for p in shown_projects]:
        if not entry["bullets"]:
            continue
        tail = " ".join(entry["bullets"][-1]["text"].split()[-4:])
        first, last = page_of(title), page_of(tail)
        if first and last and first != last:
            problems.append(f"{title!r} is split across pages {first} and {last}")
    if pages == 2:
        fill = last_page_fill(pdf_path, settings.top_bottom if settings else 0.6)
        if fill < 0.25:
            notes.append(f"page 2 is only {fill:.0%} full")
    return problems, notes
