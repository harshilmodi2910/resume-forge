"""The stages the command line and the UI both call, and progress messages. Made-up sample."""
from __future__ import annotations

import threading

import pytest

from resume_forge import progress
from resume_forge.pipeline import RunError, TailorRun
from test_same_engine import ROOT, loop_docx, loop_master, set_up  # noqa: F401 (fixtures)


def start(tmp_path, monkeypatch, loop_master, **settings):
    from resume_forge.cli import load_config
    ai = set_up(tmp_path, monkeypatch, loop_master, **settings)
    return ai, TailorRun(load_config("config.yaml"), loop_master)


def test_messages_print_by_default_and_can_be_listened_to(capsys):
    progress.say("one")
    seen = []
    with progress.listen(seen.append):
        progress.say("two")
    progress.say("three")
    assert capsys.readouterr().out == "one\nthree\n" and seen == ["two"]


def test_listening_in_one_thread_leaves_others_alone(capsys):
    seen = []
    with progress.listen(seen.append):
        t = threading.Thread(target=progress.say, args=("from elsewhere",))
        t.start()
        t.join()
    assert seen == [] and "from elsewhere" in capsys.readouterr().out


def test_stages_run_one_by_one_with_scores_before_the_loop(tmp_path, monkeypatch, loop_master, sample_jd):
    ai, run = start(tmp_path, monkeypatch, loop_master,
                    improve={"enabled": True, "target": 100, "max_rounds": 2, "min_gain": 1})
    ai.extraction["preferred_skills"].append("SPL")         # in the posting, not in the master
    seen = []
    with progress.listen(seen.append):
        run.read_posting(sample_jd)
        assert ai.steps() == ["job_requirements"] and run.review.rows
        run.approve(run.review.suggested_approved(), "review")
        run.tailor()
        assert "bullet_improvements" not in ai.steps()
        run.build()
        run.score()
        before = run.card.quality.score
        facts, skills, small = run.gap_groups()
        assert any("add it to your master" in f for f in facts) and small
        assert skills == ["SPL: no evidence in your master. Learn it or skip this job."]
        assert run.wants_improving()
        run.improve()
        assert run.loop.kept() and run.card.quality.score > before == run.loop.start_score
        assert run.finish() == 0
    assert run.recorded == 1 and any("Asking the extraction provider" in s for s in seen)


def test_stages_out_of_order_are_refused(tmp_path, monkeypatch, loop_master):
    _, run = start(tmp_path, monkeypatch, loop_master)
    for stage in (run.tailor, run.build, run.score, run.improve, run.finish):
        with pytest.raises(RunError):
            stage()


def test_a_short_posting_is_refused_before_any_ai_call(tmp_path, monkeypatch, loop_master):
    ai, run = start(tmp_path, monkeypatch, loop_master)
    with pytest.raises(RunError, match="empty or too short"):
        run.read_posting("SOC Analyst")
    assert ai.requests == []


def test_a_locked_skill_cannot_be_left_out(tmp_path, monkeypatch, loop_master, sample_jd):
    _, run = start(tmp_path, monkeypatch, loop_master)
    run.read_posting(sample_jd)
    approved = run.review.suggested_approved()
    locked = next(r for r in run.review.rows if r.locked)
    approved[locked.sid] = [i for i in approved[locked.sid] if i != locked.item]
    with pytest.raises(RunError, match="requires"):
        run.approve(approved, "review")
    with pytest.raises(RunError, match="not in your master"):
        run.approve({**run.review.suggested_approved(), "sk1": ["Quantum Forensics"]}, "review")


def test_the_engine_never_prints_directly():
    """Everything the stages say goes through progress.say, so the UI can show it."""
    import re
    for name in ("pipeline", "tailor", "jdextract", "llm", "fit", "improve", "history", "word"):
        text = (ROOT / "resume_forge" / f"{name}.py").read_text(encoding="utf-8")
        assert not re.search(r"(?<![\w.])print\(", text), name


def test_profile_answers_are_scored_but_never_sent(tmp_path, monkeypatch, loop_master, sample_jd):
    import json
    ai, run = start(tmp_path, monkeypatch, loop_master,
                    improve={"enabled": True, "target": 100, "max_rounds": 2, "min_gain": 1})
    ai.extraction["work_setup"] = "hybrid"
    (tmp_path / "profile.yaml").write_text("locations: [Zanzibar Cove]\nclearance: Quokka Level\n"
                                           "citizenship: [Freedonia]\nwork_setup: [hybrid]\n", encoding="utf-8")
    with progress.listen(lambda m: None):
        run.read_posting(sample_jd)
        run.approve(run.review.suggested_approved())
        for stage in (run.tailor, run.build, run.score, run.improve):
            stage()
    assert any(f.name == "Work setup" and f.status == "pass" for f in run.card.match.flags)     # it was read
    assert "bullet_improvements" in ai.steps() and "critic" in ai.steps()
    sent = json.dumps([r["messages"] for r in ai.requests])
    assert not [w for w in ("Zanzibar", "Quokka", "Freedonia") if w in sent]
