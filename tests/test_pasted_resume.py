"""Just want file: reading the pasted resume, building and fitting it, the notes and the check. Made-up text, no AI and no Word."""
from __future__ import annotations

import copy
import json

import pytest
from docx import Document
from docx.shared import Inches

from resume_forge import fit
from resume_forge import pasted_resume as pr
from resume_forge.history import History
from test_messages import MASTER as SAMPLE
from test_messages import cfg  # noqa: F401 (fixture)
from test_pasted_letter import BODY, Converter, word  # noqa: F401 (fixture)

MASTER = copy.deepcopy(SAMPLE)
MASTER["projects"][0]["links"] = [{"text": "github.com/alex-example/lab", "url": "https://github.com/alex-example/lab"}]
RESUME = """SKILLS
Security Operations: Phishing Triage (DKIM, SPF), Incident Response
Network Security: Wireshark, DNS
EXPERIENCE
Junior Security Analyst | Example Networks | Larkspur Hollow, OR | Jun 2023 - Present
- Scanned 90 servers with **Nessus** every quarter and listed the open findings.
- Kept network diagrams current for 12 office sites.
Help Desk Assistant | Example Library | Larkspur Hollow, OR | Jan 2020 - Jul 2021
- Answered 20 help desk calls a day for library staff.
PROJECTS
Detection Home Lab | Wazuh, Sysmon | github.com/alex-example/other
- Ran 10 Atomic Red Team tests and wrote a detection rule for each.
Subnet Calculator | Python
- Wrote a subnet calculator in **Python** for class exercises."""


def plan_of(text=RESUME, master=MASTER):
    return pr.make_plan(pr.read(text), master)


def problems(text):
    with pytest.raises(pr.PasteError) as e:
        pr.read(text)
    return [(p.number, p.section, p.why) for p in e.value.problems]


# ------------------------------------------------------------------ reading

def test_the_format_is_read():
    r = pr.read(RESUME)
    assert r.summary == [] and r.skills[0] == {"label": "Security Operations", "items": ["Phishing Triage (DKIM, SPF)", "Incident Response"]}
    job = r.experience[0]
    assert (job["title"], job["company"], job["location"], job["dates"]) == ("Junior Security Analyst", "Example Networks", "Larkspur Hollow, OR", "Jun 2023 - Present")
    text = job["bullets"][0]["text"]
    assert "**" not in text and [text[a:b] for a, b in job["bullets"][0]["spans"]] == ["Nessus"]
    assert [(p["name"], p["context"], p["url"]) for p in r.projects] == [("Detection Home Lab", "Wazuh, Sysmon", "github.com/alex-example/other"), ("Subnet Calculator", "Python", "")]
    assert r.ignored == []


def test_fences_and_text_outside_the_sections_are_ignored_and_said():
    r = pr.read(f"Here is your resume:\n\n```text\n{RESUME}\n```\nLet me know if you want changes!")
    assert r == pr.read(RESUME) or (r.skills, r.experience, r.projects) == (pr.read(RESUME).skills, pr.read(RESUME).experience, pr.read(RESUME).projects)
    assert r.ignored == ["Here is your resume:", "Let me know if you want changes!"]


@pytest.mark.parametrize("head", ["## SKILLS", "**SKILLS**", "Skills:", "TECHNICAL SKILLS"])
def test_headings_may_be_marked_up(head):
    assert pr.read(RESUME.replace("SKILLS", head, 1)).skills == pr.read(RESUME).skills


def test_a_summary_and_any_order_of_sections():
    skills, rest = RESUME.split("EXPERIENCE\n")
    jobs, projects = rest.split("PROJECTS\n")
    r = pr.read(f"PROJECTS\n{projects}\n{skills}EXPERIENCE\n{jobs}SUMMARY\nAnalyst with **Nessus** practice.")
    assert r.summary[0]["text"] == "Analyst with Nessus practice." and len(r.projects) == 2 and len(r.experience) == 2


