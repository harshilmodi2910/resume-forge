"""Cover letters and messages from a finished run (step 6b): what is sent, how each sentence is
checked, and the report. Made-up run, fake AI answers: nothing is sent."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest

from resume_forge import llm, messages
from resume_forge.cli import load_config
from resume_forge.llm import LLMError, chain
from resume_forge.matches import Match, proofs
from resume_forge.messages import KINDS, Inputs, Maker, Sentence, limits
from resume_forge.privacy import PrivacyError
from resume_forge.rules import BANNED_WORDS

ROOT = Path(__file__).resolve().parents[1]
SOC = json.loads((ROOT / "tests" / "golden" / "soc_posting_run.json").read_text(encoding="utf-8"))
MASTER = SOC["master"]
COMPANY, ROLE = "Example Harbor Services", "SOC Analyst I"
NESSUS = "At my analyst job I scanned 90 servers with Nessus every quarter and listed the open findings."
LAB = "I set up a home lab in which Wazuh reads Sysmon events from 2 laptops."
ASK = "Could we talk about the role?"


def made_run(**changes) -> dict:
    """A finished run, the way History returns it."""
    projects = [{**p, "selected": p["id"] in ("proj1", "proj3")} for p in MASTER["projects"]]
    return {"id": 1, "status": "verified", "company": COMPANY, "role": ROLE, "jd_raw": SOC["posting"],
            "plan": {**{k: MASTER[k] for k in ("header", "experience", "certifications", "education")}, "projects": projects},
            "requirements": {"company": COMPANY, "role_title": ROLE, "required_skills": ["Nessus", "Wireshark", "Kubernetes"],
                             "preferred_skills": ["Docker"], "duties": []}, **changes}


@pytest.fixture
def cfg(tmp_path):
    out = load_config(ROOT / "config.example.yaml")
    return {**out, "logs_dir": str(tmp_path / "logs"), "cache_dir": str(tmp_path / "cache")}


def every_line(run, master, cfg) -> list:
    """All lines of the plan as the matches of a letter, so that each check can be tried on each line."""
    return [Match(i, "", "required", kind, label, text) for i, kind, label, text in proofs(run["plan"]) if kind != "cert"]


@pytest.fixture(autouse=True)
def all_lines(monkeypatch):
    monkeypatch.setattr(messages, "for_letter", every_line)


@pytest.fixture
def make(cfg):
    def maker(kind="cold_email", earlier=None, run=None, **boxes):
        return Maker(run or made_run(), MASTER, Inputs(kind, **boxes), cfg, earlier)
    return maker


def fails(maker, text, *sources) -> str:
    """The truth problems of one sentence, as one text."""
    s = Sentence(text, list(sources))
    maker.check_sentence(s)
    return "; ".join(s.problems)


class FakeAI:
    """Answers every request with these sentences and keeps what it was sent."""

    def __init__(self, *sentences, fail=()):
        self.sentences, self.fail, self.calls = sentences, set(fail), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        if kw["model"] in self.fail:
            req = httpx.Request("POST", "http://x")
            raise openai.RateLimitError("busy", response=httpx.Response(429, request=req), body=None)
        rows = [{"paragraph": 1, "text": t, "sources": list(s)} for t, *s in self.sentences]
        msg = SimpleNamespace(content=json.dumps({"sentences": rows}))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")], model=kw["model"], usage=None)

    def sent(self) -> str:
        return "\n".join(m["content"] for m in self.calls[-1]["messages"])


# ------------------------------------------------------------------ what is sent

def test_the_posting_and_every_name_stay_here(make):
    ai = FakeAI((NESSUS, "exp1_b2"), (ASK,))
    make(why_role="I like log work.", to_name="Dana Whitlock", to_role="Recruiter", how="Met at a job fair").write(ai)
    sent = ai.sent()
    for private in ("Alex", "Rivera", "alex.rivera@example.com", "Larkspur Hollow", "Dana", "Whitlock",
                    "Example Networks", "made-up job posting", "Record every case"):
        assert private not in sent, private
    for part in ("Scanned 90 servers with Nessus", "Recruiter", "Met at a job fair", "I like log work.", COMPANY, ROLE):
        assert part in sent, part


def test_projects_that_are_not_on_the_resume_are_not_sent(make):
    ids = {b["id"] for b in make("cover_letter").payload()["matches"]}
    assert "proj1_b1" in ids and "proj2_b1" not in ids


@pytest.mark.parametrize("box,text", [("how", "Dana told me about it"), ("anything", "Write to me at a.b@example.com")])
def test_a_box_with_a_name_or_address_is_refused_by_name(make, box, text):
    ai = FakeAI((ASK,))
    with pytest.raises(PrivacyError, match="Nothing was sent"):
        make(to_name="Dana Whitlock", **{box: text}).write(ai)
    assert not ai.calls


def test_one_call_per_item_and_a_fallback_still_makes_one_item(make, cfg):
    first, second = [p["model"] for p in chain(cfg, "messages")][:2]
    ai = FakeAI((NESSUS, "exp1_b2"), (ASK,), fail=[first])
    d = make().write(ai)
    assert [c["model"] for c in ai.calls] == [first, second]
    assert d.provider["model"] == second and len(d.provider["failed"]) == 1


def test_a_failed_check_asks_once_more_and_never_again(make):
    ai = FakeAI(("I scanned 900 servers with Nessus.", "exp1_b2"), (ASK,))
    d = make().write(ai)
    assert not d.verified and len(ai.calls) == 2


def test_an_answer_that_cannot_be_read_says_so(make):
    ai = FakeAI()
    with pytest.raises(LLMError, match="no text"):
        make().write(ai)


def test_messages_use_the_tailoring_providers_and_limit_unless_set(cfg):
    assert llm.resolve_providers(cfg)[1]["messages"] == ["qwen", "groq", "nemotron"]
    del cfg["roles"]["messages"]
    assert llm.resolve_providers(cfg)[1]["messages"] == cfg["roles"]["tailoring"]
    assert {p["timeout_seconds"] for p in chain(cfg, "messages")} == {90}


# ------------------------------------------------------------------ truth

def test_sentences_that_say_what_the_source_says_pass(make):
    m = make("cover_letter")
    for text, source in ((NESSUS, "exp1_b2"), (LAB, "proj1_b1"), ("As a Junior Security Analyst, I closed 30 Jira tickets a month about VPN access.", "exp1_b4"),
                         ("In my project I parsed door badge logs with Python.", "proj3_b1"),
                         ("I also ran 10 Atomic Red Team tests there and wrote a detection rule for each one.", "proj1_b2"),
                         ("Reviewing Active Directory accounts each month is part of my work as a Junior Security Analyst.", "exp1_b5"),
                         ("In one project I parsed door badge logs and listed repeated failed entries by building.", "proj3_b1"),
                         ("Outside work, I set up a home lab with Wazuh on Ubuntu.", "proj1_b1")):
        assert fails(m, text, source) == "", text
    for text in (ASK, "If the role is still open, could we set up a short call this week?", f"I'm writing about the {ROLE} role at {COMPANY}.", "Would you be open to a short call?",
                 "Could you tell me who I should talk to about this role?",
                 "Thank you for your time.", "My resume is attached."):
        assert fails(m, text) == "", text


@pytest.mark.parametrize("text,word", [
    ("I scanned 900 servers with Nessus every quarter.", "900"),
    ("I scanned 90 servers with Nessus and Qualys every quarter.", "Qualys"),
    ("Kubernetes servers get my Nessus scans every quarter.", "Kubernetes"),
    ("I scanned 90 servers with Nessus every quarter since March.", "March"),
    ("I scanned 90 servers with Nessus for Contoso.", "Contoso"),
    ("I scanned 90 servers with Nessus, reducing open findings.", "reducing"),
    ("I led the team that scanned 90 servers with Nessus.", "led"),
    ("I have years of experience scanning servers with Nessus.", "years"),
    ("I scanned 90 servers and mentored junior staff on patching budgets.", "mentored"),
    ("I secured 90 servers with Nessus.", "secured"),
    ("I scanned, and then secured, 90 servers with Nessus every quarter for two clients.", "two"),
    ("My manager praised the scans.", "praised"),
])
def test_anything_new_fails(make, text, word):
    assert word in fails(make(), text, "exp1_b2")


def test_a_source_must_exist_and_a_requirement_alone_proves_nothing(make):
    assert "no such source" in fails(make(), NESSUS, "exp9_b9")
    assert "no source" in fails(make(), "I have experience with this kind of work.")
    assert fails(make(), "I use Kubernetes.") and fails(make(), "I use Kubernetes.", "exp1_b2")


def test_the_source_named_must_be_the_right_one(make):
    assert "Nessus" in fails(make(), NESSUS, "exp1_b4")


def test_supported_work_stays_supported(make):
    run = made_run()
    run["plan"] = {**run["plan"], "experience": [{"id": "exp1", "title": "Analyst", "bullets": [
        {"id": "exp1_b1", "text": "Assisted with firewall reviews under senior supervision."}]}]}
    m = make("cover_letter", run=run)
    assert "ownership" in fails(m, "As an Analyst, I reviewed firewall rules.", "exp1_b1")
    assert fails(m, "As an Analyst, I assisted with firewall reviews under senior supervision.", "exp1_b1") == ""


def test_a_project_is_not_presented_as_a_job(make):
    assert "project" in fails(make("cover_letter"), "On the job I set up a home lab with Wazuh.", "proj1_b1")


INVENTED = ["Your company is a leader in maritime security.", "I admire the work your team does.",
            "I'm excited about this role.", "I'm familiar with your company.", "Your mission matters to me.",
            "I have followed your team for a while.", "I'd love to join the team.",
            f"{COMPANY} protects ports around the world.", "Your team needs help with this.", "You have the right people.",
            f"{COMPANY} is hiring more people now.", "I know your team and your work.", "I've been following your work."]


@pytest.mark.parametrize("text", INVENTED)
def test_empty_boxes_leave_no_room_for_company_facts_or_feelings(make, text):
    assert fails(make(), text)
    assert fails(make(), text, "exp1_b2")


def test_plain_sentences_that_name_the_company_still_pass(make):
    m = make()
    for text, *source in ((f"Is {COMPANY} the right place to ask?",), ("Let me know if you have a few minutes.",),
                          ("Your posting asks for Nessus, and at my analyst job I scanned 90 servers with it every quarter.", "exp1_b2"),
                          (f"I'm applying for the {ROLE} role at {COMPANY}.",), ("Would your team be open to a short call?",)):
        assert fails(m, text, *source) == "", text


def test_the_same_words_pass_when_your_box_says_them(make):
    m = make(why_company="I admire the work your team does on port security.", why_role="I'm excited about night shifts.")
    assert fails(m, "I admire the work your team does on port security.", "why_company") == ""
    assert fails(m, "I'm excited about night shifts.", "why_role") == ""
    assert "awards" in fails(m, "I admire the awards your team won.", "why_company")
    assert fails(m, "I admire the work your team does on port security.", "why_role")


def test_how_you_know_them_can_be_used_only_when_given(make):
    text = "We met at a job fair."
    assert fails(make(), text) and fails(make(how="met at a job fair"), text, "how") == ""


@pytest.mark.parametrize("text,word", [("I scanned 90 servers with Nessus \u2014 every quarter.", "dash"),
                                       ("I leverage Nessus to scan 90 servers every quarter.", "leverage"),
                                       ("I scanned [X] servers with Nessus.", "placeholder")])
def test_dashes_and_banned_words_fail_like_on_the_resume(make, text, word):
    assert word in fails(make(), text, "exp1_b2")


# ------------------------------------------------------------------ the whole item

def test_the_greeting_and_name_are_added_here(make):
    ai = FakeAI((NESSUS, "exp1_b2"), (ASK,))
    d = make("cover_letter").write(ai)
    assert d.greeting == "Dear Hiring Manager," and d.closing == "Sincerely,\nAlex Rivera" and d.subject == ""
    assert make("cover_letter", to_name="Dana Whitlock").write(ai).greeting == "Dear Dana Whitlock,"
    assert make().write(ai).greeting == "Hello,"
    assert make(to_name="Dana Whitlock").write(ai).greeting == "Hi Dana,"
    assert make(to_name="Dr. Whitlock").write(ai).greeting == "Hi Dr. Whitlock,"
    d = make().write(ai)
    assert d.subject == f"{ROLE} role: Nessus and Wireshark" and d.text.startswith("Hello,\n\nAt my") and d.text.endswith("Alex Rivera")


def test_a_connection_note_stays_under_300_characters_names_included(make):
    m = make("connection_note", to_name="Dana Whitlock")
    start = len("Hi Dana, ")
    for size, ok in ((299, True), (300, False)):
        d = m.draft([Sentence("x" * (size - start), [], by="you")])
        assert len(d.text) == size and d.too_long is not ok and d.verified is ok
    assert "300" in " ".join(d.problems)


def test_limits_come_from_the_config(make, cfg):
    assert limits(cfg)["cold_email"]["words"] == [90, 140] and limits(cfg)["linkedin_message"]["words"] == [60, 100]
    short = make().write(FakeAI((NESSUS, "exp1_b2"), (ASK,)))
    assert short.verified and any("90 to 140" in n for n in short.style_notes)
    cfg["messages"] = {**cfg["messages"], "cold_email": [5, 60]}
    assert not any("words" in n for n in make().write(FakeAI((NESSUS, "exp1_b2"), (ASK,))).style_notes)
    assert limits(cfg)["cover_letter"]["words"] == [275, 375] and any("275 to 375" in n for n in make("cover_letter").write(FakeAI((NESSUS, "exp1_b2"))).style_notes)


@pytest.mark.parametrize("bad", [{"cold_email": [180, 120]}, {"cold_email": "many"}, {"connection_note": 0}, {"poem": [1, 2]}])
def test_a_wrong_limit_is_explained(cfg, bad):
    with pytest.raises(LLMError, match="messages"):
        limits({**cfg, "messages": {**cfg["messages"], **bad}})


@pytest.mark.parametrize("texts,note", [
    ([NESSUS, "Overall, I would bring this to the role.", ASK], "wrap-up"),
    ([NESSUS, "I scan servers.", "I list findings.", ASK], "parallel"),
    ([NESSUS, "Could we talk about the role?", "Would you share who runs hiring?"], "2 asks"),
    ([NESSUS], "no clear ask"),
    (["I scanned 90 servers with Nessus.", "At work I listed the findings.", "Each quarter I scanned them.",
      "The open findings I listed."], "same length"),
])
def test_style_problems_are_notes_only(make, texts, note):
    d = make().draft([Sentence(t, ["exp1_b2"]) for t in texts])
    assert any(note in n for n in d.style_notes), d.style_notes
    assert not any(note in p for p in d.problems)


def test_good_style_has_no_notes(make, cfg):
    cfg["messages"] = {**cfg["messages"], "cold_email": [5, 60]}
    assert make().draft([Sentence(NESSUS, ["exp1_b2"]), Sentence("The findings went on a list.", ["exp1_b2"]),
                         Sentence(ASK, []), Sentence("Thank you for reading this.", [])]).style_notes == []


# ------------------------------------------------------------------ your own edits

def test_your_edits_are_checked_without_the_ai_and_marked(make):
    m = make()
    d = m.write(FakeAI((NESSUS, "exp1_b2"), (ASK,)))
    e = m.edited(d, NESSUS + " I also finished 3 courses on Splunk.\n\n" + ASK)
    assert [(s.by, s.paragraph) for s in e.sentences] == [("ai", 1), ("you", 1), ("ai", 2)]
    assert e.sentences[0].sources == ["exp1_b2"] and e.sentences[1].sources == [] and e.verified
    assert "added by you" in e.report() and any("not on this resume: 3, Splunk" in n for n in e.sentences[1].notes)


def test_your_words_still_follow_the_banned_list(make):
    m = make()
    d = m.write(FakeAI((NESSUS, "exp1_b2"), (ASK,)))
    e = m.edited(d, NESSUS + " I leverage Python daily. " + ASK)
    assert not e.verified and "leverage" in " ".join(e.all_problems)


def test_a_wrong_sentence_stays_wrong_until_it_is_changed_or_removed(make):
    m, wrong = make(), "I scanned 900 servers with Nessus."
    d = m.write(FakeAI((wrong, "exp1_b2"), (ASK,)))
    assert not m.edited(d, wrong + " " + ASK).verified
    assert m.edited(d, ASK).verified
    with pytest.raises(ValueError, match="empty"):
        m.edited(d, "  \n ")


# ------------------------------------------------------------------ follow-ups and the report

def test_a_follow_up_sees_the_earlier_text_and_mentions_a_date_only_if_it_was_sent(make):
    text = "I wrote to you on December 20 about the role."
    earlier = {"text": "Could we talk about the lab?", "sent_on": "2026-12-20"}
    ai = FakeAI((text, "sent"), (ASK,))
    d = make("follow_up", earlier=earlier).write(ai)
    assert "Could we talk about the lab?" in ai.sent() and d.verified, d.all_problems
    unsent = make("follow_up", earlier={**earlier, "sent_on": ""})
    assert "sent" not in unsent.sources and "December" in fails(unsent, text)
    assert "earlier" not in make().payload()


def test_the_report_shows_each_sentence_with_its_source(make):
    d = make(why_role="I like log work.").write(FakeAI((NESSUS, "exp1_b2"), ("I like log work.", "why_role"),
                                                       ("I use Qualys.", "exp1_b2"), (ASK,)))
    text = d.report()
    for part in ("Cold email", "UNVERIFIED", NESSUS, "Scanned 90 servers with Nessus every quarter", "Why this role",
                 "Qualys", "No source needed", d.provider["model"]):
        assert part in text, part


def test_an_unverified_run_gets_no_messages(make):
    with pytest.raises(ValueError, match="did not pass"):
        make(run=made_run(status="unverified"))


def test_the_prompt_carries_the_rules(make):
    ai = FakeAI((ASK,))
    for kind in KINDS:
        make(kind).write(ai)
        system = ai.calls[-1]["messages"][0]["content"]
        assert BANNED_WORDS[0] in system and "[job 1]" in system and "Never" in system
