"""The 3D scene on the working pages, busy buttons and small effects: what they show, and that they can hold still. Made-up data."""
from __future__ import annotations

import re
import time

import pytest

from resume_forge.history import History
from resume_forge.web.wizard import LOOKS, Job, Stage
from tab import Tab
from tab import browser as find_browser
from test_history import MASTER, scores
from test_message_pages import site  # noqa: F401 (fixture)
from test_messages import COMPANY, ROLE, cfg  # noqa: F401 (fixture)
from test_web_design import STATIC, Page, css

WIZARD = STATIC.parent / "wizard.py"
KINDS = {"read", "match", "write", "check", "build", "save"}
needs_browser = pytest.mark.skipif(find_browser() is None, reason="needs Edge or Chrome")


def working(app, *labels):
    job = Job({}, {}, "", {"jd": "", "company": COMPANY, "role": ROLE})
    job.id, job.part, job.state, job.started = "busy", "tailoring", "working", time.monotonic()
    job.stages = [Stage(x, None, "working" if n == 0 else "waiting") for n, x in enumerate(labels)]
    app.state.wizard._jobs["busy"] = job
    return job


STAGES = ("Tailor the wording", "Build the files and fit the pages", "Score the resume")


def test_every_kind_of_work_has_a_look_of_its_own():
    code = WIZARD.read_text(encoding="utf-8")
    labels = [x for line in re.findall(r"Stage\((.*)", code) for x in re.findall(r'"([A-Z][^"]+)"', line)]
    assert len(labels) >= 14 and not [x for x in labels if x.split()[0] not in LOOKS]
    assert set(LOOKS.values()) <= KINDS
    for kind in KINDS:
        assert f".scene.{kind} " in css(), kind


def test_the_working_page_shows_the_real_stages(site):  # noqa: F811
    web, _ = site
    working(web.app, *STAGES)
    text = web.get("/new/busy/tailor").text
    p = Page(text)
    assert p.h1 == 1 and not p.styles and not p.bare_icons
    assert re.search(r'<div class="scene write" aria-hidden="true">', text)
    assert "Step 1 of 3" in text and text.count(STAGES[0]) == 1, "named in the list, not under the scene as well"
    assert text.count('class="node"') == 3 and 'class="log"' in text
    assert web.get("/new/busy/status").json()["stages"][1]["look"] == "build"


def test_a_single_stage_is_named_under_the_scene(site):  # noqa: F811
    web, _ = site
    working(web.app, "Read the posting")
    text = web.get("/new/busy/tailor").text
    assert re.search(r'<p class="now">\s*<span>Read the posting</span></p>', text) and "Step 1 of 1" not in text


def test_a_stopped_step_shows_no_scene(site):  # noqa: F811
    web, _ = site
    job = working(web.app, *STAGES)
    job.state, job.error, job.stages[0].status = "failed", "Made-up problem", "failed"
    text = web.get("/new/busy/tailor").text
    assert 'class="scene' not in text and "Made-up problem" in text and "Failed" in text


# ------------------------------------------------------------------ in a real browser

@pytest.fixture
def tab(site, tmp_path):  # noqa: F811
    t = Tab(site[0].app, tmp_path)
    try:
        yield t
    finally:
        t.close()


