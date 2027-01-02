"""How the AI steps perform: as one request per step, and as agents with tools (resume_forge/agents.py).

A made-up model stands in for the AI and makes the mistakes real models make: an invented number, an upgraded verb, a skill the
master does not have, a term the posting does not have. It corrects a mistake only when it is told of it. So these tests measure
what the program gets out of such a model, not how good a real one is: scripts/ai_benchmark.py measures that."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import httpx2 as httpx
import openai
import pytest
from steps import step_of
from test_messages import ASK, NESSUS, all_lines, cfg, make  # noqa: F401 (fixtures)
from test_regressions import CFG as PLAIN
from test_regressions import JD, default_extraction, keep_all_answer, make_master, master_text, plan_bullet, set_text
from test_regressions import tailor as run_tailor

from resume_forge import agents, llm
from resume_forge.llm import LLMError


CFG = {**PLAIN, "agents": True}         # all four steps; the default is one of them


def tailor(answer, tmp_path, master=None, cfg=None, client=None):
    return run_tailor(answer, tmp_path, master, cfg=cfg or CFG, client=client)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def reply(*calls, text=None, tokens=(1000, 100)):
    """One answer of a model: tool calls as (name, arguments), or text."""
    made = [SimpleNamespace(id=f"c{n}", type="function", extra_content={"google": {"thought_signature": "sig"}},
                            function=SimpleNamespace(name=name, arguments=args if isinstance(args, str) else json.dumps(args)))
            for n, (name, args) in enumerate(calls)]
    usage = SimpleNamespace(prompt_tokens=tokens[0], completion_tokens=tokens[1], model_dump=lambda: {})
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=made or None), finish_reason="stop")],
                           model="m", usage=usage)


class Model:
    """Plays a list of turns for each step: a reply, an exception, or a function of the request. The posting is always read well."""

    def __init__(self, **turns):
        self.turns, self.requests = {k: list(v) for k, v in turns.items()}, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        kw = copy.deepcopy(kw)
        self.requests.append(kw)
        step = step_of(kw)
        if step not in self.turns and step == "job_requirements":
            return reply(text=json.dumps(default_extraction()))
        turn = self.turns[step].pop(0)
        turn = turn(kw) if callable(turn) else turn
        if isinstance(turn, Exception):
            raise turn
        return turn

    def of(self, step):
        return [r for r in self.requests if step_of(r) == step]


def results(request) -> list[dict]:
    return [json.loads(m["content"]) for m in request["messages"] if m["role"] == "tool"]


def error(status, text="busy", cls=openai.RateLimitError):
    return cls(text, response=httpx.Response(status, request=httpx.Request("POST", "http://x")), body=None)


def draft_and_good(master):
    """(a draft with the usual mistakes, the same answer without them)."""
    good = keep_all_answer(master)
    good["bold_terms"] = []
    good["skills"] = good["skills"][:6]
    edited = master_text(master, "exp1_b4").replace("Analyzed", "Investigated", 1)
    set_text(good, "exp1_b4", edited)
    bad = copy.deepcopy(good)
    set_text(bad, "exp1_b1", master_text(master, "exp1_b1").rstrip(".") + ", saving 40 hours a month.")      # an invented result
    set_text(bad, "exp1_b2", master_text(master, "exp1_b2").replace("Conducted", "Led", 1))                   # an upgraded verb
    bad["skills"][0]["items"].append("Kubernetes")                                                            # a skill you don't have
    return bad, good


def one_request(**over):
    return {**CFG, "agents": False, **over}


# ------------------------------------------------------------------ what it was: one request, and what that costs in quality

def test_without_agents_a_step_is_one_request_without_tools(tmp_path):
    master = make_master()
    _, good = draft_and_good(master)
    ai, _, client = tailor(good, tmp_path, master, cfg=one_request(), client=Model(tailored_resume=[reply(text=json.dumps(good))]))
    assert len(client.of("tailored_resume")) == 1
    assert all("tools" not in r and "response_format" in r for r in client.requests)


def test_only_the_letters_are_done_by_an_agent_by_default():
    """With no agents line at all, with the program's own settings, and in the example config."""
    from pathlib import Path

    from resume_forge.cli import check_config, load_config
    example = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    for own in ({}, check_config({}), example):
        assert [s for s in ("extraction", "tailoring", "improve", "messages") if agents.on(own, s)] == ["messages"]


