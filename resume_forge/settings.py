"""The Settings forms: what each box means, how it is read and checked, and how a file is saved.

A box that was not changed never touches the file. Everything that was changed is checked by the same
code that reads the settings for a run, before anything is written."""
from __future__ import annotations

import csv
import hashlib
import math
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .efforts import efforts, is_strict_address
from .llm import DEFAULT_TIMEOUT, LIKE_TAILORING, ROLES, LLMError, resolve_providers
from .privacy import KEY
from .scoring.countries import country_name
from .scoring.match import _clearance_level
from .scoring.profile import read_profile
from .selection import MAX_SKILL_LINES, MIN_PROJECTS
from .yamlfile import REMOVE, EditError, set_values
from .swap import swap_file

LOCK = threading.Lock()
NOT_A_KEY = ("This looks like a key, so it was not kept or shown. Keys stay in Windows: type the name of the "
             "environment variable instead.")
SETUPS = ("onsite", "hybrid", "remote", "any")


class Refused(ValueError):
    """Nothing was saved. errors: {box: what is wrong}; "" is about the whole form."""
    def __init__(self, errors: dict[str, str], status: int = 400, ask: list[str] | None = None):
        super().__init__("; ".join(errors.values()))
        self.errors, self.status, self.ask = errors, status, ask or []


@dataclass(frozen=True)
class Field:
    path: tuple
    label: str
    kind: str                       # int, number, text, yesno, setups, choice, or one of LONG
    hint: str = ""
    lo: float = 1
    hi: float = 1000
    default: object = None          # what the engine uses when the file has no value
    blank: str = ""                 # what an empty box means; without it, an empty box is refused
    least: int = 1                  # names in one group
    options: tuple = ()             # of a choice

    @property
    def name(self) -> str:
        return ".".join(map(str, self.path)).replace("llm.providers.", "provider.", 1)

    @property
    def long(self) -> bool:
        return self.kind in LONG


LONG = ("lines", "words", "groups", "lists", "names")


def looks_like_key(text: str) -> bool:
    return bool(KEY.search(str(text)))


# ------------------------------------------------------------------ one box

def _row(items) -> str:
    """Names between commas; one that has a comma itself goes in quotes."""
    return ", ".join('"' + str(x).replace('"', '""') + '"' if "," in str(x) or str(x).startswith('"') else str(x) for x in items)


def _items(line: str) -> list[str]:
    return list(dict.fromkeys(x.strip() for x in next(csv.reader([line], skipinitialspace=True), []) if x.strip()))


def show(f: Field, value) -> str:
    if value is None:
        return ""
    if f.kind == "lines":
        return "\n".join(map(str, value if isinstance(value, list) else [value]))
    if f.kind == "words":
        return _row(value)
    if f.kind == "groups":
        return "\n".join(_row(g) for g in value)
    if f.kind == "lists":
        return "\n".join(f"{k} = {_row(v or [])}" for k, v in value.items())
    if f.kind == "names":
        return "\n".join(f"{k} = {v}" for k, v in value.items())
    if f.kind == "yesno":
        return "yes" if value is True else "no" if value is False else ""
    if f.kind == "setups":
        return " ".join(str(x).lower() for x in (value if isinstance(value, list) else [value]))
    return f"{value:g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


def read(f: Field, text: str):
    """The value for the file. ValueError says what is wrong, in words for the page."""
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    if f.kind in ("int", "number"):
        if not text and f.blank:
            return REMOVE
        whole = f.kind == "int"
        try:
            n = int(text) if whole else float(text)
        except ValueError:
            n = math.nan
        if not math.isfinite(n):
            raise ValueError("Type a whole number." if whole else "Type a number.")
        if not f.lo <= n <= f.hi:
            raise ValueError(f"Use a number from {f.lo:g} to {f.hi:g}.")
        return int(n) if n == int(n) and (whole or f.lo >= 1) else n
    if f.kind == "choice":              # whether the value fits is checked with the model that was typed
        return text or REMOVE
    if f.kind == "text":
        if not text and not f.blank:
            raise ValueError(f"{f.label} can't be empty.")
        return text or None
    if f.kind == "yesno":
        if text not in ("", "yes", "no"):
            raise ValueError("Pick Yes or No, or leave it unanswered.")
        return {"yes": True, "no": False}.get(text)
    if f.kind == "setups":
        if any(x not in SETUPS for x in text.split()):
            raise ValueError("Pick from the list.")
        return text.split()
    if f.kind == "lines":
        return list(dict.fromkeys(lines))
    if f.kind == "words":
        out = list(dict.fromkeys(x for line in lines for x in _items(line)))
        if not out and not f.blank:
            raise ValueError("This list can't be empty: it is what stops invented results.")
        return out
    if f.kind == "groups":
        groups = [_items(line) for line in lines]
        short = next((line for line, g in zip(lines, groups) if len(g) < f.least), None)
        if short:
            raise ValueError(f'"{short}" needs at least two names, with a comma between them.')
        return groups
    out = {}
    for line in lines:
        k, sign, v = (line.rpartition(" = ") if f.kind == "names" else line.partition("="))
        v = v.strip() if f.kind == "names" else _items(v)
        if not sign or not k.strip() or not v:
            raise ValueError(f'"{line}" needs a name, then " = ", then {"the short name" if f.kind == "names" else "the terms"}.')
        if k.strip() in out:
            raise ValueError(f'"{k.strip()}" is there twice.')
        out[k.strip()] = v
    return out


