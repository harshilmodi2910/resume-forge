"""Write in an AI chat: the block, the answer format, and the checks (docs/ui_plan_v2.md, section 10).
Made-up sample, and no AI: every call after the posting is read fails the test."""
from __future__ import annotations

import copy
import json
import re

import pytest

from resume_forge import external, llm
from resume_forge.external import AnswerProblem, block, check, edit, maker_for, read
from resume_forge.pipeline import TailorRun
from resume_forge.privacy import PrivacyError
from resume_forge.tailor import all_bullets
from test_same_engine import loop_docx, loop_master, set_up  # noqa: F401 (fixtures)

NO_BOXES = {"why_company": "", "why_role": "", "anything": ""}
BOXES = {**NO_BOXES, "why_company": "You run a security operations center for county hospitals."}


def no_ai(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the AI was asked")
    monkeypatch.setattr(llm, "make_client", refuse)
    monkeypatch.setattr(llm.Chat, "send", refuse)


@pytest.fixture
def run(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    from resume_forge.cli import load_config
    set_up(tmp_path, monkeypatch, loop_master)
    r = TailorRun(load_config("config.yaml"), loop_master)
    r.read_posting(sample_jd)
    r.approve(r.review.approved())
    no_ai(monkeypatch)
    return r


def answer_for(run, letter=()) -> dict:
    """An answer that keeps every line, with the projects your settings pick."""
    from resume_forge.tailor import choose_projects, order_projects, project_rank
    master, sel = run.for_ai()
    ranks = {p["id"]: n for n, p in enumerate(master["projects"], 1)}
    ids = [p["id"] for p in order_projects([{"id": i, "selected": True, "rank": project_rank(i, ranks, sel), "required": i in sel.required}
                                            for i in choose_projects(master, ranks, sel)])]
    known = {p["id"]: p for p in master["projects"]}
    return {"made_for": block(maker_for(run, NO_BOXES), run)[0], "summary": [],
            "experience": [{"id": e["id"], "bullets": [{"id": b["id"], "text": b["text"]} for b in e["bullets"][:sel.exp_counts[e["id"]]]]} for e in master["experience"]],
            "projects": [{"id": i, "bullets": [{"id": b["id"], "text": b["text"]} for b in known[i]["bullets"][:sel.max_project_bullets]]} for i in ids],
            "skills": [{"id": s["id"], "items": list(s["items"])} for s in master["skills"]], "cover_letter": list(letter)}


def taken(run, answer, **change) -> dict:
    return read(json.dumps({**answer, **change}), answer["made_for"], True)


def job_of(found):
    return next(g for g in found.resume if any(r.key.startswith("experience.0.") for r in g.rows))


def row(found, label):
    return next(r for g in [*found.resume, *([found.letter] if found.letter else [])] for r in g.rows if r.label == label or r.key == label)


# ------------------------------------------------------------------ the block

def test_the_block_has_every_line_rule_and_skill_and_nothing_private(run, sample_jd):
    code, text = block(maker_for(run, BOXES), run)
    master, sel = run.for_ai()
    for _, _, b in all_bullets(master):
        assert f'"{b["id"]}"' in text and json.dumps(b["text"], ensure_ascii=False) in text
    for s in master["skills"]:
        assert all(json.dumps(i, ensure_ascii=False) in text for i in s["items"])
    assert f'"made_for": "{code}"' in text and BOXES["why_company"] in text
    for rule in ("Name a compliance framework", "bullets_to_show", "## 6.", "## 7.", "## 8.", "passionate"):
        assert rule in text, rule
    for line in run.master["header"]:
        for private in [line, *re.split(r"\s*\|\s*", line)]:
            assert private not in text
    for e in run.master["experience"]:
        assert e["company"] not in text and e["dates"] not in text and e["title"] in text
        assert not e.get("location") or e["location"] not in text
    assert "Where they differ from the answer format above, the answer format counts" in text
    assert "can't be used, everything" not in text and "left out of the resume can't be used." in text
    schools = [line.split("\t") for line in run.master["education"] if "\t" in line]
    cities = [right for _, right in schools if not re.search(r"\d", right)]
    assert cities and not any(c in text or c.split(",")[0] in text for c in cities) and all(left in text for left, _ in schools)
    assert "[job 1]" in text and '"current": "yes"' in text
    assert not any(line.strip() in text for line in sample_jd.splitlines() if len(line.split()) > 8)
    data = json.loads(text.rsplit("```json\n", 1)[1].rsplit("```", 1)[0])
    assert [e["bullets_to_show"] for e in data["experience"]] == [sel.exp_counts[e["id"]] for e in master["experience"]]
    assert data["letter"]["suggested_matches"] and "need_1" in {x["id"] for x in data["posting"]}


@pytest.mark.parametrize("employers,numbers", [("AAB", [1, 1, 2]), ("ABA", [1, 2, 1]), ("ABC", [1, 2, 3])])
def test_jobs_at_one_employer_share_a_placeholder_in_the_block(run, employers, numbers):
    first, second = run.master["experience"]
    third = {**copy.deepcopy(second), "id": "exp3", "title": "Help Desk Assistant", "dates": "Jan 2019 - May 2020",
             "bullets": [{**b, "id": b["id"].replace("exp2", "exp3")} for b in second["bullets"]]}
    jobs = [first, second, third]
    for job, letter in zip(jobs, employers):
        job["company"] = {"A": "Northwind Data Systems, Inc.", "B": "Contoso", "C": "Fabrikam"}[letter]
    run.master["experience"] = jobs
    data = external.facts(maker_for(run, NO_BOXES), run)
    assert [j["employer"] for j in data["experience"]] == [f"[job {n}]" for n in numbers]
    said = data["letter"].get("same_employer", [])
    assert len(said) == (len(set(numbers)) < 3)
    for x in said:                                  # the line names the placeholder of the very jobs it lists
        titles = {j["title"] for j in data["experience"] if j["employer"] in x["text"]}
        assert len(titles) == 2 and all(t in x["text"] for t in titles)


def test_only_approved_skills_are_in_the_block(run):
    approved = run.review.approved()
    free = next(r for r in run.review.rows if r.include and not r.locked)
    approved[free.sid] = [i for i in approved[free.sid] if i != free.item]
    run.approve(approved)
    data = external.facts(maker_for(run, NO_BOXES), run)
    assert free.item not in next((s["items"] for s in data["skills"] if s["id"] == free.sid), [])


def test_a_private_detail_stops_the_copy(run):
    with pytest.raises(PrivacyError, match="Nothing was copied"):
        block(maker_for(run, {**NO_BOXES, "why_role": "Write to me at someone@example.com."}), run)
    run.master["experience"][0]["bullets"][0]["text"] += f" For {run.master['experience'][0]['company']}."
    with pytest.raises(PrivacyError, match="Nothing was copied"):
        block(maker_for(run, NO_BOXES), run)


def test_the_code_changes_with_the_facts_and_not_with_the_day(run, monkeypatch):
    one = block(maker_for(run, NO_BOXES), run)[0]
    assert block(maker_for(run, NO_BOXES), run)[0] == one
    assert block(maker_for(run, BOXES), run)[0] != one
    monkeypatch.setattr(external.Maker, "opener_with_source", lambda self: ("I recently finished school", "degree_1"))
    assert block(maker_for(run, NO_BOXES), run)[0] == one
    run.master["experience"][0]["bullets"][0]["text"] = "Watched 12 servers in Splunk and wrote a ticket for each alert that needed a second look."
    assert block(maker_for(run, NO_BOXES), run)[0] != one


# ------------------------------------------------------------------ the same checks as an AI answer

def with_faults(run) -> dict:
    a = answer_for(run)
    first = a["experience"][0]["bullets"]
    first[0]["text"] = first[0]["text"].rstrip(".") + " with Kubernetes across 900 sites."
    first[1]["text"] = "Leveraged " + first[1]["text"]
    a["skills"][0]["items"].append("Kubernetes")
    a["projects"][0]["bullets"][0]["bold"] = ["Kubernetes"]
    return a


@pytest.mark.parametrize("faults", [False, True])
def test_a_paste_and_an_ai_answer_get_the_same_failures_and_plan(run, faults):
    from resume_forge.tailor import build_plan, evaluate, from_answer
    from resume_forge.jdmatch import BoldNames
    from resume_forge.validators import EditPolicy, TruthRules
    a = taken(run, with_faults(run) if faults else answer_for(run))
    master, sel = run.for_ai()
    data, truth = {**external.as_ai_answer(a), "summary": [s["text"] for s in run.master["summary"]]}, TruthRules.from_cfg(run.cfg)
    acc, failures = evaluate(data, master, run.job.text, "on", sel, EditPolicy.from_cfg(run.cfg), truth, BoldNames.from_master(master, run.job.requirements, truth))
    found = check(a, run=run)
    assert found.failures == failures and found.accepted["result"] == acc
    assert bool(found.resume_failed) == faults
    if not faults:
        ai = from_answer(data, master, run.job, run.cfg, "on", sel, {})
        ai.project_choice = None                    # code picks, as for an AI answer
        want = build_plan(run.master, ai, "on", run.job.text, sel, approved=run.approved)
        run.tailor_from(a)
        shown = lambda plan: [(e["id"], [b["text"] for b in e["bullets"]]) for e in plan["experience"]]          # noqa: E731
        assert shown(run.plan) == shown(want) and run.plan["skills"] == want["skills"]
        assert [p["id"] for p in run.plan["projects"] if p["selected"]] == [p["id"] for p in a["projects"]]


def test_a_resume_with_a_failed_line_is_not_built(run):
    from resume_forge.pipeline import RunError
    with pytest.raises(RunError, match="do not pass"):
        run.tailor_from(taken(run, with_faults(run)))
    assert run.plan is None


def said(found, label) -> str:
    return " ".join(row(found, label).problems)


@pytest.mark.parametrize("text,words", [
    (lambda t: t.rstrip(".") + " on 4,321 hosts.", "4,321"), (lambda t: t.rstrip(".") + " in Kubernetes.", "Kubernetes"),
    (lambda t: "Led and " + t, "verb"), (lambda t: "", "empty"), (lambda t: t.rstrip(".") + ", leveraging robust tools.", "Banned")])
def test_a_bullet_failure_stands_beside_its_line(run, text, words):
    a = answer_for(run)
    b = a["experience"][0]["bullets"][0]
    b["text"] = text(b["text"])
    found = check(taken(run, a), run=run)
    assert words.lower() in said(found, b["id"]).lower(), said(found, b["id"])
    assert found.resume_failed == 1 and row(found, b["id"]).master


def test_counts_and_project_rules_are_named(run):
    a = answer_for(run)
    a["experience"][0]["bullets"].append(a["experience"][0]["bullets"][0])
    gone = a["projects"].pop()
    found = check(taken(run, a), run=run)
    job = job_of(found)
    assert any("must show exactly" in p for p in job.problems) and any("more than once" in p for r in job.rows for p in r.problems)
    projects = next(g for g in found.resume if g.title == "Projects")
    assert any("your settings show" in p.lower() for p in projects.problems) and gone["id"] in dict(projects.add)
    a = answer_for(run)
    a["projects"][0]["id"], a["experience"][0]["bullets"][0]["id"] = "proj99", "exp1_b99"
    found = check(taken(run, a), run=run)
    assert "There is no proj99 in your master" in " ".join(p for g in found.resume for p in g.problems)
    assert "not a bullet of" in said(found, "exp1_b99").lower()


def test_a_job_may_leave_out_what_your_settings_do_not_show(run):
    run.sel.exp_counts["exp1"] -= 1
    a = answer_for(run)
    found = check(taken(run, a), run=run)
    assert not found.resume_failed and any("Not on this resume" in n for n in job_of(found).notes)
    left = run.master["experience"][0]["bullets"][-1]["id"]
    run.tailor_from(taken(run, a))
    assert left not in [b["id"] for b in run.plan["experience"][0]["bullets"]]
    assert not any("not returned by the AI" in n for n in run.ai.notes)


def test_your_choice_and_order_of_projects_is_the_one_on_the_page(run):
    a = answer_for(run)
    if len(a["projects"]) < 2:
        pytest.skip("the sample has one project")
    sel = run.sel
    fine = [p for p in a["projects"] if p["id"] not in sel.required]
    other = [p for p in a["projects"] if p["id"] in sel.required] + fine[::-1]
    found = check(taken(run, a, projects=other), run=run)
    assert not found.resume_failed, [g.problems for g in found.resume]
    run.tailor_from(taken(run, a, projects=other))
    assert [p["id"] for p in run.plan["projects"] if p["selected"]] == [p["id"] for p in other]


def test_a_dropped_or_added_skill_is_named(run):
    a = answer_for(run)
    line = next(s for s in a["skills"] if len(s["items"]) > 1)
    out = line["items"].pop()
    line["items"].append("Kubernetes")
    r = next(r for g in check(taken(run, a), run=run).resume for r in g.rows if r.key == f"skills.{a['skills'].index(line)}")
    assert out in " ".join(r.problems) and "Kubernetes" in " ".join(r.problems)


# ------------------------------------------------------------------ the letter

def letter_of(run) -> list[dict]:
    job = run.master["experience"][0]
    b = job["bullets"][0]
    first = b["text"][0].lower() + b["text"][1:]
    return [{"paragraph": 1, "text": f"I'm currently a {job['title']}.", "sources": ["job_now"]},
            {"paragraph": 2, "text": f"At [job 1], I {first}", "sources": [b["id"]]},
            {"paragraph": 3, "text": "Could we set up a time to talk about the role?", "sources": []},
            {"paragraph": 3, "text": "Thank you for your time.", "sources": []}]


def test_the_letter_may_use_any_line_on_the_resume_and_no_other(run):
    a = answer_for(run)
    last = run.master["experience"][-1]
    b = last["bullets"][-1]
    rows = [*letter_of(run)[:2], {"paragraph": 2, "text": f"As a {last['title']}, I {b['text'][0].lower()}{b['text'][1:]}", "sources": [b["id"]]}, *letter_of(run)[2:]]
    found = check(taken(run, a, cover_letter=rows), run=run, boxes=NO_BOXES)
    assert not row(found, "cover_letter.2").problems, row(found, "cover_letter.2").problems
    a["experience"][-1]["bullets"] = [x for x in a["experience"][-1]["bullets"] if x["id"] != b["id"]]
    found = check(taken(run, a, cover_letter=rows), run=run, boxes=NO_BOXES)
    assert "not on this resume" in said(found, "cover_letter.2")
    off = next((p for p in run.master["projects"] if p["id"] not in [x["id"] for x in a["projects"]]), None) or a["projects"].pop()
    rows[2] = {"paragraph": 2, "text": "I built a lab.", "sources": [off["bullets"][0]["id"]]}
    assert "not on this resume" in said(check(taken(run, a, cover_letter=rows), run=run, boxes=NO_BOXES), "cover_letter.2")


@pytest.mark.parametrize("text,sources,words", [
    ("At [job 1], I led the security team.", None, "ownership"), ("I hold a CISSP.", [], "source"),
    ("I am a Security Engineer at [job 1].", None, "title"), ("I will reduce your risk by 40%.", None, "promise"),
    ("Your team works with PCI DSS, and I know PCI DSS from my work.", ["need_1"], "framework")])
def test_a_letter_failure_stands_beside_its_sentence(run, text, sources, words):
    a, rows = answer_for(run), letter_of(run)
    rows[1] = {"paragraph": 2, "text": text, "sources": rows[1]["sources"] if sources is None else sources}
    found = check(taken(run, a, cover_letter=rows), run=run, boxes=NO_BOXES)
    assert words.lower() in said(found, "cover_letter.1").lower(), said(found, "cover_letter.1")
    assert not found.resume_failed and found.letter_failed and not found.draft.verified


def test_the_greeting_and_your_place_are_code(run, tmp_path):
    (tmp_path / "profile.yaml").write_text("locations: [\"Remote town, ZZ\"]\nrelocate: true\n", encoding="utf-8")
    rows = [{"paragraph": 1, "text": "Dear Hiring Manager,", "sources": []}, *letter_of(run)]
    found = check(taken(run, answer_for(run), cover_letter=rows), run=run, boxes=NO_BOXES)
    assert "code writes the greeting" in " ".join(row(found, "cover_letter.0").notes)
    assert found.draft.body.count("Dear") == 0 and found.draft.greeting.startswith("Dear")


# ------------------------------------------------------------------ reading the paste

def test_fences_and_words_around_the_answer_are_ignored(run):
    a = answer_for(run)
    text = "Here is it {as asked}:\n\n```json\n" + json.dumps(a, indent=2) + "\n```\nTell me if you want changes."
    assert read(text, a["made_for"], True) == taken(run, a)


@pytest.mark.parametrize("change,words", [
    (lambda t: "Sorry, I can't.", "no JSON"), (lambda t: t[:len(t) // 2], "cut off"), (lambda t: t.replace('"skills":', '"skills"', 1), "not valid JSON"),
    (lambda t: re.sub(r'"made_for": "\w+"', '"made_for": "00000000"', t), "another block"), (lambda t: re.sub(r'"made_for": "\w+", ', "", t), "made_for is missing"),
    (lambda t: t + " " * 200_001, "too long"), (lambda t: t.replace('"cover_letter": []', '"cover_letter": [], "x": "sk-' + "a1" * 12 + '"'), "looks like a key"),
    (lambda t: t.replace('"skills": [', '"skills": {"a": [').replace("]}], \"cover", "]}]}, \"cover"), "skills must be a list"),
    (lambda t: t.replace('"text":', '"txt":', 1), "bullet 1 has no text"), (lambda t: "[" * 100_000, "no JSON"), (lambda t: '{"made_for":' * 20_000, "")])
def test_an_answer_that_cannot_be_used_says_why(run, change, words):
    a = answer_for(run)
    with pytest.raises(AnswerProblem) as e:
        read(change(json.dumps(a)), a["made_for"], True)
    assert words in str(e.value), str(e.value)


def test_hidden_characters_are_caught(run):
    a = answer_for(run)
    a["experience"][0]["bullets"][0]["text"] = a["experience"][0]["bullets"][0]["text"].replace(" ", " \u200b", 1)
    assert "hidden characters" in said(check(taken(run, a), run=run), a["experience"][0]["bullets"][0]["id"]).lower()


# ------------------------------------------------------------------ editing

def test_edits_and_buttons_change_only_their_line(run):
    a = taken(run, with_faults(run), cover_letter=letter_of(run))
    before = copy.deepcopy(a)
    b = edit(a, {}, "master:experience.0.0", run)
    assert a == before and b["experience"][0]["bullets"][0]["text"] == run.master["experience"][0]["bullets"][0]["text"]
    b = edit(b, {"text.experience.0.1": run.master["experience"][0]["bullets"][1]["text"], "sources.cover_letter.1": "exp1_b1, why_company"}, "master:skills.0", run)
    assert b["cover_letter"][1]["sources"] == ["exp1_b1", "why_company"]
    assert not check(b, run=run, boxes=BOXES).resume_failed
    c = edit(b, {}, "remove:projects.0", run)
    d = edit(c, {}, "add:" + b["projects"][0]["id"], run)
    assert len(c["projects"]) == len(b["projects"]) - 1 and d["projects"][-1]["id"] == b["projects"][0]["id"]
    assert edit(b, {"text.experience.9.9": "x", "text.made_for": "x", "nonsense": "x"}, "remove:made_for.0", run) == b


def test_boxes_as_shown_change_nothing(run):
    a = taken(run, answer_for(run), cover_letter=letter_of(run))
    found = check(a, run=run, boxes=NO_BOXES)
    rows = [r for g in [*found.resume, found.letter] for r in g.rows if r.key]
    fields = {f"text.{r.key}": r.text for r in rows} | {f"sources.{r.key}": r.sources for r in rows if r.sources is not None}
    assert edit(a, fields, "", run) == a


# ------------------------------------------------------------------ saved and read again

def test_a_saved_reading_is_the_same(run):
    from resume_forge.history import to_json
    again = external.saved_reading(json.loads(to_json(external.reading_to_save(run.job))))
    assert again == run.job
    other = TailorRun(run.cfg, run.master)
    other.use_reading(run.jd, again)
    other.approve(run.approved)
    assert block(maker_for(other, NO_BOXES), other) == block(maker_for(run, NO_BOXES), run)
