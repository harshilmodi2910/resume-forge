"""The AI calls (spec 5), through any OpenAI-compatible provider with the openai package.

Providers are named in config.yaml under llm.providers, and each step (llm.roles: extraction,
tailoring, critic) has an ordered list of them: the first is the main provider, the rest are
fallbacks, used on rate limits, server errors, timeouts, connection errors and refusals (spec 5.4).
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time

from .agents import Toolbox
from .efforts import is_strict_address
from .progress import say
from .privacy import hide_keys, log_exchange, without_keys
from .cache import cache_from_cfg, refused_temperature, remember_refused, request_key
from .rules import PROMPT_VERSION, RESPONSE_SCHEMA

BACKOFF = (5, 15, 45)
AGENT_WAIT = 65             # seconds an agent waits at most for a rate limit in the middle of its task: most limits are per minute
AGENT_WAITS = 2             # times in one task
FAILS_IN_A_ROW = 2          # after this many a provider is skipped, in every step ...
SKIP_SECONDS = 600          # ... for this long
PAID, NO_MODEL, KEY = "Needs a paid plan", "Model not found", "Key refused"
REFUSED = {402: PAID, 404: NO_MODEL}        # the next provider is asked
FOR_GOOD = (PAID, KEY)                      # not asked again until Test connection gets an answer
ROLES = ("extraction", "tailoring", "critic", "improve", "messages")
LIKE_TAILORING = ("improve", "messages")      # these use the tailoring providers and limit unless set
# Settings a provider may override; anything not set comes from the llm: block.
PROVIDER_KEYS = ("base_url", "model", "api_key_env", "temperature", "seed", "reasoning",
                 "reasoning_max_tokens", "timeout_seconds", "max_tokens", "reasoning_effort")
DEFAULT_TEMPERATURE = 0      # same input, same output (v2 plan, section 3)
DEFAULT_SEED = 42
DEFAULT_TIMEOUT = 120        # seconds
IDENTITY_KEYS = ("base_url", "model", "api_key_env")


class LLMError(Exception):
    pass


# A feature is marked unsupported only on a clear "unsupported parameter" error that names it.
SCHEMA_WORDS = ("response_format", "json_schema", "structured output")
SEED_WORDS = ("seed",)
TOOL_WORDS = ("tool", "function call", "function_call", "functiondeclaration", "function_declaration")
_TEMPERATURE = re.compile(r"\btemperature\b")
_UNSUPPORTED = re.compile(r"unsupported|not supported|does not support|doesn't support|not available for this "
                          r"model|unknown (?:name|field|parameter|argument)|unrecognized (?:request )?"
                          r"(?:argument|parameter|field)|cannot find field|extra (?:inputs|fields) are not permitted"
                          r"|unexpected (?:keyword|field|parameter|argument)|is not allowed", re.I)
# A 400 or 403 that is about the key: Gemini says "API key not valid" with a 400. Only these words count, because most are about the request.
_BAD_KEY = re.compile(r"api[ _-]?key\b[^.]{0,30}\b(?:not valid|invalid|expired|leaked|revoked|disabled)|api_key_invalid"
                      r"|\b(?:invalid|incorrect|expired) api[ _-]?key\b")
# Rate limits, quotas, overload and failed generations: never a feature refusal, whatever
# else their message names.
_NOT_REFUSAL = re.compile(r"rate.?limit|too many requests|quota|tokens per minute|requests per minute|\btpm\b"
                          r"|\brpm\b|overloaded|temporarily|try again|timed? ?out|request too large"
                          r"|json_validate_failed|failed_generation|failed to (?:generate|validate)", re.I)


def _error_text(e) -> str:
    return (str(e) + " " + json.dumps(getattr(e, "body", None), default=str)).lower()


def key_refused(e) -> bool:
    """Whether the provider refused the key, and not what was sent."""
    status, msg = getattr(e, "status_code", None), _error_text(e)
    return status == 401 or status in (400, 403) and not _not_a_refusal(msg) and bool(_BAD_KEY.search(msg))


def _named(p: dict, reason: str) -> str:
    """The reason, with the variable that holds the key when it is about the key."""
    return f"{reason} ({p['api_key_env']})" if reason == KEY else reason


def _not_a_refusal(msg: str) -> bool:
    return bool(_NOT_REFUSAL.search(msg))


def _unsupported(msg: str, words: tuple[str, ...]) -> bool:
    return bool(_UNSUPPORTED.search(msg)) and any(w in msg for w in words)


class _Retryable(Exception):
    """A rate limit or server-side failure: try the next provider. wait: the seconds after which it wants to be asked again."""

    wait: float | None = None


class _Refused(_Retryable):
    """This provider will not do this work (REFUSED, or its key): the next one is asked, and waiting does not help."""


class Skips:
    """The providers that keep failing, for all steps and runs of this program. Kept by address and model, and a refused
    key by address and key: it is refused for every model.

    One that failed twice in a row is skipped for 10 minutes. After that one more failure is enough to skip it
    again; an answer clears it. A reason (REFUSED, KEY) stays until the provider gives an answer."""

    def __init__(self):
        self._reasons: dict[str, str] = {}
        self._lock = threading.Lock()
        self._fails: dict[str, int] = {}
        self._until: dict[str, float] = {}

    def left(self, p: dict) -> float:
        """The seconds this provider is still skipped, or 0."""
        with self._lock:
            return max(0.0, self._until.get(_model_at(p), 0.0) - time.monotonic())

    def failed(self, p: dict) -> bool:
        """Counts a failure. True when the provider is skipped from now on."""
        at = _model_at(p)
        with self._lock:
            self._fails[at] = self._fails.get(at, 0) + 1
            if self._fails[at] < FAILS_IN_A_ROW:
                return False
            self._until[at] = time.monotonic() + SKIP_SECONDS
            return True

    def answered(self, p: dict) -> None:
        with self._lock:
            self._fails.pop(_model_at(p), None)
            self._until.pop(_model_at(p), None)

    def refused(self, p: dict, reason: str) -> None:
        with self._lock:
            self._reasons[_key_at(p) if reason == KEY else _model_at(p)] = reason

    def reason(self, p: dict) -> str:
        with self._lock:
            return self._reasons.get(_key_at(p)) or self._reasons.get(_model_at(p), "")

    def works(self, p: dict) -> None:
        with self._lock:
            self._reasons.pop(_model_at(p), None)
            self._reasons.pop(_key_at(p), None)

    def clear(self) -> None:
        with self._lock:
            self._reasons.clear()
            self._fails.clear()
            self._until.clear()


SKIPS = Skips()


class _NoTools(Exception):
    """This provider or model can't work with tools: it gets the task as one request."""


