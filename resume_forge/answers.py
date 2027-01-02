"""The Answer bank (answers.yaml) and the application questions saved with a History entry: the counter, reading a pasted
list, and the checks. No AI is used, and nothing here sends anything.

The bank is git-ignored. Only the Answers page and the checks read it: no answer of it, private or not, goes into a request
to an AI, Copy for AI chat, a report or a log. Of saved questions, block() gives the AI chat the question and its limit, never an answer."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

from .messages import _TITLE_NOUN, LINKS, _same_title
from .privacy import KEY_TYPED, has_key
from .signs import LEFTOVER, _plain, _sentences, in_letter

# (group, ((id, label), ...)); every answer has a note too
GROUPS = (("Experience", (("total_years", "Total professional years"), ("security_years", "Security or network years"), ("python_years", "Python development years"))),
          ("Availability", (("start_date", "Availability or start date"), ("notice", "Notice period"))),
          ("Relocation and work setup", (("relocation", "Relocation"), ("work_setup", "Work setup"))),
          ("Links", (("linkedin", "LinkedIn"), ("github", "GitHub"), ("portfolio", "Portfolio"))),
          ("Private", (("authorization", "Work authorization"), ("sponsorship", "Sponsorship"), ("clearance", "Clearance"), ("salary", "Salary expectations"),
                       ("voluntary", "Voluntary questions"))))
PRIVATE = {i for group, rows in GROUPS if group == "Private" for i, _ in rows}
LABELS = {i: label for _, rows in GROUPS for i, label in rows}
UNITS = {"": "No limit", "characters": "Characters (including spaces)", "words": "Words"}
MAX_QUESTION, MAX_ANSWER, MAX_PASTED, MAX_ROWS = 2000, 20_000, 200_000, 60
MONTHS = {k[:3].lower(): n for n, k in enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)}


class BankProblem(ValueError):
    """answers.yaml can't be used."""


class Changed(ValueError):
    """answers.yaml is not the one the form was made for."""


class SplitProblem(ValueError):
    """The pasted text is no list of answers."""


# ------------------------------------------------------------------ the file

def _line(x) -> str:
    return "" if x is None or isinstance(x, (dict, list)) else str(x)


def load(path: str | Path) -> dict:
    """{"fields": {id: {"answer", "note"}}, "extra": [{"label", "answer", "note", "private"}]}, with every id."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except (yaml.YAMLError, OSError, UnicodeDecodeError):
        raise BankProblem(f"{path.name} could not be read. Nothing was changed. Correct it in an editor, or rename it to start again.") from None
    data = {} if data is None else data
    fields, extra = (data.get("fields") or {}, data.get("extra") or []) if isinstance(data, dict) else (None, None)
    if not isinstance(fields, dict) or not isinstance(extra, list):
        raise BankProblem(f"{path.name} does not have the form this page writes. Nothing was changed.")
    part = lambda x: {k: _line(x.get(k)) for k in ("answer", "note")} if isinstance(x, dict) else {"answer": _line(x), "note": ""}          # noqa: E731
    return {"fields": {i: part(fields.get(i)) for i in LABELS},
            "extra": [{"label": _line(x.get("label")), **part(x), "private": x.get("private") is True} for x in extra if isinstance(x, dict)]}


def version(path: str | Path) -> str:
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.exists() else "none"


def save(path: str | Path, bank: dict, seen: str) -> str:
    """Returns the name of the older copy that was kept, or "". seen: version() of the file the form was made for."""
    from .swap import swap_file
    path = Path(path)
    if version(path) != seen:
        raise Changed(f"{path.name} was changed in another window or an editor since this page was opened, so nothing was saved. Your text is still here.")
    if has_key(bank):
        raise ValueError(KEY_TYPED)
    kept = {"fields": {i: x for i, x in bank["fields"].items() if x["answer"] or x["note"]}, "extra": bank["extra"]}
    text = "# Your Answer bank, written by the Answers page. Private: git-ignored, and never sent to an AI.\n" + yaml.safe_dump(kept, allow_unicode=True, sort_keys=False, width=1000)
    old = path.read_bytes() if path.exists() else None
    return "" if old == text.encode("utf-8") else swap_file(path, text.encode("utf-8"), old)


# ------------------------------------------------------------------ the counter; ui.js counts the same way

# what a browser's script takes as space (\s there)
_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_WORD = re.compile(f"[^{_SPACE}]+")


def lines(text: str) -> str:
    """A form sends each line break as two characters. It is one here."""
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def characters(text: str) -> int:
    """As a browser's box counts: spaces, punctuation and line breaks are 1, most emoji 2."""
    return len(lines(text).encode("utf-16-le", "surrogatepass")) // 2


