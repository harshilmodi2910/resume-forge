"""The Answers page (your Answer bank) and the "Application questions" of each History entry. No AI.

This is the only module that reads answers.yaml: to show it to you, and to compare your saved answers with it."""
from __future__ import annotations

import re

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse

from .. import answers, tracker
from .. import master as masters

MAX_BANK = 5000


def owner_of(key: str) -> int | str:
    """R3, L3 or M3 in an address, as History names the entry."""
    if not re.fullmatch(r"[RLM][0-9]{1,9}", key):
        raise LookupError("There is no such entry in History.")
    return int(key[1:]) if key[0] == "R" else key


def key_of(owner: int | str) -> str:
    return f"R{owner}" if isinstance(owner, int) else owner


def address(owner: int | str) -> str:
    return f"/runs/{owner}" if isinstance(owner, int) else f"/letters/{owner[1:]}/messages" if owner[0] == "L" else f"/paste/files/{owner[1:]}"


async def typed(request: Request) -> list[tuple[str, str]]:
    form = await request.form(max_fields=20_000)
    return [(k, v) for k, v in form.multi_items() if isinstance(v, str)]


def one_question(question: str = Form(""), unit: str = Form(""), most: str = Form(""), answer: str = Form(""), private: str = Form("")) -> dict:
    return {"question": question, "unit": unit, "most": most, "answer": answers.lines(answer), "private": bool(private)}


