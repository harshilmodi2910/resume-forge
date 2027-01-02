"""What is current and what is over, repetition, openers and thank-yous, and the company sentence (docs/message_rules.md).
Made-up run and fake AI: nothing is sent."""
from __future__ import annotations

from datetime import date

import pytest

from resume_forge.messages import SAME_THANKS, Inputs, Maker, Sentence, _recent
from resume_forge.rules import MESSAGE_ASKS, MESSAGE_THANKS, message_openers, message_prompt
from test_message_rules import CERT, SHORT, THANKS, WHO, of_kind, whole
from test_messages import all_lines, ASK, COMPANY, MASTER, NESSUS, ROLE, cfg, fails, made_run, make  # noqa: F401 (fixtures)

WHY = "You support federal agencies with managed security services."


def month(back: int) -> str:
    """The month this many months ago, as on a resume."""
    n = date.today().year * 12 + date.today().month - 1 - back
    return f"{date(n // 12, n % 12 + 1, 1):%b %Y}"


def held(cfg, *jobs, kind="cold_email", education=(), certifications=(), **boxes):  # noqa: F811
    """A maker for jobs (title, dates, bullet); the posting asks for Wireshark."""
    experience = [{"id": f"exp{n}", "title": t, "company": f"Employer Number {n}", "dates": d, "bullets": [{"id": f"exp{n}_b1", "text": b}]}
                  for n, (t, d, b) in enumerate(jobs, 1)]
    master = {**MASTER, "experience": experience, "projects": [], "education": list(education), "certifications": list(certifications)}
    run = made_run(requirements={"required_skills": ["Wireshark"], "preferred_skills": []})
    run["plan"] = {**run["plan"], "experience": experience, "projects": [], "education": list(education), "certifications": list(certifications)}
    return Maker(run, master, Inputs(kind, **boxes), cfg)


ENDED = ("Network Analyst", "Mar 2021 - Jan 2025", "Monitored branch traffic with Wireshark and wrote 12 reports.")
NOW = ("Network Analyst", "Mar 2021 - Present", ENDED[2])


# ------------------------------------------------------------------ the title of a job that ended

@pytest.mark.parametrize("text", [
    "I am a Network Analyst.", "I'm currently a Network Analyst.", "I'm a Network Analyst writing about the {role} role.", "I am still a Network Analyst.",
    "I am an analyst.", "I'm reaching out as a Network Analyst.", "I work as a Network Analyst.", "I'm working as a Network Analyst.",
    "As a Network Analyst, I'm writing about the {role} role.", "As a Network Analyst at [job 1], I am writing about the {role} role.",
    "In my current Network Analyst role I monitored branch traffic with Wireshark."])
def test_a_job_that_ended_is_not_told_as_current(cfg, text):  # noqa: F811
    m, text = held(cfg, ENDED), text.format(role=ROLE)
    assert "ended in Jan 2025" in fails(m, text, "exp1_b1"), text
    assert "ended in" not in fails(held(cfg, NOW), text, "exp1_b1"), text


@pytest.mark.parametrize("text", [
    "As a Network Analyst, I monitored branch traffic with Wireshark.", "At [job 1], I monitored branch traffic with Wireshark.",
    "I was a Network Analyst.", "I worked as a Network Analyst.", "In my Network Analyst role I monitored branch traffic with Wireshark.",
    "I monitored branch traffic with Wireshark while working as a Network Analyst."])
def test_the_past_tense_passes(cfg, text):  # noqa: F811
    assert fails(held(cfg, ENDED), text, "exp1_b1") == ""


@pytest.mark.parametrize("text", [
    "As a Network Analyst, I monitor branch traffic with Wireshark.", "At [job 1], I currently monitor branch traffic with Wireshark.",
    "At [job 1], I'm monitoring branch traffic with Wireshark.", "At [job 1], I write 12 reports."])
def test_past_work_in_the_present_tense(cfg, text):  # noqa: F811
    assert "present tense" in fails(held(cfg, ENDED), text, "exp1_b1")
    assert "present tense" not in fails(held(cfg, NOW), text, "exp1_b1")


@pytest.mark.parametrize("dates", ["", "2024", "Mar 2021", "Mar 2021 - Jan 2025"])
def test_only_dates_that_end_in_present_are_current(cfg, dates):  # noqa: F811
    assert "say it in the past tense" in fails(held(cfg, ("Network Analyst", dates, ENDED[2])), "I am a Network Analyst.", "exp1_b1")


