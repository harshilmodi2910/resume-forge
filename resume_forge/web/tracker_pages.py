"""The Tracker view of History: every application as a table, with your follow-up dates and notes to edit in place. No AI."""
from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .. import tracker
from ..privacy import KEY_TYPED, has_key, without_keys

# the address's name of each column, in the order of the table
SORTS = dict(zip(("date", "company", "role", "location", "link", "source", "resume", "letter", "skills", "answers", "follow_up", "notes"), tracker.COLUMNS))
DUE = {"due": "Follow-up due", "week": "In the next 7 days", "none": "No follow-up date"}
APPLIED = {"week": "This week", "last": "Last week", "30": "Last 30 days"}
NONE = "none"                       # the filter for an empty source
SHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _day(text: str) -> str:
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except ValueError:
        return ""


def counted(rows: list[dict]) -> str:
    due = sum(a["due"] for a in rows)
    return f"{len(rows)} application{'' if len(rows) == 1 else 's'}, {due} follow-up{'' if due == 1 else 's'} due"


def picked(rows: list[dict], f: dict, today: date) -> list[dict]:
    """The rows that match the search and the filters."""
    monday = today - timedelta(days=today.weekday())
    first, last = {"week": (monday, today), "last": (monday - timedelta(days=7), monday - timedelta(days=1)),
                   "30": (today - timedelta(days=30), today)}.get(f["applied"], (None, None))
    since, until = max(f["since"], first.isoformat() if first else ""), min(x for x in (f["until"] or "9999", last.isoformat() if last else "9999"))
    words = f["q"].casefold().split()

    def fits(a: dict) -> bool:
        text = "\n".join(tracker.cells(a).values()).casefold()
        follow = a["follow_up"]
        due = {"": True, "due": a["due"], "week": today.isoformat() <= follow <= (today + timedelta(days=7)).isoformat(), "none": not follow}[f["due"]]
        return all(w in text for w in words) and due and since <= a["date"] <= until and (not f["company"] or a["company"] == f["company"]) and \
            (not f["source"] or a["source"] == ("" if f["source"] == NONE else f["source"]))
    return [a for a in rows if fits(a)]


def in_order(rows: list[dict], sort: str, down: bool) -> list[dict]:
    """Rows without a value come last, whichever way it is sorted. Equal ones stay newest first."""
    value = lambda a: tracker.cells(a)[SORTS[sort]].casefold()          # noqa: E731
    if sort == "date":
        return rows if down else rows[::-1]
    if sort == "answers":
        value = lambda a: a["answers"]                                  # noqa: E731
    return sorted((a for a in rows if value(a)), key=value, reverse=down) + [a for a in rows if not value(a)]


