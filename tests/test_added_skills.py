"""Skills the posting asks for and the master does not have: added to one resume, or kept to learn. Made-up text, fake AI."""
from __future__ import annotations

import copy
import html
import json
import re

import pytest
from tab import Tab
from tab import browser as find_browser
from test_messages import MASTER, cfg, made_run  # noqa: F401 (fixture)
from test_same_engine import loop_docx, loop_master  # noqa: F401 (fixtures)
from test_web_design import Page
from test_wizard import at_skills, ticked, wait
from test_wizard_results import improved, loop_site, words  # noqa: F401 (fixture)

from resume_forge import added_skills as ad
from resume_forge.history import History
from resume_forge.jdmatch import JDMatcher
from resume_forge.matches import proofs
from resume_forge.own_letter import resume_text
from resume_forge.scoring.match import match_lines, score_match
from resume_forge.selection import make_selection
from resume_forge.skillreview import build_review

REQ = {"required_skills": ["Wireshark", "Kubernetes"], "preferred_skills": ["Terraform"], "duties": []}


@pytest.fixture
def review(cfg):  # noqa: F811
    return build_review(MASTER, REQ, make_selection(MASTER, cfg), JDMatcher.from_cfg(cfg))


def plan_with(*terms):
    plan = copy.deepcopy(made_run()["plan"])
    plan["skills"] = copy.deepcopy(MASTER["skills"])
    return ad.join(plan, [{"term": t, "group": "required", "sid": "sk5", "label": "Systems & Endpoint"} for t in terms])


# ------------------------------------------------------------------ the review

def test_missing_skills_start_unticked_with_a_category(review):
    assert [(g.term, g.group, g.added) for g in review.gaps] == [("Kubernetes", "required", False), ("Terraform", "preferred", False)]
    assert all(g.label in {s["label"] for s in MASTER["skills"]} for g in review.gaps) and review.added() == []


@pytest.mark.parametrize("term,label", [
    ("Kubernetes", "Systems & Endpoint"), ("QRadar", "Security Operations"), ("Java", "Scripting & Automation"), ("Okta", "Identity & Access"),
    ("Palo Alto", "Network Security"), ("Qualys", "Vulnerability Management"), ("Zendesk", "IT Support & Ticketing"), ("SOC 2", "Governance & Compliance")])
def test_the_category_it_fits_best(term, label):
    assert ad.category(term, MASTER["skills"], JDMatcher())[1] == label


@pytest.mark.parametrize("term,label", [
    ("network troubleshooting", "Networking"), ("WAN", "Networking"), ("SolarWinds", "Networking"), ("Nagios", "Networking"), ("DMZ architectures", "Networking"),
    ("IP addressing", "Networking"), ("CompTIA Network+", "Networking"), ("ServiceNow", "Tools"), ("threat hunting", "Security Operations"), ("Tenable", "Vulnerability")])
def test_a_name_in_another_categorys_item_does_not_mislead_it(term, label):
    skills = [{"id": f"s{n}", "label": name, "items": items} for n, (name, items) in enumerate({
        "Security Operations": ["SIEM Monitoring (Splunk, Wazuh)", "IDS/IPS (Snort)", "Packet Capture Review (tcpdump, Wireshark)", "Alert Triage", "Syslog"],
        "Vulnerability": ["Vulnerability Assessment (Nessus, Nmap)", "Network Recon (Port Scanning)", "Patch Management", "Network Segmentation"],
        "Networking": ["TCP/IP", "DNS", "DHCP", "VPN", "Firewalls"], "Tools": ["Python", "Git", "JSON", "Ticket Queues (Zendesk, Jira Service Desk)"],
        "Professional Skills": ["Technical Documentation", "End-User Support"]}.items())]
    assert ad.category(term, skills, JDMatcher())[1] == label


def test_an_unknown_skill_still_gets_a_category():
    assert ad.category("Zorblax", MASTER["skills"], JDMatcher())[0] in {s["id"] for s in MASTER["skills"]}
    assert ad.category("Zorblax", [], JDMatcher()) == ("added", "Skills")


