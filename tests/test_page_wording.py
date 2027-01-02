"""No page sends you to a file: what the engine says about profile.yaml and config.yaml becomes a
link to the form in Settings. Made-up runs and fake AI answers."""
from __future__ import annotations

import html
import re
from pathlib import Path

import pytest
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_wizard_results import at_score, improved, loop_site  # noqa: F401

from resume_forge.history import History
from resume_forge.scoring.match import HardRequirements, hard_flags
from resume_forge.scoring.profile import Profile

FILES = re.compile(r"(?:profile|config)(?:\.example)?\.yaml")
SEND = re.compile(r"\b(?:edit|add|set|change|answer|put|copy|open|write|fill|correct|fix|higher)\b[^.<>]{0,80}" + FILES.pattern, re.I)
TEMPLATES = Path(__file__).resolve().parents[1] / "resume_forge" / "web" / "templates"


def words(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page.replace("<wbr>", ""))))


def crawl(web, *starts, skip=r"^/static|/files/|\.zip|/pages/|/logs/|/download"):
    """{address: page} for every page that links lead to from these."""
    seen, todo = {}, list(starts)
    while todo:
        url = todo.pop()
        if url in seen or re.search(skip, url):
            continue
        r = web.get(url)
        assert r.status_code == 200, url
        seen[url] = r.text
        todo += [html.unescape(u).split("#")[0] for u in re.findall(r'href="(/[^"]*)"', r.text)]
    return seen


def every_flag():
    """The answers for a posting that asks for everything, with an empty profile and with a full one."""
    h = HardRequirements(work_country="United States", no_sponsorship=True, citizenship_required=True, citizenship_country="United States",
                         clearance="Secret", work_setup="hybrid", locations=["Herndon, VA"])
    return hard_flags(h, Profile()) + hard_flags(h, Profile(work_countries=["Canada"], clearance="none")) \
        + hard_flags(h, Profile(needs_sponsorship=True))


def test_no_page_sends_you_to_a_settings_file(loop_site, sample_jd):  # noqa: F811
    """Every page that links lead to, with a run whose report and scores name both files."""
    from resume_forge.scoring.match import MatchResult
    from resume_forge.web.wizard import ScoreJob
    from types import SimpleNamespace
    web, ai = loop_site
    url = at_score(web, sample_jd)
    improved(web, url)
    h = History("history/history.db")
    r = h.run(1)
    flags = [{"name": f.name, "status": f.status, "detail": f.detail} for f in every_flag()]
    assert sum("profile.yaml" in f["detail"] for f in flags) >= 7
    said = "\n".join(f["detail"] for f in flags) + "\nHard requirements (answered from profile.yaml):\nused the display name 'Lab' from config.yaml" \
        "\nA short name under project_display_names in config.yaml would help.\nTry again, or set a higher word_timeout_seconds in config.yaml."
    r["scores"]["layer_b"]["hard_requirements"] = flags
    rid = h.record_run(master=h.master(r["master_id"])["content"], jd_raw=r["jd_raw"], company="Files Inc", plan=r["plan"], scores=r["scores"],
                       report=said, diff=r["diff"], parent=1)
    r["scores"]["truth_gate"].update(passed=False, failures=["The file could not be read. Edit config.yaml."])
    h.record_run(master=h.master(r["master_id"])["content"], jd_raw=r["jd_raw"], company="Files Inc", plan=r["plan"], scores=r["scores"],
                 report=said, diff=r["diff"], status="unverified")
    h.close()
    match = ScoreJob({}, {}, "")
    match.posting, match.result = SimpleNamespace(requirements={}), MatchResult(50, "Stretch", [], [], every_flag())
    match.id, match.state = "match", "ready"
    web.app.state.wizard._jobs["match"] = match
    pages = crawl(web, "/", *(f"{url}/{x}" for x in ("skills", "score", "improve", "review", "messages", "export")), "/score/match", "/new?from=" + url.split("/")[2])
    assert len(pages) > 25 and {"/settings/profile", "/settings/maintenance", f"/runs/{rid}", "/master"} <= set(pages)
    for at, page in pages.items():
        text = words(page)
        assert not SEND.search(text), (at, SEND.search(text).group())
        if not at.startswith("/settings"):              # Settings may say which file it keeps
            assert not FILES.search(text), (at, text[max(0, FILES.search(text).start() - 80):][:160])
    for at in (f"/runs/{rid}", "/score/match"):
        assert '; add your locations to <a href="/settings/profile">your profile</a>' in pages[at], at
        assert '; answer it in <a href="/settings/profile">your profile</a>' in pages[at], at
    assert 'Word time limit in <a href="/settings">Settings</a>' in pages[f"/runs/{rid}"]
    raw = web.get(f"/runs/{rid}/export.zip")
    assert raw.status_code == 200 and History("history/history.db").run(rid)["report"] == said            # the stored report stays as it was


