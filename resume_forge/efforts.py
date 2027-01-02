"""Which values of reasoning_effort a provider accepts, from its own documentation (read on 2026-12-26):
Gemini (OpenAI compatibility, Thinking, What's new in 3.8), Groq (API reference, Reasoning), OpenRouter (Reasoning
tokens), OpenAI (Chat completions) and api.anthropic.com (OpenAI SDK compatibility). Test connection has the last word."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

LOW_TO_HIGH = ("low", "medium", "high")
ALL = ("none", "minimal", *LOW_TO_HIGH, "xhigh", "max")
UNSURE = "How much it thinks first; test after saving"


@dataclass(frozen=True)
class Efforts:
    values: tuple[str, ...]
    usual: str = ""             # what the model does without a value, where the provider says so
    note: str = ""


# host: (a pattern for the model, what it accepts), the first that fits
_KNOWN = {
    "generativelanguage.googleapis.com": [
        (r"gemini-3\.8-flash", Efforts(LOW_TO_HIGH, "medium")),
        (r"gemini-2\.5-flash", Efforts(("none", *LOW_TO_HIGH))),
        (r"gemini-2\.5-pro|gemini-3\.1-pro", Efforts(LOW_TO_HIGH)),
        (r"gemini-3-pro", Efforts(("low", "high"))),
        (r"gemini-(?:3|3\.6)-flash|gemini-3\.1-flash-lite", Efforts(("minimal", *LOW_TO_HIGH)))],
    "api.groq.com": [
        (r"openai/gpt-oss-(?:20|120)b$", Efforts(LOW_TO_HIGH, "medium")),
        (r"qwen/qwen3\.8-27b", Efforts(("none", "default", *LOW_TO_HIGH), "none")),
        (r"qwen/qwen-?3", Efforts(("none", "default"))),
        (r".*muse-spark-open", Efforts((*LOW_TO_HIGH, "xhigh"), "xhigh"))],
    "openrouter.ai": [(r"", Efforts(ALL, note=UNSURE))],
    "api.openai.com": [(r"", Efforts(ALL, note=UNSURE))],
    "api.anthropic.com": [(r"", Efforts((), note="This provider ignores this setting here"))],
}


def is_strict_address(base_url: str) -> bool:
    """The address that always needs a strict JSON schema, and ignores the seed and the reasoning effort."""
    return _host(base_url) == "api.anthropic.com"


def _host(base_url: str) -> str:
    try:
        return urlsplit(str(base_url)).hostname or ""
    except ValueError:
        return ""


def efforts(base_url: str, model: str) -> Efforts:
    host = _host(base_url)
    name = str(model).removeprefix("models/")
    return next((e for pattern, e in _KNOWN.get(host, []) if re.match(pattern, name)), Efforts(LOW_TO_HIGH, note=UNSURE))
