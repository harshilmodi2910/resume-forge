"""Match JD requirements to the candidate's own text (skill items, bullets).

Used by skill trimming (spec 7.3: items the job asks for are protected, and the least
JD-relevant items go first) and by report.md (each requirement is shown, in the master but
not shown, or missing). A requirement matches a text by:

1. a requirement category from config (jd_match.categories): "scripting languages" matches
   a text naming Python, Bash or PowerShell. One way only, and never used by truth checks;
2. a synonym: a name in the requirement is swapped for the other names of its alias group (truth.aliases), so
   "Microsoft Office" matches "Microsoft 365" and "AD administration" matches "Active Directory Administration";
3. the same name without spaces: "Mac OS" matches "macOS";
4. the whole name: every word of it, less the ones that only say what kind of thing it is ("tools", "platforms",
   "fundamentals"). In a bullet the words must stand close together, but the word for the activity may be anywhere in
   it, in another form: "Analyzed ... logs" is log analysis. One shared word is never a match: "Security Operations"
   is not operating systems, and "network traffic" is neither networking nor network security. A specific name also
   counts as the general name it implies (IMPLIES, jd_match.implies): "Wazuh SIEM (Ubuntu)" proves Linux. One way
   only, and never used by truth checks.

5. a synonym or the name of a field from match_names.py ("incident management" is incident response, and TCP/IP is
   networking). One way only, for matching only, and said with the proof (Hit.via).

A certification matches only its exact name or a listed alias (CERTIFICATIONS,
jd_match.certifications), never another text that shares words with it. A maker's name may be left out only before a
product that is known without it (match_names.PRODUCTS): "Sentinel" is Microsoft Sentinel, and "teams" are not
Microsoft Teams.

Acronyms are compared whole (HTTPS is not HTTP) and English lookalikes (Excel) need exact
capitals, as in the truth checks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from .convert import skill_atoms
from .match_names import CERTIFICATIONS, FIELDS, IMPLIES, PRODUCTS, SYNONYMS
from .validators import TruthRules, _has

GENERIC = {
    "a", "an", "and", "or", "the", "of", "in", "on", "for", "with", "to", "etc", "such", "as", "including",
    "skill", "skills", "tool", "tools", "experience", "knowledge", "understanding", "strong", "working",
    "good", "ability", "security", "information", "technology", "technologies", "language", "languages",
    "framework", "frameworks", "concept", "concepts", "management", "analysis", "attack", "attacks",
    "fundamentals", "practices", "system", "systems", "related", "using", "use", "solid", "proficiency",
}
# Longest first, so escalate, escalated, escalating and escalation all become "escal".
_SUFFIXES = (("ations", ""), ("ation", ""), ("ating", ""), ("ated", ""), ("ates", ""), ("ate", ""),
             ("ies", "y"), ("ing", ""), ("ed", ""), ("s", ""))


@lru_cache(maxsize=20_000)
def _stem(word: str) -> str:
    if not any(c.islower() for c in word):          # acronyms stay whole: HTTPS is not HTTP
        return word.lower()
    w = word.lower()
    for suf, rep in _SUFFIXES:
        if w.endswith(suf) and not w.endswith("ss") and len(w) - len(suf) >= 3:
            w = w[: len(w) - len(suf)] + rep
            break
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]
    return w


GENERIC_STEMS = {_stem(w) for w in GENERIC}


def _tokens(text: str) -> list[str]:
    text = re.sub(r"\bNIST SP (?=\d)", "NIST ", text)   # NIST SP 800-61 is NIST 800-61
    text = re.sub(r"(?<=\w)-(?=\w)", "", text)        # anti-spam -> antispam, Defense-in-Depth -> DefenseinDepth
    return [_stem(t) for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9+#&]*", text)]


def _content(text: str) -> list[str]:
    words = list(dict.fromkeys(_tokens(text)))
    return [w for w in words if w not in GENERIC_STEMS] or words


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9+#]", "", text.lower())


# Words of a requirement that only say what kind of thing it is, or how well to know it.
_FILLER = {_stem(w) for w in (
    "a an and or the of in on for with to etc such as including skill skills tool tools experience knowledge understanding strong working good "
    "ability technology technologies language languages framework frameworks concept concepts fundamentals practices related using use solid "
    "proficiency attack attacks platform platforms solution solutions software product products service services").split()}
_PRODUCT_SYSTEMS = {"windows", "linux", "unix", "macos"}         # "Windows systems" is Windows; "operating systems" is a name of its own
_SYSTEM = _stem("systems")
_CLOUDS = {"aws", "azure", "gcp"}               # "AWS cloud" is AWS
# A skill of one word that is not the thing it is made from: networking is not every mention of a network.
_OWN_WORDS = {"networking", "switching", "ticketing", "scripting", "routing", "engineering", "programming", "accounting", "computing"}
# The word for an activity -> how its other forms begin ("Analyzed", "Managed", "Responded")
_ACTIVITY = {_stem("analysis"): "analy", _stem("management"): "manag", _stem("response"): "respon", _stem("assessment"): "assess",
             _stem("administration"): "admin"}


# A long name that would be left with only one of these is not shortened: "web technologies" is not every "web".
_COMMON = {_stem(w) for w in ("access account administration alert analysis analytics application asset automation business cloud computer data database design development device "
                              "digital email endpoint event file incident information internet it log management mobile network office password project report risk security server "
                              "software support team threat user vulnerability web").split()}
# "Designed and optimized database schemas" is one action on one thing, so this "and" is no distance. Any other "and" is.
_TWO_ACTIONS = re.compile(r"\b([a-z]+(?:ed|ing)) (?:and|or) (?=[a-z]+(?:ed|ing)\b)", re.I)
_SMALL = {_stem(w) for w in "a an the of in on for with to".split()}
_ABOUT_SECURITY = {_stem(w) for w in ("alerts", "incidents", "logs", "passwords", "threats", "vulnerability", "wireless")}
# What a requirement may say around the name of a field or a synonym: "networking fundamentals", "basic networking"
_AROUND = re.compile(r"^(?:basic|general|strong)\s+|\s+(?:fundamentals|basics|concepts|principles|knowledge|skills|technologies)$", re.I)


def _is_activity(word: str) -> bool:
    return _stem(word) in _ACTIVITY or word.lower().endswith(("ing", "ation"))


def _whole_name(req: str, text: str, short: bool, implied: set[str] = frozenset(), exact: bool = False, near: bool = False) -> bool:
    """True when text has the whole name req (see 4. above). short: a skill item or a label, where the words may stand apart.
    exact: req is another name of what was asked, so no word of it may be missing. near: the activity must stand close too."""
    words = list(dict.fromkeys((w, _stem(w)) for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9+#&]*", re.sub(r"(?<=\w)-(?=\w)", "", re.sub(r"\bNIST SP (?=\d)", "NIST ", req)))))
    name = [(w, st) for w, st in words if st not in _FILLER] or words
    if len(name) > 1 and any(w.lower() in _PRODUCT_SYSTEMS or not any(c.islower() for c in w) and w != "IT" for w, _ in name):
        name = [(w, st) for w, st in name if st != _SYSTEM] or name
    if any(w.lower() in _CLOUDS for w, _ in name):
        name = [(w, st) for w, st in name if st != "cloud"] or name
    if any(w.lower() == "operating" for w, _ in name) and not re.search(r"\boperating\b", text, re.I):
        return False                            # "System Operations" is no operating system
    if len(words) > 1 and (exact or len(name) == 1 and name[0][1] in _COMMON):
        name = [(w, st) for w, st in words if st not in _SMALL and st not in ("and", "or")] or words      # "web services" is not "web"
    rest = [(w, st) for w, st in name if st not in _VENDOR_STEMS]
    if rest and not exact and any(p <= {st for _, st in rest} for p in _PRODUCT_STEMS):
        name = rest                             # "Sentinel" is Microsoft Sentinel, and "teams" are not Microsoft Teams
    if not name:
        return False
    if len(name) > 1 and len(rest) < len(name) and not short:      # "Microsoft 365, with access controls" is not Microsoft Access
        have, want = _tokens(text), {st for _, st in name if st not in _ACTIVITY}
        return all(any(h == st or h.startswith(_ACTIVITY[st]) for h in have) for _, st in name if st in _ACTIVITY) and any(want <= set(have[i:i + len(want) + 1]) for i in range(len(have)))
    less = [(w, st) for w, st in name if w.lower() != "security"]
    if not exact and 1 < len(less) < len(name) and any(st in _ABOUT_SECURITY for _, st in less) and any(_is_activity(w) for w, _ in less) \
            and _has_name(less, text, short, implied, False):
        return True                             # firewall alerts that are monitored are security alert monitoring
    return _has_name(name, text, short, implied, exact, near)


def _has_name(name: list[tuple[str, str]], text: str, short: bool, implied: set[str], exact: bool, near: bool = False) -> bool:
    have = _tokens(_TWO_ACTIONS.sub(r"\1 ", text))
    if len(name) == 1:
        w, st = name[0]
        if w.lower() in _OWN_WORDS:
            return re.search(rf"\b{re.escape(w)}\b", text, re.I) is not None
        return st in implied or st in have

    def is_said(st: str, words: list[str]) -> bool:
        return any(h == st or h.startswith(_ACTIVITY.get(st, "\0")) for h in words)
    if short and not near:
        return all(st in have or st in implied for _, st in name)
    acts = [st for w, st in name if _is_activity(w)] if not near else []
    things = [st for _, st in name if st not in acts] or [st for _, st in name]
    if things and len(things) < len(name) and not all(is_said(st, have) or not exact and st in _ACTIVITY and len(things) > 1 for st in acts):
        return False                            # "a detection gap" is detection gap analysis, but one word alone never is
    have = [h for h in have if h in things or not (h.isdigit() or h in _SMALL)]
    room = len(things) + (2 if len(things) > 1 else 0)
    return any(all(is_said(st, have[i:i + room]) if near else st in have[i:i + room] for st in things) for i in range(len(have)))


def _default_implies() -> dict[str, list[str]]:
    return {k: list(v) for k, v in IMPLIES.items()}


_SAYS_CERT = re.compile(r"\bcertifi(?:ed|cations?)\b", re.I)
_EXAM_CODE = re.compile(r"\([^)]*\)|\b[A-Z]{2,3}\d?-[A-Z]?\d{2,4}\b")

# Makers of many unrelated products.
VENDORS = {"amazon", "aws", "cisco", "comptia", "fortinet", "google", "ibm", "microsoft", "oracle", "vmware"}
_VENDOR_STEMS = {_stem(w) for w in VENDORS}

_PRODUCT_STEMS = [{_stem(w) for w in re.findall(r"[A-Za-z0-9]+", p.replace("-", ""))} for ps in PRODUCTS.values() for p in ps]

@lru_cache(maxsize=20_000)
def cert_name(text: str) -> str:
    """Only the name: "CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2025" -> "comptia security+"."""
    name = re.split(r"\||\t|\s[-\u2013]\s", text, maxsplit=1)[0]
    name = re.sub(r"\b(?:certifications?|certificate|cert)\s*$", "", _EXAM_CODE.sub(" ", name).strip(), flags=re.I)
    return re.sub(r"\s+", " ", name).strip(" .,;:").lower()


def _lookup(names: dict[str, list[str]], req: str) -> tuple[str, list[str]]:
    """(the name as listed, what counts as it) for a requirement that is this name."""
    said = _AROUND.sub("", _AROUND.sub("", " ".join(req.replace("&", " and ").split()))).lower()
    return next(((k, v) for k, v in names.items() if k.lower() in (said, said + "s")), ("", []))


def _listed(name: str, text: str) -> bool:
    """A name from match_names.py is in text: a single word as it is written there, a phrase with all its words close together."""
    if " " not in name:
        return _has(name, text, case=name == "Windows" or not any(c.islower() for c in name))
    return _whole_name(name, text, False, exact=True, near=True)


@dataclass(frozen=True)
class Hit:
    """How a requirement matched a text."""
    score: float = 0.0
    kind: str = ""              # "" by its own name, "alias" (truth.aliases), "synonym" or "field" (match_names.py, jd_match)
    asked: str = ""             # the name that was asked for
    name: str = ""              # the name that is in the text

    @property
    def via(self) -> str:
        """ "synonym: incident management = incident response", or "" when it matched by its own name."""
        return f"{'field name' if self.kind == 'field' else 'synonym'}: {self.asked} = {self.name}" if self.kind else ""


_NO = Hit()


@dataclass
class JDMatcher:
    truth: TruthRules = field(default_factory=TruthRules)
    categories: dict[str, list[str]] = field(default_factory=dict)     # lowercase requirement -> terms
    basic_terms: list[str] = field(default_factory=list)               # basic protocols, bolded last
    implies: dict[str, list[str]] = field(default_factory=_default_implies)   # general -> specific names
    certifications: list[list[str]] = field(default_factory=lambda: [list(g) for g in CERTIFICATIONS])

    @classmethod
    def from_cfg(cls, cfg: dict) -> "JDMatcher":
        jm = cfg.get("jd_match") or {}
        cats = jm.get("categories") or {}
        basic = jm.get("basic_terms") or []
        implies = _default_implies()
        for k, v in (jm.get("implies") or {}).items():
            if isinstance(v, (list, tuple)):
                have = implies.setdefault(str(k).strip(), [])
                have += [str(t).strip() for t in v if str(t).strip() and str(t).strip() not in have]
        certs = [list(g) for g in CERTIFICATIONS]
        certs += [[str(n) for n in g] for g in (jm.get("certifications") or []) if isinstance(g, (list, tuple))]
        return cls(TruthRules.from_cfg(cfg),
                   {str(k).strip().lower(): [str(t).strip() for t in (v or []) if str(t).strip()]
                    for k, v in cats.items() if isinstance(v, (list, tuple))},
                   [str(t).strip() for t in basic if str(t).strip()], implies, certs)

    def implied_tokens(self, text: str) -> set[str]:
        """Word stems of the general names that the specific names in text prove (Ubuntu -> linux)."""
        out: set[str] = set()
        for general, specific in self.implies.items():
            if any(self.truth.present(s, text) for s in specific):
                out.update(_tokens(general))
        return out

    def is_basic(self, term: str) -> bool:
        """A basic protocol (jd_match.basic_terms, or an alias of one)."""
        names = {n.lower() for n in self.truth.names_for(term.strip())}
        return any(b.lower() in names for b in self.basic_terms)

    def category_terms(self, req: str) -> list[str]:
        return self.categories.get(re.sub(r"\s+", " ", req.strip().lower()), [])

    def __post_init__(self):
        self._certs = [{cert_name(n) for n in g} for g in self.certifications]
        self._known_certs = set().union(*self._certs)
        self._names: dict[str, list[tuple[str, str, str]]] = {}

    def _cert_names(self, name: str) -> set[str]:
        """This certification's name and its listed aliases."""
        return {name}.union(*(g for g in self._certs if name in g))

    def cert_choices(self, req: str) -> list[str]:
        """The certifications a requirement names, any of which meets it ("Security+ or CySA+"),
        or [] when it does not ask for one."""
        known, whole = self._known_certs, cert_name(req)
        if whole in known:
            return [whole]
        parts = [cert_name(p) for p in re.split(r"\s+or\s+|/|,", req) if cert_name(p)]
        if len(parts) > 1 and all(p in known for p in parts):
            return parts
        return [whole] if whole and _SAYS_CERT.search(req) else []

    def _named(self, req: str) -> list[tuple[str, str, str]]:
        """The requirement under each of its names, with the alias that was swapped and what for: as written, a long name and the
        short one it has in brackets by themselves, and each with a name in it swapped for its aliases."""
        if req in self._names:
            return self._names[req]
        out = [(req, "", "")]
        if m := re.fullmatch(r"(.+?)\s*\(([A-Z][A-Z0-9&/+-]{1,9})\)", req.strip()):
            out = [(m.group(1), "", ""), (m.group(2), "", "")]
        for g in self.truth.aliases:
            for r, a, b in list(out):
                for n in g:
                    name = re.compile(rf"(?<![\w-]){re.escape(n)}(?![\w-])", 0 if n.isupper() else re.I)
                    if name.search(r):
                        out += [(name.sub(lambda _, other=other: other, r), a or n, other) for other in g if other != n]
                        break
        self._names[req] = list({r: (r, a, b) for r, a, b in reversed(out)}.values())[::-1]
        return self._names[req]

    def how(self, req: str, text: str, short: bool = True, fields: bool = True, own_words: bool = False) -> Hit:
        """Whether text has the requirement, by its own name, by an alias, or by a name of match_names.py. fields=False leaves out
        the field names, and own_words=True the synonyms too: for what an AI is told."""
        if not req.strip() or not text.strip():
            return _NO
        certs = self.cert_choices(req)
        if certs:
            return Hit(1.0) if any(cert_name(text) in self._cert_names(c) for c in certs) else _NO
        if terms := self.category_terms(req):
            found = next((t for t in terms if self.truth.present(t, text)), None)
            return Hit(1.0, "field", req.strip().lower(), found) if found else _NO
        if req.strip().lower() in {w.lower() for w in self.truth.english_lookalikes}:
            return Hit(1.0) if self.truth.present(req.strip(), text) else _NO
        if short and _compact(req) and any(_compact(a) == _compact(req) for a in skill_atoms(text) + [text]):
            return Hit(1.0)
        names = self._named(req)
        for r, a, b in names:
            if _whole_name(r, text, short, exact=bool(a)) or _has(r, text, case=self.truth.exact_case(r)):
                return Hit(1.0, "alias", a, b) if a else Hit(1.0)
        if (implied := self.implied_tokens(text)) and any(_whole_name(r, text, short, implied, bool(a)) for r, a, _ in names):
            return next(Hit(1.0, "field", g, s) for g, specific in self.implies.items() for s in specific if self.truth.present(s, text))
        for kind, listed in (("synonym", SYNONYMS), ("field", FIELDS if fields else {})) if not own_words else ():
            for r, _, _ in names:
                asked, others = _lookup(listed, r)
                if found := next((n for n in others if _listed(n, text)), None):
                    return Hit(1.0, kind, asked, found)
        return _NO

    def score(self, req: str, text: str, short: bool = True, fields: bool = True, own_words: bool = False) -> float:
        """1 when text has the requirement's whole name or a known name for it, else 0."""
        return self.how(req, text, short, fields, own_words).score

    def duty_score(self, item: str, duties: list[str]) -> float:
        """How much of a skill item the job's duties describe: the share of the item's
        meaningful words found in the duties (at least 2 of 3, and 2 words or more)."""
        want = _content(item)
        have = set(_tokens(" ".join(duties)))
        hit = sum(1 for w in want if w in have)
        if len(want) < 2 or hit < 2:
            return 0.0
        frac = hit / len(want)
        return frac if frac >= 2 / 3 else 0.0