class _TooLarge(Exception):
    """An agent's task no longer fits in one request to this provider."""


def resolve_providers(cfg: dict) -> tuple[dict, dict]:
    """Return ({name: full provider settings}, {role: [names]}).

    With no llm.providers in the config, the flat llm settings become one provider named
    "default" used by every role, so older configs keep working."""
    raw = cfg.get("providers") or {}
    if not raw:
        raw = {"default": {"base_url": cfg.get("base_url"), "model": cfg.get("model"),
                           "api_key_env": cfg.get("api_key_env") or "OPENROUTER_API_KEY"}}
    providers = {}
    for name, p in raw.items():
        p = dict(p or {})
        # base_url, model and api_key_env belong to the provider; the rest default to llm:.
        full = {k: p.get(k) if k in IDENTITY_KEYS else p.get(k, cfg.get(k)) for k in PROVIDER_KEYS}
        full["name"] = str(name)
        for k in IDENTITY_KEYS:
            if not full.get(k):
                raise LLMError(f"llm.providers.{name} in config.yaml needs a {k}.")
        if "api_key" in p:
            raise LLMError(f"llm.providers.{name} must not contain an API key. Use api_key_env.")
        providers[str(name)] = full
    roles_cfg = cfg.get("roles") or {}
    roles = {}
    for role in ROLES:
        names = roles_cfg.get(role)
        if names is None and role in LIKE_TAILORING:
            names = roles.get("tailoring")
        if names is None:
            names = list(providers)[:1]     # a step with no list uses the first provider
        if isinstance(names, str):
            names = [names]
        names = [str(n) for n in names]
        unknown = [n for n in names if n not in providers]
        if unknown:
            raise LLMError(f"llm.roles.{role} names unknown provider(s): {', '.join(unknown)}.")
        if not names:
            raise LLMError(f"llm.roles.{role} in config.yaml is empty.")
        roles[role] = names
    for role in roles_cfg:
        if role not in ROLES:
            raise LLMError(f"llm.roles.{role} is not a step. Steps: {', '.join(ROLES)}.")
    step_limits(cfg)
    return providers, roles


