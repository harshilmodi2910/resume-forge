"""Maintenance: history backups and Restore, clearing the cache, and the logs. Made-up data in a
temporary folder only."""
from __future__ import annotations

import html
import json
import re
import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from resume_forge import maintenance as m
from resume_forge.cli import load_config
from resume_forge.history import SCHEMA, History
from resume_forge.web import desktop
from resume_forge.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
KEY = "sk-" + "or-v1-" + "0a1b2c3d" * 8


def words(page):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def add_run(path, company):
    h = History(path)
    try:
        return h.record_run(master={"header": ["Sam Sample"]}, jd_raw=f"A made-up posting for {company}.", company=company, role="Example Role",
                            plan={}, scores={}, report="r", diff="d", status="verified", files={})
    finally:
        h.close()


def companies(path):
    con = sqlite3.connect(str(path))
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return [r[0] for r in con.execute("SELECT company FROM runs ORDER BY id")]
    finally:
        con.close()


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(desktop, "folder", lambda: tmp_path / "Desktop")
    (tmp_path / "config.yaml").write_bytes((ROOT / "config.example.yaml").read_bytes())
    add_run("history/history.db", "Example One")
    return tmp_path


@pytest.fixture
def web(place):
    return TestClient(create_app(load_config("config.yaml")), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"})


def ours(folder="history/backups"):
    return sorted(p.name for p in Path(folder).glob("history_backup_*.db"))


def fake_backups(folder, n):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    first = m.back_up("history/history.db", folder)
    data = (folder / first).read_bytes()
    (folder / first).unlink()
    names = [f"history_backup_202601{d:02d}_120000.db" for d in range(1, n + 1)]
    for name in names:
        (folder / name).write_bytes(data)
    return names


# ------------------------------------------------------------------ making backups

def test_a_backup_is_a_whole_dated_copy_and_changes_nothing(place):
    before = Path("history/history.db").read_bytes()
    name = m.back_up("history/history.db", "history/backups")
    assert re.fullmatch(r"history_backup_\d{8}_\d{6}\.db", name)
    assert companies(f"history/backups/{name}") == ["Example One"] and Path("history/history.db").read_bytes() == before
    again = m.back_up("history/history.db", "history/backups")      # within the same second
    assert again != name and len(ours()) == 2


def test_a_backup_while_the_history_is_in_use(place):
    h = History("history/history.db")
    h.con.execute("BEGIN IMMEDIATE")
    h.con.execute("UPDATE runs SET company='Not saved yet'")
    name = m.back_up("history/history.db", "history/backups")
    h.con.rollback()
    h.close()
    assert companies(f"history/backups/{name}") == ["Example One"]


def test_a_locked_history_is_given_up_on_and_leaves_nothing(place, monkeypatch):
    monkeypatch.setattr(m, "WAIT", 0.5)
    con = sqlite3.connect("history/history.db")
    con.execute("BEGIN EXCLUSIVE")
    with pytest.raises(m.Problem, match="in use"):
        m.back_up("history/history.db", "history/backups")
    con.rollback()
    con.close()
    assert list(Path("history/backups").iterdir()) == []


def test_the_newest_ten_stay_and_only_our_own_files_are_removed(place):
    names = fake_backups("copies", 10)
    others = ["history_20260101_120000_version1.db", "history_backup_mine.db", "history_backup_20250101_120000.db.txt", "history_backup_20250101_120000 - Copy.db",
              "old_history_backup_20250101_120000.db", "notes.txt", "history.db"]
    for o in others:
        Path("copies", o).write_text("something of yours")
    Path("copies/history_backup_20240101_120000.db").mkdir()        # a folder with our name
    new = m.back_up("history/history.db", "copies")
    left = {p.name for p in Path("copies").iterdir()}
    assert left == {*names[1:], new, *others, "history_backup_20240101_120000.db"}
    assert all(Path("copies", o).read_text() == "something of yours" for o in others)


def test_a_new_backup_is_never_the_one_removed(place):
    """Also when the clock went back, so its name sorts first."""
    fake_backups("copies", 10)
    for p in list(Path("copies").iterdir()):
        p.rename(p.with_name(p.name.replace("_2026", "_2099")))
    new = m.back_up("history/history.db", "copies")
    assert Path("copies", new).exists() and len(ours("copies")) == 10


def test_a_failed_backup_removes_no_old_one(place, monkeypatch):
    names = fake_backups("copies", 10)
    monkeypatch.setattr(m, "_check", lambda *a: (_ for _ in ()).throw(m.Problem("not whole")))
    with pytest.raises(m.Problem):
        m.back_up("history/history.db", "copies")
    assert sorted(p.name for p in Path("copies").iterdir()) == names


def test_no_history_yet(place):
    with pytest.raises(m.Problem, match="nothing to back up"):
        m.back_up("history/none.db", "copies")
    assert not Path("history/none.db").exists() and not Path("copies").exists()


# ------------------------------------------------------------------ restoring

def test_restore_first_backs_up_what_is_there(place):
    old = m.back_up("history/history.db", "copies")
    add_run("history/history.db", "Example Two")
    kept = m.restore("history/history.db", "copies", old)
    assert companies("history/history.db") == ["Example One"]
    assert companies(f"copies/{kept}") == ["Example One", "Example Two"]
    m.restore("history/history.db", "copies", kept)                 # so a restore can be undone
    assert companies("history/history.db") == ["Example One", "Example Two"]


def test_restoring_the_oldest_of_ten_works(place):
    names = fake_backups("copies", 10)
    add_run("history/history.db", "Example Two")
    kept = m.restore("history/history.db", "copies", names[0])
    assert companies("history/history.db") == ["Example One"] and companies(f"copies/{kept}")[-1] == "Example Two"
    assert len(ours("copies")) == 10


def test_nothing_changes_when_the_first_backup_fails(place, monkeypatch):
    old = m.back_up("history/history.db", "copies")
    add_run("history/history.db", "Example Two")
    monkeypatch.setattr(m, "back_up", lambda *a, **k: (_ for _ in ()).throw(m.Problem("The disk is full.")))
    with pytest.raises(m.Problem, match="disk is full"):
        m.restore("history/history.db", "copies", old)
    assert companies("history/history.db") == ["Example One", "Example Two"]


@pytest.mark.parametrize("name", ["../history.db", "nothing.db", "history_backup_20260101_120000.db", "", "C:\\x.db", "notes.txt"])
def test_only_a_backup_from_the_list_can_be_restored(place, name):
    m.back_up("history/history.db", "copies")
    Path("copies/notes.txt").write_text("x")
    with pytest.raises(m.Problem):
        m.restore("history/history.db", "copies", name)
    assert companies("history/history.db") == ["Example One"] and len(ours("copies")) == 1


def test_a_broken_foreign_or_newer_backup_is_refused(place):
    good = m.back_up("history/history.db", "copies")
    broken, foreign, newer = (Path("copies", f"history_backup_2026010{n}_120000.db") for n in (1, 2, 3))
    data = Path("copies", good).read_bytes()
    broken.write_bytes(data[:3000] + b"\xff" * 5000 + data[8000:])
    con = sqlite3.connect(foreign)
    con.execute("CREATE TABLE something (x)")
    con.commit()
    con.close()
    newer.write_bytes(data)
    con = sqlite3.connect(newer)
    con.execute("PRAGMA user_version = 99")
    con.close()
    for p in (broken, foreign, newer):
        with pytest.raises(m.Problem):
            m.restore("history/history.db", "copies", p.name)
    assert companies("history/history.db") == ["Example One"]
    seen = {b["name"]: b for b in m.backups("copies")}
    assert seen[good]["runs"] == 1 and not seen[good]["problem"]
    assert all(seen[p.name]["problem"] for p in (broken, foreign, newer))


def test_a_copy_from_before_an_update_is_brought_up_to_date(place):
    Path("copies").mkdir()
    con = sqlite3.connect("copies/history_20260101_120000_version1.db")
    con.executescript(SCHEMA + "PRAGMA user_version = 1; ATTACH 'history/history.db' AS now;")
    for table in ("masters", "jobs", "runs", "files", "run_status"):        # what version 1 had
        columns = ", ".join(r[1] for r in con.execute(f"PRAGMA main.table_info({table})"))
        con.execute(f"INSERT INTO main.{table} ({columns}) SELECT {columns} FROM now.{table}")
    con.commit()
    con.close()
    History("history/history.db").close()
    m.restore("history/history.db", "copies", "history_20260101_120000_version1.db")
    h = History("history/history.db")
    assert h.messages(1) == [] and h.letters() == [] and h._version() == 10
    h.close()


def test_a_damaged_history_can_be_replaced_and_is_kept(place):
    good = m.back_up("history/history.db", "copies")
    Path("history/history.db").write_bytes(b"not a database at all" * 100)
    kept = m.restore("history/history.db", "copies", good)
    assert companies("history/history.db") == ["Example One"]
    assert Path("copies", kept).read_bytes().startswith(b"not a database") and not m.OURS.fullmatch(kept)


def test_restore_waits_for_readers_but_not_forever(place, monkeypatch):
    monkeypatch.setattr(m, "WAIT", 0.5)
    old = m.back_up("history/history.db", "copies")
    add_run("history/history.db", "Example Two")
    con = sqlite3.connect("history/history.db")
    con.execute("BEGIN")
    con.execute("SELECT * FROM runs").fetchall()
    with pytest.raises(m.Problem, match="in use"):
        m.restore("history/history.db", "copies", old)
    con.rollback()
    con.close()
    assert companies("history/history.db") == ["Example One", "Example Two"]


# ------------------------------------------------------------------ OneDrive

def test_onedrive_is_recognized(place, monkeypatch):
    assert not m.in_onedrive(place / "copies") and not m.in_onedrive("history/backups")
    assert m.in_onedrive("C:/Users/sam/OneDrive/Desktop/x") and m.in_onedrive("C:/Users/sam/OneDrive - Example Firm/x")
    monkeypatch.setenv("OneDriveCommercial", str(place / "Cloud"))
    assert m.in_onedrive(place / "cloud" / "copies") and not m.in_onedrive(place / "Cloudy")


# ------------------------------------------------------------------ cache

def fill_cache():
    for step, n in (("extraction", 2), ("tailoring", 3), ("messages", 1)):
        for i in range(n):
            p = Path("cache", step, f"{i:064x}.json")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}")


