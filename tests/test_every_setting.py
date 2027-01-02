"""Every setting has a page: a box that changes it, or a line under "Rarely changed settings". A new setting or AI step
without one fails here. And a saved change is used at once, without starting the site again. No provider is called."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml
from test_message_pages import site, write  # noqa: F401
from test_messages import cfg  # noqa: F401
from test_settings_forms import order as only
from test_settings_forms import EXAMPLE, fields, send, web, words  # noqa: F401

from resume_forge import llm, providers
from resume_forge.cli import DEFAULTS, load_config
from resume_forge.settings import FORMS, RARE, STEPS


def leaves(at, path=()):
    if isinstance(at, dict) and at:
        for k, v in at.items():
            yield from leaves(v, (*path, str(k)))
    else:
        yield path


def test_every_setting_has_a_page(web):  # noqa: F811
    boxes = set()
    for form in FORMS:
        boxes |= set(re.findall(r'name="([^"]+)"', web.get(f"/settings/{form}").text))
    example = yaml.safe_load(EXAMPLE)
    settings = {*leaves(example), *leaves(DEFAULTS)}
    missing = []
    for path in sorted(settings):
        name = ".".join(path)
        inner = path[1:] if path[0] == "llm" else path
        if path[:2] == ("llm", "roles"):
            found = f"role.{path[2]}.0" in boxes
        elif path[:2] == ("llm", "providers"):
            found = f"llm.{'.'.join(path[1:])}" in boxes or f"provider.{'.'.join(path[2:])}" in boxes
        else:
            found = inner[0] in RARE or any(b == name or name.startswith(b + ".") or b.startswith(name + ".") for b in boxes)
        if not found:
            missing.append(name)
    assert missing == []


@pytest.mark.parametrize("step", llm.ROLES)
def test_every_ai_step_has_its_provider_fallbacks_and_time_limit(web, step):  # noqa: F811
    page = web.get("/settings/providers").text
    row = re.search(rf"<legend>{re.escape(STEPS[step])}</legend>.*?</fieldset>", page, re.S).group(0)
    names = re.findall(r'<select name="([^"]+)"', row)
    assert names[:4] == [f"role.{step}.{i}" for i in range(4)] and f'name="llm.step_timeout_seconds.{step}"' in row
    assert "First" in row and "Fallback 1" in row and "Fallback 3" in row
    order = ["groq", "nemotron", "gemini"]
    send(web, "providers", **only(step, *order))
    assert load_config("config.yaml")["roles"][step] == order
    now = fields(web.get("/settings/providers").text)
    assert [now[f"role.{step}.{i}"] for i in range(3)] == order


def test_the_settings_page_says_where_the_model_for_messages_is(web):  # noqa: F811
    assert "letters and messages" in words(web.get("/settings").text)


# ------------------------------------------------------------------ used without starting the site again

def test_the_next_message_uses_the_saved_providers_in_order(site, tmp_path, monkeypatch):  # noqa: F811
    web, *_ = site
    asked, no_key, make = [], set(), llm.make_client

    def client(p):
        asked.append((p["name"], p["model"], p["timeout_seconds"]))
        return make(p)
    monkeypatch.setattr(llm, "make_client", client)
    monkeypatch.setattr(llm, "key_present", lambda p: p["name"] not in no_key)
    own = {"history_file": str(tmp_path / "h.db"), "output_dir": str(tmp_path / "out"), "cache": False}
    text = re.sub(r"(?m)^(history_file|output_dir|cache):.*\n", "", EXAMPLE)
    Path("config.yaml").write_text(text + "\n" + yaml.safe_dump(own), encoding="utf-8")
    page = send(web, "providers", **{**only("messages", "groq", "nemotron"), "llm.step_timeout_seconds.messages": "77",
                                     "provider.groq.model": "example/writer"})
    assert "Saved" in page.text
    write(web)
    assert {a[0] for a in asked} == {"groq"} and asked[0] == ("groq", "example/writer", 77)
    asked.clear()
    no_key.add("groq")                              # the first can't answer: its fallback is next
    write(web, "linkedin_message")
    assert {a[0] for a in asked} == {"nemotron"}
    asked.clear()
    assert "Saved" in send(web, "providers", **only("messages", "gemini")).text
    write(web, "connection_note")
    assert {a[0] for a in asked} == {"gemini"}


@pytest.fixture
def new_key(monkeypatch):
    """A key that was saved in Windows after the site started."""
    saved = {}
    monkeypatch.setenv("RF_LATE_KEY", "x")          # so that it is put back after the test
    monkeypatch.delenv("RF_LATE_KEY")
    monkeypatch.setattr(providers, "_in_windows", lambda name: saved.get(name, ""))
    return saved


def add_provider(web):  # noqa: F811
    page = send(web, "providers", **{"new.name": "writer", "new.base_url": "https://api.example.com/v1", "new.model": "example/writer",
                                     "new.api_key_env": "RF_LATE_KEY"})
    box = re.search(r'name="sure" value="([^"]*)"', page.text).group(1)
    assert "Saved" in web.post("/settings/providers", data={**fields(page.text), "sure": box}).text


def test_a_key_saved_in_windows_is_used_without_a_restart(web, new_key):  # noqa: F811
    add_provider(web)
    page = web.get("/settings").text
    assert "RF_LATE_KEY is missing" in page and "open this page again" in words(page) and "start it again" not in page
    new_key["RF_LATE_KEY"] = "a-made-up-value"
    page = web.get("/settings").text
    assert "RF_LATE_KEY is missing" not in page and "a-made-up-value" not in page
    assert os.environ["RF_LATE_KEY"] == "a-made-up-value"


def test_a_form_picks_it_up_too_and_a_key_that_is_there_stays(web, new_key, monkeypatch):  # noqa: F811
    add_provider(web)
    new_key["RF_LATE_KEY"] = "a-made-up-value"
    web.post("/settings/test", data={"provider": "nobody"})             # any form, such as one that starts a message
    assert os.environ["RF_LATE_KEY"] == "a-made-up-value"
    new_key["RF_LATE_KEY"] = "another"
    web.get("/settings")
    assert os.environ["RF_LATE_KEY"] == "a-made-up-value"


def test_only_the_variables_of_the_settings_are_read(new_key):
    read = []
    providers._in_windows = lambda name: read.append(name) or ""        # new_key puts it back
    providers.pick_up_keys({"providers": {"a": {"api_key_env": "RF_LATE_KEY"}, "b": {"api_key_env": "PATH"}, "c": None}})
    assert read == ["RF_LATE_KEY"]


def test_no_test_reads_the_keys_of_this_computer():
    assert providers._in_windows("GEMINI_API_KEY") == ""
