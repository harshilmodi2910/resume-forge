"""The New application wizard after tailoring: Score, Improve, Review and Export. Made-up sample,
fake AI answers, and stand-ins for Word, so nothing is sent."""
from __future__ import annotations

import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import test_same_engine
from test_same_engine import GOLDEN, IMPROVED, PASSIVE, FakeConverter, loop_docx, loop_master, saved_run  # noqa: F401
from test_web_design import Page
from test_wizard import at_skills, boxes, hold, open_site, ticked, wait

LOOP = {"improve": {"enabled": True, "target": 100, "max_rounds": 2, "min_gain": 1}}


def small_pdf(pages=2) -> bytes:
    import pypdfium2
    pdf, out = pypdfium2.PdfDocument.new(), io.BytesIO()
    for _ in range(pages):
        pdf.new_page(612, 792)
    pdf.save(out)
    return out.getvalue()


@pytest.fixture
def loop_site(tmp_path, monkeypatch, loop_docx, loop_master):  # noqa: F811
    """(browser, fake AI) with a target the sample is below, and a PDF that can be shown."""
    out = open_site(tmp_path, monkeypatch, loop_docx, loop_master, **LOOP)
    monkeypatch.setattr(FakeConverter, "convert", lambda self, docx, pdf: Path(pdf).write_bytes(small_pdf()))
    return out


def at_score(web, jd, **fields):
    """The address of an application whose scores are shown."""
    skills = at_skills(web, jd, **fields)
    web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"})
    s = wait(web, skills)
    url = skills.removesuffix("/skills")
    assert s["state"] == "ready" and s["next"] == url + "/score", s
    return url


def improved(web, url):
    r = web.post(url + "/improve", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == url + "/improve"
    s = wait(web, url)
    assert s["state"] == "ready" and s["next"] == url + "/improve", s
    return web.get(url + "/improve").text


def golden_calls():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["loop_runs"]["ai_calls"]


def words(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.replace("</a>,", ","))).replace("&#39;", "'")


def section(html, title):
    """The words from this heading to the next one."""
    return words(re.search(rf">{title}[^<]*</h2>(.*?)(<h2|</main>)", html, re.S).group(1))


# ------------------------------------------------------------------ Score

def test_score_stops_before_improving_and_shows_everything(loop_site, sample_jd):
    web, ai = loop_site
    ai.extraction["preferred_skills"].append("SPL")         # in the posting, not in the master
    url = at_score(web, sample_jd)
    assert "bullet_improvements" not in ai.steps() and web.get("/runs/1").status_code == 404
    page = web.get(url + "/score").text
    for part in ("Truth check", "Resume quality", "Job match", "File check", "Best possible with this master"):
        assert part in page, part
    assert "Only if you know a true one, add it to your master" in section(page, "Needs a fact from you")
    assert "SPL: no evidence in your master" in section(page, "Needs a skill you do not have")
    assert section(page, "Not worth fixing").strip()
    assert "not in History" in page


def test_score_says_what_improve_will_try(loop_site, sample_jd):
    """A line Improve is about to reword is not called "not worth fixing" first."""
    web, _ = loop_site
    page = web.get(at_score(web, sample_jd) + "/score").text
    assert "passive" in section(page, "Improve will try") and "passive" not in section(page, "Not worth fixing")


# ------------------------------------------------------------------ Improve

def test_improve_shows_old_and_new_and_gives_the_same_run_as_the_command_line(loop_site, sample_jd, tmp_path):
    web, ai = loop_site
    page = improved(web, at_score(web, sample_jd))
    assert "Was" in page and "Now" in page and "Fixed" in page and "passive" in page
    text = words(page)
    assert PASSIVE in text and IMPROVED in text
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))["loop_runs"]
    now = saved_run(tmp_path)
    assert ai.steps() == want["ai_calls"]
    for part in ("plan", "scores", "diff", "files", "status", "exit_code", "approved"):
        assert now[part] == want["run"][part], part
    assert web.get("/runs/1").status_code == 200 and web.get("/runs/2").status_code == 404


def test_lines_not_kept_say_why(loop_site, sample_jd, monkeypatch):
    web, _ = loop_site
    worse = IMPROVED.replace("incident tickets", "incident tickets for 900 servers")
    monkeypatch.setattr(test_same_engine, "IMPROVED", worse)
    page = improved(web, at_score(web, sample_jd))
    lines = section(page, "Lines not kept")
    assert "900 servers" in lines and "truth check failed" in lines
    assert "Layer A" not in words(page) and "Layer B" not in words(page)        # the names on the Score page


@pytest.mark.parametrize("settings,problems,why", [
    ({}, [], "already"), ({"improve": {"enabled": False}}, [], "Switched off in Settings"), (LOOP, ["Page 2 is empty."], "truth check")])
