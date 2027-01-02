"""How good and how fast the AI steps really are, as one request per step and as agents.

    python scripts/ai_benchmark.py                                  # the first provider of each step in config.yaml
    python scripts/ai_benchmark.py --provider groq --provider gemini
    python scripts/ai_benchmark.py --steps resume --runs 3 --pause 65

    python scripts/ai_benchmark.py --posting-of-run 5               # the reader alone, on the posting of a run in your History

It asks your providers for real, with the made-up resume and posting in examples/ only: nothing of yours is sent. With
--posting-of-run the cleaned posting is sent, as in a normal run, and your master is read here only, to stop if the posting holds your
own data and to count what code adds. Saved answers are not used and nothing is saved. What is counted, all by the code that checks a run:

    failed    checks that the step's first answer still fails (an agent's first answer is the one it hands in)
    unusable  parts lost because of it: bullets put back to the master text, or terms dropped from the posting's reading
    edited    bullets that were reworded and passed every check
    found     of the 27 skills in the sample posting, how many the reading has (before code adds what it missed)
"""
from __future__ import annotations

import argparse
import copy
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from resume_forge import agents, jdextract, llm, progress, providers  # noqa: E402
from resume_forge.cli import load_config  # noqa: E402
from resume_forge.convert import build_master, file_hash  # noqa: E402
from resume_forge.extract import extract  # noqa: E402
from resume_forge.messages import Inputs, Maker  # noqa: E402
from resume_forge.selection import make_selection  # noqa: E402
from resume_forge.tailor import all_bullets, run_ai  # noqa: E402

SAMPLE, POSTING = ROOT / "examples" / "sample_resume.docx", ROOT / "examples" / "sample_jd.txt"
STEPS = {"posting": "extraction", "resume": "tailoring", "letter": "messages"}
# What a person lists from the sample posting. Fixed, so that every model is measured against the same.
READING = {
    "role_title": "SOC Analyst I", "company": "Coastal Ridge Federal Solutions",
    "required_skills": ["Splunk", "Microsoft Sentinel", "SIEM", "log analysis", "incident response", "NIST SP 800-61", "ServiceNow", "MITRE ATT&CK",
                        "vulnerability management", "Nessus", "Active Directory", "Microsoft Entra ID", "MFA", "Python", "PowerShell",
                        "CompTIA Security+", "TCP/IP", "DNS", "NIST CSF", "NIST 800-53"],
    "preferred_skills": ["KQL", "SPL", "cloud security", "Microsoft Azure", "AWS", "CompTIA CySA+", "Microsoft SC-200"],
    "duties": ["monitor alerts, investigate suspicious activity", "Map observed activity to MITRE ATT&CK techniques"],
    "years_required": 1, "degree": "bachelor", "clearance": "Public Trust", "citizenship_required": False, "work_setup": "hybrid",
    "instructions_found": []}
BLANK = {"failed": None, "unusable": None, "edited": None, "found": None}


def sample_master() -> dict:
    return build_master(extract(SAMPLE), SAMPLE.name, file_hash(SAMPLE))


def used(log: list[dict]) -> dict:
    out = {k: sum(c.get(k) or 0 for c in log) for k in ("requests", "tokens_in", "tokens_out")}
    done = [c["agent"] for c in log if c.get("agent")]
    out["turns"] = done[0].get("turns") if done else None
    out["ended"] = done[0].get("ended") or "fell back to one request" if done else ""
    return out


def posting(master, cfg, logs, stamp) -> tuple[dict, list[dict]]:
    job = jdextract.prepare_job(POSTING.read_text(encoding="utf-8"), master, cfg, None, logs, stamp)
    by_code = {x.split(" (matches ")[0] for x in job.added}
    read = " | ".join(x for k in ("required_skills", "preferred_skills") for x in job.requirements[k] if x not in by_code)
    found = sum(jdextract._in(x, read) for k in ("required_skills", "preferred_skills") for x in READING[k])
    return {"failed": len(job.dropped), "unusable": len(job.dropped), "found": found}, job.provider_log


def real_posting(master, cfg, logs, text: str) -> tuple[dict, list[dict], dict]:
    """There is no list to compare with here, so what the reading has is counted and shown."""
    job = jdextract.prepare_job(text, master, cfg, None, logs, "b")
    by_code, r = {x.split(" (matches ")[0] for x in job.added}, job.requirements
    read = {k: [x for x in r[k] if x not in by_code] for k in ("required_skills", "preferred_skills", "duties")}
    row = {"required": len(read["required_skills"]), "preferred": len(read["preferred_skills"]), "duties": len(read["duties"]),
           "dropped": len(job.dropped), "missed": len(job.added)}
    return row, job.provider_log, {**read, "dropped": job.dropped, "missed": job.added,
                                   **{k: r[k] for k in ("role_title", "years_required", "degree", "clearance", "citizenship_required", "work_setup")}}


