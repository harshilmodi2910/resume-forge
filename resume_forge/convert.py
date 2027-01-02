"""Section 1A: convert the master resume into master.json. Code only, no LLM."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from .privacy import master_has_key
from .progress import say
from .extract import Line, extract
from .textutil import SEP, find_dates, segments, split_top_level

SECTION_ALIASES = {
    "summary": ["summary", "professional summary", "profile", "objective"],
    "skills": ["skills", "technical skills", "core competencies"],
    "experience": ["experience", "work experience", "professional experience", "employment"],
    "projects": ["projects", "academic projects", "personal projects"],
    "education": ["education"],
    "certifications": ["certifications", "certificates", "licenses"],
}
_ALIAS = {alias: key for key, names in SECTION_ALIASES.items() for alias in names}


class ConversionError(Exception):
    pass


class ConversionDeclined(Exception):
    pass


def file_hash(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------ section split

def _norm_heading(text: str) -> str:
    t = text.replace(SEP, " ").strip().rstrip(":").strip().lower()
    t = re.sub(r"\s+", " ", t)
    return t


def _known_heading(line: Line) -> str | None:
    if line.bullet:
        return None
    t = _norm_heading(line.text)
    if len(t.split()) > 4:
        return None
    return _ALIAS.get(t)


def _unknown_heading(line: Line, current: str | None) -> bool:
    if line.bullet or SEP in line.text:
        return False
    t = line.text.strip().rstrip(":")
    words = t.split()
    if not (1 <= len(words) <= 4) or len(t) < 3:
        return False
    if re.search(r"[\d|,;:()@/]", t):
        return False
    if not all(w[0].isupper() or w in ("&", "and", "of") for w in words):
        return False
    if line.heading or t.isupper():
        return True
    return line.bold and current not in ("experience", "projects")


def split_sections(lines: list[Line]):
    header: list[Line] = [ln for ln in lines if ln.source == "header"]
    body = [ln for ln in lines if ln.source != "header"]
    sections: list[tuple[str, str, list[Line]]] = []   # (key, heading text, lines)
    current = None
    for ln in body:
        key = _known_heading(ln)
        if key is None and current is not None and _unknown_heading(ln, current):
            key = "other"
        if key:
            sections.append((key, ln.text, []))
            current = key
        elif current is None:
            header.append(ln)
        else:
            sections[-1][2].append(ln)
    return header, sections


# --------------------------------------------------------- entry structure

def _group_entries(lines: list[Line]) -> list[tuple[list[Line], list[Line]]]:
    """Group into (title lines, bullet lines) pairs."""
    entries: list[tuple[list[Line], list[Line]]] = []
    for ln in lines:
        if ln.bullet:
            if not entries:
                raise ConversionError(f"Found a bullet before any entry title: {ln.text!r}")
            entries[-1][1].append(ln)
        else:
            if entries and not entries[-1][1] and len(entries[-1][0]) < 3:
                entries[-1][0].append(ln)
            else:
                entries.append(([ln], []))
    return entries


_LOCATION = re.compile(r"^[A-Z][\w .'-]+,\s*[A-Z][\w .'-]+$|^Remote$|^Hybrid$", re.I)


def _parse_job(title_lines: list[Line]) -> dict:
    texts = [ln.text for ln in title_lines]
    info = {"title": "", "company": "", "location": "", "dates": ""}

    def take_dates(line):
        segs = segments(line)
        for i in range(len(segs) - 1, -1, -1):
            found = find_dates(segs[i])
            if found:
                rest, dates = found
                segs = segs[:i] + ([rest] if rest else []) + segs[i + 1:]
                return segs, dates
        return segs, ""

    parsed = [take_dates(t) for t in texts]
    date_idx = next((i for i, (_, d) in enumerate(parsed) if d), None)
    if date_idx is None:
        raise ConversionError("No dates found for experience entry:\n  " + "\n  ".join(texts))
    info["dates"] = parsed[date_idx][1]

    def fill_from_pipes(segs):
        parts = [p.strip() for s in segs for p in s.split(" | ") if p.strip()]
        return parts

    if len(parsed) == 1:
        parts = fill_from_pipes(parsed[0][0])
        if len(parts) >= 2:
            info["title"], info["company"] = parts[0], parts[1]
            info["location"] = parts[2] if len(parts) > 2 else ""
            if len(parts) > 3:
                raise ConversionError("Too many parts in experience line: " + texts[0])
    elif len(parsed) == 2:
        title_i = date_idx
        other_i = 1 - date_idx
        title_parts = fill_from_pipes(parsed[title_i][0])
        other_parts = fill_from_pipes(parsed[other_i][0])
        if date_idx == 0:
            # Title  dates / Company  Location
            if len(title_parts) == 1:
                info["title"] = title_parts[0]
                info["company"] = other_parts[0] if other_parts else ""
                info["location"] = other_parts[1] if len(other_parts) > 1 else ""
            elif len(title_parts) >= 2 and not other_parts:
                info["title"], info["company"] = title_parts[0], title_parts[1]
            else:
                info["title"] = title_parts[0] if title_parts else ""
                info["company"] = other_parts[0] if other_parts else ""
                info["location"] = other_parts[1] if len(other_parts) > 1 else ""
        else:
            # Company  Location / Title  dates
            info["company"] = other_parts[0] if other_parts else ""
            info["location"] = other_parts[1] if len(other_parts) > 1 else ""
            info["title"] = title_parts[0] if title_parts else ""
        if info["location"] and not _LOCATION.match(info["location"]):
            raise ConversionError("Could not tell the company from the location:\n  " + "\n  ".join(texts))
    if not (info["title"] and info["company"] and info["dates"]):
        raise ConversionError("Could not split experience entry into title, company and dates:\n  "
                              + "\n  ".join(texts)
                              + "\nEdit the master resume so each job has a title line and a "
                                "company line with dates, then run again.")
    return info


def _parse_project(title_lines: list[Line]) -> dict:
    links = []
    for ln in title_lines:
        for lk in ln.links:
            if lk not in links:
                links.append(lk)
    info = {"name": "", "context": "", "dates": "", "links": links}
    extra: list[str] = []
    for n, ln in enumerate(title_lines):
        text = ln.text
        for lk in links:
            if lk["text"] and lk["text"] in text:
                idx = text.rfind(lk["text"])
                text = text[:idx] + text[idx + len(lk["text"]):]
        # removing a link can leave a dangling or doubled " | " separator
        text = re.sub(r"[ ]*\|[ ]*(?=\||\t|$)", "", text)
        text = re.sub(r"^[ ]*\|[ ]*", "", text).strip(" \t")
        segs = segments(text)
        if n == 0 and segs:
            info["name"] = segs[0]
            segs = segs[1:]
            found = find_dates(info["name"]) if not segs else None
            if found and found[0]:
                info["name"], info["dates"] = found
        for seg in segs:
            found = find_dates(seg)
            if found and not info["dates"]:
                rest, info["dates"] = found
                if rest:
                    extra.append(rest)
            else:
                extra.append(seg)
    if extra:
        info["context"] = " | ".join(extra) if len(extra) > 1 else extra[0]
        if len(extra) > 1:
            raise ConversionError("Too many parts in project title: " + title_lines[0].text)
    if not info["name"]:
        raise ConversionError("Project without a name: " + title_lines[0].text)
    return info


def project_kind(name: str, context: str) -> str:
    text = f"{name} {context}".lower()
    if "home lab" in text or "homelab" in text:
        return "home lab project"
    if re.search(r"academic|graduate|course|capstone|thesis|class", text):
        return "academic project"
    if "personal" in text:
        return "personal project"
    return "project (not paid work)"


def _parse_skill_line(text: str) -> dict:
    if ":" in text:
        label, items = text.split(":", 1)
    else:
        label, items = "", text
    return {"label": label.strip(), "items": split_top_level(items.strip().rstrip("."))}


# ------------------------------------------------------------------ build

def header_links(header_lines: list[Line]) -> list[dict]:
    """Every hyperlink in the header lines, target exactly as written in the master."""
    out: list[dict] = []
    for ln in header_lines:
        for lk in ln.links:
            item = {"text": lk.get("text", ""), "url": lk.get("url", "")}
            if item["url"] and item not in out:
                out.append(item)
    return out


def build_master(lines: list[Line], source_file: str, source_hash: str) -> dict:
    header_lines, sections = split_sections(lines)
    if not sections:
        raise ConversionError("No section headings found (Experience, Education, Skills, ...).")

    header: list[str] = []
    for ln in header_lines:
        header.extend(segments(ln.text))

    data = {
        "source_file": source_file,
        "source_hash": source_hash,
        "edited_by_hand": False,
        "header": header,
        "header_links": header_links(header_lines),
        "summary": [],
        "skills": [],
        "experience": [],
        "projects": [],
        "education": [],
        "certifications": [],
        "other_sections": [],
        "layout": {"education_bold": [], "section_order": [], "headings": {}},
    }
    seen = set()
    for key, heading, sec_lines in sections:
        data["layout"]["section_order"].append(key)
        if key != "other":
            if key in seen:
                raise ConversionError(f"The {key} section appears twice.")
            seen.add(key)
            data["layout"]["headings"][key] = heading
        if key == "summary":
            for ln in sec_lines:
                data["summary"].append({"id": f"sum{len(data['summary']) + 1}", "text": ln.text})
        elif key == "skills":
            for ln in sec_lines:
                sk = _parse_skill_line(ln.text)
                data["skills"].append({"id": f"sk{len(data['skills']) + 1}", **sk})
        elif key == "experience":
            for title_lines, bullets in _group_entries(sec_lines):
                n = len(data["experience"]) + 1
                info = _parse_job(title_lines)
                data["experience"].append({
                    "id": f"exp{n}", **info,
                    "bullets": [{"id": f"exp{n}_b{i}", "text": b.text}
                                for i, b in enumerate(bullets, 1)],
                })
        elif key == "projects":
            for title_lines, bullets in _group_entries(sec_lines):
                n = len(data["projects"]) + 1
                inline = False
                if not bullets and len(title_lines) == 1 and ": " in title_lines[0].text:
                    # "Name: description" written as one paragraph
                    name, desc = title_lines[0].text.split(": ", 1)
                    info = {"name": name.strip(), "context": "", "dates": "",
                            "links": list(title_lines[0].links)}
                    bullet_texts, inline = [desc.strip()], True
                else:
                    info = _parse_project(title_lines)
                    bullet_texts = [b.text for b in bullets]
                entry = {"id": f"proj{n}", **info,
                         "kind": project_kind(info["name"], info["context"]),
                         "inline": inline,
                         "bullets": [{"id": f"proj{n}_b{i}", "text": t}
                                     for i, t in enumerate(bullet_texts, 1)]}
                data["projects"].append(entry)
        elif key == "education":
            for ln in sec_lines:
                data["education"].append(ln.text)
                data["layout"]["education_bold"].append(ln.bold or bool(ln.bold_prefix))
        elif key == "certifications":
            data["certifications"].extend(ln.text for ln in sec_lines)
        else:
            data["other_sections"].append({"heading": heading, "lines": [ln.text for ln in sec_lines]})

    verify_master(data, lines, sections)
    if master_has_key(data):
        raise ConversionError("This resume has text that looks like a key, such as an API key or a password in a link. It was not kept. "
                              "Remove it from the file and try again.")
    data["tools"] = build_tools_index(data)
    return data


# ------------------------------------------------------------ tools index

# PowerShell, TCP/IP, SY0-701, AWS, MITRE: a capital plus another capital or a digit
_TOOL_TOKEN = re.compile(r"(?<![\w-])[A-Z][A-Za-z0-9+#.&]*[A-Z0-9+#][A-Za-z0-9+#]*(?:/[A-Za-z0-9]+)*(?![\w-])")


def skill_atoms(item: str) -> list[str]:
    """A skill item, its name without the parentheses, and each part inside them."""
    item = item.strip()
    atoms = [item]
    m = re.match(r"^(.*?)\s*\((.*)\)\s*$", item)
    if m:
        atoms.append(m.group(1).strip())
        atoms.extend(x.strip() for x in split_top_level(m.group(2)))
    return [a for a in dict.fromkeys(atoms) if a]


# Words that make a skill name a practice or a concept rather than a tool or product
# ("Data Privacy Policy", "Root Cause Analysis", "Port Scanning", "Least Privilege").
CONCEPT_WORDS = {
    "analysis", "analytics", "assessment", "assessments", "audit", "auditing", "awareness", "basics",
    "communication", "compliance", "concepts", "continuity", "controls", "custody", "design", "detection",
    "development", "documentation", "encryption", "engineering", "escalation", "fingerprinting",
    "forensics", "framework", "frameworks", "fundamentals", "governance", "grabbing", "hardening",
    "hashing", "hunting", "indexing", "injection", "integration", "intelligence", "investigation",
    "management", "mapping", "methodology", "metrics", "model", "monitoring", "planning", "policies",
    "policy", "principles", "privacy", "privilege", "recovery", "regulations", "remediation",
    "reporting", "research", "response", "review", "scanning", "scoring", "segmentation", "signatures",
    "simulation", "support", "switching", "telemetry", "testing", "tracking", "training", "triage",
    "trust", "types", "verification", "automation", "administration", "operations", "security",
    "tools", "recon", "validation", "secure", "technical", "administrative", "physical", "protocols",
    "ports", "subnetting", "ticketing",
}


def is_tool_term(term: str) -> bool:
    """True for a tool, product or technology name (Wazuh, Active Directory, TCP/IP, pytest),
    False for a practice or concept (Data Privacy Policy, Defense in Depth, Incident Triage).
    A name is a tool when none of its words is a concept word and, if it has several words,
    each one is capitalized, an acronym or a number."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9+#.&/'-]*", term)
    if not words or any(w.lower().strip(".") in CONCEPT_WORDS for w in words):
        return False
    if len(words) == 1:
        return True
    return all(w[0].isupper() or w[0].isdigit() for w in words)