# ------------------------------------------------------------------ the forms

def _jobs(master: dict | None, *more) -> list[tuple[str, str]]:
    jobs = {str(j["id"]): ", ".join(x for x in (j.get("title"), j.get("company")) if x) for j in (master or {}).get("experience", [])}
    return [(i, jobs.get(i, "")) for i in dict.fromkeys([*jobs, *(str(k) for d in more for k in d or {})])]


def _resume(data: dict, master: dict | None) -> list:
    counts = [Field(("experience_bullets", i), f"{i}: {name}" if name else i, "int", blank="all", lo=0, hi=50)
              for i, name in _jobs(master, data.get("experience_bullets"))]
    return [
        ("Bullets per job", "How many bullets each job shows. An empty box shows all of them.", counts),
        ("Projects", "Names as on your resume, one per line. The start of a name is enough.", [
            Field(("projects", "total"), "Most projects", "int", lo=1, hi=30, default=6),
            Field(("projects", "min_total"), "Fewest projects", "int", "When the page is full", lo=0, hi=30, default=MIN_PROJECTS),
            Field(("projects", "max_bullets"), "Bullets per project", "int", lo=1, hi=20, default=2),
            Field(("projects", "required"), "Required projects", "lines", "Always shown"),
            Field(("projects", "preferred"), "Preferred projects", "lines", "Shown first when there is room"),
            Field(("projects", "rank_last"), "Last choices", "lines", "Shown only if too few others fit"),
            Field(("project_display_names",), "Short names", "names", "Used only when a line is too long. Full name = short name", blank="none"),
            Field(("project_labels",), "Labels", "names", "Shown on the project's line. Full name = label", blank="none")]),
        ("Skills", "", [
            Field(("skills", "max_categories"), "Most categories", "int", lo=1, hi=50, default=8),
            Field(("skills", "max_lines"), "Most printed lines", "int", "0 means no limit", lo=0, hi=60, default=MAX_SKILL_LINES),
            Field(("skills", "min_items_kept_ratio"), "Smallest share of items kept", "number", "0.7 keeps at least 70% in each category", lo=0, hi=1, default=0.7),
            Field(("skills", "always_keep_categories"), "Categories to always keep", "lines", "One per line")]),
        ("Word", "", [Field(("word_timeout_seconds",), "Time limit in seconds", "number",
                            "A run stops if Word takes longer to start or to make one file", lo=1, hi=86399, default=120)])]


def _words(data: dict, master: dict | None) -> list:
    return [
        ("Truth checks", "They decide which wording the AI may use.", [
            Field(("truth", "outcome_words"), "Result words", "words", "Allowed only when your own line has the same word. Commas between them"),
            Field(("truth", "aliases"), "Names that mean the same", "groups", "One group per line, commas between the names", least=2),
            Field(("truth", "english_lookalikes"), "Tools that are also English words", "words", "Count as the tool only with exact capitals", blank="none")]),
        ("Matching a job posting", "They connect a posting to your skills. They never let the AI swap a term.", [
            Field(("jd_match", "categories"), "Kinds of skill", "lists", "Kind = the terms that count as it"),
            Field(("jd_match", "implies"), "One name proves another", "lists", "General name = the names that prove it, like Linux = Debian, RHEL"),
            Field(("jd_match", "certifications"), "More certifications", "groups", "One per line, with its short names after commas"),
            Field(("jd_match", "broad_words"), "Words too broad to count alone", "words", blank="none"),
            Field(("jd_match", "basic_terms"), "Basic terms", "words", "Bold only when a bullet has nothing better", blank="none")])]


