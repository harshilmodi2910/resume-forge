"""The master as a form, and back: what the editor on the Master page works on.

open_form() and close_form() undo each other, so a master that is opened and not changed stays the
same to the letter. A row has a path like experience.exp1.bullets.exp1_b2, and its boxes add the
field to it. Rows keep their id when they are edited or moved, because runs and settings use it."""
from __future__ import annotations

import copy
import re
from collections.abc import Iterable

from .convert import build_tools_index, config_lint, project_kind
from .rules import bullet_issues, repeated_verbs
from .textutil import DATES_FULL, SEP, clean_chars, norm_ws, split_top_level

LINK = ("text", "url")
ROWS = {                                        # section or list inside a row: its boxes
    "header": ("text",), "links": LINK, "summary": ("text",), "skills": ("label", "items"),
    "experience": ("title", "company", "location", "dates"), "projects": ("name", "context", "dates"),
    "education": ("text", "right", "bold"), "certifications": ("text",), "other": ("heading", "lines"), "bullets": ("text",)}
INSIDE = {"experience": ("bullets",), "projects": ("links", "bullets")}
IDS = {"summary": "sum", "skills": "sk", "experience": "exp", "projects": "proj"}
SECTIONS = [k for k in ROWS if k != "bullets"]


def _row(kind: str, key: str, **values) -> dict:
    return {"key": key, **{f: "" for f in ROWS[kind]}, **{k: [] for k in INSIDE.get(kind, ())}, **values}


def _numbered(kind: str, rows: Iterable[dict]) -> list[dict]:
    return [_row(kind, str(n), **r) for n, r in enumerate(rows, 1)]


# ------------------------------------------------------------------ to a form

def _items(skill: dict) -> str:
    return ", ".join(skill["items"])


def open_form(m: dict) -> dict:
    def links(rows):
        return _numbered("links", ({k: x.get(k) or "" for k in LINK} for x in rows or []))

    def bullets(e):
        return [_row("bullets", b["id"], text=b["text"]) for b in e["bullets"]]
    bold = (m.get("layout") or {}).get("education_bold") or []
    school = []
    for n, line in enumerate(m.get("education", [])):
        left, _, right = line.partition(SEP)
        school.append({"text": left, "right": right, "bold": "on" if n < len(bold) and bold[n] else ""})
    return {
        "header": _numbered("header", ({"text": x} for x in m.get("header", []))), "links": links(m.get("header_links")),
        "summary": [_row("summary", x["id"], text=x["text"]) for x in m.get("summary", [])],
        "skills": [_row("skills", s["id"], label=s["label"], items=_items(s)) for s in m.get("skills", [])],
        "experience": [_row("experience", j["id"], **{f: j.get(f) or "" for f in ROWS["experience"]}, bullets=bullets(j))
                       for j in m.get("experience", [])],
        "projects": [_row("projects", p["id"], **{f: p.get(f) or "" for f in ROWS["projects"]}, links=links(p.get("links")),
                          bullets=bullets(p)) for p in m.get("projects", [])],
        "education": _numbered("education", school),
        "certifications": _numbered("certifications", ({"text": x} for x in m.get("certifications", []))),
        "other": _numbered("other", ({"heading": s["heading"], "lines": "\n".join(s["lines"])} for s in m.get("other_sections", [])))}


def pairs(form: dict) -> list[tuple[str, str]]:
    """The form as a browser sends it, in the order of the page."""
    def rows(path, kind, items):
        for r in items:
            here = f"{path}.{r['key']}"
            yield from ((f"{here}.{f}", r[f]) for f in ROWS[kind] if f != "bold" or r[f])
            for inner in INSIDE.get(kind, ()):
                yield from rows(f"{here}.{inner}", inner, r[inner])
    return [x for s in SECTIONS for x in rows(s, s, form[s])]


def parse(typed: Iterable[tuple[str, str]]) -> dict:
    """The form from what was sent. The order of the boxes is the order of the rows."""
    form = {s: [] for s in SECTIONS}
    known: dict[str, dict] = {}
    for name, value in typed:
        *where, field = name.split(".")
        if len(where) not in (2, 4) or not all(re.fullmatch(r"\w+", x) for x in where):
            continue
        kind, key = where[-2:]
        above = known.get(".".join(where[:-2])) if len(where) == 4 else form
        if field not in ROWS.get(kind, ()) or not isinstance((above or {}).get(kind), list):
            continue
        path = ".".join(where)
        if path not in known:
            known[path] = _row(kind, key)
            above[kind].append(known[path])
        known[path][field] = value.replace("\r\n", "\n").replace("\r", "\n")
    return form


