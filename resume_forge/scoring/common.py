"""Helpers shared by Layer A and Layer C: contact details, dates, section headings."""
from __future__ import annotations

import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")

# One pattern per way of writing a month and year. "May" is left out: it is the same in every
# style. Year-only dates ("2022") are left out too: they appear in plain text too often.
DATE_STYLES = {
    "short month (Apr 2024)": re.compile(r"\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?\s+\d{4}\b"),
    "full month (April 2024)": re.compile(r"\b(?:January|February|March|April|June|July|August|September|"
                                          r"October|November|December)\s+\d{4}\b"),
    "numbers (04/2024)": re.compile(r"(?<![\d/])(?:0?[1-9]|1[0-2])/\d{4}\b"),
    "year first (2024-04)": re.compile(r"\b\d{4}-(?:0[1-9]|1[0-2])\b"),
}

# A heading is standard when it holds one of these words (resume-forge's own list).
STANDARD_HEADING_WORDS = [
    "summary", "profile", "objective", "skills", "competencies", "experience", "employment",
    "work history", "projects", "education", "certifications", "certificates", "licenses", "training",
    "awards", "honors", "publications", "volunteer", "leadership", "activities", "languages",
    "interests", "coursework", "research", "achievements",
]


def has_email(text: str) -> bool:
    return bool(EMAIL.search(text))


def has_phone(text: str) -> bool:
    return bool(PHONE.search(text))


def date_styles(texts: list[str]) -> dict[str, list[str]]:
    """{style: [examples]} for every month-and-year date written in the texts."""
    out: dict[str, list[str]] = {}
    for t in texts:
        for style, rx in DATE_STYLES.items():
            for m in rx.finditer(t or ""):
                out.setdefault(style, []).append(m.group())
    return out


def standard_heading(text: str) -> bool:
    low = re.sub(r"\s+", " ", text.lower().replace("&", " and ")).strip()
    return any(re.search(rf"\b{re.escape(w)}\b", low) for w in STANDARD_HEADING_WORDS)
