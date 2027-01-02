"""Layer C: ATS check of the exported .docx and .pdf (resume_forge_v2_plan.md 5.4).

The checks, each pass, warn or fail with one line of detail. Overall: fail if any check fails,
warn if any warns, else pass. These are transparent heuristics written for resume-forge, not
what any specific ATS vendor uses.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..textutil import words_said
from .common import date_styles, has_email, has_phone, standard_heading
from .pdftext import compare, read, source_of

HEURISTICS_NOTE = ("These are resume-forge's own rules, not the numbers of an ATS. A real ATS reads your file into fields, and "
                   "recruiters search and filter them.")
MAX_FILE_MB = 2.0
# Bullet characters ATS parsers read as plain bullets ("\uf0b7" is Word's Symbol-font bullet).
PLAIN_BULLETS = {"\u2022", "\uf0b7", "-", "\u25aa", "\u25a0", "\u25cf", "o", "\u25e6", "*"}


@dataclass
class Check:
    name: str
    status: str          # pass, warn or fail
    detail: str = ""


@dataclass
class AtsResult:
    checks: list[Check] = field(default_factory=list)

    @property
    def overall(self) -> str:
        st = {c.status for c in self.checks}
        return "fail" if "fail" in st else "warn" if "warn" in st else "pass"

    def to_dict(self) -> dict:
        return {"overall": self.overall, "note": HEURISTICS_NOTE,
                "checks": [{"name": c.name, "status": c.status, "detail": c.detail} for c in self.checks]}


def _qn(tag: str) -> str:
    from docx.oxml.ns import qn
    return qn(tag)


def is_heading(p) -> bool:
    from ..build import S_HEADING
    name = p.style.name if p.style is not None else ""
    return name == S_HEADING or name.startswith("Heading")


def _num_pr(p):
    ppr = p._p.pPr
    if ppr is not None and ppr.find(_qn("w:numPr")) is not None:
        return ppr.find(_qn("w:numPr"))
    st = p.style
    while st is not None:
        spr = st.element.pPr
        if spr is not None and spr.find(_qn("w:numPr")) is not None:
            return spr.find(_qn("w:numPr"))
        st = st.base_style
    return None


def is_bullet(p) -> bool:
    from ..build import S_BULLET
    name = p.style.name if p.style is not None else ""
    return name == S_BULLET or name.startswith("List") or _num_pr(p) is not None


def _bullet_char(doc, p) -> str | None:
    """The level text Word draws for this numbered paragraph, or None if it cannot tell."""
    npr = _num_pr(p)
    if npr is None:
        return None
    num_id = npr.find(_qn("w:numId"))
    ilvl = npr.find(_qn("w:ilvl"))
    if num_id is None:
        return None
    try:
        numbering = doc.part.numbering_part.element
    except (KeyError, NotImplementedError, AttributeError):
        return None
    nid, lvl = num_id.get(_qn("w:val")), (ilvl.get(_qn("w:val")) if ilvl is not None else "0")
    num = next((n for n in numbering.findall(_qn("w:num")) if n.get(_qn("w:numId")) == nid), None)
    if num is None or num.find(_qn("w:abstractNumId")) is None:
        return None
    aid = num.find(_qn("w:abstractNumId")).get(_qn("w:val"))
    absn = next((a for a in numbering.findall(_qn("w:abstractNum")) if a.get(_qn("w:abstractNumId")) == aid), None)
    if absn is None:
        return None
    for lv in absn.findall(_qn("w:lvl")):
        if lv.get(_qn("w:ilvl")) == lvl:
            if lv.find(_qn("w:lvlPicBulletId")) is not None:
                return "picture"
            fmt = lv.find(_qn("w:numFmt"))
            if fmt is not None and fmt.get(_qn("w:val")) != "bullet":
                return None                      # a numbered list: not a bullet question
            txt = lv.find(_qn("w:lvlText"))
            return txt.get(_qn("w:val")) if txt is not None else None
    return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def audit_files(docx_path: str | Path, pdf_path: str | Path, max_mb: float = MAX_FILE_MB) -> AtsResult:
    from docx import Document
    import pdfplumber

    docx_path, pdf_path = Path(docx_path), Path(pdf_path)
    checks: list[Check] = []

    # 2. type and size (checked first so it is reported even if a file will not open)
    problems = []
    for path, ext, magic in ((docx_path, ".docx", b"PK"), (pdf_path, ".pdf", b"%PDF")):
        if not path.exists():
            problems.append(f"{path.name} not found")
            continue
        if path.suffix.lower() != ext or path.read_bytes()[:len(magic)] != magic:
            problems.append(f"{path.name} is not a {ext} file")
        mb = path.stat().st_size / 1_048_576
        if mb > max_mb:
            problems.append(f"{path.name} is {mb:.2f} MB (max {max_mb:g} MB)")
    size_check = Check("File type and size", "fail" if problems else "pass",
                       "; ".join(problems) or f".docx and .pdf, each under {max_mb:g} MB")

    # 1. files open
    try:
        doc = Document(str(docx_path))
        with pdfplumber.open(str(pdf_path)) as pdf:
            if not pdf.pages:
                raise ValueError("the PDF has no pages")
            page_lines = [(pg.extract_text() or "").splitlines() for pg in pdf.pages]
            images = sum(len(pg.images) for pg in pdf.pages)
    except Exception as e:  # any reason a parser could not open it
        return AtsResult([Check("Files open", "fail", f"could not open: {type(e).__name__}: {e}"[:200]),
                          size_check])
    checks += [Check("Files open", "pass", "both files open"), size_check]

    paras = [p for p in doc.paragraphs if p.text.strip()]
    body_text = "\n".join(p.text for p in paras)
    pdf_lines = [ln for lines in page_lines for ln in lines if ln.strip()]
    pdf_text = "\n".join(pdf_lines)
    name = paras[0].text.strip() if paras else ""

    # 3. selectable text
    words = len(pdf_text.split())
    if words < 20:
        checks.append(Check("Selectable PDF text", "fail", f"only {words_said(words)} of text can be read from the PDF"))
    elif name and _norm(name) not in _norm(pdf_text):
        checks.append(Check("Selectable PDF text", "warn", f"PDF text reads, but the name {name!r} is not in it"))
    else:
        checks.append(Check("Selectable PDF text", "pass", f"{words_said(words)} readable"))

    # 4 and 5. contact in the body; header and footer empty
    hf_text = []
    for s in doc.sections:
        for hf in (s.header, s.footer, s.first_page_header, s.first_page_footer, s.even_page_header,
                   s.even_page_footer):
            try:
                hf_text += [p.text for p in hf.paragraphs if p.text.strip()]
            except Exception:  # a part python-docx cannot read
                continue
    hf_joined = "\n".join(hf_text)
    if has_email(body_text) or has_phone(body_text):
        what = " and ".join(x for x, ok in (("email", has_email(body_text)), ("phone", has_phone(body_text))) if ok)
        if has_email(pdf_text) or has_phone(pdf_text):
            checks.append(Check("Contact in the body", "pass", f"{what} in the body text"))
        else:
            checks.append(Check("Contact in the body", "warn", f"{what} in the .docx body but not in the PDF text"))
    elif has_email(hf_joined) or has_phone(hf_joined):
        checks.append(Check("Contact in the body", "fail",
                            "contact details are only in the Word header or footer, which many parsers skip"))
    else:
        checks.append(Check("Contact in the body", "fail", "no email or phone number found"))
    checks.append(Check("Header and footer empty", "warn" if hf_text else "pass",
                        f"text in the Word header or footer: {hf_text[0][:60]!r}" if hf_text else "empty"))

    heads = [p.text.strip() for p in paras if is_heading(p)]

    # 6. tables, text boxes, images
    body = doc.element.body
    found_bad = []
    if doc.tables:
        found_bad.append("a table")
    if body.find(".//" + _qn("w:txbxContent")) is not None:
        found_bad.append("a text box")
    if body.find(".//" + _qn("w:drawing")) is not None or body.find(".//" + _qn("w:pict")) is not None:
        found_bad.append("an image or shape")
    if found_bad:
        checks.append(Check("No tables, text boxes or images", "fail", "the .docx contains " + ", ".join(found_bad)))
    elif images:
        checks.append(Check("No tables, text boxes or images", "warn", f"the PDF has {images} image(s)"))
    else:
        checks.append(Check("No tables, text boxes or images", "pass", "none found"))

    # 7. standard headings
    odd = [h for h in heads if not standard_heading(h)]
    if not heads:
        checks.append(Check("Standard section headings", "warn", "no heading-styled paragraphs found"))
    else:
        checks.append(Check("Standard section headings", "warn" if odd else "pass",
                            ("not standard: " + ", ".join(odd)) if odd else f"{len(heads)} standard headings"))

    # 8. one date format
    styles = date_styles([p.text for p in paras])
    checks.append(Check("One date format", "warn" if len(styles) > 1 else "pass",
                        "; ".join(f"{k}, e.g. {v[0]}" for k, v in styles.items()) if len(styles) > 1
                        else (f"all dates written as {next(iter(styles))}" if styles else "no month dates found")))

    # 9. plain bullets
    odd_b = []
    for p in paras:
        if not is_bullet(p):
            continue
        ch = _bullet_char(doc, p)
        if ch is not None and ch not in PLAIN_BULLETS:
            odd_b.append("a picture bullet" if ch == "picture" else f"bullet character {ch!r}")
        first = p.text.strip()[0]
        if not first.isalnum() and first not in "\"'(":
            odd_b.append(f"text starting with {first!r}")
    odd_b = list(dict.fromkeys(odd_b))
    checks.append(Check("Plain bullets", "warn" if odd_b else "pass",
                        ("found " + ", ".join(odd_b)) if odd_b else "plain bullets"))

    # what programs read in the PDF, against the .docx
    if words >= 20:
        checks += compare(source_of(doc), read(pdf_path))
    return AtsResult(checks)
