"""The Tracker view, the boxes on the forms and the form on each entry's page. Made-up data."""
from __future__ import annotations

import datetime as dt
import html
import io
import re

import openpyxl
import pytest

from resume_forge import tracker
from resume_forge.history import History
from test_history import MASTER, files
from test_history_actions import h, web  # noqa: F401 (fixtures)
from test_history_actions import write_letter
from test_message_pages import done, site  # noqa: F401 (fixture)
from test_messages import cfg  # noqa: F401 (fixture)
from test_pasted_letter import BODY
from test_pasted_letter_pages import web as full  # noqa: F401 (fixture)
from test_pasted_resume import RESUME
from test_tracker import COLUMNS, LINK, run
from test_web_design import Page
from test_wizard_results import words

TODAY = dt.date.today()
OPEN = "Tracker is open in Excel, it will update when you close it"


def day(n: int) -> str:
    return (TODAY + dt.timedelta(days=n)).isoformat()


@pytest.fixture
def three(h, tmp_path):  # noqa: F811
    """Alpha (LinkedIn, due), Beta (company site, in 3 days) and Gamma (no link, no follow-up)."""
    for n, (company, role, link, follow, built) in enumerate((("Alpha Corp", "SOC Analyst", LINK, day(-1), day(-40)),
                                                              ("Beta Bank", "Engineer", "https://careers.example.com/1", day(3), day(-2)),
                                                              ("Gamma Labs", "Analyst", "", "", day(0))), 1):
        run(h, tmp_path, company=company, role=role, link=link, name=f"R{n}")
        h.edit_application(n, follow_up=follow)
        h.con.execute("UPDATE applications SET built_at=? WHERE id=?", (built + "T10:00:00", n))
        h.con.commit()
    return h


def rows(web, query="") -> list[str]:  # noqa: F811
    page = web.get("/tracker" + query)
    assert page.status_code == 200, page.text
    return re.findall(r'data-label="Company">\s*([^<]+?)\s*<', page.text)


def test_the_view(web, three):  # noqa: F811
    text = web.get("/tracker").text
    p, said = Page(text), words(text)
    assert p.h1 == 1 and not p.unlabeled and not p.styles and not p.bare_icons
    assert "3 applications, 1 follow-up due" in said
    heads = [words(x).strip() for x in re.findall(r'<th role="columnheader"[^>]*>(.*?)</th>', text, re.S)]
    assert heads == COLUMNS
    for part in ("Open in Excel", "Download tracker", "Rebuild tracker from History", "LinkedIn", "Company site"):
        assert part in said, part
    assert f'<a class="name" href="{LINK}" target="_blank" rel="noopener noreferrer"' in text
    assert 'href="/runs/1"' in text and 'href="/runs/1/files/docx"' in text and "R1.docx" in html.unescape(re.sub("<wbr>", "", text))
    assert TODAY.strftime("%b ") in said and f"{TODAY:%b} {TODAY.day}, {TODAY.year}" in said
    assert text.count('<tr role="row" class="due"') == 1 and "Follow-up due" in said
    assert 'href="/tracker"' in web.get("/").text and re.search(r'<a href="/" aria-current="page">History', text)
    assert text.count("<input type=\"date\"") >= 3 and text.count("<textarea") == 3


def test_empty(web):  # noqa: F811
    said = words(web.get("/tracker").text)
    assert "No applications yet" in said


@pytest.mark.parametrize("query,expected", [
    ("", "Gamma Beta Alpha"), ("?sort=date&way=up", "Alpha Beta Gamma"), ("?sort=company", "Alpha Beta Gamma"), ("?sort=company&way=down", "Gamma Beta Alpha"),
    ("?sort=source", "Beta Alpha Gamma"), ("?sort=follow_up", "Alpha Beta Gamma"), ("?sort=follow_up&way=down", "Beta Alpha Gamma"), ("?sort=nonsense", "Gamma Beta Alpha"),
    ("?q=engineer", "Beta"), ("?q=r3.docx", "Gamma"), ("?q=nothing", ""), ("?source=LinkedIn", "Alpha"), ("?source=none", "Gamma"),
    ("?company=Beta+Bank", "Beta"), ("?due=due", "Alpha"), ("?due=week", "Beta"), ("?due=none", "Gamma"),
    ("?applied=30", "Gamma Beta"), (f"?since={day(-3)}&until={day(-1)}", "Beta"), ("?since=nonsense", "Gamma Beta Alpha"), ("?q=analyst&due=due", "Alpha")])
def test_sort_search_and_filter(web, three, query, expected):  # noqa: F811
    assert [x.split()[0] for x in rows(web, query)] == expected.split()


def test_this_week_starts_on_monday(web, three):  # noqa: F811
    monday = TODAY - dt.timedelta(days=TODAY.weekday())
    for n, d in ((1, monday), (2, monday - dt.timedelta(days=1))):
        three.con.execute("UPDATE applications SET built_at=? WHERE id=?", (d.isoformat() + "T00:00:01", n))
    three.con.commit()
    assert sorted(rows(web, "?applied=week")) == ["Alpha Corp", "Gamma Labs"]