@pytest.mark.parametrize("said,which", [("on", "all"), (True, "all"), ("off", ""), (False, ""), ("extraction, messages", "extraction messages")])
def test_agents_can_be_on_for_some_steps_only(said, which):
    steps = ("extraction", "tailoring", "improve", "messages")
    assert [s for s in steps if agents.on({"agents": said}, s)] == (list(steps) if which == "all" else which.split())


def test_an_agent_loses_no_bullet_where_one_request_loses_two(tmp_path):
    """The same model with the same mistakes, and no retries for either."""
    master = make_master()
    bad, good = draft_and_good(master)
    single, _, _ = tailor(bad, tmp_path / "a", master, cfg=one_request(max_retries=0), client=Model(tailored_resume=[reply(text=json.dumps(bad))]))
    agent, plan, client = tailor(bad, tmp_path / "b", master, cfg={**CFG, "max_retries": 0},
                                 client=Model(tailored_resume=[reply(("submit", bad)), reply(("submit", good))]))

    def lost(ai):
        return [i for i, b in ai.bullets.items() if b["status"] == "fallback"]
    assert lost(single) == ["exp1_b1", "exp1_b2"] and single.validator_failures
    assert lost(agent) == [] and agent.validator_failures == []
    assert plan_bullet(plan, "exp1_b4")["text"].startswith("Investigated")          # its good edit is kept
    told = " ".join(results(client.of("tailored_resume")[1])[0]["problems"])
    assert "exp1_b1" in told and "exp1_b2" in told and "Kubernetes" in told


# ------------------------------------------------------------------ the resume writer's tools

def test_the_writer_looks_up_evidence_and_checks_before_it_hands_in(tmp_path):
    master = make_master()
    bad, good = draft_and_good(master)
    wrong = next(b["text"] for b in bad["experience"][0]["bullets"] if b["id"] == "exp1_b1")
    client = Model(tailored_resume=[
        reply(("find_evidence", {"requirements": ["Wireshark", "Kubernetes"]}),
              ("check_bullets", {"bullets": [{"id": "exp1_b1", "text": wrong, "merged_from": []}, {"id": "exp1_b4", "text": plan_text(good, "exp1_b4"), "merged_from": []}]})),
        reply(("submit", good))])
    ai, _, _ = tailor(good, tmp_path, master, client=client)
    evidence, checks = results(client.of("tailored_resume")[1])
    assert evidence["Wireshark"]["bullets"] and "nothing in the resume proves this" in evidence["Kubernetes"]
    assert any("40" in p for p in checks["exp1_b1"]) and checks["exp1_b4"] == "ok"
    entry = next(c for c in ai.provider_log if c["step"] == "tailoring")
    assert entry["agent"] == {"finished": True, "turns": 2, "tools": {"find_evidence": 1, "check_bullets": 1, "submit": 1}, "handed_in": 1,
                              "open_problems": 0, "ended": "all checks passed"}


def plan_text(answer, bid):
    return next(b["text"] for e in answer["experience"] for b in e["bullets"] if b["id"] == bid)


def test_a_small_fix_does_not_send_the_whole_answer_again(tmp_path):
    master = make_master()
    bad, good = draft_and_good(master)
    bad["skills"] = good["skills"]
    fixes = [{"id": i, "text": master_text(master, i)} for i in ("exp1_b1", "exp1_b2")]
    client = Model(tailored_resume=[reply(("submit", bad)), reply(("fix_bullets", {"bullets": fixes}))])
    ai, plan, _ = tailor(bad, tmp_path, master, client=client)
    assert ai.validator_failures == [] and plan_bullet(plan, "exp1_b4")["text"].startswith("Investigated")
    assert len(json.dumps(fixes)) * 5 < len(json.dumps(bad))


# ------------------------------------------------------------------ the other agents

def test_the_reader_corrects_a_term_the_posting_does_not_have(tmp_path):
    from resume_forge.jdextract import prepare_job
    wrong = {**default_extraction(), "required_skills": ["Splunk", "Kubernetes"]}
    client = Model(job_requirements=[reply(("find_in_posting", {"terms": ["Splunk", "Kubernetes"]})), reply(("submit", wrong)),
                                     reply(("submit", default_extraction()))])
    job = prepare_job(JD, make_master(), copy.deepcopy(CFG), client, str(tmp_path), "t")
    assert job.dropped == [] and "Wireshark" in job.requirements["required_skills"]
    found, handed_in = results(client.requests[2])
    assert found["Splunk"] == "found" and found["Kubernetes"] != "found" and "Kubernetes" in handed_in["problems"][0]


