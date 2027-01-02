"""A provider that failed twice in a row is skipped for 10 minutes, in every step, one that refuses the work is passed
over, and the second check never uses the model that wrote the draft (spec 5.4 and 5.5)."""
from __future__ import annotations

import time

import openai
import pytest

from resume_forge import llm
from resume_forge.llm import Chat, LLMError
from test_llm_providers import PROVIDERS, ScriptedClient, _err, cfg_with

GEMINI, BACKUP, NEMOTRON = (p["model"] for p in PROVIDERS.values())


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Waits take no time, and tests can move the clock."""
    real, ahead = time.monotonic, [0.0]
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm.time, "monotonic", lambda: real() + ahead[0])
    return ahead


def limit():
    return _err(openai.RateLimitError, 429)


def ask(client, tmp_path, role="tailoring", **cfg):
    """(the models that were asked, the log entry) of one new step."""
    before, chat = len(client.calls), Chat(client, cfg_with(**cfg), str(tmp_path), "t", role=role)
    chat.send([{"role": "user", "content": "x"}])
    return [c["model"] for c in client.calls[before:]], chat.log[-1]


def test_it_is_skipped_after_two_failures_in_every_step(tmp_path, capsys):
    client = ScriptedClient(fail={GEMINI: limit})
    assert ask(client, tmp_path)[0] == [GEMINI, BACKUP]
    assert ask(client, tmp_path, "extraction")[0] == [GEMINI, BACKUP]
    asked, entry = ask(client, tmp_path)
    assert asked == [BACKUP] and entry["failed"] == []
    assert entry["notes"] == ["gemini was skipped, because it failed 2 times or more in a row"]
    assert "gemini keeps failing; skipped for 10 more min" in capsys.readouterr().out
    assert ask(client, tmp_path, "critic")[0] == [NEMOTRON]


def test_it_is_asked_again_after_ten_minutes(tmp_path, clock):
    client = ScriptedClient(fail={GEMINI: limit})
    for _ in range(2):
        ask(client, tmp_path)
    clock[0] = 590
    assert ask(client, tmp_path)[0] == [BACKUP]
    clock[0] = 601
    assert ask(client, tmp_path)[0] == [GEMINI, BACKUP]
    assert ask(client, tmp_path)[0] == [BACKUP]         # still failing: one more failure is enough
    clock[0] = 1300
    client.fail = {}
    assert ask(client, tmp_path)[0] == [GEMINI]
    client.fail = {GEMINI: limit}
    assert ask(client, tmp_path)[0] == [GEMINI, BACKUP] and ask(client, tmp_path)[0] == [GEMINI, BACKUP]     # it starts from zero


def test_an_answer_in_between_clears_the_count(tmp_path):
    client = ScriptedClient()
    for _ in range(3):
        client.fail = {GEMINI: limit}
        assert ask(client, tmp_path)[0] == [GEMINI, BACKUP]
        client.fail = {}
        assert ask(client, tmp_path)[0] == [GEMINI]


def test_a_provider_that_does_not_answer_is_waited_for_twice_only(tmp_path):
    client = ScriptedClient()
    answer = client._create

    def slow(**kw):
        if kw["model"] == GEMINI:
            client.calls.append(kw)
            time_out.wait(5)
        return answer(**kw)
    import threading
    time_out = threading.Event()
    client.chat.completions.create = slow
    limits = {"step_timeout_seconds": {"tailoring": 0.2}}
    try:
        assert "no answer within 0.2 seconds" in ask(client, tmp_path, **limits)[1]["failed"][0]
        ask(client, tmp_path, **limits)
        assert ask(client, tmp_path, **limits)[0] == [BACKUP]
    finally:
        time_out.set()


def test_all_are_asked_when_all_keep_failing(tmp_path):
    client = ScriptedClient(fail=dict.fromkeys((GEMINI, BACKUP, NEMOTRON), limit))
    with pytest.raises(LLMError, match="kept failing"):
        ask(client, tmp_path)
    client.fail = {GEMINI: limit, BACKUP: limit}
    assert ask(client, tmp_path)[0] == [GEMINI, BACKUP, NEMOTRON]


def test_a_provider_used_alone_is_never_skipped(tmp_path):
    client = ScriptedClient(fail={GEMINI: limit})
    for _ in range(2):
        ask(client, tmp_path)
    client.fail = {}
    asked, entry = ask(client, tmp_path, roles={"tailoring": ["gemini"]})
    assert asked == [GEMINI] and entry["notes"] == []


def test_the_same_model_under_another_name_is_skipped_too(tmp_path):
    client = ScriptedClient(fail={GEMINI: limit})
    providers = {**PROVIDERS, "same": PROVIDERS["gemini"]}
    ask(client, tmp_path, providers=providers, roles={"tailoring": ["gemini", "same", "nemotron"]})
    assert ask(client, tmp_path)[0] == [BACKUP]


# ------------------------------------------------------------------ 402 and 404

def unpaid():
    return _err(openai.APIStatusError, 402)


def missing():
    return _err(openai.NotFoundError, 404)


@pytest.mark.parametrize("error,reason", [(unpaid, "Needs a paid plan"), (missing, "Model not found")])
def test_402_and_404_move_on_to_the_next_provider(tmp_path, error, reason):
    asked, entry = ask(ScriptedClient(fail={GEMINI: error}), tmp_path)
    assert asked == [GEMINI, BACKUP] and entry["failed"] == [f"gemini ({GEMINI}): {reason}"]
    assert llm.SKIPS.reason(PROVIDERS["gemini"]) == reason and not llm.SKIPS.reason(PROVIDERS["nemotron"])


def test_a_402_is_never_asked_again(tmp_path, clock):
    client = ScriptedClient(fail={GEMINI: unpaid})
    ask(client, tmp_path)
    clock[0] = 7200
    asked, entry = ask(client, tmp_path, "extraction")
    assert asked == [BACKUP] and entry["notes"] == ["gemini was not asked: Needs a paid plan"]
    before = len(client.calls)
    with pytest.raises(LLMError, match="gemini: Needs a paid plan"):         # not even when it is the only one
        ask(client, tmp_path, roles={"tailoring": ["gemini"]})
    assert len(client.calls) == before


def test_neither_is_waited_for_when_the_others_fail(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    client = ScriptedClient(fail={GEMINI: unpaid, BACKUP: missing, NEMOTRON: limit})
    with pytest.raises(LLMError, match="Needs a paid plan.*Model not found|kept failing"):
        ask(client, tmp_path)
    models = [c["model"] for c in client.calls]
    assert (models.count(GEMINI), models.count(BACKUP), models.count(NEMOTRON)) == (1, 1, 1 + len(llm.BACKOFF))
    waits.clear()
    llm.SKIPS.clear()
    client.fail = {GEMINI: missing}
    with pytest.raises(LLMError, match="Model not found"):
        ask(client, tmp_path, roles={"critic": ["gemini"]}, role="critic")
    assert waits == []


def test_a_model_that_is_back_is_no_longer_marked(tmp_path):
    client = ScriptedClient(fail={GEMINI: missing})
    ask(client, tmp_path)
    client.fail = {}
    assert ask(client, tmp_path)[0] == [GEMINI] and llm.SKIPS.reason(PROVIDERS["gemini"]) == ""


# ------------------------------------------------------------------ a refused key

def no_key():
    return _err(openai.AuthenticationError, 401)


def said(cls, status, text):
    def make():
        e = _err(cls, status)
        e.message, e.body, e.args = text, {"error": {"message": text}}, (text,)
        return e
    return make


@pytest.mark.parametrize("error", [
    no_key, said(openai.BadRequestError, 400, "API key not valid. Please pass a valid API key."),         # Gemini's way to say it
    said(openai.BadRequestError, 400, "API key expired. Please renew the API key."),
    said(openai.PermissionDeniedError, 403, "Your API key was reported as leaked. Please use another API key.")])
def test_a_refused_key_moves_on_to_the_next_provider(tmp_path, error, capsys):
    client = ScriptedClient(fail={GEMINI: error})
    asked, entry = ask(client, tmp_path)
    assert asked == [GEMINI, NEMOTRON] and entry["failed"] == [f"gemini ({GEMINI}): Key refused (RF_TEST_GEMINI)"]
    assert llm.SKIPS.reason(PROVIDERS["gemini"]) == "Key refused" and "Key refused" in capsys.readouterr().out
    asked, entry = ask(client, tmp_path, "extraction")              # the same key is not tried again
    assert asked == [NEMOTRON]                                      # nor with the other model it is for
    assert entry["notes"] == [f"{name} was not asked: Key refused (RF_TEST_GEMINI)" for name in ("gemini", "gemini_backup")]


@pytest.mark.parametrize("error", [
    said(openai.BadRequestError, 400, "messages: the text is not valid"), said(openai.PermissionDeniedError, 403, "not available in your region"),
    lambda: _err(openai.APIStatusError, 413)])
def test_a_rejected_request_still_stops(tmp_path, error):
    client = ScriptedClient(fail={GEMINI: error})
    with pytest.raises(LLMError, match="gemini"):
        ask(client, tmp_path)
    assert len(client.calls) == 1 and llm.SKIPS.reason(PROVIDERS["gemini"]) == ""


def test_an_answer_that_only_mentions_a_key_is_no_refused_key(tmp_path):
    words = "failed_generation: rotated every API key that was not valid"
    client = ScriptedClient(fail={GEMINI: said(openai.BadRequestError, 400, words)})
    assert ask(client, tmp_path)[0] == [GEMINI, BACKUP] and llm.SKIPS.reason(PROVIDERS["gemini"]) == ""


def test_when_every_key_is_refused_it_stops_and_names_them(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    client = ScriptedClient(fail=dict.fromkeys((GEMINI, BACKUP, NEMOTRON), no_key))
    for _ in range(2):                                              # also when none of them is asked any more
        with pytest.raises(LLMError, match=r"gemini.*Key refused \(RF_TEST_GEMINI\)"):
            ask(client, tmp_path)
    assert waits == [] and len(client.calls) == 2           # two keys


def test_a_refused_key_counts_for_every_model_it_is_used_for_and_for_no_other_key(tmp_path):
    client = ScriptedClient(fail={GEMINI: no_key})
    ask(client, tmp_path)
    gemini = PROVIDERS["gemini"]
    assert llm.SKIPS.reason({**gemini, "model": "another-model"}) == "Key refused"
    assert llm.SKIPS.reason({**gemini, "api_key_env": "ANOTHER_KEY"}) == ""
    llm.SKIPS.works(gemini)
    assert llm.SKIPS.reason({**gemini, "model": "another-model"}) == ""


# ------------------------------------------------------------------ the second check

@pytest.mark.parametrize("a,b,same", [
    ("openai/gpt-oss-120b", "gpt-oss-120b", True), ("openai/gpt-oss-120b:free", "openai/gpt-oss-120b", True),
    ("models/gemini-3.8-flash", "gemini-3.8-flash", True), ("openai/gpt-oss-20b", "openai/gpt-oss-120b", False)])
def test_one_model_is_the_same_at_every_provider(a, b, same):
    assert (llm.bare_model(a) == llm.bare_model(b)) is same


def second_check(tmp_path, writers, critics, monkeypatch):
    """(the models that checked, the result) of a run whose draft was written by the first of `writers` that answers."""
    from steps import step_of
    from test_regressions import CFG, FakeClient, keep_all_answer, make_master, master_text, set_text, tailor
    master = make_master()
    answer = keep_all_answer(master)
    set_text(answer, "exp1_b4", master_text(master, "exp1_b4").replace("Analyzed", "Investigated", 1))
    names = {*writers, *critics}
    cfg = {**CFG, "critic_pass": True, "agents": False, "roles": {"extraction": writers, "tailoring": writers, "critic": critics},
           "providers": {n: {"base_url": f"https://{n}.example.com/v1", "api_key_env": "RF_NONE", "model": f"maker/{n.split('_')[0]}"} for n in names}}
    client = FakeClient(answer)
    ai, _, _ = tailor(answer, tmp_path, master, cfg=cfg, client=client)
    return [r["model"] for r in client.requests if step_of(r) == "critic"], ai


def test_the_second_check_is_never_the_model_that_wrote_the_draft(tmp_path, monkeypatch):
    models, ai = second_check(tmp_path, ["one"], ["one", "two"], monkeypatch)
    assert models == ["maker/two"] and ai.critic_status.startswith("ran on")
    assert "one was left out, because its model wrote the draft" in ai.provider_log[-1]["notes"]
    assert second_check(tmp_path, ["one"], ["one_elsewhere", "two"], monkeypatch)[0] == ["maker/two"]       # the same model at another provider
    assert second_check(tmp_path, ["one"], ["two", "one"], monkeypatch)[0] == ["maker/two"]


def test_no_second_check_when_only_the_writer_is_left(tmp_path, monkeypatch):
    models, ai = second_check(tmp_path, ["one"], ["one"], monkeypatch)
    assert models == [] and ai.critic_status == "not called: the only models set for it also wrote the draft"
    assert any("second check did not run" in n for n in ai.notes)