def build_tools_index(data: dict) -> list[str]:
    """Every tool and technology name in the master (spec 3.4): skill items and the parts
    inside their parentheses, plus tool-like names written in bullets (PowerShell, TCP/IP,
    SY0-701). Used by the validators (V4, V5) and the skills pairing rule (7.3)."""
    terms: list[str] = []
    for sk in data.get("skills", []):
        for item in sk["items"]:
            for a in skill_atoms(item):
                if len(a.split()) <= 4 and len(a) >= 2:
                    terms.append(a)
    for p in data.get("projects", []):          # tech stack segments of project titles
        for seg in p["name"].split(" | ")[1:]:
            for a in split_top_level(seg):
                if 2 <= len(a.strip()) and len(a.split()) <= 3:
                    terms.append(a.strip())
    for e in data.get("experience", []) + data.get("projects", []):
        for b in e["bullets"]:
            for tok in _TOOL_TOKEN.findall(b["text"]):
                tok = tok.rstrip(".")
                if len(tok) >= 2:
                    terms.append(tok)
    return sorted(dict.fromkeys(terms), key=lambda t: (-len(t), t))


# ----------------------------------------------------------------- verify

def _all_values(obj) -> list[str]:
    vals = []
    if isinstance(obj, str):
        vals.append(obj)
    elif isinstance(obj, list):
        for v in obj:
            vals.extend(_all_values(v))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("id", "source_file", "source_hash", "edited_by_hand", "layout", "kind",
                     "inline", "url"):
                continue
            vals.extend(_all_values(v))
    return vals


