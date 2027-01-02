"""No AI product is named in the pages, docs or code, except where a real technical name needs it, and the
addresses from before the names went still lead to the same pages."""
from __future__ import annotations

import re

import pytest
from test_history_actions import h, web  # noqa: F401 (fixtures)
from test_repo_hygiene import BINARY, FORBIDDEN, ROOT, files_git_would_commit

from resume_forge.external import CHAT, made_in_chat

NAME = re.compile(r"claude|anthropic|chatgpt|copilot|perplexity|deepseek", re.I)
# What has to stay, by file: a provider's own address and header, the shapes of keys, the old addresses, and a filter.
ADDRESS = r"api\.anthropic\.com"
STAYS = {
    ".gitignore": r".*",
    "tests/test_neutral_names.py": r".*",
    "tests/test_repo_hygiene.py": r"ANTHROPIC\)_API_KEY|\.claude|claude(\.local)?\.md|copilot-instructions",
    "resume_forge/efforts.py": ADDRESS, "resume_forge_spec.md": ADDRESS,
    "resume_forge/providers.py": r"anthropic-version",
    "resume_forge/rules.py": r"chatgpt",                      # finds hidden instructions in a posting
    "resume_forge/web/app.py": r"/claude\(\?=|/claude\$",     # the old addresses
    "tests/test_temperature.py": ADDRESS + "|anthropic-version",
    "tests/test_provider_limits.py": ADDRESS,
}


def test_no_ai_product_is_named():
    bad = [f"{p} (its name)" for p in files_git_would_commit() if NAME.search(str(p))]
    for p in files_git_would_commit():
        if p.suffix.lower() in BINARY | {".woff2"} or not (ROOT / p).is_file():
            continue
        for n, line in enumerate((ROOT / p).read_text(encoding="utf-8").splitlines(), 1):
            left = re.sub(STAYS[str(p)], "", line) if str(p) in STAYS else line
            if NAME.search(left):
                bad.append(f"{p}:{n}: {line.strip()[:120]}")
    assert not bad, f"{len(bad)} places name an AI product:\n" + "\n".join(bad)


@pytest.mark.parametrize("old,new", [
    ("/claude", "/paste"), ("/claude/7", "/paste/7"), ("/claude/files", "/paste/files"), ("/claude/files?job=ab12", "/paste/files?job=ab12"),
    ("/claude/files/3", "/paste/files/3"), ("/claude/files/3/files/resume_pdf", "/paste/files/3/files/resume_pdf"),
    ("/claude/files/3/pages/resume/1", "/paste/files/3/pages/resume/1")])
def test_an_old_address_leads_to_the_new_one(web, old, new):  # noqa: F811
    r = web.get(old, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (308, new)


@pytest.mark.parametrize("old,new", [
    ("/claude", "/paste"), ("/claude/7", "/paste/7"), ("/claude/7/new", "/paste/7/new"), ("/claude/7/delete", "/paste/7/delete"),
    ("/claude/files", "/paste/files"), ("/claude/files/3/check", "/paste/files/3/check"), ("/claude/files/3/delete", "/paste/files/3/delete"),
    ("/letters/2/claude", "/letters/2/copy")])
def test_a_form_of_an_open_page_still_arrives(web, old, new):  # noqa: F811
    """308 keeps the method and what was typed."""
    r = web.post(old, data={"answer": "x"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (308, new)


@pytest.mark.parametrize("old", ["/claude", "/claude/7", "/letters/2/claude"])
def test_an_old_address_has_the_same_headers_as_every_page(web, old):  # noqa: F811
    from resume_forge.web.app import HEADERS
    for r in (web.get(old, follow_redirects=False), web.post(old, data={"answer": "x"}, follow_redirects=False)):
        assert r.status_code == 308 and "Content-Security-Policy" in HEADERS
        assert {k: r.headers.get(k) for k in HEADERS} == HEADERS


def test_what_was_typed_arrives_through_an_old_address(web):  # noqa: F811
    r = web.post("/claude", data={"answer": '{"made_for": "00000000"}'})
    assert r.url.path == "/paste" and r.status_code == 400 and "00000000" in r.text


@pytest.mark.parametrize("path", ["/claudette", "/paste-claude", "/letters/2/claude/x", "/letters/x/claude"])
def test_only_the_old_addresses_are_led_on(web, path):  # noqa: F811
    assert web.get(path, follow_redirects=False).status_code == 404


def test_the_old_address_is_still_guarded(web):  # noqa: F811
    r = web.post("/claude", data={"answer": "x"}, headers={"origin": "https://example.com"}, follow_redirects=False)
    assert r.status_code == 403


def test_entries_saved_under_the_old_label_are_still_recognised():
    assert CHAT == "AI chat"
    assert made_in_chat([{"provider": "Claude chat", "model": "pasted"}]) and made_in_chat([{"provider": "Claude chat", "model": "converted"}])
    assert made_in_chat([{"provider": CHAT, "model": "pasted"}])
    assert not made_in_chat([{"provider": "groq", "model": "openai/gpt-oss-120b"}, None]) and not made_in_chat(None)


@pytest.mark.parametrize("path", [".claude/settings.json", "docs/.claude/x.md", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "GEMINI.md", ".mcp.json",
                                  ".cursor/rules", ".cursorrules", ".aider.conf.yml", ".github/copilot-instructions.md"])
def test_settings_of_ai_tools_are_never_committed(path):
    import subprocess
    from pathlib import PurePosixPath
    assert any(rule(PurePosixPath(path)) for _, rule in FORBIDDEN), path
    assert subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT).returncode == 0, path