# Single words too broad to mean the JD names a skill ("network" for Network Segmentation).
# Phrases of two or more key words still count ("network traffic"). Add more in config.yaml
# under jd_match.broad_words.
BROAD_WORDS = {
    "access", "account", "accounts", "alert", "alerts", "application", "applications", "asset", "assets",
    "business", "change", "cloud", "data", "device", "devices", "email", "endpoint", "endpoints", "event",
    "events", "file", "files", "incident", "incidents", "log", "logs", "network", "networks", "project",
    "report", "reports", "risk", "risks", "server", "servers", "team", "threat", "threats", "user", "users",
    "vulnerability", "vulnerabilities", "web", "password", "passwords", "office", "windows", "linux",
}
_SCAN_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#&]*(?:-[A-Za-z0-9+#&]+)*")
MAX_SCAN_ADDED = 15


def _scan_tokens(text: str) -> list[tuple[str, str, int, int]]:
    """(stem, word, start, end) for every word; hyphenated words count as one."""
    return [(_stem(m.group().replace("-", "")), m.group(), m.start(), m.end()) for m in _SCAN_WORD.finditer(text)]


def _key_words(name: str) -> list[tuple[str, str]]:
    """The words of a skill name that carry its meaning: not generic, not concept words."""
    from .convert import CONCEPT_WORDS
    concept = {_stem(w) for w in CONCEPT_WORDS}
    return [(st, w) for st, w, _, _ in _scan_tokens(name)
            if st not in GENERIC_STEMS and st not in concept and w.lower() not in CONCEPT_WORDS]


