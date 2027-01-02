"""Code repairs what it can without asking the AI again; only truth-check failures are retried,
with just the failed items; a refused or still-failing retry builds from the best answer so far.
All data is made up and no real API is called."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx2 as httpx
import openai

from steps import step_of
from test_regressions import (FakeClient, keep_all_answer, make_master, master_text, plan_bullet, set_text,
                              tailor)


def _names(client) -> list[str]:
    return [step_of(r) for r in client.requests]


class FixingClient(FakeClient):
    """Answers the full tailoring call with `answer` and each retry ("bullet_fixes") with the
    next item of `fixes`: a dict to send, or an exception to raise."""

    def __init__(self, answer, fixes):
        super().__init__(answer)
        self.fixes = list(fixes)

    def _create(self, **kw):
        name = step_of(kw)
        if name != "bullet_fixes":
            return super()._create(**kw)
        self.requests.append(kw)
        fix = self.fixes.pop(0)
        if isinstance(fix, Exception):
            raise fix
        msg = SimpleNamespace(content=json.dumps(fix))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                               model=kw["model"], usage=None)


def _too_large():
    resp = httpx.Response(413, request=httpx.Request("POST", "https://example.invalid"))
    return openai.APIStatusError("Error code: 413 - Request too large", response=resp, body=None)


# ------------------------------------------------------------------ repairs

def test_bold_not_in_jd_is_removed_without_a_retry(tmp_path):
    master = make_master()
    answer = keep_all_answer(master)
    answer["bold_terms"] = {"exp1_b1": ["Wireshark", "tcpdump"]}     # tcpdump is not in the JD
    ai, plan, client = tailor(answer, tmp_path, master)
    assert _names(client).count("tailored_resume") == 1 and "bullet_fixes" not in _names(client)
    assert plan_bullet(plan, "exp1_b1")["bold"] == ["Wireshark"]
    assert not [f for f in ai.validator_failures if f.startswith("V16")]
    assert any(r.startswith("V16 exp1_b1") and "tcpdump" in r for r in ai.repairs)


def test_skill_named_by_a_bullet_is_restored_without_a_retry(tmp_path):
    master = make_master()
    answer = keep_all_answer(master)
    answer["skills"][0]["items"] = ["SIEM Monitoring (Splunk)", "Incident Triage", "MITRE ATT&CK Mapping"]
    ai, plan, client = tailor(answer, tmp_path, master)
    assert "bullet_fixes" not in _names(client)
    assert any(r.startswith("V15 sk1") and "Packet Capture Review (tcpdump, Wireshark)" in r for r in ai.repairs)
    assert not [f for f in ai.validator_failures if "Packet Analysis" in f]
    sk1 = next(s for s in plan["skills"] if s["id"] == "sk1")
    assert "Packet Capture Review (tcpdump, Wireshark)" in sk1["items"]


def test_unranked_projects_are_ranked_last_without_a_retry(tmp_path):
    master = make_master()
    answer = keep_all_answer(master)
    answer["projects"] = [p for p in answer["projects"] if p["id"] not in ("proj4", "proj5")]
    ai, plan, client = tailor(answer, tmp_path, master)
    assert "bullet_fixes" not in _names(client)
    ranked = {pid: r for pid, r in ai.project_ranks.items()}
    assert min(ranked["proj4"], ranked["proj5"]) > max(r for pid, r in ranked.items()
                                                       if pid not in ("proj4", "proj5"))
    assert ranked["proj4"] < ranked["proj5"]                       # master order among the unranked
    assert any(r.startswith("V1") and "proj4" in r and "proj5" in r for r in ai.repairs)
    assert not [f for f in ai.validator_failures if f.split()[0].rstrip(":") == "V1"]


def test_report_lists_each_repair(tmp_path):
    from resume_forge.report import repair_lines
    master = make_master()
    answer = keep_all_answer(master)
    answer["bold_terms"] = {"exp1_b1": ["Wireshark", "tcpdump"]}
    ai, _, _ = tailor(answer, tmp_path, master)
    text = "\n".join(repair_lines(ai))
    assert text.startswith("## Repaired by code (no retry)")
    assert "tcpdump" in text


# ------------------------------------------------------------------ retries

def test_truth_failure_retries_only_the_failed_item(tmp_path):
    master = make_master()
    answer = keep_all_answer(master)
    set_text(answer, "exp1_b2", master_text(master, "exp1_b2").replace("Conducted", "Reviewed", 1))   # V6
    answer["bold_terms"] = {"exp1_b1": ["Wireshark", "tcpdump"]}                                      # repaired
    fixed = master_text(master, "exp1_b2")
    client = FixingClient(answer, [{"bullets": [{"id": "exp1_b2", "text": fixed}], "summary": []}])
    ai, plan, _ = tailor(answer, tmp_path, master, client=client)
    assert _names(client) == ["job_requirements", "tailored_resume", "bullet_fixes"]
    retry = client.requests[-1]["messages"]
    assert [m["role"] for m in retry] == ["system", "user"]          # no previous answer resent
    payload = json.loads(retry[1]["content"])
    assert [i["id"] for i in payload["items"]] == ["exp1_b2"]
    assert any(f.startswith("V6") for f in payload["items"][0]["failures"])
    assert "experience" not in payload and "skills" not in payload
    assert "exp2_b1" not in retry[1]["content"] and "tcpdump" not in json.dumps(payload["items"][0]["failures"])
    assert plan_bullet(plan, "exp1_b2")["text"] == fixed
    assert ai.attempts == 2 and ai.attempt_failures[-1] == []


def test_refused_retry_builds_from_the_best_answer(tmp_path):
    master = make_master()
    answer = keep_all_answer(master)
    edited = master_text(master, "exp1_b4").replace("Analyzed", "Investigated", 1)   # passes the checks
    set_text(answer, "exp1_b4", edited)
    set_text(answer, "exp1_b2", master_text(master, "exp1_b2").replace("Conducted", "Reviewed", 1))
    client = FixingClient(answer, [_too_large()])
    ai, plan, _ = tailor(answer, tmp_path, master, client=client)    # no exception: the run goes on
    assert plan_bullet(plan, "exp1_b2")["text"] == master_text(master, "exp1_b2")
    assert plan_bullet(plan, "exp1_b2")["action"] == "fallback"
    assert plan_bullet(plan, "exp1_b4")["text"] == edited            # the good edit from attempt 1 stays
    assert any("retry" in n.lower() and "413" in n for n in ai.notes)


def test_retry_that_still_fails_falls_back_to_master(tmp_path):
    master = make_master()
    answer = keep_all_answer(master)
    weak = master_text(master, "exp1_b2").replace("Conducted", "Reviewed", 1)
    set_text(answer, "exp1_b2", weak)
    still = {"bullets": [{"id": "exp1_b2", "text": weak}], "summary": []}
    client = FixingClient(answer, [still, still])
    ai, plan, _ = tailor(answer, tmp_path, master, client=client)
    assert _names(client).count("bullet_fixes") == 2
    assert ai.attempts == 3
    assert plan_bullet(plan, "exp1_b2")["text"] == master_text(master, "exp1_b2")
    assert any(f.startswith("V6 exp1_b2") for f in ai.validator_failures)


def test_structural_failures_alone_do_not_retry(tmp_path):
    """Too many skill categories is handled by code when building; it is not worth a call."""
    master = make_master()
    answer = keep_all_answer(master)
    answer["skills"] = [{"id": s["id"], "items": list(s["items"]), "rank": i}
                        for i, s in enumerate(master["skills"], 1)]
    ai, _, client = tailor(answer, tmp_path, master)
    assert "bullet_fixes" not in _names(client)
    assert ai.attempts == 1
