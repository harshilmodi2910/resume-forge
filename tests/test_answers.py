"""The Answer bank file, the counter, splitting a pasted list, and the checks on saved answers. Made-up data, no AI."""
from __future__ import annotations

import json
import sqlite3

import pytest
import yaml

from resume_forge import answers, tracker
from resume_forge.history import MIGRATIONS, SCHEMA, History
from test_history import MASTER, record
from test_history_actions import h  # noqa: F401 (fixture)
from test_tracker import made, run

SCHOOL = {**MASTER, "experience": [{**MASTER["experience"][0], "title": "Junior Security Analyst"}],
          "education": ["Master of Science (MS) in Cybersecurity\tGPA: 3.85 | May 2025", "Example State University\tAustin, TX",
                        "Bachelor of Technology (BT) in Computer Engineering\tMay 2022", "Example Institute\tPune, India"],
          "certifications": ["CompTIA Security+ (SY0-701) | CompTIA - Issued Jan 2025", "AWS Certified Cloud Practitioner (CLF-C02) | Amazon - Issued Mar 2024"]}
BANK = {"fields": {"total_years": {"answer": "3", "note": ""}, "security_years": {"answer": "2 years", "note": ""}, "python_years": {"answer": "4+", "note": ""}}, "extra": []}

# (text, characters, words): the page's script is tested with the same rows
COUNTS = [("", 0, 0), ("abc", 3, 1), (" a  b ", 6, 2), ("Hi, there!", 10, 2), ("one\ntwo", 7, 2), ("one\r\ntwo", 7, 2), ("\n\nx\n", 4, 1), ("it's 24/7 - ok", 14, 4),
          ("caf\u00e9", 4, 1), ("ok \U0001f44d", 5, 2), ("a\u00a0b\tc", 5, 3), ("x" * 500, 500, 1)]


# ------------------------------------------------------------------ the counter

@pytest.mark.parametrize("text,characters,words", COUNTS)
def test_every_character_and_word_is_counted(text, characters, words):
    assert (answers.characters(text), answers.words(text)) == (characters, words)


@pytest.mark.parametrize("n,unit,most,tone,said", [
    (312, "characters", 500, "", "312 / 500 characters"), (449, "characters", 500, "", "449 / 500 characters"), (450, "characters", 500, "warn", "450 / 500 characters"),
    (500, "characters", 500, "warn", "500 / 500 characters"), (514, "characters", 500, "fail", "514 / 500 characters"), (42, "", 0, "", "42 characters")])
def test_the_counter_says_how_it_stands(n, unit, most, tone, said):
    c = answers.counted("x" * n, unit, most)
    assert (c["tone"], c["said"], c["cut"]) == (tone, said, max(0, n - most) if most else 0)


def test_words_have_a_limit_too():
    assert answers.counted("a b c d", "words", 3) == {"used": 4, "tone": "fail", "said": "4 / 3 words", "cut": 1}
    assert answers.counted("a  b\nc", "words", 10)["said"] == "3 / 10 words"


# ------------------------------------------------------------------ pasting a list

MINE = """1. Why do you want to work at Example Harbor?

```
I like clinic work, and I ran alert review for one year.

I also wrote the runbook: 12 steps.
```
Characters: 92 / 500

2. Describe your Splunk experience.

```
I reviewed 40 alerts a week in Splunk.
```
Words: 8

3. What is your notice period?
```text
Two weeks.
```
Characters: 10 / 50
"""


def test_the_format_of_my_chat():
    a, b, c = answers.split(MINE)
    assert a == {"number": 1, "question": "Why do you want to work at Example Harbor?", "unit": "characters", "most": 500, "note": "",
                 "answer": "I like clinic work, and I ran alert review for one year.\n\nI also wrote the runbook: 12 steps."}
    assert (b["question"], b["unit"], b["most"], b["answer"]) == ("Describe your Splunk experience.", "", 0, "I reviewed 40 alerts a week in Splunk.")
    assert (c["unit"], c["most"], c["answer"]) == ("characters", 50, "Two weeks.")
    for x in (a, b, c):
        assert not any(w in x["answer"] for w in ("```", "Characters:", "Words:", "1.", x["question"]))


