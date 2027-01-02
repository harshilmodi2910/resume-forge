"""Every page with the keyboard only, at 125% and 150% scaling, and with reduced motion. In a real
browser (Edge or Chrome, hidden) on the made-up sample. Skipped without one."""
from __future__ import annotations

import os
import re
import sys

import pytest
from tab import Tab, browser
from test_same_engine import loop_docx, loop_master  # noqa: F401
from test_web_layout import PAGES, make_site
from test_wizard_results import loop_site  # noqa: F401

# A window's inside at Windows scaling: (width, height, scaling). The heights leave room for the browser's bars.
SCALED = {"1920x1080 at 125%": (1536, 720, 1.25), "1920x1080 at 150%": (1280, 576, 1.5),
          "1366x768 at 125%": (1093, 480, 1.25), "1366x768 at 150%": (911, 380, 1.5)}
SMALLEST = SCALED["1366x768 at 150%"]
HELP = """(() => {
  const seen = e => e.checkVisibility({visibilityProperty: true}) && e.getClientRects().length;
  const group = new Set();
  // an open question keeps the rest of the page out of reach, so only what is in it counts
  window.stops = [...(document.querySelector("dialog:modal") || document).querySelectorAll("a[href], button, input, select, textarea, summary, [tabindex='0']")].filter(e =>
    !e.disabled && e.tabIndex >= 0 && e.type !== "hidden" && seen(e));
  window.name_of = e => (e.getAttribute("aria-label") || e.getAttribute("aria-labelledby") && document.getElementById(e.getAttribute("aria-labelledby"))?.textContent
    || [...(e.labels || [])].map(x => x.textContent).join(" ") || e.innerText || e.textContent || e.title || "").trim();
  window.where = () => {
    const e = document.activeElement;
    if (!e || e === document.body || e === document.documentElement) return null;
    const b = e.getBoundingClientRect(), bar = document.querySelector(".total"), s = getComputedStyle(e);
    const end = bar && (bar.compareDocumentPosition(e) & 2) && getComputedStyle(bar).position === "sticky" ? bar.getBoundingClientRect().top : innerHeight;
    return {i: stops.indexOf(e), what: e.outerHTML.slice(0, 110), name: name_of(e), ring: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2,
      seen: b.height < end * .7 ? b.top >= -1 && b.bottom <= end + 1 : b.bottom > 20 && b.top < end - 20};
  };
  return stops.length;
})()"""


