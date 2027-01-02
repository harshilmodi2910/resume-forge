"""Nothing in the repository may be about the real person: not their name (except in LICENSE), user
names, city, project names, employers or resume text.

What to look for comes from this computer's own master.json, which Git ignores, so this file holds
none of it. A failure names the file, the line and the kind, never the text itself."""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

import pytest
from test_repo_hygiene import files_git_would_commit

from resume_forge.privacy import company_core

ROOT = Path(__file__).resolve().parents[1]
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".ttf"}    # test_repo_hygiene lists each picture that was looked at
OWN_NAME = "resume forge"       # this program is on the resume too, and may name itself
RUN = 7                         # this many words of a bullet in a row are no coincidence


def words(text: str) -> list[str]:
    """The words alone, so that bold marks, quotes and a text split over two lines of code don't hide it."""
    return re.sub(r"[\W_]+", " ", re.sub(r"\\[nt]", " ", text)).lower().split()


def look_for(master: dict) -> list[tuple[str, str]]:
    """(kind, text as words) of everything private."""
    header = [part.strip() for line in master["header"] for part in line.split("|")]
    links = " ".join(header + [x.get("url", "") for x in master.get("header_links", [])])
    out = [("your name", header[0])] + [("your name", w) for w in header[0].split() if len(w) > 2]
    out += [("a user name of yours", u) for u in re.findall(r"(?:github\.com|linkedin\.com/in)/([\w-]+)", links)]
    out += [("a user name of yours", p.split("@")[0]) for p in header if re.fullmatch(r"\S+@\S+", p)]
    out += [("your city", m[1]) for p in header[1:] if (m := re.fullmatch(r"([A-Za-z .'-]+), *[A-Za-z .]+(?: \d{5})?(?: ?\([^)]*\))?", p))]
    for job in master.get("experience", []):
        out += [("an employer", x) for x in (job["company"], company_core(job["company"]))]
        out += [("the place of a job", job.get("location") or ""), ("the dates of a job", job.get("dates") or "")]
    for p in master.get("projects", []):
        name = p["name"].split(" | ")[0]
        out += [("a project name", n) for n in (name, name.split(":")[0], re.sub(r"\(.*?\)", "", name))]
    out += [("a school or certificate line", x) for x in master.get("education", []) + master.get("certifications", [])]
    done = {(kind, " ".join(words(text))) for kind, text in out}
    return sorted((k, t) for k, t in done if t and t != OWN_NAME)


def resume_runs(master: dict) -> set[str]:
    texts = [b["text"] for k in ("experience", "projects") for e in master.get(k, []) for b in e["bullets"]]
    texts += [s["text"] for s in master.get("summary", [])]
    out = set()
    for w in map(words, texts):
        out |= {" ".join(w[i:i + RUN]) for i in range(max(1, len(w) - RUN + 1))} if len(w) >= 4 else set()
    return out


def found(text: str, master: dict, name_may_stay: bool = False) -> list[str]:
    lines, all_words = [], []
    for n, line in enumerate(text.splitlines(), 1):
        for w in words(line):
            all_words.append(w)
            lines.append(n)
    flat = " " + " ".join(all_words) + " "
    starts, at = {}, 1
    for n, w in enumerate(all_words):
        starts[at] = lines[n]
        at += len(w) + 1
    out = []
    for kind, private in look_for(master):
        if name_may_stay and kind == "your name":
            continue
        for m in re.finditer(f"(?= {re.escape(private)} )", flat):
            out.append(f"line {starts[m.start() + 1]}: {kind}")
    runs = resume_runs(master)
    for n in range(len(all_words)):
        if " ".join(all_words[n:n + RUN]) in runs:
            out.append(f"line {lines[n]}: text of a resume bullet")
    return list(dict.fromkeys(out))


def text_of(path: Path) -> str:
    if path.suffix.lower() == ".docx":
        with zipfile.ZipFile(path) as z:
            return "\n".join(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>|<w:tab/>", "\n", z.read(n).decode("utf-8", "ignore")))
                             for n in z.namelist() if n.endswith((".xml", ".rels")))
    return path.read_text(encoding="utf-8", errors="ignore")


def test_no_private_details_in_the_repository():
    own = ROOT / "master.json"
    if not own.exists():
        pytest.skip("needs your own master.json (never committed) to know what to look for")
    master = json.loads(own.read_text(encoding="utf-8"))
    if master["header"][0] == "Jordan Avery":
        pytest.skip("master.json is the made-up sample")
    bad = []
    for p in files_git_would_commit():
        if p.suffix.lower() in PICTURES or not (ROOT / p).is_file():
            continue
        bad += [f"{p}, {x}" for x in found(text_of(ROOT / p), master, name_may_stay=str(p) == "LICENSE")]
        bad += [f"{p}, its own name: {x}" for x in found(str(p), master)]
    assert not bad, "Private details would be committed:\n" + "\n".join(bad)


MASTER = {
    "header": ["Casey Morgan", "Pine Harbor, Oregon | (202) 555-0143 | casey.m@mail.test | github.com/cmorgan77 | casey.dev"],
    "header_links": [{"text": "LinkedIn", "url": "https://www.linkedin.com/in/casey-morgan-it/"}],
    "experience": [{"company": "Tallpine Labs, Inc.", "location": "Old Mill, OR", "dates": "Mar 2021 - Jul 2022", "bullets": [
        {"text": "Watered **forty** desk plants every Friday and logged the soil readings in a shared sheet."}]}],
    "projects": [{"name": "leafwatch: Plant Health Tracker | Python", "bullets": []}, {"name": "resume-forge: Tool | Python", "bullets": []},
                 {"name": "Garden Audit (GRDN)", "bullets": []}],
    "education": ["BS in Botany\tMay 2020"], "certifications": [], "summary": []}


@pytest.mark.parametrize("text,kind", [
    ("by Casey Morgan", "your name"), ("Dear Morgan,", "your name"), ("https://github.com/CMorgan77/x", "a user name of yours"),
    ("linkedin.com/in/casey-morgan-it", "a user name of yours"), ("casey.m@example.com", "a user name of yours"),
    ("like Pine Harbor, OR", "your city"), ("at Tallpine Labs LLC", "an employer"), ("in Old Mill, OR", "the place of a job"),
    ("Mar 2021 - Jul 2022", "the dates of a job"), ("name: leafwatch", "a project name"), ("the Garden-Audit repo", "a project name"),
    ("BS in Botany | May 2020", "a school or certificate line"),
    ('x = ("watered forty desk plants "\n     "every Friday and more")', "text of a resume bullet")])
def test_each_kind_is_found(text, kind):
    assert any(x.endswith(kind) for x in found(text, MASTER)), found(text, MASTER)


def test_made_up_text_and_the_license_pass():
    assert found("resume-forge tailors a resume. Jordan Avery watered plants in Portland, OR.", MASTER) == []
    assert found("Copyright 2026 Casey Morgan", MASTER, name_may_stay=True) == []


def test_a_failure_never_repeats_the_private_text():
    said = " ".join(found("Casey Morgan, Pine Harbor, Tallpine Labs, leafwatch", MASTER)).lower()
    assert said and not any(w in said for w in ("casey", "morgan", "pine", "leafwatch"))
