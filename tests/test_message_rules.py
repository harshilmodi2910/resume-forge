"""The content rules of the five short types (docs/message_rules.md): what the AI gets, what code writes and
each new check. Made-up run and fake AI: nothing is sent."""
from __future__ import annotations

import json

import pytest

from resume_forge.matches import cert_short, find, for_subject, job_id, pick
from resume_forge.jdmatch import JDMatcher
from resume_forge.messages import Draft, Maker, Inputs, Sentence, degrees, earlier_of, signature_links, without_city
from resume_forge.rules import MESSAGE_BANNED
from test_messages import ASK, COMPANY, MASTER, NESSUS, ROLE, FakeAI, cfg, fails, made_run, make  # noqa: F401 (fixtures)

SHORT = ("cold_email", "connection_note", "linkedin_message", "referral_ask", "follow_up")
CERT = "I hold the CompTIA Security+ certification."
THANKS = "Thank you for your time."
WHO = f"I'm writing about the {ROLE} role at {COMPANY}."
LABS = {"company": COMPANY, "role_title": ROLE, "required_skills": ["Security+", "Kubernetes"], "preferred_skills": ["Wazuh"], "duties": []}
HEADER = {**MASTER, "header": [MASTER["header"][0], "Town | a@example.com | (555) 010-0100"], "header_links": [
    {"text": "GitHub", "url": "https://github.com/someone"}, {"text": "a@example.com", "url": "mailto:a@example.com"},
    {"text": "folio.example.com", "url": "https://folio.example.com/"},
    {"text": "LinkedIn", "url": "https://www.linkedin.com/in/someone/"}]}


def whole(maker, *rows):
    return maker.draft([Sentence(t, list(s), p) for p, t, *s in rows])


# ------------------------------------------------------------------ the matches

def test_required_first_then_certificates_and_jobs_before_labs(cfg):  # noqa: F811
    jm = JDMatcher.from_cfg(cfg)
    found = find(MASTER, {"required_skills": ["Kubernetes", "Wazuh", "Nessus", "Security+"], "preferred_skills": ["Wireshark"]}, jm)
    assert [(m.group, m.kind) for m in found] == [("required", "job"), ("required", "cert"), ("required", "lab"), ("preferred", "job")]
    assert {m.kind for m in pick(found)} == {"job", "cert"} and for_subject(pick(found)) == "Security+ and Nessus"


def test_weak_evidence_is_never_a_match(cfg):  # noqa: F811
    plan = {"experience": [{"title": "Analyst", "bullets": [{"id": "b1", "text": "Installed 50 endpoints for a school."}]}]}
    assert find(plan, {"required_skills": ["endpoint security"]}, JDMatcher.from_cfg(cfg)) == []


def test_one_bullet_is_picked_once(cfg):  # noqa: F811
    found = find(MASTER, {"required_skills": ["Nessus", "servers", "Wireshark"]}, JDMatcher.from_cfg(cfg))
    assert len({m.id for m in pick(found)}) == len(pick(found)) == 2


@pytest.mark.parametrize("line,short", [("CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2024", "Security+"),
                                        ("Microsoft Certified: Security, Compliance, and Identity Fundamentals (SC-900) | Microsoft", "SC-900")])
def test_the_short_name_of_a_certification(line, short):
    assert cert_short(line) == short


# ------------------------------------------------------------------ what is sent and what code writes

@pytest.mark.parametrize("kind", SHORT)
def test_the_ai_gets_the_matches_and_background_only(make, kind):  # noqa: F811
    p = make(kind).payload()
    assert "bullets" not in p and "requirements" not in p
    assert len(p["matches"]) == (1 if kind == "follow_up" else 2) and p["matches"][0]["id"] == "exp1_b2"
    assert [b["text"] for b in p["background"]] == [*MASTER["certifications"], *degrees(MASTER)]


