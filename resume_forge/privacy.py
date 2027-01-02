"""Privacy scan of everything sent to the LLM, and request logging."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(r"https?://\S+|www\.\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|edu|gov|me|co|ai|app|in|us|uk)\b(?:/\S*)?",
                 re.I)
PHONE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{8,}\d(?![\w.])")
# For job postings and own-data checks: a number may end a sentence ("call (555) 010-0199.").
PHONE_LOOSE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{8,}\d(?!\w)")
ADDRESS = re.compile(
    r"\b\d{1,6}\s+(?:[A-Z][a-z]+\s){1,4}(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|"
    r"Court|Ct|Place|Pl|Terrace|Ter|Parkway|Pkwy|Circle|Cir|Highway|Hwy)\b\.?"
    r"|\b(?:Apt|Suite|Unit)\s*#?\s*\d+\b|\b\d{5}(?:-\d{4})?\b(?=\s*$)")

# A word of its own at the end ("Cisco" has none), and not the "Co." of "Tiffany & Co."
_COMPANY_SUFFIX = re.compile(r"(?<!&)(?<!\band)[\s,]+\(?(?:Pvt\.?|Private|Pte\.?|Pty\.?|Ltd\.?|Limited|Inc\.?|Incorporated|"
                             r"LLC|L\.L\.C\.?|LLP|PLC|Corp\.?|Corporation|Co\.?|GmbH|"
                             r"(?-i:AG|L\.?P\.?|S\.?A\.?|B\.?V\.?|N\.?V\.?))\)?\s*$", re.I)


class PrivacyError(Exception):
    pass


def _phone_like(match: str) -> bool:
    return len(re.sub(r"\D", "", match)) >= 10


def company_core(name: str) -> str:
    core = name
    for _ in range(3):
        core = _COMPANY_SUFFIX.sub("", core).strip(" ,.")
    return core


def sensitive_terms(master: dict) -> list[str]:
    """Candidate name, last name and employer names that must never leave."""
    terms = []
    name = master["header"][0] if master.get("header") else ""
    if name:
        terms.append(name)
        parts = name.split()
        if len(parts) > 1 and len(parts[-1]) >= 3:
            terms.append(parts[-1])
        if parts and len(parts[0]) >= 3:
            terms.append(parts[0])
    for job in master.get("experience", []):
        for t in (job.get("company", ""), company_core(job.get("company", ""))):
            if t and len(t) >= 3 and t not in terms:
                terms.append(t)
    # contact details from the header, in case one is quoted in a bullet
    for line in master.get("header", [])[1:]:
        terms.extend(EMAIL.findall(line))
    return terms


def _named(name: str, text: str) -> bool:
    """Whether the text has this name. One of several words counts in any case; one word, which can also be an ordinary
    word, only as it is written or in ALL CAPITALS."""
    forms = [name] if " " in name else dict.fromkeys((name, name.upper()))
    return re.search(rf"(?<!\w)(?:{'|'.join(map(re.escape, forms))})(?!\w)", text, re.I if " " in name else 0) is not None


def scan_text(text: str, terms: list[str], label: str, contact: bool = True) -> list[str]:
    found = []
    if contact:
        for m in EMAIL.findall(text):
            found.append(f"{label}: email {m!r}")
        for m in URL.findall(text):
            found.append(f"{label}: URL {m!r}")
        for m in PHONE.findall(text):
            if _phone_like(m):
                found.append(f"{label}: phone number {m.strip()!r}")
        for m in ADDRESS.findall(text):
            found.append(f"{label}: street address {m!r}")
    for t in terms:
        if _named(t, text):
            found.append(f"{label}: protected name {t!r}")
    return found


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def own_data(master: dict) -> dict:
    """The candidate's own data, from the master: full and last name, employer names (as
    written and without Inc/LLC), and the emails, links and phone numbers in the header."""
    name = master["header"][0].strip() if master.get("header") else ""
    names = [name] if name else []
    parts = name.split()
    if len(parts) > 1 and len(parts[-1]) >= 3:
        names.append(parts[-1])
    companies = []
    for job in master.get("experience", []):
        for t in (job.get("company", ""), company_core(job.get("company", ""))):
            if t and len(t) >= 3 and t not in companies:
                companies.append(t)
    emails, links, phones = [], [], []
    for line in master.get("header", [])[1:]:
        emails += EMAIL.findall(line)
        rest = EMAIL.sub(" ", line)
        links += [re.sub(r"^(?:https?://)?(?:www\.)?", "", u).rstrip("/.,").lower() for u in URL.findall(rest)]
        phones += [_digits(p)[-10:] for p in PHONE_LOOSE.findall(rest) if _phone_like(p)]
    return {"names": names, "companies": companies, "emails": emails, "links": [u for u in links if u],
            "phones": phones}


def own_data_found(text: str, master: dict, label: str) -> list[str]:
    """Only the candidate's own data in text (used for anything that comes from the JD,
    which is full of other people's emails, numbers and links)."""
    own = own_data(master)
    found = []
    low = text.lower()
    for t in own["names"] + own["companies"]:
        if _named(t, text):
            kind = "your name" if t in own["names"] else "your employer"
            found.append(f"{label}: {kind} {t!r}")
    for e in own["emails"]:
        if e.lower() in low:
            found.append(f"{label}: your email {e!r}")
    for u in own["links"]:
        if u in low:
            found.append(f"{label}: your link {u!r}")
    for m in PHONE_LOOSE.findall(text):
        if _phone_like(m) and _digits(m)[-10:] in own["phones"]:
            found.append(f"{label}: your phone number {m.strip()!r}")
    return found


