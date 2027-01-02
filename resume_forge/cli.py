"""Command line: python -m resume_forge {convert,tailor}."""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import yaml

from .convert import ConversionDeclined, ConversionError, ensure_master
from .extract import ExtractError
from .history import STATUSES as HISTORY_STATUSES
from .pipeline import RunError, TailorRun, ai_steps, free_model_warning, safe_name, warn_if_free  # noqa: F401


def _onoff(v):
    if v is True:
        return "on"
    if v is False:
        return "off"
    return v


LLM_DEFAULTS = {
    "base_url": "https://openrouter.ai/api/v1", "model": "nvidia/nemotron-3.5-super-vl:free",
    "api_key_env": "OPENROUTER_API_KEY", "temperature": 0, "seed": 42, "reasoning": "on",
    "reasoning_max_tokens": 4000, "max_retries": 2, "timeout_seconds": 120, "critic_pass": True,
    "agents": "messages", "agent_max_turns": 8,
}
DEFAULTS = {
    "summary": "auto",
    "experience_bullets": {},
    "projects": {"total": 6, "required": [], "preferred": [], "max_bullets": 2},
    "skills": {"max_categories": 8, "always_keep_categories": [], "min_items_kept_ratio": 0.7},
    "edit_policy": {"min_similarity": 0.6, "max_new_words": 6},
    "project_display_names": {},
    "project_labels": {},
    "output_dir": "output",
    "pdf_engine": "word", "word_timeout_seconds": 120,
    # local settings the spec does not list
    "master_file": "master_resume.docx", "master_json": "master.json", "spec_file": "resume_forge_spec.md",
    "logs_dir": "logs", "max_pages": 2,
    "truth": {"outcome_words": [], "aliases": [], "english_lookalikes": []},
    "jd_match": {"categories": {}},
    "cache": True, "cache_dir": "cache",
    # v2 plan Section 6: runs only when Layer A is below target
    "improve": {"enabled": True, "target": 85, "max_rounds": 2, "min_gain": 1},
    "messages": {},         # cover letters and messages: the limits are in messages.DEFAULT_LIMITS
    # v2 plan Section 7: every master version and run (git-ignored; holds your resume and postings)
    "history_file": "history/history.db", "backup_dir": "history/backups",
}


def load_config(path: str | Path) -> dict:
    """Read config.yaml (spec 2). The llm: block is flattened into top-level keys."""
    path = Path(path)
    if not path.exists() and path.name == "config.yaml" and path.with_name("config.example.yaml").exists():
        raise SystemExit(f"{path} not found. Copy config.example.yaml to config.yaml and put your own "
                         f"values in it.")
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        mark = getattr(e, "problem_mark", None)
        raise SystemExit(f"{path} could not be read"
                         + (f": line {mark.line + 1} is not valid ({e.problem})." if mark else " as UTF-8 text.")) from None
    if not isinstance(cfg or {}, dict):
        raise SystemExit(f"{path} does not hold any settings.")
    return check_config(cfg or {})


def check_config(data: dict) -> dict:
    """The settings a run uses, from what the file holds. SystemExit says what is wrong. The Settings
    page checks with this before it saves."""
    cfg = copy.deepcopy(data)
    llm = dict(cfg.pop("llm", None) or {})
    for k, v in LLM_DEFAULTS.items():
        cfg.setdefault(k, llm.get(k, v))
    cfg["providers"] = dict(llm.get("providers") or {})
    cfg["roles"] = dict(llm.get("roles") or {})
    cfg["step_timeout_seconds"] = llm.get("step_timeout_seconds") or {}
    for k, v in DEFAULTS.items():
        if cfg.get(k) is None:
            cfg[k] = v
        if isinstance(v, dict) and isinstance(cfg[k], dict):
            for kk, vv in v.items():
                cfg[k].setdefault(kk, vv)
    for k in ("summary", "reasoning"):
        cfg[k] = str(_onoff(cfg[k])).lower()
    cfg["critic_pass"] = _onoff(cfg["critic_pass"]) in ("on", "true", "yes", "1", True)
    cfg["pdf_engine"] = str(cfg["pdf_engine"]).lower()
    if cfg["pdf_engine"] not in ("word", "libreoffice"):
        raise SystemExit("pdf_engine in config.yaml must be word or libreoffice.")
    limit = cfg["word_timeout_seconds"]
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 < limit < 86400:
        raise SystemExit("word_timeout_seconds in config.yaml must be a number of seconds above 0 (default 120).")
    if "api_key" in cfg or "api_key" in llm:
        raise SystemExit("config.yaml must not contain an API key. Use the environment variable "
                         f"{cfg['api_key_env']} instead.")
    if not cfg["truth"].get("outcome_words"):
        print("Warning: truth.outcome_words in config.yaml is empty, so V19 (no invented results) "
              "checks nothing.", file=sys.stderr)
    from .llm import LLMError, resolve_providers
    from .messages import limits
    try:
        resolve_providers(cfg)
        limits(cfg)
    except LLMError as e:
        raise SystemExit(str(e)) from None
    return cfg