def step_limits(cfg: dict) -> dict[str, float]:
    """llm.step_timeout_seconds: how long one provider may take in a step before the next one is
    asked. It replaces the providers' own timeout_seconds in that step."""
    raw = cfg.get("step_timeout_seconds") or {}
    if not isinstance(raw, dict):
        raise LLMError("llm.step_timeout_seconds in config.yaml must list steps, such as extraction: 90.")
    for step, n in raw.items():
        if step not in ROLES:
            raise LLMError(f"llm.step_timeout_seconds.{step} is not a step. Steps: {', '.join(ROLES)}.")
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n <= 0:
            raise LLMError(f"llm.step_timeout_seconds.{step} must be a number of seconds above 0, not {n!r}.")
    limits = dict(raw)
    if "tailoring" in limits:
        for step in LIKE_TAILORING:
            limits.setdefault(step, limits["tailoring"])
    return limits


def chain(cfg: dict, role: str) -> list[dict]:
    providers, roles = resolve_providers(cfg)
    limit = step_limits(cfg).get(role)
    return [dict(providers[n], **({"timeout_seconds": limit} if limit else {})) for n in roles[role]]


def _within(seconds: float, call):
    """call(), or TimeoutError once the whole wait passes the limit. The client's own timeout only
    limits each silence, so a server that keeps the line open could otherwise hold a step for long."""
    done: queue.Queue = queue.Queue()

    def work():
        try:
            done.put((call(), None))
        except BaseException as e:      # noqa: BLE001 (handed to the caller)
            done.put((None, e))
    threading.Thread(target=work, daemon=True).start()
    try:
        answer, error = done.get(timeout=seconds)
    except queue.Empty:
        raise TimeoutError from None
    if error is not None:
        raise error
    return answer


def key_present(provider: dict) -> bool:
    """True when the provider's key variable is set. The value itself is never read out."""
    return bool(os.environ.get(provider["api_key_env"]))


def check_keys(cfg: dict, roles: list[str]) -> list[str]:
    """Stop if a step has no provider with a key set; return notes for skipped providers."""
    notes = []
    for role in roles:
        provs = chain(cfg, role)
        if not any(key_present(p) for p in provs):
            envs = sorted({p["api_key_env"] for p in provs})
            raise LLMError(f"No API key is set for the {role} step. Set "
                           f"{' or '.join(envs)} and run again.")
        for p in provs:
            if not key_present(p):
                note = f"{p['api_key_env']} is not set; provider {p['name']} will be skipped."
                if note not in notes:
                    notes.append(note)
    return notes


def make_client(provider: dict):
    env = provider["api_key_env"]
    key = os.environ.get(env)
    if not key:
        raise LLMError(f"The environment variable {env} is not set (provider {provider['name']}).")
    from openai import OpenAI
    return OpenAI(base_url=provider["base_url"], api_key=key,
                  timeout=float(provider.get("timeout_seconds") or DEFAULT_TIMEOUT), max_retries=0)


def bare_model(name) -> str:
    """A model without its maker and plan, so that it is the same one at every provider:
    openai/gpt-oss-120b:free is gpt-oss-120b."""
    return str(name or "").lower().rsplit("/", 1)[-1].split(":")[0]


def _model_at(p: dict) -> str:
    return f"{str(p['base_url']).rstrip('/')} {p['model']}"


def _key_at(p: dict) -> str:
    return f"{str(p['base_url']).rstrip('/')} key {p.get('api_key_env')}"


def may_vary(log: list[dict] | None) -> list[str]:
    """The providers that answered without a temperature: the same request can give other words."""
    return list(dict.fromkeys(f"{c['provider']} ({c['model']})" for c in log or [] if c and c.get("no_temperature")))