def add(app: FastAPI, history, page, master_paths, db_path, env, bank_file, profile_facts) -> None:
    """bank_file: where answers.yaml is. profile_facts: what your profile says about moving, as lines to show."""

    # ------------------------------------------------------------ the bank
    def bank_page(request: Request, bank: dict | None = None, error: str = "", status_code: int = 200, saved: str = ""):
        problem = ""
        try:
            stored = answers.load(bank_file())
        except answers.BankProblem as e:
            stored, problem = None, str(e)
        master = masters.current(master_paths()[1])[0] or {}
        beside = {"Experience": [f"{e.get('title') or ''}: {e.get('dates') or 'no dates'}" for e in master.get("experience") or []],
                  "Relocation and work setup": profile_facts(),
                  "Links": [x["url"].removeprefix("mailto:") for x in master.get("header_links") or [] if x.get("url") and not x["url"].startswith("mailto:")]}
        tidy = lambda rows: [" | ".join(x.strip() for x in str(r).split("\t") if x.strip()) for r in rows or []]            # noqa: E731
        return page(request, "answers.html", {
            "bank": bank or stored, "problem": problem, "groups": answers.GROUPS, "private": answers.PRIVATE, "beside": beside, "error": error, "saved": saved,
            "seen": answers.version(bank_file()), "longest": MAX_BANK, "has_master": bool(master), "education": tidy(master.get("education")),
            "certifications": tidy(master.get("certifications"))}, status_code, here="/answers")

    @app.get("/answers")
    def show_answers(request: Request, saved: str = ""):
        return bank_page(request, saved="Saved." if saved else "")

    @app.post("/answers")
    def save_answers(request: Request, sent: list = Depends(typed)):
        one = dict(sent)
        many = lambda name: [v for k, v in sent if k == name]           # noqa: E731
        tidy = lambda text: answers.lines(text).strip()                 # noqa: E731
        bank = {"fields": {i: {"answer": tidy(one.get(i, "")), "note": tidy(one.get(f"{i}.note", ""))} for i in answers.LABELS}, "extra": []}
        rows = list(zip(many("extra_label"), many("extra_answer"), many("extra_note") or [""] * len(many("extra_label"))))
        for n, (label, answer, note) in enumerate(rows):
            if str(n) not in many("extra_remove") and any(x.strip() for x in (label, answer, note)):
                bank["extra"].append({"label": " ".join(label.split()), "answer": tidy(answer), "note": tidy(note), "private": str(n) in many("extra_private")})
        error = "Give your own answer a label." if any(not x["label"] for x in bank["extra"]) else \
            f"An answer or a note can have at most {MAX_BANK:,} characters." if any(len(x) > MAX_BANK for r in (*bank["fields"].values(), *bank["extra"]) for x in r.values() if isinstance(x, str)) else ""
        if error:
            return bank_page(request, bank, error, 400)
        try:
            answers.save(bank_file(), bank, one.get("seen", ""))
        except answers.Changed as e:
            return bank_page(request, bank, f"{e} Save again to replace that file with what is below.", 409)
        except (ValueError, OSError) as e:
            return bank_page(request, bank, str(e) if isinstance(e, ValueError) else "The file could not be written. Is it open in another program? Nothing was changed.", 400)
        return RedirectResponse("/answers?saved=yes", status_code=303)

    # ------------------------------------------------------------ the questions of an entry
    def entry(h, owner: int | str) -> tuple[dict, list[str], str, str]:
        """(the master version it used, the skills added without proof, the company, the role)."""
        if isinstance(owner, str) and owner[0] == "M":
            m = h.made(int(owner[1:]))
            added = m["data"]["added"] if "added" in m["data"] else (m["data"].get("resume") or {}).get("missing") or []
            return h.master(m["master_id"])["content"], added, m["company"] or "", m["role"] or ""
        r = h.owner(owner)
        from_run = r if isinstance(owner, int) else h.run(r["run_id"]) if r.get("run_id") else {}
        return h.master(r["master_id"])["content"], from_run.get("added") or [], r["company"] or "", r["role"] or ""

    def asked(owner: int | str) -> dict:
        """What the section shows."""
        try:
            bank = answers.load(bank_file())
        except answers.BankProblem:
            bank = None
        with history() as h:
            rows = h.questions(owner)
            master, added, company, role = entry(h, owner) if rows else ({}, [], "", "")
        for r in rows:
            r["count"] = answers.counted(r["answer"], r["unit"], r["most"])
            r["cut"] = answers.cut_said(r["count"], r["unit"])
            r["checks"] = [x for x in answers.check(r, master, bank, added, company, role) if x["kind"] != "limit"]
            r["yourself"] = answers.is_private(r)
        return {"key": key_of(owner), "rows": rows, "units": answers.UNITS, "bank_problem": bank is None}

    counter = lambda q: {**(c := answers.counted(q.get("answer") or "", q.get("unit") or "", int(q["most"]) if str(q.get("most") or "").isdigit() else 0)),          # noqa: E731
                         "cut_said": answers.cut_said(c, q.get("unit") or "")}
    env.globals.update(asked=asked, counter=counter, limit_units=answers.UNITS, longest_answer=answers.MAX_ANSWER, longest_question=answers.MAX_QUESTION)

    def back(owner: int | str) -> RedirectResponse:
        tracker.update(db_path())
        return RedirectResponse(address(owner) + "#questions", status_code=303)

    @app.post("/questions/{key}")
    def save_question(request: Request, key: str, row: dict = Depends(one_question), qid: str = Form("", alias="id")):
        owner = owner_of(key)
        with history() as h:
            h.questions(owner)                          # LookupError when the entry is gone
            try:
                h.save_question(owner, row, int(qid) if re.fullmatch(r"[0-9]{1,9}", qid) else None)
            except ValueError as e:
                return page(request, "question_edit.html", {"key": key, "q": row, "id": qid, "error": str(e), "back": address(owner) + "#questions"}, 400, here=address(owner))
        return back(owner)

    @app.post("/questions/{key}/{qid}/delete")
    def delete_question(request: Request, key: str, qid: int, sure: str = Form("")):
        owner = owner_of(key)
        if sure != "yes":
            return page(request, "error.html", {"heading": "Not deleted", "message": "Confirm it on the entry's page."}, 400, here=address(owner))
        with history() as h:
            h.delete_question(owner, qid)
        return back(owner)

    # ------------------------------------------------------------ Paste from AI chat
    def paste_page(request: Request, owner, *, rows=(), text: str = "", error: str = "", status_code: int = 200):
        return page(request, "question_paste.html", {"key": key_of(owner), "rows": rows, "text": text, "error": error, "longest": answers.MAX_PASTED,
                                                     "back": address(owner) + "#questions"}, status_code, here=address(owner))

    @app.post("/questions/{key}/paste")
    def read_list(request: Request, key: str, text: str = Form("")):
        """Shows what was found. Nothing is saved yet."""
        owner = owner_of(key)
        with history() as h:
            saved = h.questions(owner)
        try:
            found = answers.match(answers.split(text), saved)
        except answers.SplitProblem as e:
            return paste_page(request, owner, text=answers.lines(text), error=str(e), status_code=400)
        return paste_page(request, owner, rows=[{**x, "use": bool(x["answer"].strip()), "id": x["to"]["id"] if x["to"] else "", "old": bool(x["to"] and x["to"]["answer"].strip())} for x in found])

    @app.post("/questions/{key}/paste/save")
    def save_list(request: Request, key: str, sent: list = Depends(typed)):
        owner, one = owner_of(key), dict(sent)
        rows = []
        for n in range(answers.MAX_ROWS):
            if f"question.{n}" in one:
                get = lambda name: one.get(f"{name}.{n}", "")           # noqa: B023, E731
                rows.append({"number": n + 1, "use": bool(get("use")), "id": get("id"), "old": bool(get("old")), "question": get("question"), "unit": get("unit"), "most": get("most"),
                             "answer": answers.lines(get("answer")), "private": bool(get("private")), "note": "", "to": bool(get("id"))})
        used = [r for r in rows if r["use"]]
        with history() as h:
            try:
                for r in used:
                    try:
                        answers.clean(r)
                    except ValueError as e:
                        raise ValueError(f"Answer {r['number']}: {e}") from None
                h.save_questions(owner, [(r, int(r["id"]) if re.fullmatch(r"[0-9]{1,9}", r["id"]) else None) for r in used])
            except ValueError as e:
                return paste_page(request, owner, rows=rows, error=str(e), status_code=400)
        return back(owner)


# ------------------------------------------------------------------ typed beside a copy for an AI chat, before there is an entry

def typed_questions(q_question: list[str] = Form([]), q_unit: list[str] = Form([]), q_most: list[str] = Form([]), q_private: list[str] = Form([])) -> list[dict]:
    """The rows of the Skills page as they were typed, without the empty ones."""
    at = lambda rows, n: rows[n] if n < len(rows) else ""               # noqa: E731
    return [{"question": answers.lines(q).strip(), "unit": at(q_unit, n), "most": at(q_most, n).strip(), "private": str(n) in q_private}
            for n, q in enumerate(q_question[:answers.MAX_ROWS]) if q.strip()]


def ready(rows: list[dict]) -> list[dict]:
    """The same, checked. ValueError names the question that is wrong."""
    out = []
    for n, r in enumerate(rows, 1):
        try:
            out.append(answers.clean({**r, "answer": ""}))
        except ValueError as e:
            raise ValueError(f"Application question {n}: {e}") from None
    return out


