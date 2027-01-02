"""Written again once, which job it was, the order, the asks and the sign-off (docs/message_rules.md). Made-up run and
fake AI: nothing is sent."""
from __future__ import annotations

import json

import openai
import pytest

from resume_forge import llm
from resume_forge.history import History
from resume_forge.messages import Draft, Inputs, Maker, Sentence
from resume_forge.rules import MESSAGE_ASKS, message_prompt
from test_message_employers import EMPLOYERS
from test_message_rules import CERT, GOOD, HEADER, SHORT, THANKS, WHO, of_kind, whole
from test_messages import ASK, COMPANY, MASTER, NESSUS, ROLE, FakeAI, cfg, fails, made_run, make  # noqa: F401 (fixtures)

BANNED = "My work aligns with the role."


class Answers(FakeAI):
    """One list of sentences for each request, in order. None: the provider refuses."""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    def create(self, **kw):
        self.sentences = self.answers.pop(0)
        if self.sentences is None:
            self.fail = {kw["model"]}
        return super().create(**kw)


GOOD_ROWS = [(t, *s) for _, t, *s in GOOD["cold_email"]]
BAD_ROWS = [*GOOD_ROWS[:3], (BANNED,), *GOOD_ROWS[3:]]


# ------------------------------------------------------------------ written again once

def test_a_text_that_passes_is_not_sent_back(make):  # noqa: F811
    ai = Answers(GOOD_ROWS)
    d = make().write(ai)
    assert d.verified and d.retry == {} and len(ai.calls) == 1


def test_a_failed_text_goes_back_once_with_its_checks_and_sentences(make):  # noqa: F811
    ai = Answers(BAD_ROWS, GOOD_ROWS)
    d = make().write(ai)
    assert d.verified and len(ai.calls) == 2 and BANNED not in d.body
    first, again = (c["messages"] for c in ai.calls)
    assert again[:2] == first and [m["role"] for m in again] == ["system", "user", "assistant", "user"]
    assert json.loads(again[2]["content"])["sentences"][3]["text"] == BANNED
    back = json.loads(again[3]["content"][again[3]["content"].index("{"):])
    assert [x["text"] for x in back["failed_sentences"]] == [BANNED] and back["failed_sentences"][0]["number"] == 4
    assert back["failed_sentences"][0]["failed"] == d.retry["problems"] and any("aligns with" in p for p in d.retry["problems"])
    assert BANNED in d.retry["text"] and d.retry["note"] == "" and "sent back to the AI once" in d.report()


def test_the_second_answer_has_the_same_checks_and_is_the_last(make):  # noqa: F811
    ai = Answers(BAD_ROWS, BAD_ROWS)
    d = make().write(ai)
    assert not d.verified and len(ai.calls) == 2 and d.retry and any("banned" in p for p in d.all_problems)


def test_a_note_that_is_too_long_goes_back_as_a_whole(make):  # noqa: F811
    long = [(f"I'm writing about the {ROLE} role at {COMPANY}. " * 8,), ("Could we connect?",)]
    ai = Answers(long, [(WHO,), ("Could we connect?",)])
    assert make("connection_note").write(ai).verified
    back = ai.calls[1]["messages"][3]["content"]
    assert "characters with the greeting" in json.loads(back[back.index("{"):])["failed_as_a_whole"][0]


def test_without_a_second_answer_the_first_text_stays(make, monkeypatch):  # noqa: F811
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    class Refuses(Answers):
        def create(self, **kw):
            if self.calls:
                self.answers = [None]
            return super().create(**kw)
    d = make().write(Refuses(BAD_ROWS))
    assert not d.verified and BANNED in d.body and "no usable second answer" in d.retry_said