# ------------------------------------------------------------------ and back

def _clean(text: str, stored: str | None) -> str:
    """A bullet or skill you changed is cleaned as in an uploaded file: one line, plain quotes."""
    return text if text == stored else norm_ws(clean_chars(text))


def _links(rows: list[dict]) -> list[dict]:
    return [{k: r[k] for k in LINK} for r in rows if r["text"].strip() or r["url"].strip()]


def close_form(form: dict, base: dict) -> tuple[dict, dict[str, str]]:
    """(the master, {box: what it still needs}). Rows left empty are dropped. Contact lines, job facts,
    education, certifications and other sections are taken exactly as typed."""
    errors: dict[str, str] = {}
    old = {x["id"]: x for k in IDS for x in base.get(k, [])}
    texts = {b["id"]: b["text"] for k in INSIDE for e in base.get(k, []) for b in e["bullets"]}

    def need(path: str, row: dict, fields: dict[str, str]):
        errors.update({f"{path}.{row['key']}.{f}": say for f, say in fields.items() if not row[f].strip()})

    def bullets(rows):
        return [{"id": r["key"], "text": _clean(r["text"], texts.get(r["key"]))} for r in rows if r["text"].strip()]

    m = copy.deepcopy(base)
    m["header"] = [r["text"] for r in form["header"] if r["text"].strip()]
    if not m["header"]:
        errors[f"header.{form['header'][0]['key']}.text" if form["header"] else "header"] = "A resume needs your name."
    m["header_links"] = _links(form["links"])
    m["summary"] = [{"id": r["key"], "text": _clean(r["text"], old.get(r["key"], {}).get("text"))}
                    for r in form["summary"] if r["text"].strip()]
    m["skills"] = []
    for r in form["skills"]:
        was = old.get(r["key"]) or {"label": None, "items": []}
        items = was["items"] if was["items"] and r["items"] == _items(was) else \
            split_top_level(norm_ws(clean_chars(r["items"].replace("\n", ", "))))
        if items:
            m["skills"].append({**{k: v for k, v in was.items() if k not in ("label", "items")}, "id": r["key"],
                                "label": _clean(r["label"], was["label"]), "items": list(items)})
        elif r["label"].strip():
            need("skills", r, {"items": "Add a skill, or remove this category."})
    m["experience"], m["projects"] = [], []
    for kind, wants in (("experience", {"title": "A job needs a title.", "company": "A job needs a company.", "dates": "A job needs dates."}),
                        ("projects", {"name": "A project needs a name."})):
        for r in form[kind]:
            facts, lines = {f: r[f] for f in ROWS[kind]}, bullets(r["bullets"])
            links = _links(r["links"]) if kind == "projects" else []
            if not (lines or links or any(v.strip() for v in facts.values())):
                continue
            need(kind, r, wants)
            was = old.get(r["key"], {})
            entry = {**was, "id": r["key"], **facts, "bullets": lines}
            if kind == "projects":
                entry["links"] = links
                if (was.get("name"), was.get("context") or "") != (r["name"], r["context"]):
                    entry["kind"] = project_kind(r["name"], r["context"])
                entry.setdefault("inline", False)
            m[kind].append(entry)
    school = [r for r in form["education"] if r["text"].strip() or r["right"].strip()]
    m["education"] = [r["text"] + (SEP + r["right"] if r["right"] else "") for r in school]
    m["layout"] = {**(m.get("layout") or {}), "education_bold": [bool(r["bold"]) for r in school]}
    m["certifications"] = [r["text"] for r in form["certifications"] if r["text"].strip()]
    m["other_sections"] = [{"heading": r["heading"], "lines": [x for x in r["lines"].split("\n") if x.strip()]}
                           for r in form["other"] if r["heading"].strip() or r["lines"].strip()]
    for r in form["other"]:
        if r["lines"].strip():
            need("other", r, {"heading": "This section needs a heading."})
    if m == base:
        return m, errors
    m["edited_by_hand"] = True
    m["tools"] = build_tools_index(m)
    return m, errors


