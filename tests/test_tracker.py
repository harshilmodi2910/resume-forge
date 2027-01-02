"""The application tracker: one row per application, kept in History and written to an Excel file. Made-up data."""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import subprocess
import sys
import time

import openpyxl
import pytest

from resume_forge import applications as apps
from resume_forge import tracker
from resume_forge.history import MIGRATIONS, SCHEMA, History
from test_history import MASTER, files, h, record  # noqa: F401 (h is a fixture)
from test_history_actions import write_letter

LINK = "https://www.linkedin.com/jobs/view/123"
COLUMNS = ["Date", "Company", "Role", "Location", "Job link", "Source", "Resume file", "Cover letter file", "Skills added without proof",
           "Answers", "Follow-up date", "Notes"]


def run(h, tmp_path, company="Example Corp", role="SOC Analyst", link="", location="", source="", jd="A posting.", parent=None, name="Resume", plan=None):  # noqa: F811
    return h.record_run(master=MASTER, jd_raw=jd, company=company, role=role, plan=plan or {}, files=files(tmp_path, name), parent=parent,
                        where={"link": link, "location": location, "source": source})


def made(h, tmp_path, company="Example Corp", role="SOC Analyst", earlier=None, letter=False, added=(), posting="", **where):  # noqa: F811
    got = files(tmp_path, "Made")
    out = {f"{'letter' if letter else 'resume'}_{k}": p for k, p in got.items()}
    return h.save_made(master=MASTER, form={"company": company, "role": role, "posting": posting}, data={"added": list(added)}, files=out,
                       earlier=earlier, where=where)


def sheet(h):  # noqa: F811
    return openpyxl.load_workbook(tracker.path_for(h.path)).active


def change(h, cells, later=5):  # noqa: F811
    """Edit the file as a person in Excel would, and save it."""
    path = tracker.path_for(h.path)
    book = openpyxl.load_workbook(path)
    for at, value in cells.items():
        book.active[at] = value
    book.save(path)
    os.utime(path, (time.time() + later,) * 2)
    return path


# ------------------------------------------------------------------ one row per application

def test_a_build_adds_a_row(h, tmp_path):  # noqa: F811
    run(h, tmp_path, link=LINK, location="Reston, VA", plan={"added_skills": [{"term": "Kubernetes", "category": "x"}]})
    (a,) = h.applications()
    today = dt.date.today()
    assert (a["company"], a["role"], a["location"], a["link"], a["source"]) == ("Example Corp", "SOC Analyst", "Reston, VA", LINK, "LinkedIn")
    assert a["date"] == today.isoformat() and a["follow_up"] == (today + dt.timedelta(days=7)).isoformat() and a["notes"] == ""
    assert [f["name"] for f in a["resume"]] == ["Resume.docx", "Resume.pdf"] and a["letter"] == [] and a["skills"] == ["Kubernetes"]
    assert a["url"] == "/runs/1" and a["resume"][0]["url"] == "/runs/1/files/docx"


def test_the_same_job_updates_its_row(h, tmp_path):  # noqa: F811
    first = run(h, tmp_path, link=LINK)
    write_letter(h, first, files=files(tmp_path, "Letter"))
    made(h, tmp_path, company=" example  CORP ", link="https://linkedin.com/jobs/view/123/?utm_source=mail&trk=x", added=["Zabbix"])
    (a,) = h.applications()
    assert a["resume"][0]["name"] == "Made.docx" and a["letter"][0]["name"] == "Letter.docx" and a["skills"] == ["Zabbix"]
    assert a["url"] == "/paste/files/1" and a["letter"][0]["url"].startswith(f"/runs/{first}/messages/")


def test_different_jobs_keep_their_own_rows(h, tmp_path):  # noqa: F811
    run(h, tmp_path, link=LINK)
    run(h, tmp_path, link=LINK + "4")                       # another link
    run(h, tmp_path, role="Security Engineer", link=LINK)
    run(h, tmp_path, company="Sample Bank", link=LINK)
    assert len(h.applications()) == 4


