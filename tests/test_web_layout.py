"""Where things sit on the page, measured in a real browser (Edge or Chrome, hidden).

The logo, the title and the card share one left edge; the header's menu and the card share one
right edge; both sides have the same space, at least 24 px. Made-up sample only. One browser
opens every page at every width in frames and posts the positions back. Skipped without one."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from resume_forge.history import History
from tab import QUIET, Hung, browser, close_browser

from resume_forge.web.app import create_app
from test_wizard_results import small_pdf

ROOT = Path(__file__).resolve().parents[1]
WIDTHS = (360, 390, 520, 640, 911, 1024, 1280, 1536, 1920, 2560)
PAGES = {"history": "/full/", "run": "/full/runs/1", "failed run": "/full/runs/2", "empty history": "/empty/",
         "not found": "/full/runs/99", "new application": "/full/new", "options": "/full/new?again=1", "skills": "/full/new/skills/skills", "add a skill": "/full/new/skills/skills?ask=0",
         "working": "/full/new/working", "stopped": "/full/new/stopped/tailor", "score": "/full/new/done/score",
         "improve": "/full/new/done/improve", "review": "/full/new/done/review", "export": "/full/new/done/export",
         "settings": "/full/settings", "providers": "/full/settings/providers", "resume rules": "/full/settings/resume",
         "word lists": "/full/settings/words", "profile": "/full/settings/profile",
         "maintenance": "/full/settings/maintenance", "log": "/full/settings/maintenance/logs/20260101_120000_call1_job_requirements_gemini_backup_cache_hit.json", "messages": "/full/new/done/messages",
         "master": "/full/master", "upload": "/full/master/upload/check", "compare": "/full/master/compare?a=1&b=2", "editor": "/full/master/edit",
         "save step": "/full/master/edit/check/review", "evidence": "/full/skills", "scoring": "/full/score", "no master to score": "/empty/score", "match": "/full/score/match", "matching": "/full/score/matching", "delete": "/full/runs/1/delete", "no evidence": "/empty/skills", "message": "/full/runs/1/messages/1",
         "failed message": "/full/new/done/messages/2", "writing": "/full/messages/writing",
         "letters": "/full/letters", "no master for letters": "/empty/letters", "letters reading": "/full/letters/reading/busy",
         "letters source": "/full/letters/reading/ready/source", "letters upload": "/full/letters/reading/ready/upload",
         "letters messages": "/full/letters/1/messages", "no match": "/full/letters/2/messages", "chat list": "/full/paste", "chat list empty": "/empty/paste", "chat block": "/full/paste/1", "chat lines": "/full/paste/2", "letters message": "/full/letters/1/messages/3",
         "convert": "/full/convert?run=1", "no master to convert": "/empty/convert", "converted": "/full/letters/3/messages/4",
         "just want file": "/full/paste/files", "no master for files": "/empty/paste/files", "your files": "/full/paste/files/1", "scored files": "/full/paste/files/2", "files not scored": "/full/paste/files/3",
         "ai letter": "/full/new/done/messages?write=cover_letter", "request": "/full/new/done/own-letter", "own text": "/full/new/done/own-letter/text",
         "unverified request": "/full/runs/2/own-letter", "unverified own text": "/full/runs/2/own-letter/text"}
WIDE = 1360             # Review and Your files: the PDF and the rest side by side
DRIVER = """<!doctype html><body><script>
const jobs = %s, out = [];
const at = (d, q, side) => { const e = d.querySelector(q); return e ? e.getBoundingClientRect()[side] : null; };
const measure = ([name, url, width]) => new Promise(done => {
  const f = document.createElement("iframe");
  f.style = `width:${width}px;height:900px;border:0`;
  f.onload = async () => {
    const d = f.contentDocument;
    await d.fonts.ready;
    const cards = [...d.querySelectorAll("main .runs, main .beside-list, main .scores, main .sheet, main .pdf")].map(e => e.getBoundingClientRect()).filter(r => r.width);
    out.push({name, width, inner: d.documentElement.clientWidth, scroll: d.documentElement.scrollWidth,
      logo: at(d, ".brand", "left"), title: at(d, "h1", "left"), theme: at(d, ".more", "right"), here: at(d, ".top nav [aria-current]", "right"),
      pdf: at(d, ".pdf", "left"), changes: at(d, ".beside > section:first-child", "left"),
      rows: [...d.querySelectorAll(".runs tbody tr")].map(e => Math.round(e.getBoundingClientRect().height)),
      steps: !!d.querySelector(".steps")?.offsetWidth,
      cardLeft: Math.min(...cards.map(c => c.left)), cardRight: Math.max(...cards.map(c => c.right))});
    d.querySelectorAll("details").forEach(x => { x.open = true; });      // reports, the tag editor
    out[out.length - 1].scrollOpen = d.documentElement.scrollWidth;
    const bar = d.querySelector(".total"), box = d.querySelector(".content :is(input:not([type=hidden]), summary, a)");
    if (bar) {                            // at the end of the page, everything above the bar can be seen
      d.documentElement.style.scrollBehavior = "auto";
      f.contentWindow.scrollTo(0, 1e6);
      const before = [...d.querySelectorAll(".content *")].filter(e => (bar.compareDocumentPosition(e) & 2) && !e.contains(bar) && !e.closest(".unseen") && e.offsetHeight);
      out[out.length - 1].bar = {height: bar.offsetHeight, room: bar.getBoundingClientRect().top - Math.max(...before.map(e => e.getBoundingClientRect().bottom)),
        kept: parseFloat(f.contentWindow.getComputedStyle(box).scrollMarginBottom)};
    }
    f.remove();
    done();
  };
  f.src = url;
  document.body.append(f);
});
(async () => {          // a few at a time: all of them at once is too much beside other tests
  while (jobs.length) await Promise.all(jobs.splice(0, 12).map(measure));
})().then(async () => {
  const f = document.createElement("iframe"), wait = ms => new Promise(r => setTimeout(r, ms));
  f.style = "width:900px;height:900px;border:0";
  const loaded = new Promise(r => f.onload = r);
  f.src = "/empty/settings"; document.body.prepend(f); await loaded;
  const w = f.contentWindow, d = f.contentDocument, use = {copied: []};
  const color = () => w.getComputedStyle(d.body).backgroundColor;
  const press = async t => { d.querySelector(`.themes [value=${t}]`).click(); const seen = [];
    for (let i = 0; i < 12; i++) { await wait(40); seen.push(color()); } return seen; };
  const code = w.getComputedStyle(d.querySelector(".command code"));
  use.pageScrollbar = w.getComputedStyle(d.documentElement).scrollbarColor;
  use.ligatures = code.fontVariantLigatures; use.scrollbar = code.scrollbarColor;
  await press("light"); use.light = color();
  use.toDark = await press("dark");
  use.theme = d.documentElement.dataset.theme;
  use.pressed = [...d.querySelectorAll(".themes [aria-pressed=true]")].map(b => b.value);
  use.samePage = f.contentDocument === d;
  w.navigator.clipboard.writeText = async t => { use.copied.push(t); };
  d.querySelector(".copy").closest("details").open = true; await wait(300);
  const b = d.querySelector(".copy"), size = b.getBoundingClientRect().width;
  use.word = b.innerText.trim(); b.click(); await wait(100);
  use.after = b.innerText.trim(); use.said = b.closest(".command").querySelector("[role=status]").textContent;
  use.sameSize = Math.abs(size - b.getBoundingClientRect().width) < 0.5;
  await wait(2200); use.later = b.innerText.trim();
  use.stored = (await (await fetch("/empty/")).text()).includes('data-theme="dark"');
  return use;
}).catch(e => ({error: String(e)})).then(use => fetch("/result", {method: "POST", body: JSON.stringify({out, use})}));
</script></body>"""


def add_jobs(wizard, run):
    """One application at each step, from the recorded made-up run. No work is started."""
    from types import SimpleNamespace

    from resume_forge.skillreview import Gap, SkillReview, SkillRow
    from resume_forge.web.wizard import Job, Stage
    r = run["review"]
    rows = [SkillRow(**x) for x in r["rows"]]
    review = SkillReview(rows, [Gap("Kubernetes", "required", "sk1", rows[0].label), Gap("a_long_term_without_spaces_" * 4, "preferred", "sk1", rows[0].label, True)], r["line_cap"], {x.sid: x.label for x in rows})
    for name in ("skills", "working", "stopped"):
        job = Job({}, {}, "", {"jd": "", "company": run["company"], "role": run["role"]})
        job.id = name
        job.stages = [Stage("Read the posting and match your skills", None, "working")]
        job.messages = ["A long message about a provider that did not answer in time. " * 4] * 9
        if name == "working":
            job.state = "working"
        else:
            job.run = SimpleNamespace(review=review, job=SimpleNamespace(requirements={}))
        if name == "stopped":
            job.part, job.state, job.error = "tailoring", "failed", "Microsoft Word did not start. " * 6
        wizard._jobs[name] = job
    from resume_forge.improve import Change, LoopResult, Rejected, Round
    job = Job({}, {}, "", {"jd": "", "company": run["company"], "role": run["role"]})
    line = "Reviewed Windows event logs and firewall logs, and the findings were documented in incident tickets. " * 2
    loop = LoopResult(run["plan"], True, 85, 72, 88, 60, 60, stop_reason="reached the target 85", rounds=[
        Round(1, 72, 88, [Change("exp1_b2", "Security Analyst bullet 2", line, line.replace("were", "was"), ["passive"], 16, "AI")],
              [Rejected("exp1_b3", "Security Analyst bullet 3", line, "truth check failed: 900 is not in your master")])])
    job.id, job.part, job.scores = "done", "improving", run["scores"]
    job.gaps = {"Improve will try": [line], "Needs a fact from you": [line] * 3, "Needs a skill you do not have": [],
                "Not worth fixing": [line]}
    job.run = SimpleNamespace(review=review, job=SimpleNamespace(requirements={}), loop=loop, recorded=1, other_notes=[])
    wizard._jobs["done"] = job
    from resume_forge.messages import Inputs
    from resume_forge.web.wizard import MessageJob
    m = MessageJob(SimpleNamespace(run={"id": 1}, inputs=Inputs("cover_letter")), "/runs/1", "")
    m.id, m.state, m.stages = "writing", "working", [Stage("Write the text and check it", None, "working"),
                                                     Stage("Save it with the run", None)]
    wizard._jobs["writing"] = m
    from resume_forge.scoring.match import Flag, MatchResult, Part, TermResult
    from resume_forge.web.wizard import ScoreJob
    for name in ("match", "matching"):
        x = ScoreJob({}, {}, "")
        x.id, x.stages = name, [Stage("Read the posting", None, "working")]
        x.posting = SimpleNamespace(requirements={"role_title": "A Very Long Role Title " * 4, "company": "Example Corp"})
        x.state = "working" if name == "matching" else "ready"
        x.result = MatchResult(72.5, "Good match", [Part("required", "Required skills", 30, 50, line)],
                               [TermResult("a_long_term_without_spaces_" * 4, "required", 0, ""), TermResult("Splunk", "preferred", 0.3, "job", line, True)],
                               [Flag("Work authorization", "check", line)], years_detail=[line])
        wizard._jobs[name] = x


def add_letters(wizard, db, master, line):
    """Entries of the Letters tab, with a strong match and without one, and a posting being read."""
    from types import SimpleNamespace

    from resume_forge.messages import Inputs, Maker, Sentence
    from resume_forge.uploads import Upload
    from resume_forge.web.wizard import LetterJob, Stage
    plan = {**{k: master[k] for k in ("header", "header_links", "experience", "certifications", "education")},
            "projects": [{**p, "selected": True} for p in master["projects"]]}
    h = History(db)
    for posting, skills, source in (("Made-up posting. " * 5, ["Splunk", "Security+"], "master"), ("Another made-up posting.", ["Kubernetes"], "upload")):
        owner = h.save_letter(master=master, jd_raw=posting, source=source, plan=plan, company="A Company With A Very Long Name " * 3,
                              role="SOC Analyst", requirements={"required_skills": skills}, file_name="a_very_long_file_name_" * 5 + ".docx")
        if owner == "L1":
            maker = Maker(h.letter(owner), h.master(h.letter(owner)["master_id"])["content"], Inputs("cold_email", to_name="Dana Whitlock"), {})
            h.save_message(owner, maker.inputs, maker.draft([Sentence(line, []), Sentence("Could we have a quick chat?", [])]))
    from resume_forge import external, pasted_letter
    pasted = {"body": f"Dear Hiring Manager,\n\n{line * 4}\n\nSincerely,\n{master['header'][0]}", "company": "A Company With A Very Long Name " * 3, "role": "SOC Analyst", "to_name": "Dana Whitlock"}
    letter = pasted_letter.prepare(pasted, master["header"], master, {})
    letter.pasted.update(pages=2, cut=40, adjustments=pasted_letter.adjustments(pasted_letter.LOOKS[-1]))
    pdf = Path(db).parent / "Jordan_Avery_Resume_Example.pdf"
    h.save_pasted(None, pasted_letter.inputs(pasted), letter, {"docx": pdf, "pdf": pdf}, master=master, plan={"header": master["header"]})
    for term, posting in (("Kubernetes", "one"), ("Kubernetes", "two"), ("a_long_term_without_spaces_" * 4, "one")):
        h.learn(term, posting)
    long = "A_Very_Long_Skill_Name_" * 6
    h.save_made(master=master, form={k: pasted[k] for k in ("company", "role", "to_name")} | {"resume": f"SKILLS\nTools: {long}", "letter": pasted["body"]},
                data={"resume": {"missing": [long, "Kubernetes"], "notes": [f"Banned words: {long}"], "ignored": [long], "pages": 3, "cut": 7,
                                 "adjustments": ["Margins left and right: 0.6 to 0.5 inch"]}, "letter": letter.to_dict()},
                files=dict.fromkeys(("resume_docx", "resume_pdf", "letter_docx", "letter_pdf"), pdf))
    h.save_check(1, [{"where": "A Company With A Very Long Name " * 2, "number": n, "text": line, "source": line, "problems": [long], "status": s, "order": n}
                     for n, s in enumerate(("look", "none", "pass"))])
    form = {k: pasted[k] for k in ("company", "role", "to_name")} | {"resume": f"SKILLS\nTools: {long}", "letter": pasted["body"], "posting": line}
    check = pasted_letter.letter_check([line], "", "", {})
    built = {"resume": {"missing": [], "notes": [], "ignored": [], "pages": 2, "cut": 0, "adjustments": []}, "look": 12, "added": [long, "Kubernetes"], "reading": {}}
    scores = {**h.run(1)["scores"], "truth_gate": {"passed": False, "look": 12}}
    pair = dict.fromkeys(("resume_docx", "resume_pdf"), pdf)
    h.save_made(master=master, form=form, data={**built, "letter": letter.to_dict(), "letter_check": check, "score": scores, "not_scored": "", "again": line, "older": True}, files=pair)
    h.save_made(master=master, form=form, data={**built, "score": None, "not_scored": f"the posting could not be read. {long} {line}"}, files=pair)
    for n, why in enumerate((line, "")):
        maker = external.letter_maker(h.letter("L1"), h.master(h.letter("L1")["master_id"])["content"], {"why_company": why, "why_role": "", "anything": ""}, {})
        code, text = external.block(maker)
        h.save_chat(code=code, master=master, data={"boxes": vars(maker.inputs) and {k: getattr(maker.inputs, k) for k in ("why_company", "why_role", "anything")}},
                    block=text, company="A Company With A Very Long Name " * 3, role="SOC Analyst", letter="L1")
    h.answer_chat(2, {"made_for": code, "cover_letter": [{"paragraph": 1, "text": line * 3, "sources": ["exp1_b2", "a_very_long_id_" * 8]}, {"paragraph": 2, "text": "Could we talk?", "sources": []}]})
    h.close()
    for name in ("busy", "ready"):
        job = LetterJob({}, master, {"jd": "Made-up posting. " * 5, "company": "", "role": "A Very Long Role Title " * 4})
        job.id, job.stages = name, [Stage("Read the posting", None, "working")]
        if name == "busy":
            job.state = "working"
        else:
            job.posting = SimpleNamespace(requirements={"company": "Example Corp"}, provider_log=[], text="")
            job.upload = Upload("a_very_long_file_name_" * 5 + ".docx", plan, [line] * 3, [line], [line * 2, "x" * 90])
        wizard._jobs[name] = job


class Site:
    """The app twice (with runs, and empty), allowing frames from this site only for the test."""

    def __init__(self, full, empty):
        self.apps, self.result, self.done = {"/full": full, "/empty": empty}, None, threading.Event()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        path = scope["path"]
        if path == "/result":
            body, more = b"", True
            while more:
                m = await receive()
                body, more = body + m.get("body", b""), m.get("more_body", False)
            self.result = json.loads(body)
            self.done.set()
            return await self.reply(send, b"ok")
        if path == "/driver":
            jobs = [[n, u, w] for n, u in PAGES.items() for w in WIDTHS]
            return await self.reply(send, (DRIVER % json.dumps(jobs)).encode())
        prefix = next((p for p in self.apps if path.startswith(p + "/")), None)

        async def without_frame_rule(m):
            if m["type"] == "http.response.start":
                m = {**m, "headers": [(k, v.replace(b"frame-ancestors 'none'", b"frame-ancestors 'self'"))
                                      for k, v in m["headers"]]}
            await send(m)
        inner = path[len(prefix):] if prefix else path
        await self.apps[prefix or "/full"]({**scope, "path": inner, "raw_path": inner.encode()}, receive,
                                           without_frame_rule)

    async def reply(self, send, body):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/html")]})
        await send({"type": "http.response.body", "body": body})


def make_site(tmp):
    """Every page with long and odd made-up content, at the addresses in PAGES."""
    runs = json.loads((ROOT / "tests" / "golden" / "tailor_runs.json").read_text(encoding="utf-8"))
    h = History(tmp / "full.db")
    pdf = tmp / "Jordan_Avery_Resume_Example.pdf"
    pdf.write_bytes(small_pdf())
    for case in ("loop_runs", "gate_fails"):
        r = runs[case]["run"]
        h.record_run(master={"header": ["Jordan Avery"]}, jd_raw="Made-up posting. " * 5, company=r["company"],
                     role=r["role"], plan=r["plan"], scores=r["scores"], report=r["report"], diff=r["diff"],
                     status=r["status"], files={"pdf": pdf}, parent=1 if case == "gate_fails" else None)
    from resume_forge.messages import Draft, Inputs, Sentence, Source
    line = "I reviewed Windows event logs and firewall logs, and documented the findings in incident tickets."
    source = {"exp1_b2": Source("Security Analyst", line * 2, "job")}
    h.save_message(1, Inputs("cover_letter"), Draft("cover_letter", "Dear Hiring Manager,", "Sincerely,\nJordan Avery", "", [
        Sentence(line, ["exp1_b2"], n, notes=["words not in its sources: documented"]) for n in range(1, 5)], source,
        style_notes=["the sentences are all about the same length"]), files={"docx": pdf, "pdf": pdf})
    h.save_message(1, Inputs("cold_email", to_name="A Very Long Recipient Name That Has To Wrap Somewhere"), Draft(
        "cold_email", "Hi Dana,", "Best regards,\nJordan Avery", "SOC Analyst at Example Corp",
        [Sentence(line * 3, ["exp1_b2"], problems=["numbers or dates not in its sources: 900"])], source,
        retry={"text": line * 3, "problems": ["numbers or dates not in its sources: 900"], "provider": "example", "model": "a-model", "note": ""}))
    h.mark_sent(1, 2, "2026-12-26")
    h.close()
    llm = {"base_url": "https://api.example.com/v1", "model": "example/a-long-model-name-for-the-settings-page:free",
           "api_key_env": "RF_KEY_THAT_IS_NOT_SET"}
    for n in ("config", "profile"):         # the committed examples, never this computer's own files
        (tmp / f"{n}.yaml").write_bytes((ROOT / f"{n}.example.yaml").read_bytes())
    from resume_forge import maintenance
    backups, logs, answers = tmp / "OneDrive" / "backups", tmp / "logs", tmp / "cache" / "tailoring"
    logs.mkdir()
    answers.mkdir(parents=True)
    (answers / "a.json").write_text("{}", encoding="utf-8")
    (logs / "20260101_120000_call1_job_requirements_gemini_backup_cache_hit.json").write_text('{"text": "' + "x" * 500 + '"}', encoding="utf-8")
    maintenance.back_up(tmp / "full.db", backups)
    (backups / "history_backup_20260101_120000.db").write_text("broken", encoding="utf-8")
    (backups / "history_20260101_120000_version1.db").write_bytes((tmp / "full.db").read_bytes())
    folders = {"backup_dir": str(backups), "logs_dir": str(logs), "cache_dir": str(tmp / "cache")}
    site = Site(*(create_app({**folders, "history_file": str(tmp / f"{n}.db"), "providers": {"example": llm}, "master_json": str(tmp / f"{n}.json"), "master_file": str(tmp / "none.docx"),
                              "profile_file": str(tmp / "profile.yaml")}, config=str(tmp / "config.yaml")) for n in ("full", "empty")))
    from resume_forge import master as masters
    from resume_forge.convert import read_master
    first = read_master(ROOT / "examples" / "sample_resume.docx")
    second = json.loads(json.dumps(first))
    second["experience"][0].update(title="A Very Long Job Title " * 5, company="Another Company Name")
    second["experience"][0]["bullets"][0]["text"] = "Short."
    second["header"].append("https://example.com/" + "a-long-link" * 12)
    second["edited_by_hand"], second["source_file"] = True, "a_very_long_file_name_" * 6 + ".pdf"
    for x in (first, second):
        masters.save(tmp / "full.db", tmp / "full.json", tmp / "none.docx", x, note="uploaded")
    numbers = {m: n for m, n in zip("ab", [str(v["id"]) for v in masters.History(tmp / "full.db").masters()][-2:])}
    PAGES["compare"] = "/full/master/compare?a={a}&b={b}".format(**numbers)
    site.apps["/full"].state.uploads["check"] = {"new": {**first, "source_file": second["source_file"]}, "seen": ""}
    from resume_forge import editing
    form = editing.open_form(second)
    form["experience"][0]["bullets"][1]["text"] = "Short again."
    site.apps["/full"].state.drafts["check"] = {"form": form, "seen": "", "note": ""}
    add_jobs(site.apps["/full"].state.wizard, runs["loop_runs"]["run"])
    add_letters(site.apps["/full"].state.wizard, tmp / "full.db", first, line)
    return site


@pytest.fixture(scope="module")
def seen(tmp_path_factory):
    exe = browser()
    if os.environ.get("CI") or sys.platform != "win32" or exe is None:
        pytest.skip("needs Edge or Chrome on this computer")
    import uvicorn
    tmp = tmp_path_factory.mktemp("layout")
    site = make_site(tmp)
    server = uvicorn.Server(uvicorn.Config(site, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", *QUIET,
                             "--force-prefers-no-reduced-motion",
                             f"--user-data-dir={tmp / 'profile'}", "--remote-debugging-port=0",
                             f"http://127.0.0.1:{port}/driver"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not site.done.wait(120):
            raise Hung("the browser did not report any positions within two minutes")
    finally:
        close_browser(tmp / "profile")
        server.should_exit = True
    return site.result


@pytest.fixture(scope="module")
def positions(seen):
    return seen["out"]


def test_theme_changes_smoothly_without_a_reload_and_is_kept(seen):
    use = seen["use"]
    assert "error" not in use, use
    assert use["theme"] == "dark" and use["pressed"] == ["dark"] and use["samePage"] and use["stored"]
    assert use["light"] == "rgb(245, 246, 245)" and use["toDark"][-1] == "rgb(14, 17, 16)"
    assert [c for c in use["toDark"] if c not in (use["light"], use["toDark"][-1])], use["toDark"]    # in between


def test_copy_button_copies_the_command_and_says_so(seen):
    use = seen["use"]
    assert use["copied"] == ['setx RF_KEY_THAT_IS_NOT_SET "paste-your-key-here"']
    assert (use["word"], use["after"], use["later"], use["said"]) == ("Copy", "Copied", "Copy", "Copied")
    assert use["sameSize"]


def test_the_command_is_shown_as_typed(seen):
    """JetBrains Mono joins "--" into one long dash unless told not to."""
    assert seen["use"]["ligatures"] == "none"
    assert seen["use"]["scrollbar"].endswith("rgba(0, 0, 0, 0)")        # no white track under it


def test_the_page_is_at_most_1280_wide(positions):
    wide = {name: max(p["cardRight"] - p["cardLeft"] for p in positions if p["name"] == name and p["cardLeft"] is not None)
            for name in PAGES if name != "not found"}
    assert max(wide.pop(x) for x in ("review", "your files", "scored files", "files not scored", "converted")) <= WIDE and max(wide.values()) <= 1280


def test_review_puts_the_pdf_beside_the_changes_only_when_there_is_room(positions):
    side = {p["width"]: p["pdf"] is not None and p["pdf"] > p["changes"] for p in positions if p["name"] == "review"}        # the changes left, the pages right
    assert side == {w: w >= 1024 for w in WIDTHS}


def test_history_rows_have_one_height(positions):
    rows = {p["width"]: p["rows"] for p in positions if p["name"] == "history" and p["width"] >= 1024}
    assert rows and all(len(r) > 5 and max(r) - min(r) <= 1 for r in rows.values()), rows


def test_the_steps_are_a_line_of_text_when_narrow(positions):
    seen = {p["width"]: p["steps"] for p in positions if p["name"] == "review"}
    assert seen == {w: w >= 911 for w in WIDTHS}


def test_both_sides_line_up_at_every_width(positions):
    assert len(positions) == len(PAGES) * len(WIDTHS)
    bad = []
    for p in positions:
        left, right = p["logo"], p["inner"] - p["theme"]
        edges = {"title": p["title"], "right side": right}
        if p["cardLeft"] is not None:
            edges |= {"card left": p["cardLeft"], "card right": p["inner"] - p["cardRight"]}
        off = {k: round(v, 1) for k, v in edges.items() if abs(v - left) > 1}
        if off or left < 24:
            bad.append(f"{p['name']} at {p['width']}: logo {left:.1f}, {off}")
    assert not bad, "\n" + "\n".join(bad)


def test_the_bar_at_the_bottom_hides_nothing(positions):
    bars = [p for p in positions if p.get("bar")]
    assert {p["name"] for p in bars} == {"editor", "skills", "add a skill", "upload", "chat lines"}
    assert not [(p["name"], p["width"], p["bar"]) for p in bars if p["bar"]["room"] < 0 or p["bar"]["kept"] < p["bar"]["height"]]


def test_the_marked_menu_item_stays_inside_the_page_edge(positions):
    narrow = [p for p in positions if p["here"] is not None and p["width"] < 640]
    assert narrow and all(p["here"] <= p["theme"] + 1 for p in narrow), narrow


def test_the_page_scrollbar_has_the_page_color(seen):
    assert seen["use"]["pageScrollbar"].endswith(("rgb(245, 246, 245)", "rgb(14, 17, 16)"))


def test_nothing_is_wider_than_the_window(positions):
    assert not [(p["name"], p["width"]) for p in positions if max(p["scroll"], p["scrollOpen"]) > p["inner"]]