def test_clearing_never_touches_other_files(place):
    from resume_forge.cache import clear, count_entries
    fill_cache()
    Path("cache/master.json").write_text("yours")
    Path("cache/other").mkdir()
    Path("cache/other/x.json").write_text("yours")
    Path("cache/tailoring/notes.txt").write_text("yours")
    assert count_entries("cache") == 6 and clear("cache", "tailoring") == 3 and clear("cache") == 3
    assert sorted(p.name for p in Path("cache").rglob("*") if p.is_file()) == ["master.json", "notes.txt", "x.json"]


def test_the_count_is_shown_before_anything_is_deleted(web):
    fill_cache()
    text = words(web.get("/settings/maintenance").text)
    assert "6 saved answers" in text and "3 answers" in text
    ask = web.post("/settings/maintenance/cache", data={"step": "tailoring"})
    assert "Delete 3 saved answers?" in words(ask.text) and len(list(Path("cache").rglob("*.json"))) == 6
    Path("cache/tailoring", "f" * 64 + ".json").write_text("{}")
    ask = web.post("/settings/maintenance/cache", data={"step": "tailoring", "sure": "3"})      # there is one more now
    assert "Delete 4 saved answers?" in words(ask.text) and len(list(Path("cache").rglob("*.json"))) == 7
    done = web.post("/settings/maintenance/cache", data={"step": "tailoring", "sure": "4"})
    assert "4 saved answers were deleted" in words(done.text) and len(list(Path("cache").rglob("*.json"))) == 3
    web.post("/settings/maintenance/cache", data={"step": "", "sure": "3"})
    assert not list(Path("cache").rglob("*.json"))
    assert web.post("/settings/maintenance/cache", data={"step": "../x", "sure": "0"}).status_code == 404


