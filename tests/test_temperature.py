"""A provider that refuses the temperature is asked once more without it, and that is remembered. One
OpenAI-compatible address always gets a strict JSON schema. Stand-in providers only: nothing is sent."""
from __future__ import annotations

import html
import json
import re
from types import SimpleNamespace

import httpx
import openai
import pytest
from test_llm_providers import ScriptedClient, cfg_with, no_sleep  # noqa: F401 (fixture)
from test_message_pages import site, write  # noqa: F401 (fixture)
from test_messages import MASTER, cfg, made_run  # noqa: F401 (fixture)
from test_settings_forms import fields, send, web, words  # noqa: F401 (fixture)

from resume_forge import cache, llm, providers, rules
from resume_forge.history import History
from resume_forge.llm import Chat, LLMError, may_vary

STRICT = "https://api.anthropic.com/v1/"
ASK = [{"role": "user", "content": "x"}]


def refuse(text, cls=openai.BadRequestError, status=400):
    return cls(f"Error code: {status}", response=httpx.Response(status, request=httpx.Request("POST", "https://example.invalid")),
               body={"error": {"message": text}})


class Picky(ScriptedClient):
    """Refuses a temperature, and for `strict` also anything but a strict JSON schema, like the strict address."""

    def __init__(self, text="`temperature` may only be set to 1 for this model.", strict=False, models=None, **kw):
        super().__init__(**kw)
        self.text, self.strict, self.models_ = text, strict, models

    def _create(self, **kw):
        if self.models_ is None or kw["model"] in self.models_:
            form = kw.get("response_format") or {}
            wrong = self.text if "temperature" in kw else ""
            if self.strict and not (form.get("type") == "json_schema" and form["json_schema"].get("strict") is True):
                wrong = "response_format: only json_schema with strict: true is supported"
            if wrong:
                self.calls.append(kw)
                raise refuse(wrong)
        return super()._create(**kw)


def chat(client, tmp_path, name="gemini", **over):
    return Chat(client, cfg_with(**{"temperature": 0, "seed": 42, "cache_dir": str(tmp_path / "cache"), "roles": {"tailoring": [name]}, **over}),
                str(tmp_path), "t")


def strict_chat(client, tmp_path, **over):
    p = {"strict": {"base_url": STRICT, "api_key_env": "RF_TEST_STRICT", "model": "example-model"}}
    return chat(client, tmp_path, "strict", providers=p, **over)


# ------------------------------------------------------------------ asked once more, and remembered

@pytest.mark.parametrize("text", ["`temperature` may only be set to 1 for this model.", "Unsupported parameter: 'temperature'",
                                  "Unsupported value: 'temperature' does not support 0 with this model. Only the default (1) value is supported.",
                                  'Invalid JSON payload received. Unknown name "temperature": Cannot find field.'])
def test_a_refused_temperature_is_sent_once_more_without_it(tmp_path, text):
    client = Picky(text)
    c = chat(client, tmp_path)
    assert json.loads(c.send(ASK)) == {"ok": True}
    assert ["temperature" in x for x in client.calls] == [True, False]
    assert all("seed" in x and "response_format" in x for x in client.calls)
    assert any("does not accept a temperature" in n and "may vary" in n for n in c.log[-1]["notes"])
    c.send([{"role": "user", "content": "y"}])
    assert len(client.calls) == 3 and "temperature" not in client.calls[-1]
    assert any("does not accept a temperature" in n for n in c.log[-1]["notes"])


def test_it_is_remembered_for_the_next_run_and_only_for_that_model(tmp_path):
    chat(Picky(), tmp_path).send(ASK)
    later = Picky()
    c = chat(later, tmp_path)                               # another run, also after starting the site again
    c.send([{"role": "user", "content": "y"}])
    assert ["temperature" in x for x in later.calls] == [False] and may_vary(c.log)
    other = ScriptedClient()
    c = chat(other, tmp_path, "gemini_backup")
    c.send(ASK)
    assert "temperature" in other.calls[0] and may_vary(c.log) == []
    kept = (tmp_path / "cache" / cache.REFUSED).read_text(encoding="utf-8")
    assert "gemini-3.8-flash" in kept and "RF_TEST" not in kept


