"""Where you would relocate: a job outside those countries, or in a place whose country is not clear,
is one to check and never a pass. Made-up postings."""
from __future__ import annotations

import pytest
from test_settings_forms import send, web, words  # noqa: F401

from resume_forge.scoring.match import hard_flags, scan_hard_requirements
from resume_forge.scoring.profile import Profile, load_profile

US = ["United States"]


def location(jd, setup="hybrid", within=US, willing=True, mine=()):
    p = Profile(willing_to_relocate=willing, relocate_within=list(within), locations=list(mine))
    return next((f for f in hard_flags(scan_hard_requirements(jd, {"work_setup": setup}), p) if f.name == "Location"), None)


@pytest.mark.parametrize("jd", [
    "Location: Herndon, VA", "SOC Analyst\nHerndon, VA (Hybrid)\nWe watch alerts.", "Location: Austin, Texas", "Location: Washington, DC",
    "Location: United States", "Job Location: USA (Remote or hybrid)", "Location: Herndon, VA, United States", "Location: Hybrid\nHerndon, VA office.",
    "Location: Herndon\nOur office in Herndon, VA is near the metro.", "Location: New Mexico", "Location: Lebanon, PA", "Location: Georgia",
    "Location: Austin, TX or London, UK", "Location: Indiana", "Work location - Reston, VA 20190", "Location: Lebanon, PA, USA"])
def test_a_job_in_the_countries_passes(jd):
    f = location(jd)
    assert f.status == "pass" and "open to relocation" in f.detail, f


@pytest.mark.parametrize("jd, says", [
    ("Location: London, UK", "United Kingdom"), ("Location: London, United Kingdom", "United Kingdom"), ("Location: London, England", "United Kingdom"),
    ("SOC Analyst\nLondon, England, United Kingdom (Hybrid)", "United Kingdom"), ("This role is based in London, United Kingdom.", "United Kingdom"),
    ("Location: London, UK\nOur headquarters are in Reston, VA.", "United Kingdom"), ("Location: Toronto, ON, Canada", "Canada"),
    ("Location: Bangalore, IN, India", "India"), ("Location: Mexico City, Mexico", "Mexico"), ("Location: Dublin, Republic of Ireland", "Ireland"),
    ("Location: Germany", "Germany"), ("Office location: Paris, France / Berlin, Germany", "France, Germany"), ("Location: Tbilisi, Georgia, Europe", None)])
def test_a_job_outside_them_is_one_to_check(jd, says):
    f = location(jd)
    assert f.status == "check" and "United States" in f.detail, f
    if says:
        assert says in f.detail and "outside" in f.detail


@pytest.mark.parametrize("jd", ["Location: London", "Location: London\nOur headquarters are in Reston, VA.", "Location: Toronto, ON", "Location: Main campus"])
def test_a_place_whose_country_is_not_clear_is_one_to_check(jd):
    f = location(jd)
    assert f.status == "check" and "not clear" in f.detail, f


def test_a_posting_without_a_place():
    for jd in ("Hybrid. Work is performed onsite.", "You must be authorized to work in the United States.", "You must be authorized to work in Canada."):
        assert location(jd) is None, jd                         # nothing to answer: it becomes the note "Location not stated"
    assert location("Join our offices in Austin, TX and London, United Kingdom.").status == "check"      # which of the two?


def test_remote_jobs():
    assert location("Fully remote role.", "remote").status == "pass"
    assert location("Remote. You must reside in Virginia or Maryland.", "remote").status == "pass"
    assert location("Remote. Candidates must be based in the United States.", "remote").status == "pass"
    for jd in ("Location: Remote, UK", "Remote. Candidates must be based in the United Kingdom.", "Remote within Canada only."):
        assert location(jd, "remote").status == "check", jd


def test_other_countries_and_other_spellings():
    assert location("Location: London, UK", within=["Britain", "Ireland"]).status == "pass"
    assert location("Location: London, UK", within=["england"]).status == "pass"
    f = location("Location: Herndon, VA", within=["Canada"])
    assert f.status == "check" and "Herndon, VA" in f.detail and "Canada" in f.detail
    for name in ("USA", "U.S.", "United States of America", "us"):
        assert location("Location: Herndon, VA", within=[name]).status == "pass" and location("Location: London, UK", within=[name]).status == "check"


def test_a_place_you_already_accept_passes_without_relocating():
    f = location("Location: London, UK", mine=["London"])
    assert f.status == "pass" and "matches your locations" in f.detail
    assert location("Location: Leeds, UK", mine=["London"]).status == "check"


def test_without_the_list_nothing_changes():
    for jd in ("Location: London, UK", "Location: Herndon, VA"):
        f = location(jd, within=[])
        assert f.status == "pass" and "open to relocation" in f.detail
    assert location("Location: Herndon, VA", willing=False, mine=["Texas"]).status == "fail"        # the list matters only when you would relocate
    assert location("Location: Herndon, VA", willing=None, mine=["Texas"]).status == "check"


def test_the_profile_form_has_the_list(web, tmp_path):  # noqa: F811
    page = web.get("/settings/profile").text
    assert "Countries you would relocate within" in words(page) and 'name="relocate_within"' in page and "Empty means any country" in words(page)
    assert "Saved" in send(web, "profile", willing_to_relocate="yes", relocate_within="United States\r\nCanada").text
    assert load_profile("profile.yaml").relocate_within == ["United States", "Canada"]
    before = (tmp_path / "profile.yaml").read_bytes()
    for wrong in ("Untied States", "Virginia", "United States, Canada"):
        r = send(web, "profile", relocate_within=wrong)
        assert r.status_code == 400 and "is not a country name" in words(r.text), wrong
    assert (tmp_path / "profile.yaml").read_bytes() == before


def test_a_profile_file_from_before_gets_the_setting(web, tmp_path):  # noqa: F811
    path = tmp_path / "profile.yaml"
    old = "# mine\nwork_countries: []\nwilling_to_relocate: true   # yes\nexperience_share: {}\n"
    path.write_text(old, encoding="utf-8")
    assert "Saved" in send(web, "profile", relocate_within="United States").text
    new = path.read_text(encoding="utf-8")
    assert all(line in new for line in old.splitlines()) and load_profile(path).relocate_within == US
