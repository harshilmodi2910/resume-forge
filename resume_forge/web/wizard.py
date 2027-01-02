"""The New application wizard's work: one job at a time, on a thread of its own.

A job is one pipeline.TailorRun and the form it came from. It has three parts that take a while:
reading the posting, tailoring, and improving. You review the skills after the first and the
scores after the second; the third also saves the run, once. The pages ask a job where
it is (where()) and what it is doing (status()). Jobs live in memory only: a finished run is in
the history file, and an unfinished one is gone when the server stops.

A MessageJob writes one cover letter or message for a finished run, one at a time with the rest."""
from __future__ import annotations

import copy
import re
import secrets
import sys
import threading
import time
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

from .. import signs, tracker
from ..convert import ConversionError
from ..extract import ExtractError
from ..fit import PdfError, page_limit
from ..llm import LLMError
from ..pipeline import RunError, TailorRun
from ..privacy import PrivacyError, hide_keys, log_exchange
from ..progress import listen, say
from ..reading import since_last
from ..textutil import pages_said
from .wording import plain

KNOWN = (ConversionError, ExtractError, LLMError, PdfError, PrivacyError, RunError, SystemExit)
KEEP_JOBS = 10
KEEP_MESSAGES = 200
WHERE = ("link", "source", "location")                  # the boxes for the Tracker


def where_of(form: dict) -> dict:
    return {k: form.get(k) or "" for k in WHERE}


class Busy(Exception):
    def __init__(self):
        super().__init__("Something else is being worked on. Word and the output files are shared, so "
                         "they run one at a time.")


class Asking(Exception):
    """The text has leftovers: the work waits for you before a file is made."""


class Stopping(Exception):
    """The server is closing: no further step is started."""


# What the scene on the working page shows, by the first word of a stage (templates/scene.html).
LOOKS = {"Read": "read", "Tailor": "write", "Write": "write", "Improve": "write", "Check": "check", "Score": "check", "Build": "build", "Make": "build", "Save": "save"}


@dataclass
class Stage:
    label: str
    run: Callable[[], str | None]           # returns why it was skipped, or None
    status: str = "waiting"                 # waiting, working, done, skipped or failed
    note: str = ""

    @property
    def look(self) -> str:
        return LOOKS.get(self.label.split()[0], "write")


class Work:
    """What every job has: where it is, and what it is doing."""

    def __init__(self, part: str):
        self.id = secrets.token_hex(8)
        self.part, self.state = part, "ready"           # state: working, failed, asking or ready
        self.stages: list[Stage] = []
        self.messages: list[str] = []
        self.error = ""
        self.started = self.ended = 0.0

    def status(self) -> dict:
        end = time.monotonic() if self.state == "working" else self.ended
        return {"state": self.state, "next": self.where(), "seconds": int(end - self.started),
                "stages": [{"label": s.label, "status": s.status, "note": s.note, "look": s.look} for s in self.stages],
                "messages": list(self.messages)}

    def _heard(self, text: str) -> None:
        self.messages += [line.strip() for line in plain(str(text)).splitlines() if line.strip()]
        del self.messages[:-KEEP_MESSAGES]


def keep_error(e: BaseException, logs_dir=None) -> str:
    """Write an unexpected error to a log of its own. What the page says about it: linked() makes the log's name a link."""
    details = "".join(traceback.format_exception(e))
    print(hide_keys(details), file=sys.stderr)
    said = "Something unexpected went wrong."
    try:
        return f"{said} The details are in {log_exchange(logs_dir or 'logs', 'error', {'error': details.splitlines()}).name}."
    except OSError:
        return f"{said} The details could not be written to the logs."


