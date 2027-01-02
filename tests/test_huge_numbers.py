"""A number in an address that is too large for the history file is an entry that isn't there: "Not found", never an error page."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from resume_forge.web.app import create_app

BASE = "http://127.0.0.1:8000"
HUGE = [str(2 ** 63), "-" + "9" * 25, "9" * 5000, "9" * 25 + ".0", "9_" * 20 + "9"]


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return TestClient(create_app({"history_file": "h.db"}), base_url=BASE, headers={"origin": BASE}, follow_redirects=False)


def routes(app):
    """(method, path, names in its query) of every address, also of those added by other modules."""
    todo, out = list(app.routes), []
    while todo:
        r = todo.pop()
        todo += getattr(getattr(r, "original_router", None), "routes", [])
        for method in (getattr(r, "methods", None) or set()) & {"GET", "POST"}:
            out.append((method, r.path, [p.alias for p in r.dependant.query_params] if hasattr(r, "dependant") else []))
    return out


@pytest.mark.parametrize("number", HUGE, ids=["one too many", "negative", "5000 digits", "decimal", "underscores"])
def test_every_page_says_not_found(web, number):
    with_number = [(m, p) for m, p, _ in routes(web.app) if "{" in p and not p.startswith("/static")]
    assert len(with_number) > 60 and ("GET", "/runs/{rid}") in with_number and ("POST", "/tracker/{aid}") in with_number
    wrong = []
    for method, path in with_number:
        r = web.request(method, re.sub(r"\{\w+(:\w+)?\}", number, path))
        if r.status_code != 404 or "Not found" not in r.text:
            wrong.append((method, path, r.status_code))
    assert not wrong


@pytest.mark.parametrize("path", ["/runs/{}", "/runs/1/messages/{}", "/letters/{}/messages", "/paste/files/{}", "/paste/{}"])
def test_the_largest_number_that_fits_is_looked_up(web, path):
    assert web.get(path.format(2 ** 63 - 1)).status_code == 404


def test_a_huge_number_after_the_question_mark_is_no_error_either(web):
    asked = [(p, q) for m, p, names in routes(web.app) if m == "GET" and "{" not in p for q in names]
    assert ("/master/compare", "a") in asked and ("/convert", "run") in asked
    wrong = [(p, q, r.status_code) for p, q in asked for n in HUGE[:3] if (r := web.get(p, params={q: n})).status_code >= 500]
    assert not wrong