_SEPARATOR_JUNK = re.compile(r"^[\s|:,;.\-\u2013\u2014\u2022]*$")


def _covered(line: str, values: list[str]) -> bool:
    rest = line
    for v in sorted(set(values), key=len, reverse=True):
        if v:
            rest = rest.replace(v, "\x00")
    rest = rest.replace("\x00", " ")
    return bool(_SEPARATOR_JUNK.match(rest))


def verify_master(data: dict, lines: list[Line], sections) -> None:
    problems = []
    raw = "\n".join(ln.text for ln in lines)
    raw_links = {lk["text"] for ln in lines for lk in ln.links}

    for v in _all_values({k: data[k] for k in ("header", "summary", "skills", "experience",
                                              "projects", "education", "certifications",
                                              "other_sections")}):
        if v not in raw and v not in raw_links:
            problems.append(f"Value not found in the source text: {v!r}")

    # Every non-empty source line must be stored somewhere.
    header_vals = data["header"]
    sec_vals = {
        "summary": _all_values(data["summary"]),
        "skills": _all_values(data["skills"]),
        "experience": _all_values(data["experience"]),
        "projects": _all_values(data["projects"]),
        "education": data["education"],
        "certifications": data["certifications"],
    }
    other_vals = _all_values(data["other_sections"])
    header_lines, _ = split_sections(lines)
    for ln in header_lines:
        if not _covered(ln.text, header_vals):
            problems.append(f"Header line was not stored: {ln.text!r}")
    for key, heading, sec_lines in sections:
        vals = sec_vals.get(key, other_vals)
        for ln in sec_lines:
            if not _covered(ln.text, vals):
                problems.append(f"Line in {key} was not stored: {ln.text!r}")

    for job in data["experience"]:
        for f in ("title", "company", "dates"):
            if not job.get(f):
                problems.append(f"Experience entry {job['id']} has no {f}.")
        for b in job["bullets"]:
            if not b["text"].strip():
                problems.append(f"Empty bullet {b['id']}.")
    for proj in data["projects"]:
        for b in proj["bullets"]:
            if not b["text"].strip():
                problems.append(f"Empty bullet {b['id']}.")
    if not data["header"]:
        problems.append("No header (name and contact details) found.")
    if problems:
        raise ConversionError("Conversion checks failed:\n  - " + "\n  - ".join(problems))