def rows(*sentences):
    return {"sentences": [{"paragraph": 1, "text": t, "sources": list(s)} for t, *s in sentences]}


def test_the_letter_writer_fixes_an_invented_number_before_you_see_it(make):  # noqa: F811
    wrong, right = rows((NESSUS.replace("90", "900"), "exp1_b2"), (ASK,)), rows((NESSUS, "exp1_b2"), (ASK,))
    client = Model(message=[reply(("submit", wrong)), reply(("submit", right))])
    d = make().write(client)
    told = results(client.requests[1])[0]
    assert "900" in told["problems"][0] and len(client.requests) == 2 and not any("900" in s.text for s in d.sentences)


def test_the_improver_tries_its_lines_on_the_resume(tmp_path, monkeypatch):
    from resume_forge import improve
    master = make_master()
    client = Model(bullet_improvements=[
        reply(("check_bullets", {"bullets": [{"id": "exp1_b2", "text": "bad"}]})),
        reply(("submit", {"bullets": [{"id": "exp1_b2", "text": "good"}]}))])
    monkeypatch.setattr(llm, "make_client", lambda p: client)
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-real-key")
    ask = improve.make_ask({**copy.deepcopy(CFG), "api_key_env": "OPENROUTER_API_KEY"}, str(tmp_path), "t", master)
    ask.judge = lambda bid, text: "" if text == "good" else "no Layer A gain"
    assert ask({"items": [{"id": "exp1_b2", "master": "m", "current": "now", "problems": ["passive"]}]}) == {"exp1_b2": "good"}
    assert results(client.requests[1]) == [{"exp1_b2": "no Layer A gain"}]


# ------------------------------------------------------------------ limits: time, tokens, and an agent that never gets there

def test_an_agent_that_never_gets_it_right_stops_and_its_best_answer_is_used(tmp_path):
    master = make_master()
    bad, _ = draft_and_good(master)
    better = copy.deepcopy(bad)
    set_text(better, "exp1_b1", master_text(master, "exp1_b1"))
    client = Model(tailored_resume=[reply(("submit", a)) for a in (bad, better, bad, bad, bad)])
    ai, plan, _ = tailor(bad, tmp_path, master, cfg={**CFG, "max_retries": 0}, client=client)
    assert len(client.of("tailored_resume")) == agents.MAX_SUBMITS
    assert [i for i, b in ai.bullets.items() if b["status"] == "fallback"] == ["exp1_b2"]      # as always: the master text
    assert plan_bullet(plan, "exp1_b2")["text"] == master_text(master, "exp1_b2")


def test_turns_are_limited_and_then_it_is_asked_once_without_tools(tmp_path):
    master = make_master()
    _, good = draft_and_good(master)
    look = reply(("find_evidence", {"requirements": ["Splunk"]}))
    client = Model(tailored_resume=[look] * 3 + [reply(text=json.dumps(good))])
    ai, _, _ = tailor(good, tmp_path, master, cfg={**CFG, "agent_max_turns": 3}, client=client)
    asked = client.of("tailored_resume")
    assert len(asked) == 4 and "tools" not in asked[-1] and ai.validator_failures == []


def test_time_requests_and_tokens_are_counted(tmp_path):
    master = make_master()
    bad, good = draft_and_good(master)
    ai, _, _ = tailor(good, tmp_path, master, client=Model(tailored_resume=[reply(("submit", bad)), reply(("submit", good))]))
    entry = next(c for c in ai.provider_log if c["step"] == "tailoring")
    assert (entry["requests"], entry["tokens_in"], entry["tokens_out"]) == (2, 2000, 200) and entry["seconds"] >= 0


def test_the_same_job_again_asks_nobody(tmp_path):
    master = make_master()
    bad, good = draft_and_good(master)
    own = {**CFG, "cache": True, "cache_dir": str(tmp_path / "cache")}
    first, *_ = tailor(good, tmp_path, master, cfg=own, client=Model(tailored_resume=[reply(("submit", bad)), reply(("submit", good))]))
    again, _, client = tailor(good, tmp_path, master, cfg=own, client=Model(tailored_resume=[]))
    assert client.requests == [] and again.bullets == first.bullets


# ------------------------------------------------------------------ providers

