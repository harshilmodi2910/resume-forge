"""One design on every page: colors, links, pills and the paper on its desk. Made-up data."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.templating import Jinja2Templates

from resume_forge.web import app as web
from test_web import add, client, db_path  # noqa: F401 (fixtures)
from test_web_design import colors, contrast, css

TEMPLATES = Path(web.__file__).parent / "templates"
PAGES = {p.name: p.read_text(encoding="utf-8") for p in TEMPLATES.glob("*.html")}
THEMES = pytest.mark.parametrize("theme", [0, 1], ids=["light", "dark"])
ASKED = {"bg": ("#F5F6F5", "#0E1110"), "surface": ("#FFFFFF", "#181C1A"), "surface-sunken": ("#EDEFED", "#212623"), "border": ("#CDD2CE", "#38403B"),
         "ink": ("#121412", "#ECEFEC"), "muted": ("#525955", "#A4ACA7"), "field": ("#727A75", "#7D8781"), "desk": ("#E3E6E3", "#090B0A"),
         "file": ("#525955", "#A4ACA7"), "file-hover": ("#121412", "#ECEFEC"), "amber": ("#B45309", "#F5B942"),
         "amber-tint": ("rgba(217, 119, 6, 0.10)", "rgba(245, 158, 11, 0.12)"), "amber-edge": ("rgba(217, 119, 6, 0.30)", "rgba(245, 158, 11, 0.28)")}


def rules() -> dict[str, str]:
    out: dict[str, str] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css()):
        for s in re.split(r",(?![^(]*\))", sel):
            out[s.strip()] = out.get(s.strip(), "") + body
    return out


def over(tint: str, ground: str) -> str:
    r, g, b, a = (float(x) for x in re.findall(r"[\d.]+", tint))
    return "#" + "".join(f"{round(c * a + int(ground[i:i + 2], 16) * (1 - a)):02X}" for c, i in zip((r, g, b), (1, 3, 5)))


def test_the_colors_asked_for_are_used_exactly():
    assert {k: colors().get(k) for k in ASKED} == ASKED


@THEMES
def test_links_and_pills_are_readable(theme):
    c = {k: v[theme] for k, v in colors().items()}
    for ground in ("bg", "surface", "surface-sunken", "desk"):
        assert all(contrast(c[x], c[ground]) >= 4.5 for x in ("ink", "muted", "file", "file-hover")), ground
    for word in ("amber", "red"):
        assert contrast(c[word], over(c[f"{word}-tint"], c["surface"])) >= 4.5, word
    assert "linear-gradient(var(--amber-tint), var(--amber-tint)) var(--surface)" in rules()["span.pill.warn"]     # so it is never weaker on another ground
    assert c["amber"] != c["red"] and c["amber-tint"] != c["red-tint"]


def test_the_dimmest_gray_is_for_edges_and_never_for_words():
    """#6E7681 on a dark card is 3.8 to 1: enough for the edge of a box, too little for text."""
    assert not re.search(r"(?<![\w-])color: var\(--field\)", css())


def test_names_are_bold_links_without_a_line_until_hover():
    r = rules()
    assert "var(--ink)" in r["a.name"] and "text-decoration: none" in r["a.name"] and "font-weight: 600" in r["a.name"]
    assert "var(--file)" in r["a.file-link"] and "var(--mono)" in r["a.file-link"] and "text-decoration: none" in r["a.file-link"]
    assert "underline" in r["a.name:hover"] and "underline" in r["a.file-link:hover"] and "var(--file-hover)" in r["a.file-link:hover"]
    assert not re.search(r"outline:\s*(none|0)", r["a.name"] + r["a.file-link"])


@pytest.mark.parametrize("page", ["history.html", "letter_list.html", "message_list.html", "chat_list.html", "versus.html"])
def test_every_list_uses_the_same_links(page):
    links = [a for a in re.findall(r"<a [^>]*>", PAGES[page]) if "button" not in a and 'class="clear"' not in a and 'class="back"' not in a]
    assert links and all('class="name"' in a or 'class="file-link"' in a for a in links), links