def test_the_same_title_in_a_later_job_that_goes_on(cfg):  # noqa: F811
    m = held(cfg, ("Network Analyst", "Feb 2025 - Present", "Mapped 5 sites."), ENDED)
    assert "ended" not in fails(m, "I am a Network Analyst.", "exp2_b1")


def test_a_cover_letter_and_your_own_words(cfg):  # noqa: F811
    m = held(cfg, ENDED, kind="cover_letter")
    assert "ended in Jan 2025" in fails(m, "I am a Network Analyst.", "exp1_b1")
    s = Sentence("I am a Network Analyst.", [], by="you")
    m.check_sentence(s)
    assert s.problems == [] and any("ended in Jan 2025" in n for n in s.notes)
    assert "past tense" in m.system and m.payload()["matches"][0]["current"] is False


def test_the_ai_is_told_what_is_current(cfg):  # noqa: F811
    assert held(cfg, ENDED).payload()["matches"][0]["current"] is False and held(cfg, NOW).payload()["matches"][0]["current"] is True


# ------------------------------------------------------------------ what the opener leads with

def test_who_you_are_is_what_is_current(cfg):  # noqa: F811
    recent, old, coming = (f"Master of Science in Security\t{month(n)}" for n in (2, 40, -5))
    certs = ["CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2024"]
    assert held(cfg, NOW, education=[recent])._who() == ("I'm currently a Network Analyst", "exp1_b1")
    assert held(cfg, ENDED, education=[recent], certifications=certs)._who() == ("I recently finished my Master of Science in Security", "degree_1")
    assert held(cfg, ENDED, education=[old, coming], certifications=certs)._who() == ("I'm finishing my Master of Science in Security", "degree_2")
    assert held(cfg, ENDED, education=[old], certifications=certs)._who() == ("I hold the CompTIA Security+ certification", "cert_1")
    assert held(cfg, ENDED, education=[old])._who() == ("I hold a Master of Science in Security", "degree_1")
    assert held(cfg, ENDED)._who() == ("I worked as a Network Analyst", "exp1_b1")


def test_recently_is_only_for_a_degree_of_the_last_twelve_months(cfg):  # noqa: F811
    text = "I recently finished my Master of Science in Security."
    for back, fine in ((0, True), (2, True), (11, True), (12, False), (40, False)):
        line = f"Master of Science in Security\t{month(back)}"
        assert _recent(line) is fine
        said = fails(held(cfg, ENDED, education=[line]), text, "degree_1")
        assert (said == "") is fine and (fine or "word for time" in said), (back, said)
    assert "still to come" in fails(held(cfg, ENDED, education=[f"Master of Science in Security\t{month(-5)}"]), text, "degree_1")
    assert "word for time" in fails(held(cfg, ENDED), "I recently monitored branch traffic with Wireshark at [job 1].", "exp1_b1")


@pytest.mark.parametrize("kind", SHORT)
@pytest.mark.parametrize("job,education", [(ENDED, 2), (NOW, 40), (ENDED, 40)])
def test_every_example_opener_passes(cfg, kind, job, education):  # noqa: F811
    m = held(cfg, job, kind=kind, education=[f"Master of Science in Security\t{month(education)}"], certifications=["CompTIA Security+"])
    if kind == "follow_up":
        m = held_follow_up(cfg)
    openers = message_openers(kind, *m.opener())
    assert len(set(openers)) >= 4
    who, sid = m._who()
    for text in openers:
        ids = [sid] if who in text else []
        assert fails(m, text, *ids) == "", (text, fails(m, text, *ids))
        assert not m._is_ask(text) and text in m.system, text
        assert not text.startswith("I am a ") and "reaching out" not in text


def held_follow_up(cfg):  # noqa: F811
    return Maker(made_run(), MASTER, Inputs("follow_up"), cfg, {"text": "Hello.", "sent_on": "", "linkedin": False, "used": set()})


def test_openers_without_a_company_or_a_title(cfg):  # noqa: F811
    for run in (made_run(company=""), made_run(role=""), made_run(role="Help Desk Technician")):
        m = Maker(run, MASTER, Inputs("cold_email"), cfg)
        for text in message_openers("cold_email", *m.opener()):
            assert "  " not in text and "Help Desk" not in text and "{" not in text and "at ." not in text and "the open role" in text or run["role"] == ROLE


