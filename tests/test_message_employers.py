"""Employer names in letters and messages: the AI only sees [job 1], [job 2]; code puts the names in.
Made-up run, fake AI answers: nothing is sent."""
from __future__ import annotations

import copy
import json

import pytest
from docx import Document

from resume_forge import fit
from resume_forge.messages import KINDS, Draft, Inputs, Maker, Sentence, make_letter
from resume_forge.privacy import PrivacyError, company_core
from test_message_pages import copied, site, words, write  # noqa: F401 (fixture)
from test_messages import all_lines, ASK, MASTER, NESSUS, FakeAI, cfg, fails, made_run, make  # noqa: F401 (fixtures)
from test_same_engine import FakeConverter

EMPLOYERS = [j["company"] for j in MASTER["experience"]]        # Example Networks, Software and Library
FIRST = EMPLOYERS[0]
AT_1 = "At [job 1] I scanned 90 servers with Nessus every quarter and listed the open findings."
LTD = "Northwind Data Services Pvt. Ltd."


def private(ai) -> str:
    """Everything the AI was asked, in lower case."""
    return json.dumps(ai.calls, ensure_ascii=False, default=str).lower()


def with_employers(*names):
    """The made-up run and master, with other employers."""
    master, run = copy.deepcopy(MASTER), made_run()
    for job, name in zip(master["experience"], names):
        job["company"] = name
    run["plan"] = {**run["plan"], "experience": master["experience"]}
    return run, master


# ------------------------------------------------------------------ what is sent

@pytest.mark.parametrize("kind", KINDS)
def test_no_employer_name_is_in_any_request(make, kind):  # noqa: F811
    ai = FakeAI((AT_1, "exp1_b2"), (ASK,))
    d = make(kind, earlier={"text": f"I scanned servers at {FIRST} and closed tickets at {EMPLOYERS[2]}.", "sent_on": ""},
             why_company=f"{EMPLOYERS[1]} uses your tools.", why_role=f"I did this at {FIRST}.",
             anything=f"Ask {FIRST.upper()} or {EMPLOYERS[2].lower()}, or {FIRST.replace(' ', '')}.",
             to_role=f"Recruiter, before at {EMPLOYERS[1]}", how=f"We both worked at {FIRST}'s office").write(ai)
    sent = private(ai)
    assert len(ai.calls) == 1
    for name in EMPLOYERS:
        assert name.lower() not in sent and name.lower().replace(" ", "") not in sent, name
    for n in (1, 2, 3):
        assert f"[job {n}]" in sent
    assert FIRST in d.text and "[job" not in d.text and d.verified, d.all_problems


def test_each_bullet_carries_the_placeholder_of_its_job(make):  # noqa: F811
    by_id = {b["id"]: b for b in make("cover_letter").payload()["matches"]}
    assert [by_id[f"exp{n}_b1"]["employer"] for n in (1, 2, 3)] == ["[job 1]", "[job 2]", "[job 3]"]
    assert "employer" not in by_id["proj1_b1"]


def test_names_with_a_legal_ending_and_two_jobs_at_one_employer(cfg):  # noqa: F811
    run, master = with_employers(LTD, LTD, "Contoso Cloud (India) Private Limited")
    ai = FakeAI((AT_1, "exp1_b2"), ("I closed 30 Jira tickets a month about VPN access at [job 1].", "exp1_b4"), (ASK,))
    d = Maker(run, master, Inputs("cover_letter", why_role=f"I liked the night shifts at {company_core(LTD)}, and {LTD} let me write rules.",
                                  how="contoso cloud (india) is where we met"), cfg).write(ai)
    sent = private(ai)
    assert "northwind" not in sent and "contoso" not in sent and "I liked the night shifts at [job 1], and [job 1] let me" in ai.sent()
    assert d.verified, d.all_problems
    assert d.sentences[0].text.startswith("At Northwind Data Services I scanned") and d.sentences[1].text.endswith("at Northwind Data Services.")


def test_a_name_that_is_also_a_plain_word_stays_a_word_in_your_bullets(cfg):  # noqa: F811
    run, master = with_employers("Target", "B2", "Contoso")
    run["plan"]["experience"][0]["bullets"][1]["text"] = "Scanned 90 target servers at Target with Nessus."
    m = Maker(run, master, Inputs("cold_email", why_role="I liked target, and B2 too."), cfg)
    ai = FakeAI(("At [job 1] I scanned 90 target servers with Nessus.", "exp1_b2"), (ASK,))
    d = m.write(ai)
    assert "Scanned 90 target servers at [job 1] with Nessus." in ai.sent() and "I liked [job 1], and [job 2] too." in ai.sent()
    assert d.verified and "At Target I scanned 90 target servers" in d.text, d.all_problems