class Job(Work):
    def __init__(self, cfg: dict, master: dict, source: str, form: dict):
        super().__init__("reading")
        self.cfg, self.master, self.source, self.form = copy.deepcopy(cfg), master, source, form
        self._use_options()
        self.run: TailorRun | None = None
        self.scores: dict | None = None                 # before improving
        self.gaps: dict[str, list[str]] = {}
        self.skipped = ""                               # why Improve does not run
        self.reading_note: dict = {}                    # who read the posting, and what changed since an earlier run
        self.asked = False                              # whether to add a skill the master does not have: once per application
        self.boxes: dict = {}                           # for a cover letter written in a chat
        self.questions: list[dict] = []                 # of the application form, as typed; saved with the run
        self.chat: int | None = None                    # the text block that was copied for an AI chat
        self.answer: dict | None = None                 # what was pasted back; then the AI is not asked
        self.letter: int | None = None                  # the cover letter that came with it, once it is saved
        self.no_letter = ""                             # why there is none

    @classmethod
    def from_chat(cls, cfg: dict, master: dict, source: str, chat: dict) -> "Job":
        """The application that a saved text block belongs to, at Skills, with the skills approved then. The AI is not asked."""
        from ..external import saved_reading
        from ..history import History
        data = chat["data"]
        job = cls(cfg, master, source, dict(data["form"]))
        h = History(cfg["history_file"])
        try:
            again = job.form.get("again")
            job.form["again"] = again if again and h.exists(again) else None
        finally:
            h.close()
        job.run = job._new_run()
        job.run.use_reading(data["jd"], saved_reading(data["reading"]))
        known = {(r.sid, r.item) for r in job.run.review.rows}
        kept = {(sid, i) for sid, items in data["approved"].items() for i in items} & known
        for r in job.run.review.rows:
            r.include = r.locked or (r.sid, r.item) in kept
        for g in job.run.review.gaps:
            g.added = g.term in (data.get("added") or [])
        job.asked = bool(job.run.review.added())
        job.boxes, job.chat, job.questions = dict(data["boxes"]), chat["id"], list(data.get("questions") or [])
        return job

    def to_save(self, approved: dict) -> dict:
        """What from_chat() needs."""
        from ..external import reading_to_save
        return {"form": self.form, "jd": self.run.jd, "reading": reading_to_save(self.run.job), "approved": approved, "boxes": self.boxes, "questions": self.questions,
                "added": [x["term"] for x in self.run.review.added()]}

    def _use_options(self) -> None:
        """What the tailor command's options do, in this application's own copy of the settings."""
        f = self.form
        if f.get("providers"):
            from ..cli import apply_provider_overrides
            apply_provider_overrides(self.cfg, [f"{step}={name}" for step, name in f["providers"].items()])
        if f.get("summary"):
            self.cfg["summary"] = f["summary"]
        if f.get("fresh"):
            self.cfg["cache_read"] = list(f["fresh"])

    def _new_run(self) -> TailorRun:
        f = self.form
        again = f.get("again") or None              # the run this one is re-tailored from; its files keep their names
        run = TailorRun(self.cfg, self.master, master_source=self.source, company=f["company"] or None,
                        role=f["role"] or None, parent=again, tag=f.get("tag") or ("retailor" if again else None),
                        allow_improve=not f.get("skip_improve"))
        run.where = where_of(f)
        return run

    # ------------------------------------------------------------ the three parts
    def reading(self) -> list[Stage]:
        def read():
            run = self._new_run()
            run.read_posting(self.form["jd"])
            self.run = run
        return [Stage("Read the posting and match your skills", read)]

    def tailoring(self) -> list[Stage]:
        run = self.run
        self.scores, self.gaps, self.skipped = None, {}, ""

        def tailor():
            run.approve(run.review.approved(), "browser")
            if self.answer is None:
                run.tailor()
            else:
                run.allow_improve = False
                run.tailor_from(self.answer)

        def score():
            run.score()
            self.scores, self.skipped = run.card.to_dict(), self._why_skipped()
            self.reading_note = since_last(self.cfg["history_file"], run.jd, run.job.requirements, run.job.provider_log, run.parent)
            facts, skills, small = run.gap_groups()
            self.gaps = {"Improve will try": run.to_improve(), "Needs a fact from you": facts,
                         "Needs a skill you do not have": skills, "Not worth fixing": small}
            if self.answer is not None:
                from ..improve import describe, rewordable
                weak = describe(run.fit.plan, rewordable(run.fit.plan, run.card.quality)) if run.gate.passed else []
                del self.gaps["Improve will try"]
                self.gaps = {"Weak wording": weak, **self.gaps}
        return [Stage("Tailor the wording" if self.answer is None else "Check the pasted lines once more", tailor), Stage("Build the files and fit the pages", run.build),
                Stage("Score the resume", score)]

    def _why_skipped(self) -> str:
        run, icfg = self.run, self.cfg.get("improve") or {}
        if not run.gate.passed:
            return "The truth check failed, so there is nothing to improve yet."
        if self.answer is not None:
            return "The AI is not asked when the content comes from an AI chat."
        if not run.allow_improve:
            return "You chose to skip it for this application."
        if not icfg.get("enabled"):
            return "Switched off in Settings."
        if not run.wants_improving():
            return f"Resume quality is already {run.card.quality.score:g}, and the target is {float(icfg.get('target', 85)):g}."
        return ""

    def improving(self) -> list[Stage]:
        run = self.run

        def improve():
            if run.loop is None:                    # not again when only saving is tried again
                run.improve()
            return self.skipped

        def save():
            if run.recorded is None:
                run.finish()
            if run.recorded is None:
                raise RunError(f"The resume was made, but the run could not be saved to History. The files "
                               f"are {run.fit.docx} and {run.fit.pdf}.")
            self._keep_questions()
            if self.answer is not None:         # not when you copied a block and then tailored with the AI
                self._finish_chat(run=run.recorded)

        def write_letter():
            if self.letter is None:
                self._letter_from_chat()
            return self.no_letter
        letter = [Stage("Check the cover letter and make its files", write_letter)] if (self.answer or {}).get("cover_letter") else []
        return [Stage("Improve weak wording", improve), Stage("Save the run", save), *letter]

    def _keep_questions(self) -> None:
        """The questions you typed at Skills go into the run, without answers yet."""
        from ..history import History
        if self.questions:
            h = History(self.cfg["history_file"])
            try:
                if not h.questions(self.run.recorded):          # saving was tried again
                    h.save_questions(self.run.recorded, [(q, None) for q in self.questions])
            finally:
                h.close()

    def _finish_chat(self, **made) -> None:
        from ..history import History
        h = History(self.cfg["history_file"])
        try:
            h.finish_chat(self.chat, **made)
        finally:
            h.close()

    def _letter_from_chat(self) -> None:
        """The letter of the pasted answer, checked against the resume as it was built and saved with its run."""
        from ..history import History
        from ..external import letter_maker
        from ..messages import make_letter
        h = History(self.cfg["history_file"])
        try:
            r = h.run(self.run.recorded)
            if r["status"] != "verified":
                self.no_letter = "The resume did not pass its checks, so no letter is made from it."
                return
            maker = letter_maker(r, h.master(r["master_id"])["content"], self.boxes, self.cfg)
            draft, _ = maker.pasted(self.answer["cover_letter"])
            self.letter = h.save_message(r["id"], maker.inputs, draft, make_letter(maker, draft))
            h.finish_chat(self.chat, message=self.letter)
        finally:
            h.close()
        tracker.update(self.cfg["history_file"])

    # ------------------------------------------------------------ what the pages show
    @property
    def url(self) -> str:
        return f"/new/{self.id}"

    def where(self) -> str:
        """The page for what comes next."""
        if self.part == "reading":
            return self.url + ("/skills" if self.state == "ready" else "")
        if self.part == "tailoring":
            return self.url + ("/score" if self.state == "ready" else "/tailor")
        return self.url + "/improve"

    def reached(self, step: str) -> bool:
        """Whether this step's page can be opened now."""
        if step == "skills":        # they can be changed, except while they are being used
            return self.run is not None and self.state != "working" and self.answer is None
        if step == "score":
            return self.part == "improving" or self.part == "tailoring" and self.state == "ready"
        return self.finished

    @property
    def finished(self) -> bool:
        return self.part == "improving" and self.state == "ready"

    @property
    def name(self) -> str:
        f, req = self.form, self.run.job.requirements if self.run else {}
        return ", ".join(x for x in (f["role"] or req.get("role_title"), f["company"] or req.get("company")) if x) \
            or "New application"


