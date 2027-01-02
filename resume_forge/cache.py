"""M4: cache AI answers on disk (cache/<step>/<key>.json).

The key is the SHA-256 of the step, the prompt version, the provider's base URL and the
exact request sent (model, messages, temperature, seed, response_format, extra_body), so any
change to the spec, master, JD, prompts, model or settings misses the cache. Only answers
that ended normally and parse as JSON are stored. A cache file holds the answer and where it
came from, never the request (logs/ has that) or anything about API keys.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

REFUSED = "no_temperature.json"      # the providers and models that refused a temperature (see llm.Chat)
STEPS = ("extraction", "tailoring", "critic", "improve", "messages")


def request_key(step: str, base_url: str, request: dict, prompt_version: str) -> str:
    blob = json.dumps({"step": step, "prompt_version": prompt_version, "base_url": str(base_url).rstrip("/"),
                       "request": request}, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class ResponseCache:
    def __init__(self, root: str | Path, read: bool = True, write: bool = True):
        self.root = Path(root)
        self.read = read
        self.write = write

    def _path(self, step: str, key: str) -> Path:
        return self.root / step / f"{key}.json"

    def get(self, step: str, key: str) -> dict | None:
        if not self.read:
            return None
        try:
            data = json.loads(self._path(step, key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None                       # missing or corrupt: a miss
        if not isinstance(data, dict) or not isinstance(data.get("content"), str) or not data["content"]:
            return None
        return data

    def put(self, step: str, key: str, content: str, provider: str, model: str, prompt_version: str,
            saved: str | None = None) -> None:
        if not self.write:
            return
        path = self._path(step, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"content": content, "step": step, "provider": provider, "model": model,
                "prompt_version": prompt_version, "saved": saved or datetime.now().isoformat(timespec="seconds")}
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)             # atomic: a reader never sees half a file
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def cache_from_cfg(cfg: dict, step: str | None = None) -> ResponseCache | None:
    """The run's cache for one step, or None when cache is off. cache_read False (--no-cache)
    skips reading for every step; a list of steps (--no-cache tailoring) skips reading for
    those only. Fresh answers are still saved either way."""
    if not cfg.get("cache"):
        return None
    off = cfg.get("cache_read", True)
    if isinstance(off, (list, tuple, set)):
        read = step not in off
    else:
        read = off is not False
    return ResponseCache(cfg.get("cache_dir") or "cache", read=read)


def refused_temperature(root: str | Path) -> set[str]:
    try:
        data = json.loads((Path(root) / REFUSED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {x for x in data if isinstance(x, str)} if isinstance(data, list) else set()


def remember_refused(root: str | Path, who: str) -> None:
    """Kept beside the saved answers, so that it also holds after a restart. Without it, a run only asks once more."""
    path = Path(root) / REFUSED
    new = path.with_name(f"{REFUSED}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new.write_text(json.dumps(sorted(refused_temperature(root) | {who}), indent=1), encoding="utf-8")
        os.replace(new, path)
    except OSError:
        new.unlink(missing_ok=True)


def count_entries(root: str | Path, step: str | None = None) -> int:
    return len(_answers(root, step))


def _answers(root: str | Path, step: str | None) -> list[Path]:
    """Only what a run saves: .json files right inside a step's folder."""
    return [p for s in ([step] if step else STEPS) for p in (Path(root) / s).glob("*.json") if p.is_file()]


def clear(root: str | Path, step: str | None = None) -> int:
    """Delete the cache (or one step of it). Returns how many answers were removed."""
    n = 0
    for p in _answers(root, step):
        p.unlink()
        n += 1
    if not step:
        (Path(root) / REFUSED).unlink(missing_ok=True)
    for folder in [*(Path(root) / s for s in ([step] if step else STEPS)), *([] if step else [Path(root)])]:
        try:
            folder.rmdir()                  # only when nothing else is in it
        except OSError:
            pass
    return n
