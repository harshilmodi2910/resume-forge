"""The closed Options section on the Job posting page: this application only, as the tailor command's
options. Made-up sample, fake AI answers."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_wizard import BASE, at_skills, finish, open_site, start, ticked, wait
from test_wizard_results import LOOP, at_score, improved, loop_site, words  # noqa: F401

from resume_forge.history import History


@pytest.fixture
def two(tmp_path, monkeypatch, loop_docx, loop_master):  # noqa: F811
    """(browser, fake AI, the providers asked in order) with two providers and saved answers on."""
    from resume_forge import llm
    from resume_forge.cli import load_config
    from resume_forge.web.app import create_app
    _, ai = open_site(tmp_path, monkeypatch, loop_docx, loop_master, **LOOP)
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    cfg["llm"]["providers"]["other"] = {**cfg["llm"]["providers"]["fake"], "model": "example/other"}
    cfg.update(cache=True, cache_dir="cache")
    Path("config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    asked = []
    monkeypatch.setattr(llm, "make_client", lambda p: asked.append(p["name"]) or ai)
    return TestClient(create_app(load_config("config.yaml")), base_url=BASE, headers={"origin": BASE}), ai, asked


def saved(n):
    h = History("history/history.db")
    try:
        return h.run(n)
    finally:
        h.close()


def options(page):
    return re.search(r'<details class="options"( open)?>(.*?)</details>', page, re.S)


def test_the_options_are_closed_and_change_nothing_when_left_alone(two, sample_jd):
    web, ai, _ = two
    found = options(web.get("/new").text)
    assert found and not found.group(1)
    for part in ("Summary", "Skip Improve", "File name tag", "Reading the posting", "Tailoring", "Second check", "Improving", "Ask the AI again",
                 "In Settings: fake", "other"):
        assert part in words(found.group(2)), part
    assert "essages" not in words(found.group(2))                   # no message is written in a run
    finish(web, at_score(web, sample_jd))
    assert saved(1)["tag"] == "" and saved(1)["config"]["roles"]["tailoring"] == ["fake"]


def test_a_run_with_options_is_the_one_the_command_makes(two, sample_jd):
    from resume_forge.cli import main
    web, ai, asked = two
    url = at_score(web, sample_jd, summary="off", skip_improve="yes", tag="second try", **{"provider.tailoring": "other", "provider.critic": "other"})
    assert "Improve will be skipped" in web.get(url + "/score").text and "You chose to skip it" in web.get(url + "/score").text
    finish(web, url)
    mine, steps, names = saved(1), ai.steps(), list(asked)
    ai.requests.clear()
    asked.clear()
    Path("jd.txt").write_text(sample_jd, encoding="utf-8")
    assert main(["tailor", "--jd", "jd.txt", "--skills", "auto", "--summary", "off", "--no-improve", "--tag", "second try", "--no-cache",
                 "--provider", "tailoring=other", "--provider", "critic=other"]) == 0
    theirs = saved(2)
    for call in mine["providers"] + theirs["providers"]:
        call.pop("seconds")                         # the clock, not the run
    assert steps == ai.steps() and "bullet_improvements" not in steps and "other" in names and names == asked
    for part in ("tag", "plan", "scores", "config", "providers"):
        assert mine[part] == theirs[part], part
    assert mine["tag"] == "second try" and all("second_try" in f["path"] for f in mine["files"])
    assert mine["config"]["roles"]["tailoring"] == ["other"] and mine["config"]["roles"]["extraction"] == ["fake"]


def test_the_options_are_for_this_application_only(two, sample_jd):
    web, ai, asked = two
    before = Path("config.yaml").read_bytes()
    at_skills(web, sample_jd, **{"provider.extraction": "other"})
    assert asked == ["other"]
    at_skills(web, sample_jd + "\nOne more line.")
    assert asked == ["other", "fake"] and Path("config.yaml").read_bytes() == before


def test_ask_again_only_for_the_ticked_steps(two, sample_jd):
    web, ai, _ = two
    at_score(web, sample_jd)
    first = ai.steps()
    ai.requests.clear()
    at_score(web, sample_jd)
    assert ai.steps() == []                                         # all of it was saved
    at_score(web, sample_jd, fresh=["extraction"])
    assert ai.steps() == ["job_requirements"]
    ai.requests.clear()
    at_score(web, sample_jd, fresh=["extraction", "tailoring", "critic", "improve"])
    assert set(first) <= set(ai.steps()) and len(set(first)) >= 3       # the fake AI answers a second round a little differently


@pytest.mark.parametrize("fields, why", [({"summary": "maybe"}, "summary"), ({"provider.tailoring": "gone"}, "gone"),
                                         ({"tag": "x" * 61}, "60 characters"), ({"fresh": "messages"}, "ask again")])
def test_an_option_that_cannot_be_used_is_said_and_the_rest_is_kept(two, sample_jd, fields, why):
    web, ai, _ = two
    r = web.post("/new", data={"jd": sample_jd, "company": "Kept Co", "skip_improve": "yes", **fields})
    assert r.status_code == 400 and why in re.search(r'<p class="error" role="alert">(.*?)</p>', r.text, re.S).group(1)
    found = options(r.text)
    assert found.group(1) and re.search(r'name="skip_improve"[^>]* checked', found.group(2)) and 'value="Kept Co"' in r.text
    assert ai.steps() == []


def test_changing_the_posting_keeps_the_options(two, sample_jd):
    web, _, _ = two
    url = at_skills(web, sample_jd, tag="<b>", summary="on", fresh=["critic"], **{"provider.improve": "other"})
    found = options(web.get("/new?from=" + url.split("/")[2]).text)
    text = found.group(2)
    assert found.group(1) and 'value="&lt;b&gt;"' in text and re.search(r'value="on" selected', text)
    assert re.search(r'name="fresh" value="critic" checked', text) and not re.search(r'value="extraction" checked', text)
    assert re.search(r'name="provider.improve".*?value="other" selected', text, re.S)


def test_a_run_can_be_retailored_with_options(two, sample_jd):
    web, _, _ = two
    finish(web, at_score(web, sample_jd))
    assert 'href="/new?again=1"' in web.get("/runs/1").text
    page = web.get("/new?again=1").text
    assert "Re-tailoring run 1" in page and '<input type="hidden" name="again" value="1">' in page and options(page).group(1)
    assert web.get("/new?again=77").status_code == 404 and web.get("/new?again=x").status_code == 200
    finish(web, at_score(web, sample_jd, again="1", tag="third"))
    assert (saved(2)["parent_id"], saved(2)["tag"]) == (1, "third")
    finish(web, at_score(web, sample_jd, again="1"))
    assert (saved(3)["parent_id"], saved(3)["tag"]) == (1, "retailor")


@pytest.fixture(scope="module")
def tab(tmp_path_factory):
    """A real tab on the page, without a master or any run."""
    import os
    import sys
    from tab import Tab, browser
    if os.environ.get("CI") or sys.platform != "win32" or browser() is None:
        pytest.skip("needs Edge or Chrome on this computer")
    from resume_forge.web.app import create_app
    tmp = tmp_path_factory.mktemp("options")
    provider = {"base_url": "https://api.example.com/v1", "model": "example/a-long-model-name:free", "api_key_env": "RF_NO_KEY"}
    t = Tab(create_app({"history_file": str(tmp / "h.db"), "master_json": str(tmp / "m.json"), "master_file": str(tmp / "m.docx"), "providers": {"example": provider}}), tmp)
    yield t
    t.close()


AT = """(() => { const b = q => { const r = document.querySelector(q).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom].map(Math.round); };
  return {jd: b(".posting textarea"), role: b("[name=role]"), options: b(".options"), go: b(".posting button.primary"), summary: b("[name=summary]"),
          provider: b("[name='provider.extraction']"), last: b("[name='provider.improve']"), fresh: b("[name=fresh]"), wide: document.documentElement.scrollWidth - innerWidth}; })()"""


@pytest.mark.parametrize("width, two", [(1920, True), (1280, True), (1024, True), (640, False), (390, False)])
def test_open_options_are_below_both_columns_on_wide_screens(tab, width, two):
    tab.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
    tab.go("/new")
    closed = tab.js(AT)
    assert not tab.js("document.querySelector('.options').open")
    tab.js("document.querySelector('.options').open = true")
    tab.until("(() => { const h = () => document.querySelector('.options').offsetHeight, a = h(); return new Promise(r => setTimeout(() => r(a > 200 && a === h()), 80)); })()")
    seen = tab.js(AT)
    left, top, right, bottom = 0, 1, 2, 3
    assert seen["go"][top] >= seen["options"][bottom] and seen["wide"] <= 0
    if two:
        assert closed["options"][left] > closed["jd"][right] and closed["go"][top] < closed["jd"][bottom] + 60      # beside the posting, as before
        assert seen["options"][left] == seen["jd"][left] and seen["options"][right] == seen["role"][right]          # the full width
        assert 0 < seen["options"][top] - max(seen["jd"][bottom], seen["role"][bottom]) < 90                        # no long empty area
        assert seen["provider"][left] > seen["summary"][right] and seen["fresh"][left] == seen["summary"][left]     # two columns
        assert abs(seen["last"][bottom] - seen["fresh"][bottom]) < 220
    else:
        assert seen["provider"][top] > seen["summary"][bottom] and seen["provider"][left] == seen["summary"][left]