class MessageJob(Work):
    """For a run or a Letters entry: write a message (mid is None), or make an edited cover letter's files again (draft is given)."""

    def __init__(self, maker, base: str, db: str, earlier: int | None = None, draft=None, mid: int | None = None, chat: int | None = None):
        super().__init__("making")
        self.maker, self.base, self.db, self.earlier, self.draft, self.mid = maker, base, db, earlier, draft, mid
        self.files: dict | None = None
        self.edit, self.chat = mid is not None, chat        # chat: the draft is a pasted answer to this text block
        self.left: list[dict] = []

    sure = away = False                 # you said to build it with its leftovers; you went back to fix them

    def signs(self) -> list[dict]:
        r = self.maker.run
        return signs.of_draft(self.draft, r["company"] or "", r["role"] or "", "Cover letter")

    def ask(self) -> None:
        """Before the first file: stop if the text still has placeholders or what a chatbot said."""
        if not self.sure:
            self.left = signs.leftovers(self.signs())
            if self.left:
                raise Asking

    @property
    def fix(self) -> bool:
        """Going back is a step of its own here: the text is not in a form yet."""
        return not self.chat

    def making(self) -> list[Stage]:
        from ..history import History
        from ..messages import make_letter
        rid, inputs = self.maker.run["id"], self.maker.inputs

        def write():
            if self.draft is None:                      # not again when only the rest is tried again
                self.draft = self.maker.write()

        def make():
            self.ask()
            self.files = make_letter(self.maker, self.draft)

        def save():
            h = History(self.db)
            try:
                if self.edit:
                    h.update_message(rid, self.mid, self.draft, self.files)
                else:
                    self.mid = h.save_message(rid, inputs, self.draft, self.files, self.earlier)
                    if self.chat:
                        h.finish_chat(self.chat, message=self.mid)
            finally:
                h.close()
            if self.files:
                tracker.update(self.db)
        return [*([] if self.edit or self.chat else [Stage("Write the text and check it", write)]),
                *([Stage("Make the Word and PDF files", make)] if inputs.kind == "cover_letter" else []),
                Stage("Save it to History", save)]

    @property
    def url(self) -> str:
        return f"/messages/{self.id}"

    def where(self) -> str:
        return f"{self.base}/messages/{self.mid}" if self.finished else self.url

    @property
    def finished(self) -> bool:
        return self.part == "making" and self.state == "ready"

    @property
    def name(self) -> str:
        from ..messages import KINDS
        return KINDS[self.maker.inputs.kind]

    @property
    def owner(self) -> int | str | None:
        """The run or the Letters entry it is for."""
        return self.maker.run["id"]

    @property
    def back(self) -> str:
        return f"/paste/{self.chat}" if self.chat and self.state == "asking" else f"{self.base}/messages"

    def same(self, other: "MessageJob") -> bool:
        return type(self) is type(other) and (self.maker.run["id"], self.maker.inputs, self.earlier, self.edit) == \
            (other.maker.run["id"], other.maker.inputs, other.earlier, other.edit)


