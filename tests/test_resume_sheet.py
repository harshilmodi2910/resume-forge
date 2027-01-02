"""Page 1 of a resume as a sheet on History and on a run, its proof marked, and the blocks for the skills a posting asks for. Made-up data."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from pdf_writer import write_pdf
from resume_forge.history import History
from resume_forge.web.app import create_app
from resume_forge.web.pages import marked_words
from tab import Tab, browser
from test_history import MASTER, scores

BASE = "http://127.0.0.1:8000"
LINES = [[(44, 60, "Alex Rivera"), (44, 100, "Tools: Splunk, Wazuh, C++"), (44, 140, "Watched Splunk alerts and Splunkish things.")], [(44, 60, "Nessus")]]
TERMS = [("Splunk", "required", "job"), ("Nessus", "required", "project"), ("Wazuh", "required", "skills"), ("Kubernetes", "required", "missing"), ("C++", "preferred", "lab")]


@pytest.fixture
def pdf(tmp_path):
    return write_pdf(tmp_path / "Alex_Rivera_Resume_Example.pdf", LINES)


def save(db, pdf, passed=True, terms=TERMS, role="SOC Analyst"):
    s = scores(passed=passed)
    if passed:
        s["layer_b"]["terms"] = [{"term": t, "group": g, "evidence": e, "earned": 0} for t, g, e in terms]
    h = History(db)
    try:
        return h.record_run(master=MASTER, jd_raw="Made-up posting.", company="Example Corp", role=role, plan={"experience": MASTER["experience"]}, scores=s, report="", diff="",
                            status="verified" if passed else "unverified", files={"pdf": pdf})
    finally:
        h.close()


@pytest.fixture
def site(tmp_path):
    db = tmp_path / "h.db"
    return TestClient(create_app({"history_file": str(db)}), base_url=BASE, headers={"origin": BASE}), db


def test_marks_lie_on_the_words(pdf):
    seen = marked_words(pdf.read_bytes(), 1, ("Splunk", "Nessus", ""))
    assert (seen["w"], seen["h"]) == (612, 792) and len(seen["marks"]) == 2           # not Splunkish, and nothing from page 2
    for (x, y, w, h), line in zip(seen["marks"], (100, 140)):
        assert 44 < x < 120 and y < line <= y + h + 1 and 20 < w < 40 and 5 < h < 16, (x, y, w, h)
    assert marked_words(b"not a pdf", 1, ("Splunk",)) is None and marked_words(pdf.read_bytes(), 3, ("Splunk",)) is None


def test_history_shows_the_newest_verified_resume_beside_the_list(site, pdf):
    web, db = site
    assert "class=\"stage\"" not in web.get("/").text                                         # nothing yet
    first = save(db, pdf)
    save(db, pdf, passed=False)
    page = web.get("/").text
    assert page.count('class="stage"') == 1 and f'src="/runs/{first}/pages/1"' in page and "2 of 4 required skills proven" in page
    assert page.count("<rect x=") == 3                                                  # Splunk twice, C++ once
    assert f'src="/runs/{first}/pages/1"' in web.get("/?company=Example").text and 'class="stage"' not in web.get("/?status=offer").text


def test_only_a_verified_run_shows_the_sheet(site, pdf):
    web, db = site
    good, bad = save(db, pdf), save(db, pdf, passed=False)
    assert 'class="stage"' in web.get(f"/runs/{good}").text and 'class="stage"' not in web.get(f"/runs/{bad}").text
    old = save(db, pdf, terms=[], role="<b>Odd</b>")                                    # nothing to mark, and a role with signs in it
    page = web.get(f"/runs/{old}").text
    assert 'class="stage"' in page and "<rect x=" not in page and "<b>Odd" not in page and 'class="blocks"' not in page


def test_there_is_one_block_for_each_skill(site, pdf):
    web, db = site
    rid = save(db, pdf)
    for url in ("/", f"/runs/{rid}"):
        block = re.search(r'<span class="blocks" role="img" aria-label="Required skills: ([^"]*)">(.*?)</span>', web.get(url).text)
        assert block[1] == "2 proven, 1 only listed, 1 missing" and re.findall(r'class="(\w+)"', block[2]) == ["proven", "proven", "listed", "missing"], url


def test_the_part_beside_the_list(site, pdf):
    web, db = site
    good, bad = save(db, pdf, role="<b>Odd</b>"), save(db, pdf, passed=False)
    part = web.get(f"/runs/{good}/beside")
    assert part.status_code == 200 and f'href="/runs/{good}"' in part.text and "&lt;b&gt;Odd" in part.text and "<html" not in part.text
    assert web.get(f"/runs/{bad}/beside").status_code == 404 and web.get("/runs/999/beside").status_code == 404
    page = web.get("/").text
    assert f'data-sheet="{good}"' in page and f'data-sheet="{bad}"' not in page


@pytest.mark.skipif(browser() is None, reason="needs Edge or Chrome")
@pytest.mark.parametrize("motion", ["reduce", "no-preference"])
def test_the_resume_follows_the_row(site, pdf, tmp_path, motion):
    web, db = site
    old, bad, new = save(db, pdf, role="Older role"), save(db, pdf, passed=False), save(db, pdf, role="Newer role")
    t = Tab(web.app, tmp_path)
    try:
        t.do("Emulation.setFocusEmulationEnabled", enabled=True)
        t.do("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": motion}])
        t.do("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
        t.go("/")
        shown = "document.querySelector('.beside-list').dataset.shown"
        assert t.js(shown) == str(new)
        t.js(f"document.querySelector('[data-sheet=\"{old}\"] .name').focus()")              # with the keyboard too
        t.until(f"{shown} === '{old}' && document.querySelectorAll('.beside-list .object').length === 1")      # the page that was turned is gone
        assert "Older role" in t.js("document.querySelector('.beside-list').innerText") and t.js("document.querySelector('.runs .on').dataset.sheet") == str(old)
        t.do("Emulation.setDeviceMetricsOverride", width=800, height=900, deviceScaleFactor=1, mobile=False)
        assert t.js("document.querySelector('.beside-list').offsetWidth") == 0
    finally:
        t.close()