def scan_skill_names(text: str, master: dict, matcher: "JDMatcher", existing: list[str],
                     broad: set[str] | None = None) -> list[tuple[str, str]]:
    """Skills of the master that the JD names but no existing requirement matches.

    For each skill item, looks in text for (1) an alias of the item or of a part of it
    (truth.aliases), (2) its key words as one phrase, in order ("network traffic" for Network
    Traffic Analysis; "phishing" for Phishing Analysis, whose other word is generic). A single
    key word must not be broad (BROAD_WORDS), acronyms and English lookalikes need exact
    capitals. Returns [(the JD's own words, skill item)]: the words are literally in text."""
    broad = {w.lower() for w in (broad or BROAD_WORDS)}
    broad_stems = {_stem(w) for w in broad}
    toks = _scan_tokens(text)
    toks = [t for i, t in enumerate(toks) if not (t[1] == "SP" and i and toks[i - 1][1] == "NIST")]   # NIST SP 800-61
    reqs = list(existing)
    lookalikes = {w.lower() for w in matcher.truth.english_lookalikes}
    out: list[tuple[str, str]] = []

    def covered(item):
        return any(matcher.score(r, item) > 0 for r in reqs)

    def phrase(name):
        full = re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", text, re.I) if " " in name.strip() else None
        if full:                                  # the whole name, even one made of broad words
            return full.group()
        keys = _key_words(name)
        k = len(keys)
        if not k or (k == 1 and (keys[0][0] in broad_stems or keys[0][1].lower() in broad)):
            return None
        for i in range(len(toks) - k + 1):
            win = toks[i:i + k]
            if all(t[0] == kk[0] for t, kk in zip(win, keys)):
                exact = all(t[1] == kk[1] for t, kk in zip(win, keys)
                            if not any(c.islower() for c in kk[1]) or kk[1].lower() in lookalikes)
                if exact:
                    return text[win[0][2]:win[-1][3]]
        return None

    for s in master.get("skills", []):
        for item in s["items"]:
            if len(out) >= MAX_SCAN_ADDED:
                return out
            if covered(item):
                continue
            atoms = skill_atoms(item)
            found = None
            for a in atoms:                       # aliases first: they are exact names
                for alias in matcher.truth.names_for(a)[1:]:
                    if _has(alias, text, case=matcher.truth.exact_case(alias)):      # these very words
                        found = alias
                        break
                if found:
                    break
            for a in ([] if found else atoms):
                found = phrase(a)
                if found:
                    break
            if found and found.lower() not in {r.lower() for r in reqs}:
                out.append((found, item))
                reqs.append(found)
    return out