def test_it_is_resent_only_once_and_not_remembered_when_that_fails_too(tmp_path):
    class Never(ScriptedClient):
        def _create(self, **kw):
            self.calls.append(kw)
            raise refuse("temperature: something is still wrong")
    client = Never()
    with pytest.raises(LLMError, match="rejected the request"):
        chat(client, tmp_path).send(ASK)
    assert ["temperature" in x for x in client.calls] == [True, False]
    assert not (tmp_path / "cache" / cache.REFUSED).exists()


@pytest.mark.parametrize("error", [refuse("Rate limit reached. Lower the temperature or try again", openai.RateLimitError, 429),
                                   refuse("temperature service is overloaded", openai.InternalServerError, 503),
                                   refuse("Failed to generate JSON (failed_generation). Try a lower temperature.")])
def test_a_busy_provider_is_not_a_refusal(tmp_path, monkeypatch, error):
    monkeypatch.setattr(llm, "BACKOFF", ())
    client = ScriptedClient(fail={"gemini-3.8-flash": error})
    with pytest.raises(LLMError):
        chat(client, tmp_path).send(ASK)
    assert all("temperature" in x for x in client.calls) and not (tmp_path / "cache" / cache.REFUSED).exists()


def test_seed_and_temperature_can_both_be_refused(tmp_path):
    class Both(Picky):
        def _create(self, **kw):
            if "seed" in kw:
                self.calls.append(kw)
                raise refuse("Unsupported parameter: 'seed'")
            return super()._create(**kw)
    client = Both()
    assert json.loads(chat(client, tmp_path).send(ASK)) == {"ok": True}
    assert len(client.calls) == 3 and not {"seed", "temperature"} & set(client.calls[-1])


def test_the_saved_answer_is_found_whatever_is_remembered(tmp_path):
    chat(Picky(), tmp_path, cache=True).send(ASK)
    for forget in (False, True):
        if forget:
            (tmp_path / "cache" / cache.REFUSED).unlink()
        client = Picky()
        c = chat(client, tmp_path, cache=True)
        c.send(ASK)
        assert client.calls == [] and c.log[-1]["cached"]


def test_deleting_all_saved_answers_forgets_it(tmp_path):
    chat(Picky(), tmp_path, cache=True).send(ASK)
    root = tmp_path / "cache"
    assert cache.count_entries(root) == 1 and cache.clear(root, "critic") == 0 and (root / cache.REFUSED).exists()
    assert cache.clear(root) == 1 and not root.exists()


def test_a_damaged_or_locked_note_stops_nothing(tmp_path, monkeypatch):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / cache.REFUSED).write_text("{not json", encoding="utf-8")
    assert json.loads(chat(Picky(), tmp_path).send(ASK)) == {"ok": True}
    monkeypatch.setattr(cache.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("in use")))
    assert json.loads(chat(Picky(), tmp_path, "gemini_backup").send(ASK)) == {"ok": True}


# ------------------------------------------------------------------ the strict address

def test_the_strict_address_gets_a_strict_schema_and_no_effort(tmp_path):
    client = Picky(strict=True)
    c = strict_chat(client, tmp_path)
    c.providers[0]["reasoning_effort"] = "high"
    assert json.loads(c.send(ASK)) == {"ok": True}
    assert len(client.calls) == 2
    for x in client.calls:
        assert x["response_format"]["type"] == "json_schema" and x["response_format"]["json_schema"]["strict"] is True
        assert "reasoning_effort" not in x


def test_the_strict_address_is_never_asked_without_the_schema(tmp_path):
    class NoSchema(ScriptedClient):
        def _create(self, **kw):
            self.calls.append(kw)
            raise refuse("response_format json_schema is not supported by this model")
    client = NoSchema()
    with pytest.raises(LLMError, match="answer format"):
        strict_chat(client, tmp_path).send(ASK)
    assert len(client.calls) == 1 and "response_format" in client.calls[0]


def test_every_schema_follows_the_strict_rules():
    """The strict address refuses open objects and most limits; a value that may be left out is not strict elsewhere either."""
    fine = {"type", "properties", "required", "additionalProperties", "items", "enum"}

    def walk(s):
        assert set(s) <= fine, set(s) - fine
        if s["type"] == "object":
            assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
            [walk(x) for x in s["properties"].values()]
        if "items" in s:
            walk(s["items"])
    names = [n for n in vars(rules) if n.endswith("_SCHEMA")]
    assert len(names) >= 6
    for n in names:
        walk(getattr(rules, n))