@pytest.mark.parametrize("text,answer", [
    ("1. Q one?\n\n```\n  two spaces, 1. a number\n2. another line\nCharacters: 3 / 4\n```\nCharacters: 55 / 100", "  two spaces, 1. a number\n2. another line\nCharacters: 3 / 4"),
    ("1. Q one?\n   ```\n   In a list.\n     More.\n   ```\n   Characters: 10 / 100", "In a list.\n  More."),
    ("1. Q one?\r\n\r\n```\r\nLine one\r\nLine two\r\n```\r\nCharacters: 17 / 100\r\n", "Line one\nLine two"),
    ("1. **Q one?**\n\n~~~\nTilde.\n~~~\n\n**Characters: 6 / 100**", "Tilde."),
    ("1. Q one?\n````\nHas ``` inside\n````\nCharacters: 14/100", "Has ``` inside")])
def test_only_what_is_in_the_code_block_is_the_answer(text, answer):
    (x,) = answers.split(text)
    assert (x["question"], x["answer"], x["unit"], x["most"]) == ("Q one?", answer, "characters", 100)


def test_numbers_alone_and_other_headings():
    text = "```json\n{\"made_for\": \"x\"}\n1. not a question\n```\nHere are your answers:\n\n1.\n```\nFirst.\n```\nCharacters: 6 / 90\n\n### 3) Third?\n```\nThird.\n```\nWords: 1 / 50"
    a, b = answers.split(text)
    assert (a["number"], a["question"], a["answer"]) == (1, "", "First.")
    assert (b["number"], b["question"], b["answer"], b["unit"], b["most"]) == (3, "Third?", "Third.", "words", 50)


@pytest.mark.parametrize("said,unit,most,left", [
    ("Why us? (max 500 characters)", "characters", 500, "Why us? (max 500 characters)"), ("Why us? (1,000 characters including spaces)", "characters", 1000, None),
    ("Tell us in 200 words or less.", "words", 200, None), ("Write 200-300 words.", "words", 300, None), ("Why us?\nLimit: 250 words", "words", 250, "Why us?"),
    ("Why us?\nLimit: 500 characters including spaces", "characters", 500, "Why us?"), ("Write at least 100 words.", "", 0, None), ("Have you written 500 words a day?", "", 0, None)])
def test_a_limit_in_the_question_is_kept(said, unit, most, left):
    (x,) = answers.split(f"1. {said}\n\n```\nText.\n```\nWords: 1")
    assert (x["unit"], x["most"]) == (unit, most) and x["question"] == (left or said)


def test_a_list_copied_without_its_code_blocks():
    """What the mouse copies from a chat: the blocks are gone, the count lines are not."""
    a, b = answers.split("1. Why us?\n\nI like it.\nIt is near.\n\nCharacters: 21 / 500\n\n2. When can you start?\nIn two weeks.\nWords: 3")
    assert (a["question"], a["answer"], a["most"]) == ("Why us?", "I like it.\nIt is near.", 500) and (b["question"], b["answer"]) == ("When can you start?", "In two weeks.")


@pytest.mark.parametrize("text", ["", "Just some text.", "1. Q?\n```\nnever closed"])
def test_what_cannot_be_split_is_said(text):
    with pytest.raises(answers.SplitProblem):
        answers.split(text)


def test_two_blocks_for_one_question_are_pointed_out():
    (x,) = answers.split("1. Q?\n```\nA\n```\nor\n```\nB\n```")
    assert x["answer"] == "A" and "second code block" in x["note"]


# ------------------------------------------------------------------ sensitive questions and Copy for AI chat

@pytest.mark.parametrize("q", ["Are you legally authorized to work in the United States?", "Will you now or in the future require sponsorship?", "Do you need a visa?",
                               "Do you hold an active security clearance?", "What are your salary expectations?", "Desired compensation", "What is your gender?", "Race / Ethnicity",
                               "Are you a protected veteran?", "Do you have a disability?", "Voluntary self-identification", "Are you a U.S. citizen?"])