def test_the_templates_name_the_files_only_where_settings_starts_again():
    found = [(f.name, line.strip()) for f in TEMPLATES.glob("*.html") for line in f.read_text(encoding="utf-8").splitlines() if FILES.search(line)]
    assert [n for n, _ in found] == ["settings.html"] and "Starting again copies" in found[0][1]


def test_errors_and_progress_name_settings_instead(loop_site, sample_jd, monkeypatch):  # noqa: F811
    from resume_forge import jdextract
    from resume_forge.llm import LLMError
    from resume_forge.progress import say
    from test_wizard import start, wait
    web, _ = loop_site

    def broken(*a, **kw):
        say("History: saved as run 4 (python -m resume_forge history show 4)")
        raise LLMError("llm.roles.extraction in config.yaml is empty.")
    monkeypatch.setattr(jdextract, "prepare_job", broken)
    url = start(web, sample_jd)
    s = wait(web, url)
    page = web.get(url).text
    assert s["state"] == "failed" and "saved as run 4" in " ".join(s["messages"])
    assert 'llm.roles.extraction in <a href="/settings">Settings</a> is empty.' in page
    assert not FILES.search(str(s) + words(page)) and "python -m" not in str(s) + page


@pytest.mark.parametrize("text", ["config.yaml not found. Copy config.example.yaml to config.yaml and put your own values in it."])
def test_a_missing_config_says_what_the_button_does_not_what_to_copy(tmp_path, monkeypatch, text):
    from fastapi.testclient import TestClient
    from resume_forge.web.app import create_app
    monkeypatch.chdir(tmp_path)
    page = words(TestClient(create_app({}, text), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"}).get("/settings").text)
    assert "config.yaml not found." in page and "put your own" not in page and "Start again from the example" in page


def test_text_from_a_posting_or_a_note_is_never_reworded_and_all_is_escaped():
    from resume_forge.web.wording import linked, plain
    assert linked("<b>&; answer it in profile.yaml") == '&lt;b&gt;&amp;; answer it in <a href="/settings/profile">your profile</a>'
    assert plain("Layer A of config.yaml") == "resume quality of Settings"
    assert "|linked }}" not in (TEMPLATES / "message.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("place, setup", [("Herndon, VA", "onsite"), ("Herndon, VA", "hybrid"), ("Austin, Texas", None), ("New York, NY", "onsite")])
def test_open_to_relocation_passes_every_place_in_the_us(place, setup):
    h = HardRequirements(work_setup=setup, locations=[place])
    for mine in ([], ["Chicago, IL"]):
        f = next(f for f in hard_flags(h, Profile(locations=mine, willing_to_relocate=True)) if f.name == "Location")
        assert (f.status, f.detail) == ("pass", f"the job is in {place}; open to relocation")
    for answer, status in ((False, "fail"), (None, "check")):
        f = next(f for f in hard_flags(h, Profile(locations=["Chicago, IL"], willing_to_relocate=answer)) if f.name == "Location")
        assert f.status == status
