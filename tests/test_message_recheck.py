"""A saved letter or message is checked again with the current rules when it is opened, without the AI.
The original result stays in the history. Made-up data, but for the last test: it opens the real run 3
letter from a temporary copy of the history on this computer, and is skipped anywhere else."""
from __future__ import annotations

import copy
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from resume_forge import llm
from resume_forge.history import History
from resume_forge.messages import Draft, Inputs, Maker
from test_message_pages import copied, words, write
from test_message_pages import site  # noqa: F401 (fixture)
from test_message_titles import JOBS, ROLE, THE_BUG
from test_messages import all_lines, ASK, COMPANY, MASTER, NESSUS, FakeAI, cfg, made_run  # noqa: F401 (fixture)
from test_wizard import BASE

HISTORY = Path(__file__).resolve().parents[1] / "history" / "history.db"
SAID = "Rechecked with updated rules"
WHY = "gives you the job title Cyber Security Analyst"
OK = "As a Help Desk Intern, I closed 30 tickets a month about VPN access."


@pytest.fixture
def letter(cfg, tmp_path, monkeypatch):  # noqa: F811
    """(browser, history path): a cover letter like the one of run 3, saved as Proven by the older rules."""
    from resume_forge.web.app import create_app
    monkeypatch.setattr(llm, "make_client", lambda p: pytest.fail("the AI was asked"))
    run, master = made_run(role=ROLE), copy.deepcopy(MASTER)
    for n, (job, (title, text)) in enumerate(zip(master["experience"], JOBS), 1):
        job.update(title=title, bullets=[{"id": f"exp{n}_b1", "text": text}])
    path = tmp_path / "h.db"
    cfg.update(history_file=str(path))
    h = History(path)
    rid = h.record_run(master=master, jd_raw=run["jd_raw"], company=COMPANY, role=ROLE, requirements=run["requirements"], scores={},
                       plan={**run["plan"], "experience": master["experience"], "header_links": []}, status="verified")
    old = Maker(h.run(rid), master, Inputs("cover_letter"), cfg).write(FakeAI((THE_BUG, "exp1_b1"), (OK, "exp3_b1"), (ASK,)))
    old.sentences[0].problems, old.sentences[0].notes = [], []              # what the older rules said
    old.retry = {}
    assert old.verified, [s.problems for s in old.sentences]
    pdf = tmp_path / "Alex_Rivera_Cover_Letter_Example.pdf"
    pdf.write_bytes(b"%PDF fake")
    h.save_message(rid, Inputs("cover_letter"), old, {"pdf": pdf})
    h.close()
    return TestClient(create_app(cfg), base_url=BASE, headers={"origin": BASE}), path


def stored(path):
    h = History(path)
    try:
        return h.message(1, 1)
    finally:
        h.close()


def test_opening_the_letter_shows_the_new_result_and_what_changed(letter):
    web, path = letter
    page = web.get("/runs/1/messages/1").text
    text = words(page)
    assert SAID in text and WHY in text and "Unverified" in text and "Verified" in text       # now, and before
    changed = words(page[page.index('id="rechecked"'):page.index("</section>", page.index('id="rechecked"'))])
    assert THE_BUG in changed and WHY in changed and OK not in changed
    assert "Copy (unverified)" in text and "Download .pdf (unverified)" in text
    assert THE_BUG in copied(page)                                              # the text itself is not touched


def test_the_original_result_stays_in_the_history(letter, tmp_path):
    web, path = letter
    con = sqlite3.connect(path)
    before = con.execute("SELECT status, draft, report, created_at, edited_at FROM messages").fetchone()
    web.get("/runs/1/messages/1")
    assert con.execute("SELECT status, draft, report, created_at, edited_at FROM messages").fetchone() == before
    con.close()
    m = stored(path)
    assert m["status"] == "unverified" and WHY in " ".join(m["draft"].all_problems) and WHY in m["report"]
    assert m["original"]["status"] == "verified" and m["original"]["draft"].verified and WHY not in m["original"]["report"]
    assert "Original result" in words(web.get("/runs/1/messages/1").text)
    h = History(path)
    names = {p.name for p in h.export(1, tmp_path / "out")}
    h.close()
    assert {"1_cover_letter_report.md", "1_cover_letter_original_report.md"} <= names


def test_every_list_and_download_follows_the_new_result(letter):
    web, path = letter
    assert "(unverified)" not in words(web.get("/").text)                       # not opened yet
    web.get("/runs/1/messages/1")
    assert "(unverified)" in words(web.get("/").text) and "Unverified" in words(web.get("/runs/1/messages").text)
    assert "Alex_Rivera_Cover_Letter_Example_UNVERIFIED.pdf" in web.get("/runs/1/messages/1/files/pdf").headers["content-disposition"]


def test_opening_it_again_says_the_same_and_saves_once(letter):
    web, path = letter
    first = web.get("/runs/1/messages/1").text
    when = stored(path)["rechecked_at"]
    assert web.get("/runs/1/messages/1").text == first and stored(path)["rechecked_at"] == when


