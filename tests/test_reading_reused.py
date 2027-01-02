"""One reading of a posting is used again by default, and a changed requirement list is shown.
Made-up sample, fake AI answers."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from test_history_actions import retailored
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_wizard import BASE, ticked, wait
from test_wizard_options import saved, two  # noqa: F401
from test_wizard_results import at_score, improved, loop_site, words  # noqa: F401

from resume_forge import rules
from resume_forge.reading import changes, saved_name


def readings(ai):
    return ai.steps().count("job_requirements")


def on_score(web, url):
    return words(web.get(url + "/score").text)


def again(web, **settings):
    """The same folder and saved answers, with other settings."""
    from resume_forge.cli import load_config
    from resume_forge.web.app import create_app
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    cfg["llm"]["roles"].update(settings)
    Path("config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return TestClient(create_app(load_config("config.yaml")), base_url=BASE, headers={"origin": BASE})


def retailor_to_score(web, rid):
    url = retailored(web, rid)
    web.post(url + "/skills", data={"skill": ticked(web.get(url + "/skills").text), "action": "keep"})
    assert wait(web, url)["next"] == url + "/score"
    return url


def test_another_provider_or_prompt_does_not_read_it_again(two, sample_jd, monkeypatch):  # noqa: F811
    web, ai, asked = two
    improved(web, at_score(web, sample_jd))
    assert readings(ai) == 1
    web = again(web, extraction=["other"])
    monkeypatch.setattr(rules, "EXTRACTION_SYSTEM", rules.EXTRACTION_SYSTEM + "\nA new rule.")
    ai.extraction["required_skills"] = ["Splunk"]                   # what a new reading would say
    url = retailor_to_score(web, 1)
    assert readings(ai) == 1
    text = on_score(web, url)
    assert "The saved reading of this posting was used" in text and "fake (example/model)" in text
    assert "The requirement list changed" not in text
    improved(web, url)
    assert saved(2)["requirements"] == saved(1)["requirements"]
    assert saved(2)["scores"]["layer_b"]["score"] == saved(1)["scores"]["layer_b"]["score"]
    assert "The requirement list changed" not in words(web.get("/runs/2").text)


def test_line_breaks_do_not_make_another_posting(two, sample_jd):  # noqa: F811
    web, ai, _ = two
    at_score(web, sample_jd)
    at_score(web, "\n" + sample_jd.replace("\n", "\r\n\r\n") + "  \n")
    assert readings(ai) == 1
    assert saved_name("a  b\n c") == saved_name("a b c") != saved_name("a b d")


def test_the_score_page_uses_the_same_reading(two, sample_jd):  # noqa: F811
    web, ai, _ = two
    at_score(web, sample_jd)
    at = web.post("/score/posting", data={"jd": sample_jd}, follow_redirects=False).headers["location"]
    import time
    end = time.monotonic() + 30
    while web.get(at + "/status").json()["state"] == "working" and time.monotonic() < end:
        time.sleep(0.1)
    assert readings(ai) == 1 and "The saved reading of this posting was used" in words(web.get(at).text)


def test_a_reading_saved_the_old_way_is_found_and_kept(two, sample_jd):  # noqa: F811
    """Answers saved before this rule have the request's hash for a name."""
    from resume_forge.llm import Chat
    web, ai, _ = two
    old = Chat._save

    def by_request(self, *a):
        self._saved_as, name = "", self._saved_as
        old(self, *a)
        self._saved_as = name
    with pytest.MonkeyPatch.context() as m:
        m.setattr(Chat, "_save", by_request)
        at_score(web, sample_jd)
    folder = Path("cache/extraction")
    assert not list(folder.glob("posting_*"))
    at_score(web, sample_jd)
    [new] = folder.glob("posting_*")
    assert readings(ai) == 1
    at_score(again(web, extraction=["other"]), sample_jd)
    assert readings(ai) == 1 and new.exists()


def test_a_new_reading_is_shown_on_the_score_page_and_the_card(two, sample_jd):  # noqa: F811
    web, ai, _ = two
    improved(web, at_score(web, sample_jd))
    ai.extraction["required_skills"] = [t for t in ai.extraction["required_skills"] if t != "Nmap"] + ["ServiceNow"]
    ai.extraction["required_skills"].remove("Nessus")
    ai.extraction["preferred_skills"].append("Nessus")
    url = at_score(web, sample_jd, fresh=["extraction"])
    text = on_score(web, url)
    assert "The requirement list changed" in text and "read again by fake" in text and "run 1" in text
    improved(web, url)
    want = changes(saved(1)["requirements"], saved(2)["requirements"])
    assert want and any("Nessus" in x and "Now preferred, was required" in x for x in want)
    assert all(words(x) in text for x in want)


def test_the_card_says_it_for_a_retailored_run(two, sample_jd):  # noqa: F811
    web, ai, _ = two
    improved(web, at_score(web, sample_jd))
    ai.extraction["required_skills"].append("KQL")
    for f in Path("cache/extraction").glob("*.json"):               # as Maintenance does
        f.unlink()
    url = retailor_to_score(web, 1)
    improved(web, url)
    assert readings(ai) == 2
    for page in (url + "/review", "/runs/2"):
        card = words(re.search(r'<section class="sheet" aria-labelledby="versus">.*?</section>', web.get(page).text, re.S).group())
        assert "The requirement list changed." in card and "read again by fake (example/model)" in card and "KQL" in card


def test_a_provider_you_pick_is_asked(two, sample_jd):  # noqa: F811
    web, ai, asked = two
    at_score(web, sample_jd)
    at_score(web, sample_jd, **{"provider.extraction": "other"})
    assert readings(ai) == 2 and "other" in asked
    at_score(web, sample_jd, **{"provider.extraction": "other"})    # its own reading is saved now
    assert readings(ai) == 2


def test_changes_are_named():
    old = {"required_skills": ["Splunk", "DNS", "Nmap"], "preferred_skills": ["KQL"], "years_required": 1, "degree": None}
    new = {"required_skills": ["splunk", "SIEM", "KQL"], "preferred_skills": ["DNS"], "years_required": 2, "degree": None}
    assert changes(old, new) == ["New as required: SIEM", "No longer listed as required: Nmap", "Now required, was preferred: KQL",
                                 "Now preferred, was required: DNS", "Years of experience: 2, was 1"]
    assert changes(old, old) == [] and changes(None, new) == []
