"""The editor's script in a real browser tab, on the made-up sample resume."""
from __future__ import annotations

import os
import sys

import pytest
from test_master_edit import saved
from test_master_page import place, versions, web  # noqa: F401
from tab import Tab, browser

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform != "win32" or browser() is None,
                                reason="needs Edge or Chrome on this computer")
CLEAN, DIRTY, ORDER = "No unsaved changes", "Unsaved changes", "b1,b2,b3,b4,b5"
SAVE = "button[value=review].primary"


@pytest.fixture
def tab(web, tmp_path):  # noqa: F811
    t = Tab(web.app, tmp_path)
    try:
        t.go("/master/edit")
        yield t
    finally:
        t.close()


def row(n):
    return f'[data-row="experience.exp1.bullets.exp1_{n}"]'


def bullets(t):
    return t.js("""[...document.querySelectorAll('[data-list="experience.exp1.bullets"] > li')].map(e => e.dataset.row.split("_")[1]).join()""")


def said(t):
    return t.js("document.getElementById('unsaved').textContent")


def button(step, n):
    return f'{row(n)} button[value^="{step}:"]'


def test_rows_notes_undo_and_drag(tab):
    t = tab
    assert said(t) == CLEAN and bullets(t) == ORDER
    t.click('[data-row="experience.exp1"] summary')
    t.click(row("b2") + " textarea")
    t.until(f"document.activeElement === document.querySelector('{row('b2')} textarea')")
    t.type(" utilized ")
    assert said(t) == DIRTY
    t.until(f"document.querySelector('{row('b2')} .notes').textContent.includes('Banned words: utilized')")
    for _ in " utilized ":
        for kind in ("keyDown", "keyUp"):
            t.do("Input.dispatchKeyEvent", type=kind, key="Backspace", code="Backspace", windowsVirtualKeyCode=8)
    assert said(t) == CLEAN                                 # typed back: nothing to lose
    t.click(button("down", "b1"))
    assert bullets(t) == "b2,b1,b3,b4,b5" and said(t) == DIRTY
    assert t.js("document.activeElement.value") == "down:experience.exp1.bullets.exp1_b1"       # the keyboard can go on
    t.click(button("up", "b1"))
    assert bullets(t) == ORDER and said(t) == CLEAN
    t.click(button("remove", "b3"))
    assert bullets(t) == "b1,b2,b4,b5"
    t.click("#undo")
    assert bullets(t) == ORDER and said(t) == CLEAN
    t.drag(row("b4") + " .drag", row("b1"))
    assert bullets(t) == "b4,b1,b2,b3,b5" and said(t) == DIRTY
    t.click('button[value="add:experience.exp1.bullets"]')
    t.until(f"!!document.querySelector('{row('b6')}')")
    assert t.js("document.activeElement.name") == "experience.exp1.bullets.exp1_b6.text"
    t.click('button[value="add:experience"]')
    t.until("!!document.querySelector('[data-row=\"experience.exp3\"]')")
    t.type("New Role")
    assert t.js("document.querySelector('[data-row=\"experience.exp3\"] [data-name]').textContent") == "New Role"


def test_leaving_asks_only_with_unsaved_changes_and_nothing_is_lost(tab, place):  # noqa: F811
    t = tab
    t.click('nav a[href="/new"]')
    t.at("/new")
    assert t.asked == 0
    t.go("/master/edit")
    t.click('[name="header.1.text"]')
    t.do("Input.dispatchKeyEvent", type="keyDown", key="End", code="End", windowsVirtualKeyCode=35)
    t.type(" Edited")
    t.answer = False
    t.leave('nav a[href="/new"]')
    assert t.asked == 1 and t.js("location.pathname") == "/master/edit"             # stayed, with the text
    t.click(SAVE)
    t.at("/master/edit/.+/review")
    assert t.asked == 1                                     # Save is no leaving
    t.leave('nav a[href="/new"]')
    assert t.asked == 2 and t.js("location.pathname").endswith("/review")
    t.click("a.back.keep")
    t.at("/master/edit/[^/]+")
    name = "document.querySelector('[name=\"header.1.text\"]').value"
    assert t.asked == 2 and t.js(name) == "Jordan Avery Edited" and said(t) == DIRTY
    t.click('button[value="add:certifications"]')
    t.until("document.querySelectorAll('[data-list=certifications] > li').length === 3")
    t.type("New Certificate")
    t.click(SAVE)
    t.at("/master/edit/.+/review")
    t.answer = True
    t.js("history.back()")                                  # the browser's own Back finds the edits, new rows too
    t.at("/master/edit/[^/]+")
    assert t.js(name) == "Jordan Avery Edited" and t.js("[...document.querySelectorAll('[data-list=certifications] input')].at(-1).value") == "New Certificate"
    asked = t.asked
    t.click(SAVE)
    t.at("/master/edit/.+/review")
    t.click('[name="note"]')
    t.type("name edited")
    t.click('form[data-unsaved] .primary')
    t.at("/master")
    assert t.asked == asked and saved()["header"][0] == "Jordan Avery Edited" and versions()[-1]["note"] == "name edited"


def test_open_check_and_save_changes_nothing(tab, place):  # noqa: F811
    before = (place / "master.json").read_bytes()
    tab.click('button[value="check"]:not(.unseen)')
    tab.click(SAVE)
    tab.at("/master/edit/.+/review")
    assert "Nothing was changed" in tab.js("document.body.innerText") and (place / "master.json").read_bytes() == before


@pytest.mark.parametrize("width", [360, 420])
def test_narrow_the_buttons_are_at_the_title_and_the_bar_hides_no_note(tab, width):
    t = tab
    t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
    t.go("/master/edit")
    entry = '[data-row="experience.exp1"]'
    t.click(entry + " summary")
    box = lambda q: t.js(f"(b => [b.top, b.bottom, b.left, b.right])(document.querySelector('{q}').getBoundingClientRect())")  # noqa: E731
    title, tools, first = box(entry + " summary"), box(entry + " > .tools"), box(entry + " .boxes")
    assert title[0] <= tools[0] and tools[1] <= first[0], (title, tools, first)
    # a bullet whose box ends right at the bar: its new note must still come into view
    t.click(row("b4") + " textarea")
    t.js(f"""(() => {{ const b = document.querySelector('{row("b4")} textarea').getBoundingClientRect(), bar = document.querySelector(".total").getBoundingClientRect();
        scrollBy({{top: b.bottom - bar.top + 4, behavior: "instant"}}); }})()""")
    t.type(" utilized ")
    t.until(f"document.querySelector('{row('b4')} .notes').textContent.includes('utilized')")
    t.until(f"document.querySelector('{row('b4')} .notes').getBoundingClientRect().bottom <= document.querySelector('.total').getBoundingClientRect().top")
