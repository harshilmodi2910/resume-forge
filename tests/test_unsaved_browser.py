"""Leaving a page with text that was typed and not saved asks first, on every page with such boxes. Made-up data."""
from __future__ import annotations

import os
import sys
import time

import pytest
from tab import Tab, browser
from test_history_actions import h, web  # noqa: F401 (fixtures)
from test_web_layout import PAGES, make_site

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform != "win32" or browser() is None,
                                reason="needs Edge or Chrome on this computer")

# In each form that sends text, one box is changed as by typing. Answers the forms after which leaving would not ask.
EVERY_FORM = """(() => {
  const leaving = () => !dispatchEvent(new Event("beforeunload", {cancelable: true}));
  const out = {forms: 0, quiet: [], early: leaving()};
  for (const form of document.querySelectorAll("main form[method=post]")) {
    if (form.closest(".tracker") || form.matches("[data-unsaved]")) continue;       // it saves itself; and a page that always asks
    const box = [...form.elements].find(x => x.matches("textarea, input:not([type]), input[type=text], input[type=url], input[type=number]") && !x.readOnly);
    if (!box) continue;
    out.forms++;
    const was = box.value;
    box.value = "12";
    box.dispatchEvent(new Event("input", {bubbles: true}));
    if (!leaving()) out.quiet.push(form.getAttribute("action") + " " + box.name);
    box.value = was;
    box.dispatchEvent(new Event("input", {bubbles: true}));
  }
  out.after = leaving();
  return out; })()"""


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    folder = tmp_path_factory.mktemp("unsaved")
    t = Tab(make_site(folder), folder)
    yield t
    t.close()


def visit(t, url):
    t.do("Page.navigate", url=t.base + url)
    t.at(url.split("?")[0].split("#")[0] + ".*")


def open_all(t):
    """Open every closed part, and wait until none slides any more: a click on a moving box can miss it."""
    t.js("""(async () => {
      document.querySelectorAll("details").forEach(d => { d.open = true; });
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      await Promise.allSettled(document.getAnimations().filter(a => a instanceof CSSTransition).map(a => a.finished)); })()""")


def test_every_form_with_text_asks(full):
    seen, bad = 0, {}
    pages = {**PAGES, "answers": "/full/answers", "tracker": "/full/tracker"}
    for name, url in pages.items():
        visit(full, url)
        found = full.js(EVERY_FORM)
        seen += found["forms"]
        always = name == "save step"                        # it holds edits from the page before
        if found["quiet"] or (found["early"] or found["after"]) and not always:
            bad[name] = found
    assert not bad
    assert seen > 40


@pytest.mark.parametrize("name,url,box", [
    ("Answer bank", "/full/answers", "form.bank textarea"), ("Just want file", "/full/paste/files", "[name=resume]"),
    ("Convert", "/full/convert", "[name=body]"), ("Settings", "/full/settings/profile", "form.settings textarea"),
    ("New application", "/full/new", "[name=jd]")])
def test_a_link_asks_and_keeps_the_text(full, name, url, box):
    visit(full, url)
    full.asked, full.answer = 0, False
    full.click(".brand")                                    # nothing typed: no question
    full.at("/(full/)?.*")
    visit(full, url)
    assert full.asked == 0, name
    full.click(box)
    full.type("Typed and not saved. ")
    full.leave(".brand")
    assert full.asked == 1 and "Typed and not saved. " in full.js(f"document.querySelector({box!r}).value"), name
    full.answer = True
    visit(full, "/full/score")
    assert full.asked == 2


def test_saving_is_no_leaving(web, tmp_path):  # noqa: F811
    t = Tab(web.app, tmp_path)
    try:
        t.answer = False
        t.go("/answers")
        t.click("form.bank textarea")
        t.type("4 years")
        t.click("form.bank .total button")
        t.until("location.search === '?saved=yes'")
        t.leave(".links a[href='/score']")
        t.at("/score")
        assert t.asked == 0
    finally:
        t.close()


def test_text_the_server_refused_is_not_saved(web, tmp_path):  # noqa: F811
    """The page comes back with what was typed. Nothing changes after that, and it is still not saved."""
    t = Tab(web.app, tmp_path)
    try:
        t.answer = False
        t.go("/new")
        t.click("[name=jd]")
        t.type("Too short a posting")
        t.click(".go button")
        t.until("document.querySelector('.error') !== null")
        assert "Too short" in t.js("document.querySelector('[name=jd]').value")
        t.leave(".brand")
        assert t.asked == 1 and t.js("document.querySelector('[name=jd]').value") == "Too short a posting"
        t.answer = True
    finally:
        t.close()


def test_sending_one_form_asks_about_the_other(full):
    """Mark as sent would lose an edited letter. After Stay, the button works again."""
    url = PAGES["message"]
    visit(full, url)
    open_all(full)
    full.asked, full.answer = 0, False
    full.click("textarea[name=body]")
    full.type("My own line. ")
    full.click("form[action$='/sent'] button")
    for _ in range(100):
        if full.asked or full.js("location.search"):
            break
        time.sleep(0.03)
    assert full.asked == 1 and "My own line. " in full.js("document.querySelector('textarea[name=body]').value")
    assert full.js("!document.querySelector('form[data-sent], button[aria-busy]')")
    full.answer = True


def test_split_answers_are_not_saved_yet(web, h, tmp_path):  # noqa: F811
    """The page after Split into answers holds text that is nowhere else."""
    from test_tracker_pages import run
    run(h, tmp_path, company="Alpha Corp", role="SOC Analyst", link="", name="R1")
    t = Tab(web.app, tmp_path)
    try:
        t.answer = False
        t.go("/runs/1")
        open_all(t)
        t.click("form[action$='/paste'] textarea")
        t.type("1. Because of the clinics.\n2. In June.")
        t.click("form[action$='/paste'] button")
        t.until("document.querySelector('form[action$=\"/paste/save\"]') !== null")
        t.click("h1")
        t.leave(".brand")
        assert t.asked == 1
        t.answer = True
    finally:
        t.close()


def test_a_download_does_not_ask(full):
    """The page stays, so nothing is lost."""
    visit(full, PAGES["message"])
    open_all(full)
    full.asked, full.answer = 0, False
    full.click("textarea[name=body]")
    full.type("My own line. ")
    full.click("a[href*='/files/']")
    time.sleep(1)
    assert full.asked == 0 and "My own line. " in full.js("document.querySelector('textarea[name=body]').value")
    full.answer = True