class ConvertJob(MessageJob):
    """A letter you pasted: make its files and save it (pasted_letter.py). No AI is asked."""

    def __init__(self, cfg: dict, form: dict, draft, plan: dict, rid: int | str | None = None, mid: int | None = None,
                 master: dict | None = None, resume: bytes | None = None):
        Work.__init__(self, "making")
        self.cfg, self.form, self.draft, self.plan, self.rid, self.mid, self.master, self.resume = copy.deepcopy(cfg), form, draft, plan, rid, mid, master, resume
        self.edit, self.files, self.chat, self.left = mid is not None, None, None, []

    fix = False

    def signs(self) -> list[dict]:
        return signs.of_draft(self.draft, where="Cover letter")

    def making(self) -> list[Stage]:
        from ..history import History
        from ..pasted_letter import inputs, make_files

        def make():
            self.ask()
            self.files = make_files(self.draft, self.plan, self.cfg, self.resume)

        def save():
            h = History(self.cfg["history_file"])
            try:
                self.rid, self.mid = h.save_pasted(self.rid, inputs(self.form), self.draft, self.files, master=self.master, plan=self.plan, mid=self.mid,
                                                   where=where_of(self.form))
            finally:
                h.close()
            tracker.update(self.cfg["history_file"])
        return [Stage("Make the Word and PDF files, and fit them to one page", make), Stage("Save it to History", save)]

    @property
    def base(self) -> str:
        if self.form.get("base"):                       # the application it was started from
            return self.form["base"]
        return "/letters" if self.rid is None else f"/letters/{self.rid[1:]}" if isinstance(self.rid, str) else f"/runs/{self.rid}"

    @property
    def owner(self) -> int | str | None:
        return self.rid

    @property
    def back(self) -> str:
        """The form, with what was typed."""
        return f"/convert?job={self.id}"

    @property
    def name(self) -> str:
        return "Cover letter"

    def same(self, other: MessageJob) -> bool:
        return type(self) is type(other) and self.form == other.form


