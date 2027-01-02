"""Providers, roles and fallbacks (spec 2 and 5.4). No real API calls; keys are fake."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import httpx2 as httpx
import openai
import pytest

from resume_forge import llm
from resume_forge.cli import apply_model_override, load_config, warn_if_free
from resume_forge.llm import Chat, LLMError, chain, check_keys, resolve_providers

ROOT = Path(__file__).resolve().parents[1]

PROVIDERS = {
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "api_key_env": "RF_TEST_GEMINI", "model": "gemini-3.8-flash"},
    "gemini_backup": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                      "api_key_env": "RF_TEST_GEMINI", "model": "gemini-3.7-flash"},
    "nemotron": {"base_url": "https://openrouter.ai/api/v1", "api_key_env": "RF_TEST_OPENROUTER",
                 "model": "nvidia/nemotron-3.5-super-vl:free"},
}
ROLES = {"extraction": ["gemini", "gemini_backup", "nemotron"],
         "tailoring": ["gemini", "gemini_backup", "nemotron"],
         "critic": ["nemotron", "gemini"]}


def cfg_with(**over):
    cfg = {"temperature": 0.2, "reasoning": "on", "reasoning_max_tokens": 4000, "timeout_seconds": 5,
           "providers": copy.deepcopy(PROVIDERS), "roles": copy.deepcopy(ROLES)}
    cfg.update(over)
    return cfg


def _err(cls, status):
    resp = httpx.Response(status, request=httpx.Request("POST", "https://example.invalid"))
    return cls(f"HTTP {status}", response=resp, body=None)


class ScriptedClient:
    """Fails for the models in `fail` with the given error, answers for the rest."""

    def __init__(self, fail: dict | None = None, answer: dict | None = None):
        self.fail = fail or {}
        self.answer = answer or {"ok": True}
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        err = self.fail.get(kw["model"])
        if err is not None:
            raise err() if callable(err) else err
        msg = SimpleNamespace(content=json.dumps(self.answer))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                               model=kw["model"], usage=None)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def test_project_config_has_the_requested_providers_and_roles():
    """config.yaml is the candidate's own file and never committed; its committed
    template, config.example.yaml, carries the same providers and roles."""
    cfg = load_config(ROOT / "config.example.yaml")
    providers, roles = resolve_providers(cfg)
    assert roles == {"extraction": ["qwen", "groq", "gemini_backup", "gemini", "nemotron"],
                     "tailoring": ["qwen", "groq", "gemini", "gemini_backup", "nemotron"],
                     "critic": ["nemotron", "groq", "gemini"],
                     "improve": ["qwen", "groq", "gemini", "nemotron"],
                     "messages": ["qwen", "groq", "nemotron"]}
    assert llm.step_limits(cfg) == {"extraction": 75, "critic": 60, "tailoring": 90, "improve": 90, "messages": 90}
    q, groq = providers["qwen"], providers["groq"]
    assert q["model"] == "qwen/qwen3.8-27b" and (q["base_url"], q["api_key_env"]) == (groq["base_url"], groq["api_key_env"])
    assert not {"mistral", "nemotron_ultra"} & set(providers)
    g, gb, n = providers["gemini"], providers["gemini_backup"], providers["nemotron"]
    assert g["base_url"] == gb["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert g["api_key_env"] == gb["api_key_env"] == "GEMINI_API_KEY"
    assert (g["model"], gb["model"]) == ("gemini-3.8-flash", "gemini-3.6-flash")
    assert n == {**n, "base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY",
                 "model": "nvidia/nemotron-3.5-super-vl:free"}
    assert g["temperature"] == 0 and g["seed"] == 42   # llm: defaults reach every provider
    assert n["temperature"] == 0 and n["seed"] == 42


def test_rate_limit_falls_back_to_next_provider(tmp_path):
    client = ScriptedClient(fail={"gemini-3.8-flash": lambda: _err(openai.RateLimitError, 429)})
    chat = Chat(client, cfg_with(), str(tmp_path), "t", role="tailoring")
    assert json.loads(chat.send([{"role": "user", "content": "x"}])) == {"ok": True}
    assert [c["model"] for c in client.calls] == ["gemini-3.8-flash", "gemini-3.7-flash"]
    entry = chat.log[-1]
    assert (entry["provider"], entry["model"]) == ("gemini_backup", "gemini-3.7-flash")
    assert len(entry["failed"]) == 1 and entry["failed"][0].startswith("gemini (gemini-3.8-flash)")
    # The next call starts with the main provider again.
    client.fail = {}
    chat.send([{"role": "user", "content": "y"}])
    assert chat.log[-1]["provider"] == "gemini"


def test_server_errors_walk_the_whole_list(tmp_path):
    client = ScriptedClient(fail={"gemini-3.8-flash": lambda: _err(openai.InternalServerError, 503),
                                  "gemini-3.7-flash": lambda: _err(openai.InternalServerError, 500)})
    chat = Chat(client, cfg_with(), str(tmp_path), "t", role="tailoring")
    chat.send([{"role": "user", "content": "x"}])
    assert chat.log[-1]["provider"] == "nemotron"
    # Only OpenRouter gets OpenRouter's reasoning field.
    by_model = {c["model"]: c for c in client.calls}
    assert "extra_body" in by_model["nvidia/nemotron-3.5-super-vl:free"]
    assert "extra_body" not in by_model["gemini-3.8-flash"]


def test_all_providers_failing_stops_after_backoff(tmp_path):
    fail = {m["model"]: (lambda: _err(openai.RateLimitError, 429)) for m in PROVIDERS.values()}
    client = ScriptedClient(fail=fail)
    chat = Chat(client, cfg_with(), str(tmp_path), "t", role="tailoring")
    with pytest.raises(LLMError, match="kept failing"):
        chat.send([{"role": "user", "content": "x"}])
    assert len(client.calls) == 3 * (1 + len(llm.BACKOFF))


def test_bad_request_does_not_fall_back(tmp_path):
    client = ScriptedClient(fail={"gemini-3.8-flash": lambda: _err(openai.BadRequestError, 400)})
    chat = Chat(client, cfg_with(), str(tmp_path), "t", role="tailoring")
    with pytest.raises(LLMError, match="gemini rejected the request"):
        chat.send([{"role": "user", "content": "x"}])
    assert len(client.calls) == 1


def test_critic_uses_its_own_order(tmp_path):
    client = ScriptedClient()
    chat = Chat(client, cfg_with(), str(tmp_path), "t", role="critic")
    chat.send([{"role": "user", "content": "x"}], name="critic")
    assert chat.log[-1]["provider"] == "nemotron"


def test_missing_keys(monkeypatch, tmp_path):
    cfg = cfg_with()
    monkeypatch.delenv("RF_TEST_GEMINI", raising=False)
    monkeypatch.delenv("RF_TEST_OPENROUTER", raising=False)
    with pytest.raises(LLMError, match="No API key is set for the tailoring step"):
        check_keys(cfg, ["tailoring"])
    monkeypatch.setenv("RF_TEST_OPENROUTER", "fake-test-value")
    notes = check_keys(cfg, ["tailoring", "critic"])
    assert notes == ["RF_TEST_GEMINI is not set; provider gemini will be skipped.",
                     "RF_TEST_GEMINI is not set; provider gemini_backup will be skipped."]
    # A Chat with no injected client skips providers without a key.
    fake = ScriptedClient()
    monkeypatch.setattr(llm, "make_client", lambda p: fake)
    chat = Chat(None, cfg, str(tmp_path), "t", role="tailoring")
    chat.send([{"role": "user", "content": "x"}])
    assert chat.log[-1]["provider"] == "nemotron"
    assert [c["model"] for c in fake.calls] == ["nvidia/nemotron-3.5-super-vl:free"]


def test_config_errors():
    with pytest.raises(LLMError, match="unknown provider"):
        resolve_providers(cfg_with(roles={"tailoring": ["gemini", "nope"]}))
    with pytest.raises(LLMError, match="not a step"):
        resolve_providers(cfg_with(roles={"writing": ["gemini"]}))
    bad = copy.deepcopy(PROVIDERS)
    del bad["gemini"]["model"]
    with pytest.raises(LLMError, match="needs a model"):
        resolve_providers(cfg_with(providers=bad))


def test_old_flat_config_still_works():
    cfg = {"base_url": "https://openrouter.ai/api/v1", "model": "example/model"}
    for role in llm.ROLES:
        assert [p["model"] for p in chain(cfg, role)] == ["example/model"]


def test_model_override_replaces_main_tailoring_model_only():
    cfg = cfg_with()
    apply_model_override(cfg, "gemini-other")
    assert [p["model"] for p in chain(cfg, "tailoring")] == ["gemini-other", "gemini-3.7-flash",
                                                             "nvidia/nemotron-3.5-super-vl:free"]
    assert [p["model"] for p in chain(cfg, "critic")] == ["nvidia/nemotron-3.5-super-vl:free",
                                                          "gemini-3.8-flash"]


def test_free_warning_covers_fallback_models(capsys):
    warn_if_free(cfg_with(critic_pass=False))
    assert "nemotron-3.5-super-vl:free is a free model" in capsys.readouterr().out


def test_report_names_provider_and_model_per_step():
    from resume_forge.report import provider_lines
    ai = SimpleNamespace(critic_status="ran on 2 edited bullet(s)", provider_log=[
        {"step": "extraction", "call": 1, "provider": "gemini", "model": "gemini-3.8-flash", "failed": []},
        {"step": "tailoring", "call": 1, "provider": "gemini_backup", "model": "gemini-3.7-flash",
         "failed": ["gemini (gemini-3.8-flash): RateLimitError"]},
        {"step": "critic", "call": 1, "provider": "nemotron", "model": "nvidia/nemotron-3.5-super-vl:free",
         "failed": []}])
    text = "\n".join(provider_lines(ai, cfg_with()))
    assert "Extraction (gemini -> gemini_backup -> nemotron):" in text and "Call 1: `gemini`" in text
    assert "Call 1: `gemini_backup` (`gemini-3.7-flash`); fell back after: gemini (gemini-3.8-flash)" in text
    assert "Critic (nemotron -> gemini):" in text and "`nemotron`" in text


# ------------------------------------------------------------------ H5 reproducible runs

class SeedRefusingClient(ScriptedClient):
    """Answers, except that any request carrying a seed is refused as a bad request."""

    def _create(self, **kw):
        if "seed" in kw:
            self.calls.append(kw)
            resp = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid"))
            raise openai.BadRequestError("Unsupported parameter: 'seed'", response=resp, body=None)
        return super()._create(**kw)


def test_temperature_zero_and_seed_are_sent(tmp_path):
    client = ScriptedClient()
    Chat(client, cfg_with(temperature=0, seed=42), str(tmp_path), "t").send([{"role": "user", "content": "x"}])
    assert client.calls[0]["temperature"] == 0 and client.calls[0]["seed"] == 42


def test_defaults_are_temperature_zero_and_seed_42(tmp_path):
    cfg = cfg_with()
    cfg.pop("temperature")
    client = ScriptedClient()
    Chat(client, cfg, str(tmp_path), "t").send([{"role": "user", "content": "x"}])
    assert client.calls[0]["temperature"] == 0
    flat = tmp_path / "c.yaml"
    flat.write_text("llm:\n  model: example/model\n", encoding="utf-8")
    loaded = load_config(flat)
    assert loaded["temperature"] == 0 and loaded["seed"] == 42


def test_provider_setting_overrides_temperature_and_seed(tmp_path):
    cfg = cfg_with(temperature=0, seed=42)
    cfg["providers"]["gemini"].update(temperature=0.3, seed=7)
    client = ScriptedClient()
    Chat(client, cfg, str(tmp_path), "t").send([{"role": "user", "content": "x"}])
    assert (client.calls[0]["temperature"], client.calls[0]["seed"]) == (0.3, 7)


def test_provider_that_refuses_the_seed_is_asked_again_without_it(tmp_path):
    client = SeedRefusingClient()
    chat = Chat(client, cfg_with(temperature=0, seed=42), str(tmp_path), "t")
    assert json.loads(chat.send([{"role": "user", "content": "x"}])) == {"ok": True}
    assert [("seed" in c, c["model"]) for c in client.calls] == [(True, "gemini-3.8-flash"),
                                                                (False, "gemini-3.8-flash")]
    assert chat.log[-1]["provider"] == "gemini"
    assert any("seed" in n for n in chat.log[-1]["notes"])
    chat.send([{"role": "user", "content": "y"}])          # remembered: no seed this time
    assert "seed" not in client.calls[-1]


def test_report_mentions_a_refused_seed():
    from resume_forge.report import provider_lines
    ai = SimpleNamespace(critic_status="not called", provider_log=[
        {"step": "tailoring", "call": 1, "provider": "gemini", "model": "gemini-3.8-flash", "failed": [],
         "notes": ["gemini does not accept a seed; sent without one"]}])
    assert "does not accept a seed" in "\n".join(provider_lines(ai, cfg_with()))


class GeminiStyleSeedRefusal(ScriptedClient):
    """Gemini's real refusal: the message is only "Error code: 400"; the reason is in the body."""

    def _create(self, **kw):
        if "seed" in kw:
            self.calls.append(kw)
            resp = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid"))
            body = [{"error": {"code": 400, "status": "INVALID_ARGUMENT",
                               "message": 'Invalid JSON payload received. Unknown name "seed": Cannot find field.'}}]
            raise openai.BadRequestError("Error code: 400", response=resp, body=body)
        return super()._create(**kw)


