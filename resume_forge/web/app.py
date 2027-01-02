"""The local web UI (v2 plan, Section 8): History, run pages and the New application wizard.

It runs on this machine only. History and run pages read what the history file stored. The
wizard calls the same stages as the command line (wizard.py), so only those AI steps send
anything, to the providers in config.yaml. Because the pages hold your resume, requests are
answered only for a localhost host name (this blocks DNS rebinding), a form post must come
from the UI's own pages, and pages load no outside scripts, styles or fonts."""
from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path, PureWindowsPath
from urllib.parse import quote, urlencode, urlsplit

import yaml
from fastapi import Depends, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import answers, cache, editing, evidence as proof, external, maintenance, master as masters, own_letter, pasted_letter, pasted_resume, signs, tracker
from ..applications import SOURCES as LINK_SOURCES, clean_where
from ..convert import ConversionError, config_lint, ensure_master, file_hash, master_status, read_master
from ..extract import ExtractError
from ..fit import page_limit
from ..history import CONVERTED, MAX_TAG, PASTED, STATUSES, History
from ..llm import SKIPS, LLMError, key_present, may_vary, resolve_providers
from ..matches import for_letter, strongest
from ..messages import BOXES, KINDS, Inputs, Maker, LETTER_BOXES, changes, earlier_of, letter_name
from ..pipeline import KEY_IN_POSTING, RunError, check_posting, safe_name
from ..privacy import KEY_TYPED, PrivacyError, has_key, hide_keys, without_keys
from ..progress import listen
from ..providers import pick_up_keys, test_connection
from ..report import change_groups, diff_words
from ..scoring import alone
from ..scoring.ats import HEURISTICS_NOTE
from ..textutil import pages_said
from ..uploads import read as read_resume
from ..validators import TruthRules
from ..settings import answers_path, profile_facts, BACKUPS, FORMS, LIMITS, PROVIDER_BOXES, SETUPS, STEPS, Form as SettingsForm, Refused, profile_form, rare
from . import answer_pages, desktop, tracker_pages
from .pages import marked_words, page_image, page_sizes
from .start import FOLDER, HOST, reserve
from .wording import about_file, linked, plain
from ..reading import compare
from .wizard import Busy, ConvertJob, FilesJob, Job, keep_error, LetterJob, MessageJob, PreviewJob, ScoreFilesJob, ScoreJob, where_of, Wizard

HERE = Path(__file__).resolve().parent
LOCAL_HOSTS = [HOST, "localhost"]
MEDIA = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "pdf": "application/pdf", "zip": "application/zip"}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; form-action 'self'; "
                               "base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


PROVEN = ("job", "project", "lab", "cert", "coursework")      # evidence that stands in a line of the resume, not only on its skills line
THEMES = ("system", "light", "dark")          # system: as Windows is set
YEAR = 365 * 24 * 3600
# The word in the margin beside each bullet. Never only a color.
MARGIN = {"keep": "Kept", "light_edit": "Edited", "merge": "Merged", "improved": "Improved",
          "fallback": "Master text"}


MAX_POSTING = 300_000           # bytes; a long posting is under 20,000
TOO_LONG = "This posting is too long. A posting can have at most 300 KB of text."
HUGE = re.compile(r"[-+]?[0-9_]{19,}(?:\.0*)?")       # a number in an address with more digits than any entry has
MAX_SENT = (sum(masters.LIMITS.values()) + 1) * 1_048_576       # bytes of one form: the largest is Score's two files
# Boxes whose own page says that a key was typed, and keeps the rest. Everywhere else the whole form is refused.
SAYS_SO = {"/runs/{rid}/status": {"note"}, "/new": {"jd", "company", "role", "tag"}, "/score/posting": {"jd"},
           "/runs/{rid}/messages": set(BOXES) | {"to_name", "to_role", "how"},
           "/new/{jid}/messages": set(BOXES) | {"to_name", "to_role", "how"},
           "/letters/{lid}/messages": set(BOXES) | {"to_name", "to_role", "how"}, "/letters": {"jd", "company", "role"},
           "/runs/{rid}/own-letter": {"why_company", "why_role", "to_name", "to_title"}, "/new/{jid}/own-letter": {"why_company", "why_role", "to_name", "to_title"},
           "/convert": {"body", "company", "role", "to_name"}, "/paste/files": {"resume", "letter", "company", "role", "to_name", "posting"},
           "/runs/{rid}/messages/{mid}/edit": {"body"}, "/letters/{lid}/messages/{mid}/edit": {"body"}, "/master/edit/{token}/save": {"note"},
           "/master/edit": None, "/master/edit/notes": None, "/settings/{kind}": None}      # None: every box
OLD_ADDRESSES = ((r"^/claude(?=/|$)", "/paste"), (r"^(/letters/\d+)/claude$", r"\1/copy"))     # bookmarks, saved links, open pages
OUR_NUMBERS = {"seen", "convert", "token"}      # hashes this program made


def _new_address(path: str) -> str:
    """Where an address from before leads now, or nothing."""
    for old, new in OLD_ADDRESSES:
        if re.search(old, path):
            return re.sub(old, new, path)
    return ""


class KeyTyped(Exception):
    pass


async def no_keys(request: Request) -> None:
    """For every form, also one that is added later: text that looks like a key goes no further."""
    if request.method != "POST":
        return
    own = SAYS_SO.get(request.scope["route"].path, set())
    form = await request.form(max_fields=20_000)
    for name, value in form.multi_items() if own is not None else ():
        text = value if isinstance(value, str) else value.filename or ""
        ours = name in OUR_NUMBERS and re.fullmatch(r"[0-9a-f]{0,64}", text)
        if has_key(name) or not ours and name not in own and has_key(text):
            raise KeyTyped()


def _from_own_page(request: Request) -> bool:
    """Browsers name the page a form was sent from. Without that name it is refused."""
    sent_from = request.headers.get("origin") or request.headers.get("referer") or ""
    try:
        at = urlsplit(sent_from)
    except ValueError:
        return False
    return at.scheme == "http" and at.netloc == request.headers.get("host")


def _static_version() -> str:
    """Changes when a style or font changes, so the browser may keep them until then."""
    h = hashlib.sha256()
    for p in sorted((HERE / "static").rglob("*.*")):
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def _safe_next(path: str) -> str:
    """Only a path on this site: "//x" and "/\\x" would leave it."""
    ok = path.startswith("/") and not path.startswith("//") and "\\" not in path and path.isprintable()
    return path if ok else "/"


def _score(x) -> str:
    return "-" if x is None else f"{x:g}"


def _size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, round(n / 1024))} KB"


def _file_name(path: str) -> str:
    """The name alone, for a path stored on Windows or elsewhere."""
    return PureWindowsPath(path).name


def _wrapping(text: str) -> Markup:
    """File names in a text may wrap after an underscore, dot or hyphen, instead of anywhere in a word."""
    out = []
    for word in re.split(r"(\s+)", text):
        is_file = re.search(r"\w\.\w{2,5}[,.;:)]*$", word)
        out.append(Markup("<wbr>").join(escape(x) for x in re.split(r"(?<=[_.-])(?=\w)", word)) if is_file else escape(word))
    return Markup("").join(out)


def _db_path(cfg: dict) -> str:
    return cfg.get("history_file") or "history/history.db"


def first_page(cfg: dict) -> str:
    """Where the browser opens: History, or New application when there are no runs yet."""
    if not Path(_db_path(cfg)).exists():
        return "/new"
    h = History(_db_path(cfg))
    try:
        return "/" if h.runs(limit=1) or h.letters() else "/new"
    finally:
        h.close()


def _posting_text(jd: str, posting: UploadFile | None) -> str:
    """The pasted posting or the picked text file, with the line ends the command line reads."""
    if posting is not None and posting.filename:
        if jd.strip():
            raise RunError("You pasted a posting and picked a file. Use one of them.")
        if not posting.filename.lower().endswith(".txt"):
            raise RunError("Pick a .txt file, or paste the posting.")
        data = posting.file.read(MAX_POSTING + 1)
        if len(data) > MAX_POSTING:
            raise RunError(TOO_LONG)
        try:
            jd = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise RunError("This file could not be read as UTF-8 text. Paste the posting instead.") from None
    if len(jd.encode("utf-8", "replace")) > MAX_POSTING:
        raise RunError(TOO_LONG)
    return jd.replace("\r\n", "\n").replace("\r", "\n")


def _mailto(draft) -> str:
    """A draft for the mail app, with no address. Mail apps read line ends as CR LF."""
    body = draft.text.replace("\n", "\r\n")
    return f"mailto:?subject={quote(draft.subject, safe='')}&body={quote(body, safe='')}"


def _numbers(values: list[str]) -> list[int]:
    return [int(v) for v in values if v.isascii() and v.isdigit() and len(v) < 6]