def open_config(path: str | Path) -> tuple[dict, str]:
    """(settings, ""), or ({}, what is wrong), so the browser can show it instead of stopping."""
    try:
        return load_config(path), ""
    except SystemExit as e:
        return {}, str(e)
    except Exception as e:      # noqa: BLE001 (a value of the wrong kind)
        return {}, f"{path} could not be used ({type(e).__name__}: {e})."


def apply_model_override(cfg: dict, model: str) -> None:
    """--model replaces the model of the main tailoring provider for this run only."""
    from .llm import resolve_providers
    providers, roles = resolve_providers(cfg)
    first = roles["tailoring"][0]
    name = f"{first}+model"
    cfg["providers"] = {**providers, name: {**providers[first], "model": model}}
    cfg["roles"] = {**roles, "tailoring": [name] + roles["tailoring"][1:]}


def apply_provider_overrides(cfg: dict, overrides: list[str]) -> None:
    """--provider STEP=NAME[,NAME...] sets a step's provider list for this run only;
    config.yaml is not changed."""
    from .llm import ROLES, LLMError, resolve_providers
    providers, roles = resolve_providers(cfg)
    for item in overrides or []:
        step, sep, names = item.partition("=")
        step = step.strip()
        names = [n.strip() for n in names.split(",") if n.strip()]
        if not sep or step not in ROLES or not names:
            raise SystemExit(f"--provider {item!r}: use STEP=NAME[,NAME...], STEP one of {', '.join(ROLES)}.")
        unknown = [n for n in names if n not in providers]
        if unknown:
            raise SystemExit(f"--provider {item!r}: unknown provider(s) {', '.join(unknown)}. "
                             f"Providers in config.yaml: {', '.join(providers)}.")
        roles[step] = names
        cfg["picked_steps"] = [*cfg.get("picked_steps", []), step]
    cfg["roles"] = roles
    try:
        resolve_providers(cfg)
    except LLMError as e:
        raise SystemExit(str(e)) from None


def cmd_convert(args, cfg):
    master = ensure_master(args.master or cfg["master_file"], args.master_json or cfg["master_json"],
                           assume_yes=args.yes, dry_run=args.dry_run, force=args.force, cfg=cfg)
    if not args.dry_run:
        from .history import save_master_safe
        save_master_safe(cfg["history_file"], master, str(args.master or cfg["master_file"]),
                         "edited by hand" if master.get("edited_by_hand") else "converted")


def cmd_tailor(args, cfg):
    """The stages of pipeline.TailorRun in order, with the terminal's skills review."""
    from .skillreview import choose_skills

    if args.provider:
        apply_provider_overrides(cfg, args.provider)
    if args.model:
        apply_model_override(cfg, args.model)
    if args.summary:
        cfg["summary"] = args.summary

    warn_if_free(cfg)
    source = args.master or cfg["master_file"]
    master = ensure_master(source, args.master_json or cfg["master_json"],
                           assume_yes=args.yes, dry_run=args.no_save_master, cfg=cfg)
    run = TailorRun(cfg, master, master_source=str(source), company=args.company, tag=args.tag,
                    parent=getattr(args, "parent_run", None), allow_improve=not getattr(args, "no_improve", False))
    if getattr(args, "jd_text", None):          # history retailor: the stored raw JD
        jd = args.jd_text
    elif args.jd == "-":
        jd = sys.stdin.read()
    elif args.jd:
        jd = Path(args.jd).read_text(encoding="utf-8")
    else:
        raise SystemExit("Give a job description with --jd FILE (or --jd - to paste it).")
    run.read_posting(jd)
    run.approve(choose_skills(run.review, args.skills, is_tty=sys.stdin.isatty()), args.skills)
    run.tailor()
    run.build()
    run.score()
    run.improve()
    code = run.finish()
    args.recorded_run = run.recorded
    return code


