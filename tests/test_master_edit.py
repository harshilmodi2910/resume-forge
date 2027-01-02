"""Editing the master on its page. The made-up sample resume only, in a temporary folder."""
from __future__ import annotations

import copy
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from test_master_page import DOCX, changed_docx, facts, place, versions, web, words  # noqa: F401
from test_same_engine import FakeConverter

from resume_forge import editing as ed
from resume_forge import master as m


class Fields(HTMLParser):
    """What a browser would send for the editor's form."""

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.out, self.inside, self.area = [], False, None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.inside = a.get("id") == "editor"
        elif self.inside and tag == "input" and a.get("name"):
            if a.get("type") != "checkbox":
                self.out.append((a["name"], a.get("value") or ""))
            elif "checked" in a:
                self.out.append((a["name"], a.get("value", "on")))
        elif self.inside and tag == "textarea":
            self.area = [a["name"], ""]

    def handle_data(self, data):
        if self.area:
            self.area[1] += data

    def handle_endtag(self, tag):
        if tag == "textarea" and self.area:
            self.out.append((self.area[0], self.area[1].removeprefix("\n").replace("\n", "\r\n")))
            self.area = None
        elif tag == "form":
            self.inside = False


def fields(page):
    return Fields(page.text).out


def put(pairs, name, value):
    assert name in [k for k, _ in pairs], name
    return [(k, value if k == name else v) for k, v in pairs]


def send(web, pairs, do):
    from urllib.parse import urlencode
    return web.post("/master/edit", content=urlencode([*pairs, ("do", do)]), headers={"content-type": "application/x-www-form-urlencoded"})


def saved():
    return json.loads(Path("master.json").read_text(encoding="utf-8"))


def save(web, review, note=""):
    return web.post(re.search(r'action="(/master/edit/[\w-]+/save)"', review.text).group(1), data={"note": note})


def rich(sample_master):
    """Every part filled, with text that is easy to lose."""
    x = copy.deepcopy(sample_master)
    x["header"][1] = "  Two  spaces,  \u201cquotes\u201d & <b> | a@example.com "
    x["header_links"] = [{"text": "Site & more", "url": "https://example.com/?a=1&b=2"}]
    x["summary"] = [{"id": "sum1", "text": "First line."}, {"id": "sum2", "text": "Second \u2013 line."}]
    x["skills"][0]["items"] = ["AWS (EC2, S3)", "C++", "AT&T", "one, with a comma", "ends."]
    x["skills"].append({"id": "sk9", "label": "", "items": ["No label"]})
    x["experience"][0]["location"] = ""
    x["experience"][0]["bullets"][0]["text"] = "Kept  \u201cas it is\u201d,   with  odd spaces "
    x["projects"][0].update(inline=True, kind="my own kind", links=[{"text": "a", "url": "https://example.com/a"}, {"text": "b", "url": ""}])
    x["education"] = ["School\tDC", "Degree  \tMay 2026\tHonors", "Plain line"]
    x["layout"]["education_bold"] = [True, False, True]
    x["other_sections"] = [{"heading": "AWARDS & more", "lines": [" One", "Two  "]}, {"heading": "Empty", "lines": []}]
    x["something_new"] = {"kept": True}
    return x


# ------------------------------------------------------------------ the engine

def test_open_and_close_without_a_change_gives_the_same_master(sample_master):
    for master in (sample_master, rich(sample_master)):
        before = copy.deepcopy(master)
        form = ed.parse(ed.pairs(ed.open_form(master)))
        assert ed.close_form(form, master) == (master, {}) and master == before


def test_fixed_sections_are_kept_letter_for_letter(sample_master):
    form = ed.open_form(sample_master)
    odd = "  utilized!  \u201cX\u201d \u2013 caf\u00e9,  "
    form["header"][1]["text"] = form["certifications"][0]["text"] = odd
    form["education"][0].update(text=odd, right=odd)
    for k in ("title", "company", "location", "dates"):
        form["experience"][0][k] = odd
    form["other"].append({"key": "9", "heading": odd, "lines": f"{odd}\n{odd}"})
    new, errors = ed.close_form(form, sample_master)
    job = new["experience"][0]
    assert not errors and new["header"][1] == new["certifications"][0] == odd and new["education"][0] == f"{odd}\t{odd}"
    assert {job[k] for k in ("title", "company", "location", "dates")} == {odd}
    assert new["other_sections"][-1] == {"heading": odd, "lines": [odd, odd]}