def test_an_edit_is_saved_and_written_to_excel(web, three):  # noqa: F811
    r = web.post("/tracker/2", data={"notes": "Call Dana"}, headers={"accept": "application/json"})
    assert r.status_code == 200 and r.json()["saved"] is True and r.json()["count"] == "3 applications, 1 follow-up due"
    r = web.post("/tracker/2", data={"follow_up": day(0)}, headers={"accept": "application/json"})
    assert r.json()["due"] is True and r.json()["count"] == "3 applications, 2 follow-ups due"
    book = openpyxl.load_workbook(tracker.path_for(three.path)).active
    assert book["L3"].value == "Call Dana" and book["K3"].value.date() == TODAY
    r = web.post("/tracker/2", data={"follow_up": "soon"}, headers={"accept": "application/json"})
    assert r.status_code == 400 and "date" in r.json()["error"]
    assert web.post("/tracker/99", data={"notes": "x"}, headers={"accept": "application/json"}).status_code == 404


def test_without_the_script_only_what_changed_is_saved(web, three):  # noqa: F811
    three.edit_application(2, notes="Changed in another window")
    r = web.post("/tracker/2", data={"follow_up": day(9), "was_follow_up": day(3), "notes": "", "was_notes": "", "next": "/tracker?sort=role"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/tracker?sort=role"
    a = three.application(2)
    assert (a["follow_up"], a["notes"]) == (day(9), "Changed in another window")


def test_other_columns_cannot_be_changed_there(web, three):  # noqa: F811
    web.post("/tracker/1", data={"company": "X", "role": "X", "link": "https://example.com", "notes": "ok"})
    assert three.application(1)["company"] == "Alpha Corp" and three.application(1)["link"] == LINK


def test_opening_the_view_reads_excel_and_shows_warnings(web, three):  # noqa: F811
    web.get("/tracker")
    path = tracker.path_for(three.path)
    book = openpyxl.load_workbook(path)
    book.active["L2"], book.active["B4"] = "From Excel", "<b>Renamed"
    book.save(path)
    text = web.get("/tracker").text
    assert "From Excel" in text and "&lt;b&gt;Renamed" in text and "<b>Renamed" not in text
    assert "Renamed" in web.get("/tracker").text
    web.post("/tracker/notices/close")
    assert "Renamed" not in web.get("/tracker").text


def test_the_buttons(web, three, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr(web.app.state, "open_file", opened.append)
    assert web.post("/tracker/open", follow_redirects=False).status_code == 303
    assert opened == [str(tracker.path_for(three.path).resolve())]
    r = web.get("/tracker/applications.xlsx")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"] and "applications.xlsx" in r.headers["content-disposition"]
    assert openpyxl.load_workbook(io.BytesIO(r.content)).active["B2"].value == "Gamma Labs"
    tracker.path_for(three.path).unlink()
    r = web.post("/tracker/rebuild")
    assert r.status_code == 200 and "The Excel file was made again" in words(r.text) and tracker.path_for(three.path).exists()


def test_excel_that_cannot_be_opened_is_said(web, three, monkeypatch):  # noqa: F811
    def fail(path):
        raise OSError("no application")
    monkeypatch.setattr(web.app.state, "open_file", fail)
    r = web.post("/tracker/open")
    assert "could not be opened" in words(r.text) and "Download tracker" in words(r.text)


def test_open_in_excel_is_said_everywhere_and_the_download_is_current(web, three, monkeypatch, tmp_path):  # noqa: F811
    web.get("/tracker")

    def locked(a, b):
        raise PermissionError(13, "in use")
    with monkeypatch.context() as m:
        m.setattr(tracker.os, "replace", locked)
        r = web.post("/tracker/3", data={"notes": "While open"}, headers={"accept": "application/json"})
        assert r.json()["saved"] is True and OPEN in r.json()["message"]
        text = web.get("/tracker").text
        assert OPEN in text and "While open" in text and OPEN in web.get("/runs/3").text
        assert OPEN in web.post("/tracker/rebuild").text
        r = web.get("/tracker/applications.xlsx")
        assert openpyxl.load_workbook(io.BytesIO(r.content)).active["L2"].value == "While open"
    assert OPEN not in web.get("/tracker").text and openpyxl.load_workbook(tracker.path_for(three.path)).active["L2"].value == "While open"


def test_a_note_cannot_break_the_page(web, three):  # noqa: F811
    three.edit_application(1, notes="</textarea><script>x</script>")
    assert "<script>x" not in web.get("/tracker").text


# ------------------------------------------------------------------ the forms

@pytest.mark.parametrize("page", ["/new", "/paste/files", "/convert", "/letters"])
def test_every_form_that_starts_an_application_has_the_boxes(full, page):  # noqa: F811
    text = full[0].get(page).text
    p = Page(text)
    assert not p.unlabeled and p.h1 == 1
    for name in ("link", "location"):
        assert f'name="{name}"' in text, name
    assert '<select name="source"' in text and "Job link (optional)" in words(text) and "Location (optional)" in words(text)


def test_a_letter_for_a_run_does_not_ask(full):  # noqa: F811
    assert 'name="link"' not in full[0].get("/convert?run=1").text


def files_of(browser, **boxes):
    data = {"company": "Example Harbor Services", "role": "Analyst", "to_name": "", "resume": RESUME, "letter": "", **boxes}
    r = browser.post("/paste/files", data=data, follow_redirects=False)
    assert r.status_code == 303, words(r.text)
    return done(browser, r.headers["location"])


def test_just_want_file_fills_a_row_and_make_again_keeps_it(full):  # noqa: F811
    browser, _, db = full
    at = files_of(browser, link=LINK, location="Reston, VA")
    text = browser.get(at).text
    assert html.escape(LINK) in text and "Reston, VA" in text and 'href="/tracker"' in text
    book = openpyxl.load_workbook(tracker.path_for(db)).active
    assert book["B2"].value == "Example Harbor Services" and book["E2"].value == LINK
    h = History(db)                                                 # noqa: F811
    before = len(h.applications())
    files_of(browser, letter=BODY, earlier="1", link=LINK, location="Reston, VA")
    assert len(h.applications()) == before and h.applications()[0]["letter"]
    h.close()


def test_convert_fills_a_row(full):  # noqa: F811
    browser, _, db = full
    r = browser.post("/convert", data={"body": BODY, "company": "Sample Bank", "role": "Analyst", "link": "indeed.com/viewjob?jk=1"}, follow_redirects=False)
    text = browser.get(done(browser, r.headers["location"])).text
    h = History(db)                                                 # noqa: F811
    a = next(a for a in h.applications() if a["company"] == "Sample Bank")
    assert a["source"] == "Indeed" and a["letter"] and not a["resume"] and "indeed.com/viewjob" in text
    h.close()


@pytest.mark.parametrize("page,data", [("/paste/files", {"resume": RESUME}), ("/convert", {"body": BODY}), ("/letters", {"jd": "x" * 400}), ("/new", {"jd": "x" * 400})])
def test_a_bad_link_is_said_and_nothing_typed_is_lost(full, page, data):  # noqa: F811
    r = full[0].post(page, data={**data, "company": "Kept Corp", "link": "javascript:alert(1)", "location": "Reston, VA"})
    assert r.status_code == 400 and "link" in words(r.text).lower() and "Kept Corp" in r.text and "Reston, VA" in r.text and 'value="javascript:alert(1)"' in r.text


# ------------------------------------------------------------------ the form on an entry's page

def test_the_details_are_changed_on_the_entrys_page(web, three):  # noqa: F811
    text = web.get("/runs/3").text
    assert not Page(text).unlabeled and re.search(r'action="/tracker/3/details"', text)
    r = web.post("/tracker/3/details", data={"link": "dice.com/job/1", "source": "", "location": "Denver, CO", "next": "/runs/3"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/runs/3"
    a = three.application(3)
    assert (a["link"], a["source"], a["location"]) == ("https://dice.com/job/1", "Dice", "Denver, CO")
    assert openpyxl.load_workbook(tracker.path_for(three.path)).active["F2"].value == "Dice"
    web.post("/tracker/3/details", data={"link": "dice.com/job/1", "source": "Referral", "location": ""})
    assert three.application(3)["source"] == "Referral" and three.application(3)["location"] == ""
    r = web.post("/tracker/3/details", data={"link": "javascript:x"})
    assert r.status_code == 400 and three.application(3)["link"] == "https://dice.com/job/1"


def test_a_letters_entry_has_the_form_too(web, h, tmp_path):  # noqa: F811
    from test_history import MASTER
    owner = h.save_letter(master=MASTER, jd_raw="A posting.", source="master", plan={}, company="Example Corp", role="Analyst")
    write_letter(h, owner, files=files(tmp_path, "Letter"))
    assert "/details" in web.get("/letters/1/messages").text


def test_retailoring_keeps_the_details(web, three):  # noqa: F811
    text = web.get("/new?again=1").text
    assert f'value="{LINK}"' in text


def test_the_delete_pages_say_what_happens_to_the_row(web, three):  # noqa: F811
    assert "Its row in the Tracker, with its follow-up date and notes" in words(web.get("/runs/1/delete").text)


def test_deleting_other_entries_says_what_happens_to_the_row(web, h, tmp_path):  # noqa: F811
    def ask(url):
        said = words(web.get(url).text)
        return "goes too, with its follow-up date and notes" in said, "Its row in the Tracker stays" in said
    made = [h.save_made(form={"company": "Alpha Corp", "role": "Analyst", "resume": RESUME, "letter": ""}, master=MASTER, files=files(tmp_path, f"M{n}"), data={})
            for n in range(2)]
    assert ask(f"/paste/files/{made[0]}") == (False, True)
    assert web.post(f"/paste/files/{made[1]}/delete", data={"sure": "yes"}, follow_redirects=False).status_code == 303
    assert ask(f"/paste/files/{made[0]}") == (True, False)