def check_own_data(text: str, master: dict, label: str) -> None:
    found = own_data_found(text, master, label)
    if found:
        raise PrivacyError("Stopped before calling the AI. The job description contains your own data:\n  - "
                           + "\n  - ".join(found) + "\nRemove it from the posting text and run again.")


JD_DERIVED = ("jd", "requirements")


def scan_request(system: str, payload: dict, master: dict) -> list[str]:
    """Scan everything that will be sent.

    Candidate-derived parts are scanned for contact details and protected names. Parts
    that come from the job posting are scanned only for the candidate's own data."""
    terms = sensitive_terms(master)
    found = []
    found += scan_text(system, terms, "system message")
    for key, value in payload.items():       # every candidate-derived part, scanned fully
        if key not in JD_DERIVED:
            found += scan_text(json.dumps(value, ensure_ascii=False), terms, key)
    for key in JD_DERIVED:
        if key in payload:
            found += own_data_found(json.dumps(payload[key], ensure_ascii=False), master, key)
    return found


def check_request(system: str, payload: dict, master: dict) -> None:
    found = scan_request(system, payload, master)
    if found:
        raise PrivacyError("Stopped before calling the AI. The outgoing request contains:\n  - "
                           + "\n  - ".join(found))


# A key someone typed or a provider repeated. Such text is never kept, sent, logged or shown.
# It may follow a line end that is written as \\n, as in a log or a request.
_SHAPES = (r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))(?:(?:sk|xai|hf|ghp|gho|gsk|pk|rk|nvapi|glpat|xox[abprs])[-_][A-Za-z0-9_\-]{16,}|"
           r"github_pat_\w{16,}|AIza[\w\-]{20,}|AQ\.[\w\-]{20,}|AKIA[A-Z0-9]{12,}")
KEY = re.compile(_SHAPES + r"|(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{32,})|://[^/\s]*@|[?&][\w\-]*(?:key|token|secret|auth)[\w\-]*=", re.I)
# The same in ordinary text, where a link may hold a long id and a word may hold "key": the secret part alone.
_IN_TEXT = re.compile(
    _SHAPES + r")|(?<![\w/=&?.%+\-])(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{32,}(?!\w)"
    r"|(?<=://)[^/\s:@\"\\]+:[^/\s@\"\\]+(?=@)"
    r"|(?P<name>[?&](?:[\w\-]*[_\-])?(?:api_?key|key|token|secret|password)=)[^\s&\"'<>\\)]{8,}", re.I)
HIDDEN = "[hidden: it looks like a key]"
KEY_TYPED = ("This has text that looks like a key, so nothing was saved or sent. That part was taken out of the box. "
             "Check the rest and try again. Keys stay in Windows.")


def has_key(text) -> bool:
    return bool(_IN_TEXT.search(str(text)))


def master_has_key(master: dict) -> bool:
    """In what the resume says. The hashes stored with it only look like keys."""
    return has_key({k: v for k, v in master.items() if k not in ("source_hash", "master_file_hash")})


def hide_keys(text: str, put: str = HIDDEN) -> str:
    return _IN_TEXT.sub(lambda m: (m["name"] or "") + put, text)


def without_keys(data, put: str = HIDDEN):
    """The same data with every key in its texts hidden."""
    if isinstance(data, str):
        return hide_keys(data, put)
    if isinstance(data, dict):
        return {without_keys(k, put): without_keys(v, put) for k, v in data.items()}
    return [without_keys(v, put) for v in data] if isinstance(data, (list, tuple)) else data


class KeylessLog:
    """A text file that never gets a key: what is written is checked line by line."""

    def __init__(self, file):
        self._file, self._rest = file, ""

    def write(self, text: str) -> int:
        *lines, self._rest = (self._rest + text).split("\n")
        if lines:
            self._file.write(hide_keys("\n".join(lines) + "\n"))
        return len(text)

    def flush(self) -> None:
        self._file.flush()

    def close(self) -> None:
        if self._rest:
            self._file.write(hide_keys(self._rest))
            self._rest = ""
        self._file.close()

    def __getattr__(self, name):
        return getattr(self._file, name)


def log_exchange(logs_dir: str | Path, kind: str, data, stamp: str | None = None) -> Path:
    logs_dir = Path(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    path = logs_dir / f"{stamp}_{kind}.json"
    path.write_text(json.dumps(without_keys(data), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
