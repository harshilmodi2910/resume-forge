"""The Tracker in a real browser tab: edits that save themselves, and a narrow window. Made-up runs."""
from __future__ import annotations

import os
import sys

import pytest
from tab import Tab, browser
from test_history_actions import h, web  # noqa: F401 (fixtures)
from test_tracker_pages import day, three  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform != "win32" or browser() is None,
                                reason="needs Edge or Chrome on this computer")


def test_edits_save_themselves(web, three, tmp_path):  # noqa: F811
    t = Tab(web.app, tmp_path)
    said = "(document.querySelector('tr[data-id=\"2\"] .note-box [role=status]').textContent)"
    try:
        t.go("/tracker")
        assert not t.js("!!document.querySelector('.tracker tr button:not([hidden])')")
        t.click('tr[data-id="2"] textarea')
        t.type("Call Dana")
        t.until(f"{said} === 'Saved'")
        assert three.application(2)["notes"] == "Call Dana"
        t.js(f"(e => {{ e.focus(); e.value = '{day(0)}'; e.dispatchEvent(new Event('change', {{bubbles: true}})); e.blur(); }})"
             "(document.querySelector('tr[data-id=\"2\"] input[type=date]'))")
        t.until("document.querySelector('tr[data-id=\"2\"]').classList.contains('due')")
        assert three.application(2)["follow_up"] == day(0) and "2 follow-ups due" in t.js("document.querySelector('.title').innerText")
        t.click('tr[data-id="3"] textarea')
        t.type("Typed just before leaving")
        t.go("/")
        t.go("/tracker")
        assert "Typed just before leaving" in t.js("document.querySelector('tr[data-id=\"3\"] textarea').value")
    finally:
        t.close()


def test_it_fits_a_narrow_window(web, three, tmp_path):  # noqa: F811
    t = Tab(web.app, tmp_path)
    try:
        for width in (340, 600, 900, 1280, 1600):
            t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
            t.go("/tracker")
            assert t.js("document.documentElement.scrollWidth <= innerWidth"), width
    finally:
        t.close()


OVERLAPS = """(() => {
  const boxes = [...document.querySelectorAll("main form.fields input:not([type=hidden]), main form.fields select, main form.fields button")]
    .map(x => [x.name || "button", x.getBoundingClientRect()]);
  const out = [];
  boxes.forEach(([a, p], i) => {
    if (p.right > document.documentElement.clientWidth) out.push(a + " leaves the window");
    if (a === "q" && p.width < 160) out.push("Search is too small: " + p.width);
    for (const [b, q] of boxes.slice(i + 1))
      if (p.left < q.right - 1 && q.left < p.right - 1 && p.top < q.bottom - 1 && q.top < p.bottom - 1) out.push(a + " and " + b);
  });
  return out; })()"""


@pytest.mark.parametrize("company", ["Acme", "Coastal Ridge Federal Solutions", "A Company With A Very Long Name " * 3])
def test_the_filter_boxes_never_overlap(web, three, tmp_path, company):  # noqa: F811
    """The width where Search ran under Source depended on the longest company name."""
    three.con.execute("UPDATE applications SET company=? WHERE id=1", (company.strip(),))
    three.con.commit()
    t = Tab(web.app, tmp_path)
    try:
        t.go("/tracker")
        bad = {}
        for width in range(320, 1940, 20):
            t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
            if found := t.js(OVERLAPS):
                bad[width] = found
        assert not bad
    finally:
        t.close()