def test_seed_refusal_explained_only_in_the_error_body_is_handled(tmp_path):
    client = GeminiStyleSeedRefusal()
    chat = Chat(client, cfg_with(temperature=0, seed=42), str(tmp_path), "t")
    assert json.loads(chat.send([{"role": "user", "content": "x"}])) == {"ok": True}
    assert [("seed" in c) for c in client.calls] == [True, False]
    assert any("seed" in n for n in chat.log[-1]["notes"])


def test_groq_in_the_example_config_and_a_slow_free_model_only_as_the_last_writer():
    cfg = load_config(ROOT / "config.example.yaml")
    providers, roles = resolve_providers(cfg)
    assert providers["groq"] == {**providers["groq"], "base_url": "https://api.groq.com/openai/v1",
                                 "api_key_env": "GROQ_API_KEY", "model": "openai/gpt-oss-120b"}
    assert all(names[-1] == "nemotron" for step, names in roles.items() if step != "critic")


def test_provider_override_for_one_run():
    from resume_forge.cli import apply_provider_overrides
    cfg = cfg_with()
    cfg["providers"]["groq"] = {"base_url": "https://api.groq.com/openai/v1", "api_key_env": "RF_TEST_GROQ",
                                "model": "openai/gpt-oss-120b"}
    apply_provider_overrides(cfg, ["tailoring=groq"])
    assert [p["name"] for p in chain(cfg, "tailoring")] == ["groq"]
    assert [p["name"] for p in chain(cfg, "extraction")] == ROLES["extraction"]
    for bad in ("tailoring=nope", "writing=groq", "tailoring", "tailoring="):
        with pytest.raises(SystemExit):
            apply_provider_overrides(cfg_with(), [bad])