def test_a_typed_bullet_is_one_clean_line_and_others_stay(sample_master):
    form = ed.open_form(sample_master)
    form["experience"][0]["bullets"][1]["text"] = " Wrote \u201cfour\u201d\nrunbooks  for the team. "
    new, _ = ed.close_form(form, sample_master)
    b = new["experience"][0]["bullets"]
    assert b[1] == {"id": "exp1_b2", "text": 'Wrote "four" runbooks for the team.'} and b[0] == sample_master["experience"][0]["bullets"][0]
    assert new["edited_by_hand"] is True and sample_master["edited_by_hand"] is False


def test_ids_survive_moves_and_are_never_used_twice(sample_master):
    form = ed.open_form(sample_master)
    ed.apply(form, "down:experience.exp1", set())
    ed.apply(form, "up:experience.exp2.bullets.exp2_b3", set())
    ed.apply(form, "remove:experience.exp1.bullets.exp1_b5", set())
    assert ed.apply(form, "add:experience.exp1.bullets", ed.used_ids(sample_master)) == "experience.exp1.bullets.exp1_b6"
    assert ed.apply(form, "add:experience", {"exp7"}) == "experience.exp8"
    assert ed.apply(form, "add:projects", set()) == "projects.proj4"
    form["experience"][0].update(title="New Role", company="New Firm", dates="2026 - Present")
    form["experience"][2]["bullets"][-1]["text"] = "A new one"
    new, errors = ed.close_form(form, sample_master)
    assert not errors and [j["id"] for j in new["experience"]] == ["exp8", "exp2", "exp1"]
    assert [b["id"] for b in new["experience"][1]["bullets"]][:3] == ["exp2_b1", "exp2_b3", "exp2_b2"]
    assert [b["id"] for b in new["experience"][2]["bullets"]] == ["exp1_b1", "exp1_b2", "exp1_b3", "exp1_b4", "exp1_b6"]
    assert len(new["projects"]) == 3                        # the empty new project is left out


@pytest.mark.parametrize("do", ["up:experience.exp9", "add:nothing", "remove:header", "jump:experience.exp1", "up", "", "add:experience.exp1", "remove:experience.exp1.title"])
def test_an_unknown_step_is_refused(sample_master, do):
    form = ed.open_form(sample_master)
    before = copy.deepcopy(form)
    with pytest.raises(LookupError):
        ed.apply(form, do, set())
    assert form == before


def test_moving_past_the_end_changes_nothing(sample_master):
    form = ed.open_form(sample_master)
    before = copy.deepcopy(form)
    ed.apply(form, "up:experience.exp1", set())
    ed.apply(form, "down:header.3", set())
    assert form == before


def test_what_a_resume_needs_is_named_at_its_box(sample_master):
    form = ed.open_form(sample_master)
    form["experience"][0].update(title=" ", dates="")
    form["projects"][0]["name"] = ""
    form["skills"][0]["items"] = ""
    form["header"] = [{"key": "1", "text": " "}]
    _, errors = ed.close_form(form, sample_master)
    assert set(errors) == {"header.1.text", "experience.exp1.title", "experience.exp1.dates", "projects.proj1.name", "skills.sk1.items"}


def test_new_skills_make_the_tools_index_again(sample_master):
    form = ed.open_form(sample_master)
    form["skills"][0]["items"] += ", OpenCTI (feeds, STIX)"
    new, _ = ed.close_form(form, sample_master)
    assert new["skills"][0]["items"] == [*sample_master["skills"][0]["items"], "OpenCTI (feeds, STIX)"]
    assert any("OpenCTI" in t for t in new["tools"])


def test_notes_stand_at_the_line_they_are_about(sample_master):
    form = ed.open_form(sample_master)
    for b in form["experience"][0]["bullets"][:3]:
        b["text"] = "Utilized it."
    form["experience"][0]["dates"] = "a while ago"
    form["links"].append({"key": "1", "text": "x", "url": "example.com"})
    new, _ = ed.close_form(form, sample_master)
    notes = ed.notes(form, new, {"experience_bullets": {"exp2": 9}, "projects": {"required": ["Not There"]}})
    assert any("words" in x for x in notes["experience.exp1.bullets.exp1_b1"])
    assert all(any("4 times" in x for x in notes[f"experience.exp1.bullets.exp1_b{n}"]) for n in (1, 2, 3))
    assert notes["experience.exp1.dates"] and notes["links.1.url"] and "9" in notes["experience.exp2"][0]
    assert any("Not There" in x for x in notes[""])


def test_a_rewritten_bullet_is_a_change_not_a_removal(sample_master):
    form = ed.open_form(sample_master)
    form["experience"][0]["bullets"][0]["text"] = "Completely other words here"
    ed.apply(form, "remove:experience.exp2.bullets.exp2_b1", set())
    ed.apply(form, "add:projects.proj1.bullets", set())
    form["projects"][0]["bullets"][-1]["text"] = "Another line"
    form["certifications"][0]["text"] += "!"
    new, _ = ed.close_form(form, sample_master)
    changed = m.changes(sample_master, new, by_id=True)
    assert m.counts(changed) == {"Added": 1, "Changed": 1, "Removed": 1, "Moved": 0, "other": 1}