def add(app: FastAPI, cfg: dict, history, page, safe_next) -> None:
    app.state.open_file = getattr(os, "startfile", None)

    def synced(h, force: bool = False) -> tuple[dict, str]:
        """(how the Excel file stands, what to say about it). History is right in any case."""
        try:
            s = tracker.sync(h, force)
        except OSError as e:
            return tracker.state(h), f"The Excel file could not be written ({e.strerror or type(e).__name__}). Everything is saved here."
        return s, tracker.OPEN if s["pending"] else ""

    @app.get("/tracker")
    def tracker_page(request: Request, q: str = "", source: str = "", company: str = "", due: str = "", applied: str = "", since: str = "", until: str = "",
                     sort: str = "date", way: str = "", done: str = Query("")):
        f = {"q": q.strip(), "source": source, "company": company, "due": due if due in DUE else "", "applied": applied if applied in APPLIED else "",
             "since": _day(since), "until": _day(until)}
        error = KEY_TYPED if has_key(f) else ""
        f = without_keys(f, "") if error else f
        sort = sort if sort in SORTS else "date"
        down = way == "down" or way != "up" and sort == "date"
        with history() as h:
            s, said = synced(h)
            rows = h.applications()
        if done == "not-opened":
            error = "The file could not be opened. Is Excel installed? You can use Download tracker instead."
        shown = in_order(picked(rows, f, date.today()), sort, down)
        kept = {k: v for k, v in f.items() if v}

        def link(column: str) -> str:
            """The address that sorts by this column, the other way around if it already does."""
            turned = column == sort
            return "/tracker?" + urlencode({**kept, "sort": column, "way": ("up" if down else "down") if turned else "down" if column == "date" else "up"})
        columns = [{"name": name, "link": link(k), "sorted": ("descending" if down else "ascending") if k == sort else ""} for k, name in SORTS.items()]
        order = {k: v for k, v in (("sort", sort), ("way", "down" if down else "up")) if (sort, down) != ("date", True)}
        here = "/tracker" + (f"?{urlencode({**kept, **order})}" if kept or order else "")
        return page(request, "tracker.html", {
            "rows": shown, "all": len(rows), "count": counted(rows), "f": f, "filtered": bool(kept), "columns": columns, "order": order, "error": error, "said": said,
            "notices": s["notices"], "rebuilt": done == "rebuilt" and not said, "DUE": DUE, "APPLIED": APPLIED, "NONE": NONE,
            "sources": sorted({a["source"] for a in rows if a["source"]}, key=str.lower), "companies": sorted({a["company"] for a in rows if a["company"]}, key=str.lower)},
            here=here)

    @app.get("/tracker/applications.xlsx")
    def download_tracker():
        """The file as it is now, also while Excel keeps the saved one from being written."""
        with history() as h:
            _, said = synced(h)
            path = tracker.path_for(h.path)
            data = tracker.book(h.applications()) if said or not path.exists() else path.read_bytes()
        return Response(data, media_type=SHEET, headers={"Content-Disposition": f'attachment; filename="{tracker.NAME}"'})

    @app.post("/tracker/open")
    def open_tracker():
        with history() as h:
            synced(h, force=not tracker.path_for(h.path).exists())
            path = tracker.path_for(h.path).resolve()
        try:
            if app.state.open_file is None or not Path(path).exists():
                raise OSError("There is nothing to open.")
            app.state.open_file(str(path))
        except OSError:
            return RedirectResponse("/tracker?done=not-opened", status_code=303)
        return RedirectResponse("/tracker", status_code=303)

    @app.post("/tracker/rebuild")
    def rebuild_tracker():
        with history() as h:
            synced(h, force=True)
        return RedirectResponse("/tracker?done=rebuilt", status_code=303)

    @app.post("/tracker/notices/close")
    def close_notices():
        with history() as h:
            tracker.dismiss(h)
        return RedirectResponse("/tracker", status_code=303)

    @app.post("/tracker/{aid}")
    def edit_row(request: Request, aid: int, follow_up: str | None = Form(None), notes: str | None = Form(None), was_follow_up: str | None = Form(None),
                 was_notes: str | None = Form(None), next: str = Form("/tracker")):
        """was_: what the page showed, sent without the script. A box that was not touched does not undo an edit from elsewhere."""
        script = "application/json" in request.headers.get("accept", "")
        same = lambda a, b: a is not None and b is not None and a.replace("\r\n", "\n").strip() == b.replace("\r\n", "\n").strip()      # noqa: E731
        with history() as h:
            try:
                before = tracker.state(h)["notices"]
                h.edit_application(aid, None if same(follow_up, was_follow_up) else follow_up, None if same(notes, was_notes) else notes)
            except LookupError as e:
                if script:
                    return JSONResponse({"saved": False, "error": str(e).strip("'\"")}, 404)
                raise
            except ValueError as e:
                if script:
                    return JSONResponse({"saved": False, "error": str(e)}, 400)
                return page(request, "error.html", {"heading": "Not saved", "message": str(e)}, 400, here="/tracker")
            s, said = synced(h)
            if not script:
                return RedirectResponse(safe_next(next), status_code=303)
            new = [n for n in s["notices"] if n not in before]
            return {"saved": True, "due": h.application(aid)["due"], "count": counted(h.applications()), "message": " ".join([*new, said]).strip()}

    @app.post("/tracker/{aid}/details")
    def change_details(request: Request, aid: int, link: str = Form(""), source: str = Form(""), location: str = Form(""), next: str = Form("/tracker")):
        """The link, the source and the place, from the page of a History entry."""
        with history() as h:
            try:
                h.set_where(aid, {"link": link, "source": source, "location": location})
            except ValueError as e:
                return page(request, "error.html", {"heading": "Not saved", "message": str(e)}, 400, here="/tracker")
            synced(h)
        return RedirectResponse(safe_next(next), status_code=303)


def site(link: str) -> str:
    """The website of a link, as it is shown."""
    return (urlsplit(link).hostname or link).removeprefix("www.")
