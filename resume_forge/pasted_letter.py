"""Convert to cover letter: plain text in, a one-page .docx and .pdf out (docs/ui_plan_v2.md, section 11).

You paste a letter you wrote in an AI chat. Code takes out what it adds itself (contact lines, date, greeting,
sign-off), puts the rest under your resume's header as it is, and fits it to one page. No AI is asked and nothing is
checked against your master: check_lightly() only gives notes, and they never stop anything."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from pathlib import Path

from .build import Look, author_from_header, build_letter
from .messages import CHAT, Draft, Employers, Inputs, Sentence, letter_name, limits, words_said
from .rules import marks_in
from .scoring.match import MONTHS, US_CITY
from .validators import ZERO_WIDTH

MARK = "Cover letter from AI chat, not source-checked"
MAX_TEXT = 20_000
LONGEST = {"company": 120, "role": 120, "to_name": 120}


# ------------------------------------------------------------------ the text

_MONTH = "(?:" + "|".join(MONTHS) + r")[a-z]*\.?"
_DATE = re.compile(rf"(?:date:\s*)?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?:{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|"
                   rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}}|\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}|"
                   r"\[(?:today'?s\s+|current\s+)?date\])\.?", re.I)
_GREETING = re.compile(r"(?:dear\b[^,:\n]{0,80}[,:]|dear(?:\s+[A-Z(][\w.'()/-]*){1,6}\s*$|to whom it may concern\s*[,:.]?|"
                       r"(?:hello|hi|greetings)(?:\s+[A-Z][\w.'-]*){0,5}\s*[,:!])", re.I)
_BYE = (r"(?:(?:yours\s+)?(?:sincerely|truly|faithfully|respectfully)(?:\s+yours)?|(?:with\s+)?(?:best|kind|kindest|warm|warmest)(?:\s+(?:regards|wishes))?|"
        r"(?:with\s+)?regards|with\s+(?:appreciation|gratitude|thanks)|respectfully\s+submitted|cordially|many\s+thanks|thank\s+you|thanks)")
_SIGN_OFF = re.compile(rf"{_BYE}\s*[,.]?", re.I)
_SIGNED = re.compile(rf"{_BYE}\s*,\s*(?P<name>.+)", re.I)
_CONTACT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://\S+|(?:www\.)?[\w-]+\.(?:com|org|net|io|dev|me|edu)(?:/\S*)?|"
                      r"(?:\+?\d{1,3}[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}|\[(?:your|my)\s+[^\]]{2,40}\]", re.I)
_LABELS = re.compile(r"\b(?:e-?mail|phone|mobile|cell|tel|linkedin|github|portfolio|website|address|name|open to relocat\w+)\b", re.I)


class LetterError(ValueError):
    pass


@dataclass
class Cleaned:
    paragraphs: list[str]
    removed: list[list[str]] = field(default_factory=list)      # [what it was, the text]
    kept_above: bool = False                                    # something else stood above the greeting


def _tidy(line: str) -> str:
    line = "".join(c for c in line if c not in ZERO_WIDTH and (c == "\t" or ord(c) >= 32))
    return " ".join(line.split())


def _is_contact(line: str, header: list[str]) -> bool:
    """Only your name and ways to reach you, in any order?"""
    left, n = line, 0
    parts = sorted({p.strip() for h in header for p in [h, *re.split(r"\s*[|\u2022\u00b7\t]\s*", h)] if len(p.strip()) > 2}, key=len, reverse=True)
    for p in parts:
        left, k = re.subn(rf"(?<!\w){re.escape(p)}(?!\w)", " ", left, flags=re.I)
        n += k
    for pattern in (_CONTACT, US_CITY):
        left, k = pattern.subn(" ", left)
        n += k
    left = re.sub(r"\b\d{5}(?:-\d{4})?\b", " ", _LABELS.sub(" ", left))
    return n > 0 and not re.search(r"[^\W_]", left)


def _is_name(line: str, name: str) -> bool:
    """The line under a sign-off: your name, or a short line written like one."""
    return line.casefold() == name.casefold() or bool(re.fullmatch(r"[A-Z][\w.'\u2019-]*(?:,? [A-Z][\w.'\u2019-]*){0,3}", line))


def clean(text: str, header: list[str]) -> Cleaned:
    """The body as it was pasted, without what code adds itself. Only spaces and line breaks change in what stays."""
    name = author_from_header(header) if header else ""
    lines = [_tidy(x) for x in re.sub(r"\r\n?|\u2028|\u2029|\x0b|\x0c", "\n", text).split("\n")]
    out = Cleaned([])

    def drop(i: int, what: str, rest: str = "") -> None:
        gone = lines[i][:len(lines[i]) - len(rest)].strip() if rest else lines[i]
        out.removed.append([what, gone])
        lines[i] = rest

    # the top: up to a greeting near the start, or else only the lines that are a date or contact details
    full = [i for i, x in enumerate(lines) if x]
    hello = next((i for i in full[:20] if _GREETING.match(lines[i])), None)
    for i in full[:20]:
        if hello is not None and i >= hello:
            break
        if _DATE.fullmatch(lines[i]):
            drop(i, "Date")
        elif _is_contact(lines[i], header):
            drop(i, "Contact details")
        elif hello is None:
            break
        else:
            out.kept_above = True
    if hello is not None:
        m = _GREETING.match(lines[hello])
        drop(hello, "Greeting", lines[hello][m.end():].strip())
        after = next((i for i in range(hello, len(lines)) if lines[i]), None)
        if after is not None and _DATE.fullmatch(lines[after]):
            drop(after, "Date")

    # the end: a sign-off with your name and details under it, or only those
    full = [i for i, x in enumerate(lines) if x]
    for i in reversed(full[-8:]):
        under = [k for k in full if k > i]
        if not all(_is_name(lines[k], name) or _is_contact(lines[k], header) or _DATE.fullmatch(lines[k]) for k in under):
            break
        signed = _SIGNED.fullmatch(lines[i])
        if _SIGN_OFF.fullmatch(lines[i]) or signed and _is_name(signed["name"].rstrip("."), name):
            for k in [i, *under]:
                drop(k, "Sign-off")
            break
    else:
        under = []
    while (full := [i for i, x in enumerate(lines) if x]) and (lines[full[-1]].casefold() == name.casefold() and name or _is_contact(lines[full[-1]], header)):
        drop(full[-1], "Sign-off" if name and lines[full[-1]].casefold() == name.casefold() else "Contact details")

    blocks = [b.split("\n") for b in re.split(r"\n{2,}", re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")) if b.strip()]
    if len(blocks) == 1:                    # no empty line anywhere: a line that ends a sentence ends a paragraph
        one: list[list[str]] = [[]]
        for line in blocks[0]:
            one[-1].append(line)
            if re.search(r"[.!?:][\"'\u201d\u2019)]?$", line):
                one.append([])
        blocks = [b for b in one if b]
    out.paragraphs = [" ".join(x for x in b if x) for b in blocks]
    return out


def greeting(to_name: str) -> str:
    name = re.sub(r"^dear\s+|[\s,:]+$", "", _tidy(to_name), flags=re.I)
    return f"Dear {name}," if name else "Dear Hiring Manager,"


# ------------------------------------------------------------------ the notes

def _employer_notes(text: str, master: dict, company: str) -> list[str]:
    """Employer names that are not written as on the master. Leaving out Ltd. or Inc. is fine, as in every letter."""
    jobs = [j.get("company") or "" for j in master.get("experience") or []]
    right = sorted({x for c in jobs for x in (" ".join(c.split()), letter_name(c)) if len(x) > 1}, key=len, reverse=True)
    left = text
    for x in [*right, *([company] if company else [])]:
        left = re.sub(rf"(?<!\w){re.escape(x)}(?!\w)", "\x00", left)
    out: dict[str, str] = {}
    hidden = Employers({"experience": [{"company": c, "bullets": []} for c in jobs]}, {})
    for pattern, n in hidden._loose:                            # the right words in another case, spacing or punctuation
        for m in pattern.finditer(left):
            out.setdefault(m.group(0), hidden.names[n])
    for m in re.finditer(r"[A-Z][\w&.'\u2019-]*(?: (?:[A-Z&][\w&.'\u2019-]*|of|and|the))*", left):     # a typing mistake, or only a part of it
        words = m.group(0).split()
        before = left[:m.start()]
        while words[1:] and words[0].casefold() in {"at", "for", "with", "from", "by", "since", "after", "before", "in", "the", "and"}:
            before += words.pop(0) + " "
        phrase = " ".join(words).strip(" .,")
        for full in {letter_name(c) for c in jobs if c}:
            size = len(full.split())
            for k in range(len(words)):
                for some in {size, size - 1, size + 1} - {0}:
                    said = " ".join(words[k:k + some]).strip(" .,")
                    if len(words[k:k + some]) == some and SequenceMatcher(None, said.casefold(), full.casefold()).ratio() >= .84:
                        out.setdefault(said, full)
            if size > 1 and phrase in {full.split()[0], " ".join(full.split()[:2])} and len(full.split()[0]) > 3 \
                    and re.search(r"\b(?:at|for|with|from|joined|left|by) $", before, re.I):
                out.setdefault(phrase, full)
    found = [k for k in out if not any(k != o and k in o for o in out)]
    notes = [f"\"{k}\" is \"{out[k]}\" on your master" for k in found]
    for m in re.finditer(r"\b[Aa]t ((?:[A-Z][\w&.'\u2019-]*)(?: [A-Z&][\w&.'\u2019-]*)*), I\b", left):
        if m.group(1) not in out and m.group(1).casefold() not in str(master).casefold():
            notes.append(f"\"{m.group(1)}\" is not an employer on your master")
    notes += [f"{x} stands for an employer; write the name" for x in dict.fromkeys(re.findall(r"\[job \d+\]", text))]
    return list(dict.fromkeys(notes))


def marks_check(text: str) -> list[dict]:
    """The rows for dashes and exclamation marks. Saved application answers get them too."""
    found = marks_in(text)
    dashes, marks = found.dashes, found.exclamations
    return [{"name": "Dashes", "ok": not dashes, "said": f"{dashes} em or en dash{'' if dashes == 1 else 'es'}" if dashes else "none"},
            {"name": "Exclamation marks", "ok": not marks, "said": f"{marks} exclamation mark{'' if marks == 1 else 's'}" if marks else "none"}]


def letter_check(paragraphs: list[str], company: str, role: str, cfg: dict) -> list[dict]:
    """The short check of docs/cover_letter_rules.md, one row each: {"name", "ok", "said"}. None of them stops the letter.
    The banned words are in the writing check (signs.py)."""
    text = "\n".join(paragraphs)
    many = len(paragraphs)
    words, (low, high) = len(text.split()), limits(cfg)["cover_letter"]["words"]
    in_words, in_parts = low <= words <= high, 4 <= many <= 5
    return marks_check(text) + [{"name": name, "ok": ok, "said": said} for name, ok, said in (
        ("Words", in_words, words_said(words) + ("" if in_words else f"; the aim is {low} to {high}")),
        ("Paragraphs", in_parts, f"{many} paragraph{'' if many == 1 else 's'}" + ("" if in_parts else "; the aim is 4 or 5")))]


def check_lightly(paragraphs: list[str], master: dict, company: str, role: str, cfg: dict) -> list[str]:
    """Notes only. None of them stops the letter. The paragraph count is only in the letter check of Just want file."""
    out = [c["said"] for c in letter_check(paragraphs, company, role, cfg) if not c["ok"] and c["name"] != "Paragraphs"]
    return out + _employer_notes("\n".join(paragraphs), master, company)


# ------------------------------------------------------------------ one page

START = Look(after=10.0, line=1.15, margin=1.0, body=11.0)
LOOKS = [START]                         # each one a small step tighter, in the order of the plan
for _name, _values in (("after", (9.0, 8.0, 7.0, 6.0, 5.0, 4.0)), ("line", (1.1, 1.05, 1.0)), ("margin", (0.9, 0.8, 0.7, 0.6)), ("body", (10.5,))):
    LOOKS += [replace(LOOKS[-1], **{_name: v}) for v in _values]


def adjustments(look: Look) -> list[str]:
    line = lambda x: "single" if x == 1 else f"{x:g}"              # noqa: E731
    return [said for on, said in (
        (look.after != START.after, f"Space between paragraphs: {START.after:g} to {look.after:g} pt"),
        (look.line != START.line, f"Line spacing: {line(START.line)} to {line(look.line)}"),
        (look.margin != START.margin, f"Margins: {START.margin:g} to {look.margin:g} inch"),
        (look.body != START.body, f"Text size: {START.body:g} to {look.body:g} pt, with the header and sign-off")) if on]


def words_over(pdf: Path, paragraphs: list[str]) -> int:
    """About how many words must go for one page: the height past page 1 in lines, and one more, times the words of a usual line."""
    import pdfplumber
    with pdfplumber.open(str(pdf)) as doc:
        pages = [p.extract_text_lines() for p in doc.pages]
    first = " ".join(paragraphs[0].split()[:3]) if paragraphs else ""
    flat = [x for p in pages for x in p]
    start = next((i for i, x in enumerate(flat) if x["text"].startswith(first)), 0)
    body = flat[start:-2] or flat                               # without the sign-off's two lines
    steps = sorted(b["top"] - a["top"] for p in pages for a, b in zip(p, p[1:]) if b["top"] > a["top"])
    pitch = steps[len(steps) // 4] if steps else 13.0           # lines of one paragraph, not the gaps between them
    over = sum(p[-1]["bottom"] - p[0]["top"] + pitch / 2 for p in pages[1:] if p)
    words = (math.ceil(over / pitch) + 1) * sum(len(p.split()) for p in paragraphs) / max(1, len(body))
    return max(5, 5 * math.ceil(words / 5))


# ------------------------------------------------------------------ the letter

def prepare(form: dict, header: list[str], master: dict, cfg: dict) -> Draft:
    """form: body, company, role and to_name, as typed. LetterError says what is missing."""
    text, company, role = form["body"], _tidy(form["company"]), _tidy(form["role"])
    if len(text) > MAX_TEXT:
        raise LetterError(f"This text is too long. A letter can have at most {MAX_TEXT:,} characters.")
    if any(len(form[k]) > n for k, n in LONGEST.items()):
        raise LetterError("Company, role and recipient can have at most 120 characters each.")
    done = clean(text, header)
    if not done.paragraphs:
        raise LetterError("Paste the letter first. Without its greeting and sign-off, nothing is left." if done.removed else "Paste the letter first.")
    notes = check_lightly(done.paragraphs, master, company, role, cfg)
    if done.kept_above:
        notes.append("There is text above the greeting. It was kept")
    return Draft("cover_letter", greeting(form["to_name"]), f"Sincerely,\n{author_from_header(header)}", "",
                 [Sentence(p, [], n, "you") for n, p in enumerate(done.paragraphs, 1)], {}, style_notes=notes,
                 provider={"provider": CHAT, "model": "converted"},
                 pasted={"text": text, "company": company, "role": role, "removed": done.removed, "adjustments": [], "pages": 0, "cut": 0})


def make_files(draft: Draft, plan: dict, cfg: dict, resume: bytes | None = None, keep: bool = False) -> dict[str, Path]:
    """The .docx and .pdf, fitted to one page if that is possible. plan: only its header is used. keep: a file of this name
    in the output folder is not overwritten."""
    from . import fit
    from .pipeline import safe_name
    from .scoring.pdftext import letter_rows
    name = author_from_header(plan["header"])
    base = Path(cfg["output_dir"]) / f"{safe_name(name)}_Cover_Letter_{safe_name(draft.pasted['company'] or 'Company')}"
    if keep:
        from .pasted_resume import free_name
        base = free_name(base)
    docx, pdf = base.with_name(base.name + ".docx"), base.with_name(base.name + ".pdf")
    look, count = fit.make_fitted(docx, pdf, LOOKS, 1, lambda x: build_letter(plan, draft, docx, name, resume, x), cfg)
    cut = words_over(pdf, draft.paragraphs) if count > 1 else 0
    draft.pasted = {**draft.pasted, "adjustments": adjustments(look), "pages": count, "cut": cut}
    too_long = "Too long for one page. "
    draft.style_notes = [f"{too_long}Cut about {cut} words."] * (count > 1) + [x for x in draft.style_notes if not x.startswith(too_long)]
    draft.pdf_check = letter_rows(docx, pdf)
    return {"docx": docx, "pdf": pdf}


def report(draft: Draft) -> str:
    p = draft.pasted
    L = ["# Cover letter: not source-checked", "", "You pasted this letter from an AI chat. No AI was asked, and nothing in it was checked against your master.", ""]
    from .signs import of_draft
    found = [f"{x['found']}{': ' + x['sentence'] if x['sentence'] else ''}" for x in of_draft(draft)]
    for title, items in (("Notes", draft.style_notes), ("Writing check", found), ("Removed from the pasted text", [f"{what}: {text}" for what, text in p["removed"]]),
                         ("To fit one page", p["adjustments"])):
        if items:
            L += [f"## {title}", "", *(f"- {x}" for x in items), ""]
    return "\n".join([*L, "## The text you pasted", "", p["text"].strip()]) + "\n"


def inputs(form: dict) -> Inputs:
    return Inputs("cover_letter", to_name=_tidy(form["to_name"]))