def test_a_degree_keeps_its_school():
    assert degrees({"education": ["Master of Science in Security\tMay 2025", "Example University\tTown, VA", "BS in IT\tMay 2022"]}) == [
        "Master of Science in Security | May 2025 | School: Example University", "BS in IT | May 2022"]


@pytest.mark.parametrize("line,sent", [
    ("Example University\tTown, VA", "Example University"), ("Example University\tOld Town, Virginia", "Example University"),
    ("Example University\tTown, India", "Example University"), ("Example University\tTown, Region, India", "Example University"),
    ("Example University\tSmalltown", "Example University"), ("Example University, Town, VA", "Example University"),
    ("Example Tech, Town, VA, USA | May 2022", "Example Tech | May 2022"), ("Example University - Town, VA 22030", "Example University"),
    ("Example University (Town, VA)\tMay 2022", "Example University | May 2022"), ("Example University | Town, VA | May 2022", "Example University | May 2022"),
    ("Example University\tTown, VA | May 2022", "Example University | May 2022"), ("Example University\tTown, VA, May 2022", "Example University | May 2022"),
    ("BS in IT | Example Hall, Town, VA | May 2022", "BS in IT | Example Hall | May 2022"), ("Example Hall, Town, India", "Example Hall"),
    # nothing else goes
    ("University of Virginia\tMay 2022", "University of Virginia | May 2022"), ("Master of Science (MS) in IT\tGPA: 3.9 | May 2022", "Master of Science (MS) in IT | GPA: 3.9 | May 2022"),
    ("BS in Math, Physics\tMagna Cum Laude", "BS in Math, Physics | Magna Cum Laude"), ("Example University, Virginia", "Example University, Virginia"),
    ("Security, Compliance, and Identity Fundamentals (SC-900) | Microsoft - Issued Jan 2025", "Security, Compliance, and Identity Fundamentals (SC-900) | Microsoft - Issued Jan 2025"),
    ("Example Certificate | Example Institute, Town, VA - Issued Jan 2025", "Example Certificate | Example Institute - Issued Jan 2025")])
def test_the_city_is_left_out_and_nothing_else(line, sent):
    assert without_city(line) == sent


@pytest.mark.parametrize("kind", ["cover_letter", *SHORT])
def test_no_request_has_the_city_of_a_school_or_certificate(cfg, kind):  # noqa: F811
    master = {**MASTER, "education": ["Master of Science in Security\tMay 2025", "Example University\tQuietville, VA"],
              "certifications": ["Example Certificate | Example Institute, Quietville, VA - Issued Jan 2025"]}
    text = json.dumps(Maker(made_run(), master, Inputs(kind), cfg).payload())
    assert "Quietville" not in text and "School: Example University" in text and "May 2025" in text and "Issued Jan 2025" in text


def test_without_a_strong_match_only_the_background_is_sent(make):  # noqa: F811
    m = make(run=made_run(requirements={**LABS, "required_skills": ["Kubernetes"], "preferred_skills": []}))
    assert m.payload()["matches"] == [] and m.payload()["background"]
    assert m._subject() == f"{ROLE} at {COMPANY}" and "no such source" in fails(m, NESSUS, "exp1_b2")


def test_names_and_signature(cfg):  # noqa: F811
    def of(kind, **k):
        return Maker(made_run(), HEADER, Inputs(kind), cfg, **k).draft([Sentence(ASK, [])])
    first, full = HEADER["header"][0].split()[0], HEADER["header"][0]
    assert of("connection_note").closing == "" and of("linkedin_message").closing == first
    for kind in ("cold_email", "referral_ask", "follow_up"):
        assert of(kind).closing == f"Best regards,\n{full}\nlinkedin.com/in/someone\nfolio.example.com", kind
    assert signature_links({"header": ["A B", "x@example.com | example.com/in/ab | example.com/ab/portfolio"]}) == [
        "example.com/in/ab", "example.com/ab/portfolio"]