# ---------------------------------------------------------------- summary

def config_lint(data: dict, cfg: dict | None) -> list[str]:
    """Spec 3.6: master problems measured against config.yaml."""
    if not cfg:
        return []
    out = []
    for job in data.get("experience", []):
        want = (cfg.get("experience_bullets") or {}).get(job["id"])
        if want is not None and int(want) != len(job["bullets"]):
            out.append(f"{job['id']} ({job['title']}) has {len(job['bullets'])} bullets; "
                       f"experience_bullets asks for {want}")
    pcfg = cfg.get("projects") or {}
    max_b = int(pcfg.get("max_bullets", 2))
    for p in data.get("projects", []):
        if len(p["bullets"]) > max_b:
            out.append(f"{p['id']} ({p['name'].split(' | ')[0]}) has {len(p['bullets'])} bullets; "
                       f"only {max_b} are shown")
    heads = [p["name"].split(" | ")[0].strip().lower() for p in data.get("projects", [])]
    for kind in ("required", "preferred"):
        for name in pcfg.get(kind) or []:
            if not any(h == name.strip().lower() or h.startswith(name.strip().lower()) for h in heads):
                out.append(f"{kind} project {name!r} is not in the master resume")
    labels = [s["label"] for s in data.get("skills", [])]
    for name in (cfg.get("skills") or {}).get("always_keep_categories") or []:
        if name not in labels:
            out.append(f"always-keep skill category {name!r} is not in the master resume")
    return out