@pytest.mark.parametrize("kind,text", [(k, t) for k, rows in MESSAGE_THANKS.items() for t in rows])
def test_every_example_thank_you_passes(make, kind, text):  # noqa: F811
    d = whole(of_kind(make, kind), (1, WHO), (1, ASK), (1, text))
    assert d.verified, d.all_problems
    assert not any("thank" in n or "asks" in n for n in d.style_notes), d.style_notes


def test_the_prompt_has_several_and_forbids_the_worn_opener(make):  # noqa: F811
    assert set(MESSAGE_THANKS) == set(SHORT) - {"connection_note"} and all(len(set(t)) >= 4 for t in MESSAGE_THANKS.values())
    for kind in SHORT:
        said = make(kind).system
        assert 'Never start with "I am a [title] reaching out"' in said and "past tense" in said
        assert all(t in said for t in MESSAGE_THANKS.get(kind, []))
    assert len({message_prompt("cold_email", n).split("Ways to thank, as examples: ")[1].split(" / ")[0] for n in range(4)}) == 4
    assert set(MESSAGE_ASKS) == set(SHORT)


# ------------------------------------------------------------------ repetition

def test_an_employer_named_twice_is_noted(make):  # noqa: F811
    m = make()
    once = (1, "At [job 1] I scanned 90 servers with Nessus every quarter.", "exp1_b2")
    twice = (1, "At [job 1] I listed the open findings.", "exp1_b2")
    def notes(*rows):
        return [n for n in whole(m, (1, WHO), *rows, (1, ASK), (1, THANKS)).style_notes if "named" in n]
    assert notes(once, twice) == [f"{MASTER['experience'][0]['company']} is named 2 times; once is enough"]
    assert notes(once) == notes(once, (1, "At my analyst job I listed the open findings.", "exp1_b2")) == []
    letter = make("cover_letter").draft([Sentence(once[1], [once[2]]), Sentence(twice[1], [twice[2]])])     # there, only side by side
    assert [n for n in letter.style_notes if "named" in n] == [f"{MASTER['experience'][0]['company']} is named in two sentences in a row"]


def test_the_same_thank_you_as_last_time_is_noted(cfg):  # noqa: F811
    def maker(before):
        return Maker(made_run(), MASTER, Inputs("cold_email", to_name="Dana Whitlock"), cfg, before=before)
    def notes(thanks, before):
        return maker(before).draft([Sentence(WHO), Sentence(ASK), Sentence(thanks)]).style_notes
    assert SAME_THANKS in notes(THANKS, f"Hello. {THANKS}") and SAME_THANKS in notes(THANKS.lower(), THANKS)
    assert SAME_THANKS not in notes("Thanks for your help.", THANKS) and SAME_THANKS not in notes(THANKS, "")
    d = maker(THANKS).draft([Sentence(WHO), Sentence(ASK), Sentence(THANKS)])
    assert SAME_THANKS in maker("").recheck(d).style_notes                  # the other message was deleted since


# ------------------------------------------------------------------ the company sentence

@pytest.mark.parametrize("text", [WHY, "I know you support federal agencies with managed security services.", f"{COMPANY} supports federal agencies."])
def test_a_company_sentence_that_stands_alone_is_noted(make, text):  # noqa: F811
    m = make(why_company=WHY)
    assert any("stands alone" in n for n in whole(m, (1, WHO), (1, text, "why_company"), (1, ASK), (1, THANKS)).style_notes)


@pytest.mark.parametrize("text", ["I'm writing to you because you support federal agencies with managed security services.",
                                  f"I'm applying at {COMPANY} because you support federal agencies with managed security services.",
                                  "You support federal agencies with managed security services, and that is why I'm applying."])
def test_a_company_sentence_that_says_why_you_write_passes(make, text):  # noqa: F811
    m = make(why_company=WHY)
    d = whole(m, (1, WHO), (1, text, "why_company"), (1, ASK), (1, THANKS))
    assert d.verified and not any("stands alone" in n for n in d.style_notes), (d.all_problems, d.style_notes)
    assert "because you" in m.system