def motion(t, allowed):
    t.do("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "no-preference" if allowed else "reduce"}])


@needs_browser
def test_the_scene_follows_the_work_without_a_reload(site, tab):  # noqa: F811
    job, t = working(site[0].app, *STAGES), tab
    motion(t, True)
    t.go("/new/busy/tailor")
    t.js("window.same = true")
    assert t.js("document.querySelector('.scene').getAnimations({subtree: true}).length") > 5
    job.stages[0].status, job.stages[1].status = "done", "working"
    t.until("document.querySelector('.scene').classList.contains('build')")
    assert t.js("window.same") and t.js("document.querySelector('.now').innerText") == "Step 2 of 3"
    assert t.js("[...document.querySelectorAll('.stages > li')].map(x => x.className).join()") == "done,working,waiting"
    motion(t, False)
    t.until("document.getAnimations().length === 0")
    assert t.js("document.querySelector('.cv').checkVisibility()")


@needs_browser
@pytest.mark.parametrize("width", [360, 420, 700, 760, 820, 1024, 1600])
def test_the_sheets_stay_inside_their_card(site, tab, width):  # noqa: F811
    t = tab
    motion(t, False)
    t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
    working(site[0].app, "Read the posting and match your skills")
    t.go("/new/busy/tailor")
    for kind in sorted(KINDS):
        t.js(f"document.querySelector('.scene').className = 'scene {kind}'")
        out = t.js("""(() => { const c = document.querySelector(".work").getBoundingClientRect(), a = document.querySelector(".stages").getBoundingClientRect();
          return [...document.querySelectorAll(".page")].filter(x => getComputedStyle(x).opacity > 0).map(x => x.getBoundingClientRect())
            .filter(p => p.left < c.left + 6 || p.right > c.right - 6 || (a.top < p.bottom && a.bottom > p.top && p.right > a.left)).length; })()""")
        assert out == 0, kind
    assert t.js("document.documentElement.scrollWidth <= innerWidth")


@needs_browser
def test_the_steps_stay_put_while_the_page_comes_in(tab):
    motion(tab, True)
    tab.go("/new")
    assert tab.js("getComputedStyle(document.querySelector('.steps')).animationName") == "none"
    assert tab.js("getComputedStyle(document.querySelector('.title')).animationName") == "rise"


@needs_browser
@pytest.mark.parametrize("width", [360, 480, 760, 959, 960, 1280])
def test_the_header_fits_and_its_menu_opens_and_closes(tab, width):
    t = tab
    motion(t, False)
    t.do("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
    t.go("/new")
    middle = "(q => { const b = document.querySelector(q).getBoundingClientRect(); return b.top + b.height / 2; })"
    row = [t.js(f"{middle}('{q}')") for q in (".brand", ".start", ".more summary", ".links a")]
    assert max(row[:3]) - min(row[:3]) < 4, row
    assert (abs(row[3] - row[0]) < 4) == (width >= 960), row
    t.click(".more summary")
    box = t.js("(b => [b.left, innerWidth - b.right])(document.querySelector('.more > div').getBoundingClientRect())")
    assert t.js("document.querySelector('.more').open") and min(box) >= 0
    assert t.js("(b => document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2).closest('.quit') !== null)(document.querySelector('.quit button').getBoundingClientRect())")
    t.press("Escape")
    assert not t.js("document.querySelector('.more').open")
    t.click(".more summary")
    t.click("h1")
    assert not t.js("document.querySelector('.more').open")


@needs_browser
def test_a_pressed_button_says_what_it_does_until_the_page_changes(tab):
    t = tab
    t.go("/new")
    button = "document.querySelector('.posting button.primary')"
    before = t.js(button + ".innerText")
    t.js("document.querySelector('form[data-once]').addEventListener('submit', e => e.preventDefault()); 1")
    t.js(button + ".click()")
    assert t.js(button + ".getAttribute('aria-busy')") == "true"
    t.until(button + ".innerText !== " + repr(before))
    assert t.js(button + ".innerText") == "Starting" and t.js(f"getComputedStyle({button}, '::before').borderRadius") != "0px"
    t.js("dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    assert t.js(button + ".innerText") == before and not t.js(button + ".hasAttribute('aria-busy')")


@needs_browser
def test_scores_count_up_to_the_exact_number(site, tab, tmp_path):  # noqa: F811
    h, t = History(tmp_path / "h.db"), tab
    rid = h.record_run(master=MASTER, jd_raw="x" * 60, plan={"experience": [], "projects": []}, scores=scores())
    h.close()
    motion(t, False)
    t.go(f"/runs/{rid}")
    figures = "[...document.querySelectorAll('.figure:not(.word)')].map(x => x.innerText).join('|')"
    still = t.js(figures)
    motion(t, True)
    t.go(f"/runs/{rid}")
    t.until(f"{figures} === {still!r}")
    time.sleep(1)
    assert still and t.js(figures) == still


@needs_browser
def test_without_a_graphics_card_the_simpler_picture_stays(site, tab):  # noqa: F811
    """This browser draws without one: no canvas is left behind, not even an empty place for it."""
    t = tab
    motion(t, True)
    working(site[0].app, "Read the posting and match your skills")
    t.go("/new/busy/tailor")
    time.sleep(1)
    assert not t.js("document.querySelectorAll('.scene canvas, .scene.real').length") and t.js("getComputedStyle(document.querySelector('.room')).display") != "none"
    t.go("/")
    t.until("!document.querySelector('canvas')")


def test_the_paper_uses_only_named_colors_and_stops_when_it_should():
    code = (STATIC / "paper.js").read_text(encoding="utf-8")
    assert "failIfMajorPerformanceCaveat: true" in code and "document.hidden" in code and "prefers-reduced-motion" in code and "IntersectionObserver" in code
    assert not re.search(r"https?:|innerHTML|\beval\b|import\s*\(", code)
    poses = set(re.findall(r"(?m)^  (\w+): \[at\(", code))
    assert poses == KINDS
