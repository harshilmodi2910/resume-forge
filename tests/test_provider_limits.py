"""The optional settings of a provider: time limit, reasoning effort and most tokens. The form explains each one and
shows what an empty box means, offers only the efforts the provider documents, and Test connection says in plain words
which setting a provider refuses. Clients are stand-ins: nothing is sent."""
from __future__ import annotations

import html
import re
from types import SimpleNamespace

import httpx
import openai
import pytest
from test_settings_forms import comments, fields, send, web, words  # noqa: F401

from resume_forge import llm, providers
from resume_forge.cli import load_config
from resume_forge.efforts import efforts

GEMINI, GROQ = "https://generativelanguage.googleapis.com/v1beta/openai/", "https://api.groq.com/openai/v1"
ROUTER, STRICT = "https://openrouter.ai/api/v1", "https://api.anthropic.com/v1/"
SECRET = "a-made-up-value"


# ------------------------------------------------------------------ what each provider accepts

@pytest.mark.parametrize("url,model,values,usual", [
    (GEMINI, "gemini-3.8-flash", "low medium high", "medium"), (GEMINI, "models/gemini-3.8-flash", "low medium high", "medium"),
    (GEMINI, "gemini-2.5-flash", "none low medium high", ""), (GEMINI, "gemini-2.5-pro", "low medium high", ""),
    (GEMINI, "gemini-3-flash-preview", "minimal low medium high", ""), (GEMINI, "gemini-3-pro-preview", "low high", ""),
    (GROQ, "openai/gpt-oss-120b", "low medium high", "medium"), (GROQ, "qwen/qwen3.8-27b", "none default low medium high", "none"),
    (GROQ, "qwen/qwen3-32b", "none default", ""), (GROQ, "meta-models/muse-spark-open", "low medium high xhigh", "xhigh"),
    (STRICT, "example-model", "", ""), ("https://api.openai.com/v1", "gpt-5.5", "none minimal low medium high xhigh max", ""),
    (ROUTER, "example/one", "none minimal low medium high xhigh max", ""), ("http://localhost:1234/v1", "mine", "low medium high", "")])
def test_the_documented_efforts(url, model, values, usual):
    e = efforts(url, model)
    assert (list(e.values), e.usual) == (values.split(), usual)


def row(web, name):  # noqa: F811
    return re.search(rf"<legend>{name}</legend>.*?</fieldset>", web.get("/settings/providers").text, re.S).group(0)


def offered(part, name):
    return re.findall(r'<option value="([^"]*)"', re.search(rf'<select name="provider\.{name}\.reasoning_effort".*?</select>', part, re.S).group(0))


# ------------------------------------------------------------------ the form

def test_each_provider_has_the_three_with_a_line_and_a_default(web):  # noqa: F811
    for name in ("gemini", "gemini_backup", "nemotron", "groq"):
        part = row(web, name)
        for key in ("timeout_seconds", "reasoning_effort", "max_tokens"):
            assert f'name="provider.{name}.{key}"' in part
        text = words(part)
        assert "steps without their own limit" in text and "How much it thinks first" in text and "Per answer, with thinking" in text
        assert 'placeholder="usual: 120"' in part and 'placeholder="the provider&#39;s own"' in part
    assert offered(row(web, "gemini"), "gemini") == ["", "low", "medium", "high"]
    assert "Model&#39;s own (medium)" in row(web, "gemini") and "Model&#39;s own<" in row(web, "nemotron")
    now = fields(web.get("/settings/providers").text)
    assert now["provider.gemini.timeout_seconds"] == ["180"] and now["provider.groq.max_tokens"] == ["6000"]
    assert now["provider.groq.reasoning_effort"] == "low" and now["provider.gemini.reasoning_effort"] == ""


def test_they_are_saved_emptied_and_leave_the_rest_alone(web, tmp_path):  # noqa: F811
    before = comments((tmp_path / "config.yaml").read_text(encoding="utf-8-sig"))
    assert "Saved" in send(web, "providers", **{"provider.gemini.reasoning_effort": "high", "provider.gemini.max_tokens": "8000",
                                                "provider.nemotron.timeout_seconds": "45"}).text
    p = load_config("config.yaml")["providers"]
    assert p["gemini"]["reasoning_effort"] == "high" and p["gemini"]["max_tokens"] == 8000 and p["nemotron"]["timeout_seconds"] == 45
    assert comments((tmp_path / "config.yaml").read_text(encoding="utf-8-sig")) == before
    assert "Saved" in send(web, "providers", **{"provider.gemini.reasoning_effort": "", "provider.gemini.max_tokens": "",
                                                "provider.nemotron.timeout_seconds": ""}).text
    p = load_config("config.yaml")["providers"]
    assert not {"reasoning_effort", "max_tokens"} & set(p["gemini"]) and "timeout_seconds" not in p["nemotron"]


@pytest.mark.parametrize("name,value,says", [
    ("gemini.reasoning_effort", "minimal", "low, medium or high"), ("gemini.reasoning_effort", "lots", "low, medium or high"),
    ("groq.max_tokens", "50", "from 1000"), ("groq.max_tokens", "many", "whole number"), ("groq.timeout_seconds", "0", "from 1")])
def test_a_value_that_does_not_fit_is_refused_beside_its_box(web, name, value, says):  # noqa: F811
    page = send(web, "providers", **{f"provider.{name}": value})
    said = re.search(rf'id="e-provider\.{re.escape(name)}">([^<]*)<', page.text)
    assert page.status_code == 400 and said and says in html.unescape(said.group(1))


