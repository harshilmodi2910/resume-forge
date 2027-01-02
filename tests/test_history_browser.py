"""The delete dialog in a real browser tab, on made-up runs."""
from __future__ import annotations

import os
import sys

import pytest
from tab import Tab, browser
from test_history_actions import h, web  # noqa: F401
from test_history import record

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform != "win32" or browser() is None,
                                reason="needs Edge or Chrome on this computer")


BROKEN = """[...document.querySelectorAll("dialog li")].flatMap(li => {
  const walk = document.createTreeWalker(li, NodeFilter.SHOW_TEXT), bad = []; let before = "", top = null;
  for (let n; n = walk.nextNode();) for (let i = 0; i < n.length; i++) {
    const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + 1);
    const c = n.data[i], y = r.getBoundingClientRect().top;
    if (/\\s/.test(c)) { before = ""; continue; }
    if (before && y - top > 5 && !/[_.-]$/.test(before)) bad.push(before + "|" + c);
    before += c; top = y;
  }
  return bad; })"""


def test_file_names_break_only_at_their_marks_in_a_narrow_window(web, h, tmp_path):  # noqa: F811
    rid = record(h, tmp_path, company="Example Corp", name="Jordan_Avery_Resume_Example_Corporation_Services")
    t = Tab(web.app, tmp_path)
    try:
        for width in (320, 360, 390, 420):
            t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
            t.go(f"/runs/{rid}")
            t.click("a[data-dialog]")
            t.until("!!document.querySelector('dialog[open]')")
            assert t.js("document.querySelectorAll('dialog li wbr').length") > 5
            assert t.js(BROKEN) == [], width
            assert t.js("(d => d.scrollWidth <= d.clientWidth)(document.querySelector('dialog'))")
    finally:
        t.close()


def test_delete_opens_a_dialog_that_can_be_left_and_deletes_only_after_the_button(web, h, tmp_path):  # noqa: F811
    keep, gone = record(h, tmp_path), record(h, tmp_path, company="Sample Bank")
    t = Tab(web.app, tmp_path)
    opened, link = "!!document.querySelector('dialog[open]')", "a[data-dialog]"
    try:
        t.go(f"/runs/{gone}")
        t.click(link)
        t.until(opened)
        text = t.js("document.querySelector('dialog').innerText")
        assert "Sample Bank" in text and "What goes" in text and "What stays" in text
        assert t.js("document.activeElement.textContent.trim()") == "Keep this run"      # Enter does no harm
        for kind in ("keyDown", "keyUp"):
            t.do("Input.dispatchKeyEvent", type=kind, key="Escape", code="Escape", windowsVirtualKeyCode=27)
        t.until(f"!({opened})")
        assert t.js(f"document.activeElement === document.querySelector('{link}')")
        t.click(link)
        t.until(opened)
        t.click("dialog [data-close]")
        t.until(f"!({opened})")
        assert t.js("location.pathname") == f"/runs/{gone}" and h.exists(gone)
        t.click(link)
        t.until(opened)
        t.click("dialog .danger")
        t.at("/")
        assert not h.exists(gone) and h.exists(keep) and f"Run {gone} was deleted" in t.js("document.body.innerText")
    finally:
        t.close()