class FilesJob(ConvertJob):
    """Just want file: a pasted resume, a pasted letter or both, made as they are, checked, scored and saved (pasted_resume.py,
    pasted_score.py). An AI reads only the posting. Nothing in the check or the scoring stops the files."""

    def __init__(self, cfg: dict, form: dict, master: dict, pasted, draft):
        plan = {"header": list(master["header"]), "header_links": list(master.get("header_links") or [])}
        super().__init__(cfg, form, draft, plan, master=master)
        self.pasted, self.data, self.checked, self.posting = pasted, {}, None, None
        self.files = {}

    def signs(self) -> list[dict]:
        from ..pasted_resume import missing_skills
        out = []
        if self.pasted:
            out += signs.of_pasted(self.pasted, self.master, None, missing_skills(self.pasted, self.master, self.cfg), self.form["company"], self.form["role"], "Resume")
            out += signs.in_letter("", boxes=[self.form["company"]], where="Resume")
        return out + (signs.of_draft(self.draft, where="Cover letter") if self.draft else [])

    def scoring(self) -> list[Stage]:
        """The check, the reading and the scores. A problem in the last two is said on the page, and the work goes on."""
        from .. import pasted_resume, pasted_score
        from ..scoring import alone
        self.data.update(score=None, not_scored="", reading={}, older=False, again="")
        if not self.pasted:
            self.data["not_scored"] = "there is no resume"
            return []
        jd = (self.form.get("posting") or "").strip()
        self.data.update(look=None, added=[])

        def safely(what: str, do: Callable[[], None]) -> str | None:
            try:
                do()
                return None
            except KNOWN as e:
                why = hide_keys(str(e))
            except Exception as e:  # noqa: BLE001 (the page names the log)
                why = keep_error(e, self.cfg.get("logs_dir"))
            self.data["not_scored"] = f"{what}. {why}"
            return self.data["not_scored"]

        def check():
            def compare():
                self.data["added"] = pasted_resume.missing_skills(self.pasted, self.master, self.cfg)
                self.checked = pasted_resume.check(self.pasted, self.master, self.cfg)
                self.data["look"] = pasted_resume.to_look_at(self.checked)
            return safely("the check against your master did not work", compare)

        def read():
            def ask():
                self.posting = alone.read_posting(jd, self.master, self.cfg)
                self.data["reading"] = since_last(self.cfg["history_file"], jd, self.posting.requirements, self.posting.provider_log)
            if self.data["not_scored"]:
                return "Not scored"
            return safely("the posting could not be read", ask)

        def score():
            if self.data["not_scored"]:
                return "Not scored"

            def count():
                import tempfile
                from pathlib import Path
                with tempfile.TemporaryDirectory(prefix="rf_score_", ignore_cleanup_errors=True) as folder:
                    files = {}
                    for kind in ("docx", "pdf"):
                        name, content = self.made_file(f"resume_{kind}")
                        files[kind] = Path(folder) / name
                        files[kind].write_bytes(content)
                    self.data["score"] = pasted_score.score(self.pasted, self.master, self.cfg, self.posting, files=files, look=self.data["resume"]["look"],
                                                            pages=self.data["resume"]["pages"], to_look_at=self.data["look"])
            return safely("the scoring did not work", count)
        out = [Stage("Check the resume against your master", check)]
        if not jd:
            self.data["not_scored"] = "no job posting"
            return out
        return [*out, Stage("Read the posting", read), Stage("Score the resume", score)]

    def made_file(self, kind: str) -> tuple[str, bytes]:
        path = self.files[kind]
        return path.name, path.read_bytes()

    def making(self) -> list[Stage]:
        from ..history import History
        from ..pasted_letter import letter_check
        from ..pasted_letter import make_files as make_letter
        from ..pasted_resume import make_files, make_plan, notes

        def resume():
            if "resume" in self.data:                   # only what failed is done again
                return
            self.ask()
            made = make_files(make_plan(self.pasted, self.master), self.cfg, self.form["company"])
            missing, others = notes(self.pasted, self.master, self.cfg)
            self.files.update({f"resume_{k}": p for k, p in made.files.items()})
            self.data["resume"] = {"missing": missing, "notes": others, "ignored": self.pasted.ignored, "adjustments": made.adjustments,
                                   "pages": made.pages, "cut": made.cut, "look": made.look, "limit": made.limit}

        def letter():
            if "letter" in self.data:
                return
            self.ask()
            files = make_letter(self.draft, self.plan, self.cfg, keep=True)
            self.files.update({f"letter_{k}": p for k, p in files.items()})
            self.data["letter"] = self.draft.to_dict()
            self.data["letter_check"] = letter_check(self.draft.paragraphs, self.form["company"], self.form["role"], self.cfg) + self.draft.pdf_check

        def save():
            h = History(self.cfg["history_file"])
            try:
                self.mid = h.save_made(master=self.master, form={k: v for k, v in self.form.items() if k not in ("earlier", *WHERE)}, data=self.data, checked=self.checked,
                                       files=self.files, earlier=int(self.form["earlier"]) if self.form["earlier"] else None, where=where_of(self.form))
            finally:
                h.close()
            tracker.update(self.cfg["history_file"])
        return [*([Stage(f"Make the resume, and fit it to {pages_said(page_limit(self.cfg), words=True)}", resume)] if self.pasted else []),
                *([Stage("Make the cover letter, and fit it to one page", letter)] if self.draft else []), *self.scoring(), Stage("Save it to History", save)]

    @property
    def base(self) -> str:
        return "/paste"

    def where(self) -> str:
        return f"/paste/files/{self.mid}" if self.finished else self.url

    @property
    def back(self) -> str:
        return f"/paste/files?job={self.id}"

    @property
    def name(self) -> str:
        return "Files"