def _profile(data: dict, master: dict | None) -> list:
    return [
        ("Work permission", "", [
            Field(("work_countries",), "Countries where you may work without sponsorship", "lines", "One per line"),
            Field(("needs_sponsorship",), "Will you need visa sponsorship, now or later?", "yesno"),
            Field(("citizenship",), "Countries of citizenship", "lines", "One per line"),
            Field(("clearance",), "Security clearance you hold now", "text", "Like Secret, Top Secret, TS/SCI or none", blank="not answered")]),
        ("Where you work", "", [
            Field(("work_setup",), "Work setups you accept", "setups"),
            Field(("locations",), "Cities or states you can work in", "lines",
                  "One per line, like Richmond, VA. Northern Virginia and Washington DC metro count as areas"),
            Field(("willing_to_relocate",), "Would you relocate for a job?", "yesno"),
            Field(("relocate_within",), "Countries you would relocate within", "lines", "One per line. Empty means any country")]),
        ("How much each job counts", "The share of its months that count as experience, from 0 to 1. An empty box counts "
         "all of it, or half when the title has \"Intern\".",
         [Field(("experience_share", i), f"{i}: {name}" if name else i, "number", blank="usual", lo=0, hi=1)
          for i, name in _jobs(master, data.get("experience_share"))])]


def _maintenance(data: dict, master: dict | None) -> list:
    return [("Backup folder", "", [Field(("backup_dir",), "Folder", "text", "A path in resume-forge's own folder, or a full one", default=BACKUPS)])]


def _provider_fields(data: dict, typed: dict | None = None) -> dict[str, list[Field]]:
    """typed: what was sent. The efforts offered are those of the model in the box, not only of the saved one."""
    ai = data.get("llm") or {}
    usual = ai.get("timeout_seconds") or DEFAULT_TIMEOUT
    out = {}
    for n, p in (ai.get("providers") or {}).items():
        p, at = p or {}, lambda k, n=n: ("llm", "providers", n, k)
        url, model = ((typed or {}).get(f"provider.{n}.{k}") or p.get(k) or "" for k in ("base_url", "model"))
        e = efforts(url, model)
        out[str(n)] = [Field(at(k), label, "text", hint) for k, label, hint in PROVIDER_BOXES] + [
            Field(at("timeout_seconds"), "Seconds to wait", "number", "Used by steps without their own limit", hi=3600,
                  blank=f"usual: {usual}"),
            Field(at("reasoning_effort"), "Reasoning effort", "choice",
                  e.note if not e.values else e.note or "How much it thinks first; low is faster",
                  blank="Ignored by this provider" if is_strict_address(url) else "Model's own" + (f" ({e.usual})" if e.usual else ""), options=e.values),
            Field(at("max_tokens"), "Most tokens", "int", "Per answer, with thinking; often 6000",
                  lo=1000, hi=200_000, blank="the provider's own")]
    return out


BACKUPS = "history/backups"
PROVIDER_BOXES = [("model", "Model", ""), ("base_url", "Address", "Your key and the text are sent there"),
                  ("api_key_env", "Key variable", "The name only, never the key")]
LIMITS = [Field(("llm", "step_timeout_seconds", r), "Seconds to wait", "number", blank="usual", lo=1, hi=3600) for r in ROLES]
STEPS = {"extraction": "Reading the posting", "tailoring": "Tailoring", "critic": "Second check",
         "improve": "Improving", "messages": "Letters and messages"}
FORMS = {"providers": ("AI providers and models", "Which model does each step, also letters and messages, with fallbacks and time limits."),
         "resume": ("Resume rules", "Bullets per job, projects, skills and Word's time limit."),
         "words": ("Aliases and word lists", "Names that mean the same, result words and matching rules."),
         "profile": ("Your profile", "Work permission, clearance, locations and other hard requirements."),
         "maintenance": ("Maintenance", "History backups, saved AI answers and logs.")}
RARE = ("temperature", "seed", "reasoning", "reasoning_max_tokens", "max_retries", "timeout_seconds", "critic_pass", "agents", "agent_max_turns", "cache", "cache_dir",
        "summary", "max_pages", "pdf_engine", "edit_policy", "improve", "messages", "scoring", "match", "output_dir", "logs_dir",
        "master_file", "master_json", "spec_file", "profile_file", "history_file")


