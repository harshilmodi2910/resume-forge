"""The Settings forms: comments survive, a bad value changes nothing, and a key never appears in a
page or a file. All settings here are the committed examples or made up. No provider is called."""
from __future__ import annotations

import html
import json
import os
import random
import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from resume_forge.cli import load_config
from resume_forge.scoring.profile import load_profile
from resume_forge.web import desktop
from resume_forge.web.app import create_app
from resume_forge.yamlfile import REMOVE, EditError, set_values

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT / "config.example.yaml").read_text(encoding="utf-8")
PROFILE = (ROOT / "profile.example.yaml").read_text(encoding="utf-8")
FORMS = ("providers", "resume", "words", "profile")
# Made up, in the shapes real keys have. Put together here so no file holds one.
KEYS = ["sk-" + "or-v1-" + "0a1b2c3d" * 8, "gsk" + "_" + "Ab3dEf6hIj" * 5, "AI" + "za" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q",
        "0123456789abcdef" * 3]


def comments(text):
    return [m.group(0).rstrip() for m in re.finditer(r"(?:^|(?<=\s))#.*", text, re.M)]


# ------------------------------------------------------------------ changing a value in the file

@pytest.mark.parametrize("path, value", [
    (("projects", "total"), 5),
    (("projects", "required"), ["Home Lab Project"]),
    (("projects", "required"), []),
    (("projects", "min_total"), 4),                                   # not in the file yet
    (("projects", "rank_last"), ["Practice Labs", "Notes: part 1, draft", "yes", "007"]),
    (("experience_bullets", "exp2"), 5),
    (("experience_bullets", "exp3"), REMOVE),
    (("word_timeout_seconds",), 90.5),
    (("truth", "aliases"), [["Active Directory", "AD", "ADDS"], ["AWS", "Amazon Web Services"], ["New, Tool", "NT"]]),
    (("truth", "english_lookalikes"), ["Rust", "Swift", "Excel", "Spring", "Chef"]),
    (("jd_match", "implies"), {"Linux": ["Debian", "RHEL"]}),
    (("jd_match", "categories", "query languages"), REMOVE),
    (("jd_match", "categories"), {}),
    (("project_labels",), {}),
    (("project_display_names", "Team Policy Project: A Long Subtitle"), "Policy # 1"),
    (("llm", "roles", "critic"), ["gemini"]),
    (("llm", "roles", "improve"), ["groq", "gemini"]),
    (("llm", "providers", "groq", "model"), "example/other:free"),
    (("llm", "providers", "mine"), {"base_url": "http://localhost:1234/v1", "model": "a", "api_key_env": "B"}),
    (("llm", "providers", "nemotron"), REMOVE),
    (("llm", "step_timeout_seconds", "critic"), 60),
    (("a new one",), {"x": {"y": [1]}}),
])
def test_only_the_value_changes_and_every_comment_stays(path, value):
    new = set_values(EXAMPLE, {path: value})
    want = at = yaml.safe_load(EXAMPLE)
    for k in path[:-1]:
        at = at[k]
    if value is REMOVE:
        del at[path[-1]]
    else:
        at[path[-1]] = value
    assert yaml.safe_load(new) == want
    gone = set(comments(EXAMPLE)) - set(comments(new))
    assert not gone
    old_lines, new_lines = EXAMPLE.splitlines(), new.splitlines()
    assert sum(x not in new_lines for x in old_lines) <= 12


def test_removing_result_words_keeps_the_comments_between_them():
    words = [w for w in yaml.safe_load(EXAMPLE)["truth"]["outcome_words"] if w not in ("ensuring", "allowing", "providing", "preventing", "cut")]
    new = set_values(EXAMPLE, {("truth", "outcome_words"): words + ["halved"]})
    assert yaml.safe_load(new)["truth"]["outcome_words"] == words + ["halved"]
    assert comments(new) == comments(EXAMPLE)