@dataclass
class BoldNames:
    """The names a bullet may bold: skill and tool names from the master's skills (each item,
    its name before the parentheses and each part inside them) and the JD's extracted required
    skills. Generic words from the duties ("logs", "scripts", "alerts") are not names.

    A term counts when it is one of these names (ignoring case) or an alias of one
    (truth.aliases), or when it is a capitalized tool name written inside one of them
    ("MITRE ATT&CK" inside "MITRE ATT&CK Coverage")."""
    names: list[str] = field(default_factory=list)
    truth: TruthRules = field(default_factory=TruthRules)

    @classmethod
    def from_master(cls, master: dict, requirements: dict | None, truth: TruthRules | None = None) -> "BoldNames":
        names = [a for s in master.get("skills", []) for i in s["items"] for a in skill_atoms(i)]
        names += [str(r) for r in (requirements or {}).get("required_skills") or []]
        return cls(list(dict.fromkeys(n.strip() for n in names if n.strip())), truth or TruthRules())

    def allows(self, term: str) -> bool:
        from .convert import CONCEPT_WORDS, is_tool_term
        t = term.strip()
        if not t:
            return False
        lower = {n.lower() for n in self.names}
        if t.lower() in lower or any(n.lower() in lower for n in self.truth.names_for(t)):
            return True
        if not (t[0].isupper() or t[0].isdigit()) or not is_tool_term(t):
            return False
        if " " not in t and t.lower() in GENERIC | CONCEPT_WORDS:
            return False
        pat = re.compile(rf"(?<![\w]){re.escape(t)}(?![\w])")
        return any(pat.search(n) for n in self.names)


