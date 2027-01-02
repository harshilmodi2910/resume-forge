"""Text cleanup shared by extraction, checks and document building."""
from __future__ import annotations

import re

ZERO_WIDTH = "\u200b\u200c\u200d\ufeff\u2060\u00ad"
_ZW_TABLE = dict.fromkeys(map(ord, ZERO_WIDTH), None)

_QUOTES = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
}
_SPACES = {"\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ", "\u200a": " "}

# A tab, or three or more spaces, is a layout gap (for example between a job
# line and its dates). It becomes a single "\t" separator.
_LAYOUT_GAP = re.compile(r"[ ]*\t[\t ]*| {3,}")
_MULTI_SPACE = re.compile(r" {2,}")

SEP = "\t"


def clean_chars(text: str) -> str:
    """Remove invisible characters and straighten quotes and spaces."""
    text = text.translate(_ZW_TABLE)
    for src, dst in _QUOTES.items():
        text = text.replace(src, dst)
    for src, dst in _SPACES.items():
        text = text.replace(src, dst)
    return text


def clean_line(text: str) -> str:
    """Clean one line: characters, layout gaps to a tab, collapse spaces."""
    text = clean_chars(text).replace("\r", "").replace("\n", " ")
    # Spaces around a pipe are a separator, not a layout gap.
    text = re.sub(r"[ \t]*\|[ \t]*", " | ", text)
    text = _LAYOUT_GAP.sub(SEP, text)
    text = _MULTI_SPACE.sub(" ", text)
    return text.strip(" \t")


def segments(line: str) -> list[str]:
    """Split a cleaned line at its layout gaps."""
    return [s.strip() for s in line.split(SEP) if s.strip(" |")]


def norm_ws(text: str) -> str:
    """Collapse all whitespace (tabs included) to single spaces."""
    return re.sub(r"\s+", " ", text).strip()


def words_said(n: int) -> str:
    return f"{n} word{'' if n == 1 else 's'}"


def pages_said(n: int, words: bool = False) -> str:
    """"1 page", "2 pages", or "one page", "two pages" with words."""
    return f"{ {1: 'one', 2: 'two'}.get(n, n) if words else n} page{'' if n == 1 else 's'}"


def strip_bold(text: str) -> str:
    """Remove **bold** markers."""
    return text.replace("**", "")


def split_top_level(text: str, seps: tuple[str, ...] = (",",)) -> list[str]:
    """Split on commas that are not inside parentheses or brackets.

    "AWS (EC2, S3, IAM, VPC), Git" -> ["AWS (EC2, S3, IAM, VPC)", "Git"]
    """
    out, depth, buf, i = [], 0, "", 0
    while i < len(text):
        ch = text[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if depth == 0:
            hit = next((s for s in seps if text.startswith(s, i)), None)
            if hit:
                out.append(buf)
                buf = ""
                i += len(hit)
                continue
        buf += ch
        i += 1
    out.append(buf)
    return [s.strip() for s in out if s.strip()]


_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
          r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
_SEASON = r"(?:Spring|Summer|Fall|Autumn|Winter)"
_POINT = rf"(?:(?:{_MONTH}|{_SEASON}),?\s+\d{{4}}|\d{{1,2}}/\d{{4}}|\d{{4}})"
_RANGE = rf"{_POINT}\s*(?:-|\u2013|\u2014|to)\s*(?:{_POINT}|Present|Current|Now|Ongoing)"
DATES_TAIL = re.compile(rf"(?:^|\s|\||,)\s*((?:{_RANGE})|(?:{_POINT}))\s*$", re.I)
DATES_FULL = re.compile(rf"^\s*((?:{_RANGE})|(?:{_POINT}))\s*$", re.I)


def find_dates(segment: str) -> tuple[str, str] | None:
    """Return (rest, dates) if the segment ends with a date or date range."""
    m = DATES_TAIL.search(segment)
    if not m:
        return None
    dates = m.group(1).strip()
    rest = segment[: m.start(1)].rstrip(" |,").strip()
    return rest, dates
