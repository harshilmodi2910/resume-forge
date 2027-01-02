"""The writing check: signs of AI writing, and what a chat or a template left behind. After Wikipedia's "Signs of AI writing".

It only points at text: it never changes it, and no score, truth check or retry reads it. The words are in docs/cover_letter_rules.md
too, and a test keeps both lists equal. No AI is asked."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable

from .rules import BANNED_WORDS, LETTER_BANNED, MESSAGE_BANNED
from .textutil import strip_bold

LEFTOVER, WORDING, NOTE = "leftover", "wording", "note"
_ORDER = {LEFTOVER: 0, WORDING: 1, NOTE: 2}

# The word as the rules file has it: every form of it.
SIGNS = {
    "crucial": r"crucial(?:ly)?", "pivotal": r"pivotal(?:ly)?", "key role": r"key roles?", "vital": r"vital(?:ly)?",
    "significant shift": r"significant shifts?", "valuable insights": r"valuable insights?", "enhance": r"enhanc(?:e[sd]?|ing|ements?)",
    "showcase": r"showcas(?:e[sd]?|ing)", "underscore": r"underscor(?:e[sd]?|ing)", "highlight": r"highlight(?:s|ed|ing)?", "testament": r"testaments?",
    "landscape": r"landscapes?", "tapestry": r"tapestr(?:y|ies)", "intricate": r"intrica(?:te(?:ly)?|cy|cies)", "meticulous": r"meticulous(?:ly)?",
    "garner": r"garner(?:s|ed|ing)?", "bolstered": r"bolster(?:s|ed|ing)?", "boasts": r"boast(?:s|ed|ing)?", "vibrant": r"vibrant(?:ly)?",
    "foster": r"foster(?:s|ed|ing)?", "evolving": r"evolv(?:e[sd]?|ing)", "enduring": r"endur(?:e[sd]?|ing)", "align with": r"align(?:s|ed|ing|ment)? with",
    "resonate with": r"resonat(?:e[sd]?|ing) with", "Additionally": r"Additionally", "serves as": r"serv(?:e[sd]?|ing) as", "stands as": r"(?:stand(?:s|ing)?|stood) as",
    "represents": r"represent(?:s|ed|ing)?", "functions as": r"function(?:s|ed|ing)? as", "associated with": r"associat(?:e[sd]?|ing) with",
    "in connection with": r"in connection with", "connected to": r"connect(?:s|ed|ing)? to", "rather than": r"rather than", "according to": r"according to",
    "based on available information": r"based on (?:the )?available information", "while details are limited": r"while details (?:are|were) limited",
    "not widely documented": r"not widely documented", "despite these challenges": r"despite (?:these|this|those|the) challenges?"}
AVOID = ", ".join(SIGNS)
_WORDS = re.compile("|".join(rf"(?P<w{n}>(?<![\w-]){p}(?![\w-]))" for n, p in enumerate(SIGNS.values())), re.I)
_NAMES = list(SIGNS)
_BANNED = [re.compile(rf"(?<![\w-]){re.escape(w)}(?![\w-])", re.I) for w in sorted(dict.fromkeys(BANNED_WORDS + MESSAGE_BANNED + LETTER_BANNED), key=len, reverse=True)]

# before "highlight", these make it a noun: "one highlight", "the main highlight"
_NOUN_BEFORE = {"a", "an", "the", "my", "your", "our", "its", "their", "his", "her", "this", "that", "one", "another", "each", "every", "no", "some", "two", "three",
                "main", "key", "career", "biggest", "real", "first", "other", "many", "few", "several", "and"}
_NOUN_AFTER = re.compile(r"\s*(?:$|[,.:;!?)]|(?:of|was|is|were|are|for|in|from|reel)\b)", re.I)

_TAIL = re.compile(r",\s+(?P<ing>(?:highlight|reflect|ensur|contribut|showcas|underscor|emphasi[sz])ing(?: to)?)\b(?!.*,\s+(?:(?:and|but|so) )?I\b)[^.?!;]*[.?!]*[\"')]*$", re.I)
_NOT_JUST = re.compile(r"(?:\bnot|n't) (?:just|only|merely|simply)\b[^.?!]*?\bbut\b", re.I)
_NOT_BUT = re.compile(r"(?:\bnot|n't) (?:an?|the|my|one|about|because|by|for|from|in|on|to|with|as)\b[^.?!;,]*,\s*but\b(?! (?:I|we|it|they|he|she|you|there)\b)", re.I)
_HYPHEN = re.compile(r"(?<=[A-Za-z)\"'%])\s+-\s+(?=[A-Za-z(\"'])")
_TEAM = r"(?:the|your|this|their|its|our) (?:\w+ )?(?:company|companies|organi[sz]ation|firm|business|team|teams|department)"
_MEANS = r"(?:reflect|signal|mark|demonstrate)(?:s|e?d)|signall?ed|marked"
_THREE = re.compile(r"(?P<a>[\w+#/-]+(?:\.[\w]+)?), (?P<b>[\w+#/.-]+(?: [\w+#/.-]+){0,3}?),? (?:and|or|&) (?P<c>[\w+#/-]+(?: [\w+#/-]+){0,3})")
_SMALL = {"a", "an", "the", "at", "in", "on", "of", "for", "to", "with", "by", "from", "and", "or", "as", "my", "i", "is", "was"}

_LEFT = [re.compile(p) for p in (
    r"\[[^\[\]\n]{1,80}\](?!\()", r"(?i:\(\s*add\b[^()\n]*\bhere\s*\))", r"\bPASTE\w*_\w+", r"\bINSERT\b(?! INTO\b)", r"\b(?:19|20)XX\b", r"(?<![A-Za-z0-9])XX+(?![A-Za-z])",
    r"(?i:(?<![@\w.-])(?:https?://)?(?:[\w-]+\.)*example\.(?:com|org|net)\b(?:/[^\s,;)]*)?)")]
_MARKDOWN = [re.compile(p) for p in (r"\[[^\]\n]+\]\([^)\s]+\)", r"\*\*", r"##+", r"```")]
_START = r"^[\s*_#>\"'-]*"
_CHAT = [re.compile(p) for p in (_START + r"(?P<x>Here(?: is|'s| are))\b", r"(?i:(?P<x>\bI hope (?:this|that|it) helps))", r"(?i:(?P<x>\blet me know\b))", _START + r"(?P<x>Would you like)\b",
                                 _START + r"(?P<x>Certainly)\b", _START + r"(?P<x>Of course)\b")]
_CHAT_LINE = re.compile(_START + r"(?P<x>(?i:word count)|Notes?|NOTES?)[*_]*:")
_SPLIT = re.compile(r"(?<=[.!?])(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bDr\.)(?<!\bInc\.)(?<!\bLtd\.)(?<!\bCo\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bU\.S\.)\s+")


# ------------------------------------------------------------------ one sentence

def _plain(text: str) -> str:
    return (text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').replace("\u00a0", " ")


def _sentences(text: str) -> list[str]:
    """By paragraph: a line break inside one is only a space."""
    return [s for block in re.split(r"\n\s*\n", text) for s in _SPLIT.split(" ".join(block.split())) if s]


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _plain(strip_bold(text)).lower()))


def _verb(s: str, m: re.Match) -> bool:
    """Is this "highlight" or "highlights" a verb? Judged by the words beside it."""
    if m[0].lower() not in ("highlight", "highlights"):
        return True
    before = re.findall(r"[\w']+", s[:m.start()])
    return bool(before) and before[-1].lower() not in _NOUN_BEFORE and not _NOUN_AFTER.match(s, m.end())


def _wording(s: str, names: Iterable[str], letter: bool, banned: bool) -> list[tuple[int, int, str, str]]:
    """(start, end, what is said, the words that make it one), patterns first."""
    out: list[tuple[int, int, str, str]] = []
    if m := _TAIL.search(s):
        out.append((m.start(), m.end("ing"), f'an ending with "{m["ing"]}"', m["ing"]))
    for p in (_NOT_JUST, _NOT_BUT):
        if m := p.search(s):
            out.append((*m.span(), "not X, but Y", m[0]))
            break
    out += [(*m.span(), "a spaced hyphen as a dash", " - ") for m in list(_HYPHEN.finditer(s))[:1]]
    if letter:
        who = "|".join([_TEAM, *(re.escape(n) for n in names)])
        if m := re.search(rf"(?<!\w)(?:{who})(?:'s?)?(?: (?!I\b|my\b|that\b|which\b|who\b|where\b)[\w'-]+){{0,8}}? (?P<v>{_MEANS})\b", s, re.I):
            out.append((*m.span("v"), f"{m['v']}, said about the company or team", m["v"]))
    named = [m.span() for n in names for m in re.finditer(rf"(?<!\w){re.escape(n)}(?!\w)", s, re.I)]
    words = [(*m.span(), m[0], m[0]) for m in _WORDS.finditer(s) if (_NAMES[int(m.lastgroup[1:])] != "highlight" or _verb(s, m))
             and (_NAMES[int(m.lastgroup[1:])] != "Additionally" or not s[:m.start()].strip(" *_\"'"))]
    if banned:
        words += [(*m.span(), m[0], m[0]) for p in _BANNED for m in p.finditer(s)]
    for a, b, said, why in words:
        if not any(x <= a and b <= y for x, y in named) and not any(a < y and x < b for x, y, *_ in out):
            out.append((a, b, said, why))
    return sorted(out)


def _leftovers(s: str, markdown: bool) -> list[tuple[int, str]]:
    out: list[tuple[int, int, str]] = []
    for p in _LEFT + (_MARKDOWN if markdown else []):
        for m in p.finditer(s):
            if not any(m.start() < y and x < m.end() for x, y, _ in out):
                out.append((m.start(), m.end(), m[0].rstrip(".")))
    return list(dict((said, (at, said)) for at, _, said in sorted(out, reverse=True)).values())[::-1]


def _chat(line: str) -> list[tuple[str, str]]:
    """(the sentence, the words) for one line of pasted text."""
    if m := _CHAT_LINE.search(line):
        return [(line.strip(), m["x"] + ":")]
    return [(s, m["x"]) for s in _SPLIT.split(line.strip()) for p in _CHAT if (m := p.search(s))]


def _sign(group: str, found: str, sentence: str, where: str = "") -> dict:
    return {"group": group, "found": found, "sentence": sentence, "where": where}


# ------------------------------------------------------------------ the same three things twice

def _root(word: str) -> str:
    word = word.lower().removesuffix("'s")
    return word[:-3] + "y" if word.endswith("ies") and len(word) > 4 else word[:-1] if word.endswith("s") and not word.endswith("ss") and len(word) > 3 else word


def _threes(sentences: list[str]) -> list[tuple[str, str]]:
    """(the later sentence, the list) for each list of three that was there before."""
    seen: list[tuple[list[str], set[str], dict[str, str]]] = []         # the first two words, their roots, the words of the third
    out = []
    for s in sentences:
        for m in _THREE.finditer(s):
            two = [m["a"], m["b"].split()[-1]]
            last = {_root(w): w for w in m["c"].split() if w.lower() not in _SMALL}
            keys = {_root(w) for w in two}
            for first, had, ends in seen:
                same = next((x for x in ends for y in last if len(had | {x}) == 3 and had | {x} == keys | {y}), None)
                if same:
                    out.append((s, f"the same list of three again: {first[0]}, {first[1]} and {ends[same]}"))
                    break
            else:
                seen.append((two, keys, last))
    return out


# ------------------------------------------------------------------ a letter or message

def in_letter(text: str, company: str = "", role: str = "", *, pasted: bool = False, kind: str = "cover_letter", banned: bool = False, boxes: Iterable[str] = (),
              where: str = "") -> list[dict]:
    """pasted: it came from a chat, so chatbot leftovers count. boxes: other text that goes into the file, such as the greeting, checked for leftovers only.
    banned: the banned words of the rules are listed too, for a letter that no other check reads."""
    text, names = _plain(text), [n for n in (" ".join(_plain(company).split()), " ".join(_plain(role).split())) if len(n) > 1]
    sentences, out = _sentences(text), []
    for s in [*(_plain(b) for b in boxes if b), *sentences]:
        out += [_sign(LEFTOVER, said, s, where) for _, said in _leftovers(s, True)]
    if pasted:
        out += [_sign(LEFTOVER, said, s, where) for line in text.split("\n") for s, said in _chat(line)]
    for s in sentences:
        out += [_sign(WORDING, said, s, where) for *_, said, _ in _wording(s, names, True, banned)]
    out += [_sign(WORDING, said, s, where) for s, said in _threes(sentences)]
    if kind == "cover_letter" and sentences and not re.search(r"[:;()]", text):
        out.append(_sign(NOTE, "No colon, semicolon or parentheses in the whole letter", "", where))
    return _sorted(out)


def _sorted(found: list[dict]) -> list[dict]:
    return sorted({tuple(x.items()): x for x in found}.values(), key=lambda x: _ORDER[x["group"]])


def of_draft(d, company: str = "", role: str = "", where: str = "") -> list[dict]:
    """d: a messages.Draft, written by the tool or pasted."""
    from .external import made_in_chat
    p = d.pasted
    if p:
        whole = " ".join(d.paragraphs)
        text = "\n".join(x if not x or " ".join(x.split()) in whole else "" for x in (" ".join(y.split()) for y in p["text"].replace("\r\n", "\n").split("\n")))
        body = "\n\n".join(d.paragraphs)
        found = in_letter(body, p["company"], p["role"], banned=True, boxes=[d.greeting, p["company"], p["role"]], where=where)
        return _sorted(found + [_sign(LEFTOVER, said, s, where) for line in _plain(text).split("\n") for s, said in _chat(line)])
    return in_letter(d.body, company, role, kind=d.kind, pasted=made_in_chat([d.provider]), boxes=[d.greeting, d.subject], where=where)


# ------------------------------------------------------------------ a resume

def in_resume(units: Iterable[tuple[str, str | None]], *, added: Iterable[str] = (), others: Iterable[str] = (), known: str = "", company: str = "", role: str = "",
              pasted: bool = False, where: str = "") -> list[dict]:
    """units: each bullet or summary line with its text in the master (None: there is none, so all of it is new). Only new words count.
    added: skill names the master does not have. others: titles, dates and the like, for leftovers only. known: the whole master."""
    known, names, out = _plain(known).casefold(), [n for n in (company, role) if len(n) > 1], []

    def left(text: str) -> None:
        for s in _sentences(_plain(text)):
            out.extend(_sign(LEFTOVER, said, s, where) for _, said in _leftovers(s, False) if said.casefold() not in known)
            out.extend(_sign(LEFTOVER, said, x, where) for x, said in (_chat(s) if pasted else []) if x.casefold() not in known)
    for text, source in units:
        had, before = _tokens(source or ""), _plain(strip_bold(source or ""))
        left(text)
        for s in _sentences(_plain(strip_bold(text))):
            for *_, said, why in _wording(s, names, False, False):
                old = _HYPHEN.search(before) if why == " - " else (_NOT_JUST.search(before) or _NOT_BUT.search(before)) if said == "not X, but Y" else _tokens(why) <= had
                if not old:
                    out.append(_sign(WORDING, said, s, where))
    for name in added:
        left(name)
        out += [_sign(WORDING, said, name, where) for *_, said, why in _wording(_plain(name), names, False, False) if why != " - "]
    for text in others:
        left(text)
    return _sorted(out)


def _bullets_of(master: dict) -> dict[str, str]:
    return {b["id"]: b["text"] for part in ("experience", "projects") for e in master.get(part) or [] for b in e["bullets"]}


def _whole(master: dict) -> str:
    from .pasted_resume import master_text
    return "\n".join([master_text(master), *(x["text"] if isinstance(x, dict) else str(x) for x in master.get("summary") or []), json.dumps(master, ensure_ascii=False)])


def _text(x) -> str:
    return x["text"] if isinstance(x, dict) else str(x)


def of_run(plan: dict | None, master: dict, added: Iterable[str], company: str = "", role: str = "", where: str = "") -> list[dict]:
    """The tailored resume of a run, beside the master version it was made from."""
    from .report import change_groups
    if not plan:
        return []
    ids, whole = _bullets_of(master), _whole(master)
    units: list[tuple[str, str | None]] = [(_text(x), whole) for x in plan.get("summary") or []]
    for _, rows in change_groups(plan):
        units += [(r["text"], "\n".join([r["master"], *(ids.get(i, "") for i in r["merged_from"])])) for r in rows]
    return in_resume(units, added=added, known=whole, company=company or "", role=role or "", where=where)


def of_pasted(pasted, master: dict, checked: list[dict] | None, added: Iterable[str], company: str = "", role: str = "", where: str = "") -> list[dict]:
    """pasted: a pasted_resume.Pasted. checked: its rows beside the master, which name the closest bullet."""
    from .pasted_resume import CLOSE
    from .validators import similarity
    whole, theirs = _whole(master), list(_bullets_of(master).values())
    near = {r["text"]: r["source"] for r in checked or [] if r["number"]}

    def source(text: str) -> str | None:
        if text in near:
            return near[text] or None
        best = max(((similarity(t, text), t) for t in theirs), default=(0, ""))
        return best[1] if best[0] >= CLOSE else None
    entries = pasted.experience + pasted.projects
    units = [(x["text"], whole) for x in pasted.summary] + [(b["text"], source(b["text"])) for e in entries for b in e["bullets"]]
    others = [v for e in entries for v in e.values() if isinstance(v, str)] + [x for s in pasted.skills for x in (s["label"], *s["items"])]
    return in_resume(units, added=added, others=others, known=whole, company=company, role=role, pasted=True, where=where)


def of_answer(answer: dict, master: dict) -> list[dict]:
    """The leftovers in an answer pasted from a chat, before anything is built from it. [job 1] stands for an employer there."""
    whole = _whole(master)
    lines = [*(answer.get("summary") or []), *(b["text"] for part in ("experience", "projects") for e in answer.get(part) or [] for b in e["bullets"]),
             *(i for s in answer.get("skills") or [] for i in s["items"])]
    letter = re.sub(r"\[\s*job\s*#?\s*\d+\s*\]", "the company", " ".join(s["text"] for s in answer.get("cover_letter") or []), flags=re.I)
    return leftovers(in_resume([], others=lines, known=whole, pasted=True, where="Resume") + in_letter(letter, pasted=True, where="Cover letter"))


# ------------------------------------------------------------------ the entries of History

def leftovers(found: list[dict]) -> list[dict]:
    return [x for x in found if x["group"] == LEFTOVER]


def counted(found: list[dict]) -> dict:
    """What the pill says. Notes don't count."""
    return {"count": sum(x["group"] != NOTE for x in found), "red": bool(leftovers(found))}