def _requirements(req: dict | None) -> list[str]:
    req = req or {}
    return list(dict.fromkeys([*req.get("required_skills", []), *req.get("preferred_skills", [])]))


def skill_relevance(master: dict, requirements: dict | None, matcher: JDMatcher, kept: list[dict] | None = None
                    ) -> tuple[dict[tuple[str, str], list[str]], dict[tuple[str, str], float]]:
    """(protected, scores) for skill items. protected: (skill id, item) -> the requirements it
    covers; one item per requirement (for a category, one per listed term), chosen like the
    pairing rule: an item already kept, then the item named as the requirement, then the
    closest match, then the first in the master. Items the duties describe are protected too.
    scores: every item's JD relevance (0 = none), for trimming order."""
    kept_pairs = {(s["id"], i) for s in (kept or []) for i in s["items"]}
    items = [(s["id"], i) for s in master.get("skills", []) for i in s["items"]]
    order = {k: n for n, k in enumerate(items)}
    scores = {k: 0.0 for k in items}
    protected: dict[tuple[str, str], list[str]] = {}

    def pick(cands: list[tuple[tuple[str, str], float]], name: str):
        def key(c):
            k, sc = c
            # named for it: "Python" or "Python (Automation, ...)", not "LLM API Scripting (Python)"
            named = {a.lower() for a in skill_atoms(k[1])[:2]} or {k[1].lower()}
            return (k not in kept_pairs, name.lower() not in named, -sc, order[k])
        return min(cands, key=key)[0]

    for req in _requirements(requirements):
        hits = [(k, matcher.score(req, k[1], fields=False)) for k in items]       # a field name asks for no skill of its own
        hits = [(k, sc) for k, sc in hits if sc > 0]
        for k, sc in hits:
            scores[k] = max(scores[k], sc)
        if not hits:
            continue
        terms = matcher.category_terms(req)
        if terms:
            for t in terms:
                th = [(k, sc) for k, sc in hits if matcher.truth.present(t, k[1])]
                if th:
                    protected.setdefault(pick(th, t), []).append(req)
            continue
        best = max(sc for _, sc in hits)
        protected.setdefault(pick([h for h in hits if h[1] == best], req), []).append(req)

    duties = list((requirements or {}).get("duties") or [])
    for k in items:
        d = matcher.duty_score(k[1], duties)
        if d:
            scores[k] = max(scores[k], d)
            protected.setdefault(k, []).append("the job's duties")
    return protected, scores