@pytest.mark.parametrize("old,new,section,why", [
    (" | Larkspur Hollow, OR | Jun 2023", " | Jun 2023", "Experience", "4 parts"),
    ("Network Security: Wireshark", "Network Security Wireshark", "Skills", "Category: item"),
    ("- Kept network", "Kept network", "Experience", "neither"),
    ("Subnet Calculator | Python\n", "Subnet Calculator | Python | my own page\n", "Projects", "link"),
    ("with **Nessus** every", "with **Nessus every", "Experience", "**"),
    ("EXPERIENCE\nJunior", "EXPERIENCE\n- A stray bullet\nJunior", "Experience", "before")])
def test_a_line_that_cannot_be_read_is_shown_and_never_guessed(old, new, section, why):
    text = RESUME.replace(old, new, 1)
    found = problems(text)
    assert len(found) == 1 and found[0][1] == section and why in found[0][2], found
    number = found[0][0]
    assert text.splitlines()[number - 1].strip() in new or new.splitlines()[-1][:12] in text.splitlines()[number - 1]


def test_every_problem_is_shown_at_once():
    assert len(problems(RESUME.replace("Network Security: ", "").replace(" | Larkspur Hollow, OR", ""))) == 3


@pytest.mark.parametrize("text", ["", "Just some words.", "SKILLS\n", RESUME + "\nSKILLS\nMore: Things", RESUME + "\nEmpty Project | Python"])
def test_nothing_or_half_of_it_is_a_problem(text):
    assert problems(text)


def test_contact_certifications_and_education_are_left_out_and_said():
    r = pr.read(f"Somebody Else\nelse@example.com\n{RESUME}\nCERTIFICATIONS\nMade Up Cert\nEDUCATION\nMade Up School")
    assert {"Somebody Else", "else@example.com", "Made Up Cert", "Made Up School"} <= set(r.ignored)


# ------------------------------------------------------------------ the plan and the file

def test_header_certifications_and_education_come_from_the_master():
    plan = plan_of(f"Somebody Else\n{RESUME}\nCERTIFICATIONS\nMade Up Cert")
    for k in ("header", "certifications", "education"):
        assert plan[k] == MASTER[k], k


def test_a_project_without_a_link_gets_the_masters_only_when_the_name_matches():
    urls = lambda text: [[x["url"] for x in p["links"]] for p in plan_of(text)["projects"]]  # noqa: E731
    assert urls(RESUME) == [["https://github.com/alex-example/other"], []]
    assert urls(RESUME.replace(" | github.com/alex-example/other", "")) == [["https://github.com/alex-example/lab"], []]
    assert urls(RESUME.replace("Detection Home Lab | Wazuh, Sysmon | github.com/alex-example/other", "Detection Lab | Wazuh")) == [[], []]


@pytest.fixture
def made(cfg, tmp_path, word):  # noqa: F811
    cfg["output_dir"] = str(tmp_path / "out")
    plan = plan_of("SUMMARY\nAnalyst.\n" + RESUME)
    return cfg, plan, pr.make_files(plan, cfg, "Example Harbor Services")


def test_the_file_has_my_order_and_my_styles(made):
    _, _, m = made
    assert [p.name for p in m.files.values()] == ["Alex_Rivera_Resume_Example_Harbor_Services.docx", "Alex_Rivera_Resume_Example_Harbor_Services.pdf"]
    doc = Document(str(m.files["docx"]))
    heads = [p.text for p in doc.paragraphs if p.style.name == "RF Section"]
    assert heads == ["Summary", "Education", *(["Certifications"] if MASTER["certifications"] else []), "Technical Skills", "Professional Experience", "Projects"]
    assert {r.font.name for p in doc.paragraphs for r in p.runs} == {"Calibri"} and "1F4E79" in doc.element.xml
    line = next(p for p in doc.paragraphs if p.text.startswith("Scanned 90"))
    assert [r.text for r in line.runs if r.bold] == ["Nessus"]
    assert m.adjustments == [] and m.pages == 1 and m.cut == 0


def test_a_long_project_line_keeps_every_word(cfg, tmp_path, word):  # noqa: F811
    cfg["output_dir"] = str(tmp_path)
    tools = ", ".join(f"Tool{n}" for n in range(40))
    m = pr.make_files(plan_of(RESUME.replace("Wazuh, Sysmon", tools)), cfg, "X")
    assert any(tools in p.text for p in Document(str(m.files["docx"])).paragraphs)


