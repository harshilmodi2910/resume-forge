"""The content rules of the cover letter (docs/cover_letter_rules.md): what the AI gets, what code adds and each
check. Made-up run, posting and profile, and a fake AI: nothing is sent."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from resume_forge.messages import Inputs, Maker, Sentence, degrees
from resume_forge.rules import frameworks_in
from test_messages import MASTER, FakeAI, cfg, fails  # noqa: F401 (fixture)

COMPANY, ROLE = "Example Harbor Services", "SOC Analyst I"
BOX = "You run a security operations center for county hospitals."
JOB = {"id": "exp1", "title": "Junior Security Analyst", "company": "Example Networks", "dates": "Jun 2023 - Present", "bullets": [
    {"id": "exp1_b1", "text": "Scanned 90 servers with Nessus every quarter, ranked the open findings by severity and tracked each patch in Jira."},
    {"id": "exp1_b2", "text": "Repeated Nessus scans after each patch window and recorded which findings were closed."},
    {"id": "exp1_b3", "text": "Reviewed firewall rules for 12 office sites under senior supervision and noted unused entries."}]}
OLD = {"id": "exp2", "title": "Network Technician", "company": "Example Library", "dates": "Aug 2021 - May 2023", "bullets": [
    {"id": "exp2_b1", "text": "Captured packets in Wireshark to trace slow connections and wrote a short summary of each case."}]}
LAB = {"id": "proj1", "name": "Detection Home Lab | Wazuh, Sysmon", "selected": True, "bullets": [
    {"id": "proj1_b1", "text": "Set up a home lab in which Wazuh reads the Sysmon events from 2 old laptops."},
    {"id": "proj1_b2", "text": "Ran 10 Atomic Red Team tests and wrote a Wazuh detection rule for each one."}]}
POSTING = "SOC Analyst I\nLocation: Herndon, VA\nReview alerts. Nessus, Wireshark, Wazuh and PCI DSS."


def made(jobs=(JOB, OLD), projects=(LAB,), posting=POSTING, **req) -> dict:
    return {"id": 1, "status": "verified", "company": COMPANY, "role": ROLE, "jd_raw": posting,
            "plan": {"header": MASTER["header"], "experience": list(jobs), "projects": list(projects), "certifications": ["CompTIA Security+"],
                     "education": MASTER["education"]},
            "requirements": {"company": COMPANY, "role_title": ROLE, "required_skills": ["Nessus", "Wireshark", "Kubernetes"],
                             "preferred_skills": ["Wazuh"], "duties": ["Review security alerts and write a summary of each case"], **req}}


@pytest.fixture
def letter(cfg):  # noqa: F811
    def maker(run=None, master=None, profile="", **boxes):
        Path("mine.yaml").write_text(profile, encoding="utf-8")
        run = run or made()
        own = {**MASTER, "experience": run["plan"]["experience"], "projects": run["plan"]["projects"], **(master or {})}
        return Maker(run, own, Inputs("cover_letter", **boxes), {**cfg, "profile_file": "mine.yaml"})
    return maker


def whole(maker, *rows):
    return maker.draft([Sentence(t, list(s), p) for p, t, *s in rows])


OPEN = (1, "I'm currently a Junior Security Analyst, and I'm applying for the SOC Analyst I role at Example Harbor Services.", "exp1_b1")
HOOK = (1, "You run a security operations center for county hospitals, so the review of security alerts is a clear priority in this position.", "why_company", "duty_1")
ASK = (5, "Could we set up a time to talk about the role?")
THANKS = (5, "Thank you for your time.")
FULL = [
    OPEN, HOOK,
    (2, "Your posting asks for Nessus, and I use that tool every quarter at [job 1].", "need_1", "exp1_b1"),
    (2, "There, I scanned 90 servers, ranked the open findings by severity and tracked each patch in Jira, for each of the 90 servers and after every quarter, so that nothing on the list "
        "was left without a next step.", "exp1_b1"),
    (2, "As a Junior Security Analyst, I also repeated the Nessus scans after each patch window and recorded which findings were closed.", "exp1_b2"),
    (3, "Another need in your posting is Wireshark.", "need_2"),
    (3, "At [job 2], I captured packets in Wireshark to trace slow connections.", "exp2_b1"),
    (3, "As a Network Technician, I also wrote a short summary of each case, slow or not, and your posting asks for the same after the review of "
        "security alerts, so this duty is not new to me.", "exp2_b1", "duty_1"),
    (3, "Outside of work, I set up a home lab in which Wazuh reads the Sysmon events from 2 old laptops.", "proj1_b1"),
    (3, "In the same lab I ran 10 Atomic Red Team tests and wrote a Wazuh detection rule for each one, which gave me practice with the kind of "
        "tool that your posting names.", "proj1_b2", "need_4"),
    (4, "My degree and the CompTIA Security+ certification both support the work of this role.", "degree_1", "cert_1"),
    (4, "I want to grow into incident response over the next few years, and this position is the right place to start.", "why_role"),
    ASK, THANKS]
BOTH = {"why_company": BOX, "why_role": "I want to grow into incident response over the next few years, and this is the right place to start."}


# ------------------------------------------------------------------ what is picked and sent

def test_matches_are_the_strongest_with_a_second_bullet_of_the_same_work(letter):
    m = letter()
    assert [x.id for x in m.matches] == ["exp1_b1", "exp2_b1", "proj1_b1"]
    assert [x.more[0] if x.more else "" for x in m.matches] == ["exp1_b2", "", "proj1_b2"]
    assert "exp1_b3" not in m.sources


def test_one_required_certification_stands_beside_the_job(letter):
    m = letter(made(required_skills=["Security+", "Nessus", "Wireshark"]), master={"certifications": ["CompTIA Security+", "CompTIA Network+"]})
    assert [x.kind for x in m.matches].count("cert") == 1 and "exp1_b1" in [x.id for x in m.matches]


def test_a_framework_in_the_posting_makes_the_match_stronger(letter):
    old = {**OLD, "bullets": [{"id": "exp2_b1", "text": "Collected access logs as evidence for a PCI DSS review."},
                              {"id": "exp2_b2", "text": "Captured packets in Wireshark to trace slow connections."}]}
    run = made(jobs=(JOB, old), projects=(), required_skills=["Nessus", "Wireshark", "PCI DSS"], preferred_skills=[])
    assert [x.id for x in letter(run).matches][0] == "exp2_b1"


def test_only_the_picked_lines_and_the_read_requirements_are_sent(letter):
    m = letter(profile="locations: [Northern Virginia]\nwilling_to_relocate: true\nwork_setup: [hybrid]\n", to_name="Dana Whitlock",
               to_role="SOC manager", how="Met at a job fair", why_role="I like log work.")
    ai = FakeAI(*[(t, *s) for _, t, *s in FULL])
    d = m.write(ai)
    sent = "\n".join(x["content"] for c in ai.calls for x in c["messages"])
    assert not any(x in json.dumps(m.payload()).lower() for x in ("relocat", "on site", "locations"))
    for private in ("Herndon", "Northern Virginia", "hybrid", "on site in", "Dana", "SOC manager", "job fair", "Example Networks",
                    "Example Library", "Rivera", "firewall rules", "Location:"):
        assert private.lower() not in sent.lower(), private
    p = m.payload()
    assert {x["id"]: x["kind"] for x in p["posting"]} == {"need_1": "required", "need_2": "required", "need_3": "required", "need_4": "preferred",
                                                          "duty_1": "duty"}
    assert "bullets" not in p and [x["id"] for x in p["notes"]] == ["why_role"] and "words" in p["length"]
    assert any(s.by == "profile" for s in d.sentences)


def test_a_current_job_leads_even_if_no_match_is_from_it(letter):
    m = letter(made(required_skills=["Wireshark"], preferred_skills=[]))
    assert m.opener()[0] == "I'm currently a Junior Security Analyst" and m.sources["job_now"].kind == "job"
    assert fails(m, "I'm currently a Junior Security Analyst, and I'm applying for the SOC Analyst I role.", "job_now") == ""
    assert "Example Networks" not in json.dumps(m.payload())
    assert "list its id job_now in `sources`" in m.system


def test_a_recent_degree_leads_without_a_current_job_in_the_masters_words(letter):
    from datetime import date
    now = f"{date.today():%b %Y}"
    m = letter(made(jobs=(OLD,)), master={"education": [f"Master of Science (MS) in Example Security\t{now}"]})
    assert m.opener()[0] == "I recently finished my Master of Science in Example Security"
    assert "I recently finished my Master of Science in Example Security" in m.system


# ------------------------------------------------------------------ a whole letter

def test_a_full_letter_passes_every_check(letter):
    d = whole(letter(**BOTH), *FULL)
    assert d.verified, d.all_problems
    assert d.style_notes == [] and all(n.startswith("words not in") for s in d.sentences for n in s.notes)


def without(*gone):
    return [r for r in FULL if r not in gone]


@pytest.mark.parametrize("rows,note", [
    (FULL[:2] + FULL[-2:], "words; the aim is 275 to 375"),
    ([(1, *r[1:]) for r in FULL], "1 paragraph; the aim is 4 or 5"),
    (without(HOOK), "\"Why this company\" is not used"),
    (without(HOOK), "the opening has no hook"),
    (without(FULL[-3]), "\"Why this role\" is not used"),
    (without(ASK), "no clear ask"),
    (without(THANKS), "no thank-you"),
    ([*FULL[:-2], ASK, (5, "Could we also talk about the team?"), THANKS], "2 asks"),
    ([r for r in FULL if not {"exp2_b1", "proj1_b1", "proj1_b2"} & set(r)], "1 matched requirement"),
    ([OPEN, (1, BOX, "why_company"), *FULL[2:]], None),
    ([OPEN, (1, BOX, "why_company"), (2, "There, I scanned 90 servers with Nessus.", "exp1_b1"), *FULL[4:]], "not tied to the role"),
    ([OPEN, HOOK, (2, "As a Junior Security Analyst, I scanned 90 servers with Nessus.", "exp1_b1"), *FULL[4:]],
     "Junior Security Analyst is named in two sentences in a row"),
    ([*FULL[:6], (3, "At [job 2], I captured packets in Wireshark.", "exp2_b1"), (3, "At [job 2], I wrote a short summary of each case.", "exp2_b1"),
      *FULL[7:]], "Example Library is named in two sentences in a row"),
    ([*FULL[:2], (2, "I'm applying to Example Harbor Services for the SOC Analyst I role."), (2, "The SOC Analyst I role asks for Nessus.", "need_1"),
      *FULL[2:]], "SOC Analyst I is named in two sentences in a row"),
    ([(1, "I'm currently a Junior Security Analyst, and I'm applying for a role at Example Harbor Services.", "exp1_b1"), *FULL[1:]],
     "the opening does not name the role"),
    ([(1, "I'm currently a Junior Security Analyst, and I'm applying for the SOC Analyst I role.", "exp1_b1"), *FULL[1:]], "does not name the company"),
    ([(1, "I'm currently a Junior Security Analyst.", "exp1_b1"), *FULL[1:]], "does not name the role or the company"),
    ([*FULL[:4], (2, "As a Junior Security Analyst, I ranked the open findings by severity and tracked each patch.", "exp1_b1"), *FULL[4:]],
     "tells the same bullet twice: Scanned 90 servers"),
    ([*FULL[:5], (2, "That is what careful work means."), *FULL[5:]], "reads like a moral"),
    ([*FULL[:5], (2, "At [job 1], I not only scanned 90 servers with Nessus but also ranked the open findings by severity.", "exp1_b1"), *FULL[5:]],
     "not just X, but Y"),
])
def test_style_is_only_noted(letter, rows, note):
    d = whole(letter(**BOTH), *rows)
    found = [x for x in d.style_notes if note and note in x]
    assert found or note is None, d.style_notes
    if note is None:
        assert not any("not tied" in x for x in d.style_notes), d.style_notes
    assert not any(note and note in p for p in d.all_problems)


def test_two_parts_of_one_bullet_are_not_the_same_told_twice(letter):
    d = whole(letter(), (2, "At [job 1], I scanned 90 servers with Nessus every quarter.", "exp1_b1"),
              (2, "There, I also ranked the open findings by severity and tracked each patch in Jira.", "exp1_b1"))
    assert not any("twice" in x for x in d.style_notes), d.style_notes
    assert "Tell each fact once" in letter().system


def test_after_the_ask_comes_only_the_thank_you(letter):
    d = whole(letter(**BOTH), *FULL[:-1], (5, "I have the CompTIA Security+ certification.", "cert_1"), THANKS)
    assert "comes after the ask" in " ".join(d.all_problems)


# ------------------------------------------------------------------ truth

@pytest.mark.parametrize("text,sources,why", [
    ("I have worked with Kubernetes.", ["need_3"], "Kubernetes"),
    ("At [job 1], I scanned 90 servers with Nessus, which included Kubernetes clusters.", ["exp1_b1", "need_3"], "Kubernetes"),
    ("At [job 1], I scanned 90 servers with Nessus and Kubernetes for the role.", ["exp1_b1", "need_3"], "Kubernetes"),
    ("The posting asks for Splunk.", ["need_1"], "Splunk"),
    ("Example Harbor Services has a growing team that needs Nessus.", ["need_1"], "growing"),
    ("Example Harbor Services is a leader in Nessus.", ["need_1"], "leader"),
    ("At [job 1], I repeated the Nessus scans for a PCI DSS review.", ["exp1_b2"], "PCI DSS"),
    ("Your posting names PCI DSS, and I have worked with it.", ["need_5"], "PCI DSS"),
    ("Your posting asks for PCI DSS.", ["need_5"], "framework"),
    ("I leverage Nessus to scan 90 servers at [job 1].", ["exp1_b1"], "leverage"),
    ("I am writing to apply for the SOC Analyst I role.", [], "I am writing to"),
    ("I'm writing to apply for the SOC Analyst I role at Example Harbor Services.", [], "writing to"),
    ("Your prestigious company runs a security operations center for county hospitals.", ["why_company"], "prestigious"),
    ("At [job 1], I scanned 90 servers with Nessus \u2014 every quarter.", ["exp1_b1"], "dash"),
    ("At [job 1], I scanned 90 servers with Nessus!", ["exp1_b1"], "exclamation"),
    ("I will reduce the open findings on your servers.", ["exp1_b1"], "promise"),
    ("I would help your team close findings faster.", ["exp1_b1"], "promise"),
    ("At [job 2], I am tracing slow connections in Wireshark.", ["exp2_b1"], "present tense"),
    ("I'm currently a Network Technician.", ["exp2_b1"], "past tense"),
    ("As a Senior Analyst, I scanned 90 servers with Nessus.", ["exp1_b1"], "job title"),
    ("I scanned 90 servers with Nessus every quarter.", ["exp1_b1"], "in which job"),
    ("In that role, I scanned 90 servers with Nessus.", ["exp1_b1"], "could mean the job you want"),
    ("I am interested in this role.", [], "interested"),
])
def test_what_makes_a_letter_unverified(letter, text, sources, why):
    m = letter(made(required_skills=["Nessus", "Wireshark", "Kubernetes"], preferred_skills=["Wazuh", "PCI DSS"]), why_company=BOX)
    assert why in fails(m, text, *sources)


def test_supervision_stays(letter):
    m = letter(made(jobs=({**JOB, "bullets": JOB["bullets"][2:]}, OLD), required_skills=["firewall", "Wireshark"]))
    assert "supervision" in fails(m, "At [job 1], I reviewed firewall rules for 12 office sites.", "exp1_b3")
    assert "word for word" in fails(m, "At [job 1], I reviewed firewall rules for 12 office sites under supervision.", "exp1_b3")
    assert fails(m, "At [job 1], I reviewed firewall rules for 12 office sites under senior supervision.", "exp1_b3") == ""


def test_a_framework_in_my_sources_may_be_named_without_the_posting(letter):
    job = {**JOB, "bullets": [{"id": "exp1_b1", "text": "Mapped Nessus findings to NIST CSF and HIPAA controls."}]}
    m = letter(made(jobs=(job, OLD)))
    assert "HIPAA" not in POSTING and fails(m, "At [job 1], I mapped Nessus findings to NIST CSF and HIPAA controls.", "exp1_b1") == ""


@pytest.mark.parametrize("text,names", [
    ("PCI-DSS, SOX and ISO/IEC 27001", ["PCI DSS", "SOX", "ISO 27001"]), ("FedRAMP or Fedramp, SOC 2 Type II, NIST SP 800-61", ["FedRAMP", "SOC 2", "NIST"]),
    ("A SOC analyst in a hitech firm", []), ("HIPAA HITECH ITAR CMMC FISMA GDPR GLBA NERC CIP CJIS FERPA", 
     ["HIPAA", "HITECH", "ITAR", "CMMC", "FISMA", "GDPR", "GLBA", "NERC CIP", "CJIS", "FERPA"])])
def test_the_frameworks_that_are_known(text, names):
    assert sorted(frameworks_in(text)) == sorted(names)


@pytest.mark.parametrize("before,ok", [
    ((2, "At [job 1], I scanned 90 servers with Nessus.", "exp1_b1"), True),
    ((2, "As a Junior Security Analyst, I scanned 90 servers with Nessus.", "exp1_b1"), True),
    ((2, "At [job 2], I captured packets in Wireshark.", "exp2_b1"), False),
    ((2, "Your posting asks for Nessus.", "need_1"), False)])
def test_there_needs_the_job_in_the_sentence_before(letter, before, ok):
    d = whole(letter(), before, (2, "There, I also recorded which findings were closed.", "exp1_b2"))
    assert (d.sentences[1].problems == []) is ok, d.sentences[1].problems
    third = whole(letter(), (2, "At [job 1], I scanned 90 servers with Nessus.", "exp1_b1"), (2, "The posting asks for that.", "need_1"),
                  (2, "There, I also recorded which findings were closed.", "exp1_b2"))
    assert third.sentences[2].problems


# ------------------------------------------------------------------ the logistics sentence

LOCAL = "locations: [Northern Virginia]\n"
MOVE = "willing_to_relocate: true\nrelocate_within: [United States]\n"


@pytest.mark.parametrize("where,profile,said", [
    ("Location: Herndon, VA", LOCAL, "I can work on site in Herndon, VA."),
    ("Location: Reston, VA (Hybrid)", "locations: [Washington DC metro]", "I can work on site in Reston, VA."),
    ("Location: Austin, TX", LOCAL + MOVE, "I am open to relocating to Austin, TX for this role."),
    ("Location: Austin, TX", LOCAL, ""), ("Location: Austin, TX", "", ""), ("Location: Toronto, Canada", MOVE, ""),
    ("Location: Remote", MOVE, ""), ("Location: Remote, must live in Virginia", LOCAL, ""), ("Location: United States", MOVE, ""),
    ("Location: Springfield", MOVE, ""), ("No place is named.", LOCAL + MOVE, ""),
    ("Location: Austin, TX or Herndon, VA", LOCAL + MOVE, "I can work on site in Herndon, VA."),
    ("Location: Herndon, VA", LOCAL + "work_setup: [remote]", "")])
def test_the_logistics_sentence(letter, where, profile, said):
    d = letter(made(posting=f"SOC Analyst I\n{where}\nNessus."), profile=profile).write(FakeAI(*[(t, *s) for _, t, *s in FULL]))
    assert " ".join(s.text for s in d.sentences if s.by == "profile") == said


@pytest.mark.parametrize("box,there", [("I live in Reston and can start in May.", False), ("I can relocate on my own.", False),
                                       ("I can commute to your office.", False), ("I can start in May.", True)])
def test_no_logistics_sentence_if_my_box_covers_it(letter, box, there):
    d = letter(profile=LOCAL, anything=box).write(FakeAI(*[(t, *s) for _, t, *s in FULL]))
    assert any(s.by == "profile" for s in d.sentences) is there


def test_the_logistics_sentence_ends_the_fit_paragraph_and_survives_edits(letter):
    m = letter(profile=LOCAL, **BOTH)

    class Rows(FakeAI):
        def create(self, **kw):
            out = super().create(**kw)
            out.choices[0].message.content = json.dumps({"sentences": [{"paragraph": p, "text": t, "sources": s} for p, t, *s in FULL]})
            return out
    d = m.write(Rows(("x",)))
    assert d.verified, d.all_problems
    at = next(i for i, s in enumerate(d.sentences) if s.by == "profile")
    assert (d.sentences[at].paragraph, d.sentences[at + 1].text) == (4, ASK[1]) and d.sources["profile"].kind == "profile"
    assert "from your profile" in d.report() and d.origin(d.sentences[at]) == "From your profile"
    e = m.edited(d, d.body)
    assert e.sentences[at].by == "profile" and e.verified
    assert m.recheck(d).body == d.body and [s.by for s in m.recheck(d).sentences] == [s.by for s in d.sentences]


# ------------------------------------------------------------------ the retry and thin evidence

def test_the_retry_gets_the_style_notes_but_never_the_profile_sentence(letter):
    bad = ("At [job 1], I scanned 900 servers with Nessus.", "exp1_b1")
    ai = FakeAI(bad, (ASK[1],))
    letter(profile=LOCAL).write(ai)
    again = ai.calls[-1]["messages"][-1]["content"]
    assert len(ai.calls) == 2 and "style_notes" in again and "275 to 375" in again
    assert "Herndon" not in json.dumps(ai.calls[-1]["messages"]) and "on site" not in again


def test_style_alone_asks_no_second_time(letter):
    ai = FakeAI(*[(t, *s) for _, t, *s in FULL[:3]])
    d = letter(**BOTH).write(ai)
    assert d.verified and d.style_notes and len(ai.calls) == 1


def test_one_strong_match_gives_a_shorter_letter_with_a_note(letter):
    m = letter(made(projects=(), required_skills=["Nessus"], preferred_skills=[]))
    assert len(m.matches) == 1 and m.payload()["length"].startswith("275 to 300 words")
    d = whole(m, OPEN, (2, "At [job 1], I ranked the open findings by severity.", "exp1_b1"), ASK, THANKS)
    assert any("only one strong match" in x for x in d.style_notes) and not any("the aim is" in x for x in d.style_notes)


def test_a_degree_is_a_source_with_its_own_words(letter):
    assert degrees(MASTER) and fails(letter(), "My degree and the CompTIA Security+ certification support the work of this role.",
                                     "degree_1", "cert_1") == ""


def test_the_prompt_and_the_document_say_the_same():
    from resume_forge.rules import message_prompt
    text = (Path(__file__).parents[1] / "docs" / "cover_letter_rules.md").read_text(encoding="utf-8")
    prompt = message_prompt("cover_letter", who="I hold the Security+ certification")
    for word in ("prestigious", "esteemed", "I am writing to", "seamless", "leverage"):
        assert word in text and word in prompt, word
    assert "only if it appears in my sources" in text and "my most recent degree" in text
