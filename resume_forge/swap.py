"""Writing one of your own files again: Settings and the Answer bank use it."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path


def swap_file(path: Path, raw: bytes, old: bytes | None) -> str:
    """Write a file in one step. What it held (old) stays beside it, with the date in its name; returns that name, or ""."""
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    named = [path.with_name(f"{path.stem}.{stamp}{n}{path.suffix}") for n in ("", *(f"_{i}" for i in range(2, 100)))]
    kept = next(p for p in named if not p.exists())
    new = path.with_name(f"{path.stem}.new{path.suffix}")
    made = []
    try:
        for p, data in ((new, raw), (kept, old)):
            if data is None:
                continue
            made.append(p)
            with open(p, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        os.replace(new, path)
    except OSError:
        for p in made:
            p.unlink(missing_ok=True)
        raise
    return kept.name if old is not None else ""
