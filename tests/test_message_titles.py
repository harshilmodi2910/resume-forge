"""Job titles in letters and messages: only the title of the job whose bullets are cited, and the target
role's title only as the role you apply for. Made-up run; nothing is sent."""
from __future__ import annotations

import copy

import pytest

from resume_forge.messages import Inputs, Maker, Sentence
from test_messages import all_lines, ASK, MASTER, NESSUS, FakeAI, cfg, fails, made_run  # noqa: F401 (fixture)

ROLE = "Cyber Security Analyst"
# An opening that was once marked Proven. The job it cites was Network Analyst.
THE_BUG = ("As a Cyber Security Analyst I have monitored shop traffic in Wireshark and traced each slow "
           "video call to its cause.")
TRAFFIC = "Monitored shop traffic in Wireshark and traced each slow video call to its cause."
JOBS = [("Network Analyst", TRAFFIC), ("Web Developer", "Wrote Python scripts that parsed server logs."),
        ("Help Desk Intern", "Closed 30 tickets a month about VPN access.")]


@pytest.fixture
def make(cfg):  # noqa: F811
    def maker(role=ROLE, jobs=JOBS, **boxes):
        run, master = made_run(role=role), copy.deepcopy(MASTER)
        for n, (job, (title, text)) in enumerate(zip(master["experience"], jobs), 1):
            job.update(title=title, bullets=[{"id": f"exp{n}_b1", "text": text}])
        run["plan"] = {**run["plan"], "experience": master["experience"]}
        return Maker(run, master, Inputs("cover_letter", **boxes), cfg)
    return maker


def test_the_sentence_that_was_marked_proven_fails(make):
    m = make()
    said = fails(m, THE_BUG, "exp1_b1")
    assert "Cyber Security Analyst" in said and "Network Analyst" in said and "title" in said
    d = m.write(FakeAI((THE_BUG, "exp1_b1"), (ASK,)))
    assert not d.verified and "UNVERIFIED" in d.report()
    assert fails(m, THE_BUG.replace(ROLE, "Network Analyst"), "exp1_b1") == ""


@pytest.mark.parametrize("text", [
    "As a cyber security analyst, I monitored network traffic using Wireshark.",
    "As a cybersecurity analyst, I monitored network traffic using Wireshark.",
    "As a Security Analyst I monitored network traffic using Wireshark.",
    "I monitored network traffic using Wireshark as a Cyber Security Analyst.",
    "I was a Cyber Security Analyst and monitored network traffic using Wireshark.",
    "I'm a Cyber Security Analyst who monitored network traffic using Wireshark.",
    "In my Cyber Security Analyst role I monitored network traffic using Wireshark.",
    "In the Cyber Security Analyst role I monitored network traffic using Wireshark.",
    "During my time as the Cyber Security Analyst I monitored network traffic using Wireshark.",
    "As a Senior Network Analyst I monitored network traffic using Wireshark.",
    "As a Network Engineer I monitored network traffic using Wireshark.",
    "As a Web Developer I monitored network traffic using Wireshark."])
def test_a_title_you_did_not_have_in_that_job_fails(make, text):
    assert "title" in fails(make(), text, "exp1_b1")


def test_the_titles_of_the_cited_jobs_pass(make):
    m = make()
    for text, *ids in (("As a Network Analyst I monitored network traffic using Wireshark.", "exp1_b1"),
                       ("At my analyst job I monitored network traffic using Wireshark.", "exp1_b1"),
                       ("As a former web developer, I wrote Python scripts that parsed server logs.", "exp2_b1"),
                       ("As a Help Desk Intern I closed 30 tickets a month about VPN access.", "exp3_b1"),
                       ("I monitored network traffic as a Network Analyst, and wrote Python scripts as a Web Developer.",
                        "exp1_b1", "exp2_b1")):
        assert fails(m, text, *ids) == "", text


def test_a_title_covers_only_its_own_job(make):
    m = make()
    assert "title" in fails(m, "As a Network Analyst I monitored network traffic and wrote Python scripts that parsed server logs.",
                            "exp1_b1", "exp2_b1")
    assert "title" in fails(m, "As a Network Analyst I set up a home lab with Wazuh.", "proj1_b1")
    assert "title" in fails(m, "I worked as a Network Analyst.")


def test_intern_and_junior_cannot_be_dropped(make):
    m = make(jobs=[("Junior Security Analyst", TRAFFIC), JOBS[1], ("Network Engineer Intern", JOBS[2][1])])
    assert "title" in fails(m, "As a Security Analyst I monitored network traffic using Wireshark.", "exp1_b1")
    assert "title" in fails(m, "As a Network Engineer I closed 30 tickets a month about VPN access.", "exp3_b1")
    assert fails(m, "As a Junior Security Analyst I monitored network traffic using Wireshark.", "exp1_b1") == ""


def test_the_target_role_is_only_the_role_you_apply_for(make):
    m = make()
    for text in (f"I'm applying for the {ROLE} role at Example Harbor Services.", f"I am applying for the {ROLE} position.",
                 f"Could we talk about the {ROLE} opening?", f"I'd like to be considered as a {ROLE}."):
        assert fails(m, text) == "", text
    assert fails(m, f"I'm applying for the {ROLE} role, and at my {JOBS[0][0].lower()} job I monitored network traffic using Wireshark.", "exp1_b1") == ""
    assert "Cyber" in fails(m, "My Cyber Security work covers network traffic in Wireshark.", "exp1_b1")
    assert "title" in fails(m, f"As a {ROLE} applying for this role, I monitored network traffic using Wireshark.", "exp1_b1")


def test_the_same_title_as_the_target_role_still_needs_its_job(make):
    m = make(role="Network Analyst")
    assert fails(m, "As a Network Analyst I monitored network traffic using Wireshark.", "exp1_b1") == ""
    assert "title" in fails(m, "As a Network Analyst I wrote Python scripts that parsed server logs.", "exp2_b1")


def test_a_title_of_someone_else_comes_from_the_bullet_and_is_not_yours(make):
    m = make(jobs=[("Network Analyst", "Closed tickets with the Security Engineer on call."), *JOBS[1:]])
    assert fails(m, "As a Network Analyst, I closed tickets with the Security Engineer on call.", "exp1_b1") == ""
    assert "title" in fails(m, "As a Security Engineer I closed tickets.", "exp1_b1")


def test_your_box_can_give_a_title(make):
    m = make(anything="I volunteered as a Web Developer for a school.")
    assert fails(m, "I volunteered as a Web Developer for a school.", "anything") == ""


def test_your_own_sentence_gets_a_note_about_the_title(make):
    m = make()
    d = m.write(FakeAI((NESSUS, "exp1_b1"), (ASK,)))
    mine = [s for s in m.edited(d, f"{THE_BUG} {ASK}").sentences if s.by == "you"]
    assert any("title" in n and ROLE in n for n in mine[0].notes)
    right = m.edited(d, f"As a Web Developer I taught a class. {ASK}").sentences[0]
    assert right.by == "you" and not any("title" in n for n in right.notes)


def test_the_prompt_says_it(make):
    ai = FakeAI((ASK,))
    make().write(ai)
    assert "job title" in ai.calls[0]["messages"][0]["content"]