def test_an_employer_that_is_not_on_this_resume_is_hidden_too(make):  # noqa: F811
    run = made_run()
    run["plan"] = {**run["plan"], "experience": MASTER["experience"][:1]}
    ai = FakeAI((ASK,))
    make(run=run, anything=f"I also know {EMPLOYERS[2]}.").write(ai)
    assert EMPLOYERS[2] not in ai.sent() and "I also know [job 3]." in ai.sent()


def test_people_and_addresses_are_still_refused(make):  # noqa: F811
    ai = FakeAI((ASK,))
    for text in (f"Dana hired me at {FIRST}", f"Write to me at a.b@example.com about {FIRST}"):
        with pytest.raises(PrivacyError, match="Nothing was sent"):
            make(to_name="Dana Whitlock", how=text).write(ai)
    assert not ai.calls


def test_the_prompt_explains_the_placeholders(make):  # noqa: F811
    ai = FakeAI((ASK,))
    make().write(ai)
    assert "`employer`" in ai.calls[0]["messages"][0]["content"] and "[job 1]" in ai.calls[0]["messages"][0]["content"]


# ------------------------------------------------------------------ the checks

def test_an_employer_is_named_only_with_its_own_work(make):  # noqa: F811
    m = make("cover_letter")
    assert fails(m, AT_1, "exp1_b2") == ""
    assert EMPLOYERS[1] in fails(m, AT_1.replace("job 1", "job 2"), "exp1_b2")
    assert "not done there" in fails(m, "At [job 1] I built a home lab with a Wazuh SIEM.", "exp1_b2", "proj1_b1")
    assert fails(m, "I worked at [job 1].")
    assert "[job 9]" in fails(m, AT_1.replace("job 1", "job 9"), "exp1_b2")
    assert fails(m, AT_1.replace("[job 1]", "job 1"), "exp1_b2")
    assert "900" in fails(m, AT_1.replace("90 ", "900 "), "exp1_b2")


def test_two_jobs_at_one_employer_share_its_name(cfg):  # noqa: F811
    run, master = with_employers(LTD, LTD, "Contoso")
    m = Maker(run, master, Inputs("cold_email"), cfg)
    assert fails(m, AT_1, "exp1_b2") == ""
    assert "Contoso" in fails(m, AT_1.replace("job 1", "job 2"), "exp1_b2")


def test_your_box_can_name_an_employer(make):  # noqa: F811
    m = make(how=f"We worked together at {FIRST}")
    assert fails(m, "We worked together at [job 1].", "how") == ""
    assert fails(m, "We worked together at [job 2].", "how")


# ------------------------------------------------------------------ the text, your edits and the files

def test_your_edits_keep_the_names_and_are_checked_again(make, cfg):  # noqa: F811
    cfg["cache"] = False                            # the second answer is another one
    m = make(why_role=f"I liked log work at {FIRST}.")
    d = m.write(FakeAI((AT_1, "exp1_b2"), (ASK,)))
    e = m.edited(d, d.body.replace(ASK, f"I also trained new staff at {EMPLOYERS[1]}. {ASK}"))
    assert [s.by for s in e.sentences] == ["ai", "you", "ai"] and e.verified and FIRST in e.text
    assert e.employers == d.employers and e.replaced == d.replaced and not e.sentences[1].notes
    wrong = m.write(FakeAI((AT_1.replace("job 1", "job 2"), "exp1_b2"), (ASK,)))
    assert not wrong.verified and not m.edited(wrong, wrong.body).verified


def test_a_name_with_periods_is_not_split_in_your_edit(cfg):  # noqa: F811
    run, master = with_employers(LTD, LTD, "Contoso")
    m = Maker(run, master, Inputs("cold_email"), cfg)
    d = m.write(FakeAI((AT_1, "exp1_b2"), (ASK,)))
    mine = f"At {LTD} I also wrote guides."
    assert [s.text for s in m.edited(d, f"{mine} {ASK}").sentences] == [mine, ASK]


def test_a_connection_note_counts_the_real_name(cfg):  # noqa: F811
    run, master = with_employers("N" * 200, "B", "C")
    d = Maker(run, master, Inputs("connection_note"), cfg).write(FakeAI((AT_1, "exp1_b2"), (ASK,)))
    assert d.too_long and len(d.text) > 300


