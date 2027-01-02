"""The writing check: AI wording, patterns, leftovers and notes. Made-up text, no AI."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from resume_forge import signs
from resume_forge.applications import clean_link
from resume_forge.rules import BANNED_WORDS, chat_letter, message_prompt

ROOT = Path(__file__).resolve().parents[1]
ASKED = ["crucial", "pivotal", "key role", "vital", "significant shift", "valuable insights", "enhance", "showcase", "underscore", "highlight", "testament", "landscape",
         "tapestry", "intricate", "meticulous", "garner", "bolstered", "boasts", "vibrant", "foster", "evolving", "enduring", "align with", "resonate with", "Additionally",
         "serves as", "stands as", "represents", "functions as", "associated with", "in connection with", "connected to", "rather than", "according to",
         "based on available information", "while details are limited", "not widely documented", "despite these challenges"]
SAYS = {"highlight": "These notes highlight the risk.", "Additionally": "Additionally, I wrote the notes."}


def letter(text, **k):
    return signs.in_letter(text, **k)


def found(text, group="wording", **k):
    return [s["found"] for s in letter(text, **k) if s["group"] == group]


def resume(text, source=None, **k):
    return [(s["group"], s["found"]) for s in signs.in_resume([(text, source)], **k)]


# ------------------------------------------------------------------ the words

def test_the_list_is_the_one_asked_for():
    assert list(signs.SIGNS) == ASKED


def test_the_rules_file_and_the_code_have_the_same_words():
    text = (ROOT / "docs" / "cover_letter_rules.md").read_text(encoding="utf-8")
    line = next(x for x in text.splitlines() if x.startswith('- "crucial"'))
    assert re.findall(r'"([^"]+)"', line) == list(signs.SIGNS)


@pytest.mark.parametrize("word", ASKED)
def test_every_word_is_found_with_its_sentence(word):
    said = SAYS.get(word, f"This {word} the work.")
    (s,) = [x for x in letter(f"I scan servers. {said} I write notes.") if x["group"] == "wording"]
    assert s["sentence"] == said and s["found"].casefold() == word.casefold()


@pytest.mark.parametrize("text,said", [
    ("I enhanced the rules.", "enhanced"), ("It is enhancing the rules.", "enhancing"), ("Key roles matter.", "Key roles"), ("I served as the contact.", "served as"),
    ("It aligned with the plan.", "aligned with"), ("It resonates with me.", "resonates with"), ("It bolsters the team.", "bolsters"), ("It is a boast.", "boast"),
    ("The intricacies matter.", "intricacies"), ("I worked meticulously.", "meticulously"), ("They fostered it.", "fostered"), ("It represented a risk.", "represented"),
    ("The hosts connecting to it.", "connecting to"), ("It underscores this.", "underscores"), ("Threats evolve.", "evolve")])
def test_every_form_of_a_word_counts(text, said):
    assert found(text) == [said]


@pytest.mark.parametrize("text", ["Highlights of the week were in my notes.", "One highlight of my work was the audit.", "The highlight was the audit.",
                                  "I also wrote notes additionally.", "The representative called.", "I am connected.", "I play key parts."])
def test_what_is_not_the_word_passes(text):
    assert found(text) == []


@pytest.mark.parametrize("text", ["I highlighted the risk.", "The report highlights the risk.", "I want to highlight the audit.", "Highlighting risks is my job."])
def test_highlight_counts_as_a_verb(text):
    assert len(found(text)) == 1


def test_the_company_and_the_role_never_count():
    assert found("I would like to join Vital Health as a Landscape Analyst.", company="Vital Health", role="Landscape Analyst") == []
    assert found("This is vital to Vital Health.", company="Vital Health") == ["vital"]


def test_the_new_words_are_not_banned_words():
    """They only warn: no score, no failed check and no refused edit comes from them."""
    old = {"pivotal", "showcase", "landscape", "tapestry", "meticulous", "foster"}
    assert {w.casefold() for w in ASKED} & {w.casefold() for w in BANNED_WORDS} == old


@pytest.mark.parametrize("prompt", [message_prompt("cover_letter", who="I hold the Security+ certification"), message_prompt("cold_email"), chat_letter(True), chat_letter(False)])
def test_the_ai_is_asked_to_avoid_them(prompt):
    line = next(x for x in prompt.splitlines() if x.startswith("- Avoid these"))
    assert all(w in line for w in ASKED)


# ------------------------------------------------------------------ the patterns

@pytest.mark.parametrize("ing", ["highlighting", "reflecting", "ensuring", "contributing to", "showcasing", "underscoring", "emphasizing"])
def test_a_tacked_on_ending(ing):
    text = f"I scanned 90 servers, {ing} the need for patches."
    (s,) = [x for x in letter(text) if x["group"] == "wording"]
    assert s["sentence"] == text and ing in s["found"]


@pytest.mark.parametrize("text", ["Ensuring patches are on is my job.", "I spent a year ensuring patches were on.", "While ensuring uptime, I scanned servers.",
                                  "At work, ensuring uptime came first, and I wrote the notes."])
def test_no_tacked_on_ending(text):
    assert found(text) == []


@pytest.mark.parametrize("again", ["I know Splunk, Nessus and Wireshark.", "I use Wireshark, Splunk, and Nessus daily."])
def test_the_same_list_of_three_twice(again):
    first = "At Example Networks I used Splunk, Nessus and Wireshark."
    assert found(first) == [] and found(f"{first} I wrote notes.\n\n{again}") == ["the same list of three again: Splunk, Nessus and Wireshark"]


def test_lists_of_more_words_are_compared_by_their_key_words():
    assert found("I did incident response, log analysis and vulnerability scans. My work was vulnerability scan, incident response and log analysis.")
    assert found("I used Splunk, Nessus and Wireshark. I used Splunk, Nessus and Python.") == []


@pytest.mark.parametrize("text", ["It is not just a job, but a craft.", "I was not only fast but careful.", "It isn't just a job, but a craft.", "It is not a job, but a craft."])
def test_not_x_but_y(text):
    assert found(text) == ["not X, but Y"]


@pytest.mark.parametrize("text", ["I did not finish the exam, but I passed the course.", "I could not go, but the work was done by my team.", "I did not stop. But it was late."])
def test_a_plain_but_passes(text):
    assert found(text) == []


def test_y_rather_than_x_is_one_warning():
    assert found("I fix causes rather than symptoms.") == ["rather than"]


def test_a_spaced_hyphen():
    assert found("I like this role - it fits.") == ["a spaced hyphen as a dash"]
    assert found("I did entry-level work from 9 - 5 on on-call days.") == []


@pytest.mark.parametrize("verb", ["reflects", "signals", "marks", "demonstrates"])
@pytest.mark.parametrize("who", ["Example Harbor", "The company", "Your team", "Your team's focus on uptime", "Example Harbor's work with clinics"])
def test_a_verb_that_reads_meaning_into_the_company(who, verb):
    (one,) = found(f"{who} {verb} a care for safety.", company="Example Harbor")
    assert verb in one


@pytest.mark.parametrize("text", ["My report reflects the audit.", "The tool marks old hosts.", "I joined the team. The alert signals a risk."])
def test_another_subject_passes(text):
    assert found(text, company="Example Harbor") == []


def test_a_letter_without_marks_gets_only_a_note():
    plain = "I scan servers. I write notes."
    assert [s["group"] for s in letter(plain)] == ["note"]
    for mark in (":", ";", "(x)"):
        assert letter(f"I scan servers{mark} I write notes.") == []
    assert letter(plain, kind="cold_email") == []
    assert signs.counted(letter(plain)) == {"count": 0, "red": False}


# ------------------------------------------------------------------ leftovers

@pytest.mark.parametrize("text,said", [
    ("Dear [Company Name] team.", "[Company Name]"), ("I am [Your Name].", "[Your Name]"), ("I scan servers (Add a number here).", "(Add a number here)"),
    ("Since XX/2024 I scan servers.", "XX"), ("In 20XX I scanned servers.", "20XX"), ("Since May XX, 2024 I scan.", "XX"), ("INSERT the tool name.", "INSERT"),
    ("My work: PASTE_LETTER_HERE.", "PASTE_LETTER_HERE"), ("See https://www.example.com/job for more.", "example.com")])
def test_placeholders(text, said):
    for pasted in (True, False):
        assert said in " ".join(found(text, "leftover", pasted=pasted)), text
    assert any(g == "leftover" and said in f for g, f in resume(text, "I scan servers."))


CHAT = ["Here is your letter.", "Here's your letter.", "I hope this helps.", "Let me know if it fits.", "Would you like a shorter one?", "Certainly! I can do that.",
        "Of course, I can.", "Word count: 312", "Notes: I left out the address."]


@pytest.mark.parametrize("text", CHAT)
def test_chatbot_leftovers_in_pasted_text(text):
    whole = f"I scan servers.\n\n{text}\nI write notes (daily)."
    (s,) = [x for x in letter(whole, pasted=True) if x["group"] == "leftover"]
    assert s["sentence"].startswith(text.split(".")[0][:9])
    assert found(whole.replace("'", "\u2019"), "leftover", pasted=True)
    assert found(whole, "leftover", pasted=False) == []         # a message the tool writes may ask "let me know"
    assert ("leftover", s["found"]) in resume(text, None, pasted=True)


@pytest.mark.parametrize("text", ["I know here is where I learn.", "As a matter of course I log it.", "I will certainly come.", "My release notes: short and clear."])
def test_the_same_words_inside_a_sentence_pass(text):
    assert found(text, "leftover", pasted=True) == []


@pytest.mark.parametrize("text,said", [("I scan **90** servers.", "**"), ("## My letter", "##"), ("```\nI scan servers.\n```", "```"), ("See [my lab](https://lab.dev/x).", "[my lab](https://lab.dev/x)")])
def test_markdown_in_a_letter(text, said):
    assert said in found(text, "leftover")


def test_bold_and_links_are_expected_in_a_resume():
    assert resume("Scanned 90 servers with **Nessus** and [my lab](https://lab.dev/x).", "Scanned servers.") == []


# ------------------------------------------------------------------ the resume

def test_a_word_already_in_the_master_bullet_is_not_flagged():
    assert resume("Enhanced the vital rules on 90 hosts.", "Enhanced the vital rules on hosts.") == []
    assert resume("Enhanced the rules for vital hosts.", "Wrote the rules for vital hosts.") == [("wording", "Enhanced")]
    assert resume("Scanned hosts, ensuring patches.", "Scanned hosts, ensuring uptime.") == []
    assert resume("Scanned hosts - all of them.", "Scanned hosts - most of them.") == []


def test_a_bullet_without_a_source_is_all_new():
    assert resume("Enhanced the rules.") == [("wording", "Enhanced")]


def test_bold_does_not_hide_a_word():
    assert resume("Wrote **crucial** rules.", "Wrote rules.") == [("wording", "crucial")]


def test_added_skill_names_are_checked():
    said = signs.in_resume([], added=["Threat Landscape Mapping", "Splunk", "[Tool]"])
    assert [(s["group"], s["found"]) for s in said] == [("leftover", "[Tool]"), ("wording", "Landscape")]


def test_a_placeholder_that_is_in_the_master_is_not_flagged():
    assert signs.in_resume([("See example.com for it.", None)], known="My page is example.com") == []


def test_red_comes_first_and_both_count():
    said = letter("It is vital to [Company Name].")
    assert [s["group"] for s in said] == ["leftover", "wording", "note"] and signs.counted(said) == {"count": 2, "red": True}


# ------------------------------------------------------------------ links

@pytest.mark.parametrize("typed,kept", [
    ("https://jobs.dev/1?utm_source=mail&utm_medium=x&id=5", "https://jobs.dev/1?id=5"), ("https://jobs.dev/1?referrer=a", "https://jobs.dev/1"),
    ("https://jobs.dev/1?referer=a&gclid=1&fbclid=2&msclkid=3&mc_cid=4&mc_eid=5", "https://jobs.dev/1"),
    ("https://linkedin.com/jobs/view/1/?trk=a&trackingId=b%3D&refId=c&lipi=d&TrkInfo=e", "https://linkedin.com/jobs/view/1/"),
    ("https://jobs.dev/1?ref=a&source=b&src=c&from=d&position=2", "https://jobs.dev/1?ref=a&source=b&src=c&from=d&position=2"),
    ("https://jobs.dev/1?q=a%20b&empty=&UTM_Source=x#apply", "https://jobs.dev/1?q=a%20b&empty=#apply")])
def test_tracking_codes_are_taken_out_of_a_link(typed, kept):
    assert clean_link(typed) == kept