def of_made(m: dict, master: dict) -> list[dict]:
    """A Just want file entry."""
    from .messages import Draft
    from .pasted_resume import PasteError, read
    data, form, out = m["data"], m["form"], []
    if (form.get("resume") or "").strip():
        try:
            added = data["added"] if "added" in data else (data.get("resume") or {}).get("missing") or []
            out += of_pasted(read(form["resume"]), master, m["checked"], added, form.get("company") or "", form.get("role") or "", "Resume")
        except PasteError:                              # saved by an older version of the format
            pass
    if data.get("letter"):
        out += of_draft(Draft.from_dict(data["letter"]), where="Cover letter")
    return _sorted(out)


def of_owner(r: dict, master: dict, messages: list[dict]) -> list[dict]:
    """A run with its letters and messages, or a Letters entry with them."""
    from .messages import KINDS
    out = of_run(r["plan"], master, r.get("added") or [], r["company"], r["role"], "Resume") if isinstance(r["id"], int) else []
    for m in messages:
        out += of_draft(m["draft"], r["company"] or "", r["role"] or "", KINDS[m["kind"]])
    return _sorted(out)


_KNOWN: dict[tuple, dict] = {}


def pill_of(key: tuple, raw: Iterable, make) -> dict:
    """What the History list shows for one entry. It is worked out again only when the entry changed. raw: everything it depends on."""
    at = (*key, hashlib.sha256("\0".join(str(x) for x in raw).encode("utf-8", "replace")).hexdigest())
    if at not in _KNOWN:
        if len(_KNOWN) > 5000:
            _KNOWN.clear()
        found = make()
        _KNOWN[at] = {**counted(found), "said": list(dict.fromkeys(f"{x['where']}: {x['found']}" for x in found if x["group"] != NOTE))}
    return _KNOWN[at]