TWO = {**CFG, "providers": {n: {"base_url": "https://api.example.com/v1", "api_key_env": "RF_TEST_KEY", "model": f"example/{n}"} for n in ("a", "b")},
       "roles": {s: ["a", "b"] for s in ("extraction", "tailoring")}}


@pytest.mark.parametrize("refusal", [error(400, "tools is not supported by this model", openai.BadRequestError),
                                     error(404, "No endpoints found that support tool use", openai.NotFoundError),
                                     error(400, "tool_use_failed: Failed to call a function", openai.BadRequestError)])
def test_a_model_without_tools_still_does_the_task(tmp_path, refusal):
    master = make_master()
    _, good = draft_and_good(master)
    client = Model(tailored_resume=[refusal, reply(text=json.dumps(good))])
    ai, _, _ = tailor(good, tmp_path, master, cfg=TWO, client=client)
    asked = client.of("tailored_resume")
    assert [r["model"] for r in asked] == ["example/a", "example/a"] and "response_format" in asked[1]
    assert any("does not work with tools" in n for c in ai.provider_log for n in c["notes"])


def test_a_provider_that_fails_half_way_keeps_its_best_answer(tmp_path):
    master = make_master()
    bad, _ = draft_and_good(master)
    client = Model(tailored_resume=[reply(("submit", bad)), *[error(429)] * 3])
    ai, _, _ = tailor(bad, tmp_path, master, cfg={**TWO, "max_retries": 0}, client=client)
    entry = next(c for c in ai.provider_log if c["step"] == "tailoring")
    assert entry["provider"] == "a" and entry["agent"]["ended"] == "provider failed"


def test_a_task_that_outgrows_the_provider_keeps_its_best_answer(tmp_path):
    """A free plan can refuse a request over 8,000 tokens (413), and an agent's conversation grows. The run goes on."""
    master = make_master()
    bad, good = draft_and_good(master)
    big = error(413, "Request too large", openai.APIStatusError)
    own = {**CFG, "max_retries": 0}
    ai, _, client = tailor(bad, tmp_path / "a", master, cfg=own, client=Model(tailored_resume=[reply(("submit", bad)), big]))
    assert len(client.of("tailored_resume")) == 2 and [i for i, b in ai.bullets.items() if b["status"] == "fallback"] == ["exp1_b1", "exp1_b2"]
    look = reply(("find_evidence", {"requirements": ["Splunk"]}))
    ai, _, client = tailor(good, tmp_path / "b", master, cfg=own, client=Model(tailored_resume=[look, big, reply(text=json.dumps(good))]))
    assert "tools" not in client.requests[-1] and ai.validator_failures == []


def test_a_provider_that_fails_before_an_answer_gives_the_task_to_the_next(tmp_path):
    master = make_master()
    _, good = draft_and_good(master)
    client = Model(tailored_resume=[reply(("find_evidence", {"requirements": ["Splunk"]})), *[error(429)] * 3, reply(("submit", good))])
    ai, _, _ = tailor(good, tmp_path, master, cfg=TWO, client=client)
    last = client.of("tailored_resume")[-1]
    assert last["model"] == "example/b" and [m["role"] for m in last["messages"]] == ["system", "user"]     # from the start


def test_a_rate_limit_in_the_middle_is_waited_for(tmp_path, monkeypatch):
    """Free plans count tokens per minute, and an agent sends its task more than once."""
    slept, master = [], make_master()
    monkeypatch.setattr(llm.time, "sleep", slept.append)
    _, good = draft_and_good(master)
    busy = openai.RateLimitError("busy", body=None, response=httpx.Response(429, headers={"retry-after": "30"}, request=httpx.Request("POST", "http://x")))
    client = Model(tailored_resume=[reply(("find_evidence", {"requirements": ["Splunk"]})), busy, reply(("submit", good))])
    ai, _, _ = tailor(good, tmp_path, master, cfg=TWO, client=client)
    assert slept == [31] and {r["model"] for r in client.of("tailored_resume")} == {"example/a"} and ai.validator_failures == []


def test_when_no_provider_can_finish_as_an_agent_one_request_is_asked(tmp_path):
    """So agents never lose a run that one request would have finished."""
    master = make_master()
    _, good = draft_and_good(master)
    client = Model(tailored_resume=[error(429), error(429), reply(text=json.dumps(good))])
    ai, _, _ = tailor(good, tmp_path, master, cfg=TWO, client=client)
    asked = client.of("tailored_resume")
    assert ["tools" in r for r in asked] == [True, True, False] and ai.validator_failures == []