def words(text: str) -> int:
    return len(_WORD.findall(text or ""))


def counted(text: str, unit: str, most: int) -> dict:
    """{"used", "tone": "", "warn" or "fail", "said", "cut"}. Amber from nine tenths of the limit."""
    used = words(text) if unit == "words" else characters(text)
    name = unit or "characters"
    if not unit or not most:
        return {"used": used, "tone": "", "said": f"{used} {name}", "cut": 0}
    return {"used": used, "tone": "fail" if used > most else "warn" if used * 10 >= most * 9 else "", "said": f"{used} / {most} {name}", "cut": max(0, used - most)}


def cut_said(c: dict, unit: str) -> str:
    return f"cut {c['cut']} {unit if c['cut'] != 1 else unit[:-1]}" if c["cut"] else ""


# ------------------------------------------------------------------ one question

_SENSITIVE = re.compile(r"authori[sz]ed to work|authori[sz]ation|\b(?:eligib|entitle|permit|right)\w* to work|\bvisas?\b|sponsor|citizen|permanent resident|green card|immigration|"
                        r"clearance|polygraph|\bsalar(?:y|ies)\b|compensation|\b(?:pay|wage|hourly|desired) (?:rate|range|expect\w*|requirement\w*|pay)\b|\bwages?\b|\bexpected pay\b|"
                        r"\bgenders?\b|\bsex\b|\brace\b(?! condition)|racial|ethnic|hispanic|latin[oax]\b|veteran|disabilit|sexual orientation|transgender|\bpronouns?\b|"
                        r"voluntary (?:self|disclos|question|survey|identif)|self[- ]identif|\beeoc?\b|equal (?:employment )?opportunity|date of birth|\breligio", re.I)


def sensitive(question: str) -> bool:
    """Is it about work authorization, sponsorship, clearance, salary, or one of the voluntary questions?"""
    return bool(_SENSITIVE.search(question or ""))


def clean(row: dict) -> dict:
    """A question as it is saved. ValueError says what is wrong. The answer stays exactly as it was typed."""
    question, answer, unit = lines(row.get("question") or "").strip(), lines(row.get("answer") or ""), row.get("unit") or ""
    most = str(row.get("most") or "").replace(",", "").strip()
    if not question:
        raise ValueError("Type the question.")
    if has_key(question) or has_key(answer):
        raise ValueError(KEY_TYPED)
    if len(question) > MAX_QUESTION or len(answer) > MAX_ANSWER:
        raise ValueError(f"A question can have at most {MAX_QUESTION:,} characters, and an answer {MAX_ANSWER:,}.")
    if unit not in UNITS:
        raise ValueError("Pick the limit from the list.")
    if unit and not (re.fullmatch(r"[0-9]{1,6}", most) and int(most)):
        raise ValueError("Type the limit as a number, like 500, or pick No limit.")
    return {"question": question, "unit": unit, "most": int(most) if unit else 0, "answer": answer, "private": bool(row.get("private")) or sensitive(question)}


def limit_said(row: dict) -> str:
    return {"characters": f"{row['most']} characters including spaces", "words": f"{row['most']} words"}.get(row["unit"], "none")


# ------------------------------------------------------------------ for the AI chat

def is_private(row: dict) -> bool:
    return bool(row.get("private")) or sensitive(row["question"])


def left_out(rows: list[dict]) -> list[str]:
    return [x["question"] for x in rows if is_private(x)]


