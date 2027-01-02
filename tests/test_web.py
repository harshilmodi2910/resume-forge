"""The local web UI (v2 plan, Section 8): History and run pages. Made-up data only."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from resume_forge.history import History
from resume_forge.web.app import create_app
from test_history import record

BASE = "http://127.0.0.1:8000"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "history" / "history.db"


@pytest.fixture
def client(db_path):
    return TestClient(create_app({"history_file": str(db_path)}), base_url=BASE, headers={"origin": BASE})


def add(db_path, tmp_path, **kw):
    h = History(db_path)
    try:
        return record(h, tmp_path, **kw)
    finally:
        h.close()


def test_empty_history_says_how_to_start(client):
    r = client.get("/")
    assert r.status_code == 200 and "No runs yet" in r.text and 'href="/new"' in r.text and "python -m" not in r.text


def test_history_lists_and_filters_runs(client, db_path, tmp_path):
    a = add(db_path, tmp_path, company="Example Corp")
    b = add(db_path, tmp_path, company="Sample Bank", name="Alex_Rivera_Resume_Bank")
    page = client.get("/").text
    assert page.index(f"/runs/{b}\"") < page.index(f"/runs/{a}\"")          # newest first
    assert "88" in page and "70.6" in page and "Good match" in page
    page = client.get("/", params={"company": "bank"}).text
    assert "Sample Bank" in page and "Example Corp" not in page
    client.post(f"/runs/{a}/status", data={"status": "interview", "date": "2026-12-20"})
    page = client.get("/", params={"status": "interview"}).text
    assert "Example Corp" in page and "Sample Bank" not in page
    assert "Nothing matches these filters" in client.get("/", params={"company": "nobody"}).text


def test_run_page_shows_what_was_stored(client, db_path, tmp_path):
    rid = add(db_path, tmp_path)
    page = client.get(f"/runs/{rid}").text
    for text in ("SOC Analyst, Example Corp", "Strong", "Good match", "all good", "# Bullet changes", "phishing triage"):
        assert text in page


def test_unverified_run_is_marked_and_has_no_scores(client, db_path, tmp_path):
    rid = add(db_path, tmp_path, passed=False)
    assert "Unverified" in client.get("/").text
    page = client.get(f"/runs/{rid}").text
    assert "Truth check failed" in page and "<meter" not in page


def test_file_links_of_an_unverified_run_say_so(client, db_path, tmp_path):
    good, bad = add(db_path, tmp_path), add(db_path, tmp_path, company="Sample Bank", passed=False)
    for url in ("/?company=bank", f"/runs/{bad}"):
        page = client.get(url).text
        for kind in ("docx", "pdf"):
            assert f".{kind} (unverified)</a>" in page, url
            assert f".{kind}</a>" not in page
    assert page.count("Download the unverified") == 0 and "Download .docx (unverified)" in page
    assert "Download the unverified Word file of run" in client.get("/?company=bank").text     # read aloud too
    for url in ("/?company=example", f"/runs/{good}"):
        assert "(unverified)" not in client.get(url).text


def test_history_column_is_called_status(client, db_path, tmp_path):
    add(db_path, tmp_path)
    page = client.get("/").text
    assert '<th role="columnheader">Status</th>' in page and ">Application</th>" not in page


def test_stored_text_is_escaped(client, db_path, tmp_path):
    rid = add(db_path, tmp_path, company="<script>alert(1)</script>", jd="<img src=x onerror=alert(2)> Splunk")
    for url in ("/", f"/runs/{rid}"):
        page = client.get(url).text
        page, own = re.subn(r'<script src="/static/(?:ui|paper)\.js\?v=[0-9a-f]+" defer(?: blocking="render")?></script>', "", page)
        assert own == 2 and "<script" not in page and "<img" not in page and "&lt;script&gt;" in page


@pytest.mark.parametrize("kind,start", [("docx", b"PK"), ("pdf", b"%PDF")])
def test_download_is_the_stored_copy(client, db_path, tmp_path, kind, start):
    rid = add(db_path, tmp_path)
    (tmp_path / f"Alex_Rivera_Resume_Example.{kind}").write_bytes(b"overwritten later")
    r = client.get(f"/runs/{rid}/files/{kind}")
    assert r.status_code == 200 and r.content.startswith(start)
    assert r.headers["content-disposition"] == f"attachment; filename*=UTF-8''Alex_Rivera_Resume_Example.{kind}"


def test_status_is_recorded(client, db_path, tmp_path):
    rid = add(db_path, tmp_path)
    r = client.post(f"/runs/{rid}/status", data={"status": "applied", "date": "2026-12-20", "note": "via site"},
                    headers={"Origin": BASE}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/runs/{rid}"
    h = History(db_path)
    log = h.status_log(rid)
    h.close()
    assert [(x["status"], x["date"], x["note"]) for x in log] == [("applied", "2026-12-20", "via site")]


@pytest.mark.parametrize("data", [{"status": "hired"}, {"status": "applied", "date": "20 Dec"}, {}])
def test_bad_status_is_explained_and_not_saved(client, db_path, tmp_path, data):
    rid = add(db_path, tmp_path)
    r = client.post(f"/runs/{rid}/status", data={**data, "note": "keep me"})
    assert r.status_code == 400 and 'role="alert"' in r.text and "keep me" in r.text
    h = History(db_path)
    assert h.status_log(rid) == []
    h.close()


def test_history_shows_tags_and_can_edit_them(client, db_path, tmp_path):
    a, b = add(db_path, tmp_path, tag="first try"), add(db_path, tmp_path, company="Sample Bank")
    page = client.get("/?company=example").text
    assert '<span class="tag">first try</span>' in page and f'action="/runs/{a}/tag"' in page
    assert f'action="/runs/{b}/tag"' not in page
    assert "Add tag" in client.get("/?company=bank").text
    r = client.post(f"/runs/{a}/tag", data={"tag": " after  matching fix ", "next": "/?company=example"},
                    headers={"Origin": BASE}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?company=example"     # back to the same filter
    for url in ("/", f"/runs/{a}"):
        assert '<span class="tag">after matching fix</span>' in client.get(url).text
    client.post(f"/runs/{a}/tag", data={"tag": ""})
    assert '<span class="tag">' not in client.get("/").text


def test_a_bad_tag_is_explained_and_not_saved(client, db_path, tmp_path):
    rid = add(db_path, tmp_path, tag="keep")
    r = client.post(f"/runs/{rid}/tag", data={"tag": "x" * 61})
    assert r.status_code == 400 and "60" in r.text
    assert client.post("/runs/999/tag", data={"tag": "x"}).status_code == 404
    assert client.post(f"/runs/{rid}/tag", data={"tag": "x"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert '<span class="tag">keep</span>' in client.get("/").text


def test_a_tag_is_escaped_and_never_leaves_the_site(client, db_path, tmp_path):
    rid = add(db_path, tmp_path)
    r = client.post(f"/runs/{rid}/tag", data={"tag": '"><b>x', "next": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    page = client.get("/").text
    assert "<b>x" not in page and "&lt;b&gt;x" in page


def test_missing_run_or_file_is_404(client, db_path, tmp_path):
    rid = add(db_path, tmp_path)
    assert client.get("/runs/999").status_code == 404
    assert client.post("/runs/999/status", data={"status": "applied"}).status_code == 404
    assert client.get(f"/runs/{rid}/files/exe").status_code == 404


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:9999"])
def test_posts_from_other_sites_are_refused(client, db_path, tmp_path, origin):
    rid = add(db_path, tmp_path)
    r = client.post(f"/runs/{rid}/status", data={"status": "offer"}, headers={"Origin": origin})
    assert r.status_code == 403
    h = History(db_path)
    assert h.status_log(rid) == []
    h.close()


def test_other_host_names_are_refused(client):
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_pages_forbid_outside_content(client):
    r = client.get("/")
    assert "default-src 'none'" in r.headers["content-security-policy"] and r.headers["cache-control"] == "no-store"
    assert "https://" not in r.text and client.get("/static/style.css").status_code == 200


def test_ui_command(monkeypatch):
    from resume_forge import cli
    from resume_forge.web import app
    seen = {}
    monkeypatch.setattr(cli, "load_config", lambda p: {"history_file": "x.db"})
    monkeypatch.setattr(app, "serve", lambda cfg, port, open_browser, **kw: seen.update(port=port, open=open_browser) or 0)
    assert cli.main(["ui", "--port", "8123", "--no-browser"]) == 0
    assert seen == {"port": 8123, "open": False}


def test_ui_has_no_way_to_use_another_host(monkeypatch, capsys):
    import uvicorn
    from resume_forge import cli
    from resume_forge.web import app
    with pytest.raises(SystemExit):
        cli.make_parser().parse_args(["ui", "--host", "0.0.0.0"])
    assert "unrecognized arguments" in capsys.readouterr().err
    seen = {}
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets: seen.update(at=[s.getsockname() for s in sockets]))
    app.serve({"history_file": "unused.db", "host": "0.0.0.0"}, port=8124, open_browser=False)
    assert seen["at"] == [("127.0.0.1", 8124)]


def test_readme_table_lists_every_command():
    from pathlib import Path
    from resume_forge.cli import make_parser
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    commands = next(a for a in make_parser()._actions if a.dest == "cmd").choices
    missing = [c for c in commands if f"| `{c} " not in readme and f"| `{c}`" not in readme]
    assert not missing, f"not in the README commands table: {missing}"