def test_added_skills_are_apart_from_the_approved_ones_and_count_as_lines(review):
    before, lines = review.approved(), review.lines()
    for g in review.gaps:
        g.added = True
    assert review.approved() == before and [x["term"] for x in review.added()] == ["Kubernetes", "Terraform"] and review.lines() >= lines
    review.gaps[0].term = "Kubernetes " * 60
    review.line_cap = review.lines(review.suggested_approved())
    assert review.over_cap()


# ------------------------------------------------------------------ the plan

def test_it_joins_as_a_regular_skill():
    plan = plan_with("Kubernetes")
    assert next(s for s in plan["skills"] if s["id"] == "sk5")["items"][-1] == "Kubernetes" and ad.names(plan) == ["Kubernetes"]
    assert MASTER == copy.deepcopy(MASTER) and "Kubernetes" not in json.dumps(MASTER)
    gone = ad.without(plan)
    assert "Kubernetes" not in json.dumps(gone) and "Kubernetes" in json.dumps(plan)
    assert "added_skills" not in ad.join(copy.deepcopy(made_run()["plan"]), [])


def test_a_category_that_was_left_out_comes_with_it():
    plan = copy.deepcopy(made_run()["plan"])
    plan["skills"] = []
    ad.join(plan, [{"term": "CI \u2013 CD", "group": "required", "sid": "sk5", "label": "Systems & Endpoint"}])
    assert plan["skills"] == [{"id": "sk5", "label": "Systems & Endpoint", "items": ["CI - CD"]}] and ad.without(plan)["skills"] == []


def test_nothing_but_the_skills_section_has_it():
    plan, plain = plan_with("Kubernetes"), plan_with()
    assert proofs(plan) == proofs(plain)
    assert resume_text(plan) == resume_text(plain) and "Kubernetes" not in resume_text(plan)


def test_fitting_never_drops_it(tmp_path):
    from resume_forge.fit import Fitter
    from resume_forge.selection import make_selection
    plan = {**plan_with("Kubernetes"), "selection": make_selection(MASTER, {}), "skills_approved": True, "summary": []}
    f = Fitter(plan, "A", tmp_path / "a.docx", tmp_path / "a.pdf", None, "off")
    assert ("sk5", "Kubernetes") in f.protected


# ------------------------------------------------------------------ job match

def matched(plan, cfg):  # noqa: F811
    return score_match(plan, MASTER, REQ, "A posting.", cfg)


def test_it_counts_as_the_skills_line_only(cfg):  # noqa: F811
    r = matched(plan_with("Kubernetes"), cfg)
    t = next(t for t in r.terms if t.term == "Kubernetes")
    assert (t.earned, t.kind) == (0.3, "skills")


def test_the_best_possible_score_stays_the_masters(cfg):  # noqa: F811
    plain, more = matched(plan_with(), cfg), matched(plan_with("Kubernetes", "Terraform"), cfg)
    assert more.ceiling == plain.ceiling and more.score > plain.score
    said = "\n".join(match_lines(more))
    assert "can be above" in said and "can be above" not in "\n".join(match_lines(plain))


# ------------------------------------------------------------------ the status

def test_plain_verified_means_everything_is_from_the_master():
    assert [ad.status("verified", n) for n in (0, 1, 2)] == ["Verified", "Verified, 1 skill added without proof", "Verified, 2 skills added without proof"]
    assert ad.status("unverified", 0) == "Unverified" and ad.status("unverified", 2) == "Unverified, 2 skills added without proof"


# ------------------------------------------------------------------ skills to learn

@pytest.fixture
def h(tmp_path):
    x = History(tmp_path / "h.db")
    yield x
    x.close()


def test_postings_are_counted_once_each_and_sorted(h):
    for term, posting in (("Terraform", "one"), ("Kubernetes", "one"), ("Kubernetes", "two  words"), ("kubernetes", "two\nwords")):
        h.learn(term, posting)
    assert [(x["term"], x["postings"], x["runs"]) for x in h.to_learn()] == [("Kubernetes", 2, []), ("Terraform", 1, [])]
    h.record_run(master=MASTER, jd_raw="three", requirements=REQ, plan=plan_with())
    h.record_run(master=MASTER, jd_raw="three", requirements=REQ, plan=plan_with())
    h.record_run(master=MASTER, jd_raw="two words", requirements=REQ, plan=plan_with("Kubernetes"))
    top = h.to_learn()[0]
    assert (top["term"], top["postings"], top["runs"]) == ("Kubernetes", 3, [3])
    assert h.run(3)["added"] == ["Kubernetes"] and [r["added"] for r in h.runs()] == [["Kubernetes"], [], []]
    h.unlearn(top["id"])
    assert [x["term"] for x in h.to_learn()] == ["Terraform"]
    with pytest.raises(LookupError):
        h.unlearn(top["id"])