def _fmt_score(x) -> str:
    return "-" if x is None else f"{x:g}"


def cmd_history(args, cfg, read=input) -> int:
    from .added_skills import status as status_text
    from .history import History, compare_masters
    if hasattr(sys.stdout, "reconfigure"):         # a stored report may hold characters the console lacks
        sys.stdout.reconfigure(errors="replace")
    h = History(cfg.get("history_file") or "history/history.db")
    try:
        c = args.history_cmd
        if c == "list":
            rows = h.runs(company=args.company, status=args.status, limit=args.limit or None)
            if not rows:
                print("No runs" + (" match." if (args.company or args.status) else " saved yet."))
                return 0
            print(f"{'Run':>4}  {'Date':<10}  {'Company':<24} {'Role':<26} {'Master':>6} {'A':>5} {'B':>5} "
                  f"{'C':<5} {'Status':<10} {'Verdict':<12} Tag")
            for r in rows:
                status = r["app_status"] or ("UNVERIFIED" if r["run_status"] != "verified" else "-")
                print(f"{r['id']:>4}  {r['created_at'][:10]:<10}  {(r['company'] or '')[:24]:<24} "
                      f"{(r['role'] or '')[:26]:<26} {('v' + str(r['master_id'])):>6} {_fmt_score(r['layer_a']):>5} "
                      f"{_fmt_score(r['layer_b']):>5} {(r['layer_c'] or '-'):<5} {status:<10} {r['verdict']:<12} "
                      + "  ".join(x for x in (r["tag"], f"(re-tailor of {r['parent_id']})" if r["parent_id"] else "",
                                              f"({status_text(r['run_status'], len(r['added']))})" if r["added"] else "") if x))
            return 0
        if c == "show":
            r = h.run(args.run)
            print(f"Run {r['id']}: {r['company']}, {r['role']}, {r['created_at']}; master version {r['master_id']}; "
                  f"{status_text(r['status'], len(r['added'])).lower() if r['added'] else r['status']}; tool {r['git_commit'] or 'unknown'}, prompt version {r['prompt_version']}")
            if r["parent_id"]:
                print(f"Re-tailor of run {r['parent_id']}.")
            if r["tag"]:
                print(f"Tag: {r['tag']}")
            for f in r["files"]:
                print(f"File: {f['path']} (sha256 {f['sha256'][:12]}..., a copy is stored)")
            if r["status_log"]:
                print("Application status:")
                for x in r["status_log"]:
                    print(f"  {x['date']} {x['status']}" + (f": {x['note']}" if x["note"] else ""))
            print()
            print(r["report"] or "(no report stored)")
            if args.export:
                out = h.export(args.run, args.export)
                print(f"Exported {len(out)} files to {args.export}")
            return 0
        if c == "masters":
            rows = h.masters()
            if not rows:
                print("No master versions saved yet.")
            for m in rows:
                print(f"v{m['id']}  {m['saved_at']}  {m['source_file']}  {m['bullets']} bullets, used by "
                      f"{m['runs']} run(s)" + (f"  ({m['note']})" if m["note"] else ""))
            return 0
        if c == "compare":
            a, b = h.resolve_master(args.a), h.resolve_master(args.b)
            print(f"Master version {a} -> {b}")
            for line in compare_masters(h.master(a)["content"], h.master(b)["content"]):
                print(line)
            return 0
        if c == "delete":
            preview = h.deletion_preview(args.run)
            if not args.yes:
                print(f"This deletes {preview}. Master versions are kept.")
                if read("Delete it? (y/n) ").strip().lower() not in ("y", "yes"):
                    print("Nothing deleted.")
                    return 1
            h.delete_run(args.run)
            print(f"Deleted {preview}. Master versions are kept.")
            return 0
        if c == "mark":
            h.mark(args.run, args.status, args.date, args.note)
            print(f"Run {args.run}: {args.status} on {args.date or 'today'}" + (f" ({args.note})" if args.note else ""))
            return 0
        if c == "tag":
            tag = h.set_tag(args.run, " ".join(args.text))
            print(f"Run {args.run}: " + (f"tagged {tag}" if tag else "no tag"))
            return 0
        if c == "retailor":
            old = h.run(args.run)
            h.close()
            argv = ["tailor", "--skills", args.skills, "--tag", args.tag or "retailor"]
            for p in args.provider or []:
                argv += ["--provider", p]
            if args.no_improve:
                argv.append("--no-improve")
            targs = make_parser().parse_args(argv)
            targs.jd_text, targs.parent_run, targs.company = old["jd_raw"], args.run, old["company"]
            targs.recorded_run = None
            print(f"Re-tailoring run {args.run} ({old['company']}, {old['role']}) against the latest master.")
            code = cmd_tailor(targs, cfg)
            h = History(cfg.get("history_file") or "history/history.db")
            if targs.recorded_run:
                new = h.run(targs.recorded_run)
                print(f"\n{'':<8} {'run ' + str(args.run):>10} {'run ' + str(targs.recorded_run):>10}")
                for name, key, field in (("Layer A", "layer_a", "score"), ("Layer B", "layer_b", "score"),
                                         ("Layer C", "layer_c", "overall")):
                    o = ((old["scores"] or {}).get(key) or {}).get(field)
                    n = ((new["scores"] or {}).get(key) or {}).get(field)
                    print(f"{name:<8} {_fmt_score(o) if not isinstance(o, str) else o:>10} "
                          f"{_fmt_score(n) if not isinstance(n, str) else n:>10}")
                rules = [((x["scores"] or {}).get("layer_a") or {}).get("version") for x in (old, new)]
                if rules[0] != rules[1]:
                    print("Layers A and B can't be compared: one run has the old scoring, the other the new one.")
            return code
        return 1
    except UnicodeError:
        raise
    except (LookupError, ValueError) as e:      # a wrong run number, status or date
        print(str(e).strip("'\""), file=sys.stderr)
        return 1
    finally:
        h.close()


