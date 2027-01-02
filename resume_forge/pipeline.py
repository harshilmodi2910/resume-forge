"""One tailor run, as stages the command line and the UI both call.

    run = TailorRun(cfg, master)
    run.read_posting(jd)      # clean the JD, extract its requirements, build the skills review
    run.approve(approved)     # {skill id: [items]}; what the JD requires can't be left out
    run.tailor()              # the AI's choices and edits, checked and repaired
    run.build()               # .docx and .pdf, fitted to the page limit
    run.score()               # truth check, then Layers A, B and C
    run.improve()             # the honest improvement loop; asks the AI only below the target
    run.finish()              # report, diff, scores, history; the exit code

Messages go through progress.say. A stage started too early, or input a run can't use, raises
RunError with a message for the user."""
from __future__ import annotations

import copy
import re
from datetime import datetime
from pathlib import Path

from .privacy import has_key, hide_keys
from .progress import say
from .textutil import pages_said


class RunError(Exception):
    pass


def ai_steps(cfg: dict) -> list[str]:
    """The AI steps a tailor run uses: extraction reads the JD (spec 5.0), tailoring gets only
    the filtered requirements, the critic is optional, and the improvement loop asks only when
    Layer A is below its target."""
    steps = ["extraction", "tailoring"] + (["critic"] if cfg.get("critic_pass") else [])
    return steps + (["improve"] if (cfg.get("improve") or {}).get("enabled") else [])


def free_model_warning(model: str) -> str | None:
    if str(model).endswith(":free"):
        return f"Warning: {model} is a free model; the provider may log your inputs."
    return None


def warn_if_free(cfg: dict) -> None:
    """Spec 2: one line per model ending in ':free' that a step of this run may use."""
    from .llm import chain
    models = []
    if cfg.get("providers") or "base_url" in cfg:
        for step in ai_steps(cfg):
            models += [p["model"] for p in chain(cfg, step)]
    else:
        models = [cfg.get("model", "")]
    for m in dict.fromkeys(models):
        msg = free_model_warning(m)
        if msg:
            say(msg)


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_") or "Resume"


def missing_terms(card) -> list[str]:
    return [t.term for t in card.match.terms if not t.kind] if card.match else []


KEY_IN_POSTING = ("The posting has text that looks like a key. It was hidden before anything was sent, saved or logged. "
                  "The rest of the posting is used as it is.")


def check_posting(jd: str) -> str:
    """The posting, trimmed, with keys hidden; RunError if there is too little of it to use."""
    jd = hide_keys(jd.strip())
    if len(jd) < 50:
        raise RunError("The job description looks empty or too short.")
    return jd