def test_the_draft_and_report_say_what_was_replaced(make):  # noqa: F811
    d = make(why_role=f"I did this at {FIRST}.", anything="Nothing special.").write(FakeAI((AT_1, "exp1_b2"), (ASK,)))
    assert d.employers == {f"[job {n}]": name for n, name in enumerate(EMPLOYERS, 1)}
    assert d.replaced == [{"box": "Why this role", "sent": "I did this at [job 1]."}]
    assert f"[job 1] = {FIRST}" in d.report() and "I did this at [job 1]." in d.report()
    assert Draft.from_dict(d.to_dict()) == d
    old = {k: v for k, v in d.to_dict().items() if k not in ("employers", "replaced")}
    assert Draft.from_dict(old).employers == {}                 # saved before there were placeholders


def test_the_letter_files_have_the_real_names(cfg, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(fit, "make_converter", lambda *a, **k: FakeConverter())
    cfg.update(output_dir=str(tmp_path / "out"))
    m = Maker(made_run(), MASTER, Inputs("cover_letter"), cfg)
    text = "\n".join(p.text for p in Document(str(make_letter(m, m.write(FakeAI((AT_1, "exp1_b2"), (ASK,))))["docx"])).paragraphs)
    assert f"At {FIRST} I scanned" in text and "[job" not in text


# ------------------------------------------------------------------ the pages

def test_the_page_shows_what_was_sent_in_place_of_the_name(site):  # noqa: F811
    web, ai = site
    ai.sentences = [(AT_1, "exp1_b2"), (ASK,)]
    assert "[job 1]" in words(web.get("/runs/1/messages").text)         # the form says it beforehand
    page = web.get(write(web, why_role=f"I did this at {FIRST}.")).text
    text = words(page)
    assert "Employer names" in text and f"[job 1] {FIRST}" in text and "I did this at [job 1]." in text
    assert f"At {FIRST} I scanned" in copied(page) and "[job" not in copied(page)
    assert FIRST.lower() not in private(ai)


def test_a_follow_up_hides_the_names_in_the_earlier_message(site):  # noqa: F811
    web, ai = site
    ai.sentences = [(AT_1, "exp1_b2"), (ASK,)]
    write(web)
    ai.sentences = [(NESSUS, "exp1_b2"), (ASK,)]
    write(web, "follow_up", earlier="1")
    assert "At [job 1] I scanned" in ai.sent() and FIRST.lower() not in private(ai)


# ------------------------------------------------------------------ short names, and two jobs at one employer

@pytest.mark.parametrize("full,short", [
    (LTD, "Northwind Data Services"), ("Acme Ltd.", "Acme"), ("Acme, Inc.", "Acme"), ("Acme LLC", "Acme"), ("Acme L.L.C.", "Acme"),
    ("Acme (Pvt.) Ltd.", "Acme"), ("Acme Pty Ltd", "Acme"), ("Acme Private Limited", "Acme"), ("Acme Incorporated", "Acme"),
    ("Acme GmbH", "Acme"), ("Acme S.A.", "Acme"), ("Acme Corp.", "Acme"), ("Acme LLP", "Acme"),
    # not endings
    ("Cisco", "Cisco"), ("Costco", "Costco"), ("Zinc", "Zinc"), ("Tiffany & Co.", "Tiffany & Co."), ("Private Limited", "Private Limited")])
def test_letters_drop_the_legal_ending(cfg, full, short):  # noqa: F811
    run, master = with_employers(full, "Bravo", "Contoso")
    ai = FakeAI((AT_1, "exp1_b2"), (ASK,))
    d = Maker(run, master, Inputs("cold_email", why_role=f"I did this at {full}"), cfg).write(ai)
    assert d.sentences[0].text.startswith(f"At {short} I scanned") and d.verified, d.all_problems
    assert d.employers["[job 1]"] == short and full.lower() not in private(ai) and "did this at [job 1]" in ai.sent()


def test_another_ending_in_a_box_goes_too(cfg):  # noqa: F811
    run, master = with_employers(LTD, "Bravo", "Contoso")
    ai = FakeAI((ASK,))
    Maker(run, master, Inputs("cold_email", why_role="I liked Northwind Data Services Ltd, and its night shifts."), cfg).write(ai)
    assert "I liked [job 1], and its night shifts." in ai.sent()


def test_the_resume_keeps_the_full_name(cfg, tmp_path):  # noqa: F811
    from resume_forge.build import Settings, build_docx
    run, master = with_employers(LTD, LTD, "Contoso Inc.")
    before = copy.deepcopy((run, master))
    Maker(run, master, Inputs("cover_letter"), cfg).write(FakeAI((AT_1, "exp1_b2"), (ASK,)))
    assert (run, master) == before
    plan = {"header_links": [], "summary": [], "skills": [], **run["plan"]}
    text = "\n".join(p.text for p in Document(str(build_docx(plan, Settings(), tmp_path / "r.docx", "Alex Rivera"))).paragraphs)
    assert text.count(LTD) == 2 and "Contoso Inc." in text


SAME = "same_employer"          # Automation Technician from Aug 2021, then Junior Security Analyst from Jun 2023
GOOD_ORDER = "I worked at [job 1] first as an Automation Technician and then as a Junior Security Analyst."


@pytest.fixture
def twice(cfg):  # noqa: F811
    run, master = with_employers(LTD, "Northwind Data Services Private Limited", "Contoso")     # one employer, written two ways
    return Maker(run, master, Inputs("cover_letter"), cfg)


def test_the_ai_is_told_which_jobs_share_an_employer(twice, make):  # noqa: F811
    ai = FakeAI((GOOD_ORDER, SAME), (ASK,))
    d = twice.write(ai)
    assert twice.payload()["same_employer"] == [
        {"id": SAME, "text": "I worked at [job 1] first as Automation Technician and then as Junior Security Analyst."}]
    assert d.verified, d.all_problems
    assert d.sentences[0].text == GOOD_ORDER.replace("[job 1]", "Northwind Data Services")
    assert "northwind" not in private(ai) and "`same_employer`" in ai.calls[0]["messages"][0]["content"]
    assert twice.edited(d, d.body).verified                                 # the same after your edit
    assert "same_employer" not in make().payload()                          # three employers, nothing to say


@pytest.mark.parametrize("text", [
    GOOD_ORDER, "At [job 1] I was an Automation Technician before I became a Junior Security Analyst.",
    "I was a Junior Security Analyst at [job 1], and before that an Automation Technician at the same company.",
    "I worked at the same company as an Automation Technician and later as a Junior Security Analyst."])
def test_natural_ways_to_say_it_pass(twice, text):
    assert fails(twice, text, SAME) == ""


@pytest.mark.parametrize("text,ids,word", [
    ("I worked at [job 1] first as a Junior Security Analyst and then as an Automation Technician.", [SAME], "order"),
    ("I was an Automation Technician at [job 1] after I was a Junior Security Analyst.", [SAME], "order"),
    (GOOD_ORDER.replace("job 1", "job 2"), [SAME], "Contoso"),
    ("At [job 1] I was promoted from Automation Technician to Junior Security Analyst.", [SAME], "promoted"),
    ("At the same company I scanned 90 servers with Nessus every quarter.", ["exp1_b2"], "same company"),
    ("At the same company I helped as Help Desk Assistant.", [SAME, "exp3_b1"], "not done there"),
    ("I worked at [job 1] for four years as an Automation Technician and then as a Junior Security Analyst.", [SAME], "years")])
def test_wrong_ways_to_say_it_fail(twice, text, ids, word):
    assert word in fails(twice, text, *ids)


def test_jobs_at_one_employer_share_a_placeholder_everywhere(twice):  # noqa: F811
    p = twice.payload()
    assert twice.jobs.numbers == [1, 1, 2] and list(twice.jobs.names.values()) == ["Northwind Data Services", "Contoso"]
    told = {m["employer"] for m in p["matches"] if m["id"].startswith(("exp1", "exp2"))}
    assert told == {"[job 1]"} and "[job 1]" in p["same_employer"][0]["text"]
    assert fails(twice, "At [job 2], I scanned 90 servers with Nessus every quarter.", "exp1_b2")          # that is Contoso now


def test_there_i_also_still_means_the_same_job(twice):  # noqa: F811
    """Two jobs at one employer share its number, but work of the earlier job may not follow the title of the later one."""
    one, other = ("exp1_b1", "exp1_b2"), ("exp1_b1", "exp2_b1")
    for (first, second), fine in ((one, True), (other, False)):
        twice._last = Sentence("At [job 1], I did this.", [first])
        assert twice._named_before([second]) is fine


def test_with_unknown_dates_no_order_is_given_or_accepted(cfg):  # noqa: F811
    run, master = with_employers(LTD, LTD, "Contoso")
    for job in master["experience"]:
        job["dates"] = ""
    m = Maker(run, master, Inputs("cover_letter"), cfg)
    assert "first" not in m.sources[SAME].text and "order" in fails(m, GOOD_ORDER, SAME)
    assert fails(m, "I worked at [job 1] as an Automation Technician and as a Junior Security Analyst.", SAME) == ""