def test_an_earlier_file_is_never_overwritten(made):
    cfg, plan, first = made  # noqa: F811
    before = first.files["docx"].read_bytes()
    second = pr.make_files(plan, cfg, "Example Harbor Services")
    assert [p.stem for p in second.files.values()] == ["Alex_Rivera_Resume_Example_Harbor_Services_2"] * 2 and first.files["docx"].read_bytes() == before


# ------------------------------------------------------------------ two pages

def test_the_order_and_the_limits_of_the_steps():
    values = lambda s: (s.bullet_after, s.heading_before, s.entry_before, s.margin, s.top_bottom, s.body)  # noqa: E731
    group = {0: "spacing", 1: "spacing", 2: "spacing", 3: "sides", 4: "top", 5: "text"}
    order = [group[next(i for i in range(6) if a[i] != b[i])] for a, b in zip(map(values, pr.LOOKS), map(values, pr.LOOKS[1:]))]
    assert list(dict.fromkeys(order)) == ["spacing", "sides", "top", "text"] and order == sorted(order, key=["spacing", "sides", "top", "text"].index)
    last = pr.LOOKS[-1]
    assert (last.margin, last.top_bottom, last.body) == (0.5, 0.4, 10.0) and last.heading < pr.LOOKS[0].heading
    assert values(pr.LOOKS[0]) == values(fit.Settings())
    for a, b in zip(map(values, pr.LOOKS), map(values, pr.LOOKS[1:])):
        assert sum(x != y for x, y in zip(a, b)) == 1 and all(y <= x for x, y in zip(a, b))


@pytest.mark.parametrize("need", [0, 1, 7, len(pr.LOOKS) - 1])
def test_it_stops_as_soon_as_it_fits(cfg, tmp_path, word, monkeypatch, need):  # noqa: F811
    cfg["output_dir"] = str(tmp_path)
    built = []
    real = pr.build_docx
    monkeypatch.setattr(pr, "build_docx", lambda plan, s, *a: built.append(s) or real(plan, s, *a))
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 2 if pr.LOOKS.index(built[-1]) >= need else 3)
    m = pr.make_files(plan_of(), cfg, "X")
    assert built[-1] == pr.LOOKS[need] and m.pages == 2 and bool(m.adjustments) == bool(need)


def test_too_long_is_said_and_nothing_is_dropped(cfg, tmp_path, word, monkeypatch):  # noqa: F811
    cfg["output_dir"] = str(tmp_path)
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 3)
    monkeypatch.setattr(pr, "lines_over", lambda pdf, most: 7)
    m = pr.make_files(plan_of(), cfg, "X")
    text = "\n".join(p.text for p in Document(str(m.files["docx"])).paragraphs)
    assert (m.pages, m.cut) == (3, 7) and Document(str(m.files["docx"])).sections[0].left_margin == Inches(0.5)
    r = pr.read(RESUME)
    for e in r.experience + r.projects:
        assert all(b["text"] in text for b in e["bullets"])
    assert all(i in text for s in r.skills for i in s["items"])


# ------------------------------------------------------------------ notes

def notes(text, cfg):  # noqa: F811
    return pr.notes(pr.read(text), MASTER, cfg)


@pytest.fixture
def mine(cfg):  # noqa: F811
    cfg["experience_bullets"], cfg["projects"] = {"exp1": 5, "exp2": 4, "exp3": 3}, {"total": 6}
    return cfg


@pytest.mark.parametrize("old,new,said", [
    ("current for", "current \u2014 for", "1 em or en dash"), ("office sites.", "office sites!", "1 exclamation mark"),
    ("Kept network", "Leveraged robust network", "anned words: "), ("office sites.", "office sites " + "word " * 30, "over 30 words")])
def test_each_light_note(mine, old, new, said):
    assert said in " | ".join(notes(RESUME.replace(old, new, 1), mine)[1])
    assert said not in " | ".join(notes(RESUME, mine)[1])


def test_a_verb_used_more_than_twice(mine):
    twice = RESUME.replace("- Kept", "- Scanned")
    assert '"Scanned" starts' not in " ".join(notes(twice, mine)[1])
    assert '"Scanned" starts 3 bullets' in notes(twice.replace("- Answered", "- Scanned"), mine)[1]