def test_signed_tool_calls_are_sent_back_signed(tmp_path):
    """Gemini refuses the next turn without its signature."""
    master = make_master()
    bad, good = draft_and_good(master)
    client = Model(tailored_resume=[reply(("submit", bad)), reply(("submit", good))])
    tailor(good, tmp_path, master, client=client)
    call = client.of("tailored_resume")[1]["messages"][2]["tool_calls"][0]
    assert call["extra_content"] == {"google": {"thought_signature": "sig"}}


# ------------------------------------------------------------------ privacy and safety

def test_nothing_private_reaches_the_ai_through_a_tool(tmp_path):
    master = make_master()
    bad, good = draft_and_good(master)
    client = Model(tailored_resume=[reply(("find_evidence", {"requirements": ["Splunk", "Python"]})), reply(("submit", bad)), reply(("submit", good))])
    tailor(good, tmp_path, master, client=client)
    sent = json.dumps(client.requests)
    from resume_forge.privacy import sensitive_terms
    for term in sensitive_terms(master):
        assert term not in sent, term
    assert "Coastal Ridge Federal Solutions is hiring" not in json.dumps(client.of("tailored_resume"))     # nor the posting


def test_a_result_with_a_private_detail_is_withheld():
    tool = agents.Tool("look", "", {}, lambda args: {"who": "Alex Rivera"})
    box = agents.Toolbox([tool], {"required": []}, lambda a: ["Alex Rivera"], lambda t: "Rivera" in t)
    for name in ("look", "submit"):
        said, _ = box.call(name, "{}")
        assert "Rivera" not in said and "withheld" in said


@pytest.mark.parametrize("name,arguments", [("submit", "{not json"), ("submit", "[]"), ("submit", "{}"), ("check_bullets", '{"bullets": 5}'),
                                            ("check_bullets", "{}"), ("fix_bullets", '{"bullets": []}'), ("delete_files", "{}")])
def test_bad_tool_calls_are_answered_and_do_not_stop_the_run(tmp_path, name, arguments):
    master = make_master()
    _, good = draft_and_good(master)
    client = Model(tailored_resume=[reply((name, arguments)), reply(("submit", good))])
    ai, _, _ = tailor(good, tmp_path, master, client=client)
    assert ai.validator_failures == [] and len(client.of("tailored_resume")) == 2


def test_a_model_that_answers_in_prose_is_told_to_use_the_tools(tmp_path):
    master = make_master()
    _, good = draft_and_good(master)
    client = Model(tailored_resume=[reply(text="Sure, I will start."), reply(("submit", good))])
    ai, _, _ = tailor(good, tmp_path, master, client=client)
    assert ai.validator_failures == []


def test_an_answer_written_as_text_after_using_tools_is_checked_too(tmp_path):
    master = make_master()
    bad, good = draft_and_good(master)
    client = Model(tailored_resume=[reply(("find_evidence", {"requirements": ["Splunk"]})), reply(text=json.dumps(bad)), reply(("submit", good))])
    ai, _, _ = tailor(good, tmp_path, master, client=client)
    back = client.of("tailored_resume")[2]["messages"][-1]
    assert back["role"] == "user" and "exp1_b2" in back["content"] and ai.validator_failures == []


def test_all_providers_down_still_stops_the_run(tmp_path):
    client = Model(tailored_resume=[error(429) for _ in range(20)])
    with pytest.raises(LLMError, match="kept failing"):
        tailor({}, tmp_path, make_master(), cfg=TWO, client=client)


# ------------------------------------------------------------------ the prompt for an AI chat app

def test_the_profile_prompt_asks_for_exactly_the_answers_the_tool_reads():
    import dataclasses
    from pathlib import Path

    import yaml

    from resume_forge.scoring.profile import Profile, read_profile
    text = (Path(__file__).resolve().parents[1] / "docs" / "ai_chat_profile_prompt.md").read_text(encoding="utf-8")
    prompt = text.split("```text\n")[1].split("\n```")[0]
    before = text.split("```text")[0]
    assert "Check every fact" in before and "Never write the answer into this repository" in before
    block = prompt[prompt.index("work_countries:"):prompt.index("PART 2")]
    asked = yaml.safe_load(block)
    assert set(asked) == {f.name for f in dataclasses.fields(Profile)}
    assert read_profile(asked) == Profile()             # an answer with nothing found is an empty profile
