"""Part of the file check: what a program reads in the finished PDF, against the text of the .docx it was made from.

Two text readers look at the PDF, because parsers differ: pdfplumber goes by where the words stand on the page, pdfium by the order in
which they are written in the file. No OCR. Each item is a pass or a warning, and a warning names the exact text."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .common import EMAIL, PHONE

MARKERS = "\u2022\uf0b7\u25aa\u25a0\u25cf\u25e6*-\u2013"
READERS = ("the first reader", "the second reader")
NAMES = {"headings": "PDF headings", "contact": "PDF contact details", "characters": "PDF characters", "bullets": "PDF bullets",
         "order": "PDF reading order"}
IN_A_LETTER = ("contact", "characters", "order")
_LINK = re.compile(r"https?://|www\.|\b[\w-]+\.(?:com|org|net|io|dev|edu|me|co|ai|app)\b|linkedin|github", re.I)
_CID = re.compile(r"\(cid:\d+\)")
SHOWN = 4               # how many findings of one item are written out


@dataclass
class Para:
    kind: str           # name, contact, heading, bullet or text
    text: str


def source_of(doc) -> list[Para]:
    """The paragraphs of a Word document (python-docx) with what each one is."""
    from ..build import S_BODY, S_CONTACT
    from .ats import is_bullet, is_heading
    paras = [p for p in doc.paragraphs if p.text.strip()]
    first = next((n for n, p in enumerate(paras) if is_heading(p)), 0)
    out = []
    for n, p in enumerate(paras):
        style = p.style.name if p.style is not None else ""
        kind = ("name" if n == 0 else "heading" if is_heading(p) else "contact" if style == S_CONTACT or (n < min(first, 4) and style != S_BODY)
                else "bullet" if is_bullet(p) else "text")
        out.append(Para(kind, p.text.strip()))
    return out


def read(pdf: str | Path) -> list[str]:
    """The text of the PDF by each reader, pages one after the other."""
    import pdfplumber
    import pypdfium2
    with pdfplumber.open(str(pdf)) as doc:
        one = "\n".join(page.extract_text() or "" for page in doc.pages)
    doc = pypdfium2.PdfDocument(str(pdf))
    try:
        pages = []
        for page in doc:
            text = page.get_textpage()
            pages.append(text.get_text_range())
            text.close()
            page.close()
    finally:
        doc.close()
    return [one, "\n".join(pages)]


def _clean(text: str) -> str:
    """One kind of line end. Where a line ends after a hyphen, pdfium writes one mark of its own for both."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    return re.sub(r"[\ufffe\x02]\n?", "-\n", text)


def _pattern(text: str) -> str:
    """The text, where any space may be a line end and a line may also end after a hyphen or a slash."""
    return r"\s+".join("".join(re.escape(c) + (r"\n?" if c in "-/" else "") for c in word) for word in text.split())


def _show(text: str) -> str:
    """With characters that have no picture written as their number."""
    return "".join(c if c.isprintable() and not 0xE000 <= ord(c) <= 0xF8FF and c != "\ufffd" else f"[U+{ord(c):04X}]" for c in text)


def _short(text: str, n: int = 6) -> str:
    words = text.split()
    return _show(" ".join(words[:n]) + (" ..." if len(words) > n else ""))


def _differs(para: str, tokens: list[str]) -> tuple[list[str], list[str], bool | None]:
    """(changed text, text mixed into it, has a marker or None) of a paragraph that is not in the PDF word for word."""
    want = para.split()
    blocks = SequenceMatcher(None, want, tokens, autojunk=False).get_matching_blocks()
    best = max(blocks, key=lambda b: b.size)
    if not best.size:
        return [f'"{_short(para)}" can\'t be found'], [], None
    low = max(0, best.b - best.a - 4)
    window = tokens[low:best.b - best.a + len(want) + 20]
    ops = [o for o in SequenceMatcher(None, want, window, autojunk=False).get_opcodes()]
    while ops and ops[0][0] == "insert":
        ops.pop(0)
    while ops and ops[-1][0] == "insert":
        ops.pop()
    same = sum(o[2] - o[1] for o in ops if o[0] == "equal")
    if same < len(want) / 2:
        return [f'"{_short(para)}" can\'t be found'], [], None
    start = ops[0][3]
    changed, mixed = [], []
    for what, a, b, c, d in ops:
        was, now = _show(" ".join(want[a:b])), _show(" ".join(window[c:d]))
        if what == "replace":
            changed.append(f'"{was}" reads as "{now}"')
        elif what == "delete":
            changed.append(f'"{was}" is missing in "{_short(para)}"')
        elif what == "insert":
            mixed.append(f'"{now}" stands inside "{_short(para)}"')
    return changed, mixed, start > 0 and window[start - 1] in MARKERS


def _contact_parts(paras: list[Para]) -> list[tuple[str, str]]:
    out = [("name", p.text) for p in paras if p.kind == "name"]
    for p in paras:
        for part in re.split(r"\s*[|\t\u2022\u00b7]\s*", p.text) if p.kind == "contact" else []:
            if part := part.strip():
                kind = "email" if EMAIL.search(part) else "phone" if PHONE.search(part) else "link" if _LINK.search(part) else "location"
                out.append((kind, part))
    return out