def _score_ceiling(args, cfg, master, out_dir) -> int:
    """score --master --jd FILE: the best Layer B match possible with the whole master. The
    JD's extraction comes from the cache when it can (an AI call otherwise)."""
    import json
    from .scoring.alone import read_posting, score_posting
    from .scoring.match import match_lines

    r = score_posting(read_posting(Path(args.jd).read_text(encoding="utf-8"), master, cfg), master, cfg)
    lines = [f"# Layer B ceiling for {Path(args.jd).name}", "",
             "Every bullet, project, skill and certification of the master counts as shown.", ""]
    lines += match_lines(r, "Layer B: job match with your whole master")
    name = f"{safe_name(Path(args.jd).stem)}_ceiling"
    (out_dir / f"{name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / f"{name}.json").write_text(json.dumps(r.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n".join(lines))
    print(f"Saved: {out_dir / (name + '.md')}")
    return 0


def cmd_score(args, cfg) -> int:
    """score --master: Layer A on every bullet of master.json. score --docx X --pdf Y: Layer C on
    the pair and Layer A on the .docx text (the truth check needs a tailor run)."""
    import json
    from .scoring.alone import score_files, score_master
    from .scoring.scorecard import ats_lines, quality_lines

    out_dir = Path(cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.master:
        path = Path(args.master_json or cfg["master_json"])
        if not path.exists():
            raise SystemExit(f"{path} not found. Run `python -m resume_forge convert` first.")
        master = json.loads(path.read_text(encoding="utf-8"))
        if args.jd:
            return _score_ceiling(args, cfg, master, out_dir)
        _, q = score_master(master, cfg)
        lines = [f"# Layer A score of the master ({path.name})", "",
                 "Every bullet of the master is scored, so verb repeats count across the whole pool.", ""]
        lines += quality_lines(q, "Layer A: resume quality")
        (out_dir / "master_scores.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (out_dir / "master_scores.json").write_text(json.dumps(q.to_dict(), indent=2, ensure_ascii=False),
                                                    encoding="utf-8")
        print("\n".join(lines))
        print(f"Saved: {out_dir / 'master_scores.md'}")
        return 0
    if not (args.docx and args.pdf):
        raise SystemExit("Give --master, or both --docx FILE and --pdf FILE.")
    ats, _, q = score_files(args.docx, args.pdf, cfg)
    lines = ["Truth check: not run (it needs a tailor run with the master)", ""] + ats_lines(ats)
    if q:
        lines += quality_lines(q, "Layer A: resume quality")
    print("\n".join(lines))
    return 0 if ats.overall != "fail" else 2


def cmd_cache_clear(args, cfg) -> int:
    from .cache import clear, count_entries
    root = cfg.get("cache_dir") or "cache"
    what = f"the {args.step} answers in {root}/" if args.step else f"{root}/"
    n = count_entries(root, args.step)
    if n == 0:
        print(f"Nothing cached in {what}.")
        return 0
    if not args.yes:
        reply = input(f"Delete {n} cached AI answer{'s' if n != 1 else ''} ({what})? [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            print("Nothing deleted.")
            return 1
    print(f"Deleted {clear(root, args.step)} cached AI answer{'s' if n != 1 else ''} ({what}).")
    return 0


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="resume_forge", description="JD-tailored, ATS-safe resume builder")
    ap.add_argument("--config", default="config.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("convert", help="convert the master resume to master.json")
    c.add_argument("--master", help="master resume (.docx or .pdf)")
    c.add_argument("--master-json", help="where to write master.json")
    c.add_argument("--yes", action="store_true", help="save without asking")
    c.add_argument("--dry-run", action="store_true", help="show the summary, save nothing")
    c.add_argument("--force", action="store_true", help="convert even if the file is unchanged")

    t = sub.add_parser("tailor", help="build a tailored resume for one job description")
    t.add_argument("--jd", help="job description .txt file, or - to read from stdin")
    t.add_argument("--master", help="master resume (.docx or .pdf)")
    t.add_argument("--master-json", help="path of master.json")
    t.add_argument("--model", help="override the model in config.yaml")
    t.add_argument("--summary", choices=["on", "off", "auto"], help="override the summary setting")
    t.add_argument("--skills", choices=["review", "auto"], default="review",
                   help="review: list every master skill and approve the Skills before tailoring (default); "
                        "auto: use the suggestions without asking")
    t.add_argument("--no-improve", action="store_true",
                   help="skip the honest improvement loop (it runs only when Layer A is below its target)")
    t.add_argument("--company", help="company name for the file names")
    t.add_argument("--tag", help="extra text for the file names (for example the model)")
    t.add_argument("--yes", action="store_true", help="save master.json without asking if it needs converting")
    t.add_argument("--no-save-master", action="store_true",
                   help="convert the master resume in memory for this run; never write master.json")
    t.add_argument("--provider", action="append", metavar="STEP=NAME[,NAME]",
                   help="this run only: providers for a step, e.g. tailoring=groq (repeatable)")
    t.add_argument("--no-cache", nargs="*", choices=["extraction", "tailoring", "critic", "improve"], metavar="STEP",
                   help="ask the AI again instead of reusing cached answers, for every step or only "
                        "the steps named (fresh answers are still saved)")

    sc = sub.add_parser("score", help="score the master (Layer A) or an exported .docx/.pdf pair")
    sc.add_argument("--master", action="store_true", help="score every bullet of master.json on Layer A")
    sc.add_argument("--master-json", help="path of master.json")
    sc.add_argument("--jd", help="with --master: the best job match (Layer B) possible with the whole master")
    sc.add_argument("--docx", help="exported .docx to check")
    sc.add_argument("--pdf", help="exported .pdf to check")

    k = sub.add_parser("cache", help="manage cached AI answers")
    ksub = k.add_subparsers(dest="cache_cmd", required=True)
    kc = ksub.add_parser("clear", help="delete cached AI answers (asks first)")
    kc.add_argument("--step", choices=["extraction", "tailoring", "critic", "improve", "messages"], help="clear only this step")
    kc.add_argument("--yes", action="store_true", help="delete without asking")

    hi = sub.add_parser("history", help="past runs and master versions (history/history.db)")
    hs = hi.add_subparsers(dest="history_cmd", required=True)
    hl = hs.add_parser("list", help="list past runs, newest first")
    hl.add_argument("--company", help="only runs for this company (part of the name is enough)")
    hl.add_argument("--status", choices=list(HISTORY_STATUSES), help="only runs whose latest status is this")
    hl.add_argument("--limit", type=int, default=20, help="at most this many runs (0: all)")
    hw = hs.add_parser("show", help="show one run exactly as it was")
    hw.add_argument("run", type=int)
    hw.add_argument("--export", metavar="DIR", help="write its report, diff, scores, master.json, JD and files here")
    hs.add_parser("masters", help="list master versions")
    hc = hs.add_parser("compare", help="compare two master versions (a number, latest or run:N)")
    hc.add_argument("a")
    hc.add_argument("b", nargs="?", default="latest")
    hr = hs.add_parser("retailor", help="tailor a past job again against the latest master")
    hr.add_argument("run", type=int)
    hr.add_argument("--skills", choices=["review", "auto"], default="review")
    hr.add_argument("--tag", help="extra text for the file names (default: retailor)")
    hr.add_argument("--provider", action="append", metavar="STEP=NAME[,NAME]")
    hr.add_argument("--no-improve", action="store_true")
    hd = hs.add_parser("delete", help="delete a run (asks first)")
    hd.add_argument("run", type=int)
    hd.add_argument("--yes", action="store_true", help="delete without asking")
    hm = hs.add_parser("mark", help="record an application status for a run")
    hm.add_argument("run", type=int)
    hm.add_argument("--status", required=True, choices=list(HISTORY_STATUSES))
    hm.add_argument("--note", default="")
    hm.add_argument("--date", help="YYYY-MM-DD (default: today)")

    ht = hs.add_parser("tag", help="set your own label for a run")
    ht.add_argument("run", type=int)
    ht.add_argument("text", nargs="+", help='the label, for example "second try" ("" removes it)')

    u = sub.add_parser("ui", help="open the dashboard in your browser (this computer only)")
    u.add_argument("--port", type=int, default=8000)
    u.add_argument("--no-browser", action="store_true", help="only print the address")
    return ap


def main(argv=None):
    ap = make_parser()
    args = ap.parse_args(argv)
    if args.cmd == "ui":                      # opens on Settings when config.yaml can't be used
        from .web.app import serve
        cfg, problem = open_config(args.config)
        return serve(cfg, port=args.port, open_browser=not args.no_browser, problem=problem, config=args.config)
    cfg = load_config(args.config)
    no_cache = getattr(args, "no_cache", None)
    if no_cache is not None:                  # --no-cache: every step; --no-cache STEP...: those only
        cfg["cache_read"] = list(no_cache) if no_cache else False
    try:
        if args.cmd == "convert":
            return cmd_convert(args, cfg) or 0
        if args.cmd == "cache":
            return cmd_cache_clear(args, cfg)
        if args.cmd == "score":
            return cmd_score(args, cfg)
        if args.cmd == "history":
            return cmd_history(args, cfg)
        return cmd_tailor(args, cfg)
    except (ConversionError, ExtractError) as e:
        print(f"Conversion failed:\n{e}", file=sys.stderr)
        return 1
    except ConversionDeclined as e:
        print(str(e), file=sys.stderr)
        return 1
    except Exception as e:  # known runtime errors get a clean message
        from .fit import PdfError
        from .llm import LLMError
        from .privacy import PrivacyError
        if isinstance(e, (LLMError, PrivacyError, PdfError, RunError)):
            print(str(e), file=sys.stderr)
            return 1
        raise