# ------------------------------------------------------------------ the page

def test_back_up_and_restore_from_the_page(web):
    assert 'href="/settings/maintenance"' in web.get("/settings").text
    page = web.post("/settings/maintenance/backup")
    name = ours()[0]
    assert "Backed up" in words(page.text) and name in page.text and "1 run" in words(page.text)
    add_run("history/history.db", "Example Two")
    ask = web.post("/settings/maintenance/restore", data={"name": name})
    text = words(ask.text)
    assert "Restore this backup?" in text and "backed up first" in text and "2 runs" in text
    assert companies("history/history.db") == ["Example One", "Example Two"] and len(ours()) == 1
    done = web.post("/settings/maintenance/restore", data={"name": name, "sure": "yes"})
    assert "Restored" in words(done.text) and companies("history/history.db") == ["Example One"] and len(ours()) == 2
    assert "Example Two" not in web.get("/").text


def test_restore_and_clear_wait_until_nothing_is_being_worked_on(web):
    fill_cache()
    web.post("/settings/maintenance/backup")
    from types import SimpleNamespace
    jobs = web.app.state.wizard._jobs
    jobs["one"] = SimpleNamespace(id="one", state="working", finished=False, name="Example", where=lambda: "/new")
    page = web.post("/settings/maintenance/restore", data={"name": ours()[0], "sure": "yes"})
    assert page.status_code == 409 and len(ours()) == 1
    assert web.post("/settings/maintenance/cache", data={"step": "", "sure": "6"}).status_code == 409
    assert len(list(Path("cache").rglob("*.json"))) == 6


def test_finished_applications_are_closed_after_a_restore(web):
    """Their pages would show whichever run has that number now."""
    from resume_forge.web.wizard import Job
    from types import SimpleNamespace
    web.post("/settings/maintenance/backup")
    jobs = web.app.state.wizard._jobs
    for name, recorded in (("done", 1), ("open", None)):
        job = Job({}, {}, "", {"jd": "", "company": "", "role": ""})
        job.id, job.run, job.state = name, SimpleNamespace(recorded=recorded), "ready"
        jobs[name] = job
    web.post("/settings/maintenance/restore", data={"name": ours()[0], "sure": "yes"})
    assert set(jobs) == {"open"}