def block(rows: list[dict]) -> str:
    """The questions for the AI chat, under their own numbers. No answer, and no private question."""
    asked = [f"{n}. {' '.join(x['question'].split())}\n   Limit: {limit_said(x)}" for n, x in enumerate(rows, 1) if not is_private(x)]
    return "" if not asked else (
        "# Application questions\n\nThe application form asks these too. Answer each one as a numbered list with the same numbers: repeat the question, put the answer "
        "in its own code block, and below the block write one count line, like \"Characters: 487 / 500\" or \"Words: 120\".\n\n"
        "- Count every character, with spaces and line breaks. Never go over a limit.\n- Plain text only, from what this text says about me. Use no fact, number or tool that is not there.\n"
        "- Write no placeholder there: say \"my current job\" or \"an earlier job\" and never an employer's name.\n\n" + "\n\n".join(asked))


# ------------------------------------------------------------------ Paste from AI chat

_ITEM = re.compile(r"^\s{0,3}(?:#{1,6}\s*)?(?:\*\*|__)?\s*(?:(?:Question|Q)\s*#?)?(\d{1,2})\s*[.):](?=\s|\*|_|$)\s*(.*)$", re.I)
_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})[^`]*$")
_COUNT = re.compile(r"^[\s*_>-]*(?:Characters?|Words?)(?: count)?\s*[*_]*:[\s*_]*~?([\d,]+)\s*(?:(?:/|of|out of)\s*([\d,]+))?.*$", re.I)
_LIMIT_LINE = re.compile(r"^[\s*_(>-]*(?:Limit|Max(?:imum)?(?: length)?)\s*[*_]*:.*$", re.I)
_LIMIT = re.compile(r"(?P<n>\d[\d,]*)\s*-?\s*(?P<unit>character|char|word)s?\b(?P<after>\s*(?:\)|max|limit|or (?:less|fewer|under)|including|incl))?", re.I)
_LIMIT_BEFORE = re.compile(r"(?:limit(?:ed)?|max(?:imum)?|up to|within|under|at most|no more than|not exceed|\bin|\(|write|\d\s*(?:-|to|\u2013))[\s:(]*(?:of |to |about )?$", re.I)


def _limit(text: str) -> tuple[str, int]:
    for m in _LIMIT.finditer(text):
        before = text[:m.start()]
        if (m["after"] or _LIMIT_BEFORE.search(before)) and not re.search(r"(?:at least|min(?:imum)?)(?: of)?[\s:]*$", before, re.I):
            return ("words" if m["unit"].lower() == "word" else "characters"), int(m["n"].replace(",", ""))
    return "", 0


def split(text: str) -> list[dict]:
    """A numbered list as the AI writes it: the question, the answer in its own code block, and a count line below the block.
    Only what is in the block is the answer. A list that lost its blocks (copied with the mouse) is read by its count lines."""
    if len(text) > MAX_PASTED:
        raise SplitProblem(f"This text is too long. It can have at most {MAX_PASTED:,} characters.")
    if has_key(text):
        raise SplitProblem(KEY_TYPED)
    items: list[dict] = []
    fence, inside, indent = "", [], 0
    for line in lines(text.replace("\ufeff", "")).split("\n"):
        if fence:
            if re.fullmatch(rf"\s*{re.escape(fence[0])}{{{len(fence)},}}\s*", line):
                if items:
                    items[-1]["blocks"].append("\n".join(inside))
                fence = ""
            else:                                       # a block inside a list is indented as a whole
                inside.append(line[min(indent, len(line) - len(line.lstrip(" "))):])
        elif m := _FENCE.match(line):
            fence, inside, indent = m[2], [], len(m[1])
        elif (m := _ITEM.match(line)) and int(m[1]) > (items[-1]["number"] if items else 0):
            items.append({"number": int(m[1]), "above": [m[2]], "below": [], "blocks": []})
        elif items:
            items[-1]["below" if items[-1]["blocks"] else "above"].append(line)
    if fence:
        raise SplitProblem(f"A code block is not closed{f', at question {items[-1]['number']}' if items else ''}. Paste the whole list again.")
    out = [_item(x) for x in items[:MAX_ROWS]]
    if not any(x["answer"].strip() for x in out):
        raise SplitProblem("No numbered list of answers was found. Each answer needs its number, like \"1.\", at the start of a line.")
    return out


def _item(x: dict) -> dict:
    above, answer, note = x["above"], "", ""
    if x["blocks"]:
        answer = x["blocks"][0]
        if len(x["blocks"]) > 1:
            note = "There was a second code block for this question. Only the first is used."
    else:
        end = next((n for n, line in enumerate(above) if n and _COUNT.match(line)), len(above))
        x["below"], above = above[end:], above[:end]
        limits = [line for line in above[1:] if _LIMIT_LINE.match(line)]
        answer = "\n".join(line for line in above[1:] if not _LIMIT_LINE.match(line)).strip()
        above = above[:1] + limits
        if not answer and above and not above[0].rstrip("*_ ").endswith("?"):
            above, answer = above[1:], above[0].strip()
    count = next((m for line in [*x["below"], *above[1:]] if (m := _COUNT.match(line))), None)
    limit = ("words" if re.match(r"[\s*_>-]*w", count[0], re.I) else "characters", int(count[2].replace(",", ""))) if count and count[2] else _limit("\n".join([*above, *x["below"]]))
    said = [line for line in above if not _LIMIT_LINE.match(line) and not _COUNT.match(line)]
    question = "\n".join(s for line in said if (s := re.sub(r"^(?:Question|Q)\s*:\s*", "", re.sub(r"\*\*|__", "", line).strip(), flags=re.I)))
    return {"number": x["number"], "question": question, "unit": limit[0] if limit[1] else "", "most": limit[1], "answer": answer, "note": note}


def match(found: list[dict], saved: list[dict]) -> list[dict]:
    """Each found answer with the saved question it belongs to ("to", or None): the one with the same words, or without words the same number."""
    def key(question: str) -> str:
        return " ".join(re.findall(r"\w+", re.sub(r"\([^)]*\)", "", question).casefold()))
    out, taken = [], set()
    for x in found:
        to = next((s for s in saved if s["id"] not in taken and key(s["question"]) == key(x["question"])), None) if x["question"] else \
            saved[x["number"] - 1] if x["number"] <= len(saved) and saved[x["number"] - 1]["id"] not in taken else None
        if to:
            taken.add(to["id"])
            x = {**x, "question": to["question"], "private": to["private"], **({} if x["most"] else {"unit": to["unit"], "most": to["most"]})}
        out.append({"private": False, **x, "to": to})
    return out


# ------------------------------------------------------------------ the checks: warnings only

_NUMBERS = dict(zip("one two three four five six seven eight nine ten eleven twelve fifteen twenty".split(), (*range(1, 13), 15, 20)))
_YEARS = re.compile(r"(?<![\d.$-])(?P<n>\d{1,2}(?:\.\d+)?|" + "|".join(_NUMBERS) + r")\s*(?:\+|plus|or more)?[\s-]*(?:years?|yrs?)\b'?", re.I)
_SECURITY = re.compile(r"\b(?:cyber\s?security|cyber|security|network\w*|infosec|soc)\b", re.I)
_PYTHON = re.compile(r"\bpython\b", re.I)
_TOTAL = re.compile(r"^\W*(?:of\s+)?(?:(?:total|overall|full[- ]time|paid|relevant|hands-on|professional|work(?:ing)?|industry)\s+)*(?:experience|professionally)\b(?!\s+(?:with|in|using|on|as|of|at)\b)", re.I)
_ASKS_TOTAL = re.compile(r"(?:professional|work|total|overall)\w*\b.{0,30}\bexperience|years of experience\b(?! (?:with|in|using))", re.I)
_DATE = re.compile(r"\b(?P<mon>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?,?\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?"
                   r"(?P<y1>(?:19|20)\d\d)\b|\b(?P<m2>0?[1-9]|1[0-2])/(?:\d{1,2}/)?(?P<y2>(?:19|20)\d\d)\b|\b(?P<y3>(?:19|20)\d\d)-(?P<m3>0[1-9]|1[0-2])\b|(?<![\w-])(?P<y4>(?:19|20)\d\d)(?![\w-])", re.I)
_DEGREES = (("master", re.compile(r"\bmaster'?s?\b|\bM\.?S\.?c?\b|\bMBA\b|\bM\.?Tech\b", re.I)),
            ("bachelor", re.compile(r"\bbachelor'?s?\b|\bB\.?S\.?c?\b|\bB\.?Tech\b|\bB\.?A\b|\bundergrad\w*", re.I)), ("associate", re.compile(r"\bassociate'?s? (?:degree|of)\b", re.I)))
_GRADUATED = re.compile(r"\bgraduat\w+|\b(?:finish|complet|earn|receiv|got|conferr)\w*\b(?=[^.]*\b(?:degree|master|bachelor|M\.?S|B\.?S)\b)", re.I)
_GPA = re.compile(r"\bGPA\b[^\d.!?]{0,25}(?P<a>\d\.\d{1,2})|(?P<b>\d\.\d{1,2})\s*(?:(?:/|out of)\s*\d(?:\.\d+)?)?\s*(?:cumulative |overall )?GPA\b", re.I)
_CODE = re.compile(r"(?<![\w-])(?:[A-Z]{2}\d-\d{3}|[A-Z]{3}-[A-Z]\d{2}|(?:AZ|SC|MS|MD|AI|DP|PL)-\d{3})(?![\w-])")
_CERTS = re.compile(r"(?<![\w+])(?:Security\+|Network\+|CySA\+|PenTest\+|Linux\+|Cloud\+|Server\+|Data\+|CASP\+|SecurityX|A\+|CISSP|CISM|CISA|CRISC|SSCP|CCSP|CEH|OSCP|CCNA|CCNP|CCIE|GSEC|GCIH|GCIA|GCFA|GPEN|"
                    r"BTL1|eJPT|PNPT|PMP|ITIL|AWS Certified(?: [A-Z][\w-]*)+|Certified in Cybersecurity)(?![\w+])")
_NOT_YET = re.compile(r"\b(?:study|studying|prepar\w+|plan\w*|working (?:toward|towards|on)|pursu\w+|next|goal|want|hope|hoping|schedul\w+|interested|don't have|do not have|not yet)\b", re.I)
_NOT_USED = re.compile(r"\b(?:learn|learning|studying|not|never|haven't|don't|no|without|want|hope|plan\w*|new to|would like)\b", re.I)
_I_WAS = re.compile(r"\bI(?:'m| am| was| became|'ve been| have been)\s+(?:also\s+)?(?:(?:an?|the)\s+)?(?:(?:former|current)\s+)?$|\bas\s+(?:(?:an?|the)\s+)?(?:(?:former|current)\s+)?$", re.I)
_WISH = re.compile(r"\b(?:appl(?:y|ying|ied)|like to|love to|want|hope|look(?:ing)? (?:for|to)|interest\w*|goal|become|see myself|consider\w*)\b", re.I)


def _number(text: str) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?|\b(?:" + "|".join(_NUMBERS) + r")\b", text, re.I)
    return None if not m else float(_NUMBERS.get(m[0].lower(), 0) or m[0])


def _of(text: str) -> str:
    return "python_years" if _PYTHON.search(text) else "security_years" if _SECURITY.search(text) else ""


def _years(question: str, sentences: list[str], bank: dict) -> list[tuple[str, str, str]]:
    asked = (_of(question) or ("total_years" if _ASKS_TOTAL.search(question) else "")) if re.search(r"\byears?\b", question, re.I) else ""
    said: list[tuple[str, float, str, str]] = []
    if len(sentences) == 1 and asked and re.fullmatch(r"\W*\d{1,2}(?:\.\d+)?\s*(?:\+|plus)?\W*", sentences[0]):
        said.append((asked, _number(sentences[0]), sentences[0].strip(), sentences[0]))
    for s in sentences:
        hits = list(_YEARS.finditer(s))
        for k, m in enumerate(hits):
            after = re.split(r"[;.!?]|,(?! and\b)", s[m.end():hits[k + 1].start() if k + 1 < len(hits) else len(s)])[0]
            before = s[hits[k - 1].end() if k else 0:m.start()]
            if re.match(r"\s*(?:ago|old|degree|program|plan|from now|later|contract)\b", after, re.I) or re.search(r"(?:\d\s*(?:-|to|\u2013)\s*|\b(?:in|within|next)\s+(?:the next\s+)?)$", before, re.I):
                continue
            if re.search(r"\b(?:you|your|company|they|their)\b", before, re.I) and not re.search(r"\b(?:I|I've|my)\b", before):
                continue
            of = _of(after) or ("total_years" if _TOTAL.search(after) else "")
            if not of and not after.strip(" ,'") or not of and re.match(r"\s*(?:now|there|so far|in total|and)\b", after, re.I):
                of = _of(before) or ("total_years" if re.search(r"\bprofessional(?:ly)?\b|\bwork experience\b", before, re.I) else "") or asked
            if of:
                said.append((of, _number(m["n"]), " ".join(m[0].split()), s))
    out = []
    for of, n, words_, s in said:
        mine = (bank["fields"].get(of) or {}).get("answer", "")
        right = _number(mine)
        if right is not None and n != right:
            out.append((words_, s, f"Answer bank: {' '.join(mine.split())} ({LABELS[of]})"))
    return out


def _dates(text: str) -> list[tuple[int, int, int | None, str]]:
    """(where, year, month or None, as written)."""
    return [(m.start(), int(m["y1"] or m["y2"] or m["y3"] or m["y4"]), MONTHS[m["mon"][:3].lower()] if m["mon"] else int(m["m2"] or m["m3"]) if m["m2"] or m["m3"] else None, m[0])
            for m in _DATE.finditer(text)]


def _differs(date: tuple, right: list[tuple]) -> bool:
    return bool(right) and not any(date[1] == r[1] and (date[2] is None or r[2] is None or date[2] == r[2]) for r in right)


def _near(s: str, start: int, end: int) -> tuple | None:
    """The date that a word is about: the next one, or else the one just before it, as in "In May 2024 I graduated"."""
    dates = _dates(s)
    return next((d for d in dates if end <= d[0] <= end + 80), None) or next((d for d in reversed(dates) if start - 40 <= d[0] < start), None)


def _school(question: str, sentences: list[str], master: dict) -> list[tuple[str, str, str]]:
    lines_ = [_plain(x) for x in master.get("education") or []]
    ends = [(next((k for k, p in _DEGREES if p.search(line)), ""), _dates(line)[-1]) for line in lines_ if _dates(line)]
    out = []
    asked = re.search(r"graduat|degree", question, re.I) and re.search(r"\bdate|when|year", question, re.I)
    for s in sentences:
        m, only = _GRADUATED.search(s), len(sentences) == 1 and asked and len(s) < 40
        if m or only:
            date = _near(s, *m.span()) if m else next(iter(_dates(s)), None)
            level = next((k for k, p in _DEGREES if p.search(s)), "")
            right = [d for k, d in ends if k == level] if level and any(k == level for k, _ in ends) else [d for _, d in ends]
            if date and _differs(date, right):
                out.append((date[3], s, "Your master: " + ", ".join(d[3] for d in right)))
    mine = [m["a"] or m["b"] for line in lines_ for m in [_GPA.search(line)] if m]
    for s in sentences:
        m = _GPA.search(s)
        said = (m["a"] or m["b"]) if m else x[0] if re.search(r"\bGPA\b", question, re.I) and (x := re.search(r"(?<![\d.])\d\.\d{1,2}(?!\d)", s)) else ""
        if said and mine and float(said) not in map(float, mine):
            out.append((f"GPA {said}", s, "Your master: " + ", ".join(mine)))
    return out


def _certifications(sentences: list[str], master: dict) -> list[tuple[str, str, str]]:
    mine = [_plain(x) for x in master.get("certifications") or []]
    whole, out = "\n".join(mine), []
    here = "Your master: " + ("; ".join(x.split(" | ")[0] for x in mine) or "no certification")
    for s in sentences:
        if _NOT_YET.search(s):
            continue
        out += [(c, s, here) for c in dict.fromkeys(_CODE.findall(s)) if c not in whole]
        for m in _CERTS.finditer(s):
            own = [x for x in mine if re.search(rf"(?<!\w){re.escape(m[0])}(?![\w+])", x, re.I)]
            if not own:
                if m[0] != "A+" or re.search(r"certif|CompTIA", s, re.I):
                    out.append((m[0], s, here))
                continue
            date, right = _near(s, *m.span()), [d for x in own for d in _dates(x)]
            if date and re.search(r"\b(?:pass|earn|got|receiv|issu|obtain|complet|certified)\w*", s, re.I) and not re.search(r"expir|valid|renew|until", s, re.I) and _differs(date, right):
                out.append((f"{m[0]}, {date[3]}", s, "Your master: " + ", ".join(d[3] for d in right)))
    return out


def _titles(sentences: list[str], master: dict, role: str) -> list[tuple[str, str, str]]:
    held = [e.get("title") or "" for e in master.get("experience") or []]
    out = []
    for s in sentences:
        found = list(re.finditer(r"[A-Za-z][\w'+#-]*", s))
        for i, w in enumerate(found):
            if not _TITLE_NOUN.search(w[0]) or w[0].lower() in ("professional", "expert", "practitioner"):
                continue
            k = i
            while k and i - k < 5 and not s[found[k - 1].end():found[k].start()].strip(" /&") and found[k - 1][0].lower() not in LINKS | {"former", "current", "i'm", "been", "became"}:
                k -= 1
            title, before = s[found[k].start():w.end()], s[:found[k].start()]
            if _I_WAS.search(before) and not _WISH.search(before) and re.search(r"\b(?:I|my)\b", before) and not re.match(r"\s*(?:role|position|job|opening)\b(?! at)", s[w.end():], re.I) \
                    and not any(_same_title(title, t) for t in held):
                out.append((title, s, "Your master: " + ", ".join(dict.fromkeys(held))))
    return out


def facts(row: dict, master: dict, bank: dict | None, added: list[str]) -> list[tuple[str, str, str]]:
    """(what the answer says, its sentence, what it was compared with), for what does not fit the bank or the master."""
    question, sentences = _plain(row["question"]), _sentences(_plain(row["answer"]))
    out = _years(question, sentences, bank) if bank else []
    out += _school(question, sentences, master) + _certifications(sentences, master) + _titles(sentences, master, "")
    for skill in added:
        out += [(skill, s, "Added to this resume without proof") for s in sentences
                if re.search(rf"(?<!\w){re.escape(_plain(skill))}(?!\w)", s, re.I) and not _NOT_USED.search(s)][:1]
    return list(dict.fromkeys(out))


def writing(row: dict, company: str = "", role: str = "") -> list[dict]:
    """The shared writing check, and the dash and exclamation mark rows of the letter check."""
    from .pasted_letter import marks_check
    found = in_letter(row["answer"], company or "", role or "", pasted=True, kind="answer", banned=True)
    return found + [{"group": "wording", "found": x["said"], "sentence": "", "where": ""} for x in marks_check(row["answer"]) if not x["ok"]]


def check(row: dict, master: dict, bank: dict | None = None, added: list[str] = (), company: str = "", role: str = "") -> list[dict]:
    """[{"kind": "limit", "writing" or "fact", "tone": "fail" or "warn", "found", "sentence", "against"}]. Nothing is changed or stopped."""
    if not row["answer"].strip():
        return []
    c, out = counted(row["answer"], row["unit"], row["most"]), []
    if c["cut"]:
        out.append({"kind": "limit", "tone": "fail", "found": f"Over the limit: {cut_said(c, row['unit'])}", "sentence": "", "against": ""})
    out += [{"kind": "writing", "tone": "fail" if x["group"] == LEFTOVER else "warn", "found": x["found"], "sentence": x["sentence"], "against": ""} for x in writing(row, company, role)]
    return out + [{"kind": "fact", "tone": "warn", "found": a, "sentence": s, "against": b} for a, s, b in facts(row, master, bank, list(added))]


def summary(rows: list[dict], company: str = "", role: str = "") -> tuple[list[dict], int]:
    """For the History list: (the writing signs, how many answers are over their limit). A private answer's words are not in it."""
    signs = [{**x, "found": "a private answer" if is_private(r) else x["found"], "sentence": "", "where": f"Answer {n}"} for n, r in enumerate(rows, 1) if r["answer"].strip()
             for x in writing(r, company, role)]
    return signs, sum(bool(counted(r["answer"], r["unit"], r["most"])["cut"]) for r in rows)


def exported(rows: list[dict]) -> str:
    """For the .zip of a run. Of a private one, only the question."""
    return "\n\n".join(f"{n}. {r['question']}\nLimit: {limit_said(r)}\n\n{'(Private, not exported)' if is_private(r) else r['answer'] or '(no answer)'}" for n, r in enumerate(rows, 1)) + "\n"