class TailorRun:
    def __init__(self, cfg: dict, master: dict, *, master_source: str = "", company: str | None = None,
                 role: str | None = None, tag: str | None = None, parent: int | None = None, allow_improve: bool = True):
        from .selection import make_selection
        if has_key([company, role, tag]):
            raise RunError("The company, the role or the tag has text that looks like a key, so nothing was saved or sent.")
        self.cfg, self.master = cfg, master
        self.master_source = master_source or str(cfg.get("master_file", ""))
        self.company, self.role, self.tag, self.parent = company, role, tag, parent
        self.allow_improve = allow_improve
        self.where: dict = {}               # the job's link, source and location, for the Tracker
        self.sel = make_selection(master, cfg)
        for w in self.sel.warnings:
            say(f"Warning: {w}")
        self.jd = self.job = self.review = None
        self._forget_approval()

    def _forget_approval(self) -> None:
        """Everything after the skills review, so skills can be changed and the rest run again."""
        self.approved = self.ai = self.plan = self.fit = self.card = self.gate = self.loop = None
        self.added: list[dict] = []         # skills you added without proof
        self.recorded = self.exit_code = None
        self._scored_files: list[tuple[Path, bytes]] = []
        self.skills_mode = "review"
        self.problems: list[str] = []
        self.check_notes: list[str] = []
        self.improve_lines: list[str] = []
        self.other_notes = list(self.sel.warnings)

    def _need(self, value, before: str) -> None:
        if value is None:
            raise RunError(f"This step needs {before} first.")

    # ------------------------------------------------------------ stages
    def read_posting(self, jd: str) -> None:
        from . import jdextract
        from .llm import chain, check_keys
        from .tailor import resolve_summary_mode
        cfg = self.cfg
        if has_key(jd):
            say(KEY_IN_POSTING)
            self.other_notes.append(KEY_IN_POSTING)
        jd = check_posting(jd)      # cleaned (hidden text, contacts, links) in run_ai, so it can be counted
        for note in check_keys(cfg, ai_steps(cfg)):   # stops here if a step has no key at all
            say(f"Note: {note}")
        self.summary_mode = resolve_summary_mode(cfg["summary"], self.master)
        self.stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        for step in ai_steps(cfg):
            say(f"{step.capitalize()} providers: "
                + " -> ".join(f"{p['name']} ({p['model']})" for p in chain(cfg, step)))
        say(f"Summary: {self.summary_mode}")
        self._use(jd, jdextract.prepare_job(jd, self.master, cfg, None, cfg["logs_dir"], self.stamp))

    def use_reading(self, jd: str, job) -> None:
        """A posting that was read before (a JobInfo). The AI is not asked."""
        from .tailor import resolve_summary_mode
        self.summary_mode = resolve_summary_mode(self.cfg["summary"], self.master)
        self.stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._use(jd, job)

    def _use(self, jd: str, job) -> None:
        from .jdmatch import JDMatcher
        from .skillreview import build_review
        review = build_review(self.master, job.requirements, self.sel, JDMatcher.from_cfg(self.cfg))
        self._forget_approval()
        self.jd, self.job, self.review = jd, job, review

    def approve(self, approved: dict[str, list[str]], mode: str = "review") -> None:
        self._need(self.review, "a job posting")
        known = {(r.sid, r.item) for r in self.review.rows}
        chosen = {(sid, item) for sid, items in approved.items() for item in items}
        if chosen - known:
            raise RunError("These skills are not in your master: "
                           + ", ".join(sorted(i for _, i in chosen - known)) + ".")
        left_out = [r.item for r in self.review.rows if r.locked and (r.sid, r.item) not in chosen]
        if left_out:
            raise RunError(f"The JD requires these skills, so they can't be left out: {', '.join(left_out)}.")
        self._forget_approval()
        for r in self.review.rows:
            r.include = (r.sid, r.item) in chosen
        self.approved, self.added, self.skills_mode = self.review.approved(), self.review.added(), mode
        if mode == "auto":
            say("Skills: the suggestions (--skills auto); " + self.review.summary_lines()[-1])

    def for_ai(self):
        """(the master with only the approved skills, the selection limits): what an answer is made and checked with."""
        self._need(self.approved, "approved skills")
        from .skillreview import restrict_skills
        ai_sel = copy.copy(self.sel)
        ai_sel.always_keep = [s for s in self.sel.always_keep if s in self.approved]
        ai_sel.max_categories = max(self.sel.max_categories, len(self.approved))
        return restrict_skills(self.master, self.approved), ai_sel

    def tailor(self) -> None:
        from .tailor import run_ai
        cfg, (master, ai_sel) = self.cfg, self.for_ai()
        self._tailored(run_ai(master, self.job, cfg, None, cfg["logs_dir"], self.stamp, self.summary_mode, ai_sel), ai_sel)

    def tailor_from(self, answer: dict) -> None:
        """tailor() with an answer pasted from a chat (external.read), which has to pass every check. The AI is not asked."""
        from .external import CHAT, check
        from .tailor import from_answer
        master, ai_sel = self.for_ai()
        found = check({**answer, "cover_letter": []}, run=self)
        if found.resume_failed:
            raise RunError("Some lines of the pasted answer do not pass the checks. Fix them on its page first.")
        self.summary_mode = found.accepted["mode"]
        by = {"step": "tailoring", "call": 0, "provider": CHAT, "model": "pasted", "failed": [], "cached": False}
        self._tailored(from_answer(found.accepted["data"], master, self.job, self.cfg, self.summary_mode, ai_sel, by), ai_sel)

    def _tailored(self, ai, ai_sel) -> None:
        from .added_skills import join
        from .build import author_from_header
        from .tailor import build_plan
        approved = self.approved
        # Skills without proof join here, when the AI has answered: it never sees them, and nothing else is made from them.
        self.plan = join(build_plan(self.master, ai, self.summary_mode, ai.job.text, ai_sel, approved=approved), self.added)
        self.ai = ai
        self.name = author_from_header(self.master["header"])
        self.final_company = self.company or ai.meta.get("company") or "Company"

    def build(self) -> None:
        self._need(self.plan, "a tailored resume")
        from .fit import Fitter, make_converter, page_limit
        from .skillreview import write_review
        from .verify import verify_document
        cfg = self.cfg
        base = f"{safe_name(self.name)}_Resume_{safe_name(self.final_company)}"
        if self.tag:
            base += f"_{safe_name(self.tag)}"
        self.base, self.out_dir = base, Path(cfg["output_dir"])
        self.out_dir.mkdir(parents=True, exist_ok=True)
        docx_path, pdf_path = self.out_dir / f"{base}.docx", self.out_dir / f"{base}.pdf"
        self.skills_json = write_review(self.out_dir / f"{base}_skills.json", self.review, self.skills_mode)

        converter = make_converter(cfg["pdf_engine"], cfg.get("word_timeout_seconds", 120))
        self.converter_name = converter.name
        say(f"Building and fitting to {pages_said(page_limit(cfg))} (pages counted and PDF made with "
            f"{converter.name})...")
        try:
            fit = Fitter(self.plan, self.name, docx_path, pdf_path, converter, cfg["summary"],
                         max_pages=page_limit(cfg)).run()
            problems, self.check_notes = verify_document(fit.docx, fit.pdf, fit.plan, self.name, fit.settings,
                                                         page_limit(cfg))
        finally:
            converter.close()
        if not fit.fits:
            problems.append("Could not fit the resume in the page limit after all fitting steps.")
        self.fit, self.problems = fit, problems

    def score(self) -> None:
        """v2 plan Section 5: the truth check first; scores only when it passes."""
        self._need(self.fit, "a built resume")
        self.profile = None
        if self.ai.job is not None:
            from .scoring.profile import load_profile
            self.profile = load_profile(self.cfg.get("profile_file") or "profile.yaml")
        self._score()

    def _score(self) -> None:
        from .scoring.alone import score_built
        from .scoring.gate import truth_gate
        from .scoring.scorecard import Scorecard
        cfg, ai, fit = self.cfg, self.ai, self.fit
        gate = truth_gate(fit.plan, self.master, cfg, ai.job.text if ai.job else "",
                          ai.job.requirements if ai.job else None, self.problems, ai.critic_flags)
        card = Scorecard(gate)
        if gate.passed:
            card.quality, card.ats, card.match = score_built(fit.plan, fit.settings, fit.docx, fit.pdf, fit.pages, self.master, cfg,
                                                             ai.job, self.profile, matcher=ai.jd_match)
        self.gate, self.card = gate, card

    def gap_groups(self) -> tuple[list[str], list[str], list[str]]:
        """(needs a fact from you, needs a skill you do not have, not worth fixing). What the
        improvement loop is about to take on is left out: see to_improve()."""
        self._need(self.card, "scores")
        if self.card.quality is None:
            return [], [], []
        from .improve import gap_groups, rewordable
        soon = rewordable(self.fit.plan, self.card.quality) if self.wants_improving() else ()
        return gap_groups(self.fit.plan, self.card.quality, missing_terms(self.card), soon)

    def to_improve(self) -> list[str]:
        """The wording problems improve() will try to fix; empty when it will not run."""
        if not self.wants_improving():
            return []
        from .improve import describe, rewordable
        return describe(self.fit.plan, rewordable(self.fit.plan, self.card.quality))

    def wants_improving(self) -> bool:
        icfg = self.cfg.get("improve") or {}
        return bool(self.gate and self.gate.passed and icfg.get("enabled") and self.allow_improve
                    and self.card.quality.score is not None and self.card.quality.score < float(icfg.get("target", 85)))

    def improve(self) -> None:
        self._need(self.card, "scores")
        icfg = self.cfg.get("improve") or {}
        if not (self.gate.passed and icfg.get("enabled") and self.allow_improve):
            return
        for path, data in self._scored_files:       # an earlier try stopped half way through a rebuild
            path.write_bytes(data)
        self._scored_files = [(Path(p), Path(p).read_bytes()) for p in (self.fit.docx, self.fit.pdf)]
        loop = run_improve(self.fit, self.problems, self.card, self.master, self.ai, self.cfg, self.profile,
                           self.name, stamp=self.stamp, notes=self.other_notes)
        self.loop, self.improve_lines = loop, loop.report_lines()
        say(loop.console_line())
        if loop.fit is not self.fit:         # rebuilt at least once: score the files on disk
            self.fit, self.problems = loop.fit, loop.problems
            self._score()

    def finish(self) -> int:
        """Write the report, diff and scores, save the run to history; 0, or 2 with problems."""
        self._need(self.card, "scores")
        if self.recorded is not None:
            raise RunError("This run is already finished.")
        from .added_skills import status
        from .history import config_snapshot, record_run_safe
        from .report import fallback_ids, write_diff, write_report
        from .scoring.scorecard import mark_unverified
        cfg, ai, fit, card, gate = self.cfg, self.ai, self.fit, self.card, self.gate
        if not gate.passed and not Path(fit.docx).stem.endswith("_UNVERIFIED"):      # not twice, if saving is tried again
            fit.docx, fit.pdf = mark_unverified(fit.docx, fit.pdf)
        out = self.out_dir
        for g in self.review.gaps:          # as approved, even if it was changed on the Skills page since
            g.added = any(x["term"] == g.term for x in self.added)
        report = write_report(out / f"{self.base}_report.md", fit=fit, ai=ai, master=self.master, cfg=cfg,
                              summary_mode=self.summary_mode, check_problems=self.problems,
                              check_notes=self.check_notes, converter_name=self.converter_name,
                              other_notes=self.other_notes, score_lines=card.lines(),
                              review_lines=self.review.report_lines(self.skills_mode),
                              improve_lines=self.improve_lines, status=status("verified" if gate.passed else "unverified", len(self.added)))
        scores = card.write_json(out / f"{self.base}_scores.json")
        diff = write_diff(out / f"{self.base}_diff.md", fit.plan)
        s_ = fit.settings
        say(f"\nPages: {fit.pages} (about {fit.length} pages of content)")
        say(f"Fonts: name {s_.name} pt, contact {s_.contact} pt, headings {s_.heading} pt, body {s_.body} pt")
        say(f"Spacing: heading before {s_.heading_before} pt, entry before {s_.entry_before} pt, "
            f"after bullets/skills {s_.bullet_after} pt; margins {s_.margin} in left/right, "
            f"{s_.top_bottom} in top/bottom")
        say(f"Resume: {fit.docx}")
        say(f"PDF:    {fit.pdf}")
        say(f"Report: {report}")
        say(f"Diff:   {diff}")
        say(f"Scores: {scores}")
        say(f"Skills: {self.skills_json}")
        say()
        for line in card.console_lines():
            say(line)
        fb = fallback_ids(fit.plan)
        say(f"Tailoring attempts: {ai.attempts}; repaired by code: {len(ai.repairs)}; "
            f"bullets using master text: {', '.join(fb) if fb else 'none'}")
        if ai.critic_flags:
            say(f"Critic flags: {len(ai.critic_flags)} line(s) fell back to master text (see report).")
        if self.problems:
            say("\nFinal checks found problems:")
            for p in self.problems:
                say(f"  - {p}")
        if not gate.passed:
            say("\nThe truth check failed: the files are marked _UNVERIFIED and have no scores.")
        for r in self.review.rows:          # as approved, even if it was changed on the Skills page since
            r.include = r.item in self.approved.get(r.sid, [])
        code = 2 if (self.problems or not gate.passed) else 0
        scores_dict = card.to_dict()
        scores_dict["improve"] = self.improve_lines
        self.recorded = record_run_safe(
            cfg["history_file"], master=self.master, master_source=self.master_source, jd_raw=self.jd,
            jd_clean=ai.job.text if ai.job else "", company=self.final_company,
            role=self.role or (ai.job.requirements.get("role_title") if ai.job else "") or "",
            requirements=ai.job.requirements if ai.job else None, review=self.review.to_dict(self.skills_mode),
            approved=self.approved, plan=fit.plan, scores=scores_dict,
            report=Path(report).read_text(encoding="utf-8"), diff=Path(diff).read_text(encoding="utf-8"),
            providers=ai.provider_log, config=config_snapshot(cfg), tag=self.tag or "",
            status="verified" if gate.passed else "unverified", exit_code=code,
            files={"docx": fit.docx, "pdf": fit.pdf}, parent=self.parent, where=self.where)
        if self.recorded:
            from . import tracker
            tracker.update(cfg["history_file"])
            say(f"History: saved as run {self.recorded} (python -m resume_forge history show {self.recorded})")
        self.exit_code = code
        return code