def test_a_follow_up_to_linkedin_stays_linkedin_and_uses_a_new_match(make):  # noqa: F811
    first = make("linkedin_message").draft([Sentence(NESSUS, ["exp1_b2"]), Sentence(ASK, [])])
    m = make("follow_up", earlier=earlier_of({"draft": first, "sent_on": "2026-12-20"}))
    d = m.draft([Sentence(ASK, [])])
    assert d.subject == "" and "\n" not in d.closing and d.linkedin and "exp1_b2" not in {x.id for x in m.matches} and m.matches
    again = make("follow_up", earlier=earlier_of({"draft": d, "sent_on": ""}))
    assert again.linkedin
    assert make("follow_up").draft([Sentence(ASK, [])]).subject.startswith("Following up")


@pytest.mark.parametrize("posting,number", [("Job ID: 12345", "Job ID 12345"), ("Requisition # R-0042.", "Requisition R-0042"),
                                            ("Req ID R123", "Requisition R123"), ("This position requires 3 years.", ""), ("Room 12", "")])
def test_the_postings_own_number(posting, number):
    assert job_id(posting) == number


def test_a_help_desk_posting_is_the_open_role(make):  # noqa: F811
    run = made_run(role="Help Desk Technician", jd_raw="Help Desk Technician. Requisition number: HD-778. Nessus.")
    m = make(run=run)
    d = whole(m, (1, f"I'm writing about the open role at {COMPANY}."), (1, NESSUS, "exp1_b2"), (2, ASK), (2, THANKS))
    assert d.verified, d.all_problems
    assert d.subject == f"The open role at {COMPANY} (Requisition HD-778): Nessus and Wireshark"
    import json
    assert "help desk" not in (json.dumps(m.payload()) + d.text + d.subject).lower()
    assert "Help Desk" in fails(m, f"I'm writing about the Help Desk Technician role at {COMPANY}.")
    assert "Help Desk" in fails(m, f"I'm applying for the helpdesk job at {COMPANY}.")


def test_a_past_help_desk_job_can_be_told(make):  # noqa: F811
    run = made_run()
    run["plan"] = {**run["plan"], "experience": [{"id": "exp1", "title": "Help Desk Analyst", "company": "", "bullets": [
        {"id": "exp1_b2", "text": "Scanned 90 servers with Nessus every quarter."}]}]}
    m = make(run=run)
    assert fails(m, "As a Help Desk Analyst, I scanned 90 servers with Nessus every quarter.", "exp1_b2") == ""
    assert "Help Desk" in fails(m, "I scanned 90 servers with Nessus and want the Help Desk role.", "exp1_b2")


# ------------------------------------------------------------------ one good message of each type

GOOD = {
    "cold_email": [(1, WHO), (1, CERT, "cert_1"), (2, NESSUS, "exp1_b2"), (3, "Could we have a quick chat about the role?"), (3, THANKS)],
    "connection_note": [(1, f"I'm applying for the {ROLE} role at {COMPANY}."), (1, "Could we connect?")],
    "linkedin_message": [(1, WHO), (1, NESSUS, "exp1_b2"), (2, "Are you the right person to ask about the role?"), (2, THANKS)],
    "referral_ask": [(1, "We met at a job fair.", "how"), (1, WHO), (2, NESSUS, "exp1_b2"),
                     (3, "Would you be willing to refer me?"), (3, "I completely understand if not, and thank you for your time.")],
    "follow_up": [(1, f"I sent my earlier message about the {ROLE} role on December 20, 2026.", "sent"), (1, NESSUS, "exp1_b2"),
                  (2, "Would you still be open to a quick chat?"), (2, THANKS)],
}
BAD = [("Thank you for your time!", "exclamation"), ("Could we talk this week?", "word for time"), ("I passed the exam recently.", "word for time"),
       ("I'm a detail-oriented analyst.", "adjective"), ("I am a hardworking and careful person.", "adjective"), ("I'm a fast learner.", "adjective"),
       ("I'm writing about the Help Desk role.", "Help Desk"), ("I hope this email finds you well.", "banned"),
       ("Could we touch base about the role?", "banned"), ("My work aligns with the role.", "banned")]