def test_improve_says_why_it_was_skipped_and_still_saves(settings, problems, why, tmp_path, monkeypatch, loop_docx,  # noqa: F811
                                                         loop_master, sample_jd):  # noqa: F811
    from resume_forge import verify
    web, ai = open_site(tmp_path, monkeypatch, loop_docx, loop_master, **settings)
    monkeypatch.setattr(verify, "verify_document", lambda *a, **kw: (list(problems), []))
    url = at_score(web, sample_jd)
    assert ("Page 2 is empty" in web.get(url + "/score").text) == bool(problems)
    page = improved(web, url)
    assert "Skipped" in page and why in page and "bullet_improvements" not in ai.steps()
    assert web.get("/runs/1").status_code == 200


def test_pressed_twice_improve_runs_and_saves_once(loop_site, sample_jd):
    web, ai = loop_site
    url = at_score(web, sample_jd)
    go = hold(ai)
    web.post(url + "/improve", follow_redirects=False)
    assert go.asked.wait(20)
    for _ in range(2):
        assert web.post(url + "/improve", follow_redirects=False).headers["location"] == url + "/improve"
    assert "Working" in web.get(url + "/improve").text
    go.set()
    wait(web, url)
    web.post(url + "/improve")
    assert wait(web, url)["state"] == "ready"
    assert ai.steps() == golden_calls() and web.get("/runs/2").status_code == 404


def test_a_word_problem_while_improving_can_be_retried(loop_site, sample_jd, monkeypatch, tmp_path):
    """A retry starts from the files that were scored, not from half finished ones."""
    from resume_forge import fit, pipeline
    from resume_forge.word import WordTimeout
    web, _ = loop_site
    url, works = at_score(web, sample_jd), fit.make_converter
    files = {p: p.read_bytes() for p in (tmp_path / "output").glob("*.*") if p.suffix in (".docx", ".pdf")}
    assert len(files) == 2

    class Stuck(FakeConverter):
        def convert(self, docx, pdf):
            Path(pdf).write_bytes(b"half finished")
            raise WordTimeout("Microsoft Word did not finish within 1 seconds.")
    monkeypatch.setattr(fit, "make_converter", lambda *a, **kw: Stuck())
    web.post(url + "/improve")
    assert wait(web, url)["state"] == "failed"
    page = web.get(url + "/improve").text
    assert "did not finish within" in page and url + "/score" in page and web.get("/runs/1").status_code == 404
    assert web.get(url + "/score").status_code == 200
    monkeypatch.setattr(fit, "make_converter", works)
    found, loop = {}, pipeline.run_improve

    def look(*a, **kw):
        found.update({p: p.read_bytes() for p in files})
        return loop(*a, **kw)
    monkeypatch.setattr(pipeline, "run_improve", look)
    web.post(url + "/retry")
    assert wait(web, url)["next"] == url + "/improve"
    assert found == files and web.get("/runs/1").status_code == 200


def test_a_run_that_could_not_be_saved_is_saved_on_retry(loop_site, sample_jd, monkeypatch):
    from resume_forge import history
    web, ai = loop_site
    url, works = at_score(web, sample_jd), history.record_run_safe
    monkeypatch.setattr(history, "record_run_safe", lambda *a, **kw: None)
    web.post(url + "/improve")
    assert wait(web, url)["state"] == "failed" and "could not be saved" in web.get(url + "/improve").text
    monkeypatch.setattr(history, "record_run_safe", works)
    web.post(url + "/retry")
    assert wait(web, url)["state"] == "ready" and ai.steps() == golden_calls()
    assert "Was" in web.get(url + "/improve").text and web.get("/runs/1").status_code == 200


# ------------------------------------------------------------------ order

def test_later_steps_cannot_be_skipped(loop_site, sample_jd):
    web, _ = loop_site
    skills = at_skills(web, sample_jd)
    url = skills.removesuffix("/skills")
    for later in ("score", "improve", "review", "export"):
        assert web.get(f"{url}/{later}", follow_redirects=False).headers["location"] == skills, later
    assert web.post(url + "/improve", follow_redirects=False).headers["location"] == skills
    web.post(skills, data={"skill": ticked(web.get(skills).text), "action": "continue"})
    wait(web, url)
    for later in ("improve", "review", "export"):
        assert web.get(f"{url}/{later}", follow_redirects=False).headers["location"] == url + "/score", later
    improved(web, url)
    for done in ("skills", "score", "improve", "review", "export"):
        assert web.get(f"{url}/{done}", follow_redirects=False).status_code == 200, done


def test_ticks_changed_after_tailoring_do_not_change_what_is_saved(loop_site, sample_jd, tmp_path):
    web, _ = loop_site
    url = at_score(web, sample_jd)
    web.post(url + "/skills/count", data={"skill": []})             # looked at Skills again, then went on
    improved(web, url)
    run = saved_run(tmp_path)
    assert {r["item"] for r in run["review"]["rows"] if r["include"]} == {i for v in run["approved"].values() for i in v}


def test_other_skills_make_a_second_run(loop_site, sample_jd, tmp_path):
    web, _ = loop_site
    url = at_score(web, sample_jd)
    improved(web, url)
    web.post(url + "/skills", data={"skill": [], "action": "continue"})
    assert wait(web, url)["next"] == url + "/score"
    assert web.get(url + "/review", follow_redirects=False).headers["location"] == url + "/score"
    improved(web, url)
    locked = [n for n, (_, x) in boxes(web.get(url + "/skills").text).items() if x]
    assert len([i for v in saved_run(tmp_path)["approved"].values() for i in v]) == len(locked)
    assert web.get("/runs/2").status_code == 200