def test_employers_stay_here_the_second_time_too(cfg):  # noqa: F811
    m = Maker(made_run(), MASTER, Inputs("cold_email"), cfg)
    wrong = ("At [job 2] I scanned 90 servers with Nessus every quarter.", "exp1_b2")
    ai = Answers([(WHO,), wrong, (ASK,), (THANKS,)], [(WHO,), (wrong[0].replace("job 2", "job 1"), "exp1_b2"), (ASK,), (THANKS,)])
    d = m.write(ai)
    sent = json.dumps(ai.calls[1]["messages"], ensure_ascii=False)
    assert not any(name in sent for name in EMPLOYERS) and "[job 2]" in ai.calls[1]["messages"][3]["content"]
    assert d.verified, d.all_problems


def test_a_box_that_was_used_but_not_listed_is_named(make):  # noqa: F811
    """Written by real AI on 2026-12-26: true, but without the box it came from. Code names the box and adds nothing."""
    m = make("referral_ask", how="We were lab partners at university.", to_role="Partners manager at the lab")
    met = "We were lab partners at university, and I hold the CompTIA Security+ certification."
    ai = Answers([(met, "cert_1"), (ASK,), (THANKS,)], [("We were lab partners at university.", "how"), (ASK,), (THANKS,)])
    assert m.write(ai).verified
    back = ai.calls[1]["messages"][3]["content"]
    assert json.loads(back[back.index("{"):])["failed_sentences"][0]["maybe_missing_in_sources"] == ["how"]
    f = make("follow_up", earlier={"text": "Hello.", "sent_on": "2026-12-20", "linkedin": False, "used": set()})
    d = f.draft([Sentence("I'm following up on my message from December 20, 2026."), Sentence(BANNED)])
    assert [x.get("maybe_missing_in_sources") for x in f.failed_checks(d)["failed_sentences"]] == [["sent"], None]


def test_a_first_text_with_a_name_is_not_sent_back(make):  # noqa: F811
    ai = Answers([(WHO,), ("Dana Whitlock told me about it.",), (ASK,)])
    d = make(to_name="Dana Whitlock").write(ai)
    assert len(ai.calls) == 1 and "not sent back" in d.retry_said


def test_the_retry_is_kept_by_a_recheck_an_edit_and_a_saved_copy(make):  # noqa: F811
    m = make()
    d = m.write(Answers(BAD_ROWS, GOOD_ROWS))
    assert m.recheck(d).retry == m.edited(d, d.body).retry == Draft.from_dict(d.to_dict()).retry == d.retry
    old = d.to_dict()
    del old["retry"]                                # saved before there was one
    assert Draft.from_dict(old).retry == {}


# ------------------------------------------------------------------ which job it was

@pytest.fixture
def junior(make):  # noqa: F811
    run = made_run(requirements={"required_skills": ["Splunk"], "preferred_skills": []})
    run["plan"] = {**run["plan"], "experience": [{"id": "exp1", "title": "Junior Security Analyst", "company": "Northwind Data Systems", "bullets": [
        {"id": "exp1_b2", "text": "Monitored Splunk dashboards and triaged 40+ daily alerts for a 600-user environment under senior supervision."}]}]}
    return make(run=run)


DID = "I monitored Splunk dashboards and triaged over 40 daily alerts for a 600-user environment under senior supervision."


def test_the_sentence_that_was_missed(junior):
    """Written by real AI on 2026-12-26, right after a sentence about the job that is wanted."""
    said = fails(junior, "In that role " + DID, "exp1_b2")
    assert '"In that role" could mean the job you want' in said and 'As a Junior Security Analyst, I' in said


@pytest.mark.parametrize("start", ["In this role, ", "In the role, ", "In this position ", "During that job, ", "In the same role, ", "In that capacity, "])
def test_words_that_could_mean_the_wanted_job(junior, start):
    assert "could mean the job you want" in fails(junior, start + DID, "exp1_b2")


@pytest.mark.parametrize("text", [DID, "There, " + DID, "In my previous position " + DID, "That role had me on it: " + DID, "In my last job, " + DID])
def test_work_without_its_job(junior, text):
    assert "does not say in which job" in fails(junior, text, "exp1_b2")