def test_an_empty_link_fits_only_one_row(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    run(h, tmp_path, link=LINK)
    assert [a["link"] for a in h.applications()] == [LINK]          # the link was filled in
    run(h, tmp_path, link=LINK + "4")
    run(h, tmp_path)                                                # it could be either
    assert len(h.applications()) == 3


def test_another_location_is_another_row(h, tmp_path):  # noqa: F811
    run(h, tmp_path, location="Reston, VA")
    run(h, tmp_path, location="reston, Virginia")
    assert len(h.applications()) == 1
    run(h, tmp_path)
    assert len(h.applications()) == 1
    run(h, tmp_path, location="Denver, CO")
    run(h, tmp_path, location="Arlington, VA")                      # the same area is not the same place
    run(h, tmp_path, link=LINK, location="Reston, VA")
    run(h, tmp_path, link=LINK, location="Denver, CO")              # also with the same link
    assert sorted(a["location"] for a in h.applications()) == ["Arlington, VA", "Denver, CO", "Reston, VA"]


def test_made_again_or_retailored_is_the_same_application(h, tmp_path):  # noqa: F811
    first = run(h, tmp_path, company="", role="")
    run(h, tmp_path, company="", role="", parent=first)
    one = made(h, tmp_path, company="", role="")
    made(h, tmp_path, company="Example Corp", role="Analyst", earlier=one)
    assert len(h.applications()) == 2                               # without a company and a role nothing else counts


def test_a_letters_entry_has_a_row_once_its_letter_is_made(h, tmp_path):  # noqa: F811
    owner = h.save_letter(master=MASTER, jd_raw="A posting.", source="master", plan={}, company="Example Corp", role="Analyst", where={"link": LINK})
    assert h.applications() == []
    write_letter(h, owner)                                          # a message without files
    assert h.applications() == []
    write_letter(h, owner, files=files(tmp_path, "Letter"))
    (a,) = h.applications()
    assert a["link"] == LINK and a["letter"][1]["name"] == "Letter.pdf" and a["follow_up"] and a["url"] == "/letters/1/messages"


def test_a_letter_for_another_posting_is_not_the_runs_application(h, tmp_path):  # noqa: F811
    rid = run(h, tmp_path)
    owner = h.save_letter(master=MASTER, jd_raw="Another posting.", source="run", run=rid, plan={}, company="Sample Bank", role="Analyst")
    write_letter(h, owner, files=files(tmp_path, "Letter"))
    assert {a["company"] for a in h.applications()} == {"Example Corp", "Sample Bank"}


def test_the_newest_is_first(h, tmp_path):  # noqa: F811
    for n, name in enumerate(("Old", "Older", "New")):
        run(h, tmp_path, company=name)
        h.con.execute("UPDATE applications SET built_at=? WHERE company=?", (("2026-12-02T10:00:00", "2026-12-01T10:00:00", "2026-12-03T10:00:00")[n], name))
    assert [a["company"] for a in h.applications()] == ["New", "Old", "Older"]


# ------------------------------------------------------------------ the place, the link and its source

@pytest.mark.parametrize("posting,place", [
    ("Location: Reston, VA\nWe need an analyst.", "Reston, VA"), ("Location: Reston, VA or Denver, CO\n", ""), ("We need an analyst.", ""),
    ("Our analyst works in Austin, TX with the team. Austin, TX is great.", "Austin, TX")])
def test_the_place_comes_from_the_posting_only_when_it_names_one(h, tmp_path, posting, place):  # noqa: F811
    run(h, tmp_path, jd=posting)
    assert h.applications()[0]["location"] == place


def test_a_typed_place_wins(h, tmp_path):  # noqa: F811
    run(h, tmp_path, jd="Location: Reston, VA\n", location="Remote")
    assert h.applications()[0]["location"] == "Remote"


@pytest.mark.parametrize("link,source", [
    ("https://www.linkedin.com/jobs/view/1", "LinkedIn"), ("https://uk.indeed.com/viewjob?jk=1", "Indeed"), ("https://www.glassdoor.com/job/1", "Glassdoor"),
    ("https://www.ziprecruiter.com/c/x", "ZipRecruiter"), ("https://www.dice.com/job/1", "Dice"), ("https://app.joinhandshake.com/jobs/1", "Handshake"),
    ("https://careers.example.com/1", "Company site"), ("https://boards.greenhouse.io/example/1", "Company site"),
    ("https://example.wd5.myworkdayjobs.com/x", "Company site"), ("https://notlinkedin.com/1", "Company site"),
    ("https://linkedin.com.example.com/1", "Company site"), ("", "")])
def test_the_source_comes_from_the_link(link, source):
    assert apps.source_of(link) == source


def test_the_picked_source_wins(h, tmp_path):  # noqa: F811
    run(h, tmp_path, link=LINK, source="Referral")
    assert h.applications()[0]["source"] == "Referral"


@pytest.mark.parametrize("typed,link", [("linkedin.com/jobs/view/1", "https://linkedin.com/jobs/view/1"), (" https://example.com/a b ", None),
                                        ("javascript:alert(1)", None), ("file:///C:/x", None), ("ftp://example.com", None), ("hello", None), ("", ""),
                                        ("https://user:pw@example.com/", None), ("http://example.com/x", "http://example.com/x")])
def test_only_web_links_are_taken(typed, link):
    if link is None:
        with pytest.raises(ValueError):
            apps.clean_link(typed)
    else:
        assert apps.clean_link(typed) == link


# ------------------------------------------------------------------ follow-up date and notes

def test_your_edits_stay(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    aid = h.applications()[0]["id"]
    h.edit_application(aid, follow_up="2027-02-01", notes="Call Dana")
    run(h, tmp_path)
    tracker.sync(h, force=True)
    a = h.applications()[0]
    assert (a["follow_up"], a["notes"]) == ("2027-02-01", "Call Dana")
    h.edit_application(aid, follow_up="")                           # taken away on purpose
    run(h, tmp_path)
    tracker.sync(h, force=True)
    a = h.applications()[0]
    assert (a["follow_up"], a["notes"], a["due"]) == ("", "Call Dana", False)


def test_only_a_date_and_no_key_is_saved(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    aid = h.applications()[0]["id"]
    for bad in ({"follow_up": "soon"}, {"follow_up": "0002-01-01"}, {"notes": "sk-" + "a1B2" * 12}, {"notes": "x" * 40_000}):
        with pytest.raises(ValueError):
            h.edit_application(aid, **bad)
    with pytest.raises(LookupError):
        h.edit_application(99, notes="x")


def test_a_follow_up_is_due_from_its_day_on(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    aid, today = h.applications()[0]["id"], dt.date.today()
    for days, due in ((-3, True), (0, True), (1, False)):
        h.edit_application(aid, follow_up=(today + dt.timedelta(days=days)).isoformat())
        assert h.applications()[0]["due"] is due


# ------------------------------------------------------------------ the Excel file

def test_the_file_looks_as_asked(h, tmp_path):  # noqa: F811
    run(h, tmp_path, link=LINK, location="Reston, VA", company="=1+1")
    run(h, tmp_path, company="Sample Bank")
    assert tracker.sync(h)["pending"] is False
    path = tracker.path_for(h.path)
    assert path == tmp_path / "tracker" / "applications.xlsx" and [p.name for p in path.parent.iterdir()] == ["applications.xlsx"]
    s = sheet(h)
    assert [c.value for c in s[1]][:12] == COLUMNS and all(c.font.bold for c in s[1][:12]) and s.freeze_panes == "A2"
    assert s.auto_filter.ref == "A1:M3"                             # with the hidden column, or sorting would tear the rows apart
    assert s.column_dimensions["M"].hidden and not s.column_dimensions["L"].hidden and len({s["M2"].value, s["M3"].value}) == 2
    assert [s["B2"].value, s["B3"].value] == ["Sample Bank", "=1+1"] and s["B3"].data_type == "s"
    assert isinstance(s["A2"].value, dt.datetime) and isinstance(s["K2"].value, dt.datetime) and "yyyy" in s["A2"].number_format
    assert s["E3"].hyperlink.target == LINK and s["F3"].value == "LinkedIn" and "Resume.docx" in s["G3"].value and "\\" not in s["G3"].value
    assert all(8 <= s.column_dimensions[c].width <= 60 for c in "ABCDEFGHIJKL")
    (rule,) = [r for x in s.conditional_formatting for r in x.rules]
    assert "TODAY()" in rule.formula[0] and "$K2" in rule.formula[0]


def test_an_edit_in_excel_is_read(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    change(h, {"K2": dt.datetime(2027, 3, 4), "L2": "Spoke to\nDana"})
    s = tracker.sync(h)
    a = h.applications()[0]
    assert (a["follow_up"], a["notes"], s["notices"]) == ("2027-03-04", "Spoke to\nDana", [])
    change(h, {"K2": None, "L2": 42})
    tracker.sync(h)
    assert (h.applications()[0]["follow_up"], h.applications()[0]["notes"]) == ("", "42")
    change(h, {"K2": "Mar 5, 2027"})                                # typed as text
    tracker.sync(h)
    assert h.applications()[0]["follow_up"] == "2027-03-05" and isinstance(sheet(h)["K2"].value, dt.datetime)


def test_an_edit_in_excel_is_not_lost_by_a_new_build(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    change(h, {"L2": "From Excel"})
    run(h, tmp_path, company="Sample Bank")
    tracker.update(h.path)
    assert [(c.value) for c in sheet(h)["L"]] == ["Notes", None, "From Excel"]


@pytest.mark.parametrize("later,kept", [(60, "From Excel"), (-60, "From the website")])
def test_the_newer_of_two_edits_stays_with_a_warning(h, tmp_path, later, kept):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    h.edit_application(1, notes="From the website")
    change(h, {"L2": "From Excel"}, later)
    s = tracker.sync(h)
    assert h.applications()[0]["notes"] == kept and sheet(h)["L2"].value == kept
    (notice,) = s["notices"]
    assert all(x in notice for x in ("Example Corp", "Notes", "From Excel", "From the website"))
    assert tracker.sync(h)["notices"] == [notice]                   # until you close it, and only once
    tracker.dismiss(h)
    assert tracker.sync(h)["notices"] == []


def test_edits_of_two_cells_do_not_disturb_each_other(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    h.edit_application(1, follow_up="2027-05-05")
    change(h, {"L2": "From Excel"})
    s = tracker.sync(h)
    a = h.applications()[0]
    assert (a["follow_up"], a["notes"], s["notices"]) == ("2027-05-05", "From Excel", [])


def test_a_sorted_sheet_keeps_each_note_with_its_job(h, tmp_path):  # noqa: F811
    for name in ("Example Corp", "Sample Bank"):
        run(h, tmp_path, company=name)
    tracker.sync(h)
    path = tracker.path_for(h.path)
    book = openpyxl.load_workbook(path)
    s = book.active
    two, three = [c.value for c in s[2]], [c.value for c in s[3]]
    for n, row in ((2, three), (3, two)):
        for i, v in enumerate(row, 1):
            s.cell(n, i).value = v
    s["L2"] = "about " + s["B2"].value
    book.save(path)
    state = tracker.sync(h)
    assert state["notices"] == [] and {a["company"]: a["notes"] for a in h.applications()} == {"Example Corp": "about Example Corp", "Sample Bank": ""}


def test_a_lost_row_id_is_found_by_company_role_and_link(h, tmp_path):  # noqa: F811
    run(h, tmp_path, link=LINK)
    run(h, tmp_path, company="Sample Bank")
    tracker.sync(h)
    change(h, {"M3": None, "L3": "Still here"})
    s = tracker.sync(h)
    assert {a["company"]: a["notes"] for a in h.applications()}["Example Corp"] == "Still here" and s["notices"] == []


def test_other_changes_in_excel_are_kept_in_a_copy_and_listed(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    path = change(h, {"B2": "Renamed", "K2": "next week", "B3": "Added Corp", "C3": "Analyst", "N1": "Salary", "L2": "Fine"})
    mine = path.read_bytes()
    s = tracker.sync(h)
    text = "\n".join(s["notices"])
    for part in ("Renamed", "next week", "Added Corp", "Salary", "applications_"):
        assert part in text, part
    (copy,) = [p for p in path.parent.iterdir() if p != path]
    assert copy.read_bytes() == mine and copy.name.startswith(f"applications_{dt.date.today():%Y%m%d}")
    (a,) = h.applications()
    assert a["company"] == "Example Corp" and a["notes"] == "Fine" and a["follow_up"] and sheet(h)["B2"].value == "Example Corp" and sheet(h)["B3"].value is None
    tracker.sync(h)
    assert len(list(path.parent.iterdir())) == 2                    # the same change makes one copy


def test_a_key_in_a_note_from_excel_is_not_saved(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    key = "sk-" + "a1B2" * 12
    change(h, {"L2": key})
    s = tracker.sync(h)
    assert h.applications()[0]["notes"] == "" and key not in str(s["notices"]) and "looks like a key" in str(s["notices"])


def test_a_file_that_is_not_a_tracker_is_kept_and_replaced(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    path = tracker.path_for(h.path)
    path.parent.mkdir()
    path.write_bytes(b"not an Excel file")
    s = tracker.sync(h)
    assert sheet(h)["B2"].value == "Example Corp" and "could not be read" in s["notices"][0]
    assert b"not an Excel file" in [p.read_bytes() for p in path.parent.iterdir()]


def test_rebuild_makes_the_file_again_and_keeps_your_edits(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    path = change(h, {"L2": "Mine", "K2": dt.datetime(2027, 1, 9)})
    tracker.sync(h, force=True)
    path.unlink()
    tracker.sync(h, force=True)
    assert sheet(h)["L2"].value == "Mine" and sheet(h)["K2"].value == dt.datetime(2027, 1, 9)


def test_nothing_is_written_when_nothing_changed(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    path = tracker.path_for(h.path)
    os.utime(path, (1_700_000_000,) * 2)
    tracker.sync(h)
    assert path.stat().st_mtime == 1_700_000_000


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows locks an open file")
def test_a_file_open_in_excel_loses_nothing(h, tmp_path):  # noqa: F811
    run(h, tmp_path)
    tracker.sync(h)
    path = tracker.path_for(h.path)
    hold = ("import ctypes,sys; k=ctypes.windll.kernel32; k.CreateFileW.restype=ctypes.c_void_p; "
            "x=k.CreateFileW(sys.argv[1],0xC0000000,1,None,3,0,None); print(x not in (None,-1,2**64-1),flush=True); sys.stdin.read()")
    p = subprocess.Popen([sys.executable, "-c", hold, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)     # as Excel does: others may only read
    try:
        assert p.stdout.readline().strip() == "True"
        run(h, tmp_path, company="Sample Bank")
        tracker.update(h.path)                                      # a build is never stopped by it
        h.edit_application(1, notes="While open")
        s = tracker.sync(h, force=True)
        assert s["pending"] is True and len(h.applications()) == 2 and [x.name for x in path.parent.iterdir()] == ["applications.xlsx"]
    finally:
        p.communicate()
    assert sheet(h)["B3"].value is None
    s = tracker.sync(h)
    assert s["pending"] is False and sheet(h)["B2"].value == "Sample Bank" and sheet(h)["L3"].value == "While open"


def test_a_failing_tracker_never_fails_a_build(h, tmp_path, monkeypatch, capsys):  # noqa: F811
    run(h, tmp_path)
    monkeypatch.setattr(tracker, "sync", lambda *a, **k: 1 / 0)
    tracker.update(h.path)
    assert "tracker" in capsys.readouterr().out.lower()


# ------------------------------------------------------------------ the entries you already have, delete and restore

def old_history(path, version=8):
    path.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + "".join(sql + ";" for v, sql in MIGRATIONS if v <= version) + f"PRAGMA user_version = {version};")
    con.execute("INSERT INTO masters (id, saved_at, content_hash, content) VALUES (1, 'x', 'x', '{}')")
    con.execute("INSERT INTO jobs (id, saved_at, jd_raw, jd_hash) VALUES (1, 'x', 'Location: Reston, VA', 'x')")
    for rid, day, company in ((1, "2026-12-01", "Example Corp"), (2, "2026-12-05", "Example Corp"), (3, "2026-12-06", "Sample Bank")):
        con.execute("INSERT INTO runs (id, created_at, master_id, job_id, company, role, status, plan) VALUES (?,?,1,1,?,'Analyst','verified','{}')",
                    (rid, day + "T10:00:00", company))
        con.execute("INSERT INTO files (run_id, kind, path, sha256, data) VALUES (?, 'docx', ?, 'x', x'00')", (rid, rf"C:\x\Run_{rid}.docx"))
    con.execute("INSERT INTO made (id, created_at, master_id, company, role, form, data) VALUES (1, '2026-12-07T10:00:00', 1, 'example corp', 'Analyst', '{}', "
                "'{\"resume\": {\"missing\": [\"Zabbix\"]}}')")
    con.execute("INSERT INTO made_files (made_id, kind, path, sha256, data) VALUES (1, 'resume_docx', 'Made_1.docx', 'x', x'00')")
    con.commit()
    con.close()


def test_the_entries_you_have_fill_the_tracker(tmp_path):
    path = tmp_path / "history" / "history.db"
    old_history(path)
    db = History(path)
    bank, corp = db.applications()
    assert (corp["date"], corp["follow_up"], corp["resume"][0]["name"], corp["skills"], corp["url"]) == \
        ("2026-12-01", "2026-12-08", "Made_1.docx", ["Zabbix"], "/paste/files/1")
    assert (bank["company"], bank["date"], bank["location"]) == ("Sample Bank", "2026-12-06", "Reston, VA")
    (copy,) = (tmp_path / "history" / "backups").glob("*version8.db")
    con = sqlite3.connect(copy)
    assert con.execute("PRAGMA user_version").fetchone()[0] == 8 and con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 3
    con.close()
    db.close()
    db = History(path)
    assert len(db.applications()) == 2                              # once
    db.close()


def test_delete_keeps_the_row_while_another_entry_uses_it(h, tmp_path):  # noqa: F811
    a, b = run(h, tmp_path), run(h, tmp_path)
    h.edit_application(1, notes="Mine")
    assert any("Tracker" in x for x in h.deletion(b)[1]) and not any("Tracker" in x for x in h.deletion(b)[0])
    h.delete_run(b)
    assert h.applications()[0]["notes"] == "Mine"
    assert any("Tracker" in x and "notes" in x for x in h.deletion(a)[0])
    h.delete_run(a)
    assert h.applications() == []
    tracker.sync(h)
    n = made(h, tmp_path)
    h.delete_made(n)
    assert h.applications() == []


def test_a_restored_history_takes_the_newer_notes_from_excel(tmp_path):
    from resume_forge import maintenance
    path, folder = tmp_path / "history" / "history.db", tmp_path / "backups"
    db = History(path)
    run(db, tmp_path)
    tracker.sync(db)
    name = maintenance.back_up(path, folder)
    db.edit_application(1, notes="After the backup")
    run(db, tmp_path, company="Sample Bank")
    tracker.sync(db)
    db.close()
    maintenance.restore(path, folder, name)
    db = History(path)
    s = tracker.sync(db)
    (a,) = db.applications()
    assert a["notes"] == "After the backup" and "Sample Bank" in str(s["notices"])
    db.close()


def test_the_files_stay_out_of_git():
    from test_repo_hygiene import ROOT
    for path in ("tracker/applications.xlsx", "tracker/applications_20261228_120000.xlsx", "applications.xlsx"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0, path