def test_counts_that_differ_from_my_settings(mine):
    said = " | ".join(notes(RESUME, mine)[1])
    assert "Junior Security Analyst, Example Networks has 2 bullets, your setting is 5" in said
    assert "Help Desk Assistant, Example Library has 1 bullet, your setting is 3" in said and "2 projects, your setting is 6" in said
    mine["experience_bullets"], mine["projects"] = {"exp1": 2, "exp3": 1}, {"total": 2}
    assert "your setting" not in " | ".join(notes(RESUME, mine)[1])


@pytest.mark.parametrize("item,missing", [("Kubernetes", ["Kubernetes"]), ("SIEM (Splunk, QRadar)", ["QRadar"]), ("Kubernetes (Docker)", ["Kubernetes"]), ("wireshark", []), ("Python", []), ("Splunk", []), ("Java", ["Java"])])
def test_a_skill_that_is_not_in_the_master(mine, item, missing):
    assert notes(RESUME.replace("Wireshark, DNS", f"{item}, DNS"), mine)[0] == missing


# ------------------------------------------------------------------ check against master

def test_each_bullet_is_compared_with_its_closest_one(mine):
    text = RESUME.replace("Scanned 90 servers", "Scanned 900 servers").replace("- Answered 20 help desk calls a day for library staff.", "- Deployed Terraform modules to three cloud accounts.")
    rows = [r for r in pr.check(pr.read(text), MASTER, mine) if r["number"]]
    assert [r["status"] for r in rows] == ["look", "pass", "none", "pass", "pass"]
    assert rows[0]["source"] == MASTER["experience"][0]["bullets"][1]["text"] and any("900" in p for p in rows[0]["problems"])
    assert not any(p[:2] in ("V3", "V4", "V5") for r in rows for p in r["problems"]) and rows[2]["source"] == ""


def test_a_bullet_moved_to_another_job_is_said(mine):
    text = RESUME.replace("Answered 20 help desk calls a day for library staff.", "Tuned SQL queries behind 6 internal reports.")
    row = pr.check(pr.read(text), MASTER, mine)[2]
    assert row["status"] == "look" and "Example Software" in " ".join(row["problems"])


# ------------------------------------------------------------------ History

@pytest.fixture
def h(tmp_path):
    x = History(tmp_path / "h.db")
    yield x
    x.close()


def test_it_is_kept_with_its_text_and_can_be_made_again(h, made):
    _, _, m = made
    keep = {"company": "Example Harbor Services", "role": "Analyst", "to_name": "", "resume": RESUME, "letter": BODY}
    files = {f"resume_{k}": p for k, p in m.files.items()}
    a = h.save_made(master=MASTER, form=keep, data={"notes": ["x"]}, files=files)
    b = h.save_made(master=MASTER, form={**keep, "role": "Engineer"}, data={}, files=files, earlier=a)
    x = h.made(a)
    assert x["form"] == keep and x["data"] == {"notes": ["x"]} and x["checked"] is None and [f["kind"] for f in x["files"]] == ["resume_docx", "resume_pdf"]
    assert x["files"][0]["data"] == m.files["docx"].read_bytes() and h.made(b)["earlier_id"] == a
    h.save_check(a, [{"status": "pass"}])
    assert h.made(a)["checked"] == [{"status": "pass"}] and h.made(b)["checked"] is None
    assert [r["id"] for r in h.all_made()] == [b, a] and h.all_made(company="nobody") == [] and h.runs() == [] and h.letters() == []
    h.delete_made(a)
    assert [r["id"] for r in h.all_made()] == [b] and h.made(b)["earlier_id"] is None
    with pytest.raises(LookupError):
        h.made(a)


def test_an_older_history_file_is_upgraded_with_a_copy_first(tmp_path):
    import sqlite3

    from resume_forge.history import MIGRATIONS, SCHEMA
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + "".join(sql + ";" for v, sql in MIGRATIONS if v <= 6) + "PRAGMA user_version = 6;")
    con.close()
    x = History(path)
    assert x._version() == 10 and x.all_made() == []
    x.close()
    assert [p for p in tmp_path.iterdir() if p != path]


def test_the_mark():
    assert pr.MARK == "Content from AI chat (Just want file), not source-checked"
    json.dumps(pr.read(RESUME).ignored)