def test_other_names_of_a_skill_are_the_same_skill(h):
    same = lambda t: ["Kubernetes", "K8s"] if t.lower() in ("kubernetes", "k8s") else [t]  # noqa: E731
    h.learn("Kubernetes", "one", same)
    h.learn("K8s", "two", same)
    assert [(x["term"], x["postings"]) for x in h.to_learn(same)] == [("Kubernetes", 2)]


# ------------------------------------------------------------------ the pages

@pytest.fixture
def step(loop_site, sample_jd):  # noqa: F811
    """(browser, fake AI, address of the Skills step) of a posting that asks for SPL, which the master does not have."""
    web, ai = loop_site
    ai.extraction["preferred_skills"].append("SPL")
    return web, ai, at_skills(web, sample_jd)


def press(web, url, **what):
    page = web.get(url).text
    r = web.post(url + "/missing", data={"skill": ticked(page), **what}, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return web.get(r.headers["location"]).text


def number(page, term="SPL"):
    return re.search(rf'name="add" value="(\d+)" aria-label="Add {term} to', page).group(1)


def tailored(web, url):
    web.post(url, data={"skill": ticked(web.get(url).text), "action": "continue"})
    assert wait(web, url)["state"] == "ready"
    return url.removesuffix("/skills")


def test_the_group_and_its_two_choices(step):
    web, _, url = step
    text = web.get(url).text
    p, said = Page(text), words(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    for part in ("Not in your master", "SPL", "Add to my learning list", "Add to resume", "Would go in"):
        assert part in said, part
    assert "never added" not in said and "without proof" not in said


def test_the_learning_list_alone_changes_nothing_on_the_resume(step):
    web, _, url = step
    page = press(web, url, learn=number(web.get(url).text))
    assert "On your learning list" in words(page) and "without proof" not in words(page)
    assert "Skills to learn" in words(web.get("/skills").text) and "SPL" in words(web.get("/skills").text)
    assert "Skills to learn (1)" in words(web.get("/").text)


def test_it_asks_the_first_time_only_and_keeps_the_ticks(step):
    web, ai, url = step
    page = web.get(url).text
    n, on = number(page), ticked(page)
    r = web.post(url + "/missing", data={"skill": on[1:], "add": n}, follow_redirects=False)
    asked = web.get(r.headers["location"]).text
    assert "This skill isn't in your master. Add it to this resume anyway?" in words(html.unescape(asked)) and "On this resume, without proof" not in words(asked)
    assert ticked(asked) == on[1:]
    r = web.post(url + "/missing", data={"sure": n}, follow_redirects=False)
    after = web.get(r.headers["location"]).text
    assert ticked(after) == on[1:] and "On this resume, without proof" in words(after) and "SPL" in words(web.get("/skills").text)
    off = press(web, url, off=n)
    assert "without proof" not in words(off) and "On your learning list" in words(off)
    assert "anyway?" not in words(press(web, url, add=n)) and "On this resume, without proof" in words(web.get(url).text)


def test_a_run_with_an_added_skill(step):
    web, ai, url = step
    n = number(web.get(url).text)
    press(web, url, add=n)
    press(web, url, sure=n)
    improved(web, tailored(web, url))
    job = url.removesuffix("/skills")
    status = "Verified 1 skill added without proof SPL"         # a pill, with the list inside
    for at in ("/", "/runs/1", job + "/export", job + "/review"):
        assert status in words(web.get(at).text), at
    report = words(web.get("/runs/1").text)
    assert "can be above" in report
    assert 'href="/runs/1"' in web.get("/skills").text and "without proof" in words(web.get("/skills").text)
    text = words(web.get("/runs/1/own-letter").text)
    assert "SPL" not in text.split("My resume:")[-1]


def test_the_ai_never_sees_it_and_nothing_else_changes(step, sample_jd, tmp_path):
    web, ai, url = step

    def run(url):
        before = len(ai.requests)
        improved(web, tailored(web, url))
        return [r["messages"] for r in ai.requests[before:]]
    plain = run(url)
    url = at_skills(web, sample_jd)
    n = number(web.get(url).text)
    press(web, url, add=n)
    press(web, url, sure=n)
    assert run(url) == plain and plain
    h = History(tmp_path / "history" / "history.db")
    one, two = h.run(1), h.run(2)
    h.close()
    assert ad.names(two["plan"]) == ["SPL"] and ad.without(two["plan"]) == one["plan"] and two["approved"] == one["approved"]
    assert two["scores"]["layer_a"] == one["scores"]["layer_a"] and two["scores"]["layer_b"]["ceiling"] == one["scores"]["layer_b"]["ceiling"]
    assert two["master_id"] == one["master_id"] and two["status"] == "verified"


def test_a_run_without_one_is_plainly_verified(step):
    web, _, url = step
    improved(web, tailored(web, url))
    said = words(web.get("/runs/1").text)
    assert "Verified" in said and "without proof" not in said and "without master proof" not in said


def test_retailoring_starts_without_it(step):
    web, _, url = step
    n = number(web.get(url).text)
    press(web, url, add=n)
    press(web, url, sure=n)
    improved(web, tailored(web, url))
    r = web.post("/runs/1/retailor", follow_redirects=False)
    assert wait(web, r.headers["location"])["state"] == "ready"
    text = words(web.get(re.match(r"/new/[\w-]+", r.headers["location"]).group() + "/skills").text)
    assert "On this resume, without proof" not in text and "On your learning list" in text


def test_copy_for_chat_leaves_it_out_and_keeps_it_for_the_run(step):
    web, _, url = step
    plain = web.post(url, data={"skill": ticked(web.get(url).text), "action": "chat"}, follow_redirects=False).headers["location"]
    block = lambda at: re.search(r"My resume.*|\"skills\".*", html.unescape(web.get(at).text), re.S)  # noqa: E731
    n = number(web.get(url).text)
    press(web, url, add=n)
    press(web, url, sure=n)
    more = web.post(url, data={"skill": ticked(web.get(url).text), "action": "chat"}, follow_redirects=False).headers["location"]
    strip = lambda at: re.search(r'<pre class="[^"]*copy[^"]*"[^>]*>(.*?)</pre>', web.get(at).text, re.S).group(1)  # noqa: E731
    assert strip(plain) == strip(more) and (block(plain) is None) == (block(more) is None)


@pytest.mark.parametrize("what", [{"add": "99"}, {"learn": "x"}, {"sure": "-1"}, {}])
def test_a_wrong_number_changes_nothing(step, what):
    web, _, url = step
    before = ticked(web.get(url).text)
    web.post(url + "/missing", data={"skill": before, **what})
    assert ticked(web.get(url).text) == before and "Skills to learn (" not in words(web.get("/").text)


def test_a_skill_is_taken_off_the_learning_list(step):
    web, _, url = step
    press(web, url, learn=number(web.get(url).text))
    at = re.search(r'action="(/skills/learn/\d+/remove)"', web.get("/skills").text).group(1)
    assert web.post(at, follow_redirects=False).headers["location"] == "/skills"
    assert "SPL" not in words(web.get("/skills").text) and web.post(at).status_code == 404


@pytest.mark.skipif(find_browser() is None, reason="needs Edge or Chrome")
def test_the_question_is_a_dialog(step, tmp_path):
    web, _, url = step
    t = Tab(web.app, tmp_path)
    added = "document.querySelector('#missing')?.textContent.includes('On this resume, without proof')"
    try:
        t.go(url)
        t.click("button[name=add]")
        t.until("!!document.querySelector('dialog:modal')")
        t.click("dialog [data-close]")
        t.until("location.search === ''")
        assert not t.js("!!document.querySelector('dialog[open]')") and not t.js(added)
        t.click("button[name=add]")
        t.until("!!document.querySelector('dialog:modal')")
        t.click("dialog button[name=sure]")
        t.until(added)
    finally:
        t.close()