def test_sensitive_questions_are_known(q):
    assert answers.sensitive(q)


@pytest.mark.parametrize("q", ["Why do you want to work here?", "Describe a race condition you fixed.", "Years of Python?", "How do you disable an account?", "When can you start?"])
def test_plain_questions_are_not_sensitive(q):
    assert not answers.sensitive(q)


def test_the_block_has_questions_and_limits_only():
    rows = [{"question": "Why us?", "unit": "characters", "most": 500, "answer": "SAVED ONE", "private": False},
            {"question": "Do you need sponsorship?", "unit": "", "most": 0, "answer": "SECRET", "private": False},
            {"question": "Anything else?", "unit": "words", "most": 100, "answer": "SAVED TWO", "private": True},
            {"question": "Your best project?", "unit": "", "most": 0, "answer": "", "private": False}]
    text = answers.block(rows)
    assert "1. Why us?\n   Limit: 500 characters including spaces" in text and "4. Your best project?\n   Limit: none" in text
    for hidden in ("SAVED", "SECRET", "sponsorship", "Anything else"):
        assert hidden not in text
    assert answers.left_out(rows) == ["Do you need sponsorship?", "Anything else?"]
    assert answers.block([rows[1]]) == "" and answers.block([]) == ""


# ------------------------------------------------------------------ the checks

def found(answer, question="Tell us more.", unit="", most=0, added=(), bank=BANK, **kw):
    return answers.check({"question": question, "answer": answer, "unit": unit, "most": most, "private": False}, SCHOOL, bank, added, "Example Harbor", "SOC Analyst", **kw)


def facts(answer, question="Tell us more.", **kw):
    return [x["found"] for x in found(answer, question, **kw) if x["kind"] == "fact"]


def test_over_the_limit_is_red_with_what_to_cut():
    (x,) = [x for x in found("x" * 14, unit="characters", most=10) if x["kind"] == "limit"]
    assert x["tone"] == "fail" and "cut 4 characters" in x["found"]
    assert not [x for x in found("x" * 10, unit="characters", most=10) if x["kind"] == "limit"]


@pytest.mark.parametrize("answer,said,tone", [
    ("This work is crucial to me.", "crucial", "warn"), ("I work at [Company Name] now.", "[Company Name]", "fail"), ("I like it. Let me know if you need more.", "Let me know", "fail"),
    ("Here is my answer.", "Here is", "fail"), ("I **led** the lab.", "**", "fail"), ("I read logs \u2014 a lot.", "1 em or en dash", "warn"), ("I like it!", "1 exclamation mark", "warn"),
    ("I leverage tools daily.", "leverage", "warn"), ("I read logs - a lot of them.", "a spaced hyphen as a dash", "warn")])
def test_the_shared_writing_check_reads_answers(answer, said, tone):
    assert (said, tone) in [(x["found"], x["tone"]) for x in found(answer) if x["kind"] == "writing"]


def test_a_plain_answer_has_no_warning_and_no_note():
    assert found("I reviewed 40 alerts a week in Splunk.") == []


@pytest.mark.parametrize("answer,question,wrong", [
    ("I have 5 years of professional experience.", "", True), ("I have 3+ years of professional experience.", "", False), ("I have over 2 years of work experience.", "", True),
    ("I have three years of experience.", "", False), ("I have five years of experience.", "", True),
    ("I bring 4 years of security experience.", "", True), ("I bring 2 years of experience in cybersecurity.", "", False),
    ("I have written Python for 6 years.", "", True), ("I have 4 years of Python development.", "", False), ("I have 1 year of Python and 2 years of security work.", "", True),
    ("5", "How many years of Python experience do you have?", True), ("4", "How many years of Python experience do you have?", False),
    ("5 years", "How many years of professional experience do you have?", True), ("3 years", "Total years of work experience", False),
    ("I have 2 years of Splunk.", "", False), ("I have 2 years of experience with Splunk.", "", False), ("I moved here 6 years ago.", "", False), ("I did a 4-year degree.", "", False),
    ("Your team has 20 years of security experience.", "", False), ("In 5 years I want to lead a team.", "", False)])
