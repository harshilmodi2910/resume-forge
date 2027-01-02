"""Step 1: extract raw lines from a .docx or .pdf resume. Code only, no LLM."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from .textutil import clean_line, SEP

BULLET_CHARS = "\u2022\u25cf\u25aa\u25e6\u2023\u2043\u00b7\uf0b7\uf0a7\u25a0\u25cb-*"


class ExtractError(Exception):
    pass


@dataclass
class Line:
    text: str                      # cleaned text, layout gaps as "\t"
    bullet: bool = False
    bold: bool = False
    heading: bool = False
    source: str = "body"           # "header" (Word header area) or "body"
    links: list[dict] = field(default_factory=list)   # [{"text", "url"}]
    bold_prefix: str = ""          # leading bold text, cleaned


def extract(path: str | Path, data: bytes | None = None) -> list[Line]:
    """The lines of a resume file, or of data when it is already in memory (path is then only its name)."""
    path = Path(path)
    suffix, file = path.suffix.lower(), str(path) if data is None else BytesIO(data)
    if suffix == ".docx":
        lines = _extract_docx(file)
    elif suffix == ".pdf":
        lines = _extract_pdf(file)
    else:
        raise ExtractError(f"Unsupported master resume type: {suffix}. Use .docx or .pdf.")
    return [ln for ln in lines if ln.text]


# --------------------------------------------------------------------- docx

def _extract_docx(file) -> list[Line]:
    import docx
    from docx.oxml.ns import qn

    document = docx.Document(file)
    out: list[Line] = []

    # Word header area first: some resumes keep contact details there.
    seen_parts = set()
    for section in document.sections:
        for hdr in (section.first_page_header, section.header):
            try:
                part = hdr.part
            except Exception:
                continue
            if id(part) in seen_parts:
                continue
            seen_parts.add(id(part))
            for p_el in hdr._element.iter(qn("w:p")):
                out.extend(_docx_paragraph(p_el, part, document, source="header"))

    body = document.element.body
    for p_el in body.iter(qn("w:p")):
        # body.iter covers table cells and text boxes too, in document order
        out.extend(_docx_paragraph(p_el, document.part, document, source="body"))
    return out


def _style_flags(document, style_id):
    """Return (bold, is_list, is_heading) for a paragraph style id."""
    if not style_id:
        return False, False, False
    try:
        style = document.styles.get_by_id(style_id, 1)  # WD_STYLE_TYPE.PARAGRAPH
    except Exception:
        return False, False, False
    name = (style.name or "").lower()
    heading = name.startswith("heading") or name == "title"
    bold = bool(style.font.bold)
    is_list = "list" in name
    el = style.element
    ppr = el.pPr
    if ppr is not None and ppr.numPr is not None:
        is_list = True
    return bold, is_list, heading


def _docx_paragraph(p_el, part, document, source):
    from docx.oxml.ns import qn

    ppr = p_el.pPr
    style_id = ppr.pStyle.val if ppr is not None and ppr.pStyle is not None else None
    style_bold, style_list, heading = _style_flags(document, style_id)
    is_list = style_list or (ppr is not None and ppr.numPr is not None)
    if ppr is not None and ppr.find(qn("w:outlineLvl")) is not None:
        heading = True

    def own_paragraph(el):
        node = el.getparent()
        while node is not None and node.tag != qn("w:p"):
            node = node.getparent()
        return node is p_el

    # Walk runs in order, keeping track of hyperlinks and field codes.
    pieces: list[tuple[str, bool]] = []   # (text, bold)
    links: list[dict] = []
    field_url, field_text, in_field_result = None, "", False

    def run_bold(r_el):
        rpr = r_el.rPr
        if rpr is not None and rpr.b is not None:
            val = rpr.b.get(qn("w:val"))
            return val not in ("0", "false", "off")
        return style_bold

    def run_text(r_el):
        buf = ""
        for child in r_el:
            tag = child.tag
            if tag == qn("w:t"):
                buf += child.text or ""
            elif tag == qn("w:tab"):
                buf += "\t"
            elif tag in (qn("w:br"), qn("w:cr")):
                buf += "\n"
        return buf

    for el in p_el.iter():
        if el.tag in (qn("w:hyperlink"), qn("w:instrText"), qn("w:fldChar"), qn("w:r")) \
                and not own_paragraph(el):
            continue   # belongs to a paragraph nested in a text box
        if el.tag == qn("w:hyperlink"):
            rid = el.get(qn("r:id"))
            text = "".join(t.text or "" for t in el.iter(qn("w:t")))
            url = None
            if rid and rid in part.rels:
                url = part.rels[rid].target_ref
            if text.strip():
                links.append({"text": clean_line(text), "url": url or ""})
        elif el.tag == qn("w:instrText"):
            m = re.search(r'HYPERLINK\s+"([^"]+)"', el.text or "")
            if m:
                field_url, field_text = m.group(1), ""
        elif el.tag == qn("w:fldChar"):
            kind = el.get(qn("w:fldCharType"))
            if kind == "separate" and field_url:
                in_field_result = True
            elif kind == "end" and field_url:
                if field_text.strip():
                    links.append({"text": clean_line(field_text), "url": field_url})
                field_url, field_text, in_field_result = None, "", False
        elif el.tag == qn("w:r"):
            text = run_text(el)
            if text:
                pieces.append((text, run_bold(el)))
                if in_field_result:
                    field_text += text

    raw = "".join(t for t, _ in pieces)
    visible = [(t, b) for t, b in pieces if t.strip()]
    bold = bool(visible) and all(b for _, b in visible)
    prefix = ""
    for t, b in pieces:
        if not t.strip():
            prefix += t
            continue
        if not b:
            break
        prefix += t

    result = []
    for chunk in raw.split("\n"):
        text = clean_line(chunk)
        bullet = is_list
        if text and text[0] in BULLET_CHARS and (len(text) > 1 and text[1] in " \t"):
            text, bullet = text[1:].strip(), True
        if text:
            result.append(Line(text=text, bullet=bullet, bold=bold, heading=heading,
                               source=source, links=list(links),
                               bold_prefix=clean_line(prefix)))
    return result


# ---------------------------------------------------------------------- pdf

def _extract_pdf(file) -> list[Line]:
    import pdfplumber

    out: list[Line] = []
    total_chars = 0
    first_page_top: list[str] = []
    with pdfplumber.open(file) as pdf:
        for n, page in enumerate(pdf.pages):
            words = page.extract_words(extra_attrs=["fontname", "size"], keep_blank_chars=False,
                                       use_text_flow=False, x_tolerance=2.5)
            total_chars += sum(len(w["text"]) for w in words)
            links = []
            for h in page.hyperlinks or []:
                if h.get("uri"):
                    links.append(h)
            page_lines = _pdf_page_lines(page, words, links)
            if n == 0:
                first_page_top = [ln.text for ln in page_lines[:4]]
            else:
                # a running page header (same lines as the top of page 1) is not content
                while page_lines and page_lines[0].text in first_page_top:
                    page_lines.pop(0)
            out.extend(page_lines)
    if total_chars < 40:
        raise ExtractError("This PDF has no selectable text (it looks like a scanned image). "
                           "Please provide a .docx or a text-based PDF.")
    return out


def _pdf_page_lines(page, words, hyperlinks):
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if rows and abs(rows[-1][0]["top"] - w["top"]) <= 2.5:
            rows[-1].append(w)
        else:
            rows.append([w])

    lines: list[Line] = []
    meta: list[dict] = []
    right_edge = max((w["x1"] for w in words), default=page.width)
    for row in rows:
        row.sort(key=lambda w: w["x0"])
        text, prev = "", None
        for w in row:
            if prev is not None:
                gap = w["x0"] - prev["x1"]
                text += SEP if gap > max(12.0, 2.5 * w["size"]) else " "
            text += w["text"]
            prev = w
        bold = all("bold" in (w.get("fontname") or "").lower() for w in row)
        first = row[0]["text"]
        bullet = False
        text_x0 = row[0]["x0"]
        if first and (first[0] in BULLET_CHARS or first[0] == "\ufffd") and len(first) == 1:
            bullet = True
            text = text[len(first):].lstrip(" \t")
            text_x0 = row[1]["x0"] if len(row) > 1 else text_x0
        elif first and first[0] in "\u2022\u25cf\u25aa\uf0b7" and len(first) > 1:
            bullet = True
            text = text[1:].lstrip()
        row_links = []
        for h in hyperlinks:
            inside = [w["text"] for w in row
                      if w["x0"] >= h["x0"] - 1 and w["x1"] <= h["x1"] + 1
                      and abs(w["top"] - h["top"]) < 6]
            if inside:
                row_links.append({"text": clean_line(" ".join(inside)), "url": h["uri"]})
        cleaned = clean_line(text)
        # kerning gaps that PDF word splitting turns into spaces
        cleaned = re.sub(r"\( ", "(", cleaned)
        cleaned = re.sub(r" \)", ")", cleaned)
        cleaned = re.sub(r"(?<![\w)])\+ (?=\d)", "+", cleaned)
        if not cleaned:
            continue

        info = {"x0": text_x0, "x1": row[-1]["x1"], "bullet": bullet, "glyph_x0": row[0]["x0"]}
        # Join lines that were split only by wrapping.
        starts_bold = "bold" in (row[0].get("fontname") or "").lower()
        if lines and not bullet and not bold and not starts_bold:
            prev_line, prev_meta = lines[-1], meta[-1]
            aligned = abs(text_x0 - prev_meta["x0"]) < 3
            if prev_meta["bullet"]:
                # hanging indent: continuation lines start where the bullet text starts,
                # to the right of the bullet glyph
                ok = aligned and text_x0 > prev_meta["glyph_x0"] + 3
            else:
                ok = aligned and prev_meta["x1"] > right_edge - 60 and SEP not in prev_line.text \
                    and not prev_line.bold
            if ok:
                prev_line.text = f"{prev_line.text} {cleaned}"
                prev_line.links.extend(row_links)
                prev_meta["x1"] = info["x1"]
                continue
        lines.append(Line(text=cleaned, bullet=bullet, bold=bold,
                          links=row_links, bold_prefix=cleaned if bold else ""))
        meta.append(info)
    return lines