def test_a_bullet_that_is_edited_and_moved_says_both(sample_master):
    form = ed.open_form(sample_master)
    ed.apply(form, "down:experience.exp1.bullets.exp1_b1", set())
    ed.apply(form, "down:experience.exp1.bullets.exp1_b1", set())
    form["experience"][0]["bullets"][2]["text"] += " Again."
    new, _ = ed.close_form(form, sample_master)
    (_, rows), = m.changes(sample_master, new, by_id=True)
    assert [(r["kind"], r["what"]) for r in rows] == [("Changed", "Also moved")]
    assert m.counts([("", rows)]) == {"Added": 0, "Changed": 1, "Removed": 0, "Moved": 1, "other": 0}


def test_a_bold_line_that_changes_is_a_difference(sample_master):
    form = ed.open_form(sample_master)
    form["education"][0]["bold"] = "" if form["education"][0]["bold"] else "on"
    new, _ = ed.close_form(form, sample_master)
    assert new != sample_master and m.changes(sample_master, new)


# ------------------------------------------------------------------ the pages, without the script

def test_the_page_sends_back_what_it_was_given(web, place, sample_master):  # noqa: F811
    for master in (saved(), {**rich(sample_master)}):
        master = {**master, "tools": m.current("master.json")[0]["tools"]}
        Path("master.json").write_text(json.dumps(master), encoding="utf-8")
        page = web.get("/master/edit")
        base = m.current("master.json")[0]
        assert ed.close_form(ed.parse(fields(page)), base) == (base, {})


def test_saving_without_changes_changes_nothing(web, place):  # noqa: F811
    before = Path("master.json").read_bytes()
    review = send(web, fields(web.get("/master/edit")), "review")
    assert "Nothing was changed" in words(review.text) and "/save" not in review.text
    assert Path("master.json").read_bytes() == before and not Path("history/history.db").exists()


def test_edit_review_note_and_save(web, place):  # noqa: F811
    was = saved()
    pairs = put(fields(web.get("/master/edit")), "experience.exp1.bullets.exp1_b1.text", "Tuned 12 Wazuh rules in the lab and wrote a short guide so that the team could repeat the work.")
    page = send(web, pairs, "remove:experience.exp2.bullets.exp2_b4")
    page = send(web, fields(page), "add:projects.proj1.bullets")
    pairs = put(fields(page), "projects.proj1.bullets.proj1_b3.text", "Added a Wazuh agent to 4 lab machines and checked that each one sends its events every day.")
    review = send(web, pairs, "review")
    text = words(review.text)
    assert "1 bullet added" in text and "1 bullet edited" in text and "1 bullet removed" in text and "Wazuh rules" in text
    assert saved() == was
    done = save(web, review, "added WAZUH lab bullet <b>")
    assert "Saved as the current version" in words(done.text) and "dded WAZUH lab bullet &lt;b&gt;" in done.text
    now = saved()
    assert now["projects"][0]["bullets"][-1]["id"] == "proj1_b3" and len(now["experience"][1]["bullets"]) == len(was["experience"][1]["bullets"]) - 1
    assert now["edited_by_hand"] is True and [v["note"] for v in versions()] == ["", "added WAZUH lab bullet <b>"]
    assert {**facts(was), "projects": 0, "experience": 0} == {**facts(now), "projects": 0, "experience": 0}


def test_an_id_of_an_older_version_is_not_given_again(web, place):  # noqa: F811
    page = send(web, fields(web.get("/master/edit")), "remove:experience.exp1.bullets.exp1_b5")
    save(web, send(web, fields(page), "review"))
    page = send(web, fields(web.get("/master/edit")), "add:experience.exp1.bullets")
    assert "experience.exp1.bullets.exp1_b6.text" in page.text and "experience.exp1.bullets.exp1_b5.text" not in page.text


def test_back_from_the_save_step_keeps_the_edits(web, place):  # noqa: F811
    review = send(web, put(fields(web.get("/master/edit")), "header.1.text", "Jordan  Q. Avery"), "review")
    back = web.get(re.search(r'href="(/master/edit/[\w-]+)"', review.text).group(1))
    assert ("header.1.text", "Jordan  Q. Avery") in fields(back) and 'data-dirty="yes"' in back.text