def test_a_rule_that_got_milder_is_shown_too(letter):
    web, path = letter
    con = sqlite3.connect(path)
    import json
    d = json.loads(con.execute("SELECT draft FROM messages").fetchone()[0])
    d["sentences"][1]["problems"] = ["has no source for: closed"]
    d["sentences"][0].update(text=THE_BUG.replace(ROLE, "Network Analyst"))
    con.execute("UPDATE messages SET draft=?, status='unverified'", (json.dumps(d),))
    con.commit()
    con.close()
    text = words(web.get("/runs/1/messages/1").text)
    assert SAID in text and "No longer: has no source for: closed" in text.replace("  ", " ") and stored(path)["status"] == "verified"


def test_a_message_with_the_same_result_says_nothing(site):  # noqa: F811
    web, ai = site
    first = "At [job 1] I scanned 90 servers with Nessus every quarter and listed the open findings."
    ai.sentences = [(first, "exp1_b2"), ("At [job 1] I scanned 900 servers with Nessus.", "exp1_b2"), (ASK,)]
    url = write(web, why_role="I like log work.", to_name="Dana Whitlock", how="Met at a job fair")
    for _ in range(2):
        assert SAID not in web.get(url).text
    body = "At Example Networks I taught 3 classes.\n\n" + NESSUS + " " + ASK
    web.post(url + "/edit", data={"body": body})
    assert SAID not in web.get(url).text and len(ai.calls) == 2       # written, and written again once
    ai.sentences = [("I wrote to you on December 20 about the role.", "sent"), (ASK,)]
    web.post(url + "/sent", data={"date": "2026-12-20"})
    after = write(web, "follow_up", earlier="1")
    web.post(url + "/delete", data={"sure": "yes"})                             # its date is still the source
    assert SAID not in web.get(after).text and "Unverified" not in words(web.get(after).text)


def test_saving_the_same_text_keeps_the_original_and_an_edit_starts_over(site, tmp_path):  # noqa: F811
    web, ai = site
    url = write(web)
    path = tmp_path / "h.db"
    con = sqlite3.connect(path)
    con.execute("""UPDATE messages SET draft=replace(draft, '"problems": []', '"problems": ["an old rule"]'), status='unverified'""")
    con.commit()
    con.close()
    page = web.get(url).text
    assert SAID in page
    web.post(url + "/edit", data={"body": NESSUS + " " + ASK})
    assert stored(path)["original"]["status"] == "unverified" and SAID in web.get(url).text
    web.post(url + "/edit", data={"body": NESSUS + " Thank you. " + ASK})
    assert stored(path)["original"] is None and SAID not in web.get(url).text


def test_the_real_run_3_letter(cfg, tmp_path, monkeypatch):  # noqa: F811
    """The letter that showed the bug, from a copy: its opening now fails, and the text and the old result stay."""
    if not HISTORY.exists():
        pytest.skip("needs history/history.db (never committed)")
    path = tmp_path / "copy.db"
    real, mine = sqlite3.connect(f"file:{HISTORY.as_posix()}?mode=ro", uri=True), sqlite3.connect(path)
    try:
        real.backup(mine)
    finally:
        real.close()
        mine.close()
    try:
        h = History(path)
        try:
            found = [(r["id"], m["id"]) for r in h.runs() for m in h.messages(r["id"])
                     if (m["original"] or m)["draft"].sentences[0].text.startswith(f"As a {ROLE}")]   # not quoted: it is a real letter
        finally:
            h.close()
        if not found:
            pytest.skip("the run 3 letter is no longer in the history")
        from resume_forge.web.app import create_app
        monkeypatch.setattr(llm, "make_client", lambda p: pytest.fail("the AI was asked"))
        cfg.update(history_file=str(path))
        rid, mid = found[0]
        page = words(TestClient(create_app(cfg), base_url=BASE, headers={"origin": BASE}).get(f"/runs/{rid}/messages/{mid}").text)
        assert SAID in page and WHY in page
        h = History(path)
        m = h.message(rid, mid)
        h.close()
        old, new = m["original"]["draft"], m["draft"]
        assert old.sentences[0].problems == [] and any(WHY in p for p in new.sentences[0].problems)
        assert new.text == old.text and all(
            {p.split(":")[0] for p in a.problems} <= {p.split(":")[0] for p in b.problems} for a, b in zip(old.sentences, new.sentences))
    finally:                                        # it holds a real resume: do not leave copies behind
        for f in tmp_path.rglob("*.db*"):
            f.unlink()


def test_a_message_that_cannot_be_rechecked_still_opens(letter, monkeypatch):
    from resume_forge.llm import LLMError
    web, path = letter

    def broken(self, old):
        raise LLMError("messages.cold_email in config.yaml must be two word counts")
    monkeypatch.setattr(Maker, "recheck", broken)
    page = web.get("/runs/1/messages/1")
    assert page.status_code == 200 and THE_BUG in words(page.text) and SAID not in page.text