@pytest.mark.parametrize("start", ["At [job 1], ", "As a Junior Security Analyst, ", "In my Junior Security Analyst role at [job 1], ",
                                   "In my junior security analyst role ", "As a Junior Security Analyst at [job 1], "])
def test_work_in_its_own_job_passes(junior, start):
    assert fails(junior, start + DID, "exp1_b2") == ""


def test_work_is_never_told_as_done_at_the_company_you_write_to(junior):
    assert f"at {COMPANY}" in fails(junior, f"As a Junior Security Analyst at {COMPANY}, " + DID, "exp1_b2")
    assert fails(junior, f"I am a Junior Security Analyst writing about the {ROLE} role at {COMPANY}.", "exp1_b2") == ""


def test_a_project_is_not_a_role_either(make):  # noqa: F811
    m = make(run=made_run(requirements={"required_skills": ["Wazuh"], "preferred_skills": []}))
    assert [x.kind for x in m.matches] == ["lab"]
    assert "name the project instead" in fails(m, "In that role I set up a home lab with Wazuh.", m.matches[0].id)
    assert fails(m, "I set up a home lab with Wazuh.", m.matches[0].id) == ""


def test_other_sentences_need_no_job(make):  # noqa: F811
    m = make(why_role="I like log work.")
    for text, *ids in ((WHO,), (CERT, "cert_1"), (THANKS,), ("I like log work in this role.", "why_role")):
        assert "job" not in fails(m, text, *ids).replace("job title", ""), text


# ------------------------------------------------------------------ the order

@pytest.mark.parametrize("kind", SHORT)
def test_nothing_comes_between_the_ask_and_the_thank_you(make, kind):  # noqa: F811
    m = of_kind(make, kind)
    good = whole(m, *GOOD[kind])
    assert good.verified, good.all_problems
    late = whole(m, *[r for r in GOOD[kind] if r[1] != THANKS], (3, CERT, "cert_1"))
    assert any("comes after the ask" in p for p in late.sentences[-1].problems)


def test_an_ask_after_the_thank_you_and_one_line_after_it(make):  # noqa: F811
    m = make()
    assert any("after the ask" in p for p in whole(m, (1, WHO), (1, ASK), (1, THANKS), (1, "Could you tell me more?")).all_problems)
    assert any("after the ask" in p for p in whole(m, (1, WHO), (1, ASK), (1, "No worries if not."), (1, THANKS)).all_problems)
    assert whole(m, (1, WHO), (1, f"{ASK} {THANKS}")).verified
    early = whole(m, (1, WHO), (1, THANKS), (1, ASK))
    assert early.verified and "no thank-you at the end" in early.style_notes


def test_the_order_holds_for_your_own_edits(make):  # noqa: F811
    m = make()
    d = whole(m, *GOOD["cold_email"])
    assert any("after the ask" in p for p in m.edited(d, d.body + " I also like chess.").all_problems)


# ------------------------------------------------------------------ the asks

@pytest.mark.parametrize("kind,ask", [(k, a) for k, asks in MESSAGE_ASKS.items() for a in asks])
def test_every_example_ask_passes_and_is_seen_as_one(make, kind, ask):  # noqa: F811
    d = whole(of_kind(make, kind), (1, WHO), (1, ask), *([] if kind == "connection_note" else [(1, THANKS)]))
    assert d.verified, d.all_problems
    assert not any("ask" in n for n in d.style_notes), d.style_notes


def test_the_examples_come_in_another_order(cfg):  # noqa: F811
    assert set(MESSAGE_ASKS) == set(SHORT) and all(len(set(a)) >= 4 for a in MESSAGE_ASKS.values())
    first = {Maker(made_run(company=f"Company {n}"), MASTER, Inputs("cold_email"), cfg).system.split("as examples: ")[1].split(" / ")[0] for n in range(12)}
    assert len(first) >= 3
    assert all(a in message_prompt("cold_email", 7) for a in MESSAGE_ASKS["cold_email"])


