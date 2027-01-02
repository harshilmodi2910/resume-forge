"""M4: AI answers are cached on disk, keyed on step, prompt version, provider and the exact
request. All data is made up; the AI is the fake client from test_regressions, which
counts every request, so "no network calls" means client.requests stays empty."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from test_regressions import CFG, FakeClient, keep_all_answer, make_master, tailor


def cfg_with_cache(tmp_path: Path, **extra) -> dict:
    cfg = copy.deepcopy(CFG)
    cfg.update({"cache": True, "cache_dir": str(tmp_path / "cache"), **extra})
    return cfg


def run(tmp_path, cfg, client=None, answer=None):
    master = make_master()
    answer = answer or keep_all_answer(master)
    client = client or FakeClient(answer)
    ai, plan, client = tailor(answer, tmp_path, master, cfg=cfg, client=client)
    return ai, plan, client


def cache_files(tmp_path, step=None):
    root = tmp_path / "cache"
    return sorted((root / step if step else root).rglob("*.json")) if root.exists() else []


# ---------------------------------------------------------------- keys

def key(**over):
    from resume_forge.cache import request_key
    req = {"model": "m1", "messages": [{"role": "user", "content": "x"}], "temperature": 0.0, "seed": 42,
           "response_format": {"type": "json_schema", "json_schema": {"name": "n", "schema": {"type": "object"}}}}
    args = {"step": "tailoring", "base_url": "https://a.example/v1", "request": req, "prompt_version": "1"}
    for k, v in over.items():
        if k in args:
            args[k] = v
        else:
            args["request"] = {**req, k: v}
    return request_key(**args)


def test_key_is_stable_and_ignores_dict_order():
    from resume_forge.cache import request_key
    a = request_key("tailoring", "https://a.example/v1", {"model": "m", "temperature": 0, "messages": []}, "1")
    b = request_key("tailoring", "https://a.example/v1", {"messages": [], "temperature": 0, "model": "m"}, "1")
    assert a == b and len(a) == 64


@pytest.mark.parametrize("change", [
    {"step": "critic"}, {"prompt_version": "2"}, {"base_url": "https://b.example/v1"}, {"model": "m2"},
    {"temperature": 0.5}, {"messages": [{"role": "user", "content": "y"}]}, {"seed": None},
    {"response_format": {"type": "json_schema", "json_schema": {"name": "n", "schema": {"type": "array"}}}},
])
def test_key_changes_with_every_part(change):
    assert key(**change) != key()


def test_prompt_version_exists():
    from resume_forge import rules
    assert isinstance(rules.PROMPT_VERSION, str) and rules.PROMPT_VERSION


# ---------------------------------------------------------------- runs

def test_second_run_comes_from_cache_with_no_calls(tmp_path):
    from resume_forge.report import provider_lines
    cfg = cfg_with_cache(tmp_path)
    ai1, plan1, c1 = run(tmp_path, cfg)
    calls = len(c1.requests)                                  # extraction + every tailoring attempt
    assert calls >= 2 and len(cache_files(tmp_path)) == calls  # one file per distinct request
    assert len(cache_files(tmp_path, "extraction")) == 1
    ai2, plan2, c2 = run(tmp_path, cfg)
    assert c2.requests == []                                  # no network calls at all
    assert [b["text"] for e in plan2["experience"] for b in e["bullets"]] == \
        [b["text"] for e in plan1["experience"] for b in e["bullets"]]
    assert ai2.attempts == ai1.attempts                       # the same attempts replayed
    assert len(ai2.provider_log) == calls and all(c.get("cached") for c in ai2.provider_log)
    text = "\n".join(provider_lines(ai2, cfg))
    assert text.count("from cache") == calls


def test_no_cache_reads_nothing_but_saves_fresh_answers(tmp_path):
    cfg = cfg_with_cache(tmp_path)
    _, _, c1 = run(tmp_path, cfg)
    f = cache_files(tmp_path, "tailoring")[0]
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "saved": "old"}), encoding="utf-8")
    _, _, c = run(tmp_path, cfg_with_cache(tmp_path, cache_read=False))
    assert len(c.requests) == len(c1.requests)                # live again
    assert json.loads(f.read_text(encoding="utf-8")).get("saved") != "old"   # refreshed


def test_cache_off_writes_nothing(tmp_path):
    cfg = cfg_with_cache(tmp_path, cache=False)
    run(tmp_path, cfg)
    assert cache_files(tmp_path) == []


@pytest.mark.parametrize("bad", ["", "not json at all", "{\"half\": "])
def test_unusable_answers_are_not_cached(tmp_path, bad):
    from resume_forge.llm import Chat
    cfg = cfg_with_cache(tmp_path)
    chat = Chat(FakeClient(bad), cfg, str(tmp_path / "logs"), "t", role="tailoring")
    chat.send([{"role": "user", "content": "x"}])
    assert cache_files(tmp_path) == []


def test_cut_off_answer_is_not_cached(tmp_path):
    from types import SimpleNamespace
    from resume_forge.llm import Chat

    class CutOff(FakeClient):
        def _create(self, **kw):
            r = super()._create(**kw)
            r.choices[0].finish_reason = "length"
            return r
    chat = Chat(CutOff({"ok": True}), cfg_with_cache(tmp_path), str(tmp_path / "logs"), "t")
    chat.send([{"role": "user", "content": "x"}])
    assert cache_files(tmp_path) == []


def test_corrupt_cache_file_is_a_miss(tmp_path):
    from resume_forge.llm import Chat
    cfg = cfg_with_cache(tmp_path)
    msgs = [{"role": "user", "content": "x"}]
    Chat(FakeClient({"ok": 1}), cfg, str(tmp_path / "logs"), "t").send(msgs)
    f = cache_files(tmp_path)[0]
    f.write_text("{broken", encoding="utf-8")
    client = FakeClient({"ok": 2})
    assert json.loads(Chat(client, cfg, str(tmp_path / "logs"), "t").send(msgs)) == {"ok": 2}
    assert len(client.requests) == 1
    assert json.loads(f.read_text(encoding="utf-8"))["content"] == json.dumps({"ok": 2})


def _two_provider_cfg(tmp_path):
    cfg = cfg_with_cache(tmp_path)
    cfg["providers"] = {"main": {"base_url": "https://main.example/v1", "api_key_env": "X_KEY", "model": "a"},
                        "backup": {"base_url": "https://backup.example/v1", "api_key_env": "X_KEY", "model": "b"}}
    cfg["roles"] = {"extraction": ["main", "backup"], "tailoring": ["main", "backup"], "critic": ["main"]}
    return cfg


def test_fallback_answer_in_cache_is_used_before_a_live_call(tmp_path, monkeypatch):
    import openai
    import httpx2 as httpx
    from resume_forge.llm import Chat
    monkeypatch.setenv("X_KEY", "test-only")
    cfg = _two_provider_cfg(tmp_path)

    class MainDown(FakeClient):
        def _create(self, **kw):
            if kw["model"] == "a":
                raise openai.InternalServerError("down", response=httpx.Response(
                    500, request=httpx.Request("POST", "https://main.example")), body=None)
            return super()._create(**kw)
    msgs = [{"role": "user", "content": "x"}]
    first = MainDown({"ok": "backup"})
    Chat(first, cfg, str(tmp_path / "logs"), "t").send(msgs)
    second = FakeClient({"ok": "live"})
    chat = Chat(second, cfg, str(tmp_path / "logs"), "t")
    assert json.loads(chat.send(msgs)) == {"ok": "backup"}
    assert second.requests == []
    assert chat.log[-1]["provider"] == "backup" and chat.log[-1]["cached"]


def test_answer_saved_without_seed_is_found_on_the_next_run(tmp_path):
    """Gemini refuses the seed, so its answer is saved under the request without one. The
    next run builds the request with the seed again and must still hit the cache."""
    import httpx2 as httpx
    import openai
    from resume_forge.llm import Chat

    class NoSeed(FakeClient):
        def _create(self, **kw):
            if "seed" in kw:
                self.requests.append(kw)
                resp = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid"))
                raise openai.BadRequestError("Error code: 400", response=resp,
                                             body=[{"error": {"message": 'Unknown name "seed"'}}])
            return super()._create(**kw)
    cfg = cfg_with_cache(tmp_path, seed=42, temperature=0)
    msgs = [{"role": "user", "content": "x"}]
    Chat(NoSeed({"ok": 1}), cfg, str(tmp_path / "logs"), "t").send(msgs)
    client = NoSeed({"ok": 2})
    assert json.loads(Chat(client, cfg, str(tmp_path / "logs"), "t").send(msgs)) == {"ok": 1}
    assert client.requests == []


def test_privacy_stop_happens_before_any_cache_read(tmp_path):
    from resume_forge.privacy import PrivacyError
    from test_regressions import JD
    cfg = cfg_with_cache(tmp_path)
    run(tmp_path, cfg)
    master = make_master()
    client = FakeClient(keep_all_answer(master))
    with pytest.raises(PrivacyError):
        tailor(keep_all_answer(master), tmp_path, master, jd=JD + " Contact alex.rivera@example.com.",
               cfg=cfg, client=client)
    assert client.requests == []


def test_cache_file_holds_no_request_or_key(tmp_path, monkeypatch):
    cfg = cfg_with_cache(tmp_path)
    run(tmp_path, cfg)
    for f in cache_files(tmp_path):
        data = json.loads(f.read_text(encoding="utf-8"))
        assert set(data) == {"content", "step", "provider", "model", "prompt_version", "saved"}


# ---------------------------------------------------------------- cache clear

def _fill(tmp_path):
    for step in ("extraction", "tailoring", "critic"):
        d = tmp_path / "cache" / step
        d.mkdir(parents=True, exist_ok=True)
        (d / "a.json").write_text("{}", encoding="utf-8")


def _cli(tmp_path, *args, answer="y", monkeypatch=None):
    from resume_forge import cli
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(f"cache_dir: {json.dumps(str(tmp_path / 'cache'))}\n", encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    return cli.main(["--config", str(cfg_path), "cache", "clear", *args])


def test_cache_clear_asks_then_deletes_everything(tmp_path, monkeypatch, capsys):
    _fill(tmp_path)
    assert _cli(tmp_path, monkeypatch=monkeypatch) == 0
    assert not (tmp_path / "cache").exists()
    assert "3" in capsys.readouterr().out                      # how many answers were removed


def test_cache_clear_declined_deletes_nothing(tmp_path, monkeypatch):
    _fill(tmp_path)
    assert _cli(tmp_path, answer="n", monkeypatch=monkeypatch) == 1
    assert len(list((tmp_path / "cache").rglob("*.json"))) == 3


def test_cache_clear_one_step(tmp_path, monkeypatch):
    _fill(tmp_path)
    assert _cli(tmp_path, "--step", "critic", monkeypatch=monkeypatch) == 0
    assert not (tmp_path / "cache" / "critic").exists()
    assert (tmp_path / "cache" / "tailoring" / "a.json").exists()
    assert (tmp_path / "cache" / "extraction" / "a.json").exists()


def test_cache_clear_rejects_unknown_step(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        _cli(tmp_path, "--step", "everything", monkeypatch=monkeypatch)


def test_cache_clear_with_nothing_cached(tmp_path, monkeypatch, capsys):
    assert _cli(tmp_path, monkeypatch=monkeypatch) == 0
    assert "nothing" in capsys.readouterr().out.lower()


def test_tailor_no_cache_option_turns_off_reading(monkeypatch):
    from resume_forge import cli
    seen = {}
    monkeypatch.setattr(cli, "cmd_tailor", lambda args, cfg: seen.update(cfg) or 0)
    monkeypatch.setattr(cli, "load_config", lambda path: {"cache": True})
    cli.main(["tailor", "--jd", "x.txt", "--no-cache"])
    assert seen["cache_read"] is False
    seen.clear()
    cli.main(["tailor", "--jd", "x.txt"])
    assert seen.get("cache_read", True) is True


def test_cache_dir_is_git_ignored_and_blocked_by_hygiene():
    import subprocess
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run(["git", "check-ignore", "-q", "cache/tailoring/x.json"], cwd=root)
    assert r.returncode == 0
    from pathlib import PurePosixPath
    from test_repo_hygiene import FORBIDDEN
    assert any(rule(PurePosixPath("cache/tailoring/x.json")) for _, rule in FORBIDDEN)


def test_console_says_answered_from_cache(tmp_path, capsys):
    cfg = cfg_with_cache(tmp_path)
    run(tmp_path, cfg)
    capsys.readouterr()
    run(tmp_path, cfg)
    out = capsys.readouterr().out
    assert "Answered from cache" in out
    assert "Answered by" not in out


def test_no_cache_for_named_steps_only(monkeypatch):
    from resume_forge import cli
    from resume_forge.cache import cache_from_cfg
    seen = {}
    monkeypatch.setattr(cli, "cmd_tailor", lambda args, cfg: seen.update(cfg) or 0)
    monkeypatch.setattr(cli, "load_config", lambda path: {"cache": True})
    cli.main(["tailor", "--jd", "x.txt", "--no-cache", "tailoring"])
    assert seen["cache_read"] == ["tailoring"]
    assert cache_from_cfg(seen, "tailoring").read is False
    assert cache_from_cfg(seen, "extraction").read is True
    assert cache_from_cfg({"cache": True, "cache_read": False}, "extraction").read is False