def test_there_is_one_kind_of_table():
    assert {c for p in PAGES.values() for c in re.findall(r'<table class="([^"]+)"', p)} == {"table runs", "table versus"}
    assert not [n for n, p in PAGES.items() if re.search(r"<table(?! class=)", p)]


def render(what: str) -> str:
    env = Jinja2Templates(directory=str(TEMPLATES)).env
    return " ".join(env.from_string('{% from "icons.html" import standing %}' + what).render().split())


def test_added_skills_are_one_pill_that_opens():
    one, two = (render("{{ standing(true, %r) }}" % x) for x in (["Kubernetes"], ["Kubernetes", "<b>Zabbix"]))
    assert '<details class="pill warn"><summary>' in one and "1 skill added without proof</summary>" in one
    assert "2 skills added without proof</summary><ul>" in two and "<li>Kubernetes</li>" in two and "&lt;b&gt;Zabbix" in two
    assert " open" not in two and "Verified" in one


def test_lines_to_check_are_a_red_pill():
    said = render("{{ standing(false, ['Kubernetes'], 3) }}")
    assert 'class="pill fail"' in said and "Unverified, 3 lines to check" in said and 'class="pill warn"' in said
    assert "Unverified, 1 line to check" in render("{{ standing(false, [], 1) }}") and "Unverified</" in render("{{ standing(false) }}")
    assert "pill" not in render("{{ standing(true) }}").replace('class="pills"', "")


def test_every_page_says_it_with_the_same_pill():
    assert not [n for n, p in PAGES.items() if "added_line(" in p or "run_status(r" in p or 'run_status("' in p]
    assert {n for n, p in PAGES.items() if "standing(" in p} == {"icons.html", "history.html", "run.html", "review.html", "export.html", "files_done.html"}


PREVIEWS = ("review.html", "files_done.html", "converted.html", "master_preview.html")


@pytest.mark.parametrize("page", PREVIEWS)
def test_a_preview_is_paper_on_a_desk(page):
    assert 'class="pdf"' in PAGES[page] and 'class="sheet"' not in PAGES[page].split('class="pdf"')[1].split("</section>")[0]
    if page != "master_preview.html":
        assert PAGES[page].index('class="beside"') < PAGES[page].index('class="pdf"') and 'class="wide"' in PAGES[page]


def test_the_paper_is_white_with_a_soft_shadow_beside_the_editor():
    r = rules()
    assert "var(--desk)" in r[".pdf"] and "var(--sheet)" in r[".pdf img"] and "box-shadow" in r[".pdf img"] and colors()["sheet"] == ("#FFFFFF", "#FFFFFF")
    assert not re.search(r"\.pdf \{[^}]*(?<![\w-])order:", css())            # the editor comes first: left, and above when narrow
    assert not [n for n, p in PAGES.items() if "pages/" in p and "<img" in p and n not in (*PREVIEWS, "icons.html")]     # icons.html: the sheet on History and on a run


def test_every_style_is_used():
    text = "".join(PAGES.values()) + "".join(p.read_text(encoding="utf-8") for p in (*Path(web.__file__).parent.glob("static/*.js"), *Path(web.__file__).parent.glob("*.py")))
    names = set(re.findall(r"\.([a-z][\w-]*)", " ".join(rules())))
    assert not [n for n in names if not re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text)]


def test_unverified_and_no_master_look_the_same_everywhere():
    for n, p in PAGES.items():
        assert not re.search(r'verdict\("(?:fail", "Unverified"|warn", "[^"]*without proof")', p), n
        for card in re.findall(r'<section class="([^>]*)"><h2>[^<]*No master yet', p):
            assert "empty" in card, (n, card)


def test_an_error_is_a_card_like_every_other_message():
    assert '<section class="sheet empty">' in PAGES["error.html"]