class ScoreFilesJob(FilesJob):
    """Score again: check a saved entry against the master as it is now, read its posting and score it. No file is made."""

    def __init__(self, cfg: dict, entry: dict, master: dict, pasted):
        super().__init__(cfg, entry["form"], master, pasted, None)
        self.mid, self.data = entry["id"], copy.deepcopy(entry["data"])
        self.saved = {f["kind"]: (re.split(r"[\\/]", f["path"])[-1], f["data"]) for f in entry["files"]}

    def made_file(self, kind: str) -> tuple[str, bytes]:
        return self.saved[kind]

    def making(self) -> list[Stage]:
        from ..history import History

        before = self.data.get("score"), self.data.get("reading") or {}

        def save():
            if self.data["not_scored"] and before[0]:           # scores are not lost because an AI is down today
                self.data.update(score=before[0], reading=before[1], again=self.data["not_scored"], not_scored="", older=True)
            elif before[0] and not (before[0].get("layer_a") or {}).get("version"):     # by the older rules: kept below the new one
                self.data["old_score"] = before[0]
            h = History(self.cfg["history_file"])
            try:
                h.save_check(self.mid, self.checked or [], self.data)
            finally:
                h.close()
            tracker.update(self.cfg["history_file"])
        return [*self.scoring(), Stage("Save it to History", save)]

    @property
    def back(self) -> str:
        return f"/paste/files/{self.mid}"

    @property
    def name(self) -> str:
        return "Scores"

    def same(self, other: MessageJob) -> bool:
        return type(self) is type(other) and self.mid == other.mid


class LetterJob(Work):
    """The posting for a letter or message without a run. What is read here is saved as New application saves it."""

    def __init__(self, cfg: dict, master: dict, form: dict):
        super().__init__("reading")
        self.cfg, self.master, self.form, self.posting, self.upload = copy.deepcopy(cfg), master, form, None, None
        self.reading_note: dict = {}

    def reading(self) -> list[Stage]:
        from ..scoring import alone

        def read():
            self.posting = alone.read_posting(self.form["jd"], self.master, self.cfg)
            self.reading_note = since_last(self.cfg["history_file"], self.form["jd"].strip(), self.posting.requirements, self.posting.provider_log)
        return [Stage("Read the posting", read)]

    @property
    def url(self) -> str:
        return f"/letters/reading/{self.id}"

    def where(self) -> str:
        return self.url + ("/source" if self.finished else "")

    @property
    def finished(self) -> bool:
        return self.state == "ready" and self.posting is not None

    def _said(self, box: str, key: str) -> str:
        return self.form[box] or str((self.posting.requirements if self.posting else {}).get(key) or "")

    @property
    def company(self) -> str:
        return self._said("company", "company")

    @property
    def role(self) -> str:
        return self._said("role", "role_title")

    @property
    def name(self) -> str:
        return ", ".join(x for x in (self.role, self.company) if x) or "Letters"