def test_the_backup_folder_can_be_chosen_and_onedrive_only_warns(web, place):
    page = web.get("/settings/maintenance").text
    assert 'value="history/backups"' in page and "OneDrive" not in page
    token = re.search(r'name="token" value="([^"]*)"', page).group(1)
    folder = place / "OneDrive" / "Copies"
    folder.parent.mkdir()
    saved = web.post("/settings/maintenance", data={"token": token, "backup_dir": str(folder)})
    assert "Saved" in saved.text and "inside OneDrive" in words(saved.text) and saved.status_code == 200
    assert load_config("config.yaml")["backup_dir"] == str(folder) and not folder.exists()
    page = web.post("/settings/maintenance/backup")
    assert len(ours(folder)) == 1 and "inside OneDrive" in words(page.text)


@pytest.mark.parametrize("bad", ["config.yaml", "no/such/place", "a<b>", KEY])
def test_a_folder_that_cannot_be_used_is_refused(web, bad):
    before = Path("config.yaml").read_bytes()
    token = re.search(r'name="token" value="([^"]*)"', web.get("/settings/maintenance").text).group(1)
    page = web.post("/settings/maintenance", data={"token": token, "backup_dir": bad})
    assert page.status_code == 400 and 'role="alert"' in page.text and Path("config.yaml").read_bytes() == before
    assert KEY not in page.text


def test_logs_are_listed_and_read_only(web):
    logs = Path("logs")
    logs.mkdir()
    (logs / "20260101_120000_call1_tailored_resume_x_request.json").write_text(json.dumps({"text": "<b>Reviewed logs</b>"}), encoding="utf-8")
    (logs / "ui.log").write_text("2026-01-01 starting\n" + f"refused key {KEY}\n", encoding="utf-8")
    (logs / "private.txt").write_text("not a log")
    page = web.get("/settings/maintenance")
    assert "resume text" in words(page.text) and "private.txt" not in page.text
    shown = web.get("/settings/maintenance/logs/20260101_120000_call1_tailored_resume_x_request.json")
    assert "&lt;b&gt;Reviewed logs" in shown.text and "<b>Reviewed" not in shown.text and "resume text" in words(shown.text)
    assert "<form" not in re.search(r"<main.*</main>", shown.text, re.S).group(0)
    ui = web.get("/settings/maintenance/logs/ui.log").text
    assert "starting" in ui and KEY not in ui
    for bad in ("private.txt", "..%2Fconfig.yaml", "%2e%2e%5cconfig.yaml", "20260101_120000_none.json"):
        assert web.get(f"/settings/maintenance/logs/{bad}").status_code == 404
    assert web.post("/settings/maintenance/logs/ui.log").status_code == 405


def test_a_long_log_shows_its_end_only(web):
    Path("logs").mkdir()
    Path("logs/ui.log").write_text("first line\n" + "x" * 80 + "\n" * 1 + ("a line\n" * 60_000) + "last line\n", encoding="utf-8")
    page = web.get("/settings/maintenance/logs/ui.log").text
    assert "last line" in page and "first line" not in page and "Only the end" in page and len(page) < 400_000


def test_problems_are_shown_on_the_page(web, monkeypatch):
    monkeypatch.setattr(m, "back_up", lambda *a: (_ for _ in ()).throw(m.Problem("The backup folder can't be written to.")))
    page = web.post("/settings/maintenance/backup")
    assert page.status_code == 400 and "can't be written to" in words(page.text)


def test_the_page_opens_with_a_damaged_history(web):
    Path("history/history.db").write_bytes(b"broken" * 1000)
    page = web.get("/settings/maintenance")
    assert page.status_code == 200


def test_it_waits_until_the_settings_can_be_used(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    web = TestClient(create_app({}, "broken", "config.yaml"), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"})
    for path in ("", "/logs/ui.log"):
        assert web.get(f"/settings/maintenance{path}", follow_redirects=False).status_code == 303
    assert web.post("/settings/maintenance/backup", follow_redirects=False).headers["location"] == "/settings"


def test_two_backups_at_once(place):
    done = []
    threads = [threading.Thread(target=lambda: done.append(m.back_up("history/history.db", "copies"))) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(done)) == 4 == len(ours("copies"))


def test_only_a_copy_from_before_an_update_is_called_that(web):
    web.post("/settings/maintenance/backup")
    assert "Made before an update" not in web.get("/settings/maintenance").text
    Path("history/backups/history_20260101_120000_version1.db").write_bytes(Path("history/history.db").read_bytes())
    assert web.get("/settings/maintenance").text.count("Made before an update") == 1