def _findings(paras: list[Para], text: str) -> dict[str, list[str]]:
    text = _clean(text)
    out: dict[str, list[str]] = {k: [] for k in NAMES}

    top = re.search(rf"(?m)^\s*{_pattern(next((p.text for p in paras if p.kind == 'heading'), chr(0)))}\s*$", text)
    head = text[:top.start()] if top and top.start() else text
    for kind, part in _contact_parts(paras):
        if not re.search(rf"(?<!\w){_pattern(part)}(?!\w)", head):
            out["contact"].append(f'the {kind} "{_show(part)}" can\'t be read as written')

    tokens = re.sub(rf"(?m)^(\s*[{re.escape(MARKERS)}])(?=\S)", r"\1 ", re.sub(r"(?<=\w[-/])\n(?=\S)", "", text)).split()
    at, before = 0, None
    for p in paras:
        if p.kind in ("name", "contact"):
            continue
        rx = re.compile(rf"(?m)^[^\S\n]*(?P<mark>[{re.escape(MARKERS)}]\s*)?{_pattern(p.text)}[^\S\n]*$")
        found = rx.search(text, at) or rx.search(text)
        if not found:
            if p.kind == "heading":
                out["headings"].append(f'"{_show(p.text)}" can\'t be found')
                continue
            changed, mixed, mark = _differs(p.text, tokens)
            out["characters"] += changed
            out["order"] += mixed
            if p.kind == "bullet" and mark is False:
                out["bullets"].append(f'no marker before "{_short(p.text)}"')
            continue
        if found.start() < at and before:
            said = f'"{_short(p.text)}" is read before "{_short(before.text)}"'
            out["order"].append(said)
            if p.kind == "heading":
                out["headings"].append(said)
        if p.kind == "bullet" and not found["mark"]:
            out["bullets"].append(f'no marker before "{_short(p.text)}"')
        at, before = found.end(), p

    known = set("".join(p.text for p in paras)) | set(MARKERS)
    stray = [c for c in dict.fromkeys(text) if not c.isspace() and c not in known and not (c.isascii() and c.isalnum())]
    cids = list(dict.fromkeys(_CID.findall(text)))
    if stray and not (cids and set(stray) <= set("(:)")):
        out["characters"].insert(0, "characters that your text does not have: " + ", ".join(f"{_show(c)}" if c.isprintable() and _show(c) == c else f"U+{ord(c):04X}" for c in stray))
    if cids:
        out["characters"].insert(0, f"letters without a meaning: {', '.join(cids)}")
    return out


def _passed(paras: list[Para]) -> dict[str, str]:
    count = {k: sum(p.kind == k for p in paras) for k in ("heading", "bullet")}
    parts = [k for k, _ in _contact_parts(paras)]
    links = parts.count("link")
    said = [k for k in dict.fromkeys(parts) if k != "link"] + ([f"{links} link{'' if links == 1 else 's'}"] if links else [])
    return {"headings": f"{count['heading']} headings, in order", "contact": ", ".join(said) + " read as plain text",
            "characters": "every word is as you wrote it", "bullets": f"{count['bullet']} bullets start with a marker",
            "order": "each line follows the one before it"}


def compare(paras: list[Para], texts: Iterable[str], letter: bool = False) -> list:
    """The items for a source and what each reader got from the PDF."""
    from .ats import Check
    each, fine = [_findings(paras, t) for t in texts], _passed(paras)
    out = []
    for key, name in NAMES.items():
        if letter and key not in IN_A_LETTER:
            continue
        lists = [list(dict.fromkeys(f[key])) for f in each]
        everyone = [x for x in lists[0] if all(x in other for other in lists[1:])]
        said = everyone + [f"{x} (only for {who})" for who, found in zip(READERS, lists) for x in found if x not in everyone]
        more = f"; and {len(said) - SHOWN} more" if len(said) > SHOWN else ""
        out.append(Check(name, "warn" if said else "pass", "; ".join(said[:SHOWN]) + more if said else fine[key]))
    return out


def letter_rows(docx: str | Path, pdf: str | Path) -> list[dict]:
    """The items of a cover letter as its pages show them: {"name", "ok", "said"}. They are kept apart from the notes the AI gets, because
    they can quote the contact header. A PDF that can't be read is one more thing to look at, never a reason to stop."""
    try:
        return [{"name": c.name, "ok": c.status == "pass", "said": c.detail} for c in check(docx, pdf, letter=True)]
    except Exception:       # noqa: BLE001 (the readers raise many kinds for a damaged file)
        return [{"name": "PDF text", "ok": False, "said": "the PDF could not be read"}]


def check(docx: str | Path, pdf: str | Path, letter: bool = False) -> list:
    from docx import Document
    return compare(source_of(Document(str(docx))), read(pdf), letter)
