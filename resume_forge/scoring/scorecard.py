"""The Scores section of report.md, <base>_scores.json, and _UNVERIFIED file names."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .ats import HEURISTICS_NOTE


def unverified_paths(docx: Path, pdf: Path) -> tuple[Path, Path]:
    docx, pdf = Path(docx), Path(pdf)
    return (docx.with_name(f"{docx.stem}_UNVERIFIED{docx.suffix}"),
            pdf.with_name(f"{pdf.stem}_UNVERIFIED{pdf.suffix}"))


def mark_unverified(docx: Path, pdf: Path) -> tuple[Path, Path]:
    """Rename both files with _UNVERIFIED (replacing an older pair of that name)."""
    nd, np_ = unverified_paths(docx, pdf)
    for old, new in ((Path(docx), nd), (Path(pdf), np_)):
        if old.exists():
            old.replace(new)
    return nd, np_


def quality_lines(q, title: str = "Layer A: resume quality (never sees the JD)") -> list[str]:
    L = [f"### {title}: " + (q.band if q.score is None else f"{q.score:g} / 100, {q.band}")]
    for c in q.categories:
        L.append(f"- {c.name}: {c.score:g} / {c.max:g}")
    L.append("")
    L.append("Lost points:" if q.losses else "No points lost.")
    for x in q.losses:
        L.append(f"- {x}")
    L.append("")
    return L


def ats_lines(a) -> list[str]:
    L = [f"### Layer C: file check: {a.overall}"]
    for c in a.checks:
        L.append(f"- {c.status.upper()} {c.name}: {c.detail}")
    L.append("")
    L.append(HEURISTICS_NOTE)
    L.append("")
    return L


@dataclass
class Scorecard:
    gate: object
    quality: object = None
    ats: object = None
    match: object = None

    def lines(self) -> list[str]:
        L = ["## Scores", "", f"- {self.gate.summary()}", ""]
        if not self.gate.passed:
            L.append("No scores: the truth check failed. The files are marked _UNVERIFIED. Problems:")
            L += [f"- {f}" for f in self.gate.failures]
            L.append("")
            return L
        if self.quality is not None:
            L += quality_lines(self.quality)
        if self.match is not None:
            from .match import match_lines
            L += match_lines(self.match)
        if self.ats is not None:
            L += ats_lines(self.ats)
        return L

    def console_lines(self) -> list[str]:
        out = [self.gate.summary()]
        if not self.gate.passed:
            out += [f"  - {f}" for f in self.gate.failures]
            return out
        if self.quality is not None:
            q = self.quality
            out.append(f"Layer A (resume quality): {q.band}" if q.score is None else f"Layer A (resume quality): {q.score:g} / 100, {q.band} ("
                       + ", ".join(f"{c.name} {c.score:g}/{c.max:g}" for c in q.categories) + ")")
        if self.match is not None:
            out.append(self.match.console())
        if self.ats is not None:
            bad = [c for c in self.ats.checks if c.status != "pass"]
            out.append(f"Layer C (file check): {self.ats.overall}"
                       + ("" if not bad else " (" + "; ".join(f"{c.status} {c.name}" for c in bad) + ")"))
        return out

    def to_dict(self) -> dict:
        ok = self.gate.passed
        return {"truth_gate": self.gate.to_dict(),
                "layer_a": self.quality.to_dict() if ok and self.quality is not None else None,
                "layer_b": self.match.to_dict() if ok and self.match is not None else None,
                "layer_c": self.ats.to_dict() if ok and self.ats is not None else None}

    def write_json(self, path: Path) -> Path:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return Path(path)