def test_years_are_compared_with_the_bank(answer, question, wrong):
    assert bool([x for x in facts(answer, question or "Tell us more.") if "year" in x or x in ("5",)]) is wrong


def test_an_empty_bank_answer_is_not_compared():
    assert facts("I have 9 years of professional experience.", bank={"fields": {}, "extra": []}) == [] == facts("I have 9 years of experience.", bank=None)


@pytest.mark.parametrize("answer,question,wrong", [
    ("I graduated in May 2024.", "", True), ("I graduated in May 2025.", "", False), ("I finished my master's degree in 2025.", "", False), ("I finished my master's degree in 2022.", "", True),
    ("I earned my bachelor's degree in May 2022.", "", False), ("In December 2024 I graduated.", "", True), ("06/2025", "Graduation date", True), ("05/2025", "Graduation date", False),
    ("I started my degree in 2023.", "", False), ("I built the lab in June 2024.", "", False), ("My GPA is 3.9.", "", True), ("My GPA was 3.85 out of 4.0.", "", False),
    ("3.95", "What was your GPA?", True), ("3.85/4.0", "GPA", False)])
def test_dates_and_gpa_are_compared_with_the_master(answer, question, wrong):
    assert bool(facts(answer, question or "Tell us more.")) is wrong


@pytest.mark.parametrize("answer,wrong", [
    ("I hold CompTIA Security+ (SY0-601).", True), ("I hold CompTIA Security+ (SY0-701).", False), ("I am a certified CISSP.", True), ("I hold the CySA+ certification.", True),
    ("I am studying for CySA+ (CS0-003).", False), ("I passed Security+ in March 2024.", True), ("I passed Security+ in January 2025.", False),
    ("I hold AWS Certified Cloud Practitioner.", False), ("I hold AWS Certified Solutions Architect.", True), ("I fixed CVE-2024-3094 and read NIST SP 800-53.", False)])
def test_certifications_are_compared_with_the_master(answer, wrong):
    assert bool(facts(answer)) is wrong


@pytest.mark.parametrize("answer,wrong", [
    ("I worked as a Senior Security Engineer.", True), ("I worked as a Junior Security Analyst.", False), ("I was an analyst there.", False),
    ("I am applying for the SOC Analyst role.", False), ("I would like to work as a SOC Analyst.", False), ("I worked with a network engineer.", False)])
def test_only_titles_i_held(answer, wrong):
    assert bool(facts(answer)) is wrong


@pytest.mark.parametrize("answer,wrong", [("I have used CrowdStrike every day.", True), ("I am learning CrowdStrike now.", False), ("I have not used CrowdStrike yet.", False), ("I use Splunk.", False)])
def test_a_skill_added_without_proof_is_not_claimed(answer, wrong):
    assert bool(facts(answer, added=["CrowdStrike"])) is wrong


# ------------------------------------------------------------------ the bank file

def test_the_bank_is_kept_in_a_private_file(tmp_path):
    path = tmp_path / "answers.yaml"
    assert answers.load(path)["fields"]["total_years"] == {"answer": "", "note": ""}
    bank = answers.load(path)
    bank["fields"]["notice"] = {"answer": "Two weeks: from any Monday", "note": "ask\nfirst"}
    bank["extra"] = [{"label": "Pronouns on forms", "answer": "a\nb", "note": "", "private": True}]
    seen = answers.version(path)
    assert answers.save(path, bank, seen) == ""
    again = answers.load(path)
    assert again == bank and yaml.safe_load(path.read_text(encoding="utf-8"))
    with pytest.raises(answers.Changed):
        answers.save(path, bank, seen)
    kept = answers.save(path, {**bank, "extra": []}, answers.version(path))
    assert kept.startswith("answers.") and answers.load(tmp_path / kept) == bank
    path.write_text("a: [", encoding="utf-8")
    with pytest.raises(answers.BankProblem):
        answers.load(path)


