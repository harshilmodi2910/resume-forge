"""The command line and the UI share one engine (UI plan, step 2).

tests/golden/tailor_runs.json was recorded from the engine before it was split into stages
(resume_forge/pipeline.py). A run must still print, write, save and ask the AI exactly the same.
Made-up sample, fake AI answers, and stand-ins for Word and the PDF, so nothing is sent.
To record again after a wanted change: set RF_RECORD_GOLDEN=1 and read the diff of the file."""
from __future__ import annotations

import copy
import json
import os
import re
from datetime import date
from pathlib import Path

import pytest
import yaml

from steps import step_of
from test_regressions import FakeClient, keep_all_answer, set_text

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "tailor_runs.json"
PASSIVE = ("Reviewed Windows event logs and firewall logs to investigate failed logins and unusual outbound "
           "traffic, and the findings were documented in incident tickets.")
IMPROVED = PASSIVE.replace("the findings were documented", "documented the findings")


@pytest.fixture
def loop_docx(tmp_path, sample_mod, monkeypatch):
    """The sample resume with one passive line, which the improvement loop may fix."""
    jobs = copy.deepcopy(sample_mod.EXPERIENCE)
    jobs[0]["bullets"][1] = PASSIVE
    monkeypatch.setattr(sample_mod, "EXPERIENCE", jobs)
    return sample_mod.build(tmp_path / "sample.docx")


@pytest.fixture
def loop_master(loop_docx):
    from resume_forge.convert import build_master, file_hash
    from resume_forge.extract import extract
    return build_master(extract(loop_docx), loop_docx.name, file_hash(loop_docx))


class Frozen(date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 1)


class EngineAI(FakeClient):
    def _create(self, **kw):
        name = step_of(kw)
        if name == "bullet_improvements":
            kept, self.answer = self.answer, {"bullets": [{"id": "exp1_b2", "text": IMPROVED}]}
            try:
                return super()._create(**kw)
            finally:
                self.answer = kept
        return super()._create(**kw)

    def steps(self):
        return [step_of(r) for r in self.requests]


class FakeConverter:
    name = "Fake Word"

    def convert(self, docx, pdf):
        Path(pdf).write_bytes(b"%PDF-1.7 stand-in")

    def close(self):
        pass


def set_up(tmp_path, monkeypatch, master, problems=(), **settings):
    """A folder with a config, the engine's AI and PDF calls replaced. Returns the fake AI."""
    from resume_forge import fit, llm, verify
    from resume_forge.scoring import ats, match
    cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    cfg["llm"].update(providers={"fake": {"base_url": "https://api.example.com/v1", "api_key_env": "RF_TEST_KEY",
                                          "model": "example/model"},
                                 "checker": {"base_url": "https://api.example.com/v1", "api_key_env": "RF_TEST_KEY",
                                             "model": "example/checker"}},       # the second check never uses the writer's model
                      roles={"extraction": ["fake"], "tailoring": ["fake"], "critic": ["checker"]})
    cfg.update(spec_file=str(ROOT / "resume_forge_spec.md"), cache=False, **settings)
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    answer = keep_all_answer(master)
    set_text(answer, "exp2_b4", "Maintained an asset inventory for laptops and network gear, flagging devices past "
                                "end of support.")
    ai = EngineAI(answer)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RF_TEST_KEY", "not-a-real-key")
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setattr(llm, "make_client", lambda p: ai)
    monkeypatch.setattr(fit, "make_converter", lambda *a, **kw: FakeConverter())
    monkeypatch.setattr(fit, "pdf_pages", lambda p: 2)
    monkeypatch.setattr(fit, "last_page_fill", lambda p, m: 0.5)
    monkeypatch.setattr(verify, "verify_document", lambda *a, **kw: (list(problems), ["stand-in check"]))
    monkeypatch.setattr(ats, "audit_files", lambda *a, **kw: ats.AtsResult([ats.Check("Files open", "pass", "ok")]))
    if hasattr(match, "date"):
        monkeypatch.setattr(match, "date", Frozen)
    return ai


def clean(text: str, tmp_path) -> str:
    return re.sub(r"\d{8}_\d{6}", "STAMP", text.replace(str(tmp_path), "TMP").replace("\\", "/"))


def saved_run(tmp_path) -> dict:
    from resume_forge.history import History, to_json
    h = History(tmp_path / "history" / "history.db")
    r = h.run(h.runs()[0]["id"])
    h.close()
    keep = ("company", "role", "tag", "status", "exit_code", "requirements", "review", "approved", "plan", "scores",
            "report", "diff", "providers", "config", "parent_id")
    out = json.loads(to_json({k: r[k] for k in keep}))
    out["config"].pop("providers", None)
    for call in out["providers"]:                   # how long it took, which differs each time
        for k in ("requests", "seconds", "tokens_in", "tokens_out"):
            call.pop(k, None)
    out["files"] = [Path(f["path"]).name for f in r["files"]]
    return out


CASES = {
    "loop_not_needed": {},
    "loop_runs": {"settings": {"improve": {"enabled": True, "target": 100, "max_rounds": 2, "min_gain": 1}}},
    "loop_off": {"argv": ["--no-improve", "--tag", "plain"]},
    "gate_fails": {"problems": ["Page 2 is empty."]},
}


def one_run(case, tmp_path, monkeypatch, capsys, loop_docx, loop_master):
    from resume_forge import cli
    spec = CASES[case]
    # The recorded runs asked one request per step, as a run with agents: off still does
    ai = set_up(tmp_path, monkeypatch, loop_master, spec.get("problems", ()), agents=False, **spec.get("settings", {}))
    code = cli.main(["tailor", "--master", str(loop_docx), "--master-json", "master.json", "--jd",
                     str(ROOT / "examples" / "sample_jd.txt"), "--skills", "auto", "--yes", *spec.get("argv", [])])
    return {"exit": code, "ai_calls": ai.steps(), "console": clean(capsys.readouterr().out, tmp_path).splitlines(),
            "files": sorted(p.name for p in (tmp_path / "output").iterdir()), "run": saved_run(tmp_path)}


@pytest.mark.parametrize("case", CASES)
def test_run_is_the_same_as_before_the_split(case, tmp_path, monkeypatch, capsys, loop_docx, loop_master):
    now = one_run(case, tmp_path, monkeypatch, capsys, loop_docx, loop_master)
    if os.environ.get("RF_RECORD_GOLDEN"):
        GOLDEN.parent.mkdir(exist_ok=True)
        old = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
        old[case] = now
        GOLDEN.write_text(json.dumps(old, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        pytest.skip("recorded")
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))[case]
    now = json.loads(json.dumps(now))
    for part in want:
        assert now[part] == want[part], part