def run_improve(fit, problems, card, master, ai, cfg, profile, name, *, stamp, notes):
    """The honest improvement loop (v2 plan, Section 6) on a scored run. Each round's rebuild
    writes the same .docx and .pdf; the result carries the last good fit (loop.fit)."""
    from .fit import Fitter, last_page_fill, make_converter, page_limit
    from .improve import PlanScorer, improve, make_ask
    from .verify import verify_document
    match_fn = None
    if ai.job is not None:
        from .scoring.match import score_match

        def match_fn(plan):
            return score_match(plan, master, ai.job.requirements, ai.job.text, cfg, profile,
                               matcher=ai.jd_match).score

    class RunScorer(PlanScorer):
        def __init__(self):
            fill = last_page_fill(fit.pdf, fit.settings.top_bottom) if fit.pages == 2 else None
            super().__init__(master, cfg, ai.job.text if ai.job else "", ai.job.requirements if ai.job else None,
                             fit.settings, fit.pages, fill, page_limit(cfg), match_fn)
            self.fit, self.problems = fit, list(problems)

        def render(self, plan):
            say("  Rebuilding and fitting the improved resume...")
            conv = make_converter(cfg["pdf_engine"], cfg.get("word_timeout_seconds", 120))
            try:
                f = Fitter(copy.deepcopy(plan), name, self.fit.docx, self.fit.pdf, conv, cfg["summary"],
                           max_pages=page_limit(cfg)).run()
                probs, _ = verify_document(f.docx, f.pdf, f.plan, name, f.settings, page_limit(cfg))
            finally:
                conv.close()
            if not f.fits:
                probs.append("Could not fit the resume in the page limit after all fitting steps.")
            self.fit, self.problems = f, probs
            self.settings, self.pages = f.settings, f.pages
            self.page2_fill = last_page_fill(f.pdf, f.settings.top_bottom) if f.pages == 2 else None
            return f.plan, probs

    scorer = RunScorer()
    icfg = cfg.get("improve") or {}
    fails = [f"{c.name}: {c.detail}" for c in card.ats.checks if c.status == "fail"] if card.ats else []
    ask = make_ask(cfg, cfg["logs_dir"], stamp, master, notes)
    loop = improve(fit.plan, master, scorer, ask,
                   target=float(icfg.get("target", 85)), max_rounds=int(icfg.get("max_rounds", 2)),
                   min_gain=float(icfg.get("min_gain", 1)), layer_c_fails=fails, missing_terms=missing_terms(card),
                   ceiling=card.match.ceiling if card.match else None)
    loop.fit, loop.problems = scorer.fit, scorer.problems
    if chat := getattr(ask, "chat", None):              # for the run's page: whose wording may vary
        ai.provider_log = [*ai.provider_log, *(c for c in chat.log if c.get("no_temperature"))]
    return loop