def test_a_new_model_that_does_not_take_the_effort(web):  # noqa: F811
    page = send(web, "providers", **{"provider.groq.model": "qwen/qwen3-32b"})
    assert page.status_code == 400 and "none or default" in words(page.text)
    assert '<option value="none"' in re.search(r'<select name="provider\.groq\.reasoning_effort".*?</select>', page.text, re.S).group(0)
    assert "Saved" in send(web, "providers", **{"provider.groq.model": "qwen/qwen3-32b", "provider.groq.reasoning_effort": "none"}).text


def test_a_value_that_is_in_the_file_already_is_shown_and_kept(web, tmp_path):  # noqa: F811
    path = tmp_path / "config.yaml"
    path.write_text(path.read_text(encoding="utf-8-sig").replace("reasoning_effort: low ", "reasoning_effort: xhigh "), encoding="utf-8")
    assert "xhigh" in offered(row(web, "groq"), "groq") and "xhigh (not offered by this model)" in row(web, "groq")
    assert "Nothing was changed" in send(web, "providers").text


def test_a_provider_without_efforts_says_so(web, monkeypatch):  # noqa: F811
    page = send(web, "providers", **{"provider.groq.base_url": STRICT, "provider.groq.model": "example-model", "provider.groq.reasoning_effort": ""})
    sure = html.unescape(re.search(r'name="sure" value="([^"]*)"', page.text).group(1))
    web.post("/settings/providers", data={**fields(page.text), "sure": sure})
    assert offered(row(web, "groq"), "groq") == [""] and "ignores this setting" in words(row(web, "groq"))


# ------------------------------------------------------------------ what is sent

def test_openrouter_gets_an_effort_or_a_budget_never_both():
    p = {"base_url": ROUTER, "reasoning_max_tokens": 4000}
    assert llm.optional_settings(p) == {"extra_body": {"reasoning": {"max_tokens": 4000}}}
    assert llm.optional_settings({**p, "reasoning_effort": "high"}) == {"extra_body": {"reasoning": {"effort": "high"}}}
    assert llm.optional_settings({"base_url": GROQ, "reasoning_effort": "low", "max_tokens": 6000}) == \
        {"reasoning_effort": "low", "max_completion_tokens": 6000}


# ------------------------------------------------------------------ Test connection

class Client:
    def __init__(self, error=None, model="example/one"):
        self.error, self.asked = error, []
        self.models = SimpleNamespace(list=lambda: [SimpleNamespace(id=model)])
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def with_options(self, **kw):
        return self

    def get(self, path, **kw):
        return {}

    def create(self, **kw):
        self.asked.append(kw)
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[])


def refusal(text, status=400, cls=openai.BadRequestError):
    return cls(f"Error code: {status}", response=httpx.Response(status, request=httpx.Request("POST", "https://api.example.com")),
               body={"error": {"message": f"{text} {SECRET}"}})


def test(monkeypatch, error=None, **more):
    monkeypatch.setenv("RF_KEY_ONE", SECRET)
    client = Client(error)
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    ok, said = providers.test_connection({"name": "main", "base_url": GROQ, "model": "example/one", "api_key_env": "RF_KEY_ONE", **more})
    assert SECRET not in said
    return ok, said, client.asked


test.__test__ = False


def test_without_these_settings_no_answer_is_asked_for(monkeypatch):
    ok, said, asked = test(monkeypatch, timeout_seconds=60)
    assert ok and asked == [] and "Connected" in said


def test_with_them_a_one_word_answer_is_asked_for_with_nothing_of_yours(monkeypatch):
    ok, said, asked = test(monkeypatch, reasoning_effort="low", max_tokens=6000)
    assert ok and "accepts" in said and len(asked) == 1
    assert asked[0] == {"model": "example/one", "messages": [{"role": "user", "content": "Reply with the word OK."}],
                        "reasoning_effort": "low", "max_completion_tokens": 6000}


@pytest.mark.parametrize("error,says", [
    (refusal("Invalid reasoning_effort: xhigh."), 'does not accept the reasoning effort "xhigh"'),
    (refusal("Thinking level MINIMAL is not supported for this model."), 'does not accept the reasoning effort "xhigh"'),
    (refusal("max_completion_tokens must be less than or equal to 65536"), "does not accept 90000 as most tokens"),
    (refusal("Request too large", 413, openai.APIStatusError), "does not accept 90000 as most tokens"),
    (refusal("Something else"), 'refused a request with reasoning effort "xhigh" and most tokens 90000'),
    (refusal("bad", 422, openai.UnprocessableEntityError), "refused a request with"),
    (refusal("Rate limit", 429, openai.RateLimitError), "could not be checked"),
    (refusal("down", 503, openai.InternalServerError), "could not be checked"),
    (openai.APITimeoutError(httpx.Request("POST", "https://api.example.com")), "could not be checked")])
def test_a_refused_value_is_named(monkeypatch, error, says):
    ok, said, _ = test(monkeypatch, error, reasoning_effort="xhigh", max_tokens=90000)
    assert not ok and says in said and "key works" in said


def test_only_what_is_set_is_named(monkeypatch):
    _, said, _ = test(monkeypatch, refusal("Something else"), max_tokens=90000)
    assert "does not accept 90000 as most tokens" in said and "effort" not in said


def test_the_page_shows_it_and_says_when_tokens_are_used(web, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    client = Client(refusal("reasoning_effort is not valid"), "openai/gpt-oss-120b")
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    page = web.post("/settings/test", data={"provider": "groq"}).text
    assert 'does not accept the reasoning effort "low"' in words(page) and SECRET not in page
    assert "one-word answer" in words(page) and "few tokens" in words(page)