def test_the_same_ask_as_last_time_is_noted(cfg):  # noqa: F811
    def notes(ask, before):
        m = Maker(made_run(), MASTER, Inputs("cold_email", to_name="Dana Whitlock"), cfg, before=before)
        return [n for n in m.draft([Sentence(WHO), Sentence(ask), Sentence(THANKS)]).style_notes if "word for word" in n]
    assert notes(ASK, f"{WHO} {ASK} {THANKS}") and notes(ASK.lower(), f"{ASK} {THANKS}")
    assert not notes("Could we have a quick chat about the role?", f"{WHO} {ASK}") and not notes(ASK, "")


def test_a_follow_up_compares_with_the_message_it_follows(make):  # noqa: F811
    m = make("follow_up", earlier={"text": f"{WHO} {ASK} {THANKS}", "sent_on": "", "linkedin": False, "used": set()})
    assert any("word for word" in n for n in m.draft([Sentence(ASK)]).style_notes)


def test_history_finds_the_last_message_to_the_same_person(tmp_path, cfg):  # noqa: F811
    h = History(tmp_path / "h.db")
    ids = [h.record_run(master=MASTER, jd_raw=f"Posting {n}", company=c, role=ROLE, plan=made_run()["plan"], status="verified")
           for n, c in enumerate((COMPANY, "Another Company"))]
    def save(rid, text, name):
        inputs = Inputs("cold_email", to_name=name)
        return h.save_message(rid, inputs, Maker(made_run(), MASTER, inputs, cfg).draft([Sentence(text)]))
    first, _, last = save(ids[0], "First?", "Dana Whitlock"), save(ids[1], "Elsewhere?", "Dana Whitlock"), save(ids[0], "Last?", "dana  whitlock")
    assert h.message_before(COMPANY, "Dana Whitlock") == "Last?" and h.message_before(COMPANY, "Dana Whitlock", last) == "First?"
    assert h.message_before(COMPANY, "Dana Whitlock", first) == h.message_before(COMPANY, "") == h.message_before(COMPANY, "Sam") == ""
    h.close()


# ------------------------------------------------------------------ a referral ask to someone you know, and the connection note

def test_a_referral_ask_to_someone_you_know(cfg):  # noqa: F811
    first = HEADER["header"][0].split()[0]
    knows = Maker(made_run(), HEADER, Inputs("referral_ask", how="Met at a job fair"), cfg)
    assert knows.draft([Sentence(ASK)]).closing == f"Thanks,\n{first}\nlinkedin.com/in/someone\nfolio.example.com"
    assert "warm" in knows.system
    stranger = Maker(made_run(), HEADER, Inputs("referral_ask"), cfg)
    assert stranger.draft([Sentence(ASK)]).closing.startswith(f"Best regards,\n{HEADER['header'][0]}\n") and "warm" not in stranger.system


def test_how_you_know_them_comes_first(make):  # noqa: F811
    m, met = make("referral_ask", how="Met at a job fair"), (1, "We met at a job fair.", "how")
    late = whole(m, (1, WHO), (1, CERT, "cert_1"), met, (1, ASK), (1, THANKS))
    assert late.verified and any("sentence 3" in n for n in late.style_notes)
    for rows in ([met, (1, WHO)], [(1, WHO), met]):
        assert not any("How" in n or "how you" in n for n in whole(m, *rows, (1, ASK), (1, THANKS)).style_notes)


def test_a_connection_note_is_one_reason_and_an_ask(make):  # noqa: F811
    m = make("connection_note")
    assert not whole(m, (1, WHO), (1, "Could we connect?")).style_notes
    assert any("one reason" in n for n in whole(m, (1, WHO), (1, CERT, "cert_1"), (1, "Could we connect?")).style_notes)
    assert "exactly two sentences" in m.system