def of_kind(make, kind):  # noqa: F811
    boxes = {"how": "Met at a job fair"} if kind == "referral_ask" else {}
    earlier = {"text": "Hello there.", "sent_on": "2026-12-20", "linkedin": False, "used": set()} if kind == "follow_up" else None
    return make(kind, earlier=earlier, **boxes)


@pytest.mark.parametrize("kind", SHORT)
def test_a_good_message_passes(make, kind):  # noqa: F811
    d = whole(of_kind(make, kind), *GOOD[kind])
    assert d.verified, d.all_problems
    assert not any("ask" in n or "thank" in n or "is used in" in n for n in d.style_notes), d.style_notes


@pytest.mark.parametrize("kind", SHORT)
@pytest.mark.parametrize("text,why", BAD)
def test_each_new_check_fails_a_message(make, kind, text, why):  # noqa: F811
    d = whole(of_kind(make, kind), *GOOD[kind], (3, text))
    assert not d.verified and any(why in p for p in d.sentences[-1].problems), d.sentences[-1].problems


@pytest.mark.parametrize("kind", SHORT)
def test_two_asks_or_none_is_only_a_note(make, kind):  # noqa: F811
    rows = GOOD[kind]
    end = len(rows) - (kind != "connection_note")                   # before the thank-you
    two = whole(of_kind(make, kind), *rows[:end], (3, "Could you tell me who I should talk to?"), *rows[end:])
    assert two.verified and any("2 asks" in n for n in two.style_notes), (two.all_problems, two.style_notes)
    none = whole(of_kind(make, kind), (1, NESSUS, "exp1_b2"))
    assert none.verified and "no clear ask" in none.style_notes


@pytest.mark.parametrize("phrase", MESSAGE_BANNED)
def test_every_banned_phrase(make, phrase):  # noqa: F811
    assert "banned" in fails(make(), f"{phrase} about the role.")


def test_a_banned_word_passes_where_its_source_has_it(make):  # noqa: F811
    run = made_run()
    run["plan"] = {**run["plan"], "experience": [{"id": "exp1", "title": "Analyst", "company": "", "bullets": [
        {"id": "exp1_b2", "text": "Ran dynamic analysis of 12 files with Nessus."}]}]}
    m = make(run=run)
    assert fails(m, "As an analyst, I ran dynamic analysis of 12 files with Nessus.", "exp1_b2") == ""
    assert "banned" in fails(m, "I want to join a dynamic team.")
    assert "banned" not in fails(make(run=made_run(company="Dynamic Harbor")), f"I'm writing about the {ROLE} role at Dynamic Harbor.")


def test_your_own_edits_follow_the_new_checks(make):  # noqa: F811
    m = make()
    d = whole(m, *GOOD["cold_email"])
    e = m.edited(d, d.body + " Can we talk this week? I'm hardworking!")
    said = " ".join(e.all_problems)
    assert "word for time" in said and "adjective" in said and "exclamation" in said


def test_the_ask_holds_no_fact_but_ordinary_words_pass(make):  # noqa: F811
    m = make("referral_ask")
    assert "the ask holds a fact" in fails(m, "I scanned 90 servers with Nessus, so could we talk?", "exp1_b2")
    assert "15" in fails(m, "Do you have 15 minutes?")
    for text in ("Would you be comfortable sharing a pointer to the right contact on the team?", "No pressure if you are busy, and thanks for your help.",
                 "Would you be willing to pass my resume along?", "Is this the right team for the role?"):
        assert fails(m, text) == "", text