# ------------------------------------------------------------------ Review

def test_review_shows_the_pages_and_the_changes(loop_site, sample_jd):
    web, _ = loop_site
    url = at_score(web, sample_jd)
    improved(web, url)
    page = web.get(url + "/review").text
    images = re.findall(r"<img[^>]*>", page)
    assert [re.search(r'src="([^"]+)"', i).group(1) for i in images] == ["/runs/1/pages/1", "/runs/1/pages/2"]
    assert all(re.search(r'width="\d+" height="\d+"', i) for i in images)           # room is kept: nothing jumps
    assert 'alt="Page 1 of 2' in images[0]
    assert "<ins>" in page and "<del>" in page and "passive" in page                  # what the improved line fixed
    assert re.search(r'<input[^>]*type="checkbox"[^>]*id="only-changed"', page)
    first, second = (web.get(f"/runs/1/pages/{n}") for n in (1, 2))
    assert first.headers["content-type"] == "image/png" and first.content.startswith(b"\x89PNG") and second.status_code == 200
    assert first.headers["cache-control"] == "no-store"


def test_pages_can_be_asked_for_at_the_same_time(loop_site, sample_jd):
    web, _ = loop_site
    improved(web, at_score(web, sample_jd))
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda n: web.get(f"/runs/1/pages/{n % 2 + 1}").status_code, range(24)))
    assert got == [200] * 24
    for missing in ("/runs/1/pages/0", "/runs/1/pages/3", "/runs/9/pages/1"):
        assert web.get(missing).status_code == 404, missing


def test_a_pdf_that_cannot_be_shown_is_explained(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)          # the stand-in is not a real PDF
    url = at_score(web, sample_jd)
    improved(web, url)
    page = web.get(url + "/review")
    assert page.status_code == 200 and "could not be shown" in page.text and "<img" not in page.text
    assert web.get("/runs/1/pages/1").status_code == 404


# ------------------------------------------------------------------ Export

def test_export_downloads_the_report_and_marks_as_applied(loop_site, sample_jd):
    web, _ = loop_site
    url = at_score(web, sample_jd)
    improved(web, url)
    page = web.get(url + "/export").text
    for kind in ("docx", "pdf"):
        assert f'href="/runs/1/files/{kind}"' in page and web.get(f"/runs/1/files/{kind}").status_code == 200
    assert "## Improvement loop" in page and 'href="/runs/1"' in page and "Mark as applied" in page
    r = web.post("/runs/1/status", data={"status": "applied", "date": "2026-12-24", "note": "Site", "next": url + "/export"},
                 follow_redirects=False)
    assert r.headers["location"] == url + "/export"
    page = web.get(url + "/export").text
    assert "Applied" in page and "2026-12-24" in page and "Mark as applied" not in page
    away = web.post("/runs/1/status", data={"status": "applied", "next": "//evil.example"}, follow_redirects=False)
    assert away.headers["location"] == "/"


def test_an_unverified_resume_is_not_offered_as_ready(tmp_path, monkeypatch, loop_docx, loop_master, sample_jd):  # noqa: F811
    from resume_forge import verify
    web, _ = open_site(tmp_path, monkeypatch, loop_docx, loop_master)
    monkeypatch.setattr(verify, "verify_document", lambda *a, **kw: (["Page 2 is empty."], []))
    url = at_score(web, sample_jd)
    improved(web, url)
    for step in ("review", "export"):
        page = web.get(f"{url}/{step}").text
        assert "Do not send" in page and "Page 2 is empty" in page, step
    assert "Mark as applied" not in page and "UNVERIFIED" in page
    assert "Download .docx (unverified)" in page and "Download .pdf (unverified)" in page


# ------------------------------------------------------------------ pages

def test_the_new_pages_are_labeled_and_escaped(loop_site, sample_jd):
    web, _ = loop_site
    url = at_score(web, sample_jd, company="<script>alert(1)</script>")
    names = ["Job posting", "Skills", "Tailor", "Score", "Improve", "Review", "Cover letter", "Export"]
    improved(web, url)
    for n, step in ((4, "score"), (5, "improve"), (6, "review"), (7, "messages"), (8, "export")):
        text = web.get(f"{url}/{step}").text
        page = Page(text)
        assert page.h1 == 1 and not page.unlabeled and not page.styles and not page.bare_icons, step
        assert "<script>alert" not in text and text.count('aria-current="step"') == 1
        assert f"Step {n} of 8: {names[n - 1]}" in words(text)
        assert re.search(r'<a href="/new"[^>]*aria-current="page"', text)


def test_unfinished_work_can_be_found_again_at_score(loop_site, sample_jd):
    web, _ = loop_site
    url = at_score(web, sample_jd)
    assert url + "/score" in web.get("/new").text
    improved(web, url)
    assert url not in web.get("/new").text
    again = web.get(url + "/score").text
    assert "scores before Improve" in again and "Improve tried" in again and "not in History" not in again