def optional_settings(p: dict) -> dict:
    """What a request carries only when it is set, for a run and for Test connection alike."""
    kw, effort = {}, "" if is_strict_address(p["base_url"]) else str(p.get("reasoning_effort") or "")       # this address ignores it
    # Groq's gpt-oss default output cap can be spent on reasoning alone, leaving an empty answer.
    if p.get("max_tokens"):
        kw["max_completion_tokens"] = int(p["max_tokens"])
    # The reasoning field is OpenRouter's, and takes an effort or a number of tokens, not both.
    if "openrouter.ai" not in str(p["base_url"]):
        return kw | ({"reasoning_effort": effort} if effort else {})
    if effort:
        kw["extra_body"] = {"reasoning": {"effort": effort}}
    elif _on(p.get("reasoning", "on")):
        kw["extra_body"] = {"reasoning": {"max_tokens": int(p.get("reasoning_max_tokens") or 4000)}}
    return kw


def parse_json(text: str | None) -> dict:
    if not text:
        raise ValueError("empty reply")
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(t[start:end + 1])


def _on(v) -> bool:
    return str(v).lower() in ("on", "true", "yes", "1")


class Chat:
    """The calls for one step (role). Each send tries the role's providers in order and
    records which one answered, for the report.

    client: a ready client used for every provider (tests), or None to make one per
    provider from its base_url and key variable.
    not_models: models that are never asked here, whatever provider has them."""

    def __init__(self, client, cfg: dict, logs_dir: str, stamp: str, role: str = "tailoring", not_models=()):
        self.cfg = cfg
        self.role = role
        out = {bare_model(m) for m in not_models}
        self.providers = [p for p in chain(cfg, role) if bare_model(p["model"]) not in out]
        self.left_out = [p["name"] for p in chain(cfg, role) if bare_model(p["model"]) in out]
        self.logs_dir = logs_dir
        self.stamp = stamp
        self._shared = client
        self._clients: dict[str, object] = {}
        self.no_schema: set[str] = set()     # providers that refused response_format
        self.no_seed: set[str] = set()       # providers that refused the seed
        self.no_tools: set[str] = set()      # providers that can't work as an agent
        # Providers that refused a temperature, in this run or an earlier one. Kept by address and model.
        self._cache_dir = cfg.get("cache_dir") or "cache"
        refused = refused_temperature(self._cache_dir)
        self.no_temperature = {p["name"] for p in self.providers if _model_at(p) in refused}
        self.calls = 0
        self.log: list[dict] = []            # one entry per send: who answered, who failed
        self.cache = cache_from_cfg(cfg, role)   # M4: answers on disk (None when off)
        self._saved_as = ""                      # a name for the saved answer (see send)
        self._picked = cfg.get("picked_steps") or []

    def _client(self, p: dict):
        if self._shared is not None:
            return self._shared
        if p["name"] not in self._clients:
            self._clients[p["name"]] = make_client(p)
        return self._clients[p["name"]]

    def _kwargs(self, p, messages, schema, name, box: Toolbox | None = None):
        temp = p.get("temperature")
        kw = {"model": p["model"], "messages": messages}
        if p["name"] not in self.no_temperature:
            kw["temperature"] = float(temp) if temp is not None else DEFAULT_TEMPERATURE
        seed = p.get("seed", DEFAULT_SEED)
        if seed is not None and p["name"] not in self.no_seed:
            kw["seed"] = int(seed)
        if box is not None:                 # the answer format is the schema of submit
            kw["tools"] = box.specs()
        elif p["name"] not in self.no_schema:
            kw["response_format"] = {"type": "json_schema", "json_schema": {
                "name": name, "strict": True, "schema": schema}}
        return kw | optional_settings(p)

    def send(self, messages: list[dict], schema: dict = RESPONSE_SCHEMA, name: str = "tailored_resume",
             saved_as: str = "", box: Toolbox | None = None) -> str:
        """box: the task is given to an agent with these tools (agents.py), and this returns its final answer.

        Try each provider in order. Rate limits and server errors move on to the next one;
        when all have failed, wait (5s, 15s, 45s) and go round again, then stop (spec 5.4).
        saved_as: the answer is saved under this name and found by it, whoever is asked now."""
        messages = without_keys(messages)           # the last check: whatever was missed before is not sent
        self.calls += 1
        entry = {"step": self.role, "call": self.calls, "name": name, "provider": None,
                 "model": None, "failed": [], "notes": [], "cached": False,
                 "requests": 0, "seconds": 0.0, "tokens_in": 0, "tokens_out": 0}
        self.log.append(entry)
        entry["notes"] += [f"{name} was left out, because its model wrote the draft" for name in self.left_out]
        usable = [p for p in self.providers if self._shared is not None or key_present(p)]
        if not usable:
            raise LLMError(f"No provider for the {self.role} step has an API key set.")
        self._saved_as = saved_as
        hit = self._from_cache(usable, messages, schema, name, box)
        if hit is not None:
            p, content, when = hit
            if saved_as:
                entry["saved"] = when
            entry["provider"], entry["model"], entry["cached"] = p["name"], p["model"], True
            say(f"  Answered from cache ({p['name']}, {p['model']})")
            log_exchange(self.logs_dir, f"call{self.calls}_{name}_{p['name']}_cache_hit",
                         {"step": self.role, "provider": p["name"], "model": p["model"]}, self.stamp)
            return content
        never = {p["name"]: _named(p, SKIPS.reason(p)) for p in usable if SKIPS.reason(p) in FOR_GOOD}
        for name, reason in never.items():
            say(f"  {name} is not asked: {reason}")
            entry["notes"].append(f"{name} was not asked: {reason}")
        gone = set(never)
        for wait in (0, *BACKOFF):
            if not (open_ := [p for p in usable if p["name"] not in gone]):
                break
            if wait:
                say(f"  All {self.role} providers failed; retrying in {wait}s")
                time.sleep(wait)
            for p in (asked := self._not_skipped(open_, entry)):
                if p["name"] in gone:           # its key was just refused to another one
                    continue
                try:                    # after a round in which nobody could finish as an agent, one request is asked for: it needs less
                    content = self._send_one(p, messages, schema, name, entry) if box is None or wait else \
                        self._work_one(p, messages, schema, name, entry, box)
                except _Retryable as e:
                    if isinstance(e, _Refused):
                        gone |= {p["name"], *(x["name"] for x in usable if SKIPS.reason(x) == KEY)}
                    entry["failed"].append(f"{p['name']} ({p['model']}): {e}")
                    nxt = next((x["name"] for x in asked[asked.index(p) + 1:] if x["name"] not in gone), "")
                    to = f"trying {nxt}" if nxt else "no more fallbacks"
                    say(f"  {p['name']} ({p['model']}) failed: {e}; {to}")
                    if SKIPS.failed(p):
                        say(f"  {p['name']} keeps failing, so it is skipped for {SKIP_SECONDS // 60} minutes while another provider can be asked.")
                    continue
                SKIPS.answered(p)
                entry["provider"], entry["model"] = p["name"], p["model"]
                return content
        why = [f"{name}: {reason}" for name, reason in never.items()] + entry["failed"][-len(usable):]
        raise LLMError(f"Every {self.role} provider kept failing ({'; '.join(why)}). "
                       f"Stopped; no resume was built.")

    @staticmethod
    def _key_refused(p: dict) -> _Refused:
        SKIPS.refused(p, KEY)
        return _Refused(_named(p, KEY))

    def _not_skipped(self, usable: list[dict], entry: dict) -> list[dict]:
        """The providers to ask in this round. When all of them keep failing, all are asked: a step never
        stops without having tried."""
        left = {p["name"]: SKIPS.left(p) for p in usable}
        if all(left.values()):
            return usable
        for name, seconds in left.items():
            if seconds and not any(n.startswith(f"{name} was skipped") for n in entry["notes"]):
                say(f"  {name} keeps failing; skipped for {max(1, round(seconds / 60))} more min")
                entry["notes"].append(f"{name} was skipped, because it failed {FAILS_IN_A_ROW} times or more in a row")
        return [p for p in usable if not left[p["name"]]]

    def _key(self, p: dict, kw: dict) -> str:
        return request_key(self.role, p["base_url"], kw, PROMPT_VERSION)

    def _from_cache(self, usable, messages, schema, name, box=None):
        """The first provider in the chain with a cached answer to this exact request. The
        request without the seed or the temperature is tried too: a provider that refused
        one had its answer saved under that request."""
        if self.cache is None or not self.cache.read:
            return None
        if self._saved_as:
            data = self.cache.get(self.role, self._saved_as)
            # a provider you picked for this run is asked, unless the saved answer is its own
            if data is not None and (self.role not in self._picked or data.get("provider") in [p["name"] for p in usable]):
                return {"name": data.get("provider") or "?", "model": data.get("model") or "?"}, data["content"], data.get("saved", "")
        for p in usable:
            kw = self._first(p, messages, schema, name, box)
            variants = [{k: v for k, v in kw.items() if k not in out} for out in ((), ("seed",), ("temperature",), ("seed", "temperature"))
                        if all(k in kw for k in out)]
            for v in variants:
                data = self.cache.get(self.role, self._key(p, v))
                if data is not None:
                    if self._saved_as:          # saved before answers had names: from now on it has one
                        self.cache.put(self.role, self._saved_as, data["content"], p["name"], p["model"],
                                       data.get("prompt_version", ""), data.get("saved"))
                    return p, data["content"], data.get("saved", "")
        return None

    def _save(self, p, kw, content, finish_reason) -> None:
        """Only answers that ended normally and parse as JSON are kept."""
        if self.cache is None or finish_reason != "stop" or not content:
            return
        try:
            parse_json(content)
        except (ValueError, TypeError):
            return
        self.cache.put(self.role, self._saved_as or self._key(p, kw), content, p["name"], p["model"], PROMPT_VERSION)

    def _send_one(self, p, messages, schema, name, entry) -> str:
        kw, choice = self._request(p, messages, schema, name, entry)
        content = choice.message.content if choice else None
        self._save(p, kw, content, getattr(choice, "finish_reason", None))
        return content or ""

    def _first(self, p, messages, schema, name, box) -> dict:
        """The first request of a task. An agent's final answer is saved under it."""
        return self._kwargs(p, messages if box is None else _with_guide(messages, box), schema, name, box)

    def _work_one(self, p, messages, schema, name, entry, box: Toolbox) -> str:
        """One provider does the task as an agent. A model that can't use tools gets it as one request, so no
        provider is lost. If the provider fails after an answer was handed in, the best one so far is used."""
        done = self._agent(p, messages, schema, name, entry, box.fresh()) if p["name"] not in self.no_tools else None
        if done is None:
            say(f"  {p['name']} did not finish with the tools; asking for the answer in one request.")
            entry["agent"] = {"finished": False}
            content = self._send_one(p, messages, schema, name, entry)
        else:
            content = done
        self._save(p, self._first(p, messages, schema, name, box), content, "stop")
        return content

    def _agent(self, p, messages, schema, name, entry, box: Toolbox) -> str | None:
        talk = _with_guide(messages, box)

        def best(why: str) -> str | None:
            if box.best is None:
                return None
            entry["agent"] = {"finished": True, "turns": turn, "tools": dict(box.used), "handed_in": box.submitted,
                              "open_problems": len(box.best_problems), "ended": why}
            return json.dumps(box.best, ensure_ascii=False)

        waits = 0
        for turn in range(1, box.turns + 1):
            try:
                while True:
                    try:
                        _, choice = self._request(p, talk, schema, name, entry, box, turn)
                        break
                    except _Retryable as e:         # its work so far is worth a short wait, a first request is not
                        if turn == 1 or e.wait is None or e.wait > AGENT_WAIT or waits >= AGENT_WAITS:
                            raise
                        waits += 1
                        say(f"  {p['name']} is at its rate limit; the agent goes on in {e.wait:g}s")
                        time.sleep(e.wait)
            except _NoTools:
                self.no_tools.add(p["name"])
                entry["notes"].append(f"{p['name']} does not work with tools; asked in one request")
                return None
            except _TooLarge:                   # with no answer yet, one request is asked for: it is smaller
                return best("too large for the provider")
            except _Retryable:
                if box.best is None:
                    raise
                return best("provider failed")
            message = choice.message if choice else None
            calls = getattr(message, "tool_calls", None) or []
            content = getattr(message, "content", None) or ""
            if not calls:
                try:                            # it wrote the answer as text
                    data = parse_json(content)
                    if turn > 1 and not box.private(content):       # it can use tools, so this is handed in like any answer
                        result, over = box.call("submit", json.dumps(data))
                        say(f"  Agent turn {turn}: answered as text" + (f"; {len(box.best_problems)} check(s) still fail" if box.best_problems else ""))
                        if over:
                            return best("all checks passed" if not box.best_problems else "no more tries")
                        talk += [{"role": "assistant", "content": content}, {"role": "user", "content": result}]
                        continue
                    # a model that ignores the tools: taken as it is, and checked later as always
                    entry["agent"] = {"finished": True, "turns": turn, "tools": dict(box.used), "handed_in": box.submitted,
                                      "open_problems": None, "ended": "answered as text"}
                    return json.dumps(data, ensure_ascii=False)
                except (ValueError, TypeError):
                    if turn > 1 or not content:
                        return best("stopped using tools")
                    talk += [{"role": "assistant", "content": content},
                             {"role": "user", "content": "Use the tools, and hand in the answer with submit."}]
                    continue
            if any(box.private(c.function.arguments or "") for c in calls):      # never sent back, whoever wrote it
                return best("a private detail in its text")
            talk.append(_said(message, calls))
            finished = False
            for c in calls:
                result, over = box.call(c.function.name, c.function.arguments)
                finished = finished or over
                talk.append({"role": "tool", "tool_call_id": c.id, "content": result})
            say(f"  Agent turn {turn}: " + ", ".join(c.function.name for c in calls)
                + (f"; {len(box.best_problems)} check(s) still fail" if box.best_problems and any(
                    c.function.name in ("submit", "fix_bullets") for c in calls) else ""))
            if finished:
                return best("all checks passed" if not box.best_problems else "no more tries")
        return best("no more turns")

    def _request(self, p, messages, schema, name, entry, box: Toolbox | None = None, turn: int = 0):
        """One request to one provider: (what was sent, its choice). The features a provider refuses are left out."""
        import openai

        messages = without_keys(messages)
        tag = f"call{self.calls}_{name}_{p['name']}" + (f"_turn{turn}" if turn else "")
        refused_now = False
        while True:
            log_exchange(self.logs_dir, f"{tag}_request", {
                "step": self.role, "provider": p["name"], "model": p["model"], "base_url": p["base_url"],
                "temperature": None if p["name"] in self.no_temperature else p.get("temperature"), "seed": None if p["name"] in self.no_seed else p.get("seed"),
                "structured_output": p["name"] not in self.no_schema, "tools": [t["function"]["name"] for t in box.specs()] if box else [],
                "messages": messages}, self.stamp)
            kw = self._kwargs(p, messages, schema, name, box)
            started = time.monotonic()
            client, limit = self._client(p), float(p.get("timeout_seconds") or DEFAULT_TIMEOUT)
            try:
                resp = _within(limit, lambda: client.chat.completions.create(**kw))
            except (TimeoutError, openai.APITimeoutError):
                raise _Retryable(f"no answer within {limit:g} seconds") from None
            except openai.BadRequestError as e:
                # Some providers (Gemini) say only "Error code: 400"; the reason is in the body.
                msg = _error_text(e)
                if key_refused(e):
                    raise self._key_refused(p) from None
                if box and (_unsupported(msg, TOOL_WORDS) or "tool_use_failed" in msg or "failed to call a function" in msg):
                    raise _NoTools from None
                if _not_a_refusal(msg):          # rate limit or failed generation sent as a 400
                    raise _Retryable(f"HTTP 400: {_short(e)}") from None
                if p["name"] not in self.no_seed and _unsupported(msg, SEED_WORDS):
                    note = f"{p['name']} does not accept a seed; sent without one, so its output may vary"
                    say(f"  {note}.")
                    self.no_seed.add(p["name"])
                    entry["notes"].append(note)
                    continue
                if p["name"] not in self.no_temperature and _TEMPERATURE.search(msg):
                    say(f"  {p['name']} does not accept a temperature; asking once more without it.")
                    self.no_temperature.add(p["name"])
                    refused_now = True
                    continue
                if is_strict_address(p["base_url"]) and _unsupported(msg, SCHEMA_WORDS):       # never asked without it
                    raise LLMError(f"{p['name']} refused the answer format (a strict JSON schema), which is always sent to this address: {_short(e)}") from None
                if p["name"] not in self.no_schema and _unsupported(msg, SCHEMA_WORDS):
                    say(f"  {p['name']} does not accept response_format; asking for plain JSON instead.")
                    self.no_schema.add(p["name"])
                    entry["notes"].append(f"{p['name']} does not accept response_format; asked for plain JSON")
                    continue
                raise LLMError(f"{p['name']} rejected the request: {_short(e)}") from None
            except openai.AuthenticationError:
                raise self._key_refused(p) from None
            except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError) as e:
                failed = _Retryable(type(e).__name__)
                if isinstance(e, openai.RateLimitError):
                    failed.wait = _wait_asked(e)
                raise failed from None
            except openai.APIStatusError as e:
                # A 413 (request bigger than the provider's limit) is not retried: the same request
                # can never fit. It stops this call, and marks no feature.
                if box and e.status_code == 404 and "tool" in _error_text(e):         # OpenRouter: no endpoint has tools
                    raise _NoTools from None
                if box and e.status_code == 413:
                    raise _TooLarge from None
                if key_refused(e):
                    raise self._key_refused(p) from None
                if e.status_code in REFUSED:
                    SKIPS.refused(p, REFUSED[e.status_code])
                    raise _Refused(REFUSED[e.status_code]) from None
                if e.status_code >= 500 or e.status_code == 429:
                    raise _Retryable(f"HTTP {e.status_code}") from None
                raise LLMError(f"{p['name']} error {e.status_code}: {_short(e)}") from None
            SKIPS.works(p)
            if p["name"] in self.no_temperature:
                entry["no_temperature"] = True
                entry["notes"].append(f"{p['name']} does not accept a temperature; sent without one, so its wording may vary")
                if refused_now:                 # it works without: later runs don't try again
                    remember_refused(self._cache_dir, _model_at(p))
            choice = resp.choices[0] if resp.choices else None
            usage = getattr(resp, "usage", None)
            entry["requests"] += 1
            entry["seconds"] = round(entry["seconds"] + time.monotonic() - started, 2)
            entry["tokens_in"] += getattr(usage, "prompt_tokens", None) or 0
            entry["tokens_out"] += getattr(usage, "completion_tokens", None) or 0
            log_exchange(self.logs_dir, f"{tag}_response", {
                "content": choice.message.content if choice else None,
                **({"tool_calls": [{"name": c.function.name, "arguments": c.function.arguments} for c in calls]}
                   if (calls := getattr(choice.message, "tool_calls", None) if choice else None) else {}),
                "finish_reason": getattr(choice, "finish_reason", None),
                "model": getattr(resp, "model", None),
                "usage": usage.model_dump() if usage else None,
            }, self.stamp)
            return kw, choice


def _wait_asked(e) -> float:
    """The seconds a rate limit asks for (the retry-after header), or 20 when it does not say."""
    try:
        return max(1.0, float(e.response.headers.get("retry-after")) + 1)
    except (AttributeError, TypeError, ValueError):
        return 20.0


def _with_guide(messages: list[dict], box: Toolbox) -> list[dict]:
    first, *rest = messages
    return [{**first, "content": first["content"] + box.guide()}, *rest]


def _said(message, calls) -> dict:
    """The model's own turn, as it has to be sent back. Gemini signs its tool calls (extra_content) and OpenRouter its
    reasoning (reasoning_details); both refuse the next turn, or do worse, without them."""
    def one(c):
        extra = getattr(c, "extra_content", None)
        return {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"},
                **({"extra_content": extra} if extra else {})}
    details = getattr(message, "reasoning_details", None)
    return {"role": "assistant", "content": getattr(message, "content", None) or "", "tool_calls": [one(c) for c in calls],
            **({"reasoning_details": details} if details else {})}


def _short(e: Exception) -> str:
    s = hide_keys(str(e))           # a provider can repeat the key it was sent
    return s if len(s) < 300 else s[:300] + "..."