@pytest.fixture(scope="module")
def tab(tmp_path_factory):
    if os.environ.get("CI") or sys.platform != "win32" or browser() is None:
        pytest.skip("needs Edge or Chrome on this computer")
    tmp = tmp_path_factory.mktemp("finish")
    t = Tab(make_site(tmp), tmp)
    t.do("Emulation.setFocusEmulationEnabled", enabled=True)
    t.do("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])      # nothing to wait for
    yield t
    t.close()


def size(tab, width, height, scale=1.0):
    tab.do("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=scale, mobile=False)


def visit(tab, name, opened=False):
    """The page itself: the pages about work in progress ask the server again and again, and stay."""
    tab.do("Page.navigate", url=tab.base + PAGES[name])
    tab.at(re.escape(PAGES[name].split("?")[0]))
    if opened:
        tab.js("document.querySelectorAll('details').forEach(x => { x.open = true; })")


@pytest.mark.parametrize("name", PAGES)
@pytest.mark.parametrize("opened", [False, True], ids=["as it opens", "everything open"])
def test_tab_reaches_everything_in_order_and_shows_where_it_is(tab, name, opened):
    size(tab, *(SMALLEST if opened else (1280, 576)))
    visit(tab, name, opened)
    count = tab.js(HELP)
    path, last = [], None
    if tab.js("!!document.querySelector('dialog:modal')"):          # it opens with its first button in focus
        path = [tab.js("where()")]
        assert path[0] and path[0]["i"] == 0, path
        last = 0
    for _ in range(count * 4 + 20):
        tab.press("Tab")
        at = tab.js("where()")
        if at is None or (path and at["i"] == path[0]["i"] and at["i"] != last):
            break
        if at["i"] != last or at["i"] < 0:
            path.append(at)
        last = at["i"]
    else:
        raise AssertionError(f"Tab never left the page: {path[-3:]}")
    order = [p["i"] for p in path if p["i"] >= 0]
    missed = tab.js(f"stops.filter((e, i) => !{order}.includes(i) && !(e.type === 'radio')).map(e => e.outerHTML.slice(0, 110))")
    assert not missed, missed
    assert order == sorted(order)
    assert not [p["what"] for p in path if p["i"] >= 0 and not p["name"]], "without a name"
    assert not [p["what"] for p in path if not p["ring"]], "without a visible focus ring"
    assert not [p["what"] for p in path if not p["seen"]], "out of view or behind the bar"


CLIPPED = """[...document.querySelectorAll("body *")].filter(e => {
  if (!e.checkVisibility({visibilityProperty: true}) || e.closest(".unseen, svg, .skip, pre, .log") || e.matches("input, textarea, select")) return false;
  if (getComputedStyle(e).textOverflow === "ellipsis" && e.title.trim().startsWith(e.textContent.trim())) return false;     // cut with "...", and whole on hover
  const s = getComputedStyle(e), text = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
  return (s.overflowX !== "visible" && !/auto|scroll/.test(s.overflowX) && text && e.scrollWidth > e.clientWidth + 1 && s.display !== "inline")
      || (/^(BUTTON|A)$/.test(e.tagName) && s.display !== "inline" && (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 2));
}).map(e => e.outerHTML.slice(0, 120))"""


@pytest.mark.parametrize("scaling", SCALED)
def test_history_rows_are_alike_and_never_cut_a_warning(tab, scaling):
    size(tab, *SCALED[scaling])
    visit(tab, "history")
    rows = tab.js("[...document.querySelectorAll('.runs tbody tr')].map(r => Math.round(r.offsetHeight))")
    assert max(rows) - min(rows) <= 2, rows
    cut = tab.js("""[...document.querySelectorAll('.runs .one')].filter(o => {
      const after = document.createRange(); after.selectNode(o.lastChild);
      return o.lastChild.nodeType !== 3 || after.getBoundingClientRect().right > o.getBoundingClientRect().right + 1;
    }).map(o => o.textContent)""")
    assert not cut, cut
    assert "(unverified)" in tab.js("document.querySelector('.runs').textContent") and ", not source-checked" in tab.js("document.querySelector('.runs').textContent")


@pytest.mark.parametrize("scaling", SCALED)
def test_every_page_fits_at_this_scaling(tab, scaling):
    width, height, scale = SCALED[scaling]
    size(tab, width, height, scale)
    bad = []
    for name in PAGES:
        visit(tab, name, opened=True)
        assert tab.js("devicePixelRatio") == scale
        wide = tab.js("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        bar = tab.js("(() => { const b = document.querySelector('.total'); return b && getComputedStyle(b).position === 'sticky' ? b.offsetHeight / innerHeight : 0; })()")
        small = tab.js("Math.min(...[...document.querySelectorAll('main a, main button, main p, main td, main label, main small')].filter(e => e.offsetHeight).map(e => parseFloat(getComputedStyle(e).fontSize)))")
        clipped = tab.js(CLIPPED)
        if wide > 0 or bar > .4 or small < 11 or clipped:
            bad.append((name, wide, round(bar, 2), small, clipped[:3]))
    assert not bad, "\n" + "\n".join(map(str, bad))


@pytest.mark.parametrize("scaling", SCALED)
def test_the_delete_dialog_fits_and_works_by_keyboard(tab, scaling):
    size(tab, *SCALED[scaling])
    visit(tab, "run")
    tab.js("document.querySelector('a[data-dialog]').focus()")
    tab.press("Enter")
    tab.until("!!document.querySelector('dialog[open]')")
    box = tab.js("(() => { const b = document.querySelector('dialog').getBoundingClientRect(); return [b.left, b.top, innerWidth - b.right, innerHeight - b.bottom]; })()")
    assert min(box) >= 0, box
    assert tab.js("document.querySelector('dialog').scrollTop") == 0 and tab.js("document.querySelector('dialog').contains(document.activeElement)")     # the title and a warning first
    inside = set()
    for _ in range(12):
        tab.press("Tab")
        at = tab.js("(() => { const e = document.activeElement, d = document.querySelector('dialog'), b = e.getBoundingClientRect(); if (e === document.body) return null; return [d.contains(e), e.innerText, b.top >= 0 && b.bottom <= innerHeight]; })()")
        if at is None:
            continue
        assert at[0] and at[2], at                                 # never behind the dialog, always in view
        inside.add(at[1].strip())
    assert any("Delete" in x for x in inside) and any("Cancel" in x or "Keep" in x for x in inside), inside
    tab.press("Escape")
    tab.until("!document.querySelector('dialog')")
    assert tab.js("document.activeElement.matches('a[data-dialog]')")


def test_the_first_tab_skips_the_menu(tab):
    size(tab, 1280, 576)
    visit(tab, "settings")
    tab.press("Tab")
    assert "Skip to content" in tab.js("document.activeElement.innerText")
    tab.press("Enter")
    tab.press("Tab")
    assert tab.js("!!document.activeElement.closest('main')")


def test_options_and_theme_by_keyboard(tab):
    size(tab, 1280, 576)
    visit(tab, "new application")
    tab.js("document.querySelector('.options > summary').focus()")
    tab.press("Enter")
    assert tab.js("document.querySelector('.options').open && document.activeElement.matches('.options > summary')")
    tab.press("Tab")
    tab.press("ArrowDown")
    assert tab.js("document.activeElement.name + document.activeElement.value") == "summaryon"
    tab.js("document.querySelector('[name=skip_improve]').focus()")
    tab.press(" ")
    assert tab.js("document.activeElement.checked")
    tab.js("document.querySelector('.more summary').focus()")
    tab.press("Enter")
    tab.js("document.querySelector('.themes [value=light]').focus()")
    tab.press("Enter")
    assert tab.js("document.documentElement.dataset.theme + document.activeElement.value") == "lightlight"


def test_the_theme_follows_windows_until_one_is_picked(tab):
    """System changes with Windows while the page is open. A choice wins over it and is kept, also on the next page."""
    light, dark = "rgb(245, 246, 245)", "rgb(14, 17, 16)"

    def windows(mode):
        tab.do("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}, {"name": "prefers-color-scheme", "value": mode}])

    def color():
        return tab.js("getComputedStyle(document.body).backgroundColor")
    size(tab, 1280, 576)
    tab.do("Network.clearBrowserCookies")
    try:
        windows("dark")
        visit(tab, "settings")
        assert color() == dark
        windows("light")
        assert color() == light
        for pick, seen in (("dark", (dark, dark)), ("light", (light, light)), ("system", (light, dark))):
            tab.click(".more summary")
            tab.click(f".themes [value={pick}]")
            tab.until(f"document.documentElement.dataset.theme === '{pick}'")
            tab.js("new Promise(r => setTimeout(r, 400))")          # the server has the choice too
            for page in ("settings", "history"):
                visit(tab, page)
                assert tab.js("document.querySelector('.themes [aria-pressed=true]').value") == pick
                for mode, want in zip(("light", "dark"), seen):
                    windows(mode)
                    assert color() == want, (pick, page, mode)
    finally:
        tab.do("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])


def test_the_editor_by_keyboard(tab):
    size(tab, *SMALLEST)
    tab.go("/full/master/edit")
    rows = "[...document.querySelectorAll('[data-list=\"experience.exp1.bullets\"] > [data-row]')].map(e => e.dataset.row)"
    tab.js("document.querySelectorAll('details').forEach(x => { x.open = true; })")
    before = tab.js(rows)
    assert len(before) > 1
    tab.js("document.querySelector('#editor input:not([type=hidden])').focus()")
    tab.press("Enter")                                             # Enter in a box must not move or remove a row, or leave
    tab.js("new Promise(r => setTimeout(r, 300))")
    assert tab.js("location.pathname").endswith("/master/edit") and tab.js(rows) == before
    tab.js(f"document.querySelector('[value=\"down:{before[0]}\"]').focus()")
    tab.press("Enter")
    assert tab.js(rows)[:2] == [before[1], before[0]] and tab.js("document.activeElement.value") == f"down:{before[0]}"
    tab.js(f"document.querySelector('[value=\"remove:{before[0]}\"]').focus()")
    tab.press(" ")
    assert before[0] not in tab.js(rows) and tab.js("document.activeElement !== document.body")
    tab.js("document.getElementById('undo').focus()")
    tab.press("Enter")
    assert before[0] in tab.js(rows) and tab.js("!!document.activeElement.closest('[data-row]')")


def tab_to(tab, q, most=150):
    """Press Tab until it is on this element, as a person without a mouse does."""
    for _ in range(most):
        tab.press("Tab")
        if tab.js(f"document.activeElement.matches({q!r})"):
            return
    raise AssertionError(f"Tab never came to {q} on {tab.js('location.pathname')}")


def test_a_whole_application_with_the_keyboard_only(loop_site, sample_jd, tmp_path):  # noqa: F811
    """From the posting to the saved run, marked as applied, without the mouse. Fake AI answers."""
    if os.environ.get("CI") or sys.platform != "win32" or browser() is None:
        pytest.skip("needs Edge or Chrome on this computer")
    from resume_forge.history import History
    web, _ = loop_site
    t = Tab(web.app, tmp_path)
    try:
        t.do("Emulation.setFocusEmulationEnabled", enabled=True)
        size(t, *SMALLEST)
        t.go("/new")
        tab_to(t, "[name=jd]")
        t.type(sample_jd)
        tab_to(t, "[name=company]")
        t.type("Keys Only Inc")
        tab_to(t, "main button.primary")
        t.press("Enter")
        t.at("/new/[^/]+/skills")
        tab_to(t, "[name=skill]")
        on = t.js("document.activeElement.checked")
        t.press(" ")
        assert t.js("document.activeElement.checked") is not on
        t.press(" ")
        tab_to(t, "main button.primary")
        t.press("Enter")
        t.at("/new/[^/]+/score")
        tab_to(t, "main button.primary")
        t.press("Enter")
        t.at("/new/[^/]+/improve")
        for step in ("review", "messages", "export"):
            t.until(f"document.readyState === 'complete' && !!document.querySelector(\"main a[href$='/{step}']\")")       # Improve has ended
            tab_to(t, f"main a[href$='/{step}']")
            t.press("Enter")
            t.at(f"/new/[^/]+/{step}")
        tab_to(t, "main form button")
        t.press("Enter")
        t.until("document.readyState === 'complete' && /applied/i.test(document.querySelector('main').innerText)")
    finally:
        t.close()
    h = History("history/history.db")
    run = h.run(1)
    h.close()
    assert run["company"] == "Keys Only Inc"


def moving(tab, allowed):
    tab.do("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "no-preference" if allowed else "reduce"}])
    out = {}
    for name in PAGES:
        visit(tab, name)
        out[name] = tab.js("""(() => { document.querySelectorAll("details").forEach(x => { x.open = true; });
          const long = x => x.split(",").some(t => parseFloat(t) > 0), found = new Set(document.getAnimations().map(a => a.animationName || a.transitionProperty));
          for (const e of document.querySelectorAll("*")) for (const p of ["", "::before", "::after", "::details-content"]) {
            const s = getComputedStyle(e, p || null); if (long(s.transitionDuration) || (s.animationName !== "none" && long(s.animationDuration))) found.add(e.tagName + p); }
          if (getComputedStyle(document.documentElement).scrollBehavior === "smooth") found.add("smooth scrolling");
          return [...found]; })()""")
    return out


def test_nothing_moves_when_the_system_asks_for_less_motion(tab):
    size(tab, 1280, 576)
    try:
        assert all(moving(tab, True).values())                     # the check itself sees motion where it is allowed
    finally:
        still = moving(tab, False)
    assert not {k: v for k, v in still.items() if v}