def describe(data: dict, cfg: dict | None = None) -> str:
    out = []
    h = data["header"]
    out.append(f"Header: {len(h)} lines ({', '.join(_header_kind(x) for x in h)})")
    out.append(f"Summary: {len(data['summary'])} lines")
    n_items = sum(len(s["items"]) for s in data["skills"])
    out.append(f"Skills: {len(data['skills'])} categories, {n_items} items")
    out.append("Experience:")
    for j in data["experience"]:
        out.append(f"  {j['title']} | {j['company']} | {j['dates']} | {len(j['bullets'])} bullets")
    n_pb = sum(len(p["bullets"]) for p in data["projects"])
    out.append(f"Projects: {len(data['projects'])} entries, {n_pb} bullets")
    for p in data["projects"]:
        extra = f" | {p['context']}" if p["context"] else ""
        links = f" | {len(p['links'])} link(s)" if p["links"] else ""
        out.append(f"  {p['name']}{extra}{links} | {len(p['bullets'])} bullets")
    out.append(f"Education: {len(data['education'])} lines")
    out.append(f"Certifications: {len(data['certifications'])} lines")
    others = ", ".join(s["heading"] for s in data["other_sections"]) or "none"
    out.append(f"Other sections kept as is: {others}")
    from .rules import master_wording_report
    problems = master_wording_report(data) + config_lint(data, cfg)
    if problems:
        out.append(f"Wording problems in the master ({len(problems)}), fix these in your master resume:")
        out.extend(f"  - {p}" for p in problems)
    else:
        out.append("Wording problems in the master: none")
    return "\n".join(out)