def test_a_master_changed_in_another_tab_is_not_overwritten(web, place):  # noqa: F811
    review = send(web, put(fields(web.get("/master/edit")), "header.1.text", "My Edit"), "review")
    other = saved()
    other["certifications"] = ["Another Tab"]
    Path("master.json").write_text(json.dumps(other), encoding="utf-8")
    refused = save(web, review, "my note")
    assert refused.status_code == 409 and "changed after" in words(refused.text) and saved() == other
    assert "My Edit" in words(refused.text) and "Another Tab" in words(refused.text) and 'value="my note"' in refused.text
    assert save(web, refused).status_code == 200 and saved()["header"][0] == "My Edit"


def test_a_missing_title_is_marked_and_the_text_stays(web, place):  # noqa: F811
    page = send(web, put(put(fields(web.get("/master/edit")), "experience.exp1.title", ""), "header.1.text", "My Edit"), "review")
    assert page.status_code == 400 and 'aria-invalid="true"' in page.text and ("header.1.text", "My Edit") in fields(page)


def test_notes_come_as_you_type_and_never_block(web, place):  # noqa: F811
    from urllib.parse import urlencode
    pairs = put(fields(web.get("/master/edit")), "experience.exp1.bullets.exp1_b1.text", "Utilized it!")
    r = web.post("/master/edit/notes", content=urlencode(pairs), headers={"content-type": "application/x-www-form-urlencoded"}).json()
    assert any("Banned" in x for x in r["notes"]["experience.exp1.bullets.exp1_b1"])
    assert "Banned words: utilized" in words(send(web, pairs, "check").text)
    assert save(web, send(web, pairs, "review")).status_code == 200 and saved()["experience"][0]["bullets"][0]["text"] == "Utilized it!"


def test_typed_text_is_never_markup_and_a_large_form_fits(web, place):  # noqa: F811
    pairs = put(fields(web.get("/master/edit")), "header.1.text", '"><script>alert(1)</script></textarea>')
    pairs += [(f"certifications.{n}.text", f"Cert {n}") for n in range(100, 1300)]
    page = send(web, pairs, "check")
    assert page.status_code == 200 and "<script>alert" not in page.text and ("certifications.1299.text", "Cert 1299") in fields(page)


def test_editing_needs_a_master_and_our_own_page(web, place):  # noqa: F811
    assert web.post("/master/edit", data={"do": "check"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert web.get("/master/edit/nothing").status_code == web.get("/master/edit/nothing/review").status_code == 404
    Path("master.json").unlink()
    assert web.get("/master/edit").url.path == "/master"


# ------------------------------------------------------------------ preview

def wait(web, page):  # noqa: F811
    import time
    for _ in range(100):
        if web.get(f"{page.url.path}/status").json()["state"] != "working":
            return web.get(page.url.path)
        time.sleep(0.05)
    raise AssertionError("the preview did not end")


def test_the_preview_shows_unsaved_edits_and_saves_nothing(web, place, monkeypatch):  # noqa: F811
    import io

    from docx import Document
    from resume_forge import fit
    seen = []

    class Watched(FakeConverter):
        def convert(self, docx, pdf):
            seen.append(Path(docx))
            super().convert(docx, pdf)
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: Watched())
    before = {p: p.read_bytes() for p in place.rglob("*") if p.is_file()}
    page = wait(web, send(web, put(fields(web.get("/master/edit")), "header.1.text", "Unsaved Name"), "preview"))
    assert "Your master holds everything, so it can run past 2 pages. Tailored resumes are fit to 2 pages." in page.text
    r = web.get(f"{page.url.path}/files/docx")
    assert r.headers["content-type"] == DOCX and Document(io.BytesIO(r.content)).paragraphs[0].text == "Unsaved Name"
    assert web.get(f"{page.url.path}/files/pdf").content.startswith(b"%PDF") and "not saved" in words(page.text)
    assert {p: p.read_bytes() for p in place.rglob("*") if p.is_file()} == before
    assert seen and not seen[0].exists() and place not in seen[0].parents
    assert "In progress" not in web.get("/new").text and web.get(f"{page.url.path}/files/exe").status_code == 404


def test_a_preview_that_stops_says_why_and_an_application_stays_open(web, place, monkeypatch):  # noqa: F811
    from resume_forge import fit
    from resume_forge.web import wizard
    from resume_forge.web.wizard import Job
    monkeypatch.setattr(wizard, "KEEP_JOBS", 2)

    def stuck(*a, **k):
        raise fit.PdfError("Word did not start.")
    monkeypatch.setattr(fit, "make_converter", stuck)
    job = Job({}, {}, "", {"jd": "", "company": "A", "role": "B"})
    web.app.state.wizard._jobs[job.id] = job
    for _ in range(3):
        page = wait(web, send(web, fields(web.get("/master/edit")), "preview"))
    assert "Word did not start." in page.text and web.app.state.wizard.unfinished() is job
    bad = send(web, put(fields(web.get("/master/edit")), "header.1.text", ""), "preview")
    assert bad.status_code in (200, 400)