class PreviewJob(Work):
    """The Word file and PDF of a master that is not saved. They are kept in memory only."""

    def __init__(self, cfg: dict, master: dict):
        super().__init__("making")
        self.cfg, self.master, self.files = cfg, master, {}

    def making(self) -> list[Stage]:
        import tempfile
        from pathlib import Path

        from .. import fit
        from ..master import to_docx

        def word():
            self.files = {"docx": to_docx(self.master)}

        def pdf():
            with tempfile.TemporaryDirectory(prefix="rf_preview_", ignore_cleanup_errors=True) as folder:
                docx, out = Path(folder) / "preview.docx", Path(folder) / "preview.pdf"
                docx.write_bytes(self.files["docx"])
                converter = fit.make_converter(self.cfg.get("pdf_engine", "word"), self.cfg.get("word_timeout_seconds", 120))
                try:
                    converter.convert(docx, out)
                finally:
                    converter.close()
                self.files["pdf"] = out.read_bytes()
        return [Stage("Make the Word file", word), Stage("Make the PDF", pdf)]

    @property
    def url(self) -> str:
        return f"/master/preview/{self.id}"

    def where(self) -> str:
        return self.url

    @property
    def finished(self) -> bool:
        return self.state == "ready" and "pdf" in self.files


class ScoreJob(Work):
    """The master against a posting. The result is kept in memory only."""

    def __init__(self, cfg: dict, master: dict, jd: str):
        super().__init__("reading")
        self.cfg, self.master, self.jd, self.posting, self.result, self.note = copy.deepcopy(cfg), master, jd, None, None, ""
        self.reading_note: dict = {}

    def reading(self) -> list[Stage]:
        from ..scoring import alone

        def read():
            if self.posting is None:                    # not again when only the score is tried again
                self.posting = alone.read_posting(self.jd, self.master, self.cfg)

        def score():
            self.result = alone.score_posting(self.posting, self.master, self.cfg)
            self.reading_note = since_last(self.cfg["history_file"], self.jd.strip(), self.posting.requirements, self.posting.provider_log)
        return [Stage("Read the posting", read), Stage("Score your master against it", score)]

    @property
    def url(self) -> str:
        return f"/score/{self.id}"

    def where(self) -> str:
        return self.url

    @property
    def finished(self) -> bool:
        return self.state == "ready" and self.result is not None

    @property
    def name(self) -> str:
        req = self.posting.requirements if self.posting else {}
        return ", ".join(x for x in (req.get("role_title"), req.get("company")) if x)


