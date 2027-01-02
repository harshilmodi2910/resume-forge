"""Code checks on AI proposals (resume_forge_spec.md Section 9.2).

Every failure is a string that starts with its check number, for example
"V8: commas or semicolons removed (source 3, rewrite 1)". A failing bullet is
retried, then falls back to the master text.

Single-bullet checks live here (V3 to V12, V16 markup, V18, V19). Checks that need the
whole answer (V1, V13 to V15, V17) are in tailor.evaluate, using the helpers below.

The word lists for V19 (outcome words), the alias groups used by V4 and V5, and the
English lookalikes come from the truth: block of config.yaml (TruthRules).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache

from .rules import (ACRONYM, BULLET_WORDS, DASHES, LENGTH, ING_TAIL, NUMBER, acronym_explained, first_verb, past_of,  # noqa: F401
                    wording_issues)
from .textutil import ZERO_WIDTH, strip_bold, words_said

# Spec 9.3: equal-strength synonyms only. Anything not listed is a V6 failure.
VERB_SYNONYMS: dict[str, list[str]] = {
    "analyzed": ["investigated", "examined"],
    "monitored": ["tracked"],
    "conducted": ["ran", "performed"],
    "developed": ["built"],
    "built": ["developed", "created"],
    "resolved": ["fixed", "troubleshot"],
    "configured": ["set up"],
    "managed": ["administered"],
    "inspected": ["examined", "analyzed"],
    "wrote": ["developed", "built", "created"],
    "utilized": ["used"],
}

OWNERSHIP_WORDS = ["supervision", "supervised by", "supported", "assisted", "contributed", "helped",
                   "under the guidance"]
HYPHENATED = re.compile(r"(?<![\w/])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+(?![\w/])")
SLASHED = re.compile(r"(?<!\S)[^\s/]+(?:/[^\s/]+)+")
WORD = re.compile(r"[a-z0-9][a-z0-9+#&'./-]*")

# H1: counts and multiples written as words are numbers too. Values are compared, so
# "two" and "2" are the same fact, and "doubled" and "2x" are the same claim.
NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
    "nineteen": "19", "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60",
    "seventy": "70", "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000",
    "dozen": "12", "dozens": "12",
}
MULTIPLE_WORDS = {
    "double": "2x", "doubled": "2x", "doubling": "2x", "twice": "2x", "twofold": "2x",
    "triple": "3x", "tripled": "3x", "tripling": "3x", "threefold": "3x",
    "quadrupled": "4x", "fourfold": "4x", "tenfold": "10x",
    "half": "0.5x", "halved": "0.5x", "halving": "0.5x",
}
TIMES = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?[x\u00d7](?![\w])", re.I)
ALPHA = re.compile(r"[A-Za-z]+")
# Dates: month names count only with a capital (so the verb "may" is not May), and quarters.
MONTH = re.compile(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
                   r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b\.?")
QUARTER = re.compile(r"\b[Qq]([1-4])\b")
# H2: a word, split later on hyphens and slashes ("Wazuh-based" -> "Wazuh", "based").
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#&.']*")


@dataclass
class TruthRules:
    """The truth: block of config.yaml. Empty lists switch the matching part off."""
    outcome_words: list[str] = field(default_factory=list)
    aliases: list[list[str]] = field(default_factory=list)
    english_lookalikes: list[str] = field(default_factory=list)

    @classmethod
    def from_cfg(cls, cfg: dict) -> "TruthRules":
        t = cfg.get("truth") or {}
        groups = [[str(n).strip() for n in g if str(n).strip()] for g in (t.get("aliases") or [])
                  if isinstance(g, (list, tuple))]
        return cls([str(w).strip().lower() for w in t.get("outcome_words") or [] if str(w).strip()],
                   [g for g in groups if len(g) > 1],
                   [str(w).strip() for w in t.get("english_lookalikes") or [] if str(w).strip()])

    def exact_case(self, term: str) -> bool:
        """Acronyms (no lowercase letter) and English lookalikes match only with exact capitals."""
        return _case_matters(term, tuple(self.english_lookalikes))

    def names_for(self, term: str) -> list[str]:
        """The term and every alias of it."""
        return list(_names_for(term, tuple(map(tuple, self.aliases))))

    def present(self, term: str, text: str) -> bool:
        """The term, or one of its aliases, is written in the text (case rule applied)."""
        return any(_has(n, text, case=self.exact_case(n)) for n in self.names_for(term))

    def alias_words(self, text: str) -> set[str]:
        """Lowercase words of every name in each alias group that the text mentions."""
        out: set[str] = set()
        for g in self.aliases:
            if any(_has(n, text, case=self.exact_case(n)) for n in g):
                for n in g:
                    out.update(_name_parts(n))
        return out


@dataclass
class EditPolicy:
    min_similarity: float = 0.6
    max_new_words: int = 6

    @classmethod
    def from_cfg(cls, cfg: dict) -> "EditPolicy":
        ep = cfg.get("edit_policy") or {}
        return cls(float(ep.get("min_similarity", 0.6)), int(ep.get("max_new_words", 6)))


# ---------------------------------------------------------------- helpers

def equal_verb(master_verb: str, new_verb: str) -> bool:
    master_verb, new_verb = master_verb.lower(), new_verb.lower()
    return new_verb == master_verb or new_verb in VERB_SYNONYMS.get(master_verb, [])


def synonym_for(verb: str, avoid: set[str]) -> str | None:
    """An approved equal-strength synonym not in `avoid` (for the V17 fix)."""
    for s in VERB_SYNONYMS.get(verb.lower(), []):
        if s not in avoid:
            return s
    return None


def facts_in(text: str) -> dict[str, str]:
    """Every number, number word, multiple and date in the text: {value: as written}.

    "two" gives {"2": "two"}, "3x" gives {"3": "3", "3x": "3x"}, "doubled" gives {"2x": "doubled"},
    "in March" gives {"month:mar": "March"}, "Q3" gives {"quarter:3": "Q3"}. The first word of
    the text is skipped for months, since a bullet starts with its verb."""
    out: dict[str, str] = {}
    for n in NUMBER.findall(text):
        out.setdefault(n.replace(",", ""), n)
    for m in TIMES.finditer(text):
        out.setdefault(m.group(1) + "x", m.group(0))
    for w in ALPHA.findall(text):
        low = w.lower()
        if low in NUMBER_WORDS:
            out.setdefault(NUMBER_WORDS[low], w)
        elif low in MULTIPLE_WORDS:
            out.setdefault(MULTIPLE_WORDS[low], w)
    first = re.match(r"\s*\S+", text)
    start = first.end() if first else 0
    for m in MONTH.finditer(text, start):
        out.setdefault("month:" + m.group(1)[:3].lower(), m.group(0))
    for m in QUARTER.finditer(text):
        out.setdefault("quarter:" + m.group(1), m.group(0))
    return out


def _name_parts(text: str) -> set[str]:
    """Lowercase words of a text, split on hyphens and slashes too."""
    return {part.lower().rstrip(".'") for t in TOKEN.findall(text) for part in re.split(r"[-/]", t) if part}


def new_names(text: str, sources: list[str], truth: "TruthRules", known: list[str] = ()) -> list[str]:
    """H2: capitalized or mixed-case words in the rewrite that its source lines do not have.

    Skipped: the first word, a word right after the end of a sentence, numbers, month names
    and quarters (V3 checks those), an acronym the source spells out (V4's rule), words of
    an alias group the source mentions, and words of terms already reported (`known`)."""
    joined = " ".join(sources)
    have: set[str] = set()
    for s in sources:
        have |= _name_parts(s)
        have |= truth.alias_words(s)
    for k in known:
        have |= _name_parts(k)
    out: list[str] = []
    for i, m in enumerate(TOKEN.finditer(text)):
        before = text[:m.start()].rstrip()
        if i == 0 or before.endswith((".", "!", "?")):
            continue
        for part in re.split(r"[-/]", m.group(0)):
            part = part.rstrip(".'")
            if part.endswith("'s"):
                part = part[:-2]
            if not part or part[0].isdigit() or MONTH.fullmatch(part) or QUARTER.fullmatch(part):
                continue
            if not (part[0].isupper() or any(c.isupper() for c in part[1:])):
                continue
            if part.lower() in have or part in out:
                continue
            if part.isupper() and acronym_explained(part, joined):
                continue
            out.append(part)
    return out


IRREGULAR_RESULTS = {"drove": "driv", "led": "lead", "cut": "cut", "cuts": "cut"}


def _result_root(word: str) -> str:
    """The family of a result word: reduce, reduces, reduced and reducing share one root."""
    w = word.lower()
    if w in IRREGULAR_RESULTS:
        return IRREGULAR_RESULTS[w]
    for end in ("ing", "ied", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[: -len(end)] + ("y" if end == "ied" else "")
            if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiouls":
                w = w[:-1]                       # cutting -> cutt -> cut
            break
    return w[:-1] if w.endswith("e") and len(w) > 3 else w


def new_outcomes(text: str, source: str, truth: "TruthRules") -> list[str]:
    """H3: result words in the rewrite whose family is not in the source line(s)."""
    roots = {_result_root(w) for w in ALPHA.findall(source)}
    out: list[str] = []
    for word in truth.outcome_words:
        if not _has(word, text, case=False):
            continue
        if " " in word:
            head = word.split()[0]
            # "results in" shares a family with "resulted"; "led to" never borrows from the verb "Led"
            if _has(word, source, case=False) or (head not in IRREGULAR_RESULTS and _result_root(head) in roots):
                continue
        elif _result_root(word) in roots:
            continue
        if word not in out:
            out.append(word)
    return out


# One run asks these three the same questions many thousands of times, so the answers are kept.
@lru_cache(maxsize=20_000)
def _names_for(term: str, aliases: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
    low = term.lower()
    out = [term]
    for g in aliases:
        if any(n.lower() == low for n in g):
            out += [n for n in g if n.lower() != low]
    return tuple(out)


@lru_cache(maxsize=20_000)
def _case_matters(term: str, lookalikes: tuple[str, ...]) -> bool:
    return not any(c.islower() for c in term) or term.lower() in {w.lower() for w in lookalikes}


@lru_cache(maxsize=100_000)
def _has(term: str, text: str, case: bool) -> bool:
    flags = 0 if case else re.I
    return re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text, flags) is not None


def tools_in(text: str, tools: list[str]) -> list[str]:
    """Tools-index terms written in the text (case-sensitive: tool names keep their capitals)."""
    return [t for t in tools if _has(t, text, case=True)]


def words(text: str) -> list[str]:
    return [w.strip(".,;:()'\"") for w in WORD.findall(text.lower()) if w.strip(".,;:()'\"")]


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, words(a), words(b)).ratio()


def new_words(text: str, sources: list[str]) -> list[str]:
    have = set()
    for s in sources:
        have.update(words(s))
    return [w for w in words(text) if w not in have]


JOINING = {"a", "an", "and", "the"}


def _lost(source: str, text: str) -> list[str]:
    """Words and numbers of the source, small joining words aside, that the text has fewer times."""
    left = Counter(words(source)) - Counter(words(text))
    return [w for w in left if w not in JOINING]


def restructured_ending(text: str, source: str) -> str | None:
    """The text with its ending put back as ", reducing ..." when all it did there was turn that into
    "and reduced ...": every other word and number is still on its own side of it. Else None.
    The first verb is left to V6."""
    source = strip_bold(source).strip()
    tail = ING_TAIL.search(source)
    if not tail:
        return None
    ing = tail.group(1)
    new = re.match(rf"(.*\S)\s+and\s+{past_of(ing)}\b(.*)$", text, re.I | re.S)
    if not new:
        return None
    opener = len(first_verb(source).split())
    head = " ".join(source[:tail.start()].split()[opener:])
    if _lost(head, new.group(1)) or _lost(source[tail.end(1):], new.group(2)):
        return None
    return f"{new.group(1).rstrip(',')}, {ing}{new.group(2)}"


def result_cut(text: str, source: str) -> list[str]:
    """What a rewrite lost of the result tacked on at the end of its source line."""
    source = strip_bold(source).strip()
    tail = ING_TAIL.search(source)
    if not tail:
        return []
    ing = tail.group(1)
    kept = _result_root(ing) in {_result_root(w) for w in ALPHA.findall(text)}
    return ([] if kept else [ing.lower()]) + _lost(source[tail.end(1):], text)


def hidden_chars(text: str) -> list[str]:
    return sorted({f"U+{ord(c):04X}" for c in text if c in ZERO_WIDTH})


def new_fact_problems(text: str, sources: list[str], tools: list[str], truth: "TruthRules",
                      known: list[str] = ()) -> list[tuple[str, list[str]]]:
    """V3 and V4 for any text: numbers and dates, tools or terms, and names its sources lack."""
    joined, out = " ".join(sources), []
    have = facts_in(joined)
    extra = [shown for value, shown in facts_in(text).items() if value not in have]
    if extra:
        out.append(("numbers or dates", extra))
    # an alias of a source term is the same term
    new_tools = [t for t in tools_in(text, tools) if not truth.present(t, joined)
                 and not (t.isupper() and acronym_explained(t, joined))]
    covered = " ".join(new_tools)
    for acr in sorted(set(ACRONYM.findall(text))):
        if truth.present(acr, joined) or acr in covered or acronym_explained(acr, joined) or QUARTER.fullmatch(acr):
            continue
        new_tools.append(acr)
    new_tools = [t for t in new_tools if not any(t != o and t in o for o in new_tools)]
    if new_tools:
        out.append(("tools or terms", sorted(set(new_tools))))
    names = new_names(text, sources, truth, known=[*new_tools, *known])
    if names:
        out.append(("names", names))
    return out


# ------------------------------------------------------------- one bullet

def check_bullet(text: str, source: str, *, merged: list[str] | tuple = (), tools: list[str],
                 jd: str = "", policy: EditPolicy | None = None, truth: TruthRules | None = None) -> list[str]:
    """Run V3 to V12, V16 (markup), V18 and V19 on one proposed bullet.

    `source` is the master bullet with this id; `merged` are master bullets of the same
    job whose details were merged in (spec 7.1). `truth` holds the config word lists.
    Returns failures, empty if it passes."""
    policy = policy or EditPolicy()
    truth = truth or TruthRules()
    fails: list[str] = []
    text = text.strip()
    all_src = " ".join([source, *merged])
    if not text:
        return ["V9: text is empty"]

    hid = hidden_chars(text)
    if hid:
        fails.append("V18: hidden characters " + ", ".join(hid))
    if "**" in text or "__" in text:
        fails.append("V16: bold markup (**) inside text; return bold terms in bold_terms instead")
    plain = text.replace("**", "")

    # V3 no new numbers, number words, multiples or dates
    # V4 no new tools (tools index, unexplained acronyms), then no other new name
    new_facts = facts_in(plain)
    for what, items in new_fact_problems(plain, [source, *merged], tools, truth):
        fails.append(f"{'V3' if what.startswith('numbers') else 'V4'}: {what} not in the source bullet: " + ", ".join(items))

    # V5 detail retention (details of this bullet; merged bullets lend details, they need not give all)
    own_facts = facts_in(source)
    lost_numbers = [shown for value, shown in own_facts.items()
                    if not value.startswith(("month:", "quarter:")) and value not in new_facts]
    lost_tools = [t for t in tools_in(source, tools) if not truth.present(t, plain)]
    lost_tools = [t for t in lost_tools if not any(t != o and t in o for o in lost_tools)]
    if lost_numbers or lost_tools:
        fails.append("V5: details removed: " + ", ".join(lost_numbers + lost_tools))

    # V6 verb strength
    mv, nv = first_verb(source), first_verb(plain)
    if not equal_verb(mv, nv):
        allowed = VERB_SYNONYMS.get(mv, [])
        hint = f" (allowed: {', '.join(allowed)})" if allowed else " (keep the master's verb)"
        fails.append(f"V6: starting verb changed from '{mv}' to '{nv}'{hint}")

    # V7 similarity and new words
    sim = max(similarity(source, plain), similarity(all_src, plain) if merged else 0.0)
    if sim < policy.min_similarity:
        fails.append(f"V7: too different from the master bullet (similarity {sim:.2f}, "
                     f"minimum {policy.min_similarity})")
    added = new_words(plain, [source, *merged])
    if len(added) > policy.max_new_words:
        fails.append(f"V7: {len(added)} new words (maximum {policy.max_new_words}): " + ", ".join(added))

    # V8 punctuation kept; a result joined with "and" may give up its one comma if nothing else is lost
    kept = restructured_ending(plain, source) or plain
    src_marks = source.count(",") + source.count(";")
    new_marks = kept.count(",") + kept.count(";")
    if new_marks < src_marks:
        fails.append(f"V8: commas or semicolons removed (source has {src_marks}, rewrite has {new_marks})")
    lost_hyph = [h for h in dict.fromkeys(HYPHENATED.findall(source)) if not _has(h, plain, case=False)]
    lost_slash = [w.strip(".,;:()") for w in dict.fromkeys(SLASHED.findall(source))
                  if w.strip(".,;:()") and w.strip(".,;:()").lower() not in plain.lower()]
    if lost_hyph or lost_slash:
        fails.append("V8: hyphenated or slashed words removed: " + ", ".join(lost_hyph + lost_slash))

    # V9 length
    n = len(plain.split())
    if not BULLET_WORDS[0] <= n <= BULLET_WORDS[1]:
        fails.append(f"V9: {words_said(n)} (must be {LENGTH})")

    # V10 banned words and patterns, V11 dashes
    issues = wording_issues(plain, source)
    if DASHES.search(plain):
        fails.append("V11: contains an em or en dash")
    issues = [i for i in issues if "dash" not in i]
    if issues:
        fails.append("V10: " + "; ".join(issues))

    # V19 no invented results
    results = new_outcomes(plain, all_src, truth)
    if results:
        fails.append("V19: result words not in the master line: " + ", ".join(results))

    # V12 ownership scope
    lost_scope = [w for w in OWNERSHIP_WORDS if _has(w, source, case=False) and not _has(w, plain, case=False)]
    if lost_scope:
        fails.append("V12: scope wording removed: " + ", ".join(lost_scope))
    return fails


def check_bold(terms: list[str], text: str, jd: str, names=None) -> list[str]:
    """V16 for one bullet's bold_terms: at most 2, each in the JD and in the bullet, short,
    not a plain number, and (when names is given, a jdmatch.BoldNames) a skill or tool name
    from the master's skills or the JD's required skills."""
    fails = []
    if len(terms) > 2:
        fails.append(f"V16: {len(terms)} bold terms (maximum 2)")
    for t in terms:
        if not t.strip():
            fails.append("V16: empty bold term")
        elif len(t.split()) > 4:
            fails.append(f"V16: bold term too long: {t!r}")
        elif re.fullmatch(r"[\d.,%+\s]+", t):
            fails.append(f"V16: bold on a plain number: {t!r}")
        elif not _has(t, text, case=True):
            fails.append(f"V16: bold term not a whole word or phrase in the bullet: {t!r}")
        elif t.lower() not in jd.lower():
            fails.append(f"V16: bold term not in the JD: {t!r}")
        elif names is not None and not names.allows(t):
            fails.append(f"V16: bold term is not a skill or tool name: {t!r}")
    return fails


def check_summary_line_chars(lines: list[str]) -> list[str]:
    fails = []
    for line in lines:
        hid = hidden_chars(line)
        if hid:
            fails.append("V18: hidden characters in the summary " + ", ".join(hid))
        if "**" in line:
            fails.append("V16: bold markup (**) in the summary")
    return fails


def find_whole(term: str, text: str) -> int:
    """Index of the first whole-word occurrence of term in text, or -1."""
    m = re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text)
    return m.start() if m else -1