def test_blank_answers_empty_files_and_no_change():
    new = set_values(PROFILE, {("needs_sponsorship",): False, ("clearance",): "none", ("work_setup",): ["any"], ("experience_share",): {"exp3": 1.0}})
    assert comments(new) == comments(PROFILE)
    data = yaml.safe_load(new)
    assert (data["needs_sponsorship"], data["clearance"], data["work_setup"], data["experience_share"]) == (False, "none", ["any"], {"exp3": 1.0})
    again = set_values(new, {("needs_sponsorship",): None})
    assert yaml.safe_load(again)["needs_sponsorship"] is None
    assert set_values(EXAMPLE, {}) == EXAMPLE == set_values(EXAMPLE, {("projects", "total"): 6})
    assert yaml.safe_load(set_values("", {("a", "b"): [1]})) == {"a": {"b": [1]}}
    assert set_values("# only a note\n", {("a",): 1}).startswith("# only a note\n")


@pytest.mark.parametrize("text", [
    "a:\n- x   # one\n- y\nb: 1\n", "a: [x, y] # end", "a:\n  - x\n  - 'y'\n\n# about b\nb:\n  c: 1",
    "a:\n  - [p, q]\n  - x\n# about b\nb: {c: 1}\n"])
def test_any_list_can_become_any_other_list(text):
    pick = random.Random(7)
    for _ in range(60):
        want = pick.sample(["x", "y", "z", "on", "a, b", "c: d", "# e", "-", "'", "1", "", "é"], pick.randint(0, 6))
        new = set_values(text, {("a",): want})
        data = yaml.safe_load(new)
        assert data["a"] == want and {k: v for k, v in data.items() if k != "a"} == \
            {k: v for k, v in yaml.safe_load(text).items() if k != "a"}
        kept = [c for c in comments(text) if c != "# one"]            # a note on a removed line goes with it
        assert all(c in new for c in kept)


ODD = ["C++", "AT&T", "C#", "R&D, Tools", "& more", "*star", '"quoted"', "it's", "a: b", "# note", "- dash", "yes", "On", "007", "1e3", "12:30",
       "~", "null", "100%", "@home", "`x`", "{a}", "[b]", "Café", "x \\ y", "!tag", "?", "| pipe", "> more", "2026-01-01"]


@pytest.mark.parametrize("path", [("truth", "outcome_words"), ("truth", "english_lookalikes"), ("projects", "required")])
def test_quotes_ampersands_and_plus_signs_are_kept(path):
    old = yaml.safe_load(EXAMPLE)[path[0]][path[1]]
    new = set_values(EXAMPLE, {path: old + ODD})
    assert yaml.safe_load(new)[path[0]][path[1]] == old + ODD and comments(EXAMPLE) == [c for c in comments(new) if c in comments(EXAMPLE)]
    assert set_values(new, {("projects", "total"): 5}) == new.replace("total: 6", "total: 5")       # they stay as written after that
    back = set_values(new, {path: old})
    assert yaml.safe_load(back) == yaml.safe_load(EXAMPLE) and comments(back) == comments(EXAMPLE)


def test_aliases_with_odd_names():
    old = yaml.safe_load(EXAMPLE)["truth"]["aliases"]
    groups = [["C++", "CPP"], *old, ["AT&T", "American Telephone, Inc."], ['The "Big" Tool', "yes"]]
    new = set_values(EXAMPLE, {("truth", "aliases"): groups})
    assert yaml.safe_load(new)["truth"]["aliases"] == groups and comments(new) == comments(EXAMPLE)


def next_line(text, comment):
    lines = text.splitlines()
    return next(x for x in lines[lines.index(next(x for x in lines if x.strip() == comment)) + 1:] if x.strip() and not x.strip().startswith("#"))


@pytest.mark.parametrize("change", ["add", "remove last", "remove all but one"])
def test_a_comment_stays_above_what_it_is_about(change):
    words = yaml.safe_load(EXAMPLE)["truth"]["outcome_words"]
    want = {"add": words + ["halved"], "remove last": words[:-1], "remove all but one": words[:1]}[change]
    new = set_values(EXAMPLE, {("truth", "outcome_words"): want, ("truth", "aliases"): [["AWS", "Amazon"]], ("experience_bullets", "exp4"): 2})
    assert next_line(new, "# the master's. Acronyms (no lowercase letters) only match with exact capitals.") == "  aliases:"
    assert next_line(new, "# exact capitals, so \"go live\" is never the Go language.").startswith("  english_lookalikes:")
    assert "  exp3: 3\n  exp4: 2\n\nprojects:" in new