def test_boxes_want_one_sentence_each(make):  # noqa: F811
    m = make(why_company="Your port security work", how="Met at a job fair")
    d = whole(m, *GOOD["cold_email"])
    assert sum("is used in 0 sentences" in n for n in d.style_notes) == 2 and d.verified
    assert not any("How you know" in n for n in whole(m, (1, "We met at a job fair.", "how"), *GOOD["cold_email"]).style_notes)


def test_a_degree_still_to_come_is_not_finished(cfg):  # noqa: F811
    m = Maker(made_run(), {**MASTER, "education": ["Master of Science in Security\tDec 2099"]}, Inputs("cold_email"), cfg)
    assert "still to come" in fails(m, "I earned a Master of Science in Security.", "degree_1")
    assert fails(m, "I'm a graduate student in security, finishing in Dec 2099.", "degree_1") == ""


def test_a_job_and_a_certificate_in_one_sentence(make):  # noqa: F811
    m = make(run=made_run(requirements={**LABS, "required_skills": ["Security+", "Nessus"]}))
    assert fails(m, "I hold CompTIA Security+, and at [job 1] I scanned 90 servers with Nessus every quarter.", "cert_1", "exp1_b2") == ""


def test_the_link_in_a_note_and_the_limit(make):  # noqa: F811
    d = make("connection_note").draft([Sentence("x" * 295, [], by="you")])
    assert d.too_long and not d.verified


def test_the_ai_writes_no_name_subject_or_link(make):  # noqa: F811
    ai = FakeAI((WHO,), (ASK,))
    for kind in SHORT:
        make(kind).write(ai)
        said = ai.calls[-1]["messages"][0]["content"]
        assert "Do not write a greeting, a sign-off, a subject or anyone's name" in said and "no links" in said and "touch base" in said
    assert isinstance(make().write(ai), Draft)


def test_a_title_alone_needs_no_supervision_wording_but_the_work_does(make):  # noqa: F811
    """Found with real AI: a first sentence that tells no work was marked as hiding the supervision."""
    run = made_run()
    run["plan"] = {**run["plan"], "experience": [{"id": "exp1", "title": "Junior Security Analyst", "company": "", "bullets": [
        {"id": "exp1_b2", "text": "Monitored Nessus dashboards and triaged alerts under the supervision of senior analysts."}]}]}
    m = make(run=run)
    assert fails(m, f"I am a Junior Security Analyst writing about the {ROLE} role at {COMPANY}.", "exp1_b2") == ""
    for text in ("I am a Junior Security Analyst who triaged alerts.", "As a Junior Security Analyst, I monitored Nessus dashboards."):
        assert "ownership" in fails(m, text, "exp1_b2"), text
    assert fails(m, "As a Junior Security Analyst, I triaged alerts under the supervision of senior analysts.", "exp1_b2") == ""


def test_asks_that_real_ai_wrote(make):  # noqa: F811
    m = make("referral_ask")
    assert fails(m, "If you feel comfortable doing so, would you be willing to submit a referral for me for this position?") == ""
    assert fails(m, "Would you be open to submitting an internal referral regarding this opportunity?") == ""
    assert fails(m, "I would appreciate any guidance you can provide.") == ""
    assert fails(m, "I appreciate any help you can provide.") == ""
    assert "praise" in fails(m, "I appreciate your company.") and "praise" in fails(m, "I admire this role, could we talk?")
    assert "no clear ask" not in make("connection_note").draft([Sentence("I would like to connect here.", [])]).style_notes


def test_a_finished_degree_is_not_still_going_on(cfg):  # noqa: F811
    """Found with real AI: "I am completing a Master of Science", with a date that has passed."""
    m = Maker(made_run(), {**MASTER, "education": ["Master of Science in Security\tMay 2020"]}, Inputs("cold_email"), cfg)
    for text in ("I am completing a Master of Science in Security.", "I'm a graduate student in security."):
        assert "still studying" in fails(m, text, "degree_1"), text
    assert fails(m, "I hold a Master of Science in Security.", "degree_1") == ""
    assert m.payload()["background"][-1]["finished"] is True