def test_the_form_marks_what_this_address_ignores(web):  # noqa: F811
    page = send(web, "providers", **{"provider.groq.base_url": STRICT, "provider.groq.model": "example-model"})
    sure = html.unescape(re.search(r'name="sure" value="([^"]*)"', page.text).group(1))
    assert "Saved" in web.post("/settings/providers", data={**fields(page.text), "sure": sure}).text     # its effort may stay in the file
    text = web.get("/settings/providers").text
    row = {n: re.search(rf"<legend>{n}</legend>.*?</fieldset>", text, re.S).group(0) for n in ("groq", "gemini")}
    options = re.findall(r"<option[^>]*>([^<]*)<", re.search(r'<select name="provider\.groq\.reasoning_effort".*?</select>', row["groq"], re.S).group(0))
    assert options == ["Ignored by this provider", "low (ignored)"]
    assert "This provider ignores the seed and the reasoning effort" in words(row["groq"]) and "ignores" not in words(row["gemini"])


def test_test_connection_with_the_strict_address(monkeypatch):
    monkeypatch.setenv("RF_TEST_STRICT", "a-made-up-value")
    seen = []
    client = SimpleNamespace(with_options=lambda **k: client, models=SimpleNamespace(
        list=lambda **kw: seen.append(kw) or [SimpleNamespace(id="example-model")]))
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    p = {"name": "c", "base_url": STRICT, "model": "example-model", "api_key_env": "RF_TEST_STRICT", "reasoning_effort": "high"}
    assert providers.test_connection(p) == (True, "Connected. The key works and the model is there.")      # no tokens for what is ignored
    assert "anthropic-version" in seen[0]["extra_headers"]


# ------------------------------------------------------------------ the pages

def log(provider="writer", step="tailoring", **more):
    return {"step": step, "call": 1, "name": "x", "provider": provider, "model": f"{provider}-model", "failed": [], "notes": [], "cached": False, **more}


def test_each_provider_is_named_once():
    rows = [log(no_temperature=True), log(no_temperature=True), log("other"), log("third", "improve", no_temperature=True)]
    assert may_vary(rows) == ["writer (writer-model)", "third (third-model)"] and may_vary(None) == may_vary([None, {}]) == []


def test_the_run_page_says_that_the_wording_may_vary(site, cfg):  # noqa: F811
    page = site[0]
    assert "wording may vary" not in page.get("/runs/1").text.lower()
    r = made_run()
    h = History(cfg["history_file"])
    try:
        rid = h.record_run(master=MASTER, jd_raw=r["jd_raw"], company="A", role="B", requirements=r["requirements"], plan={**r["plan"], "header_links": []},
                           status="verified", scores={}, providers=[log("<b>writer", no_temperature=True), log("other")])
    finally:
        h.close()
    text = page.get(f"/runs/{rid}").text
    assert "Wording may vary" in text and "&lt;b&gt;writer" in text and "<b>writer" not in text and "other-model" not in text


def test_a_message_says_it_too_and_so_does_its_run(site, monkeypatch):  # noqa: F811
    page, ai = site
    make = ai.chat.completions.create

    def create(**kw):
        if "temperature" in kw:
            raise refuse("temperature is not supported")
        return make(**kw)
    ai.chat.completions.create = create
    url = write(page)
    assert "Wording may vary" in page.get(url).text and "Wording may vary" in page.get("/runs/1").text


def test_the_improvement_step_is_recorded_with_the_run(monkeypatch, tmp_path):
    from resume_forge import improve, pipeline
    ask = lambda payload: {}                                            # noqa: E731
    ask.chat = SimpleNamespace(log=[log("fourth", "improve"), log("third", "improve", no_temperature=True)])
    monkeypatch.setattr(improve, "make_ask", lambda *a, **k: ask)
    monkeypatch.setattr(improve, "improve", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(improve, "PlanScorer", type("S", (), {"__init__": lambda self, *a: None}))
    monkeypatch.setattr(pipeline, "missing_terms", lambda card: [])
    ai = SimpleNamespace(job=None, provider_log=[log()], jd_match=None)
    fit = SimpleNamespace(pages=1, settings=None, plan={}, pdf=None, docx=None)
    pipeline.run_improve(fit, [], SimpleNamespace(ats=None, match=None), {}, ai, {"max_pages": 2, "logs_dir": str(tmp_path)}, None, "n", stamp="t", notes=[])
    assert may_vary(ai.provider_log) == ["third (third-model)"] and len(ai.provider_log) == 2      # the rest is not kept, as before