# ------------------------------------------------------------------ add, remove and move

def used_ids(master: dict, db=None) -> set[str]:
    """Every id of this master and of the versions in the history, so a removed one is not given again."""
    from pathlib import Path

    from .history import History, to_json
    found = set(re.findall(r'"id":\s*"(\w+)"', to_json(master)))
    if db and Path(db).exists():
        h = History(db)
        try:
            for (text,) in h.con.execute("SELECT content FROM masters"):
                found.update(re.findall(r'"id":\s*"(\w+)"', text))
        finally:
            h.close()
    return found


def _list(form: dict, path: list[str]) -> tuple[str, list[dict]]:
    kind, rows = path[-1], form.get(path[0])
    if len(path) == 3 and rows is not None:
        row = next((r for r in rows if r["key"] == path[1]), None)
        rows = row.get(kind) if row and kind in INSIDE.get(path[0], ()) else None
    elif len(path) != 1:
        rows = None
    if rows is None:
        raise LookupError("There is no such row.")
    return kind, rows


def apply(form: dict, do: str, used: set[str]) -> str:
    """One step: add:LIST, or up:, down: or remove:ROW. The path of the row to go on with."""
    step, _, where = do.partition(":")
    path = where.split(".")
    if step == "add":
        kind, rows = _list(form, path)
        prefix = f"{path[1]}_b" if kind == "bullets" else IDS.get(kind, "") if len(path) == 1 else ""
        taken = [int(x[len(prefix):]) for x in {*(used if prefix else ()), *(r["key"] for r in rows)}
                 if x.startswith(prefix) and x[len(prefix):].isdecimal()]
        row = _row(kind, f"{prefix}{max(taken, default=0) + 1}")
        if "bullets" in row:
            row["bullets"] = [_row("bullets", f"{row['key']}_b1")]
        rows.insert(0 if kind == "experience" else len(rows), row)          # the newest job comes first
        return f"{where}.{row['key']}"
    if step not in ("up", "down", "remove"):
        raise LookupError("There is no such step.")
    _, rows = _list(form, path[:-1])
    n = next((i for i, r in enumerate(rows) if r["key"] == path[-1]), None)
    if n is None:
        raise LookupError("There is no such row.")
    if step == "remove":
        del rows[n]
        return ".".join(path[:-1]) + (f".{rows[min(n, len(rows) - 1)]['key']}" if rows else "")
    to = n + (1 if step == "down" else -1)
    if 0 <= to < len(rows):
        rows.insert(to, rows.pop(n))
    return where


# ------------------------------------------------------------------ notes

def notes(form: dict, master: dict, cfg: dict) -> dict[str, list[str]]:
    """{path of a row or box: what to look at}; "" holds what is about no single line. They only report."""
    out: dict[str, list[str]] = {}

    def add(path, *said):
        if said:
            out.setdefault(path, []).extend(x[0].upper() + x[1:] for x in said)
    at = {}
    for kind in INSIDE:
        for e in master[kind]:
            at[e["id"]] = f"{kind}.{e['id']}"
            for b in e["bullets"]:
                at[b["id"]] = f"{kind}.{e['id']}.bullets.{b['id']}"
                add(at[b["id"]], *bullet_issues(b["text"]))
    for said in repeated_verbs(master):
        text, _, ids = said.rpartition(": ")
        for i in ids.split(", "):
            add(at[i], text)
    for said in config_lint(master, cfg):
        add(at.get(said.split(" ", 1)[0], ""), said)
    for j in form["experience"]:
        if j["dates"].strip() and not DATES_FULL.match(j["dates"]):
            add(f"experience.{j['key']}.dates", "this does not read as dates, like Jan 2024 - Present")
    for path, rows in [("links", form["links"]), *((f"projects.{p['key']}.links", p["links"]) for p in form["projects"])]:
        for r in rows:
            if r["url"].strip() and not re.match(r"(https?://|mailto:)\S+$", r["url"].strip(), re.I):
                add(f"{path}.{r['key']}.url", "a link starts with https:// or mailto:")
    return out