@pytest.mark.parametrize("text", ["a: [\n  x, y,\n  # note\n  z,\n]\nb: 2\n", "b:   2\na:   [x,y]\n", "a: {x: 1,\n  y: 2}\nb: 2\n"])
def test_nothing_is_saved_when_another_line_would_change(text):
    """The package would write these lines in another way, or lose the note."""
    with pytest.raises(EditError, match="line"):
        set_values(text, {("b",): 3})


def test_the_check_itself_sees_a_lost_or_moved_comment(monkeypatch):
    from resume_forge import yamlfile
    real = yamlfile._dump
    above = "    # ... and other result words\n"
    for was, now in ((above, ""), ("- maximizes", "- maximised"), ("temperature: 0 ", "temperature: 0.0 "),
                     (above + "    - decreased\n    - led to\n", "    - decreased\n    - led to\n" + above.replace("    #", "  #"))):
        assert was in EXAMPLE
        done = []

        def bad(data, *a):                       # right the first time, wrong when it is saved
            out = real(data, *a)
            done.append(1)
            return out if len(done) == 1 else out.replace(was, now, 1)
        monkeypatch.setattr(yamlfile, "_dump", bad)
        with pytest.raises(EditError):
            set_values(EXAMPLE, {("projects", "total"): 5})
        monkeypatch.setattr(yamlfile, "_dump", real)


def test_a_file_that_cannot_be_changed_safely_is_refused():
    with pytest.raises(EditError):
        set_values("a: &x [1, 2]\nb: *x\n", {("b",): [1]})            # one list under two names


# ------------------------------------------------------------------ the pages