def test_max_tokens_and_reasoning_effort_sent_only_when_set(tmp_path):
    cfg = cfg_with()
    cfg["providers"]["gemini"].update(max_tokens=8000, reasoning_effort="low")
    client = ScriptedClient()
    Chat(client, cfg, str(tmp_path), "t").send([{"role": "user", "content": "x"}])
    assert client.calls[0]["max_completion_tokens"] == 8000 and client.calls[0]["reasoning_effort"] == "low"
    client2 = ScriptedClient()
    Chat(client2, cfg_with(), str(tmp_path), "t").send([{"role": "user", "content": "x"}])
    assert "max_completion_tokens" not in client2.calls[0] and "reasoning_effort" not in client2.calls[0]

# ------------------------------------------------------------------ time limits per step

def test_each_step_uses_its_own_time_limit():
    cfg = cfg_with(step_timeout_seconds={"extraction": 90, "tailoring": 150})
    cfg["providers"]["gemini"]["timeout_seconds"] = 180
    assert [p["timeout_seconds"] for p in chain(cfg, "extraction")] == [90, 90, 90]
    assert [p["timeout_seconds"] for p in chain(cfg, "tailoring")] == [150, 150, 150]
    assert [p["timeout_seconds"] for p in chain(cfg, "improve")] == [150, 150, 150]     # same providers, same limit
    assert [p["timeout_seconds"] for p in chain(cfg, "critic")] == [5, 180]             # not set: the provider's own


