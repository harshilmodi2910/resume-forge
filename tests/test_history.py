"""Run history and master versions (v2 plan, Section 7), plus application tracking.

A git-ignored SQLite file keeps every master version and every run, so a past run can be
reopened exactly as it was after the master changes. Made-up data and a temporary database.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import subprocess
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from resume_forge.history import STATUSES, History, compare_masters, record_run_safe

ROOT = Path(__file__).resolve().parents[1]

MASTER = {
    "header": ["Alex Rivera", "Austin, TX | alex.rivera@example.com"],
    "experience": [{"id": "exp1", "title": "Network Analyst", "company": "Example Co", "dates": "Jan 2024 - Aug 2024",
                    "bullets": [{"id": "exp1_b1", "text": "Reviewed 40 phishing alerts each week in Splunk."},
                                {"id": "exp1_b2", "text": "Analyzed 12 Windows servers each week."}]}],
    "projects": [{"id": "proj1", "name": "Home SOC Lab", "bullets": [
        {"id": "proj1_b1", "text": "Built a home lab with Wazuh and Sysmon."}]}],
    "skills": [{"id": "sk1", "label": "Tools", "items": ["Splunk", "Wazuh"]}],
    "certifications": ["CompTIA Security+"], "education": ["BS in Information Technology | May 2022"],
}
JD_RAW = "SOC Analyst at Example Corp. Contact jane@example.org. Splunk, phishing triage."
JD_CLEAN = "SOC Analyst at Example Corp. Contact [email removed]. Splunk, phishing triage."


def scores(a=88.0, b=70.6, c="pass", passed=True):
    return {"truth_gate": {"passed": passed, "summary": "Truth check: passed"},
            "layer_a": {"score": a, "band": "Strong"} if passed else None,
            "layer_b": {"score": b, "verdict": "Good match", "ceiling": 72.0} if passed else None,
            "layer_c": {"overall": c} if passed else None}


class Opaque:
    """Stands in for objects in a real plan that json cannot write (Selection)."""

    def __init__(self):
        self.total = 6


def files(tmp_path, name="Alex_Rivera_Resume_Example"):
    docx, pdf = tmp_path / f"{name}.docx", tmp_path / f"{name}.pdf"
    docx.write_bytes(b"PK fake docx " + name.encode())
    pdf.write_bytes(b"%PDF-1.7 fake pdf " + name.encode())
    return {"docx": docx, "pdf": pdf}


def record(h, tmp_path, master=MASTER, company="Example Corp", a=88.0, parent=None, tag="", passed=True,
           name="Alex_Rivera_Resume_Example", jd=JD_RAW):
    plan = {"experience": copy.deepcopy(master["experience"]), "selection": Opaque()}
    return h.record_run(master=master, master_source="master_resume.docx", jd_raw=jd, jd_clean=JD_CLEAN,
                        company=company, role="SOC Analyst",
                        requirements={"required_skills": ["Splunk"], "preferred_skills": []},
                        review={"mode": "auto", "rows": []}, approved={"sk1": ["Splunk", "Wazuh"]},
                        plan=plan, scores=scores(a=a, passed=passed), report="# Resume report\n\nall good\n",
                        diff="# Bullet changes\n", providers=[{"step": "tailoring", "provider": "groq"}],
                        config={"improve": {"target": 85}}, tag=tag, status="verified" if passed else "unverified",
                        exit_code=0 if passed else 2, files=files(tmp_path, name), parent=parent)


@pytest.fixture
def h(tmp_path):
    db = History(tmp_path / "history" / "history.db")
    yield db
    db.close()


# ------------------------------------------------------------------ storage

def test_database_is_created_with_a_schema_version(tmp_path, h):
    con = sqlite3.connect(tmp_path / "history" / "history.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 10
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"masters", "jobs", "runs", "files", "run_status", "letters", "messages", "message_files", "letter_boxes"} <= tables
    con.close()


def test_master_version_is_saved_once_per_content(h):
    a, new_a = h.save_master(MASTER, "master_resume.docx", "converted")
    b, new_b = h.save_master(copy.deepcopy(MASTER), "master_resume.docx", "converted")
    assert a == b and new_a and not new_b
    edited = copy.deepcopy(MASTER)
    edited["experience"][0]["bullets"][1]["text"] = "Analyzed 12 Windows servers every week."
    c, new_c = h.save_master(edited, "master.json", "edited by hand")
    assert new_c and c != a
    assert [m["id"] for m in h.masters()] == [a, c] and h.latest_master_id() == c
    assert h.master(a)["content"] == MASTER


def test_a_run_stores_every_field(h, tmp_path):
    rid = record(h, tmp_path)
    r = h.run(rid)
    assert r["company"] == "Example Corp" and r["role"] == "SOC Analyst"
    assert r["jd_raw"] == JD_RAW and r["jd_clean"] == JD_CLEAN
    assert r["requirements"]["required_skills"] == ["Splunk"] and r["approved"] == {"sk1": ["Splunk", "Wazuh"]}
    assert r["review"]["mode"] == "auto" and r["plan"]["experience"][0]["id"] == "exp1"
    assert r["scores"]["layer_a"]["score"] == 88.0 and r["report"].startswith("# Resume report")
    assert r["diff"].startswith("# Bullet changes") and r["providers"][0]["provider"] == "groq"
    assert r["config"]["improve"]["target"] == 85 and r["status"] == "verified" and r["exit_code"] == 0
    assert r["prompt_version"] and "git_commit" in r
    assert h.master(r["master_id"])["content"] == MASTER
    kinds = {f["kind"]: f for f in r["files"]}
    assert set(kinds) == {"docx", "pdf"}
    assert kinds["pdf"]["sha256"] == hashlib.sha256(kinds["pdf"]["data"]).hexdigest()
    assert kinds["docx"]["path"].endswith("Alex_Rivera_Resume_Example.docx")


def test_same_posting_twice_is_one_job(h, tmp_path):
    r1, r2 = record(h, tmp_path), record(h, tmp_path)
    assert h.run(r1)["job_id"] == h.run(r2)["job_id"]


def test_past_run_reopens_exactly_after_the_master_and_files_change(h, tmp_path):
    rid = record(h, tmp_path)
    old = {f["kind"]: f["sha256"] for f in h.run(rid)["files"]}
    newer = copy.deepcopy(MASTER)
    newer["skills"][0]["items"].append("Sysmon")
    record(h, tmp_path, master=newer, a=91.0)                  # same file names: the files on disk are overwritten
    (tmp_path / "Alex_Rivera_Resume_Example.pdf").unlink()
    out = h.export(rid, tmp_path / "export")
    names = {p.name for p in out}
    assert {"report.md", "diff.md", "master.json", "scores.json", "Alex_Rivera_Resume_Example.docx",
            "Alex_Rivera_Resume_Example.pdf"} <= names
    exported = {p.suffix: hashlib.sha256(p.read_bytes()).hexdigest() for p in out if p.suffix in (".docx", ".pdf")}
    assert exported == {".docx": old["docx"], ".pdf": old["pdf"]}
    assert json.loads((tmp_path / "export" / "master.json").read_text(encoding="utf-8")) == MASTER
    assert h.run(rid)["scores"]["layer_a"]["score"] == 88.0


def test_unverified_run_is_recorded_with_its_status(h, tmp_path):
    rid = record(h, tmp_path, passed=False)
    r = h.run(rid)
    assert r["status"] == "unverified" and r["exit_code"] == 2 and r["scores"]["layer_a"] is None


# ------------------------------------------------------------------ list and application tracking

def test_list_shows_scores_and_filters_by_company(h, tmp_path):
    record(h, tmp_path, company="Example Corp")
    record(h, tmp_path, company="Sample Bank", a=80.0)
    rows = h.runs()
    assert [r["company"] for r in rows] == ["Sample Bank", "Example Corp"]       # newest first
    assert rows[0]["layer_a"] == 80.0 and rows[0]["layer_b"] == 70.6 and rows[0]["layer_c"] == "pass"
    assert [r["company"] for r in h.runs(company="example")] == ["Example Corp"]
    assert len(h.runs(limit=1)) == 1


def test_mark_keeps_a_dated_log_and_list_shows_the_latest_status(h, tmp_path):
    r1, r2 = record(h, tmp_path), record(h, tmp_path, company="Sample Bank")
    h.mark(r1, "applied", date="2026-12-01", note="via company site")
    h.mark(r1, "interview", date="2026-12-10")
    h.mark(r2, "applied")
    log = h.status_log(r1)
    assert [(x["status"], x["date"], x["note"]) for x in log] == [("applied", "2026-12-01", "via company site"),
                                                                    ("interview", "2026-12-10", "")]
    assert h.status_log(r2)[0]["date"] == date.today().isoformat()
    latest = {r["id"]: r["app_status"] for r in h.runs()}
    assert latest == {r1: "interview", r2: "applied"}
    assert [r["id"] for r in h.runs(status="interview")] == [r1]
    assert [r["id"] for r in h.runs(status="applied")] == [r2]


def test_mark_rejects_bad_status_date_and_run(h, tmp_path):
    rid = record(h, tmp_path)
    assert STATUSES == ("applied", "interview", "rejected", "offer", "withdrawn")
    with pytest.raises(ValueError):
        h.mark(rid, "ghosted")
    with pytest.raises(ValueError):
        h.mark(rid, "applied", date="12/01/2026")
    with pytest.raises(LookupError):
        h.mark(999, "applied")


def test_a_tag_can_be_set_changed_and_removed(h, tmp_path):
    rid, other = record(h, tmp_path, tag="retailor"), record(h, tmp_path)
    assert h.set_tag(rid, "  after   matching\nfix ") == "after matching fix"      # one line, single spaces
    assert {r["id"]: r["tag"] for r in h.runs()} == {rid: "after matching fix", other: ""}
    assert h.set_tag(rid, " ") == "" and h.run(rid)["tag"] == ""


def test_a_tag_that_is_too_long_or_for_a_missing_run_is_refused(h, tmp_path):
    rid = record(h, tmp_path, tag="first")
    with pytest.raises(ValueError, match="60"):
        h.set_tag(rid, "x" * 61)
    with pytest.raises(LookupError):
        h.set_tag(999, "x")
    assert h.run(rid)["tag"] == "first"


def test_latest_status_follows_the_date_not_the_order_entered(h, tmp_path):
    rid = record(h, tmp_path)
    h.mark(rid, "rejected", date="2026-12-20")
    h.mark(rid, "applied", date="2026-12-01")          # entered late, but happened first
    assert h.runs()[0]["app_status"] == "rejected"


# ------------------------------------------------------------------ compare master versions

def test_compare_lists_added_removed_and_changed_bullets_and_skills():
    new = copy.deepcopy(MASTER)
    new["experience"][0]["bullets"][1]["text"] = "Analyzed 12 Windows servers every week."
    new["experience"][0]["bullets"].append({"id": "exp1_b3", "text": "Wrote 3 runbooks."})
    new["projects"][0]["bullets"] = []
    new["skills"][0]["items"] = ["Splunk", "Sysmon"]
    new["certifications"] = ["CompTIA Security+", "CompTIA CySA+"]
    text = "\n".join(compare_masters(MASTER, new))
    assert "Added exp1_b3" in text and "Wrote 3 runbooks." in text
    assert "Removed proj1_b1" in text
    assert "Changed exp1_b2" in text and "~~each~~" in text and "**every**" in text
    assert "Tools: added Sysmon; removed Wazuh" in text
    assert "certifications" in text.lower() and "CompTIA CySA+" in text


def test_compare_same_version_says_no_differences():
    assert compare_masters(MASTER, copy.deepcopy(MASTER)) == ["No differences."]


def test_resolve_master_by_number_latest_and_run(h, tmp_path):
    rid = record(h, tmp_path)
    newer = copy.deepcopy(MASTER)
    newer["certifications"] = []
    v2, _ = h.save_master(newer, "master.json", "edited by hand")
    used = h.run(rid)["master_id"]
    assert h.resolve_master("latest") == v2
    assert h.resolve_master(f"run:{rid}") == used
    assert h.resolve_master(str(used)) == used
    with pytest.raises(LookupError):
        h.resolve_master("run:999")


# ------------------------------------------------------------------ delete

def test_delete_removes_the_run_its_files_log_and_unused_job(h, tmp_path):
    keep = record(h, tmp_path, company="Example Corp")
    old_master = h.run(keep)["master_id"]
    newer = copy.deepcopy(MASTER)
    newer["certifications"] = []
    gone = record(h, tmp_path, master=newer, company="Sample Bank")
    h.mark(gone, "applied")
    latest = h.latest_master_id()
    preview = h.deletion_preview(gone)
    assert "Sample Bank" in preview
    h.delete_run(gone)
    with pytest.raises(LookupError):
        h.run(gone)
    assert [r["id"] for r in h.runs()] == [keep]
    con = h.con
    assert con.execute("SELECT COUNT(*) FROM files WHERE run_id=?", (gone,)).fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM run_status WHERE run_id=?", (gone,)).fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1      # the posting the kept run uses stays
    # the latest master version is always kept, even when only the deleted run used it
    assert latest in [m["id"] for m in h.masters()] and old_master in [m["id"] for m in h.masters()]


def test_delete_keeps_a_master_version_only_that_run_used(h, tmp_path):
    first = record(h, tmp_path)
    m1 = h.run(first)["master_id"]
    newer = copy.deepcopy(MASTER)
    newer["certifications"] = []
    record(h, tmp_path, master=newer)
    assert "master" not in h.deletion_preview(first).lower()
    before = [(m["id"], m["note"]) for m in h.masters()]
    h.delete_run(first)
    assert [(m["id"], m["note"]) for m in h.masters()] == before and h.master(m1)["content"] == MASTER


def _history_cli(tmp_path, *argv, answers=()):
    from resume_forge.cli import cmd_history, make_parser
    args = make_parser().parse_args(["history", *argv])
    replies = iter(answers)
    return cmd_history(args, {"history_file": str(tmp_path / "history" / "history.db")},
                       read=lambda prompt="": next(replies))


def test_delete_asks_first_and_keeps_the_run_on_no(tmp_path, capsys):
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path)
    db.close()
    assert _history_cli(tmp_path, "delete", str(rid), answers=["n"]) == 1
    assert "Nothing deleted" in capsys.readouterr().out
    assert _history_cli(tmp_path, "delete", str(rid), answers=["y"]) == 0
    db = History(tmp_path / "history" / "history.db")
    assert db.runs() == []
    db.close()


def test_delete_with_yes_does_not_ask(tmp_path):
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path)
    db.close()
    assert _history_cli(tmp_path, "delete", str(rid), "--yes") == 0


def test_the_delete_command_keeps_every_master_version_and_says_so(tmp_path, capsys):
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path)
    newer = copy.deepcopy(MASTER)
    newer["certifications"] = []
    record(db, tmp_path, master=newer)
    versions = [m["id"] for m in db.masters()]
    db.close()
    assert _history_cli(tmp_path, "delete", str(rid), answers=["y"]) == 0
    assert "Master versions are kept." in capsys.readouterr().out
    db = History(tmp_path / "history" / "history.db")
    assert [m["id"] for m in db.masters()] == versions and len(versions) == 2
    db.close()


# ------------------------------------------------------------------ CLI

def test_cli_list_mark_show_and_masters(tmp_path, capsys):
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path)
    db.close()
    assert _history_cli(tmp_path, "mark", str(rid), "--status", "applied", "--note", "referral",
                        "--date", "2026-12-02") == 0
    _history_cli(tmp_path, "list")
    out = capsys.readouterr().out
    assert "Example Corp" in out and "applied" in out and "88" in out
    _history_cli(tmp_path, "list", "--status", "offer")
    assert "No runs" in capsys.readouterr().out
    _history_cli(tmp_path, "show", str(rid))
    out = capsys.readouterr().out
    assert "# Resume report" in out and "2026-12-02 applied: referral" in out
    _history_cli(tmp_path, "masters")
    assert "master_resume.docx" in capsys.readouterr().out


def test_cli_tag_shows_in_list_and_show(tmp_path, capsys):
    db = History(tmp_path / "history" / "history.db")
    rid, other = record(db, tmp_path), record(db, tmp_path, company="Sample Bank")
    db.close()
    assert _history_cli(tmp_path, "tag", str(rid), "after matching fix") == 0
    assert "after matching fix" in capsys.readouterr().out
    _history_cli(tmp_path, "list")
    lines = capsys.readouterr().out.splitlines()
    assert "Tag" in lines[0]
    assert "after matching fix" in next(x for x in lines if "Example Corp" in x)
    assert "after matching fix" not in next(x for x in lines if "Sample Bank" in x)
    _history_cli(tmp_path, "show", str(rid))
    assert "Tag: after matching fix" in capsys.readouterr().out
    assert _history_cli(tmp_path, "tag", str(rid), "without", "quotes") == 0         # several words are one tag
    assert "without quotes" in capsys.readouterr().out
    assert _history_cli(tmp_path, "tag", str(rid), "") == 0
    assert "no tag" in capsys.readouterr().out
    assert _history_cli(tmp_path, "tag", "999", "x") == 1


def test_cli_mark_rejects_unknown_status(tmp_path):
    with pytest.raises(SystemExit):
        _history_cli(tmp_path, "mark", "1", "--status", "ghosted")


def test_cli_show_export_writes_the_files(tmp_path):
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path)
    db.close()
    assert _history_cli(tmp_path, "show", str(rid), "--export", str(tmp_path / "out")) == 0
    assert (tmp_path / "out" / "Alex_Rivera_Resume_Example.pdf").exists()


def test_retailor_uses_the_stored_jd_and_latest_master_and_links_the_parent(tmp_path, monkeypatch, capsys):
    import resume_forge.cli as cli
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path, a=80.0)
    db.close()
    seen = {}

    def fake_tailor(args, cfg):
        seen.update(jd_text=args.jd_text, parent=args.parent_run, company=args.company, master=args.master)
        h2 = History(cfg["history_file"])
        args.recorded_run = record(h2, tmp_path, a=90.0, parent=args.parent_run, name="New")
        h2.close()
        return 0

    monkeypatch.setattr(cli, "cmd_tailor", fake_tailor)
    assert _history_cli(tmp_path, "retailor", str(rid), "--skills", "auto") == 0
    assert seen["jd_text"] == JD_RAW and seen["parent"] == rid and seen["company"] == "Example Corp"
    assert seen["master"] is None                       # the latest master from config, not the old version
    out = capsys.readouterr().out
    assert "Layer A" in out and "80" in out and "90" in out
    db = History(tmp_path / "history" / "history.db")
    assert db.runs()[0]["parent_id"] == rid
    db.close()


# ------------------------------------------------------------------ safety

def test_recording_failure_does_not_fail_the_run(tmp_path, capsys):
    bad = tmp_path / "not_a_dir"
    bad.write_text("x")
    assert record_run_safe(bad / "history.db", master=MASTER) is None
    assert "Warning: the run was not saved to history" in capsys.readouterr().out


def test_history_database_is_git_ignored():
    r = subprocess.run(["git", "check-ignore", "-q", "history/history.db"], cwd=ROOT)
    assert r.returncode == 0


def test_config_default_history_file():
    from resume_forge.cli import DEFAULTS
    assert DEFAULTS["history_file"] == "history/history.db"


def test_delete_removes_a_posting_no_other_run_uses(h, tmp_path):
    keep = record(h, tmp_path)
    gone = record(h, tmp_path, company="Sample Bank", jd="GRC Analyst at Sample Bank. NIST CSF, risk registers.")
    assert "its job posting" in h.deletion_preview(gone)
    h.delete_run(gone)
    assert h.con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    assert h.con.execute("SELECT COUNT(*) FROM jobs WHERE jd_raw LIKE '%Sample Bank%'").fetchone()[0] == 0
    assert h.run(keep)["jd_raw"] == JD_RAW


def test_compare_counts_a_duplicated_skill_item():
    new = copy.deepcopy(MASTER)
    new["skills"][0]["items"] = ["Splunk", "Wazuh", "Splunk"]
    assert "Tools: added Splunk" in "\n".join(compare_masters(MASTER, new))


def test_show_prints_on_a_console_that_cannot_encode_every_character(tmp_path, monkeypatch):
    import io
    import sys
    db = History(tmp_path / "history" / "history.db")
    rid = record(db, tmp_path)
    db.con.execute("UPDATE runs SET report=? WHERE id=?", ("# Resume report\n\nTier\u20111 SOC \u2014 ok\n", rid))
    db.con.commit()
    db.close()
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert _history_cli(tmp_path, "show", str(rid)) == 0
    sys.stdout.flush()
    assert b"Tier" in raw.getvalue()


def test_many_pages_can_open_a_new_history_at_once(tmp_path):
    """The browser asks for several pages together; only one of them creates the file."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    def open_it(args):
        path, start = args
        start.wait()
        try:
            h = History(path)
            n = len(h.masters())
            h.close()
            return n
        except Exception as e:  # noqa: BLE001
            return repr(e)
    with ThreadPoolExecutor(8) as ex:
        for i in range(15):
            start = Barrier(8)
            got = list(ex.map(open_it, [(tmp_path / f"h{i}.db", start)] * 8))
            assert got == [0] * 8


def test_old_scores_and_knockouts_are_named_in_the_list(h):
    old = h.record_run(master=MASTER, jd_raw=JD_RAW, company="Old Co", scores=scores(), status="verified")
    s = scores()
    s["layer_a"]["version"] = s["layer_b"]["version"] = 2
    s["layer_b"]["cant_meet"] = ["Clearance"]
    new = h.record_run(master=MASTER, jd_raw=JD_RAW, company="New Co", scores=s, status="verified")
    rows = {r["id"]: r for r in h.runs()}
    assert rows[old]["old_scoring"] and rows[old]["cant_meet"] == []
    assert not rows[new]["old_scoring"] and rows[new]["cant_meet"] == ["Clearance"]