def compare_on_run(args, base: dict) -> int:
    import json
    import sqlite3
    db = Path(args.config).resolve().parent / (base.get("history_file") or "history/history.db")
    con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    row = con.execute("SELECT j.jd_raw, j.company, j.role FROM runs r JOIN jobs j ON j.id = r.job_id WHERE r.id = ?", (args.posting_of_run,)).fetchone()
    con.close()
    if row is None:
        raise SystemExit(f"There is no run {args.posting_of_run} in History.")
    master = json.loads((Path(args.config).resolve().parent / base["master_json"]).read_text(encoding="utf-8"))
    names = args.provider or llm.resolve_providers(base)[1]["extraction"]
    print(f"Posting: {row[2]}, {row[1]}. Providers, in order: {', '.join(names)}")
    rows, said = [], {}
    with tempfile.TemporaryDirectory(prefix="rf_bench_") as logs:
        for mode in ("one request", "agent"):
            cfg = {**base, "agents": mode == "agent", "cache": False, "roles": {**base["roles"], "extraction": list(names)}}
            time.sleep(args.pause if rows else 0)
            started = time.monotonic()
            try:
                found, log, said[mode] = real_posting(master, cfg, logs, row[0])
                who = {"provider": log[-1]["provider"], "retries": len(log[-1]["failed"]), **used(log)}
            except llm.LLMError as e:
                found, who = {}, {"provider": "none", "ended": f"no answer: {str(e)[:120]}"}
            rows.append({"mode": mode, "seconds": round(time.monotonic() - started, 1), **found, **who})
    table(("mode", "provider", "required", "preferred", "duties", "dropped", "missed", "requests", "turns", "seconds", "retries", "tokens_in",
           "tokens_out", "ended"), rows)
    print("\ndropped: terms the posting does not have. missed: skills of your master that the posting names and the AI left out; code adds them.")
    for mode, reading in said.items():
        print(f"\n{mode}:")
        for k, v in reading.items():
            print(f"  {k}: {'; '.join(map(str, v)) if isinstance(v, list) else v}")
    return 0


def table(head, rows) -> None:
    print("\n| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for r in rows:
        print("| " + " | ".join("-" if r.get(k) in (None, "") else str(r[k]) for k in head) + " |")


def resume(master, cfg, logs, stamp, job) -> tuple[dict, list[dict]]:
    ai = run_ai(master, copy.deepcopy(job), {**cfg, "critic_pass": False, "max_retries": 0}, None, logs, stamp, "on", make_selection(master, cfg))
    src = {b["id"]: b["text"] for _, _, b in all_bullets(master)}
    lost = [i for i, b in ai.bullets.items() if b["status"] == "fallback"]
    edited = [i for i, b in ai.bullets.items() if b["status"] == "ok" and b["text"] != src[i]]
    return {"failed": len(ai.attempt_failures[0]), "unusable": len(lost), "edited": len(edited)}, [c for c in ai.provider_log if c["step"] == "tailoring"]


def letter(master, cfg, logs, stamp, job) -> tuple[dict, list[dict]]:
    run = {"id": 1, "status": "verified", "company": job.requirements["company"], "role": job.requirements["role_title"], "jd_raw": job.text,
           "requirements": job.requirements, "plan": {**{k: master.get(k) or [] for k in ("header", "experience", "certifications", "education")},
                                                      "projects": [{**p, "selected": True} for p in master["projects"]]}}
    maker = Maker(run, master, Inputs("cover_letter"), cfg)
    maker._again = lambda chat, sent, answer, first: first         # the first answer is what is measured
    d = maker.write(None, stamp)
    return {"failed": len(d.all_problems), "unusable": sum(bool(s.problems) for s in d.sentences)}, [d.provider]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--provider", action="append", help="a provider in the config (repeatable); default: the first of each step")
    ap.add_argument("--steps", nargs="+", choices=list(STEPS), default=list(STEPS))
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--pause", type=float, default=0, help="seconds between measurements; 65 on a free plan with a limit per minute, "
                    "or one measurement uses up the limit of the next")
    ap.add_argument("--posting-of-run", type=int, metavar="RUN", help="only the posting reader, on the posting of this run in your History")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace", line_buffering=True)
    base = load_config(args.config)
    if args.posting_of_run:
        providers.pick_up_keys(base)
        return compare_on_run(args, base)
    own = load_config(ROOT / "config.example.yaml")         # rules made for the sample, never your project names
    base = {**own, **{k: base[k] for k in ("providers", "roles", "step_timeout_seconds", "temperature", "seed", "reasoning", "reasoning_max_tokens")},
            "projects": {"total": 4, "required": [], "preferred": [], "max_bullets": 2}, "experience_bullets": {},
            "skills": {**own["skills"], "always_keep_categories": []}, "cache": False, "spec_file": str(ROOT / "resume_forge_spec.md")}
    providers.pick_up_keys(base)
    master, rows = sample_master(), []
    with tempfile.TemporaryDirectory(prefix="rf_bench_") as logs:
        # One reading for all resumes and letters, so that they differ only in how they were written
        job = jdextract.JobInfo(clean=jdextract.clean_jd(POSTING.read_text(encoding="utf-8")), requirements={})
        job.requirements, _ = jdextract.filter_requirements(READING, job.clean.text)
        for name in args.provider or [None]:
            for step in args.steps:
                role = STEPS[step]
                chosen = name or llm.resolve_providers(base)[1][role][0]
                for n in range(args.runs):
                    for mode in ("one request", "agent"):
                        cfg = {**base, "agents": mode == "agent", "roles": {**base["roles"], role: [chosen]}}
                        cfg["agent_max_turns"] = agents.MAX_TURNS
                        time.sleep(args.pause if rows else 0)
                        started = time.monotonic()
                        try:
                            call = {"posting": lambda: posting(master, cfg, logs, "b"), "resume": lambda: resume(master, cfg, logs, "b", job),
                                    "letter": lambda: letter(master, cfg, logs, "b", job)}[step]
                            found, log = call()
                            row = {**found, **used(log)}
                        except llm.LLMError as e:
                            row = {**BLANK, "requests": None, "tokens_in": None, "tokens_out": None, "turns": None, "ended": f"no answer: {str(e)[:90]}"}
                        rows.append({"step": step, "provider": chosen, "mode": mode, "seconds": round(time.monotonic() - started, 1), **row})
                        progress.say(f"done: {step}, {chosen}, {mode}")
    head = ("step", "provider", "mode", "failed", "unusable", "edited", "found", "requests", "turns", "seconds", "tokens_in", "tokens_out", "ended")
    table(head, rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