def test_configs_without_step_limits_keep_the_provider_limits():
    cfg = cfg_with()
    cfg["providers"]["gemini"]["timeout_seconds"] = 180
    assert [p["timeout_seconds"] for p in chain(cfg, "extraction")] == [180, 5, 5]


@pytest.mark.parametrize("bad", [{"extraction": 0}, {"extraction": "soon"}, {"extraction": True}, {"reading": 90}, [90]])
def test_a_bad_step_limit_is_explained(bad):
    with pytest.raises(LLMError, match="step_timeout_seconds"):
        resolve_providers(cfg_with(step_timeout_seconds=bad))


def test_the_example_config_gives_reading_75_the_second_check_60_and_tailoring_90_seconds():
    cfg = load_config(ROOT / "config.example.yaml")
    assert {p["timeout_seconds"] for p in chain(cfg, "extraction")} == {75}
    assert {p["timeout_seconds"] for p in chain(cfg, "critic")} == {60}
    assert {p["timeout_seconds"] for p in chain(cfg, "tailoring")} == {90}


def test_a_silent_provider_is_left_at_the_limit_and_the_next_one_asked(tmp_path):
    """The limit is on the whole wait: a server that keeps the line open can't stretch it."""
    import threading
    import time as clock
    stop = threading.Event()
    client = ScriptedClient()
    answer = client._create

    def create(**kw):
        if kw["model"] == "gemini-3.8-flash":
            stop.wait(20)
        return answer(**kw)
    client.chat.completions.create = create
    chat = Chat(client, cfg_with(step_timeout_seconds={"extraction": 0.3}), str(tmp_path), "t", role="extraction")
    began = clock.monotonic()
    try:
        chat.send([{"role": "user", "content": "x"}])
        assert clock.monotonic() - began < 5
    finally:
        stop.set()
    assert chat.log[-1]["provider"] == "gemini_backup"
    assert "no answer within 0.3 seconds" in chat.log[-1]["failed"][0]


def test_a_client_timeout_names_the_limit(tmp_path):
    error = openai.APITimeoutError(httpx.Request("POST", "https://example.invalid"))
    client = ScriptedClient(fail={"gemini-3.8-flash": error})
    chat = Chat(client, cfg_with(step_timeout_seconds={"extraction": 90}), str(tmp_path), "t", role="extraction")
    chat.send([{"role": "user", "content": "x"}])
    assert chat.log[-1]["provider"] == "gemini_backup" and "no answer within 90 seconds" in chat.log[-1]["failed"][0]