def requirement_groups(requirements: dict | None, shown: list[str], master_texts: list[str],
                       matcher: JDMatcher, long_shown: list[str] = (), long_master: list[str] = ()) -> dict:
    """Sort every JD requirement: shown on the resume, in the master but not shown, or missing.
    shown/master_texts are short texts (skill items, labels, project names); long_* are
    bullets and other sentences. A requirement counts as shown when its best match in the
    master is on the resume. Returns {"shown": [(req, text)], "master": [(req, text)],
    "missing": [req]}."""
    out = {"shown": [], "master": [], "missing": []}
    shown_set = set(shown) | set(long_shown)
    cands = [(t, True) for t in dict.fromkeys(list(master_texts) + list(shown))] + \
            [(t, False) for t in dict.fromkeys(list(long_master) + list(long_shown))]
    for req in _requirements(requirements):
        scored = [(matcher.score(req, t, short), short, t) for t, short in cands]
        scored = [x for x in scored if x[0] > 0]
        if not scored:
            out["missing"].append(req)
            continue
        best = max(sc for sc, _, _ in scored)
        top = [x for x in scored if x[0] == best]
        on_resume = [x for x in top if x[2] in shown_set]
        # prefer a skill item (short) over a bullet when naming the match
        choice = sorted(on_resume or top, key=lambda x: (not x[1], len(x[2])))[0]
        out["shown" if on_resume else "master"].append((req, choice[2]))
    return out