def master_of(*_):
    return {"header": ["Sam Sample"], "summary": [], "education": [], "certifications": [],
            "experience": [{"id": f"exp{n}", "title": f"Example Role {n}", "company": f"Example Firm {n}", "bullets": [
                {"id": f"exp{n}_b{i}", "text": "Did a thing."} for i in range(5)]} for n in (1, 2, 3)],
            "projects": [{"id": "p1", "name": "Home Lab Project", "bullets": []}], "skills": [{"id": "s1", "label": "Security Operations", "items": []}]}


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(desktop, "folder", lambda: tmp_path / "Desktop")
    (tmp_path / "config.yaml").write_bytes(("\ufeff" + EXAMPLE).replace("\n", "\r\n").encode("utf-8"))
    (tmp_path / "profile.yaml").write_text(PROFILE, encoding="utf-8")
    (tmp_path / "master.json").write_text(json.dumps(master_of()), encoding="utf-8")
    return TestClient(create_app(load_config("config.yaml"), config="config.yaml"), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"})


def fields(page: str) -> dict:
    """What a browser would send for the form on the page, untouched."""
    form = re.search(r'<form[^>]*class="settings".*?</form>', page, re.S).group(0)
    out = {}
    for tag in re.findall(r"<input[^>]*>", form):
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if a.get("type") == "checkbox" and not re.search(r"\schecked\b", tag):
            continue
        if "name" in a:
            out.setdefault(html.unescape(a["name"]), []).append(html.unescape(a.get("value", "")))
    for name, text in re.findall(r'<textarea[^>]*name="([^"]*)"[^>]*>\n?(.*?)</textarea>', form, re.S):
        out[html.unescape(name)] = html.unescape(text).replace("\r\n", "\n").replace("\n", "\r\n")
    for name, options in re.findall(r'<select[^>]*name="([^"]*)"[^>]*>(.*?)</select>', form, re.S):
        picked = re.search(r'<option value="([^"]*)"[^>]*\sselected', options) or re.search(r'<option value="([^"]*)"', options)
        out[html.unescape(name)] = html.unescape(picked.group(1))
    return out


def words(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def files(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def send(web, form, **changes):
    data = {**fields(web.get(f"/settings/{form}").text), **changes}
    return web.post(f"/settings/{form}", data={k: v for k, v in data.items() if v is not None})


def test_settings_links_to_every_form_and_lists_the_rest_as_read_only(web):
    page = web.get("/settings").text
    for form in FORMS:
        assert f'href="/settings/{form}"' in page and web.get(f"/settings/{form}").status_code == 200
    text = words(page)
    for name in ("pdf_engine", "max_pages", "edit_policy", "scoring", "temperature", "improve"):
        assert name in text
    assert web.get("/settings/other").status_code == 404


@pytest.mark.parametrize("form", FORMS)
def test_saving_without_a_change_leaves_the_file_alone(web, tmp_path, form):
    before = files(tmp_path)
    page = send(web, form)
    assert page.status_code == 200 and "Nothing was changed" in page.text
    assert files(tmp_path) == before


def test_a_save_keeps_the_old_file_and_is_used_at_once(web, tmp_path):
    old = (tmp_path / "config.yaml").read_bytes()
    page = send(web, "resume", **{"projects.total": "5", "projects.preferred": "Home Lab Project\r\nTeam Policy Project",
                                  "experience_bullets.exp2": "", "word_timeout_seconds": "90"})
    assert "Saved" in page.text and page.status_code == 200
    kept = list(tmp_path.glob("config.2*.yaml"))
    assert len(kept) == 1 and kept[0].read_bytes() == old and kept[0].name in page.text
    new = (tmp_path / "config.yaml").read_bytes()
    assert new.startswith(b"\xef\xbb\xbf") and b"\n" not in new.replace(b"\r\n", b"")
    cfg = load_config("config.yaml")
    assert cfg["projects"]["total"] == 5 and cfg["projects"]["preferred"] == ["Home Lab Project", "Team Policy Project"]
    assert cfg["experience_bullets"] == {"exp1": 5, "exp3": 3} and cfg["word_timeout_seconds"] == 90
    assert fields(web.get("/settings/resume").text)["projects.total"] == ["5"]
    assert comments(new.decode("utf-8-sig").replace("\r\n", "\n")) == comments(EXAMPLE)
    send(web, "resume", **{"projects.total": "6"})
    assert len(list(tmp_path.glob("config.2*.yaml"))) == 2          # also within the same second
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("form, name, value, says", [
    ("resume", "projects.total", "six", "whole number"), ("resume", "projects.total", "0", "from 1"),
    ("resume", "projects.total", "", "whole number"), ("resume", "skills.min_items_kept_ratio", "1.5", "from 0 to 1"),
    ("resume", "skills.min_items_kept_ratio", "nan", "number"), ("resume", "word_timeout_seconds", "-3", "from 1"),
    ("resume", "projects.total", "1", "required projects"), ("resume", "projects.min_total", "9", "most projects"),
    ("resume", "project_labels", "a line without a sign", "="),
    ("words", "truth.outcome_words", "", "can't be empty"), ("words", "truth.aliases", "Alone", "two names"),
    ("words", "jd_match.categories", "scripting languages", "="),
    ("providers", "role.tailoring.0", "nobody", "nobody"), ("providers", "role.tailoring.1", "gemini", "twice"),
    ("providers", "provider.gemini.model", "", "model"), ("providers", "provider.gemini.base_url", "ftp://example.com", "https"),
    ("providers", "provider.gemini.base_url", "http://api.example.com/v1", "https"),
    ("providers", "remove.gemini", "yes", "gemini"), ("providers", "llm.step_timeout_seconds.critic", "0", "from 1"),
    ("providers", "new.name", "mine", "address"), ("providers", "provider.gemini.api_key_env", "my key", "variable"),
    ("profile", "clearance", "very high", "not recognized"), ("profile", "experience_share.exp3", "2", "from 0 to 1"),
    ("profile", "needs_sponsorship", "maybe", "Yes or No")])
def test_a_bad_value_changes_nothing_and_keeps_what_was_typed(web, tmp_path, form, name, value, says):
    before = files(tmp_path)
    page = send(web, form, **{name: value})
    assert page.status_code == 400 and 'role="alert"' in page.text and says in words(page.text)
    assert files(tmp_path) == before
    if form not in ("providers",) and name != "needs_sponsorship":
        assert "".join(fields(page.text)[name]) == value
    assert "Saved" not in page.text


def test_several_mistakes_are_all_named_beside_their_boxes(web):
    page = send(web, "resume", **{"projects.total": "x", "skills.max_categories": "y"}).text
    assert page.count('aria-invalid="true"') == 2


@pytest.mark.parametrize("form", FORMS)
def test_a_key_is_refused_in_every_field_and_never_shown_or_stored(web, tmp_path, form):
    before = files(tmp_path)
    names = [n for n in fields(web.get(f"/settings/{form}").text) if n != "token"]
    assert len(names) > 5
    for i, name in enumerate(names):
        key = KEYS[i % len(KEYS)]
        for typed in (key, f"some words {key}"):
            page = send(web, form, **{name: typed})
            assert page.status_code == 400 and key not in page.text, name
    assert files(tmp_path) == before
    page = send(web, "providers", **{"provider.gemini.base_url": "https://api.example.com/v1?key=abc"})
    assert page.status_code == 400 and "key=abc" not in page.text


def test_a_new_address_asks_first_because_the_key_goes_there(web, tmp_path):
    before = files(tmp_path)
    typed = {"provider.groq.base_url": "https://other.example.com/v1"}
    page = send(web, "providers", **typed)
    assert page.status_code == 400 and files(tmp_path) == before
    text = words(page.text)
    assert "GROQ_API_KEY" in text and "https://other.example.com/v1" in text
    sent = fields(page.text)
    assert sent["provider.groq.base_url"] == ["https://other.example.com/v1"] and "sure" not in sent
    box = html.unescape(re.search(r'name="sure" value="([^"]*)"', page.text).group(1))
    moved = web.post("/settings/providers", data={**sent, "sure": box, "provider.groq.base_url": "https://third.example.com/v1"})
    assert moved.status_code == 400 and files(tmp_path) == before     # the tick was for another address
    assert "Saved" in web.post("/settings/providers", data={**sent, "sure": box}).text
    assert load_config("config.yaml")["providers"]["groq"]["base_url"] == "https://other.example.com/v1"


def order(step, *names):
    """All boxes of a step: these providers, and the rest empty."""
    return {f"role.{step}.{i}": names[i] if i < len(names) else "" for i in range(8)}


def test_add_use_and_remove_a_provider(web):
    new = {"new.name": "mine", "new.base_url": "http://localhost:1234/v1", "new.model": "local-model", "new.api_key_env": "MY_KEY"}
    page = send(web, "providers", **new)
    box = html.unescape(re.search(r'name="sure" value="([^"]*)"', page.text).group(1))
    assert "Saved" in web.post("/settings/providers", data={**fields(page.text), "sure": box}).text
    assert "Saved" in send(web, "providers", **{**order("critic", "mine"), **order("messages", "groq"),
                                                "llm.step_timeout_seconds.critic": "45", "provider.groq.model": "example/new"}).text
    cfg = load_config("config.yaml")
    assert cfg["roles"]["critic"] == ["mine"] and cfg["roles"]["messages"] == ["groq"]
    assert cfg["step_timeout_seconds"]["critic"] == 45 and cfg["providers"]["groq"]["model"] == "example/new"
    assert "mine" in words(web.get("/settings").text)
    assert "Saved" in send(web, "providers", **{**order("critic", "gemini"), **order("messages"), "remove.mine": "yes"}).text
    cfg = load_config("config.yaml")
    assert "mine" not in cfg["providers"] and "messages" not in cfg["roles"]


def test_words_and_aliases(web):
    now = fields(web.get("/settings/words").text)
    page = send(web, "words", **{
        "truth.aliases": now["truth.aliases"] + "\r\nExample Tool, ET\r\n", "truth.outcome_words": now["truth.outcome_words"] + ", halved",
        "jd_match.implies": "Linux = Debian, RHEL", "jd_match.categories": now["jd_match.categories"] + "\r\ncloud = AWS, Azure"})
    assert "Saved" in page.text
    cfg = load_config("config.yaml")
    assert cfg["truth"]["aliases"][-1] == ["Example Tool", "ET"] and "halved" in cfg["truth"]["outcome_words"]
    assert cfg["jd_match"]["implies"] == {"Linux": ["Debian", "RHEL"]} and cfg["jd_match"]["categories"]["cloud"] == ["AWS", "Azure"]


def test_profile_answers(web, tmp_path):
    page = web.get("/settings/profile").text
    assert "never sent" in words(page)
    old = (tmp_path / "profile.yaml").read_bytes()
    page = send(web, "profile", **{"needs_sponsorship": "no", "clearance": "Secret", "locations": "Example City, VA\r\nMaryland",
                                   "work_setup": ["", "hybrid", "remote"], "willing_to_relocate": "yes", "experience_share.exp3": "1"})
    assert "Saved" in page.text
    p = load_profile("profile.yaml")
    assert (p.needs_sponsorship, p.clearance, p.locations, p.work_setup, p.willing_to_relocate, p.experience_share) == \
        (False, "Secret", ["Example City, VA", "Maryland"], ["hybrid", "remote"], True, {"exp3": 1.0})
    assert [f.read_bytes() for f in tmp_path.glob("profile.2*.yaml")] == [old]
    assert "Saved" in send(web, "profile", **{"needs_sponsorship": "", "clearance": "", "work_setup": [""], "experience_share.exp3": ""}).text
    p = load_profile("profile.yaml")
    assert p.needs_sponsorship is None and p.clearance is None and p.work_setup == [] and p.experience_share == {}


def test_a_missing_or_broken_profile(web, tmp_path):
    (tmp_path / "profile.yaml").unlink()
    (tmp_path / "profile.example.yaml").write_text(PROFILE, encoding="utf-8")
    assert "Saved" in send(web, "profile", clearance="none").text
    assert comments((tmp_path / "profile.yaml").read_text(encoding="utf-8")) == comments(PROFILE)
    assert not list(tmp_path.glob("profile.2*.yaml"))                 # there was nothing to keep
    (tmp_path / "profile.yaml").write_text("a: [", encoding="utf-8")
    page = web.get("/settings/profile")
    assert page.status_code == 200 and 'role="alert"' in page.text and 'class="settings"' not in page.text
    assert web.get("/settings").status_code == 200


def test_a_file_changed_elsewhere_is_not_overwritten(web, tmp_path):
    data = fields(web.get("/settings/resume").text)
    path = tmp_path / "config.yaml"
    path.write_bytes(path.read_bytes().replace(b"max_categories: 8", b"max_categories: 7"))
    before = files(tmp_path)
    page = web.post("/settings/resume", data={**data, "projects.total": "4"})
    assert page.status_code == 409 and "changed" in words(page.text) and files(tmp_path) == before
    assert fields(page.text)["projects.total"] == ["4"]


def test_a_failed_write_leaves_the_old_file(web, tmp_path, monkeypatch):
    before = files(tmp_path)
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("in use")))
    page = send(web, "resume", **{"projects.total": "4"})
    assert page.status_code == 400 and "could not be written" in words(page.text)
    assert files(tmp_path) == before


def test_a_running_application_keeps_its_settings(web, tmp_path):
    from resume_forge.web.wizard import Job
    job = Job(load_config("config.yaml"), {}, "", {"jd": "", "company": "", "role": ""})
    job.id = "one"
    web.app.state.wizard._jobs["one"] = job
    page = send(web, "resume", **{"projects.total": "4"})
    assert job.cfg["projects"]["total"] == 6 and "keeps the settings it started with" in words(page.text)


def test_names_that_are_not_on_the_resume_are_pointed_out(web):
    text = words(web.get("/settings/resume").text)
    assert "Security Assessment Project" in text and "is not in the master resume" in text
    assert "Example Role 1" in text and "Example Firm 1" in text


def test_the_forms_wait_until_the_settings_can_be_used(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    web = TestClient(create_app({}, "config.yaml is broken.", "config.yaml"), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"})
    for form in FORMS:
        page = web.get(f"/settings/{form}", follow_redirects=False)
        assert page.status_code == 303 and page.headers["location"] == "/settings"
        assert web.post(f"/settings/{form}", data={}, follow_redirects=False).status_code == 303
    assert "/settings/resume" not in web.get("/settings").text


def test_only_from_our_own_pages(web, tmp_path):
    before = files(tmp_path)
    assert web.post("/settings/resume", data={"projects.total": "1"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert files(tmp_path) == before
