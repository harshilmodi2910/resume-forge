"""Messages in the history file (step 6b): saved with their run, sent dates, export, delete, and the
upgrade of an older history with a backup first. Made-up data and a temporary database."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from resume_forge import history
from resume_forge.history import SCHEMA, History
from resume_forge.messages import Draft, Inputs, Sentence, Source
from test_history import record


def draft(text="I reviewed 40 phishing alerts each week in Splunk.", kind="cold_email", problems=()):
    return Draft(kind, "Hi Dana,", "Best regards,\nAlex Rivera", "SOC Analyst at Example Corp",
                 [Sentence(text, ["exp1_b1"], problems=list(problems))],
                 {"exp1_b1": Source("Network Analyst", "Reviewed 40 phishing alerts each week in Splunk.", "job")},
                 provider={"provider": "groq", "model": "m", "failed": []})


INPUTS = Inputs("cold_email", why_role="I like log work.", to_name="Dana Whitlock", to_role="Recruiter", how="Met at a job fair")


@pytest.fixture
def h(tmp_path):
    db = History(tmp_path / "history" / "history.db")
    yield db
    db.close()


@pytest.fixture
def rid(h, tmp_path):
    return record(h, tmp_path)


def old_history(tmp_path):
    """A version 1 history with one run, as it was before messages."""
    path = tmp_path / "old" / "history.db"
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + "PRAGMA user_version = 1;"
                      "INSERT INTO masters VALUES (1, '2026-12-01T10:00:00', 'm.docx', '', 'h', '{}', '');"
                      "INSERT INTO jobs VALUES (1, '2026-12-01T10:00:00', 'Old Co', 'Analyst', 'posting', '', 'j');"
                      "INSERT INTO runs (id, created_at, master_id, job_id, company, role, status) "
                      "VALUES (7, '2026-12-01T10:00:00', 1, 1, 'Old Co', 'Analyst', 'verified');"
                      "INSERT INTO run_status VALUES (1, 7, 'applied', '2026-12-02', 'site', '2026-12-02T10:00:00');")
    con.close()
    return path


# ------------------------------------------------------------------ upgrade

def test_an_older_history_is_backed_up_and_then_upgraded(tmp_path):
    path = old_history(tmp_path)
    h = History(path)
    r = h.run(7)
    assert r["company"] == "Old Co" and r["status_log"][0]["status"] == "applied" and h.messages(7) == []
    h.close()
    copies = list((path.parent / "backups").glob("*.db"))
    assert len(copies) == 1
    con = sqlite3.connect(copies[0])
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1 and con.execute("SELECT id FROM runs").fetchall() == [(7,)]
    con.close()
    History(path).close()                       # only once
    assert len(list((path.parent / "backups").glob("*.db"))) == 1


def test_without_a_backup_nothing_is_upgraded(tmp_path, monkeypatch):
    path = old_history(tmp_path)
    before = path.read_bytes()

    def full(*a):
        raise OSError("disk full")
    monkeypatch.setattr(history, "_back_up", full)
    with pytest.raises(OSError, match="disk full"):
        History(path)
    assert path.read_bytes() == before


def test_a_new_history_needs_no_backup(tmp_path, h):
    assert not (tmp_path / "history" / "backups").exists()


# ------------------------------------------------------------------ save and reopen

def test_a_message_reopens_exactly_as_it_was(h, rid):
    d = draft(problems=["numbers or dates not in its sources: 41"])
    mid = h.save_message(rid, INPUTS, d)
    m = h.message(rid, mid)
    assert m["draft"] == d and m["inputs"] == INPUTS and m["draft"].text == d.text
    assert (m["kind"], m["recipient"], m["status"], m["sent_on"], m["earlier_id"]) == \
        ("cold_email", "Dana Whitlock", "unverified", "", None)
    assert m["created_at"][:4].isdigit() and "# Cold email" in m["report"]
    with pytest.raises(LookupError):
        h.message(rid + 1, mid)                 # another run's address does not open it
    with pytest.raises(LookupError):
        h.save_message(99, INPUTS, d)


def test_an_edit_replaces_the_text_and_keeps_the_message(h, rid):
    mid = h.save_message(rid, INPUTS, draft(problems=["x"]))
    h.mark_sent(rid, mid, "2026-12-26")
    h.update_message(rid, mid, draft("Thank you for your time."))
    m = h.message(rid, mid)
    assert m["draft"].body == "Thank you for your time." and m["status"] == "verified" and m["edited_at"]
    assert m["sent_on"] == "2026-12-26" and len(h.messages(rid)) == 1


def test_mark_as_sent_with_a_date(h, rid):
    mid = h.save_message(rid, INPUTS, draft())
    h.mark_sent(rid, mid, "2026-12-26")
    assert h.message(rid, mid)["sent_on"] == "2026-12-26"
    assert h.runs()[0]["messages"] == [{"id": mid, "kind": "cold_email", "recipient": "Dana Whitlock",
                                        "status": "verified", "sent_on": "2026-12-26"}]
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        h.mark_sent(rid, mid, "tomorrow")
    h.mark_sent(rid, mid, "")                   # a mistake can be undone
    assert h.message(rid, mid)["sent_on"] == ""


def test_a_follow_up_remembers_the_message_it_follows(h, rid, tmp_path):
    first = h.save_message(rid, INPUTS, draft())
    second = h.save_message(rid, Inputs("follow_up"), draft(kind="follow_up"), earlier=first)
    assert h.message(rid, second)["earlier_id"] == first
    other = record(h, tmp_path, jd="Another posting.")
    with pytest.raises(LookupError):
        h.save_message(other, Inputs("follow_up"), draft(kind="follow_up"), earlier=first)


def test_letter_files_are_kept_and_replaced_together(h, rid, tmp_path):
    a, b = tmp_path / "L.docx", tmp_path / "L.pdf"
    a.write_bytes(b"one")
    b.write_bytes(b"one pdf")
    mid = h.save_message(rid, Inputs("cover_letter"), draft(kind="cover_letter"), files={"docx": a, "pdf": b})
    a.write_bytes(b"two")
    assert {f["kind"]: f["data"] for f in h.message(rid, mid)["files"]} == {"docx": b"one", "pdf": b"one pdf"}
    h.update_message(rid, mid, draft(kind="cover_letter"), files={"docx": a, "pdf": b})
    assert {f["kind"]: f["data"] for f in h.message(rid, mid)["files"]} == {"docx": b"two", "pdf": b"one pdf"}


# ------------------------------------------------------------------ export and delete

def test_export_and_delete_include_messages(h, rid, tmp_path):
    a = tmp_path / "Letter.docx"
    a.write_bytes(b"letter")
    first = h.save_message(rid, INPUTS, draft())
    h.save_message(rid, Inputs("cover_letter"), draft(kind="cover_letter"), files={"docx": a})
    h.save_message(rid, Inputs("follow_up"), draft(kind="follow_up"), earlier=first)
    out = h.export(rid, tmp_path / "export")
    names = {str(p.relative_to(tmp_path / "export")).replace("\\", "/") for p in out}
    assert {f"messages/{first}_cold_email.txt", f"messages/{first}_cold_email_report.md"} <= names
    assert any(n.endswith("Letter.docx") for n in names)
    text = (tmp_path / "export" / "messages" / f"{first}_cold_email.txt").read_text(encoding="utf-8")
    assert text.startswith("Subject: SOC Analyst at Example Corp\n\nHi Dana,") and "Best regards" in text
    assert "3 messages" in h.deletion_preview(rid)
    h.delete_run(rid)
    assert h.con.execute("SELECT (SELECT COUNT(*) FROM messages), (SELECT COUNT(*) FROM message_files)").fetchone()[:] == (0, 0)
    h.close()
    assert b"Dana Whitlock" not in Path(h.path).read_bytes()


def test_one_message_can_be_deleted(h, rid):
    first = h.save_message(rid, INPUTS, draft())
    second = h.save_message(rid, Inputs("follow_up"), draft(kind="follow_up"), earlier=first)
    h.delete_message(rid, first)
    assert [m["id"] for m in h.messages(rid)] == [second] and h.message(rid, second)["earlier_id"] is None
