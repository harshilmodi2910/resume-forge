"""The look of the UI: themes, contrast, motion, fonts, labels and the page frame. Made-up data."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from test_web import add, client, db_path  # noqa: F401 (fixtures)

STATIC = Path(__file__).resolve().parents[1] / "resume_forge" / "web" / "static"
TEXT = ("ink", "muted", "accent", "pass", "warn", "fail")
# The palette of the "Editorial" design: (light, dark).
CHOSEN = {
    "bg": ("#F5F6F5", "#0E1110"), "surface": ("#FFFFFF", "#181C1A"), "surface-sunken": ("#EDEFED", "#212623"),
    "border": ("#CDD2CE", "#38403B"), "ink": ("#121412", "#ECEFEC"),
    "muted": ("#525955", "#A4ACA7"), "accent": ("#0D4A38", "#8FD3B6"), "proof": ("#0D6B4F", "#6FC7A3"),
    "accent-ink": ("#F7FAF8", "#0C1A14"), "solid": ("#0D3B2E", "#CFE9DD"), "solid-ink": ("#F7FAF8", "#0C1A14")}
COLOR = r"#[0-9A-Fa-f]{6}|rgba\([^)]*\)"


def css() -> str:
    return re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)


def colors() -> dict[str, tuple[str, str]]:
    """{name: (light, dark)} from the light-dark() pairs, the only place colors are written."""
    return {n: (a, b) for n, a, b in
            re.findall(rf"--([\w-]+):\s*light-dark\(({COLOR}),\s*({COLOR})\)", css())}


def contrast(a: str, b: str) -> float:
    def lum(h):
        v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        v = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# ------------------------------------------------------------------ color and type

@pytest.mark.parametrize("theme", [0, 1], ids=["light", "dark"])
def test_text_and_outlines_are_readable(theme):
    c = {k: v[theme] for k, v in colors().items()}
    for ground in ("bg", "surface", "surface-sunken"):
        for text in TEXT:
            assert contrast(c[text], c[ground]) >= 4.5, (text, ground)
    assert min(contrast(c["field"], c[g]) for g in ("bg", "surface")) >= 3     # the edge of a box to type in
    assert contrast(c["ink"], c["added"]) >= 7 and contrast(c["ink"], c["removed"]) >= 7
    assert contrast(c["accent-ink"], c["accent"]) >= 4.5         # the number of the current step
    assert min(contrast(c["solid-ink"], c[k]) for k in ("solid", "solid-hover")) >= 7        # words on a filled button


def test_the_chosen_palette_is_used_exactly():
    assert {k: colors().get(k) for k in CHOSEN} == CHOSEN


def test_blocks_and_marks_can_be_told_apart():
    for theme in (0, 1):
        c = {k: v[theme] for k, v in colors().items()}
        assert contrast(c["proof"], c["surface"]) >= 3 and contrast(c["field"], c["surface"]) >= 3      # a proven block, and the edge of a missing one
    assert colors()["marker"][0] == colors()["marker"][1] and contrast(colors()["marker"][0], "#FFFFFF") >= 4.5      # the line under a proven word, on paper
    used = [s for s, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css()) if "var(--proof)" in body]
    assert len(used) == 3 and all(".blocks" in s or ".bar" in s for s in used), used


def test_cards_stand_out_from_the_page():
    for theme in (0, 1):
        assert contrast(colors()["surface"][theme], colors()["bg"][theme]) >= 1.08
        assert contrast(colors()["border"][theme], colors()["bg"][theme]) >= 1.3      # and an edge around each


def test_sections_are_lines_and_controls_are_crisp():
    rules: dict[str, str] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css()):
        for s in sel.split(","):
            rules[s.strip()] = rules.get(s.strip(), "") + body
    assert re.search(r"--radius-card:\s*2px", css()) and re.search(r"--radius-pill:\s*999px", css())
    for sel in (".sheet", ".runs", ".scores > div"):
        assert "border-top: 1px solid var(--ink)" in rules[sel] and "background" not in rules[sel], sel      # a line, not a card
    assert "border-radius: var(--radius-card)" in rules[".command"]
    for sel in ("button", "input"):
        assert "border-radius: var(--radius-control)" in rules[sel], sel
    assert "border-radius: var(--radius-pill)" in rules[".themes"] and "border-radius" not in rules[".copy"]
    assert "border" not in rules.get(".sheet > h2", "") and "var(--border)" in rules[".top"]


def test_accent_marks_the_active_page_the_focus_and_links():
    assert re.search(r":focus-visible \{ outline: 2px solid var\(--accent\)", css())
    assert re.search(r"\.top nav a\[aria-current\][^{]*\{[^}]*var\(--accent\)", css())
    assert re.search(r"(?m)^a \{ color: var\(--accent\)", css())


def test_the_page_is_never_pure_white_and_the_theme_fades_in_a_fifth_of_a_second():
    assert "#FFFFFF" not in colors()["bg"] and not re.search(r"(?<!initial-value: )\bwhite\b(?!-)", css())
    fade = re.search(r":root \{ transition: ([^}]*);", css()).group(1)
    assert {f"--{k} .2s ease" for k in CHOSEN} <= {x.strip() for x in fade.split(",")}


def test_every_color_is_one_of_the_named_ones():
    rest = re.sub(rf"--[\w-]+:\s*light-dark\((?:{COLOR}),\s*(?:{COLOR})\)", "", css())
    assert not re.findall(r"#[0-9A-Fa-f]{3,8}\b|\brgba?\(|\bhsla?\(", rest)


def test_fonts_are_local_and_come_with_their_license():
    urls = re.findall(r"url\(([^)]+)\)", css())
    assert len(urls) == 3 and all(u.strip("\"'").startswith("fonts/") for u in urls)
    for u in urls:
        font = STATIC / u.strip("\"'")
        assert font.is_file() and "SIL OPEN FONT LICENSE" in (font.parent / "OFL.txt").read_text(
            encoding="utf-8").upper()
    assert "http" not in css() and "@import" not in css()


def test_motion_only_when_the_system_allows_it():
    text = css()
    start = text.index("@media (prefers-reduced-motion: no-preference)")
    depth, end = 0, start
    for end in range(text.index("{", start), len(text)):
        depth += {"{": 1, "}": -1}.get(text[end], 0)
        if depth == 0:
            break
    outside = text[:start] + text[end + 1:]
    assert not re.search(r"\b(transition|animation)[\w-]*\s*:|@keyframes|@view-transition", outside)
    assert "@view-transition" in text[start:end]


# ------------------------------------------------------------------ theme switch

def test_theme_follows_windows_until_one_is_picked(client):  # noqa: F811
    page = client.get("/").text
    assert 'data-theme="system"' in page and '<meta name="color-scheme" content="light dark">' in page
    assert re.search(r'value="system"[^>]*aria-pressed="true"', page) and page.count('aria-pressed="true"') == 1
    assert re.findall(r'<button name="theme" value="(\w+)"', page) == ["system", "light", "dark"]
    r = client.post("/theme", data={"theme": "light", "next": "/?company=x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?company=x"
    cookie = r.headers["set-cookie"].lower()
    assert "max-age=31536000" in cookie and "samesite=strict" in cookie
    page = client.get("/").text
    assert 'data-theme="light"' in page and re.search(r'value="light"[^>]*aria-pressed="true"', page)
    client.post("/theme", data={"theme": "dark"})
    page = client.get("/").text
    assert 'data-theme="dark"' in page and '<meta name="color-scheme" content="dark">' in page
    client.post("/theme", data={"theme": "system"})
    assert 'data-theme="system"' in client.get("/").text


def test_an_unknown_theme_is_ignored(client):  # noqa: F811
    client.post("/theme", data={"theme": '"><script>'})
    for old in ("neon", "system"):                  # "system" was a choice once
        client.cookies.set("theme", old)
        page = client.get("/").text
        assert 'data-theme="system"' in page and re.search(r'value="system"[^>]*aria-pressed="true"', page)


@pytest.mark.parametrize("next_", ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:x", ""])
def test_the_theme_switch_only_returns_to_this_site(client, next_):  # noqa: F811
    r = client.post("/theme", data={"theme": "light", "next": next_}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_theme_switch_works_from_a_page_with_a_form_error(client, db_path, tmp_path):  # noqa: F811
    rid = add(db_path, tmp_path)
    page = client.post(f"/runs/{rid}/status", data={"status": "hired"}).text
    back = re.search(r'name="next" value="([^"]+)"', page).group(1)
    assert client.get(back).status_code == 200


# ------------------------------------------------------------------ pages

class Page(HTMLParser):
    VOID = {"meta", "link", "input", "br", "hr", "img"}

    def __init__(self, text):
        super().__init__()
        self.stack, self.unlabeled, self.h1, self.styles, self.bare_icons = [], [], 0, 0, 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.h1 += tag == "h1"
        self.styles += "style" in a or tag == "style" or (tag == "script" and not a.get("src", "").startswith("/static/"))
        if tag == "svg" and a.get("aria-hidden") != "true":
            self.bare_icons += 1
        if tag in ("input", "select", "textarea") and a.get("type") != "hidden" \
                and "label" not in self.stack and "aria-label" not in a:
            self.unlabeled.append(a.get("name"))
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack.pop() != tag:
                pass


def test_pages_are_labeled_and_have_one_title(client, db_path, tmp_path):  # noqa: F811
    empty = client.get("/").text
    rid = add(db_path, tmp_path)
    for text in (empty, client.get("/").text, client.get(f"/runs/{rid}").text, client.get("/runs/99").text):
        page = Page(text)
        assert page.h1 == 1 and not page.unlabeled and not page.styles and not page.bare_icons
        assert '<html lang="en"' in text and 'href="#main"' in text and "width=device-width" in text


def test_history_is_the_start_page_and_marked_in_the_menu(client):  # noqa: F811
    page = client.get("/").text
    assert "<h1>History</h1>" in page and re.search(r'<a href="/"[^>]*aria-current="page"[^>]*>', page)


def test_history_rows_keep_their_meaning_when_stacked(client, db_path, tmp_path):  # noqa: F811
    """On a narrow window each cell shows its own label, and screen readers still see a table."""
    add(db_path, tmp_path)
    page = client.get("/").text
    for label in ("Quality", "Job match", "File check", "Date", "Files"):
        assert f'data-label="{label}"' in page
    for role in ("table", "row", "columnheader", "cell"):
        assert f'role="{role}"' in page


def test_run_page_shows_what_happened_to_each_bullet(client, db_path, tmp_path):  # noqa: F811
    from resume_forge.history import History
    from test_history import MASTER, scores
    h = History(db_path)
    def b(i, action, text, master):
        return {"id": f"exp1_b{i}", "action": action, "text": text, "master": master}
    plan = {"experience": [{"id": "exp1", "title": "Network Analyst", "bullets": [
        b(1, "keep", "Same <b>text</b> here.", "Same <b>text</b> here."),
        b(2, "light_edit", "Checked logs daily.", "Checked logs weekly."),
        b(3, "improved", "Wrote notes.", "Notes were written."),
        b(4, "fallback", "Fixed switches.", "Fixed switches.")]}],
        "projects": [{"name": "Hidden Lab", "selected": False, "bullets": [b(9, "keep", "Unseen.", "Unseen.")]}]}
    rid = h.record_run(master=MASTER, jd_raw="x" * 60, plan=plan, scores=scores())
    h.close()
    page = client.get(f"/runs/{rid}").text
    for word in ("Kept", "Edited", "Improved", "Master text"):
        assert f">{word}<" in page
    assert "<del>weekly.</del>" in page and "<ins>daily.</ins>" in page
    assert "Same &lt;b&gt;text" in page and "Hidden Lab" not in page


def test_styles_and_fonts_load_once_and_pages_are_never_stored(client):  # noqa: F811
    page = client.get("/").text
    sheet = re.search(r'href="(/static/style\.css\?v=[0-9a-f]+)"', page).group(1)
    assert "immutable" in client.get(sheet).headers["cache-control"]
    assert client.get("/").headers["cache-control"] == "no-store"
    assert "font-src 'self'" in client.get("/").headers["content-security-policy"]
    for font in re.findall(r'<link rel="preload" href="([^"]+)"', page):
        assert client.get(font).status_code == 200


def test_scripts_come_only_from_this_site(client):  # noqa: F811
    policy = client.get("/").headers["content-security-policy"]
    assert "script-src 'self'" in policy and "connect-src 'self'" in policy and "unsafe" not in policy
    src = re.search(r'<script src="(/static/ui\.js\?v=[0-9a-f]+)" defer></script>', client.get("/").text).group(1)
    code = client.get(src).text
    assert "http:" not in code and "https:" not in code and "innerHTML" not in code


def test_the_key_step_has_a_command_to_copy(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from resume_forge.web.app import create_app
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RF_NO_SUCH_KEY", raising=False)
    provider = {"base_url": "https://api.example.com/v1", "model": "example/model", "api_key_env": "RF_NO_SUCH_KEY"}
    page = TestClient(create_app({"history_file": "h.db", "providers": {"example": provider}}), base_url="http://127.0.0.1:8000", headers={"origin": "http://127.0.0.1:8000"}).get("/settings").text
    assert re.search(r'<code[^>]*tabindex="0"[^>]*>setx RF_NO_SUCH_KEY', page)
    assert re.search(r'<button[^>]*class="copy"[^>]*hidden', page)      # shown by the script that makes it work
    assert 'role="status"' in page


def test_the_page_has_no_decoration_and_the_serif_is_for_the_logo_only(client):  # noqa: F811
    assert ".ticks::before" not in css() and "--glow" not in css()
    assert re.findall(r"([^{}\n]+) \{[^{}]*var\(--logo\)", css()) == [".brand"]
    assert 'class="scene' not in client.get("/new").text


def test_the_header_has_one_filled_button_and_a_small_menu(client):  # noqa: F811
    top = re.search(r"<header.*?</header>", client.get("/").text, re.S).group()
    links = re.search(r'<div class="links">.*?</div>', top, re.S).group()
    assert "<svg" not in links and links.count("<a ") == 8
    assert re.findall(r'<a href="([^"]+)" class="button primary start"', top) == ["/new"] and top.count("primary") == 1
    menu = re.search(r'<details class="more">.*?</details>', top, re.S).group()
    assert "Theme and Quit" in menu and 'action="/theme"' in menu and 'action="/quit"' in menu