OLD_SCORING = ("weights", "evidence", "bands")          # names of the older scoring rules, which nothing reads any more


def rare(cfg: dict) -> list[tuple[str, str]]:
    """Rarely changed settings, to read only."""
    def text(v):
        return ", ".join(f"{k} {text(x) if not isinstance(x, dict) else '(' + text(x) + ')'}" for k, x in v.items()) if isinstance(v, dict) \
            else " to ".join(map(str, v)) if isinstance(v, list) else {True: "on", False: "off"}.get(v, str(v)) if isinstance(v, bool) else str(v)
    return [(k, "hidden: it looks like a key" if looks_like_key(t := text({x: v for x, v in cfg[k].items() if x not in OLD_SCORING} if k in ("scoring", "match") and isinstance(cfg[k], dict) else cfg[k])) else t)
            for k in RARE if cfg.get(k) not in (None, {})]


class Form:
    """One page of boxes for one file. typed: what was sent, or None to show what the file has."""

    def __init__(self, kind: str, path: str | Path, check, master: dict | None = None, typed: dict | None = None, example: str = ""):
        self.kind, self.path, self.check, self.typed = kind, Path(path), check, typed
        self.raw = self.path.read_bytes() if self.path.exists() else None
        self.token = hashlib.sha256(self.raw).hexdigest()[:16] if self.raw is not None else "new"
        self.base = self.raw.decode("utf-8-sig") if self.raw is not None else example
        self.data = yaml.safe_load(self.base) or {}
        if not isinstance(self.data, dict):
            raise ValueError(f"{self.path.name} does not hold any settings.")
        self.providers = _provider_fields(self.data, typed) if kind == "providers" else {}
        self.groups = [] if kind == "providers" else {"resume": _resume, "words": _words, "profile": _profile, "maintenance": _maintenance}[kind](self.data, master)
        self.errors: dict[str, str] = {}

    # -------------------------------------------------------------- what the page shows
    def _value(self, path: tuple, default=None):
        at = self.data
        for k in path:
            if not isinstance(at, dict):
                return default
            at = at.get(k, at.get(str(k)))
        return default if at is None else at

    def _now(self, f: Field) -> str:
        try:
            text = show(f, self._value(f.path, f.default))
        except (TypeError, AttributeError):
            text = str(self._value(f.path))
        return "" if looks_like_key(text) else text

    def text(self, f: Field) -> str:
        return self._typed(f.name, self._now(f))

    def _typed(self, name: str, now: str = "") -> str:
        """What the page shows in a box. Something that looks like a key is never sent back."""
        if self.typed is None or name not in self.typed:
            return now
        return "" if looks_like_key(self.typed[name]) else self.typed[name]

    def box(self, name: str) -> str:
        return self._typed(name)

    def picked(self, step: str) -> list[str]:
        """The provider names of a step, padded with empty choices."""
        names = self._steps()[step]
        names = names + [""] * max(1, 4 - len(names))
        return [self._typed(f"role.{step}.{i}", n) for i, n in enumerate(names)]

    def _steps(self) -> dict[str, list[str]]:
        roles = (self.data.get("llm") or {}).get("roles") or {}
        used = resolve_providers({"providers": {n: self._value(("llm", "providers", n)) for n in self.providers}, "roles": roles})[1] \
            if self.providers else {r: [] for r in ROLES}
        return {r: [] if r in LIKE_TAILORING and roles.get(r) is None else used[r] for r in ROLES}

    # -------------------------------------------------------------- saving
    def save(self, token: str) -> tuple[object, str]:
        """(the checked settings, the name of the kept file), or (None, "") when nothing changed."""
        for name, text in self.typed.items():
            if looks_like_key(text):
                self.errors[name] = NOT_A_KEY
        if self.errors:
            raise Refused(self.errors)
        with LOCK:
            if token != self.token or self._stale():
                raise Refused({"": f"{self.path.name} changed after you opened this page, so nothing was saved. What you typed is still "
                                   "here. Copy what you need, then open the page again."}, 409)
            changes: dict[tuple, object] = {}
            for f in (x for _, _, fields in self.groups for x in fields):
                self._read(f, changes)
            ask = self._read_providers(changes) if self.kind == "providers" else []
            self._together(changes)
            if self.errors:
                raise Refused(self.errors)
            if not changes:
                return None, ""
            try:
                new = set_values(self.base.replace("\r\n", "\n"), changes)
                checked = self.check(yaml.safe_load(new) or {})
            except (EditError, LLMError) as e:
                raise Refused({"": str(e)}) from None
            except SystemExit as e:                     # how the command line refuses a setting
                raise Refused({"": str(e)}) from None
            except Exception as e:                      # noqa: BLE001 (a value of the wrong kind)
                raise Refused({"": f"These settings can't be used ({type(e).__name__})."}) from None
            if ask and self.typed.get("sure") != " | ".join(ask):
                raise Refused({"": "Check the address first. Nothing was saved yet."}, ask=ask)
            return checked, self._write(new)

    def _stale(self) -> bool:
        return (self.path.read_bytes() if self.path.exists() else None) != self.raw

    def _read(self, f: Field, changes: dict) -> None:
        now, text = self._now(f), self.typed.get(f.name)
        if text is None or text == now:
            return
        try:
            value = read(f, text)
            if f.path == ("clearance",) and value and _clearance_level(value) is None:
                raise ValueError("This clearance is not recognized. Use Confidential, Secret, Top Secret, TS/SCI, Public Trust or none.")
            if f.path == ("relocate_within",) and (wrong := next((x for x in value if country_name(x) is None), None)):
                raise ValueError(f"{wrong} is not a country name this check knows. Type one country per line, like United States.")
            if f.path[-1] == "api_key_env" and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,59}", value):
                raise ValueError("Type the name of an environment variable: capital letters, digits and _.")
            if f.path == ("backup_dir",):
                _folder(value)
            if f.path[-1] == "base_url":
                _address(value)
        except (ValueError, csv.Error) as e:
            self.errors[f.name] = str(e)
            return
        old = self._value(f.path)
        if (value is REMOVE and old is None) or (value is not REMOVE and value == (f.default if old is None else old)):
            return
        if value in (None, [], {}) and old is None:
            return
        path = f.path
        if len(path) == 2 and isinstance(self.data.get(path[0]), dict) and path[1] not in self.data[path[0]]:
            path = next(((path[0], k) for k in self.data[path[0]] if str(k) == path[1]), path)
        changes[path] = value

    def _read_providers(self, changes: dict) -> list[str]:
        """The steps, a new provider and removals. Returns the addresses to ask about."""
        ask = []
        gone = [n for n in self.providers if self.typed.get(f"remove.{n}")]
        for n, fields in self.providers.items():
            if n in gone:
                changes[("llm", "providers", self._key(n))] = REMOVE
                continue
            for f in fields:
                self._read(f, changes)
            self._effort_fits(n, fields, changes)
            if any(("llm", "providers", self._key(n), k) in changes for k in ("base_url", "api_key_env")):
                ask.append(self._sends(*(self.typed.get(f"provider.{n}.{k}") or self._value(("llm", "providers", n, k)) for k in ("api_key_env", "base_url"))))
        for f in LIMITS:
            self._read(f, changes)
        new = {k: self.typed.get(f"new.{k}", "") for k in ("name", *(b[0] for b in PROVIDER_BOXES))}
        if any(new.values()):
            wrong = {}
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]{0,39}", new["name"]):
                wrong["new.name"] = "Give it a short name: letters, digits, - and _."
            elif new["name"] in self.providers:
                wrong["new.name"] = "This name is taken."
            for k, label, _ in PROVIDER_BOXES:
                if not new[k]:
                    wrong[f"new.{k}"] = f"A new provider needs {'an address' if k == 'base_url' else 'a ' + label.lower()}."
            if new["api_key_env"] and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,59}", new["api_key_env"]):
                wrong["new.api_key_env"] = "Type the name of an environment variable: capital letters, digits and _."
            if new["base_url"]:
                try:
                    _address(new["base_url"])
                except ValueError as e:
                    wrong["new.base_url"] = str(e)
            self.errors |= wrong
            if not wrong:
                changes[("llm", "providers", new["name"])] = {k: new[k] for k in ("base_url", "api_key_env", "model")}
                ask.append(self._sends(new["api_key_env"], new["base_url"]))
        for step, now in self._steps().items():
            sent = [self.typed.get(f"role.{step}.{i}", "") for i in range(max(4, len(now) + 1))]
            if f"role.{step}.0" not in self.typed or (names := [x for x in sent if x]) == now:
                continue
            first = f"role.{step}.0"
            if len(set(names)) < len(names):
                self.errors[first] = "A provider is picked twice."
            elif unknown := [n for n in names if n not in self.providers]:
                self.errors[first] = f"There is no provider named {unknown[0]}."
            elif not names and step not in LIKE_TAILORING:
                self.errors[first] = "This step needs a provider."
            else:
                changes[("llm", "roles", step)] = names or REMOVE
        return ask

    def _effort_fits(self, n: str, fields: list[Field], changes: dict) -> None:
        """An effort that the model does not take, when any of the three was changed."""
        f = next(x for x in fields if x.path[-1] == "reasoning_effort")
        now = changes.get(f.path, self._value(f.path))
        if not f.options and f.path not in changes:     # it is ignored there, and can stay for another model
            return
        if now in (None, REMOVE) or now in f.options or not any((*f.path[:3], k) in changes for k in ("reasoning_effort", "model", "base_url")):
            return
        *most, last = f.options or ("",)
        self.errors.setdefault(f.name, f"This model takes {', '.join(most)}{' or ' if most else ''}{last}." if last
                               else f"This provider has no reasoning effort. Pick {f.blank}.")

    def _key(self, name: str):
        return next(k for k in self.data["llm"]["providers"] if str(k) == name)

    @staticmethod
    def _sends(env: str, url: str) -> str:
        return f"{env} to {url}"

    def _together(self, changes: dict) -> None:
        """Settings that must fit each other."""
        if self.kind != "resume" or not {("projects", k) for k in ("total", "min_total", "required")} & set(changes):
            return
        total, least, required = (changes.get(("projects", k), self._value(("projects", k), d))
                                  for k, d in (("total", 6), ("min_total", 0), ("required", [])))
        if len(required) > total:
            self.errors.setdefault("projects.total", f"There are {len(required)} required projects, so this can't be {total}.")
        if least > total:
            self.errors.setdefault("projects.min_total", "This can't be above the most projects.")

    def _write(self, text: str) -> str:
        """Swap the file in one step. The old one stays beside it, with the date in its name."""
        old = self.raw or b""
        if b"\r\n" in old:
            text = text.replace("\n", "\r\n")
        raw = (b"\xef\xbb\xbf" if old.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8")
        try:
            return swap_file(self.path, raw, self.raw)
        except OSError:
            raise Refused({"": f"{self.path.name} could not be written. Is it open in another program? Nothing was changed."}) from None


def answers_path(cfg: dict) -> Path:
    """The Answer bank, beside your profile (answers.py)."""
    return Path(cfg.get("profile_file") or "profile.yaml").with_name("answers.yaml")


def profile_facts(cfg: dict) -> list[str]:
    """What your profile says about moving and work setup, shown beside those boxes of the Answer bank."""
    from .scoring.profile import load_profile
    try:
        p = load_profile(cfg.get("profile_file") or "profile.yaml")
    except (OSError, ValueError, AttributeError, yaml.YAMLError):       # its own page says what is wrong
        return []
    rows = (("Work setup", ", ".join(p.work_setup)), ("Would relocate", {True: "yes", False: "no"}.get(p.willing_to_relocate, "")),
            ("Places", ", ".join(p.locations)), ("Would relocate within", ", ".join(p.relocate_within)))
    return [f"{name}: {said}" for name, said in rows if said]


def profile_form(cfg: dict, config: str, master: dict | None, typed: dict | None) -> Form:
    """Your answers. This page, the job match score and the location sentence
    of a cover letter read them. They are never sent to an AI."""
    example = Path(config).with_name("profile.example.yaml")
    return Form("profile", cfg.get("profile_file") or "profile.yaml", read_profile, master, typed,
                example.read_text(encoding="utf-8") if example.exists() else "")


def _folder(name: str) -> None:
    """It is made with the first backup, so only the folder around it must be there."""
    path = Path(name)
    if re.search(r'[<>"|?*:]', name[2:] if re.match(r"[A-Za-z]:", name) else name) or path.is_file() \
            or not (path.is_dir() or path.absolute().parent.is_dir()):
        raise ValueError("This folder can't be used. The folder it is in must exist.")


def _address(url: str) -> None:
    """Your key goes there, so it must be encrypted, except to a program on this computer."""
    try:
        u = urlsplit(url)
        ok = u.hostname and (u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1")))
    except ValueError:
        ok = False
    if not ok or re.search(r"\s", url):
        raise ValueError("Type an address that starts with https:// (http:// only for this computer).")