def _header_kind(text: str) -> str:
    if "@" in text:
        return "contact"
    if re.search(r"https?://|www\.|\.com|\.io|\.dev|linkedin|github", text, re.I):
        return "links"
    if re.search(r"\d{3}.*\d{4}", text):
        return "contact"
    return "name" if len(text.split()) <= 4 else "text"


# ------------------------------------------------------------ entry point

def _with_tools(data: dict) -> dict:
    """master.json saved before the tools index existed (or edited by hand) gets one."""
    data["tools"] = build_tools_index(data)
    return data


def load_master(json_path: str | Path) -> dict:
    return _with_tools(json.loads(Path(json_path).read_text(encoding="utf-8")))


def read_master(source: str | Path) -> dict:
    """Read and check a resume file. Nothing is saved."""
    source = Path(source)
    return build_master(extract(source), source.name, file_hash(source))


def write_master(data: dict, json_path: str | Path) -> None:
    """Save master.json in one step, so a crash can't leave half of it. The old one is kept as a backup."""
    path = Path(json_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.stem + ".new.json")
    try:
        with open(new, "w", encoding="utf-8") as out:
            out.write(json.dumps(data, indent=2, ensure_ascii=False))
            out.flush()
            os.fsync(out.fileno())
        if path.exists():
            shutil.copyfile(path, path.with_name(path.stem + ".backup.json"))
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


def _ask(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def master_status(source: str | Path, json_path: str | Path) -> tuple[str, dict | None]:
    """What a run would do with master.json, without asking or saving anything: "ready" (use it),
    "edited" (the resume changed, but master.json was edited by hand) or "convert". With the
    master.json that is there now, if any."""
    source, json_path = Path(source), Path(json_path)
    old = load_master(json_path) if json_path.exists() else None
    if not source.exists():
        if old is None:
            raise ConversionError(f"Master resume not found: {source}")
        return "ready", old
    # master_file_hash: the file as it was when another master was saved on the Master page
    if old is not None and file_hash(source) in (old.get("source_hash"), old.get("master_file_hash")):
        return "ready", old
    return ("edited" if old is not None and old.get("edited_by_hand") else "convert"), old


def ensure_master(source: str | Path, json_path: str | Path, assume_yes: bool = False,
                  dry_run: bool = False, force: bool = False, cfg: dict | None = None) -> dict:
    source, json_path = Path(source), Path(json_path)
    status, old = master_status(source, json_path)
    if not source.exists() or (status == "ready" and not force and not dry_run):
        return old
    if old is not None and old.get("edited_by_hand") and not dry_run:
        say(f"Warning: {source.name} changed, but {json_path.name} was edited by hand.")
        if not _ask("Re-convert and replace your hand edits (a backup is kept)? (y/n) "):
            return old

    data = read_master(source)
    say(describe(data, cfg))
    if dry_run:
        say("(dry run, nothing saved)")
        return data
    if not assume_yes and not _ask(f"Save {json_path.name}? (y/n) "):
        raise ConversionDeclined("Not saved.")
    write_master(data, json_path)
    say(f"Saved {json_path}")
    return data
