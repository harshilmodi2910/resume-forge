"""Every command and option of the terminal has a page (UI plan, Section 6). A new option without a
page fails here. And no page sends you back to the terminal, except to set a key."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest
from test_page_wording import crawl, words
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_wizard_results import at_score, improved, loop_site  # noqa: F401

# {command or option: (page, what is on it)}
UPLOAD, NEW, SKILLS, SCORE, RUN, AGAIN = "/master", "/new", "{job}/skills", "/score", "/runs/1", "/new?again=1"
CACHE = r'action="/settings/maintenance/cache"'
PAGES = {
    "convert": (UPLOAD, r'action="/master/upload"'),
    "convert --master": (UPLOAD, r'type="file" name="resume" accept="\.docx,\.pdf"'),
    "convert --master-json": ("/settings", r"master_json"),                       # where it is kept, to read only
    "convert --yes": ("{upload}", r"Save this version</button>"),
    "convert --dry-run": ("{upload}", r"(?s)What was read|What differs|Cancel</a>"),        # shown before anything is saved
    "convert --force": (UPLOAD, r'action="/master/upload"'),                      # an upload is always read
    "tailor": (NEW, r'method="post" action="/new"'),
    "tailor --jd": (NEW, r'<textarea name="jd"'),
    "tailor --master": (UPLOAD, r'name="resume"'),
    "tailor --master-json": ("/settings", r"master_json"),
    "tailor --model": ("/settings/providers", r'name="llm\.providers\.fake\.model"|name="[^"]*model"'),
    "tailor --summary": (NEW, r'<select name="summary"'),
    "tailor --skills": (SKILLS, r'name="skill"(?s:.*)Reset to suggestions'),       # the suggestions are ticked already
    "tailor --no-improve": (NEW, r'name="skip_improve"'),
    "tailor --company": (NEW, r'name="company"'),
    "tailor --tag": (NEW, r'name="tag"'),
    "tailor --yes": ("{upload}", r"Save this version</button>"),
    "tailor --no-save-master": (UPLOAD, r"/master/versions/\d+/use|versions"),    # a version can be taken back instead
    "tailor --provider": (NEW, r'name="provider\.tailoring"'),
    "tailor --no-cache": (NEW, r'name="fresh" value="extraction"'),
    "score": (SCORE, r">Score</h1>"),
    "score --master": (SCORE, r"Your master alone"),
    "score --master-json": ("/settings", r"master_json"),
    "score --jd": (SCORE, r'action="/score/posting"'),
    "score --docx": (SCORE, r'type="file" name="docx"'),
    "score --pdf": (SCORE, r'type="file" name="pdf"'),
    "cache clear": ("/settings/maintenance", CACHE),
    "cache clear --step": ("/settings/maintenance", r'name="step" value="extraction"'),
    "cache clear --yes": ("/settings/maintenance", CACHE),
    "history list": ("/", r'class="[^"]*runs'),
    "history list --company": ("/", r'name="company"'),
    "history list --status": ("/", r'<select name="status"'),
    "history list --limit": ("/", r'class="[^"]*runs'),                          # every run is listed
    "history show": (RUN, r"Full report"),
    "history show --export": (RUN, r'href="/runs/1/export\.zip"'),
    "history masters": (UPLOAD, r'<select name="a"'),
    "history compare": (UPLOAD, r'action="/master/compare"'),
    "history retailor": (RUN, r'action="/runs/1/retailor"'),
    "history retailor --skills": (SKILLS, r'name="skill"'),
    "history retailor --tag": (AGAIN, r'name="tag"'),
    "history retailor --provider": (AGAIN, r'name="provider\.tailoring"'),
    "history retailor --no-improve": (AGAIN, r'name="skip_improve"'),
    "history delete": ("/runs/1/delete", r'action="/runs/1/delete"'),
    "history delete --yes": ("/runs/1/delete", r'action="/runs/1/delete"'),
    "history mark": (RUN, r'action="/runs/1/status"'),
    "history mark --status": (RUN, r'<select name="status"'),
    "history mark --note": (RUN, r'name="note"'),
    "history mark --date": (RUN, r'name="date"'),
    "history tag": ("/", r'action="/runs/1/tag"'),
    "ui": ("/settings", r"Create desktop shortcut"),
}
# These only say how the terminal itself starts: a page is open by then.
STARTING = {"--config", "ui --port", "ui --no-browser"}


def commands(parser, name=""):
    """Every command and every option of it, such as "history mark --note"."""
    out = set()
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            for sub, p in a.choices.items():
                out |= commands(p, f"{name} {sub}".strip())
        elif not isinstance(a, argparse._HelpAction) and a.option_strings:
            out.add(f"{name} {a.option_strings[-1]}".strip())
    if name and not any(isinstance(a, argparse._SubParsersAction) for a in parser._actions):
        out.add(name)
    return out


def test_every_command_and_option_is_listed_with_its_page():
    from resume_forge.cli import make_parser
    assert commands(make_parser()) == set(PAGES) | STARTING


def test_the_list_notices_a_new_option():
    from resume_forge.cli import make_parser
    ap = make_parser()
    sub = next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))
    sub.choices["tailor"].add_argument("--brand-new")
    sub.add_parser("brand-new")
    assert commands(ap) - set(PAGES) - STARTING == {"tailor --brand-new", "brand-new"}


@pytest.fixture
def open_pages(loop_site, sample_jd):  # noqa: F811
    from resume_forge import master as masters
    web, _ = loop_site
    url = at_score(web, sample_jd)
    improved(web, url)
    docx = Path("sample.docx").read_bytes()
    Path("cache/extraction").mkdir(parents=True, exist_ok=True)
    Path("cache/extraction/a.json").write_text("{}", encoding="utf-8")          # a saved answer, so that there is one to clear
    sent = web.post("/master/upload", files={"resume": ("again.docx", docx, "application/octet-stream")}, follow_redirects=False)
    new = masters.current("master.json")[0]
    new["certifications"] = new["certifications"][:-1]              # a second version, so that two can be compared
    masters.save("history/history.db", "master.json", "none.docx", new, note="second")
    return web, {"job": url, "upload": sent.headers["location"]}


def test_each_page_has_what_the_list_says(open_pages):
    web, at = open_pages
    pages = {}
    for name, (url, has) in PAGES.items():
        url = url.format(**at)
        if url not in pages:
            r = web.get(url)
            assert r.status_code == 200, (name, url)
            pages[url] = r.text
        assert re.search(has, pages[url]), (name, url, has)


def test_no_page_tells_you_to_run_a_command_except_to_set_a_key(open_pages, monkeypatch):
    web, at = open_pages
    monkeypatch.delenv("RF_TEST_KEY")
    pages = crawl(web, "/", at["upload"], *(f"{at['job']}/{x}" for x in ("skills", "score", "improve", "review", "messages", "export")))
    pages["/?status=offer"] = web.get("/?status=offer").text
    for url, page in pages.items():
        text = words(page)
        assert not re.search(r"python -m|resume_forge |\bcommand line\b|from the terminal|\s--[a-z]", text), (url, text[:300])
        assert not re.search(r"\bsetx\b", text) or url == "/settings", url
    assert "setx RF_TEST_KEY" in words(pages["/settings"])
    web.app.state.stop = lambda: None
    page = web.post("/quit", data={"sure": "yes"}).text
    assert "resume-forge has stopped" in page and "python -m" not in page


def test_the_empty_history_leads_to_the_page_not_to_a_command(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from resume_forge.web.app import create_app
    monkeypatch.chdir(tmp_path)
    page = TestClient(create_app({"history_file": "h.db", "providers": {}}), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"}).get("/").text
    assert "No runs yet" in page and 'href="/new"' in page and "python -m" not in page and "terminal" not in page