def create_app(cfg: dict, problem: str = "", config: str = "config.yaml") -> FastAPI:
    """problem: why config.yaml can't be used. Until it is fixed, every page leads to Settings."""
    cfg = dict(cfg)                     # read again, in place, when config.yaml is replaced
    app = FastAPI(title="resume-forge", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(no_keys)])
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(size=_size, score=_score, upper_first=lambda t: t[:1].upper() + t[1:], file_name=_file_name, plain=plain, linked=linked, wrapping=_wrapping,
                                 pages=lambda n: pages_said(n, words=True), day=tracker.day, site=tracker_pages.site)
    templates.env.tests["banned_note"] = lambda x: x.startswith("banned words: ")       # kept by older entries; the Writing check has them now
    templates.env.globals.update(static_version=_static_version(), themes=THEMES, margin=MARGIN,
                                 diff_words=diff_words, message_kinds=KINDS, message_name=lambda m: pasted_letter.MARK if m["status"] == CONVERTED else KINDS[m["kind"]], made_in_chat=external.made_in_chat)
    wizard = app.state.wizard = Wizard()
    app.state.problem, app.state.stop = problem, lambda: None       # serve() sets stop

    def master_paths() -> tuple[str, str]:
        return str(cfg.get("master_file") or "master_resume.docx"), str(cfg.get("master_json") or "master.json")

    @contextmanager
    def history():
        h = History(_db_path(cfg))      # one connection per request: sqlite ties it to a thread
        try:
            yield h
        finally:
            h.close()

    def tracked(owner: int | str) -> dict | None:
        """The row of a History entry in the Tracker: a run, a Letters entry ("L3") or a Just want file entry ("M3")."""
        with history() as h:
            a = h.application_of(owner)
            return a and {**a, "others": h.shared_with(owner), "pending": tracker.OPEN if tracker.state(h)["pending"] else ""}

    def sheet_of(rid: int) -> dict | None:
        """Page 1 of a verified run, with the places of the skills its match found proof for."""
        if not Path(_db_path(cfg)).is_file():               # looking makes no file
            return None
        with history() as h:
            r = h.run(rid)
        pdf = r["status"] == "verified" and next((f["data"] for f in r["files"] if f["kind"] == "pdf"), None)
        if not pdf:
            return None
        terms = ((r["scores"] or {}).get("layer_b") or {}).get("terms") or []
        seen = marked_words(pdf, 1, tuple(t["term"] for t in terms if t["evidence"] in PROVEN))
        need = [t["evidence"] in PROVEN for t in terms if t["group"] == "required"]
        return seen and {**seen, "id": r["id"], "role": r["role"], "company": r["company"], "added": r["added"], "proven": sum(need), "required": len(need)}

    templates.env.globals.update(tracked=tracked, link_sources=LINK_SOURCES, sheet_of=sheet_of)

    def where_fields(link: str = Form(""), source: str = Form(""), location: str = Form("")) -> dict:
        return {"link": link, "source": source, "location": location}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        changes_something = request.method not in ("GET", "HEAD")
        size = request.headers.get("content-length", "0")
        if changes_something and not _from_own_page(request):
            response = PlainTextResponse("This form was not sent from resume-forge.", status_code=403)
        elif changes_something and (not size.isdigit() or int(size) > MAX_SENT or "transfer-encoding" in request.headers):
            async for _ in request.stream():        # thrown away as it arrives: a browser shows the answer only after it
                pass
            response = page(request, "error.html", {"heading": "Too large", "message":
                            f"What you sent is larger than {MAX_SENT // 1_048_576} MB, so it was not read. Pick a smaller file."}, 413, here="/")
        elif app.state.problem and (request.url.path.removeprefix("/settings/").split("/")[0] in FORMS or not request.url.path.startswith(
                ("/settings", "/static/", "/theme", "/quit", "/ping"))):
            response = RedirectResponse("/settings", status_code=303)
        elif any(HUGE.fullmatch(part.strip()) for part in request.scope["path"].split("/")):        # no entry has such a number, and SQLite can't look for it
            response = page(request, "error.html", {"heading": "Not found", "message": "There is no such page."}, 404, here="/")
        elif new := _new_address(request.url.path):                 # 308 keeps the method and what was typed
            response = RedirectResponse(new + (f"?{request.url.query}" if request.url.query else ""), status_code=308)
        else:
            if changes_something or request.url.path == "/settings":        # every use of a key starts with a form
                pick_up_keys(cfg)
            response = await call_next(request)
        response.headers.update(HEADERS)
        if request.url.path.startswith("/static/") and response.status_code == 200:
            response.headers["Cache-Control"] = f"private, max-age={YEAR}, immutable"
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    def page(request: Request, name: str, context: dict, status_code: int = 200, here: str | None = None):
        """Every page: its theme, and where the theme switch should return to."""
        theme = request.cookies.get("theme", "")
        if here is None:
            here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            here = "/" if has_key(here) else here
        context = {k: linked(v) if k in ("error", "problem") and isinstance(v, str) and not isinstance(v, Markup) else v for k, v in context.items()}
        return templates.TemplateResponse(request, name, {
            **context, "theme": theme if theme in THEMES else THEMES[0], "here": here,
            "refused": request.url.path if request.method == "POST" and status_code >= 400 else ""}, status_code=status_code)

    @app.post("/theme")
    def set_theme(theme: str = Form(""), next: str = Form("/")):
        response = RedirectResponse(_safe_next(next), status_code=303)
        if theme in THEMES:
            response.set_cookie("theme", theme, max_age=YEAR, httponly=True, samesite="strict")
        return response

    @app.get("/ping")
    def ping():
        """How a second start finds this one."""
        return {"app": "resume-forge", "folder": FOLDER}

    @app.post("/quit")
    def quit_app(request: Request, sure: str = Form("")):
        job = wizard.unfinished()
        if job and sure != "yes":
            return page(request, "quit.html", {"job": job, "stopped": False}, here="/")
        app.state.stop()
        return page(request, "quit.html", {"job": job, "stopped": True, "working": wizard.busy(),
                                           "shortcut": desktop.is_there()}, here="/")

    @app.exception_handler(LookupError)
    def not_found(request: Request, exc: LookupError):
        return page(request, "error.html", {"heading": "Not found", "message": str(exc).strip("'\"")}, 404,
                    here="/new" if request.url.path.startswith("/new/") else "/")

    @app.exception_handler(KeyTyped)
    def key_typed(request: Request, exc: KeyTyped):
        return page(request, "error.html", {"heading": "Not saved", "message":
                    "What you sent has text that looks like a key, so nothing was saved or sent. Go back, take it out and try again. "
                    "Keys stay in Windows."}, 400, here="/")

    @app.exception_handler(HTTPException)
    @app.exception_handler(RequestValidationError)
    def bad_request(request: Request, exc):
        """An address or a form that can't be read, said in words."""
        status = getattr(exc, "status_code", 404 if request.method == "GET" else 400)
        if status == 400 and "maximum size" in str(getattr(exc, "detail", "")):
            heading, message = "Too long", f"One of the boxes has too much text. {TOO_LONG.split('. ')[1]}"
        elif request.method == "GET" or status in (404, 405):
            heading, message = "Not found", "There is no such page."
        else:
            heading, message = "Not saved", "This form could not be read. Go back and try again."
        return page(request, "error.html", {"heading": heading, "message": message}, status, here="/")

    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception):
        response = page(request, "error.html", {"heading": "Something went wrong", "message": linked(keep_error(exc, cfg.get("logs_dir")))},
                        500, here="/")
        response.headers.update(HEADERS)            # this one is sent past the guard
        return response

    @app.exception_handler(Busy)
    def busy(request: Request, exc: Busy):
        return page(request, "error.html", {"heading": "One at a time", "message": str(exc), "job": wizard.unfinished()},
                    409, here="/new")

    def versus(h: History, r: dict) -> list[dict]:
        """The run this one was re-tailored from, and this one."""
        return [h.run(r["parent_id"]), r] if r["parent_id"] else []

    def reading_of(pair: list[dict]) -> dict:
        return compare(pair[0], pair[1]["requirements"] or {}, pair[1]["providers"] or []) if pair else {}

    def run_page(request: Request, h: History, rid: int, error: str = "", form: dict | None = None):
        r = h.run(rid)
        pair = versus(h, r)
        form = form or {"status": "applied", "date": date.today().isoformat(), "note": ""}
        saved = h.messages(rid)
        return page(request, "run.html", {
            "signs": signs.of_owner(r, h.master(r["master_id"])["content"], saved),
            "vary": may_vary([*(r["providers"] or []), *(m["draft"].provider for m in saved)]),
            "letters": h.letters(posting=r["jd_raw"]), "messages": saved, "base": f"/runs/{rid}", "pair": pair, "reading": reading_of(pair),
            "r": r, "s": r["scores"] or {}, "statuses": STATUSES, "error": error, "form": form,
            "scores_note": HEURISTICS_NOTE, "changes": change_groups(r["plan"] or {})},
            400 if error else 200, here=f"/runs/{rid}")

    def add_signs(h: History, rows: list[dict]) -> None:
        """The writing check of each entry, for its pill."""
        drafts: dict[tuple, list] = {}
        for x in h.con.execute("SELECT id, run_id, letter_id, COALESCE(NULLIF(recheck, ''), draft) AS draft FROM messages ORDER BY id"):
            drafts.setdefault(("run", x["run_id"]) if x["run_id"] else ("letter", x["letter_id"]), []).append(x["draft"])

        asked: dict[tuple, list] = {}               # the answers on application forms
        for x in h.con.execute("SELECT * FROM questions ORDER BY id"):
            asked.setdefault(("run", x["run_id"]) if x["run_id"] else ("letter", x["letter_id"]) if x["letter_id"] else ("made", x["made_id"]), []).append(dict(x))

        def of_made(n: int):
            m = h.made(n)
            return signs.of_made(m, h.master(m["master_id"])["content"])

        def of_owner(owner: int | str):
            r = h.owner(owner)
            return signs.of_owner(r, h.master(r["master_id"])["content"], h.messages(owner))
        for r in rows:
            mine = asked.get(("made" if r.get("made") else "letter" if r.get("source_name") else "run", r["id"]), [])
            marks, r["over"] = answers.summary(mine, r["company"], r["role"])
            said = json.dumps(marks)
            if r.get("made"):
                raw = h.con.execute("SELECT created_at, form, data, checked FROM made WHERE id=?", (r["id"],)).fetchone()
                r["signs"] = signs.pill_of((str(h.path), "made", r["id"]), [*raw, said], lambda n=r["id"], more=marks: of_made(n) + more)
            elif r.get("source_name"):
                r["signs"] = signs.pill_of((str(h.path), "letter", r["id"]), [r["company"], r["role"], said, *drafts.get(("letter", r["id"]), [])],
                                           lambda n=r["id"], more=marks: of_owner(f"L{n}") + more)
            else:
                plan = h.con.execute("SELECT plan FROM runs WHERE id=?", (r["id"],)).fetchone()[0]
                r["signs"] = signs.pill_of((str(h.path), "run", r["id"]), [r["created_at"], r["company"], r["role"], plan, said, *drafts.get(("run", r["id"]), [])],
                                           lambda n=r["id"], more=marks: of_owner(n) + more)

    @app.get("/")
    def history_page(request: Request, company: str = "", status: str = "", show: str = "", deleted: str = ""):
        found_key, company = has_key(company), "" if has_key(company) else company.strip()
        status = status if status in STATUSES else ""
        show = show if show in ("runs", "letters", "files") else ""
        with history() as h:                        # an application status belongs to a run
            learning = h.learning_count()
            runs = [] if show in ("letters", "files") else h.runs(company=company or None, status=status or None, limit=None)
            letters = [] if show in ("runs", "files") or status else h.letters(company=company or None)
            made = [] if show in ("runs", "letters") or status else h.all_made(company=company or None)
            rows = sorted([*runs, *letters, *made], key=lambda x: x["created_at"], reverse=True)
            add_signs(h, rows)
        return page(request, "history.html", {
            "show": show, "counts": (len(runs), len(letters), len(made)), "files_mark": pasted_resume.MARK,
            "error": KEY_TYPED if found_key else "", "rows": rows, "company": company, "status": status, "statuses": STATUSES, "max_tag": MAX_TAG,
            "learning": learning, "deleted": deleted if deleted.isdigit() and len(deleted) < 10 else ""})

    tracker_pages.add(app, cfg, history, page, _safe_next)
    answer_pages.add(app, history, page, master_paths, lambda: _db_path(cfg), templates.env, lambda: answers_path(cfg), lambda: profile_facts(cfg))

    @app.get("/runs/{rid}")
    def show_run(request: Request, rid: int):
        with history() as h:
            return run_page(request, h, rid)

    @app.get("/runs/{rid}/beside")
    def beside_history(request: Request, rid: int):
        """The resume of a run as it stands beside the list on History."""
        x = sheet_of(rid)
        if x is None:
            raise LookupError(f"Run {rid} has no page to show.")
        return page(request, "beside.html", {"x": x})

    @app.get("/runs/{rid}/export.zip")
    def export_run(rid: int):
        with history() as h:
            r, files = h.run(rid), h.export_files(rid)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files:
                z.writestr(name, data)
        name = "_".join(x for x in (f"run_{rid}", safe_name(r["company"]) if r["company"] else "") if x)
        return file_response({"path": f"{name}.zip", "data": out.getvalue()}, "zip")

    def in_output(r: dict, messages: list[dict]) -> list[str]:
        """The files of this run that are in the output folder now."""
        out = []
        for f in r["files"]:
            p = Path(f["path"])
            base = p.stem.removesuffix("_UNVERIFIED")
            out += [p, *(p.with_name(base + x) for x in ("_report.md", "_diff.md", "_scores.json", "_skills.json"))]
        out += [Path(f["path"]) for m in messages for f in m["files"]]
        return [p.name for p in dict.fromkeys(out) if p.is_file()]

    def delete_page(request: Request, h: History, rid: int, changed: bool = False):
        r, (goes, stays) = h.run(rid), h.deletion(rid)
        kept, copies = in_output(r, h.messages(rid)), len(maintenance.backups(backup_dir()))
        if kept:
            stays.append("In your output folder: " + ", ".join(kept))
        if copies:
            stays.append(f"{copies} backup{'' if copies == 1 else 's'} of your history. Those made while it had this run still hold it")
        stays.append("Saved AI answers and logs, which can hold text from this application")
        return page(request, "delete.html", {"r": r, "goes": goes, "stays": stays, "seen": seen(goes), "changed": changed,
                                             "backups": copies}, 409 if changed else 200, here=f"/runs/{rid}/delete")

    def seen(goes: list[str]) -> str:
        """Stands for the list that was shown, so nothing else is deleted."""
        return hashlib.sha256("\n".join(goes).encode("utf-8")).hexdigest()

    @app.get("/runs/{rid}/delete")
    def ask_to_delete(request: Request, rid: int):
        with history() as h:
            return delete_page(request, h, rid)

    @app.post("/runs/{rid}/delete")
    def delete_run(request: Request, rid: int, shown: str = Form("", alias="seen")):
        with wizard.idle(), history() as h:
            if shown != seen(h.deletion(rid)[0]):
                return delete_page(request, h, rid, changed=True)
            h.delete_run(rid)
            wizard.forget_run(rid)
        tracker.update(_db_path(cfg))
        return RedirectResponse(f"/?deleted={rid}", status_code=303)

    def stored_form(rid: int) -> dict:
        with history() as h:
            r, a = h.run(rid), h.application_of(rid)
        return {"jd": r["jd_raw"], "company": r["company"] or "", "role": r["role"] or "", "again": rid, **boxes_of(a)}

    def boxes_of(a: dict | None) -> dict:
        """The link, the source and the place of an application, as the boxes of a form have them."""
        return {"link": a["link"], "source": a["picked"], "location": a["location"]} if a else where_of({})

    @app.post("/runs/{rid}/retailor")
    def retailor(request: Request, rid: int):
        """The wizard again with the stored posting and the current master, as the command does."""
        form = stored_form(rid)
        if master_facts()["status"] == "convert":       # the form shows what was read, and asks
            return new_page(request, form)
        return begin(request, form)

    @app.post("/runs/{rid}/status")
    def mark(request: Request, rid: int, status: str = Form(""), when: str = Form("", alias="date"),
             note: str = Form(""), next: str = Form("")):
        form = {"status": status, "date": when, "note": hide_keys(note, "").strip()}
        with history() as h:
            try:
                h.mark(rid, status, when.strip() or None, note.strip())
            except ValueError as e:
                return run_page(request, h, rid, str(e), form)
        return RedirectResponse(_safe_next(next) if next else f"/runs/{rid}", status_code=303)

    @app.post("/runs/{rid}/tag")
    def tag(request: Request, rid: int, tag: str = Form(""), next: str = Form("/")):
        with history() as h:
            try:
                h.set_tag(rid, tag)
            except ValueError as e:
                return page(request, "error.html", {"heading": "Tag not saved", "message": str(e)}, 400, here="/")
        return RedirectResponse(_safe_next(next), status_code=303)

    def stored_file(rid: int, kind: str) -> dict:
        with history() as h:
            f = next((f for f in h.run(rid)["files"] if f["kind"] == kind), None)
        if f is None:
            raise LookupError(f"Run {rid} has no {kind} file.")
        return f

    @app.get("/runs/{rid}/pages/{n}")
    def page_picture(rid: int, n: int):
        png = page_image(stored_file(rid, "pdf")["data"], n)
        if png is None:
            raise LookupError(f"Page {n} of run {rid} could not be shown.")
        return Response(png, media_type="image/png")

    @app.get("/runs/{rid}/files/{kind}")
    def download(rid: int, kind: str):
        return file_response(stored_file(rid, kind), kind)

    def file_response(f: dict, kind: str) -> Response:
        return Response(f["data"], media_type=MEDIA.get(kind, "application/octet-stream"), headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(_file_name(f['path']))}"})

    # ------------------------------------------------------------ Letters and messages, for a run and in the wizard
    def message_form(request: Request, rid: int | str, base: str, job: Job | None = None, form: dict | None = None,
                     error: str = "", status_code: int = 200):
        with history() as h:
            r, saved = h.owner(rid), h.messages(rid)
            master = h.master(r["master_id"])["content"]
            runs = h.runs_of(r["jd_raw"]) if isinstance(rid, str) else []
            asked = h.questions(rid)
        form = form or {"kind": "cold_email" if isinstance(rid, str) or job else "cover_letter"}
        return page(request, "messages.html", {
            "r": r, "base": base, "job": job, "messages": saved, "boxes": BOXES, "error": error,
            "letter": isinstance(rid, str), "runs": runs, "has_questions": bool(answers.block(asked)),
            "matches": strongest(r, master, cfg) if r["status"] == "verified" else [],
            "for_letter": for_letter(r, master, cfg) if r["status"] == "verified" else [],
            "choice": job is not None and form["kind"] != "cover_letter",           # the wizard's step starts with a choice
            "form": form, "working": wizard.writing()}, status_code, here=f"{base}/messages")

    def maker_of(h: History, r: dict, inputs: Inputs, earlier: dict | None, mid: int | None = None, draft=None) -> Maker:
        """The one place where the pages get the writer and its checks. mid: the message, if it is saved already;
        draft: its text, which may come from an AI chat."""
        return Maker(r, h.master(r["master_id"])["content"], inputs, cfg, earlier_of(earlier),
                     h.message_before(r["company"] or "", inputs.to_name, mid), wide=draft is not None and external.made_in_chat([draft.provider]))

    def make_message(request: Request, rid: int | str, base: str, form: dict, job: Job | None = None):
        earlier = form.pop("earlier")
        with history() as h:
            r = h.owner(rid)
            before = h.message(rid, int(earlier)) if earlier.isdigit() and form["kind"] == "follow_up" else None
        shown = without_keys({**form, "earlier": earlier}, "")
        if has_key(form):
            return message_form(request, rid, base, job, shown, KEY_TYPED, 400)
        try:
            with history() as h:
                maker = maker_of(h, r, Inputs(**form), before)
            maker.guard()
        except (ValueError, PrivacyError) as e:
            return message_form(request, rid, base, job, shown, str(e), 400)
        new, now = MessageJob(maker, base, _db_path(cfg), before and before["id"]), wizard.writing()
        if now and now.same(new):                   # pressed twice
            return RedirectResponse(now.where(), status_code=303)
        try:
            wizard.add(new)
        except Busy as e:
            return message_form(request, rid, base, job, shown, str(e), 409)
        return RedirectResponse(new.url, status_code=303)

    def message_page(request: Request, rid: int | str, mid: int, base: str, job: Job | None = None, error: str = "",
                     body: str | None = None):
        with history() as h:
            r, m = h.owner(rid), h.message(rid, mid)
            if m["draft"].pasted:                       # it was never checked, so there is nothing to check again
                return converted_page(request, r, m, base, job, error)
            before = h.message(rid, m["earlier_id"]) if m["earlier_id"] else None
            try:                                        # the current rules, without the AI
                maker = maker_of(h, r, m["inputs"], before, mid, m["draft"])
                h.recheck_message(rid, mid, maker.recheck((m["original"] or m)["draft"]))
                m = h.message(rid, mid)
            except (ValueError, LLMError):              # it can't be checked: the saved result is shown
                pass
        d, first = m["draft"], m["original"]
        return page(request, "message.html", {
            "r": r, "m": m, "d": d, "vary": may_vary([d.provider]), "base": base, "own": address(rid), "job": job, "before": before, "error": error,
            "changed": changes(first["draft"], d) if first else [], "signs": signs.of_draft(d, r["company"] or "", r["role"] or ""),
            "body": d.body if body is None else body, "today": date.today().isoformat(),
            "mailto": _mailto(d) if d.subject else ""}, 400 if error else 200, here=f"{base}/messages/{mid}")

    def message_fields(kind: str = Form(""), why_company: str = Form(""), why_role: str = Form(""), anything: str = Form(""),
                       to_name: str = Form(""), to_role: str = Form(""), how: str = Form(""), earlier: str = Form("")) -> dict:
        return {"kind": kind, "why_company": why_company, "why_role": why_role, "anything": anything, "to_name": to_name,
                "to_role": to_role, "how": how, "earlier": earlier}

    def address(rid: int | str) -> str:
        """Where a run or a Letters entry has its pages."""
        return f"/letters/{rid[1:]}" if isinstance(rid, str) else f"/runs/{rid}"

    def _back(rid: int | str, base: str) -> str:
        """The page the form was on: this run's or entry's, or the wizard's for this run."""
        if base.startswith("/new/"):
            job = wizard.job(base.removeprefix("/new/"))
            if job.finished and job.run.recorded == rid:
                return job.url
        return address(rid)

    def message_routes(prefix: str, owner) -> None:
        """The pages and forms of messages: one copy, used for runs and for Letters entries."""
        @app.get(prefix + "/messages")
        def all_messages(request: Request, rid=Depends(owner)):
            if only := only_letter(rid):
                return RedirectResponse(only, status_code=303)
            return message_form(request, rid, address(rid))

        @app.post(prefix + "/messages")
        def write_message(request: Request, rid=Depends(owner), form: dict = Depends(message_fields)):
            if not has_key(form) and (only := only_letter(rid)):
                return RedirectResponse(only, status_code=303)
            return make_message(request, rid, address(rid), form)

        @app.get(prefix + "/messages/{mid}")
        def one_message(request: Request, mid: int, rid=Depends(owner)):
            return message_page(request, rid, mid, address(rid))

        @app.post(prefix + "/messages/{mid}/edit")
        def edit_message(request: Request, mid: int, rid=Depends(owner), body: str = Form(""), base: str = Form("")):
            base = _back(rid, base)
            job = wizard.job(base.removeprefix("/new/")) if base.startswith("/new/") else None
            if has_key(body):
                return message_page(request, rid, mid, base, job, KEY_TYPED, hide_keys(body, ""))
            with history() as h:
                r, m = h.owner(rid), h.message(rid, mid)
                if m["draft"].pasted:                   # it has a form of its own
                    return RedirectResponse(f"{base}/messages/{mid}", status_code=303)
                before = h.message(rid, m["earlier_id"]) if m["earlier_id"] else None
                maker = maker_of(h, r, m["inputs"], before, mid, m["draft"])
                try:
                    new = maker.edited(m["draft"], body)
                except ValueError as e:
                    return message_page(request, rid, mid, base, job, str(e), body)
                if new.kind != "cover_letter":
                    h.update_message(rid, mid, new)
                    return RedirectResponse(f"{base}/messages/{mid}", status_code=303)
            work = MessageJob(maker, base, _db_path(cfg), draft=new, mid=mid)
            try:
                wizard.add(work)
            except Busy as e:
                return message_page(request, rid, mid, base, job, str(e), body)
            return RedirectResponse(work.url, status_code=303)

        @app.post(prefix + "/messages/{mid}/sent")
        def sent_message(request: Request, mid: int, rid=Depends(owner), when: str = Form("", alias="date"), base: str = Form("")):
            base = _back(rid, base)
            with history() as h:
                try:
                    h.mark_sent(rid, mid, when.strip())
                except ValueError as e:
                    job = wizard.job(base.removeprefix("/new/")) if base.startswith("/new/") else None
                    return message_page(request, rid, mid, base, job, str(e))
            return RedirectResponse(f"{base}/messages/{mid}", status_code=303)

        @app.post(prefix + "/messages/{mid}/delete")
        def delete_message(request: Request, mid: int, rid=Depends(owner), sure: str = Form(""), base: str = Form("")):
            base = _back(rid, base)
            if sure != "yes":
                return page(request, "error.html", {"heading": "Not deleted", "message": "Confirm it on the message's page."},
                            400, here=f"{base}/messages/{mid}")
            if only_letter(rid):                            # the entry holds nothing else
                with wizard.idle(), history() as h:
                    h.delete_letter(rid)
                    wizard.forget_run(rid)
                tracker.update(_db_path(cfg))
                return RedirectResponse("/letters", status_code=303)
            with history() as h:
                h.delete_message(rid, mid)
            tracker.update(_db_path(cfg))
            return RedirectResponse(f"{base}/messages", status_code=303)

        @app.get(prefix + "/messages/{mid}/pages/{n}")
        def message_picture(mid: int, n: int, rid=Depends(owner)):
            with history() as h:
                m = h.message(rid, mid)
            png = page_image(next((f["data"] for f in m["files"] if f["kind"] == "pdf"), b""), n)
            if png is None:
                raise LookupError(f"Page {n} of this letter could not be shown.")
            return Response(png, media_type="image/png")

        @app.get(prefix + "/messages/{mid}/files/{kind}")
        def message_file(mid: int, kind: str, rid=Depends(owner)):
            with history() as h:
                m = h.message(rid, mid)
            f = next((f for f in m["files"] if f["kind"] == kind), None)
            if f is None:
                raise LookupError(f"Message {mid} has no {kind} file.")
            path = Path(f["path"])                          # a recheck may have changed the result since it was made
            stem = path.stem.removesuffix("_UNVERIFIED") + ("_UNVERIFIED" if m["status"] == "unverified" else "")
            return file_response({**f, "path": str(path.with_name(stem + path.suffix))}, kind)

    def of_run(rid: int) -> int:
        return rid

    def of_letter(lid: int) -> str:
        return f"L{lid}"

    # ------------------------------------------------------------ Convert to cover letter (pasted_letter.py). Nothing here asks the AI.
    def only_letter(rid: int | str) -> str:
        """The page of the letter you pasted, if this Letters entry is only that. "" for every other owner."""
        if isinstance(rid, int):
            return ""
        with history() as h:
            if h.letter(rid)["source"] != PASTED:
                return ""
            return f"{address(rid)}/messages/{h.messages(rid)[0]['id']}"

    CONVERT = ("body", "company", "role", "to_name", "run", "letter", "message", "own", "base")

    def application_at(rid: int | str, base: str) -> Job | None:
        """The application whose steps are at base, if it is still open and made this run."""
        try:
            job = wizard.job(base.removeprefix("/new/")) if base.startswith("/new/") else None
        except LookupError:                             # closed since, or the program was started again
            return None
        return job if job and job.finished and job.run.recorded == rid else None

    def convert_page(request: Request, form: dict, error: str = "", status_code: int = 200):
        if form["own"]:
            return own_text(request, int(form["run"]), form["base"], application_at(int(form["run"]), form["base"]), form, error, status_code)
        with history() as h:
            r = h.run(int(form["run"])) if form["run"] else None
        master, problem = masters.current(master_paths()[1])
        return page(request, "convert.html", {"form": form, "r": r, "master": master, "problem": problem, "error": error, "longest": pasted_letter.MAX_TEXT},
                    status_code, here="/letters")

    def converted_page(request: Request, r: dict, m: dict, base: str, job: Job | None, error: str = ""):
        d = m["draft"]
        own = isinstance(r["id"], str)
        return page(request, "converted.html", {
            "signs": signs.of_draft(d), "r": r, "m": m, "d": d, "p": d.pasted, "base": base, "own": address(r["id"]), "alone": own, "job": job, "error": error, "today": date.today().isoformat(),
            "pages": page_sizes(next((f["data"] for f in m["files"] if f["kind"] == "pdf"), b"")), "longest": pasted_letter.MAX_TEXT,
            "form": {"body": d.pasted["text"], "company": d.pasted["company"], "role": d.pasted["role"], "to_name": m["inputs"].to_name,
                     "run": "" if own else str(r["id"]), "letter": r["id"][1:] if own else "", "message": str(m["id"]),
                     "own": "", "base": base if job else ""}},
            400 if error else 200, here=f"{base}/messages/{m['id']}")

    @app.get("/convert")
    def show_convert(request: Request, run: str = "", job: str = ""):
        form = dict.fromkeys(CONVERT, "")
        if job:
            old = wizard.message(job)
            if type(old) is ConvertJob:
                old.away = True
                return convert_page(request, old.form)
        if _numbers([run]):
            with history() as h:
                r = h.run(int(run))
            form.update(run=str(r["id"]), role=r["role"] or "", company=own_letter.company_of(r))
        return convert_page(request, form)

    @app.post("/convert")
    def convert(request: Request, body: str = Form(""), company: str = Form(""), role: str = Form(""), to_name: str = Form(""),
                run: str = Form(""), letter: str = Form(""), message: str = Form(""), own: str = Form(""), base: str = Form(""), where: dict = Depends(where_fields)):
        """run: save it with this run. letter or run with message: make this letter again. own: from Bring your own cover letter.
        base: the application to go back to."""
        run, letter, message = (x if _numbers([x]) else "" for x in (run, letter, message))
        form = {"body": body, "company": company, "role": role, "to_name": to_name, "run": run, "letter": letter, "message": message,
                "own": "yes" if own and run and not letter else "", "base": base if run and application_at(int(run), base) else "", **(where_of({}) if run or letter else where)}
        if has_key(form):
            return convert_page(request, without_keys(form, ""), KEY_TYPED, 400)
        try:
            form.update(clean_where(form))
        except ValueError as e:
            return convert_page(request, form, str(e), 400)
        master, _ = masters.current(master_paths()[1])
        rid, mid, r = f"L{letter}" if letter else int(run) if run else None, int(message) if message else None, None
        if rid is not None:
            with history() as h:
                r = h.owner(rid)
                if (letter and mid is None) or mid is not None and not h.message(rid, mid)["draft"].pasted:
                    raise LookupError("There is no such pasted letter.")
                master = master or h.master(r["master_id"])["content"]
                plan = {k: (r["plan"] or {}).get(k) or [] for k in ("header", "header_links")}
                if not plan["header"]:
                    plan = {k: master.get(k) or [] for k in plan}
        elif master:
            plan, mid = {"header": master["header"], "header_links": master.get("header_links") or []}, None
        else:
            return convert_page(request, form, status_code=400)
        try:
            draft = pasted_letter.prepare(form, plan["header"], master, cfg)
        except pasted_letter.LetterError as e:
            return convert_page(request, form, str(e), 400)
        resume = next((f["data"] for f in r["files"] if f["kind"] == "docx"), None) if r and run else None
        new, now = ConvertJob({**cfg, "history_file": _db_path(cfg)}, form, draft, plan, rid, mid, master, resume), wizard.writing()
        if now and now.same(new):                   # pressed twice
            return RedirectResponse(now.where(), status_code=303)
        try:
            wizard.add(new)
        except Busy as e:
            return convert_page(request, form, str(e), 409)
        return RedirectResponse(new.url, status_code=303)

    # ------------------------------------------------------------ Bring your own cover letter (own_letter.py): two screens. No AI.
    def own_request(request: Request, rid: int, base: str, job: Job | None, boxes: dict | None = None, error: str = "", status_code: int = 200):
        with history() as h:
            r = h.run(rid)
            boxes = own_letter.filled(h.letter_boxes(rid) if boxes is None else boxes)
            asked = h.questions(rid)
            text, problem = own_letter.questions_text(asked, h.master(r["master_id"])["content"])
        return page(request, "own_letter.html", {"r": r, "base": base, "job": job, "boxes": boxes, "limits": own_letter.LIMITS, "error": error, "find": own_letter.FIND,
                                                 "parts": own_letter.request_parts(r, boxes, text), "has_questions": bool(text), "questions_text": text, "questions_problem": problem, "questions_left": answers.left_out(asked),
                                                 "warning": own_letter.WARNING}, status_code, here=f"{base}/own-letter")

    def own_text(request: Request, rid: int, base: str, job: Job | None, form: dict | None = None, error: str = "", status_code: int = 200):
        base = base or address(rid)
        with history() as h:
            r, boxes = h.run(rid), h.letter_boxes(rid)
        form = form or {**dict.fromkeys(CONVERT, ""), "run": str(rid), "own": "yes", "base": base if job else "", "company": own_letter.company_of(r),
                        "role": r["role"] or "", "to_name": boxes.get("to_name", "")}
        return page(request, "own_letter_text.html", {"r": r, "base": base, "job": job, "form": form, "error": error, "longest": pasted_letter.MAX_TEXT,
                                                      "greeting": pasted_letter.greeting(form["to_name"]), "warning": own_letter.WARNING}, status_code, here=f"{base}/own-letter/text")

    def own_routes(prefix: str, place) -> None:
        """The two screens: one copy, used for a run and in the wizard. place: (the run, where its pages are, its application)."""
        @app.get(prefix + "/own-letter")
        def show_request(request: Request, at: tuple = Depends(place)):
            return own_request(request, *at)

        @app.post(prefix + "/own-letter")
        def keep_request(request: Request, at: tuple = Depends(place), why_company: str = Form(""), find_one: str = Form(""), why_role: str = Form(""),
                         to_name: str = Form(""), to_title: str = Form(""), do: str = Form(""), with_questions: str = Form("")):
            boxes = {**({"with_questions": "yes"} if with_questions else {}), "why_company": why_company, "find_one": "yes" if find_one else "", "why_role": why_role, "to_name": to_name, "to_title": to_title}
            if has_key(boxes):
                return own_request(request, *at, without_keys(boxes, ""), KEY_TYPED, 400)
            if any(len(boxes[k]) > n for k, n in own_letter.LIMITS.items()):
                return own_request(request, *at, boxes, "A box is too long. The reasons can have 2,000 characters each, the name and the title 120.", 400)
            with history() as h:
                h.run(at[0])
                h.save_letter_boxes(at[0], boxes)
            return RedirectResponse(f"{at[1]}/own-letter{'/text' if do == 'continue' else ''}", status_code=303)

        @app.get(prefix + "/own-letter/text")
        def show_paste(request: Request, at: tuple = Depends(place)):
            return own_text(request, *at)

    def at_run(rid: int) -> tuple:
        return rid, address(rid), None

    def at_step(jid: str) -> tuple:
        job = wizard.job(jid)
        if not job.finished:
            raise Busy()
        return job.run.recorded, job.url, job

    own_routes("/runs/{rid}", at_run)
    own_routes("/new/{jid}", at_step)

    @app.get("/own-letter")
    def own_letter_for(run: str = ""):
        """From the Letters tab, where the run is picked."""
        with history() as h:
            rid = h.run((_numbers([run]) or [0])[0])["id"]
        return RedirectResponse(f"/runs/{rid}/own-letter", status_code=303)

    message_routes("/runs/{rid}", of_run)
    message_routes("/letters/{lid}", of_letter)

    # ------------------------------------------------------------ Letters: a posting and a resume, without a run
    def letters_page(request: Request, form: dict | None = None, error: str = "", status_code: int = 200):
        master, problem = masters.current(master_paths()[1])
        with history() as h:
            recent, runs = h.letters(), h.runs(limit=None)
        return page(request, "letters.html", {"form": form or {"jd": "", "company": "", "role": ""}, "error": error, "problem": problem,
                                              "master": master, "recent": recent, "runs": runs, "longest": MAX_POSTING}, status_code, here="/letters")

    @app.get("/letters")
    def show_letters(request: Request, source: str = Query("", alias="from")):
        return letters_page(request, wizard.letter(source).form if source else None)

    @app.post("/letters")
    def read_for_letters(request: Request, jd: str = Form(""), company: str = Form(""), role: str = Form(""),
                         posting: UploadFile | None = File(None), where: dict = Depends(where_fields)):
        form = {"jd": jd, "company": company.strip(), "role": role.strip(), **where}
        master, problem = masters.current(master_paths()[1])
        try:
            form["jd"] = _posting_text(jd, posting)
            if has_key([form["company"], form["role"], *where.values()]):
                raise RunError(KEY_TYPED)
            try:
                form.update(clean_where(form))
            except ValueError as e:
                raise RunError(str(e)) from None
            if not master:
                raise RunError(problem or "Upload your resume on the Master page first.")
            check_posting(form["jd"])
        except RunError as e:
            return letters_page(request, without_keys(form, ""), "" if str(e) == problem else str(e), 400)
        note = KEY_IN_POSTING if has_key(form["jd"]) else ""
        job = LetterJob(cfg, master, {**form, "jd": hide_keys(form["jd"]), "note": note})
        try:
            wizard.add(job)
        except Busy as e:
            return letters_page(request, job.form, str(e), 409)
        return RedirectResponse(job.url, status_code=303)

    @app.get("/letters/reading/{jid}")
    def reading_for_letters(request: Request, jid: str):
        job = wizard.letter(jid)
        if job.finished:
            return RedirectResponse(job.where(), status_code=303)
        return page(request, "letters_reading.html", {"job": job, "s": job.status()}, here=job.url)

    @app.get("/letters/reading/{jid}/status")
    def letters_status(jid: str):
        return wizard.letter(jid).status()

    @app.post("/letters/reading/{jid}/retry")
    def read_again(jid: str):
        job = wizard.letter(jid)
        if job.state == "failed":
            wizard.start(job, job.part)
        return RedirectResponse(job.where(), status_code=303)

    def source_page(request: Request, job: LetterJob, error: str = "", picked: str = "", status_code: int = 200):
        with history() as h:
            same = {r["id"] for r in h.runs_of(job.form["jd"])}
            runs = [r for r in h.runs(limit=None) if r["run_status"] == "verified"]
        ours = letter_name(job.company).casefold()
        def near(r):
            return 0 if r["id"] in same else 1 if ours and letter_name(r["company"]).casefold() == ours else 2
        runs = sorted(runs, key=lambda r: (near(r), -r["id"]))
        first = "run" if runs and near(runs[0]) < 2 else "master"
        return page(request, "letters_source.html", {"job": job, "reading": job.reading_note, "runs": runs, "same": same, "error": error,
                                                     "picked": picked or first}, status_code, here=job.url + "/source")

    def new_entry(job: LetterJob, source: str, plan: dict, run: int | None = None, file_name: str = ""):
        with history() as h:
            owner = h.save_letter(master=job.master, jd_raw=job.form["jd"].strip(), jd_clean=job.posting.text, company=job.company,
                                  role=job.role, requirements=job.posting.requirements, providers=job.posting.provider_log,
                                  source=source, plan=plan, run=run, file_name=file_name, where=where_of(job.form))
        return RedirectResponse(f"{address(owner)}/messages", status_code=303)

    def ready_letter(jid: str) -> LetterJob:
        job = wizard.letter(jid)
        if not job.finished:
            raise Busy()
        return job

    @app.get("/letters/reading/{jid}/source")
    def pick_source(request: Request, jid: str):
        return source_page(request, ready_letter(jid))

    @app.post("/letters/reading/{jid}/source")
    def use_source(request: Request, jid: str, source: str = Form(""), run: str = Form(""), resume: UploadFile | None = File(None)):
        job = ready_letter(jid)
        if source == "master":
            plan = {k: job.master.get(k) or [] for k in ("header", "header_links", "experience", "projects", "education", "certifications")}
            return new_entry(job, "master", {**plan, "projects": [{**p, "selected": True} for p in plan["projects"]]})
        if source == "run":
            with history() as h:
                r = h.run(int(run)) if _numbers([run]) and h.exists(int(run)) else None
            if r is None or r["status"] != "verified":
                return source_page(request, job, "Pick a run that passed its checks.", "run", 400)
            return new_entry(job, "run", r["plan"], run=r["id"])
        if source != "upload":
            return source_page(request, job, "Pick where the lines come from.", status_code=400)
        name = _file_name(resume.filename or "") if resume else ""
        try:
            if not name:
                raise masters.Problem("Pick a .docx or .pdf file.")
            job.upload = read_resume(name, resume.file.read(max(masters.LIMITS.values()) * 1_048_576 + 1), job.master, job.cfg)
        except masters.Problem as e:
            return source_page(request, job, str(e), "upload", 400)
        return RedirectResponse(job.url + "/upload", status_code=303)

    @app.get("/letters/reading/{jid}/upload")
    def compared(request: Request, jid: str):
        job = ready_letter(jid)
        if job.upload is None:
            return RedirectResponse(job.where(), status_code=303)
        return page(request, "letters_upload.html", {"job": job, "u": job.upload}, here=job.url + "/upload")

    @app.post("/letters/reading/{jid}/upload")
    def use_upload(jid: str):
        job = ready_letter(jid)
        if job.upload is None or not job.upload.used:
            return RedirectResponse(job.where(), status_code=303)
        return new_entry(job, "upload", job.upload.plan, file_name=job.upload.name)

    @app.post("/letters/{lid}/delete")
    def delete_entry(request: Request, lid: int, sure: str = Form("")):
        if sure != "yes":
            return page(request, "error.html", {"heading": "Not deleted", "message": "Confirm it on the entry's page."}, 400, here="/letters")
        with wizard.idle(), history() as h:
            h.delete_letter(f"L{lid}")
            wizard.forget_run(f"L{lid}")
        tracker.update(_db_path(cfg))
        return RedirectResponse("/letters", status_code=303)

    @app.get("/messages/{jid}")
    def writing(request: Request, jid: str):
        job = wizard.message(jid)
        if job.finished:
            return RedirectResponse(job.where(), status_code=303)
        return page(request, "writing.html", {"job": job, "s": job.status()}, here=f"{job.base}/messages")

    @app.post("/messages/{jid}/build")
    def build_anyway(jid: str):
        """You saw the leftovers."""
        job = wizard.message(jid)
        if job.state == "asking":
            job.sure = True
            wizard.start(job, job.part)
        return RedirectResponse(job.where(), status_code=303)

    @app.post("/messages/{jid}/fix")
    def go_back(request: Request, jid: str):
        """Back to the text, with all of it. A new letter is kept in History first, without files."""
        job = wizard.message(jid)
        if job.state != "asking":
            return RedirectResponse(job.where(), status_code=303)
        if not job.fix:
            return RedirectResponse(job.back, status_code=303)
        rid, job.away = job.maker.run["id"], True
        step = wizard.job(job.base.removeprefix("/new/")) if job.base.startswith("/new/") else None
        if job.edit:
            return message_page(request, rid, job.mid, job.base, step, "Nothing was built yet. Fix the leftovers in the text, then save it again.", job.draft.body)
        with history() as h:
            job.mid = h.save_message(rid, job.maker.inputs, job.draft, None, job.earlier)
        job.state = "ready"
        return RedirectResponse(job.where(), status_code=303)

    @app.get("/messages/{jid}/status")
    def writing_status(jid: str):
        return wizard.message(jid).status()

    @app.post("/messages/{jid}/retry")
    def write_again(jid: str):
        job = wizard.message(jid)
        if job.state == "failed":
            wizard.start(job, job.part)
        return RedirectResponse(job.where(), status_code=303)

    # ------------------------------------------------------------ Settings
    def settings_page(request: Request, tested: str = "", result: tuple[bool, str] | None = None, error: str = ""):
        rows, missing = [], []
        providers, roles = ({}, {}) if app.state.problem else resolve_providers(cfg)
        for name, p in providers.items():
            env = p["api_key_env"]
            ready = key_present(p)
            if not ready and env not in missing:
                missing.append(env)
            rows.append({"name": name, "model": p["model"], "env": env, "ready": ready,
                         "steps": [f"{r} ({'first' if names.index(name) == 0 else 'fallback'})"
                                   for r, names in roles.items() if name in names],
                         "result": result if name == tested else None, "refused": SKIPS.reason(p)})
        return page(request, "settings.html", {
            "problem": about_file(app.state.problem), "config": config, "config_there": Path(config).exists(), "rows": rows,
            "forms": FORMS, "rare": [] if app.state.problem else rare(cfg), "missing": missing, "shortcut": desktop.is_there(), "error": error}, 400 if error else 200, here="/settings")

    @app.get("/settings")
    def settings(request: Request):
        return settings_page(request)

    @app.post("/settings/test")
    def test_provider(request: Request, provider: str = Form("")):
        found = {} if app.state.problem else resolve_providers(cfg)[0]
        if provider not in found:
            raise LookupError("There is no provider with this name.")
        return settings_page(request, provider, test_connection(found[provider]))

    @app.post("/settings/shortcut")
    def make_shortcut(request: Request):
        try:
            desktop.create()
        except Exception as e:      # noqa: BLE001 (Windows can refuse in many ways; say which)
            return settings_page(request, error=str(e))
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/config")
    def new_config(request: Request):
        """Only for a config.yaml that can't be used: start from the example, and keep the old file."""
        from ..cli import open_config
        path = Path(config)
        new, still = open_config(path)              # it may have been fixed by hand since
        if still:
            example = path.with_name("config.example.yaml")
            if not example.exists():
                return settings_page(request, error=f"{example} was not found.")
            if path.exists():
                path.rename(path.with_name(f"config.{datetime.now():%Y%m%d_%H%M%S}.yaml"))
            shutil.copyfile(example, path)
            new, still = open_config(path)
        app.state.problem = still
        cfg.clear()
        cfg.update(new)
        return RedirectResponse("/settings", status_code=303)

    def settings_form(kind: str, typed: dict | None = None) -> SettingsForm:
        from ..cli import check_config
        if kind not in FORMS:
            raise LookupError("There is no such settings page.")
        try:                                        # only for the names of your jobs and projects
            master = json.loads(Path(master_paths()[1]).read_text(encoding="utf-8"))
            master = master if isinstance(master, dict) else None
        except (OSError, ValueError):
            master = None
        f = profile_form(cfg, config, master, typed) if kind == "profile" else SettingsForm(kind, config, check_config, master, typed)
        f.notes = [x[0].upper() + x[1:] for x in config_lint(master, cfg) if "not in the master" in x] if master and kind == "resume" else []
        return f

    def show_form(request: Request, kind: str, form: SettingsForm | None, status_code: int = 200, **more):
        if kind == "maintenance" and form:
            return maintenance_page(request, form, status_code, **more)
        return page(request, "settings_form.html", {
            "kind": kind, "heading": FORMS[kind][0], "f": form, "step_rows": list(zip(STEPS, LIMITS)), "setups": SETUPS,
            "new_boxes": [(k, label) for k, label, _ in PROVIDER_BOXES],
            "steps_of": STEPS, "job": wizard.unfinished(), "ask": [], "problem": "", "saved": None, "kept": "", **more},
            status_code, here=f"/settings/{kind}")

    # ------------------------------------------------------------ Maintenance
    def backup_dir() -> str:
        return str(cfg.get("backup_dir") or BACKUPS)

    def cache_dir() -> str:
        return str(cfg.get("cache_dir") or "cache")

    def maintenance_page(request: Request, form: SettingsForm | None = None, status_code: int = 200, error: str = "", **more):
        form, folder = form or settings_form("maintenance"), backup_dir()
        return page(request, "maintenance.html", {
            "f": form, "folder": folder, "cloud": maintenance.in_onedrive(folder), "backups": maintenance.backups(folder),
            "keep": maintenance.KEEP, "cached": [(s, STEPS[s], cache.count_entries(cache_dir(), s)) for s in cache.STEPS],
            "logs": maintenance.logs(cfg.get("logs_dir") or "logs"), "error": error, "saved": "", "kept": "", "done": "", **more},
            status_code, here="/settings/maintenance")

    def done(what: str, **more) -> RedirectResponse:
        return RedirectResponse(f"/settings/maintenance?{urlencode({'done': what, **more})}", status_code=303)

    @app.post("/settings/maintenance/backup")
    def back_up_now(request: Request):
        try:
            return done("backup", name=maintenance.back_up(_db_path(cfg), backup_dir()))
        except maintenance.Problem as e:
            return maintenance_page(request, status_code=400, error=str(e))

    @app.post("/settings/maintenance/restore")
    def restore_backup(request: Request, name: str = Form(""), sure: str = Form("")):
        try:
            if sure != "yes":
                return page(request, "maintenance_sure.html", {"b": maintenance.chosen(backup_dir(), name),
                            "now": maintenance.run_count(_db_path(cfg)), "job": wizard.unfinished()}, here="/settings/maintenance")
            with wizard.idle():
                kept = maintenance.restore(_db_path(cfg), backup_dir(), name)
                wizard.forget_run()
            return done("restored", name=kept)
        except maintenance.Problem as e:
            return maintenance_page(request, status_code=400, error=str(e))

    @app.post("/settings/maintenance/cache")
    def clear_cache(request: Request, step: str = Form(""), sure: str = Form("")):
        if step and step not in cache.STEPS:
            raise LookupError("There is no such step.")
        with wizard.idle():
            n = cache.count_entries(cache_dir(), step or None)
            if sure != str(n):                      # also when there are more than the page said
                return page(request, "maintenance_sure.html", {"b": None, "n": n, "step": step, "name": STEPS.get(step, "")},
                            here="/settings/maintenance")
            try:
                return done("cleared", n=cache.clear(cache_dir(), step or None))
            except OSError as e:
                return maintenance_page(request, status_code=400, error=f"Not every answer could be deleted ({e.strerror}).")

    @app.get("/settings/maintenance/logs/{name}")
    def show_log(request: Request, name: str):
        text, cut = maintenance.read_log(cfg.get("logs_dir") or "logs", name)
        return page(request, "log.html", {"name": name, "text": text, "cut": cut}, here=f"/settings/maintenance/logs/{name}")

    async def typed_boxes(request: Request) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in (await request.form()).multi_items():
            if isinstance(v, str):                  # a box with several ticks is one text
                out[k] = f"{out.get(k, '')} {v}".replace("\r\n", "\n").strip()
        return out

    @app.get("/settings/{kind}")
    def edit_settings(request: Request, kind: str, saved: str = "", done: str = "", name: str = "", n: int = 0):
        try:
            form = settings_form(kind)
        except (yaml.YAMLError, ValueError) as e:
            mark = getattr(e, "problem_mark", None)
            return show_form(request, kind, None, problem="This file could not be read" + (f": line {mark.line + 1} is not valid." if mark else "."))
        kept = saved if re.fullmatch(r"[\w.]+\.yaml", saved) and form.path.with_name(saved).is_file() else ""
        if kind == "maintenance":
            what = {"backup": f"Backed up as {name}.", "cleared": f"{n} saved answer{'s were' if n != 1 else ' was'} deleted.",
                    "restored": "Restored." + (f" What was there before is kept as {name}." if name else "")}.get(done, "")
            if name and not (re.fullmatch(r"history_[\w]+\.db", name) and (Path(backup_dir()) / name).is_file()):
                what = ""
            return show_form(request, kind, form, saved=saved, kept=kept, done=what)
        return show_form(request, kind, form, saved=saved, kept=kept)

    @app.post("/settings/{kind}")
    def save_settings(request: Request, kind: str, typed: dict = Depends(typed_boxes)):
        try:
            form = settings_form(kind, typed)
        except (yaml.YAMLError, ValueError):
            return RedirectResponse(f"/settings/{kind}", status_code=303)
        try:
            new, kept = form.save(typed.get("token", ""))
        except Refused as e:
            form.errors = e.errors
            return show_form(request, kind, form, e.status, ask=e.ask)
        if new is not None and kind != "profile":   # work that started has its own copy
            cfg.update(new)
            for k in set(cfg) - set(new):
                del cfg[k]
        return RedirectResponse(f"/settings/{kind}?saved={'no' if new is None else kept or 'yes'}", status_code=303)

    # ------------------------------------------------------------ Master
    uploads = app.state.uploads = {}    # what was read, by token, until it is saved. In memory only, the newest few

    def upload_of(token: str) -> dict:
        if token not in uploads:
            raise LookupError("This upload is no longer here. Upload the file again.")
        return uploads[token]

    def version(h: History, number: str) -> dict:
        if not (number.isascii() and number.isdigit() and len(number) < 10):
            raise LookupError("There is no such version.")
        return h.master(int(number))

    def master_page(request: Request, error: str = "", done: str = "", status_code: int = 200):
        content, problem = masters.current(master_paths()[1])
        rows, now = [], None
        if Path(_db_path(cfg)).exists():
            with history() as h:
                rows, now = h.masters()[::-1], masters.current_version(h, content)
        return page(request, "master.html", {
            "master": content, "problem": problem, "versions": rows, "now": now, "error": error, "done": done,
            "notes": masters.lint(content, cfg) if content else []}, status_code, here="/master")

    @app.get("/master")
    def show_master(request: Request, saved: str = "", same: str = ""):
        done = f"Saved as the current version, number {saved}." if saved.isdigit() else \
            f"Version {same} is already the current version." if same.isdigit() else \
            "This is already the current version. Nothing was changed." if same else ""
        return master_page(request, done=done)

    proved: dict = {}

    @app.get("/skills")
    def show_skills(request: Request, skill: str = "", evidence: str = "", category: str = ""):
        path = master_paths()[1]
        known = (masters.state(path), repr(cfg))        # worked out again only when the master or the settings change
        master, problem = masters.current(path)
        if proved.get("known") != known:
            proved.update(known=known, rows=proof.skills(master, cfg) if master else [])
        rows = proved["rows"]
        categories = {s["id"]: s["label"] for s in (master or {}).get("skills", []) if s["items"]}
        found_key = has_key(skill)
        skill, evidence = "" if found_key else skill.strip(), evidence if evidence in proof.KINDS else ""
        category = category if category in categories else ""
        counts = {k: sum(r.kind == k for r in rows) for k in proof.KINDS}
        shown = proof.pick(rows, skill, evidence, category)
        learning = []
        if Path(_db_path(cfg)).is_file():               # looking makes no file
            with history() as h:
                learning = h.to_learn(same_skill())
        return page(request, "evidence.html", {
            "error": KEY_TYPED if found_key else "", "rows": shown, "total": len(rows), "alone": counts["skills"], "counts": counts, "kinds": proof.KINDS,
            "categories": categories, "skill": skill, "evidence": evidence, "category": category, "master": master,
            "problem": problem, "filtered": bool(skill or evidence or category), "learning": learning})

    def same_skill():
        """All names of a skill, from the aliases in the settings."""
        return TruthRules.from_cfg(cfg).names_for

    @app.post("/skills/learn/{number}/remove")
    def stop_learning(number: int):
        with history() as h:
            h.unlearn(number)
        return RedirectResponse("/skills", status_code=303)

    # ------------------------------------------------------------ Score: without a run, so nothing is saved
    def quality_facts(resume, q) -> dict:
        return {"q": q, "places": alone.by_place(resume, q) if q else [], "bullets": sum(len(e.bullets) for e in resume.entries) if q else 0}

    def score_page(request: Request, error: str = "", jd: str = "", status_code: int = 200):
        master, problem = masters.current(master_paths()[1])
        facts = quality_facts(*(alone.score_master(master, cfg) if master else (None, None)))
        return page(request, "scoring.html", {**facts, "problem": problem, "error": error, "jd": jd, "longest": MAX_POSTING},
                    status_code, here="/score")

    @app.get("/score")
    def show_score(request: Request, source: str = Query("", alias="from")):
        return score_page(request, jd=wizard.scoring(source).jd if source else "")

    @app.post("/score/posting")
    def score_against(request: Request, jd: str = Form(""), posting: UploadFile | None = File(None)):
        master, problem = masters.current(master_paths()[1])
        try:
            jd = _posting_text(jd, posting)
            if not master:
                raise RunError(problem or "Upload your resume on the Master page first.")
            check_posting(jd)
        except RunError as e:
            return score_page(request, "" if str(e) == problem else str(e), hide_keys(jd), 400)
        job = ScoreJob(cfg, master, hide_keys(jd))
        job.note = KEY_IN_POSTING if has_key(jd) else ""
        jd = job.jd
        try:
            wizard.add(job)
        except Busy as e:
            return score_page(request, str(e), jd, 409)
        return RedirectResponse(job.url, status_code=303)

    @app.post("/score/files")
    def score_pair(request: Request, docx: UploadFile | None = File(None), pdf: UploadFile | None = File(None)):
        """The two files are written to a temporary folder for the check, and removed after it."""
        names = [_file_name(f.filename or "") if f else "" for f in (docx, pdf)]
        try:
            if not all(names):
                raise masters.Problem("Pick both files: the .docx and the .pdf.")
            if [Path(n).suffix.lower() for n in names] != [".docx", ".pdf"]:
                raise masters.Problem("Pick the Word file (.docx) in the first box and the PDF (.pdf) in the second.")
            data = [f.file.read(max(masters.LIMITS.values()) * 1_048_576 + 1) for f in (docx, pdf)]
            for name, content in zip(names, data):
                try:
                    masters.check_file(name, content)
                except masters.Problem as e:
                    raise masters.Problem(f"{name}: {e}") from None
        except masters.Problem as e:
            return score_page(request, str(e), status_code=400)
        with tempfile.TemporaryDirectory(prefix="rf_score_", ignore_cleanup_errors=True) as folder:
            paths = [Path(folder) / f"resume{ext}" for ext in (".docx", ".pdf")]
            for path, content in zip(paths, data):
                path.write_bytes(content)
            ats, resume, q = alone.score_files(*paths, cfg)
        if has_key([ats, resume, q]):
            return score_page(request, "These files have text that looks like a key, so they were not scored. Take it out and try again.",
                              status_code=400)
        return page(request, "score_files.html", {**quality_facts(resume, q), "names": names, "ats": ats,
                                                  "scores_note": HEURISTICS_NOTE}, here="/score")

    @app.get("/score/{jid}")
    def show_match(request: Request, jid: str):
        job = wizard.scoring(jid)
        r = job.result if job.finished else None
        return page(request, "score_match.html", {"job": job, "reading": job.reading_note, "s": job.status(), "r": r, "scores_note": HEURISTICS_NOTE}, here=job.url)

    @app.get("/score/{jid}/status")
    def match_status(jid: str):
        return wizard.scoring(jid).status()

    @app.post("/score/{jid}/retry")
    def match_again(jid: str):
        job = wizard.scoring(jid)
        if job.state == "failed":
            wizard.start(job, job.part)
        return RedirectResponse(job.url, status_code=303)

    @app.post("/master/upload")
    def upload_master(request: Request, resume: UploadFile | None = File(None)):
        name = _file_name(resume.filename or "") if resume else ""
        try:
            new = masters.read_upload(name, resume.file.read(max(masters.LIMITS.values()) * 1_048_576 + 1) if name else b"")
        except masters.Problem as e:
            return master_page(request, str(e), status_code=400)
        token = secrets.token_urlsafe(12)
        uploads[token] = {"new": new, "seen": ""}
        for old in list(uploads)[:-5]:
            uploads.pop(old, None)
        return RedirectResponse(f"/master/upload/{token}", status_code=303)

    @app.get("/master/upload/{token}")
    def check_upload(request: Request, token: str, error: str = "", status_code: int = 200):
        up, path = upload_of(token), master_paths()[1]
        up["seen"] = masters.state(path)            # before it is read, so a later change is noticed
        old, _ = masters.current(path)
        new = up["new"]
        return page(request, "master_upload.html", {
            "new": new, "old": old, "token": token, "error": error, "notes": masters.lint(new, cfg),
            "same": bool(old) and masters.same_content(old, new), "pdf": new["source_file"].lower().endswith(".pdf"), "changed": masters.changes(old, new) if old else [],
            "ids": masters.moved_ids(old, new) if old else []}, status_code, here=f"/master/upload/{token}")

    @app.post("/master/upload/{token}/save")
    def save_upload(request: Request, token: str):
        up, (master_file, master_json) = upload_of(token), master_paths()
        now, _ = masters.current(master_json)
        if now and masters.same_content(now, up["new"]):
            return RedirectResponse("/master?same=yes", status_code=303)
        try:
            number = masters.save(_db_path(cfg), master_json, master_file, up["new"], note="uploaded", seen=up["seen"])
        except masters.Changed as e:
            return check_upload(request, token, str(e), 409)
        except masters.Problem as e:
            return check_upload(request, token, str(e), 400)
        uploads.pop(token, None)
        return RedirectResponse(f"/master?saved={number}", status_code=303)

    # ---- editing
    drafts = app.state.drafts = {}      # edits on the Save step, by token, until they are saved. In memory only

    async def typed_rows(request: Request) -> list[tuple[str, str]]:
        form = await request.form(max_fields=20_000)
        return [(k, v) for k, v in form.multi_items() if isinstance(v, str)]

    def editor(request: Request, form: dict, seen: str, focus: str = "", errors: dict | None = None, problem: str = "",
               status_code: int = 200):
        base = masters.current(master_paths()[1])[0] or {}
        new, _ = editing.close_form(form, base)
        return page(request, "master_edit.html", {
            "f": form, "seen": seen, "focus": focus, "errors": errors or {}, "problem": problem, "dirty": new != base,
            "opened": {".".join(x.split(".")[:2]) for x in (focus, *(errors or {}))},
            "notes": editing.notes(form, new, cfg)}, status_code, here="/master/edit")

    def draft_of(token: str) -> dict:
        if token not in drafts:
            raise LookupError("These edits are no longer here. They are lost when resume-forge is restarted before they are saved.")
        return drafts[token]

    @app.get("/master/edit")
    def edit_master(request: Request):
        path = master_paths()[1]
        seen = masters.state(path)
        content, _ = masters.current(path)
        if content is None:
            return RedirectResponse("/master", status_code=303)
        return editor(request, editing.open_form(content), seen)

    @app.post("/master/edit")
    def edit_step(request: Request, typed: list = Depends(typed_rows)):
        keys = [k for k, v in typed if has_key(v) and k != "seen"]
        typed = [(k, v if k == "seen" and re.fullmatch(r"[0-9a-f]*", v) else hide_keys(v, "")) for k, v in typed]
        form, sent = editing.parse(typed), dict(typed)
        do, seen, path = sent.get("do", ""), sent.get("seen", ""), master_paths()[1]
        base = masters.current(path)[0] or {}
        if keys:
            return editor(request, form, seen, keys[0], {k: "Text that looks like a key was taken out of this box." for k in keys}, KEY_TYPED, 400)
        if do == "check":
            return editor(request, form, seen)
        if do not in ("review", "preview"):
            return editor(request, form, seen, editing.apply(form, do, editing.used_ids(base, _db_path(cfg))))
        new, errors = editing.close_form(form, base)
        if errors:
            return editor(request, form, seen, next(iter(errors)), errors, "Nothing was saved. Fill in the marked boxes.", 400)
        if do == "preview":
            job = PreviewJob(dict(cfg), new)
            wizard.add(job)
            return RedirectResponse(job.url, status_code=303)
        token = secrets.token_urlsafe(12)
        drafts[token] = {"form": form, "seen": seen, "note": ""}
        for old in list(drafts)[:-5]:
            drafts.pop(old, None)
        return RedirectResponse(f"/master/edit/{token}/review", status_code=303)

    @app.post("/master/edit/notes")
    def edit_notes(typed: list = Depends(typed_rows)):
        form = editing.parse([(k, hide_keys(v, "")) for k, v in typed])
        new, _ = editing.close_form(form, masters.current(master_paths()[1])[0] or {})
        return {"notes": editing.notes(form, new, cfg)}

    @app.get("/master/edit/{token}")
    def edit_again(request: Request, token: str):
        d = draft_of(token)
        return editor(request, d["form"], d["seen"])

    @app.get("/master/edit/{token}/review")
    def review_edits(request: Request, token: str, error: str = "", status_code: int = 200):
        d = draft_of(token)
        base = masters.current(master_paths()[1])[0] or {}
        new, _ = editing.close_form(d["form"], base)
        changed = masters.changes(base, new, by_id=True)
        return page(request, "master_save.html", {
            "token": token, "changed": changed, "n": masters.counts(changed), "same": new == base, "note": d["note"],
            "longest": masters.MAX_NOTE, "error": error}, status_code, here=f"/master/edit/{token}/review")

    @app.post("/master/edit/{token}/save")
    def save_edits(request: Request, token: str, note: str = Form("")):
        d, (master_file, master_json) = draft_of(token), master_paths()
        d["note"] = " ".join(hide_keys(note, "").split())[:masters.MAX_NOTE]
        if has_key(note):
            return review_edits(request, token, KEY_TYPED, 400)
        seen, (base, _) = masters.state(master_json), masters.current(master_json)
        new, errors = editing.close_form(d["form"], base or {})
        if new == base or errors:
            return RedirectResponse(f"/master/edit/{token}/review", status_code=303)
        try:
            if seen != d["seen"]:
                d["seen"] = seen
                raise masters.Changed("Your master was changed after you opened the editor. Your text is kept. The differences below are "
                                      "with the changed master: saving replaces it, and it stays in the versions.")
            number = masters.save(_db_path(cfg), master_json, master_file, new, note=d["note"] or "edited", seen=seen)
        except masters.Problem as e:
            return review_edits(request, token, str(e), 409 if isinstance(e, masters.Changed) else 400)
        drafts.pop(token, None)
        return RedirectResponse(f"/master?saved={number}", status_code=303)

    @app.get("/master/preview/{jid}")
    def show_preview(request: Request, jid: str):
        job, most = wizard.preview(jid), page_limit(cfg)
        return page(request, "master_preview.html", {
            "job": job, "s": job.status(), "limit": pages_said(most),
            "pages": page_sizes(job.files["pdf"]) if job.finished else []}, here=job.url)

    @app.get("/master/preview/{jid}/status")
    def preview_status(jid: str):
        return wizard.preview(jid).status()

    @app.post("/master/preview/{jid}/retry")
    def preview_again(jid: str):
        job = wizard.preview(jid)
        if job.state == "failed":
            wizard.start(job, job.part)
        return RedirectResponse(job.url, status_code=303)

    @app.get("/master/preview/{jid}/pages/{n}")
    def preview_picture(jid: str, n: int):
        png = page_image(wizard.preview(jid).files.get("pdf", b""), n)
        if png is None:
            raise LookupError(f"Page {n} of this preview could not be shown.")
        return Response(png, media_type="image/png")

    @app.get("/master/preview/{jid}/files/{kind}")
    def preview_file(jid: str, kind: str):
        data = wizard.preview(jid).files.get(kind)
        if data is None:
            raise LookupError("There is no such file.")
        return file_response({"data": data, "path": f"Master resume preview.{kind}"}, kind)

    @app.get("/master/compare")
    def compare_versions(request: Request, a: str = "", b: str = ""):
        with history() as h:
            old, new = version(h, a), version(h, b)
        return page(request, "master_compare.html", {"heading": f"Version {a} to Version {b}", "use": None,
                                                     "changed": masters.changes(old["content"], new["content"])})

    @app.post("/master/versions/{number}/use")
    def use_version(request: Request, number: str, sure: str = Form("")):
        master_file, master_json = master_paths()
        with history() as h:
            wanted = version(h, number)["content"]
        now, _ = masters.current(master_json)
        if now and masters.same_content(now, wanted):
            return RedirectResponse(f"/master?same={number}", status_code=303)
        if sure != "yes":
            return page(request, "master_compare.html", {
                "heading": f"Make version {number} the current one?", "use": number,
                "changed": masters.changes(now, wanted) if now else []}, here="/master")
        try:
            new = masters.save(_db_path(cfg), master_json, master_file, wanted, note=f"version {number} again")
        except masters.Problem as e:
            return master_page(request, str(e), status_code=400)
        return RedirectResponse(f"/master?saved={new}", status_code=303)

    @app.get("/master/download/{kind}")
    def download_master(kind: str):
        path = Path(master_paths()[1])
        content, problem = masters.current(path)
        if kind not in ("docx", "json") or not content:
            raise LookupError(problem or "There is no such file.")
        data = masters.to_docx(content) if kind == "docx" else path.read_bytes()
        return file_response({"data": data, "path": f"Master resume {date.today()}.{kind}"}, kind)

    # ------------------------------------------------------------ New application
    def master_facts() -> dict:
        """What the form says about the master: ready, edited by hand, to be converted, or a problem."""
        master_file, master_json = master_paths()
        out = {"status": "", "file": master_file, "json": master_json, "problem": "", "summary": "", "token": "",
               "content": None}
        try:
            out["status"], out["content"] = master_status(master_file, master_json)
            if out["status"] == "convert":
                lines: list[str] = []
                with listen(lines.append):
                    ensure_master(master_file, master_json, dry_run=True, cfg=cfg)
                out["summary"], out["token"] = lines[0], file_hash(master_file)
        except (ConversionError, ExtractError, OSError, ValueError) as e:
            out["status"], out["problem"] = "problem", str(e)
        return out

    RUN_STEPS = [(k, name) for k, name in STEPS.items() if k != "messages"]         # the AI steps of a run

    def options_now() -> dict | None:
        """What the options on the Job posting page are when none is chosen."""
        try:
            providers, roles = resolve_providers(cfg)
        except LLMError:
            return None
        return {"summary": cfg.get("summary") or "auto", "steps": RUN_STEPS, "roles": roles, "providers": list(providers.values())}

    def option_fields(summary: str = Form(""), tag: str = Form(""), skip_improve: str = Form(""), fresh: list[str] = Form([]),
                      extraction: str = Form("", alias="provider.extraction"), tailoring: str = Form("", alias="provider.tailoring"),
                      critic: str = Form("", alias="provider.critic"), improve: str = Form("", alias="provider.improve")) -> dict:
        picked = {"extraction": extraction, "tailoring": tailoring, "critic": critic, "improve": improve}
        return {"summary": summary, "tag": " ".join(tag.split()), "skip_improve": skip_improve == "yes", "fresh": fresh,
                "providers": {k: v for k, v in picked.items() if v}}

    def check_options(form: dict) -> None:
        """RunError says which option can't be used."""
        if form.get("summary", "") not in ("", "on", "off", "auto"):
            raise RunError("Pick On, Off or Auto for the summary.")
        if len(form.get("tag", "")) > MAX_TAG:
            raise RunError(f"A file name tag can have at most {MAX_TAG} characters.")
        if set(form.get("fresh", [])) - {k for k, _ in RUN_STEPS}:
            raise RunError("Pick the steps that ask again from the list.")
        if picked := form.get("providers"):
            unknown = set(picked.values()) - set(resolve_providers(cfg)[0])
            if unknown:
                raise RunError(f"This provider is not in Settings any more: {', '.join(sorted(unknown))}. Pick another one under Options.")

    def waiting() -> list[dict]:
        with history() as h:
            return [c for c in h.chats() if not c["letter_id"]]

    def new_page(request: Request, form: dict, error: str = "", status_code: int = 200):
        return page(request, "new.html", {"form": form, "error": error, "master": master_facts(), "now": options_now(), "tag_limit": MAX_TAG,
                                          "job": wizard.unfinished(), "longest": MAX_POSTING, "chats": waiting()}, status_code, here="/new")

    @app.get("/new")
    def new_application(request: Request, source: str = Query("", alias="from"), again: str = ""):
        form = {"jd": "", "company": "", "role": ""}
        if _numbers([again]):                           # a run to re-tailor, with options
            form = stored_form(int(again))
        if source:
            form = wizard.job(source).form
        return new_page(request, form)

    @app.post("/new")
    def read_posting(request: Request, jd: str = Form(""), company: str = Form(""), role: str = Form(""),
                     convert: str = Form(""), again: str = Form(""), posting: UploadFile | None = File(None),
                     chosen: dict = Depends(option_fields), where: dict = Depends(where_fields)):
        form = {"jd": jd, "company": company.strip(), "role": role.strip(), "again": None, **chosen, **where}
        if _numbers([again]):
            with history() as h:
                form["again"] = int(again) if h.exists(int(again)) else None
        try:
            form["jd"] = _posting_text(jd, posting)
        except RunError as e:
            return new_page(request, without_keys(form), str(e), 400)
        return begin(request, form, convert)

    def begin(request: Request, form: dict, convert: str = ""):
        form = {**form, "key_note": KEY_IN_POSTING if has_key(form["jd"]) else form.get("key_note", ""), "jd": hide_keys(form["jd"])}
        if has_key(form):
            return new_page(request, without_keys(form, ""), KEY_TYPED, 400)
        try:
            check_posting(form["jd"])
            check_options(form)
            form.update(clean_where(form))
        except (RunError, ValueError) as e:
            return new_page(request, form, str(e), 400)
        if wizard.busy():
            return new_page(request, form, str(Busy()), 409)
        master = master_facts()
        if master["status"] == "problem":
            return new_page(request, form, master["problem"], 400)
        content = master["content"]
        if master["status"] == "convert":
            if convert != master["token"]:          # the box stands for the summary that was shown
                return new_page(request, form, f"Tick the box to save {master['json']} first.", 400)
            try:
                content = read_master(master["file"])
                masters.save(_db_path(cfg), master["json"], master["file"], content, note="converted")
                content = masters.current(master["json"])[0]
            except (masters.Problem, ConversionError, ExtractError, OSError) as e:
                return new_page(request, form, str(e), 400)
        job = Job(cfg, content, master["file"], form)
        try:
            wizard.add(job)
        except Busy as e:
            return new_page(request, form, str(e), 409)
        return RedirectResponse(job.url, status_code=303)

    def progress_page(request: Request, job: Job):
        if request.url.path != job.where():
            return RedirectResponse(job.where(), status_code=303)
        return page(request, "progress.html", {"job": job, "s": job.status()})

    @app.get("/new/{jid}")
    def reading(request: Request, jid: str):
        return progress_page(request, wizard.job(jid))

    @app.get("/new/{jid}/tailor")
    def tailoring(request: Request, jid: str):
        return progress_page(request, wizard.job(jid))

    @app.get("/new/{jid}/status")
    def job_status(jid: str):
        return wizard.job(jid).status()

    @app.post("/new/{jid}/retry")
    def retry(jid: str):
        job = wizard.job(jid)
        if job.state == "failed":
            wizard.start(job, job.part)
        return RedirectResponse(job.where(), status_code=303)

    def letter_boxes(why_company: str = Form(""), why_role: str = Form(""), anything: str = Form("")) -> dict:
        return {"why_company": why_company, "why_role": why_role, "anything": anything}

    def copy_resume(request: Request, job: Job):
        """The text block for a resume with its letter, saved so the answer can come days later. The AI is not asked."""
        try:
            run = job._new_run()                    # the application itself stays as it is
            run.use_reading(job.run.jd, job.run.job)
            run.approve(job.run.review.approved(), "browser")
            maker = external.maker_for(run, job.boxes)
            code, text = external.block(maker, run, answer_pages.ready(job.questions))
        except (ValueError, PrivacyError, RunError) as e:
            return skills_page(request, job, error=str(e), status_code=400)
        with history() as h:
            job.chat = h.save_chat(code=code, master=job.master, data=job.to_save(run.approved), block=text, company=maker.company, role=maker.role)
        return RedirectResponse(f"/paste/{job.chat}", status_code=303)

    # ------------------------------------------------------------ Paste from AI chat (external.py). Nothing here asks the AI.
    def chats_page(request: Request, problems: list[str] = (), pasted: str = ""):
        with history() as h:
            return page(request, "chat_list.html", {"chats": h.chats(), "problems": problems, "pasted": pasted, "longest": external.MAX_ANSWER},
                        400 if problems else 200, here="/paste")

    @app.get("/paste")
    def paste_from_chat(request: Request):
        return chats_page(request)

    @app.post("/paste")
    def paste_anywhere(request: Request, answer: str = Form("")):
        """The answer says which block it belongs to."""
        try:
            code = external.code_in(answer)
        except external.AnswerProblem as e:
            return chats_page(request, e.problems, answer)
        with history() as h:
            cid = h.chat_with(code)
        if cid is None:
            return chats_page(request, [f"No copied text has the code {code[:20]}. It may have been deleted, or the AI changed made_for."], answer)
        return take_answer(request, cid, answer)

    # ------------------------------------------------------------ Just want file (pasted_resume.py). An AI only reads the posting.
    FILES = ("company", "role", "to_name", "posting", "resume", "letter", "earlier", *where_of({}))

    def files_page(request: Request, form: dict, error: str = "", problems: list = (), status_code: int = 200):
        master, problem = masters.current(master_paths()[1])
        return page(request, "files.html", {"form": form, "error": error, "problems": problems, "master": master, "problem": problem,
                                            "longest_posting": MAX_POSTING,
                                            "longest": pasted_resume.MAX_TEXT, "longest_letter": pasted_letter.MAX_TEXT}, status_code, here="/paste/files")

    @app.get("/paste/files")
    def show_files(request: Request, job: str = ""):
        old = wizard.message(job) if job else None
        if isinstance(old, FilesJob):
            old.away = True
        return files_page(request, old.form if isinstance(old, FilesJob) else dict.fromkeys(FILES, ""))

    @app.post("/paste/files")
    def make_these_files(request: Request, company: str = Form(""), role: str = Form(""), to_name: str = Form(""), resume: str = Form(""),
                         letter: str = Form(""), posting: str = Form(""), earlier: str = Form(""), where: dict = Depends(where_fields)):
        """earlier: the entry whose text was edited. It is kept, and this makes a new one."""
        form = {"company": company.strip(), "role": role.strip(), "to_name": to_name.strip(), "resume": resume.replace("\r\n", "\n"),
                "letter": letter.replace("\r\n", "\n"), "posting": posting.replace("\r\n", "\n").strip(), "earlier": earlier if _numbers([earlier]) else "", **where}
        if has_key(form):
            return files_page(request, without_keys(form, ""), KEY_TYPED, status_code=400)
        master, _ = masters.current(master_paths()[1])
        if not master:
            return files_page(request, form, status_code=400)
        if not resume.strip() and not letter.strip():
            return files_page(request, form, "Paste a resume, a cover letter or both.", status_code=400)
        try:
            form.update(clean_where(form))
        except ValueError as e:
            return files_page(request, form, str(e), status_code=400)
        if len(form["posting"].encode("utf-8", "replace")) > MAX_POSTING:
            return files_page(request, form, "This posting is too long. Paste only the posting's own text.", status_code=400)
        try:
            pasted = pasted_resume.read(form["resume"]) if resume.strip() else None
            draft = pasted_letter.prepare({**form, "body": form["letter"]}, master["header"], master, cfg) if letter.strip() else None
        except pasted_resume.PasteError as e:
            return files_page(request, form, problems=e.problems, status_code=400)
        except pasted_letter.LetterError as e:
            return files_page(request, form, f"Cover letter: {e}", status_code=400)
        new, now = FilesJob({**cfg, "history_file": _db_path(cfg)}, form, master, pasted, draft), wizard.writing()
        if now and now.same(new):                   # pressed twice
            return RedirectResponse(now.where(), status_code=303)
        try:
            wizard.add(new)
        except Busy as e:
            return files_page(request, form, str(e), status_code=409)
        return RedirectResponse(new.url, status_code=303)

    def made_files(number: int) -> dict:
        with history() as h:
            return h.made(number)

    def made_file(number: int, kind: str) -> dict:
        f = next((f for f in made_files(number)["files"] if f["kind"] == kind), None)
        if f is None:
            raise LookupError("There is no such file.")
        return f

    def without_proof(m: dict) -> list[str]:
        """The skills of this entry that the master does not have."""
        data = m["data"]
        return data["added"] if "added" in data else (data.get("resume") or {}).get("missing") or []

    def master_now(h: History, m: dict) -> dict:
        return masters.current(master_paths()[1])[0] or h.master(m["master_id"])["content"]

    @app.get("/paste/files/{number}")
    def show_made(request: Request, number: int):
        m = made_files(number)
        files = {f["kind"]: f["data"] for f in m["files"]}
        same, missing = same_skill(), without_proof(m)
        with history() as h:
            boxes = boxes_of(h.application_of(f"M{number}"))
            found = signs.of_made(m, h.master(m["master_id"])["content"])
            learning = {n.casefold() for x in h.to_learn(same) for n in (x["term"], *same(x["term"]))} if missing else set()
        return page(request, "files_done.html", {
            "signs": found,
            "longest_posting": MAX_POSTING, "missing": missing, "to_learn": [t for t in missing if t.casefold() not in learning],
            "scores_note": HEURISTICS_NOTE, "reading": m["data"].get("reading") or {}, "label": pasted_resume.LABEL,
            "m": m, "kinds": list(files), "mark": pasted_resume.MARK, "form": {**m["form"], "earlier": str(number), **boxes},
            "longest": pasted_resume.MAX_TEXT, "longest_letter": pasted_letter.MAX_TEXT,
            "pages": {k: page_sizes(files[f"{k}_pdf"]) for k in ("resume", "letter") if f"{k}_pdf" in files}}, here=f"/paste/files/{number}")

    @app.get("/paste/files/{number}/pages/{what}/{n}")
    def made_page(number: int, what: str, n: int):
        png = page_image(made_file(number, f"{what}_pdf")["data"], n)
        if png is None:
            raise LookupError("This page could not be shown.")
        return Response(png, media_type="image/png")

    @app.get("/paste/files/{number}/files/{kind}")
    def download_made(number: int, kind: str):
        return file_response(made_file(number, kind), kind.rpartition("_")[2])

    @app.post("/paste/files/{number}/check")
    def check_made(number: int):
        """Again, beside the master as it is now. The files and the scores stay as they are."""
        with history() as h:
            m = h.made(number)
            if not m["form"]["resume"].strip():
                raise LookupError("There is no resume to check.")
            master, pasted, data = master_now(h, m), pasted_resume.read(m["form"]["resume"]), m["data"]
            rows = pasted_resume.check(pasted, master, cfg)
            if "not_scored" in data:                    # an entry from before the scores stays as it was
                data.update(look=pasted_resume.to_look_at(rows), added=pasted_resume.missing_skills(pasted, master, cfg), older=bool(data.get("score")))
            h.save_check(number, rows, data)
        tracker.update(_db_path(cfg))                       # the skills without proof may be others now
        return RedirectResponse(f"/paste/files/{number}#checked", status_code=303)

    @app.post("/paste/files/{number}/score")
    def score_made(number: int):
        """Read the posting and score again. No file is made."""
        with history() as h:
            m = h.made(number)
            if not (m["form"].get("posting") and m["form"]["resume"].strip() and "not_scored" in m["data"]):
                raise LookupError("There is nothing to score.")
            master = master_now(h, m)
        new, now = ScoreFilesJob({**cfg, "history_file": _db_path(cfg)}, m, master, pasted_resume.read(m["form"]["resume"])), wizard.writing()
        if now and now.same(new):                   # pressed twice
            return RedirectResponse(now.where(), status_code=303)
        wizard.add(new)
        return RedirectResponse(new.url, status_code=303)

    @app.post("/paste/files/{number}/learn")
    def learn_made(number: int):
        """Only when asked: the skills the master does not have go on the learning list, as in the Skills step."""
        with history() as h:
            m = h.made(number)
            for term in without_proof(m):
                h.learn(term, m["form"].get("posting") or "", same_skill())
        return RedirectResponse(f"/paste/files/{number}#missing", status_code=303)

    @app.post("/paste/files/{number}/delete")
    def delete_made(request: Request, number: int, sure: str = Form("")):
        if sure != "yes":
            return page(request, "error.html", {"heading": "Not deleted", "message": "Confirm it on the page of the files."}, 400, here="/paste")
        with wizard.idle(), history() as h:
            h.delete_made(number)
            wizard.forget_files(number)
        tracker.update(_db_path(cfg))
        return RedirectResponse("/", status_code=303)

    def opened(cid: int):
        """(the block, its application or None for a letter alone, the letter's maker, why it is out of date)."""
        with history() as h:
            c = h.chat(cid)
            boxes = c["data"]["boxes"]
            if c["owner"]:
                r = h.owner(c["owner"])
                maker = external.letter_maker(r, h.master(r["master_id"])["content"], boxes, cfg)
                return c, None, maker, "" if external.code_of(external.facts(maker)) == c["code"] else "The rules for picking its lines changed since it was copied."
        master, problem = masters.current(master_paths()[1])
        if not master:
            raise LookupError(problem or "Upload your resume on the Master page first.")
        job, old = Job.from_chat(cfg, master, master_paths()[0], c), "Your master, your skills or your resume rules changed since it was copied, so an answer to it can't be checked fairly."
        try:
            job.run.approve(job.run.review.approved(), "browser")
            maker = external.maker_for(job.run, boxes)
            return c, job, maker, "" if external.code_of(external.facts(maker, job.run)) == c["code"] else old
        except (RunError, ValueError):
            return c, job, None, old

    def checked(c: dict, job: Job | None, maker: Maker, answer: dict):
        return external.check(answer, run=job.run, boxes=c["data"]["boxes"]) if job else external.check(answer, maker=maker)

    def answer_version(answer: dict | None) -> str:
        return hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()[:16]

    def chat_page(request: Request, cid: int, problems: list[str] = (), pasted: str = "", error: str = "", status_code: int = 200, left: list = ()):
        c, job, maker, stale = opened(cid)
        found = checked(c, job, maker, c["answer"]) if c["answer"] and not stale else None
        return page(request, "chat.html", {
            "left": left, "not_copied": answers.left_out(c["data"].get("questions") or []),
            "c": c, "stale": stale, "found": found, "problems": problems, "pasted": pasted, "error": error, "seen": answer_version(c["answer"]), "longest": external.MAX_ANSWER,
            "whole": json.dumps(c["answer"], ensure_ascii=False, indent=1) if c["answer"] else ""}, status_code, here=f"/paste/{cid}")

    def take_answer(request: Request, cid: int, text: str):
        c, job, _, stale = opened(cid)
        if stale:
            return chat_page(request, cid)
        try:
            answer = external.read(text, c["code"], job is not None)
        except external.AnswerProblem as e:
            return chat_page(request, cid, e.problems, text, status_code=400)
        with history() as h:
            h.answer_chat(cid, answer)
        return RedirectResponse(f"/paste/{cid}", status_code=303)

    @app.get("/paste/{cid}")
    def one_chat(request: Request, cid: int):
        return chat_page(request, cid)

    @app.post("/paste/{cid}")
    async def change_answer(request: Request, cid: int):
        form = await request.form(max_fields=20_000)
        sent = {k: v for k, v in form.multi_items() if isinstance(v, str)}
        return await run_in_threadpool(changed_answer, request, cid, sent)

    def changed_answer(request: Request, cid: int, sent: dict[str, str]):
        action = sent.pop("action", "")
        if action == "paste" or "answer" in sent:
            return take_answer(request, cid, sent.get("answer", ""))
        c, job, maker, stale = opened(cid)
        sure = sent.pop("sure", "")
        if stale or not c["answer"]:
            return chat_page(request, cid)
        if sent.pop("seen", "") != answer_version(c["answer"]):
            return chat_page(request, cid, error="The answer was changed in another window, so your last change was not saved. This is how it is now.", status_code=409)
        answer = external.edit(c["answer"], sent, action, job.run if job else None)
        with history() as h:
            h.answer_chat(cid, answer)
        if action != "build":
            return RedirectResponse(f"/paste/{cid}", status_code=303)
        found = checked(c, job, maker, answer)
        if found.resume_failed or not job and not (found.draft and found.draft.sentences):
            return chat_page(request, cid, error="Nothing was built. Fix the lines below first.", status_code=400)
        if job and sure != answer_version(answer) and (left := signs.of_answer(answer, job.master)):
            return chat_page(request, cid, left=left)
        if job:
            job.answer, job.part = answer, "tailoring"
            work: Job | MessageJob = job
        else:
            work = MessageJob(maker, address(c["owner"]), _db_path(cfg), draft=found.draft, chat=cid)
        try:
            wizard.add(work)
        except Busy as e:
            return chat_page(request, cid, error=str(e), status_code=409)
        if job:
            wizard.drop_chat(cid, but=job)
        return RedirectResponse(work.where(), status_code=303)

    @app.post("/paste/{cid}/new")
    def new_block(cid: int):
        """The same posting with the master of today, from Skills on."""
        c, job, _, _ = opened(cid)
        if job is None:
            return RedirectResponse(f"{address(c['owner'])}/messages", status_code=303)
        wizard.keep(job)
        return RedirectResponse(job.url + "/skills", status_code=303)

    @app.post("/paste/{cid}/delete")
    def delete_chat(request: Request, cid: int, sure: str = Form("")):
        if sure != "yes":
            return page(request, "error.html", {"heading": "Not deleted", "message": "Confirm it on the block's page."}, 400, here="/paste")
        with wizard.idle(), history() as h:
            h.delete_chat(cid)
            wizard.drop_chat(cid)
        return RedirectResponse("/paste", status_code=303)

    @app.post("/letters/{lid}/copy")
    def copy_letter(request: Request, lid: int, form: dict = Depends(message_fields), with_questions: str = Form("")):
        """The text block for a cover letter from this entry's lines."""
        owner = f"L{lid}"
        if only_letter(owner):
            raise LookupError("This entry is a letter you pasted. It has no posting to copy.")
        with history() as h:
            r = h.owner(owner)
            master = h.master(r["master_id"])["content"]
            asked = [{**x, "answer": ""} for x in h.questions(owner)] if with_questions else []
        boxes = {k: form[k] for k in LETTER_BOXES}
        try:
            maker = external.letter_maker(r, master, boxes, cfg)
            code, text = external.block(maker, None, asked)
        except (ValueError, PrivacyError) as e:
            return message_form(request, owner, address(owner), None, form, str(e), 400)
        with history() as h:
            cid = h.save_chat(code=code, master=master, data={"boxes": boxes, "questions": asked}, block=text, company=maker.company, role=maker.role, letter=owner)
        return RedirectResponse(f"/paste/{cid}", status_code=303)

    @app.get("/new/{jid}/skills")
    def skills(request: Request, jid: str, over: str = "", ask: str = ""):
        job = wizard.job(jid)
        if not job.reached("skills"):
            return RedirectResponse(job.where(), status_code=303)
        return skills_page(request, job, over, ask=gap_at(job, ask))

    def gap_at(job: Job, number: str) -> int | None:
        """The place of a missing skill in the review, or None if there is no such place."""
        return next((n for n in _numbers([number]) if n < len(job.run.review.gaps)), None)

    def skills_page(request: Request, job: Job, over: str = "", error: str = "", status_code: int = 200, ask: int | None = None):
        review, same = job.run.review, same_skill()
        with history() as h:
            learning = {n.casefold() for x in h.to_learn(same) for n in (x["term"], *same(x["term"]))} if review.gaps else set()
        groups: dict[str, list] = {}
        for r in review.rows:
            groups.setdefault(r.sid, []).append(r)
        return page(request, "skills.html", {"job": job, "review": review, "groups": groups, "ask": ask, "learning": learning,
                                             "over": review.over_cap() if over else None,
                                             "summary": review.summary_lines()[-1], "error": error, "boxes": {k: BOXES[k] for k in LETTER_BOXES}},
                    status_code, here=job.url + "/skills")

    @app.post("/new/{jid}/skills")
    def choose_skills(request: Request, jid: str, skill: list[str] = Form([]), action: str = Form(""), boxes: dict = Depends(letter_boxes),
                      questions: list = Depends(answer_pages.typed_questions)):
        job = wizard.job(jid)
        if not job.reached("skills"):
            if job.part != "reading":               # Continue pressed twice
                return RedirectResponse(job.where(), status_code=303)
            raise Busy()
        job.boxes, job.questions = boxes, questions
        if action == "reset":
            job.run.review.reset()
            return RedirectResponse(job.url + "/skills", status_code=303)
        job.run.review.choose(_numbers(skill))
        if action == "question":                    # a page with two more empty rows
            return RedirectResponse(job.url + "/skills#asked", status_code=303)
        try:
            answer_pages.ready(questions)
        except ValueError as e:
            return skills_page(request, job, error=str(e), status_code=400)
        if action != "keep" and job.run.review.over_cap():
            return RedirectResponse(job.url + "/skills?over=1#over", status_code=303)
        if action == "chat":
            return copy_resume(request, job)
        wizard.start(job, "tailoring")
        return RedirectResponse(job.where(), status_code=303)

    @app.post("/new/{jid}/skills/missing")
    def missing_skill(jid: str, skill: list[str] = Form([]), learn: str = Form(""), add: str = Form(""), sure: str = Form(""), off: str = Form(""),
                      boxes: dict = Depends(letter_boxes), questions: list = Depends(answer_pages.typed_questions)):
        """One button beside a skill the master does not have. sure: the answer to the question, which has no ticks with it."""
        job = wizard.job(jid)
        if not job.reached("skills"):
            raise Busy()
        if not sure:                                # what was ticked and typed on the page stays
            job.run.review.choose(_numbers(skill))
            job.boxes, job.questions = boxes, questions
        n = gap_at(job, learn or add or sure or off)
        if n is not None:
            gap = job.run.review.gaps[n]
            if add and not job.asked:
                return RedirectResponse(f"{job.url}/skills?ask={n}#missing", status_code=303)
            if off:
                gap.added = False
            else:
                with history() as h:                # an added skill goes on the list too
                    h.learn(gap.term, job.run.jd, same_skill())
            if add or sure:
                gap.added = job.asked = True
        return RedirectResponse(f"{job.url}/skills#missing", status_code=303)

    @app.post("/new/{jid}/skills/count")
    def count_skills(jid: str, skill: list[str] = Form([])):
        job = wizard.job(jid)
        if not job.reached("skills"):
            raise Busy()
        job.run.review.choose(_numbers(skill))
        return {"summary": job.run.review.summary_lines()[-1]}

    @app.get("/new/{jid}/score")
    def scores(request: Request, jid: str):
        job = wizard.job(jid)
        if not job.reached("score"):
            return RedirectResponse(job.where(), status_code=303)
        return page(request, "score.html", {"job": job, "s": job.scores, "reading": job.reading_note, "scores_note": HEURISTICS_NOTE})

    @app.post("/new/{jid}/improve")
    def start_improving(jid: str):
        job = wizard.job(jid)
        if job.part == "tailoring" and job.state == "ready":        # pressed twice: only once
            wizard.start(job, "improving")
        return RedirectResponse(job.where(), status_code=303)

    @app.get("/new/{jid}/improve")
    def improving(request: Request, jid: str):
        job = wizard.job(jid)
        if not job.finished:
            return progress_page(request, job)
        loop = None if job.skipped else job.run.loop
        dropped = []
        for r in loop.rounds if loop else []:
            dropped += [(x.label, x.text, x.why) for x in r.rejected]
            dropped += [(c.label, c.new, f"The whole round was undone: {r.undone}") for c in r.kept if r.undone]
        notes = [n for n in job.run.other_notes if n.startswith("Improvement loop:")]
        return page(request, "improve.html", {"job": job, "loop": loop, "dropped": dropped, "notes": notes})

    def cover_letters(rid: int) -> list[dict]:
        """With their files, newest first."""
        with history() as h:
            return [m for m in reversed(h.messages(rid)) if m["kind"] == "cover_letter" and m["files"]]

    def result_page(request: Request, jid: str, name: str, **extra):
        """Review and Export show the run as History stored it."""
        job = wizard.job(jid)
        if not job.finished:
            return RedirectResponse(job.where(), status_code=303)
        with history() as h:
            r = h.run(job.run.recorded)
            pair = versus(h, r)
            found = signs.of_owner(r, h.master(r["master_id"])["content"], h.messages(r["id"]))
        extra = {k: make(job, r) for k, make in extra.items()}
        return page(request, name, {"job": job, "signs": found, "pair": pair, "reading": reading_of(pair), "r": r, "s": r["scores"] or {}, **extra})

    @app.get("/new/{jid}/review")
    def review(request: Request, jid: str):
        return result_page(
            request, jid, "review.html", changes=lambda job, r: change_groups(r["plan"] or {}),
            pages=lambda job, r: page_sizes(next((f["data"] for f in r["files"] if f["kind"] == "pdf"), b"")),
            fixed=lambda job, r: {c.bid: c.fixed for c in job.run.loop.kept()} if job.run.loop else {})

    @app.get("/new/{jid}/messages")
    def messages_step(request: Request, jid: str, write: str = ""):
        job = wizard.job(jid)
        if not job.finished:
            return RedirectResponse(job.where(), status_code=303)
        return message_form(request, job.run.recorded, job.url, job, {"kind": "cover_letter"} if write == "cover_letter" else None)

    @app.post("/new/{jid}/messages")
    def write_in_wizard(request: Request, jid: str, form: dict = Depends(message_fields)):
        job = wizard.job(jid)
        if not job.finished:
            return RedirectResponse(job.where(), status_code=303)
        return make_message(request, job.run.recorded, job.url, form, job)

    @app.get("/new/{jid}/messages/{mid}")
    def message_step(request: Request, jid: str, mid: int):
        job = wizard.job(jid)
        if not job.finished:
            return RedirectResponse(job.where(), status_code=303)
        return message_page(request, job.run.recorded, mid, job.url, job)

    @app.get("/new/{jid}/export")
    def export(request: Request, jid: str):
        return result_page(request, jid, "export.html", today=lambda job, r: date.today().isoformat(),
                           letters=lambda job, r: cover_letters(r["id"]),
                           applied=lambda job, r: [x for x in r["status_log"] if x["status"] == "applied"])

    return app


def serve(cfg: dict, port: int = 8000, open_browser: bool = True, problem: str = "", config: str = "config.yaml",
          more_ports: int = 0) -> int:
    """Run until Quit or Ctrl+C. If resume-forge already runs here, only open its page."""
    import threading
    import webbrowser

    import uvicorn

    sock, port = reserve(port, more_ports)
    url = f"http://{HOST}:{port}"
    if sock is None:
        print(f"resume-forge is already running at {url}.")
        if open_browser:
            webbrowser.open(url)
        return 0
    url += "/settings" if problem else first_page(cfg)
    app = create_app(cfg, problem, config)
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning", timeout_graceful_shutdown=5))

    def stop():
        t = threading.Timer(1.0, setattr, (server, "should_exit", True))     # after the last page is sent
        t.daemon = True
        t.start()
    app.state.stop = stop
    print(f"resume-forge is at {url} (this computer only). Press Ctrl+C to stop.")
    if open_browser:
        t = threading.Timer(1.0, webbrowser.open, (url,))
        t.daemon = True
        t.start()
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
        app.state.wizard.close()
    return 0