# ------------------------------------------------------------------ in History and the Tracker

Q = {"question": "Why us?", "unit": "characters", "most": 500, "answer": " I like it. \n", "private": False}


def test_questions_belong_to_an_entry(h, tmp_path):  # noqa: F811
    rid, mid = record(h, tmp_path), made(h, tmp_path)
    one = h.save_question(rid, Q)
    h.save_question(rid, {**Q, "question": "Need a visa?", "answer": "SECRET-1"})
    h.save_question(f"M{mid}", Q)
    assert [(x["question"], x["answer"]) for x in h.questions(rid)] == [("Why us?", " I like it. \n"), ("Need a visa?", "SECRET-1")]
    assert h.questions(rid)[1]["private"] and not h.questions(rid)[0]["private"]
    h.save_question(rid, {**Q, "answer": "New"}, one)
    assert h.questions(rid)[0]["answer"] == "New" and len(h.questions(rid)) == 2
    with pytest.raises(LookupError):
        h.save_question(f"M{mid}", Q, one)
    export = dict(h.export_files(rid))["application_questions.txt"].decode()
    assert "Why us?" in export and "New" in export and "Need a visa?" in export and "SECRET-1" not in export and "Private, not exported" in export
    assert any("2 application questions" in x for x in h.deletion(rid)[0])
    h.delete_question(rid, one)
    h.delete_run(rid)
    assert [r[0] for r in h.con.execute("SELECT COUNT(*) FROM questions")] == [1]
    h.delete_made(mid)
    assert [r[0] for r in h.con.execute("SELECT COUNT(*) FROM questions")] == [0]


def test_the_tracker_counts_the_answers(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    h.save_question(1, Q)
    h.save_question(1, {**Q, "answer": ""})
    a = h.applications()[0]
    assert a["answers"] == 1 and a["answers_url"] == "/runs/1#questions" and tracker.cells(a)["Answers"] == "1 answer"
    h.save_question(1, Q)
    assert tracker.cells(h.applications()[0])["Answers"] == "2 answers"


def test_an_older_excel_file_gets_the_column_without_a_warning(h, tmp_path):  # noqa: F811
    import openpyxl
    run(h, tmp_path)
    h.save_question(1, Q)
    tracker.sync(h)
    path = tracker.path_for(h.path)                     # as the version before wrote it, and then you typed a note
    book = openpyxl.load_workbook(path)
    book.active.delete_cols(10)
    book.active.cell(2, 11).value = "Typed in Excel"
    book.save(path)
    written = {k: {c: v for c, v in row.items() if c != "Answers"} for k, row in tracker.state(h)["written"].items()}
    tracker._keep(h, written=written)
    assert tracker.sync(h)["notices"] == []
    sheet = openpyxl.load_workbook(path).active
    assert [c.value for c in sheet[1]][8:12] == ["Skills added without proof", "Answers", "Follow-up date", "Notes"]
    assert sheet.cell(2, 10).value == "1 answer" and sheet.cell(2, 12).value == "Typed in Excel" == h.applications()[0]["notes"]


def test_the_upgrade_keeps_everything_and_a_backup(tmp_path):
    (tmp_path / "history").mkdir()
    path = tmp_path / "history" / "history.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + "".join(sql + ";" for v, sql in MIGRATIONS if v <= 9) + "PRAGMA user_version = 9;")
    con.execute("INSERT INTO masters (saved_at, source_file, source_hash, content_hash, content, note) VALUES ('2026-01-01','','','x',?,'')", (json.dumps(MASTER),))
    con.commit()
    con.close()
    db = History(path)
    assert db.con.execute("PRAGMA user_version").fetchone()[0] == 10 and len(db.masters()) == 1
    db.close()
    assert list((tmp_path / "history" / "backups").glob("*version9.db"))
