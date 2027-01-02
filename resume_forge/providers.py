"""Test connection: is the key accepted, and is the model there? Reads the provider's model list. Only for a
provider with a reasoning effort or a token limit is a one-word answer asked for, because nothing else shows whether
these are accepted, and for one that refused a run, to see whether it still does. No resume text is sent. A provider's own error text is never passed on, because it can repeat
part of the key."""
from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit

from . import llm
from .efforts import is_strict_address

TIMEOUT = 15


def pick_up_keys(cfg: dict) -> None:
    """A key that was saved in Windows after this program started is used without starting it again. Only the variables
    that the providers name are read, and only those that are not set yet. The value goes where a key always is, in this
    program's environment, and nowhere else."""
    for p in (cfg.get("providers") or {}).values():
        name = str((p.get("api_key_env") if isinstance(p, dict) else "") or "")
        if name and not os.environ.get(name) and (value := _in_windows(name)):
            os.environ[name] = value


def _in_windows(name: str) -> str:
    if sys.platform != "win32":
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "")
    except OSError:
        return ""


def test_connection(provider: dict) -> tuple[bool, str]:
    import openai
    if not llm.key_present(provider):
        return False, f"{provider['api_key_env']} is missing, so nothing was sent."
    try:
        client = llm.make_client(provider).with_options(timeout=TIMEOUT, max_retries=0)
        if urlsplit(provider["base_url"]).hostname == "openrouter.ai":
            client.get("/key", cast_to=object)          # its model list answers without a key
        version = {"extra_headers": {"anthropic-version": "2023-06-01"}} if is_strict_address(provider["base_url"]) else {}
        models = {str(m.id).removeprefix("models/") for m in client.models.list(**version)}
    except (openai.AuthenticationError, openai.PermissionDeniedError, openai.BadRequestError) as e:
        if llm.key_refused(e):
            llm.SKIPS.refused(provider, llm.KEY)
        return False, f"The provider refused the key in {provider['api_key_env']}."
    except openai.RateLimitError:
        return False, "The key was accepted, but the provider's limit is reached for now. Try again later."
    except openai.APIStatusError as e:
        return False, f"The provider answered with error {e.status_code}. Check its address."
    except openai.APITimeoutError:
        return False, f"The provider did not answer within {TIMEOUT} seconds."
    except openai.APIConnectionError:
        return False, "The provider could not be reached. Check its address and your internet connection."
    except (openai.OpenAIError, ValueError, TypeError, AttributeError) as e:
        return False, f"The provider's answer could not be read ({type(e).__name__})."
    if provider["model"].removeprefix("models/") not in models:
        return False, f"The key works, but {provider['model']} is not on its list of models."
    if llm.SKIPS.reason(provider) or provider.get("max_tokens") or provider.get("reasoning_effort") and not is_strict_address(provider["base_url"]):
        return _settings_accepted(client, provider)
    return True, "Connected. The key works and the model is there."


def _settings_accepted(client, provider: dict) -> tuple[bool, str]:
    """Asks for one word with the settings a run uses."""
    import openai
    effort, most = None if is_strict_address(provider["base_url"]) else provider.get("reasoning_effort"), provider.get("max_tokens")
    works, later = "The key works and the model is there, but", "its other settings could not be checked"
    bad_effort = f'{works} it does not accept the reasoning effort "{effort}". Pick another one, or the model\'s own.'
    bad_most = f"{works} it does not accept {most} as most tokens. Use a lower number, or leave it empty."
    try:
        client.chat.completions.create(model=provider["model"], messages=[{"role": "user", "content": "Reply with the word OK."}],
                                       **llm.optional_settings(provider))
    except (openai.RateLimitError, openai.InternalServerError):
        return False, f"{works} {later}: the provider is busy or its limit is reached. Try again later."
    except openai.APITimeoutError:
        return False, f"{works} {later}: no answer within {TIMEOUT} seconds. Try again later."
    except openai.APIStatusError as e:
        said = llm._error_text(e)
        if llm.key_refused(e):
            llm.SKIPS.refused(provider, llm.KEY)
            return False, f"The provider refused the key in {provider['api_key_env']}."
        if reason := llm.REFUSED.get(e.status_code):
            llm.SKIPS.refused(provider, reason)
            return False, f"{reason}. The key works, but the provider refuses requests to {provider['model']}."
        if e.status_code == 413 and most:
            return False, bad_most
        if e.status_code not in (400, 422):
            return False, f"{works} {later}: the provider answered with error {e.status_code}."
        if effort and (not most or any(w in said for w in ("reasoning", "effort", "thinking"))):
            return False, bad_effort
        if most and (not effort or "max_tokens" in said or "max_completion_tokens" in said or "maxoutputtokens" in said.replace("_", "")):
            return False, bad_most
        return False, f'{works} it refused a request with reasoning effort "{effort}" and most tokens {most}. Clear one of them and test again.'
    except (openai.OpenAIError, ValueError, TypeError, AttributeError) as e:
        return False, f"{works} {later} ({type(e).__name__})."
    llm.SKIPS.works(provider)
    return True, "Connected. The key works, the model is there, and it accepts its reasoning and token settings."


test_connection.__test__ = False        # not a test, whatever pytest makes of the name
