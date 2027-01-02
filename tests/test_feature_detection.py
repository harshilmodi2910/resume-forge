"""A provider is marked as not supporting response_format (or the seed) only on a clear
"unsupported parameter" error. Rate limits, server errors and failed generations never mark
a feature, whatever words their message holds."""
from __future__ import annotations

import json

import httpx2 as httpx
import openai
import pytest

from resume_forge.llm import Chat, LLMError
from test_llm_providers import ScriptedClient, cfg_with


def _resp(code):
    return httpx.Response(code, request=httpx.Request("POST", "https://example.invalid"))


class FailsOnceThenAnswers(ScriptedClient):
    """The first request raises `error`; every later one answers normally."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def _create(self, **kw):
        if self.error is not None:
            self.calls.append(kw)
            e, self.error = self.error, None
            raise e
        return super()._create(**kw)


def chat_for(client, tmp_path):
    return Chat(client, cfg_with(temperature=0, seed=42), str(tmp_path), "t")


NOT_REFUSALS = {
    "429 rate limit naming response_format": openai.RateLimitError(
        "Rate limit reached for requests using response_format json_schema", response=_resp(429), body=None),
    "400 rate limit text": openai.BadRequestError(
        "Error code: 400", response=_resp(400),
        body={"error": {"message": "Rate limit reached for model openai/gpt-oss-120b: tokens per minute "
                                   "(TPM). Structured output requests count too.", "code": "rate_limit_exceeded"}}),
    "400 failed generation naming the schema": openai.BadRequestError(
        "Error code: 400", response=_resp(400),
        body={"error": {"message": "Failed to generate JSON. Please adjust your prompt. See 'failed_generation' "
                                   "for more details. The output did not match the json_schema.",
                        "code": "json_validate_failed"}}),
    "500 server error naming the schema": openai.InternalServerError(
        "Internal error while applying json_schema; seed ignored", response=_resp(500), body=None),
    "503 overloaded": openai.APIStatusError(
        "Error code: 503", response=_resp(503), body={"error": {"message": "structured outputs overloaded"}}),
}


@pytest.mark.parametrize("name", list(NOT_REFUSALS))
def test_rate_limits_and_server_errors_never_mark_a_feature(name, tmp_path, monkeypatch):
    monkeypatch.setattr("resume_forge.llm.BACKOFF", (0,))
    client = FailsOnceThenAnswers(NOT_REFUSALS[name])
    chat = chat_for(client, tmp_path)
    assert json.loads(chat.send([{"role": "user", "content": "x"}])) == {"ok": True}
    assert chat.no_schema == set() and chat.no_seed == set()
    assert all("response_format" in c and "seed" in c for c in client.calls), name
    assert not any("does not accept" in n for n in chat.log[-1]["notes"])


@pytest.mark.parametrize("message,body", [
    ("Unsupported parameter: 'response_format'", None),
    ("Error code: 400", [{"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                    "message": 'Invalid JSON payload received. Unknown name "response_format": '
                                               'Cannot find field.'}}]),
    ("Error code: 400", {"error": {"message": "response_format json_schema is not supported by this model"}}),
])
def test_clear_unsupported_parameter_marks_response_format(message, body, tmp_path):
    client = FailsOnceThenAnswers(openai.BadRequestError(message, response=_resp(400), body=body))
    chat = chat_for(client, tmp_path)
    assert json.loads(chat.send([{"role": "user", "content": "x"}])) == {"ok": True}
    assert chat.no_schema == {"gemini"} and chat.no_seed == set()
    assert "response_format" in client.calls[0] and "response_format" not in client.calls[1]


def test_unsupported_seed_marks_only_the_seed(tmp_path):
    client = FailsOnceThenAnswers(openai.BadRequestError("Unsupported parameter: 'seed'", response=_resp(400),
                                                         body=None))
    chat = chat_for(client, tmp_path)
    chat.send([{"role": "user", "content": "x"}])
    assert chat.no_seed == {"gemini"} and chat.no_schema == set()


def test_request_too_large_stops_the_call_and_marks_nothing(tmp_path):
    """The same request can never fit a per-minute token limit, so it is not retried."""
    err = openai.APIStatusError("Error code: 413", response=_resp(413),
                                body={"error": {"message": "Request too large for model: tokens per minute (TPM) "
                                                           "limit 8000 (response_format json_schema included)",
                                                "code": "rate_limit_exceeded"}})
    chat = chat_for(FailsOnceThenAnswers(err), tmp_path)
    with pytest.raises(LLMError, match="413"):
        chat.send([{"role": "user", "content": "x"}])
    assert chat.no_schema == set() and chat.no_seed == set()


def test_other_bad_request_still_stops(tmp_path):
    err = openai.BadRequestError("Error code: 400", response=_resp(400),
                                 body={"error": {"message": "messages: content must be a string"}})
    chat = chat_for(FailsOnceThenAnswers(err), tmp_path)
    with pytest.raises(LLMError, match="rejected the request"):
        chat.send([{"role": "user", "content": "x"}])
    assert chat.no_schema == set() and chat.no_seed == set()
