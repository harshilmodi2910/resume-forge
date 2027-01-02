"""The engine's messages in the words of the pages: a file or a command becomes the page to use.
The terminal, and what History stores, keep the engine's own words."""
from __future__ import annotations

import re

from markupsafe import Markup, escape

WORDS = [(re.compile(a), b) for a, b in (
    (r" Copy config\.example\.yaml to config\.yaml and put your own values in it\.", ""),
    (r" \(python -m resume_forge [^)]*\)", ""),
    (r", used with --skills auto\b", ", used without a review"),
    (r"\bword_timeout_seconds\b", "Word time limit"),
    (r"\bprofile\.yaml\b", "your profile"), (r"\bconfig\.yaml\b", "Settings"),
    (r"\bLayer A\b", "resume quality"), (r"\bLayer B\b", "job match"), (r"\bLayer C\b", "file check"))]
LINKS = [(re.compile(rf"\b(in|to|from) ({name})\b"), at) for name, at in (("your profile", "/settings/profile"), ("Settings", "/settings"))]


def about_file(text: str) -> Markup:
    """What is wrong with config.yaml, for the page that replaces it: the file is named, but nothing is to be done by hand."""
    return Markup(escape(WORDS[0][0].sub("", text)))


def plain(text: str) -> str:
    for find, put in WORDS:
        text = find.sub(put, text)
    return "Y" + text[1:] if text.startswith("your profile") else text


def linked(text: str) -> Markup:
    """The same, with links to the pages it names. Everything else is escaped."""
    out = str(escape(plain(text or "")))
    for find, at in LINKS:
        out = find.sub(rf'\1 <a href="{at}">\2</a>', out)
    out = re.sub(r"\bin (\d{8}_\d{6}_error\.json)", r'in <a href="/settings/maintenance/logs/\1">this log</a>', out)
    return Markup(out)