class Wizard:
    def __init__(self):
        self._jobs: dict[str, Work] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stopping = False

    def job(self, jid: str) -> Job:
        job = self._jobs.get(jid)
        if not isinstance(job, Job):
            raise LookupError("This application is no longer open. Unfinished ones are lost when resume-forge "
                              "is restarted; finished ones are in History.")
        return job

    def message(self, jid: str) -> MessageJob:
        job = self._jobs.get(jid)
        if not isinstance(job, MessageJob):
            raise LookupError("This message is no longer open. Finished ones are in History.")
        return job

    def preview(self, jid: str) -> PreviewJob:
        job = self._jobs.get(jid)
        if not isinstance(job, PreviewJob):
            raise LookupError("This preview is no longer open. Press Preview in the editor again.")
        return job

    def scoring(self, jid: str) -> ScoreJob:
        job = self._jobs.get(jid)
        if not isinstance(job, ScoreJob):
            raise LookupError("This score is no longer open. Score the posting again: the AI's answer is kept, so it is quick.")
        return job

    def letter(self, jid: str) -> LetterJob:
        job = self._jobs.get(jid)
        if not isinstance(job, LetterJob):
            raise LookupError("This posting is no longer open. Start again on the Letters page: the AI's answer is kept, so it is quick.")
        return job

    def writing(self) -> MessageJob | None:
        """The message being written now."""
        return next((j for j in list(self._jobs.values()) if isinstance(j, MessageJob) and j.state == "working"), None)

    def unfinished(self) -> Work | None:
        """The newest application still on its way, to go back to, or the message being written."""
        return self.writing() or next((j for j in reversed(list(self._jobs.values()))
                                       if isinstance(j, Job) and not j.finished or isinstance(j, MessageJob) and j.state == "asking" and not j.away), None)

    def busy(self) -> bool:
        return any(j.state == "working" for j in list(self._jobs.values()))

    def add(self, job: Work) -> None:
        """Take a new application or message and start its first part."""
        self.start(job, job.part)
        if isinstance(job, (PreviewJob, ScoreJob)):     # only the newest is kept, and it pushes nothing else out
            for old in [j for j in list(self._jobs.values()) if type(j) is type(job) and j is not job]:
                self._jobs.pop(old.id, None)
            return
        for old in [j for j in list(self._jobs.values()) if j is not job and not isinstance(j, ScoreJob)][:-(KEEP_JOBS - 1)]:
            self._jobs.pop(old.id, None)

    def start(self, job: Work, part: str) -> None:
        with self._lock:
            if self.busy():
                raise Busy()
            self._jobs[job.id] = job
            job.part, job.stages = part, getattr(job, part)()
            job.messages, job.error, job.started = [], "", time.monotonic()
            job.state = "working"
            self._thread = threading.Thread(target=self._work, args=(job,), daemon=True)
            self._thread.start()

    def _work(self, job: Work) -> None:
        stage = job.stages[0]
        state = "failed"
        try:
            with listen(job._heard):
                for stage in job.stages:
                    if self._stopping:
                        raise Stopping("resume-forge was stopped.")
                    stage.status = "working"
                    stage.note = plain(stage.run() or "")
                    stage.status = "skipped" if stage.note else "done"
            state = "ready"
        except Asking:
            state, stage.status = "asking", "waiting"
        except (*KNOWN, Stopping) as e:
            job.error = hide_keys(str(e))
        except Exception as e:  # noqa: BLE001 (the page links to the details)
            job.error = keep_error(e, getattr(job, "cfg", {}).get("logs_dir"))
        finally:
            if state == "failed":
                stage.status = "failed"
            job.ended = time.monotonic()
            job.state = state               # last: the pages act on it

    @contextmanager
    def idle(self):
        """While this lasts, nothing is being worked on and nothing starts."""
        with self._lock:
            if self.busy():
                raise Busy()
            yield

    def keep(self, job: Job) -> None:
        """An application that needs no work now, such as one opened again at Skills."""
        self._jobs[job.id] = job

    def drop_chat(self, cid: int, but: Job | None = None) -> None:
        """The application this text block was copied from is closed: it is made again from the block."""
        for j in list(self._jobs.values()):
            if isinstance(j, Job) and j.chat == cid and j is not but and j.state != "working":
                self._jobs.pop(j.id, None)

    def forget_run(self, rid: int | str | None = None) -> None:
        """This run was deleted (None: any may be another one now), and its number can be given out again: what was
        finished for it is closed, and an application re-tailored from it goes on without the link."""
        for j in list(self._jobs.values()):
            if isinstance(j, Job) and (rid is None or j.form.get("again") == rid):
                j.form["again"] = None
                if j.run:
                    j.run.parent = None
            mine = j.owner if isinstance(j, MessageJob) else getattr(getattr(j, "run", None), "recorded", None)
            if mine and (rid is None or mine == rid) or rid is None and isinstance(j, FilesJob) and j.finished:
                self._jobs.pop(j.id, None)

    def forget_files(self, number: int) -> None:
        """This Just want file entry was deleted, and the text pasted for it goes too."""
        for j in list(self._jobs.values()):
            if isinstance(j, FilesJob) and j.mid == number:
                self._jobs.pop(j.id, None)

    def close(self) -> None:
        """Let the current step end, so Word is closed properly. Nothing further is started."""
        self._stopping = True
        if self._thread and self._thread.is_alive():
            say("Waiting for the current step to end. Press Ctrl+C again to stop now.")
            self._thread.join()
