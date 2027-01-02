"""M5: clean a job description before anything else reads it.

1. Hidden text goes: HTML comments (even one never closed), script and style blocks,
   elements marked hidden (the hidden attribute, display:none, visibility:hidden) with
   everything inside them, then any remaining tags, and zero-width characters. A person
   reading the posting never sees this text, so it can only be there to steer a machine.
2. Entities are decoded (&amp; becomes &) and blank lines are tidied.
3. Contact details go: emails, phone numbers and links. Job postings are full of recruiter
   addresses and apply links; none of them says what the job needs.

The counts go in report.md. The cleaned text is the only JD used from then on.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

from .privacy import EMAIL, PHONE_LOOSE, _phone_like
from .textutil import ZERO_WIDTH

COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
BLOCK = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?(?:</\1\s*>|\Z)", re.S | re.I)
HIDDEN_ATTR = r"(?:\shidden(?=[\s=>/])|style\s*=\s*[\"'][^\"']*(?:display\s*:\s*none|visibility\s*:\s*hidden)" \
              r"|aria-hidden\s*=\s*[\"']true)"
TAG = re.compile(r"</?[A-Za-z][\w:-]*(?:\s[^<>]*)?/?>")
# Links: a scheme or www, or a lowercase domain with a common ending. Lowercase only, so
# tool names such as ASP.NET are never taken for links; Node.js has no such ending.
LINK = re.compile(r"(?:https?://|www\.)\S+|(?<![\w@.-])[a-z0-9-]+(?:\.[a-z0-9-]+)*\."
                  r"(?:com|org|net|io|dev|edu|gov|co|ai|app|us|uk|jobs|careers)\b(?:/\S*)?")
TRAILING = ".,;:!?)]}'\""


@dataclass
class CleanJD:
    text: str
    hidden_removed: int = 0                         # visible characters of hidden text removed
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)


def _visible(text: str) -> int:
    return sum(1 for c in text if not c.isspace())


def _remove_hidden_elements(text: str) -> str:
    """Drop every element whose opening tag marks it hidden, with its contents."""
    opener = re.compile(rf"<([A-Za-z][\w:-]*)\b[^<>]*{HIDDEN_ATTR}[^<>]*>", re.I)
    while True:
        m = opener.search(text)
        if not m:
            return text
        tag = m.group(1)
        depth, pos = 1, m.end()
        pair = re.compile(rf"<(/?){re.escape(tag)}\b[^<>]*>", re.I)
        end = len(text)
        for t in pair.finditer(text, pos):
            if t.group(0).endswith("/>"):
                continue
            depth += -1 if t.group(1) else 1
            if depth == 0:
                end = t.end()
                break
        text = text[:m.start()] + " " + text[end:]


def _cut(text: str, pattern: re.Pattern, keep=lambda s: True) -> tuple[str, list[str]]:
    found: list[str] = []

    def repl(m):
        s = m.group(0)
        core = s.rstrip(TRAILING)
        if not keep(core):
            return s
        found.append(core)
        return " " + s[len(core):]
    return pattern.sub(repl, text), found


def clean_jd(raw: str) -> CleanJD:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    before = _visible(text)
    text = COMMENT.sub(" ", text)
    text = BLOCK.sub(" ", text)
    text = _remove_hidden_elements(text)
    text = TAG.sub(" ", text)
    text = "".join(c for c in text if c not in ZERO_WIDTH)
    hidden = before - _visible(text)
    text = html.unescape(text).replace("\u00a0", " ")

    text, emails = _cut(text, EMAIL)                # before links, so no domain is left behind
    text, links = _cut(text, LINK)
    text, phones = _cut(text, PHONE_LOOSE, _phone_like)

    lines = [re.sub(r" ([.,;:!?)])", r"\1", re.sub(r"[ \t]+", " ", ln)).strip() for ln in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return CleanJD(text=text, hidden_removed=hidden, emails=emails, phones=phones, links=links)