def test_the_month_a_degree_ends_is_left_open():
    from datetime import date

    from resume_forge.messages import _finished
    now = date.today()
    assert _finished(f"MS in Security | {now:%b} {now.year}") is None and _finished(f"MS | {now:%b} {now.year + 1}") is False
    assert _finished(f"MS | {now:%b} {now.year - 1}") is True and _finished("MS") is None


def test_the_readers_role_is_not_how_you_know_them(make):  # noqa: F811
    m = make(to_role="SOC manager", how="Met at a job fair")
    assert "know the reader" in fails(m, "I know you as the SOC manager.", "to_role")
    assert "know the reader" not in fails(m, "I know you from a job fair.", "how")


def test_a_resume_summary_gets_a_note_and_linkedin_is_a_plain_word(make):  # noqa: F811
    d = whole(make("connection_note"), (1, CERT, "cert_1"), (1, "I hold a degree.", "degree_1"), (1, NESSUS, "exp1_b2", "exp1_b1"),
              (1, "May we connect here on LinkedIn?"))
    assert any("4 facts" in n for n in d.style_notes) and d.sentences[-1].problems == []


def test_the_readers_role_is_marked_as_not_for_the_text(make):  # noqa: F811
    note = make(to_role="SOC manager").payload()["notes"][0]
    assert note["id"] == "to_role" and "do not write it" in note["use"]
    assert make("cover_letter", to_role="SOC manager").payload()["notes"] == []            # not one of its three boxes


# ------------------------------------------------------------------ the first word of a sentence

SECURITY = "Alongside my degree, I hold CompTIA Security+."        # from the first real answer of an AI chat


@pytest.mark.parametrize("text", [
    SECURITY, "Also, I hold CompTIA Security+.", "With my degree, I hold CompTIA Security+.", "As well as my degree, I hold CompTIA Security+.",
    "In addition to my degree, I hold CompTIA Security+.", "Additionally, I hold CompTIA Security+.", "I hold CompTIA Security+ alongside my degree.",
    "Besides my degree, I hold CompTIA Security+.", "Together with my degree, I hold CompTIA Security+."])
@pytest.mark.parametrize("kind", ["cover_letter", "cold_email"])
def test_connecting_words_need_no_source(make, kind, text):  # noqa: F811
    assert fails(make(kind), text, "cert_1", "degree_1") == ""


def test_the_sentence_passes_in_an_answer_from_a_chat(cfg):  # noqa: F811
    m = Maker(made_run(), MASTER, Inputs("cover_letter"), cfg, wide=True)
    draft, _ = m.pasted([{"paragraph": 1, "text": SECURITY, "sources": ["degree_1", "cert_1"]}])
    assert not draft.sentences[0].problems


def test_a_capital_at_the_start_does_not_make_a_name(make):  # noqa: F811
    assert "ames not in" not in fails(make("cover_letter"), "Paired with my degree, I hold CompTIA Security+.", "cert_1", "degree_1")


@pytest.mark.parametrize("text,name", [
    ("Splunk and CompTIA Security+ are what I hold.", "Splunk"), ("Alongside Kubernetes, I hold CompTIA Security+.", "Kubernetes"),
    ("CrowdStrike and CompTIA Security+ are what I hold.", "CrowdStrike"), ("Amazon Web Services and CompTIA Security+ are what I hold.", "Web")])
def test_a_real_name_at_the_start_still_needs_a_source(make, text, name):  # noqa: F811
    assert name in fails(make("cover_letter"), text, "cert_1")


def test_a_posting_term_at_the_start_still_needs_a_source(cfg):  # noqa: F811
    run = made_run(requirements={**LABS, "required_skills": ["Kubernetes", "Security+"]})
    assert "Kubernetes" in fails(Maker(run, MASTER, Inputs("cover_letter"), cfg), "Kubernetes and CompTIA Security+ are what I hold.", "cert_1")
