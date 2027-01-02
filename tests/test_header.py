"""The contact header: "Open to Relocation" is on every resume and cover letter and in no AI request, and no file has pictures."""
import json
import zipfile

import pytest
from docx import Document

from resume_forge.build import Settings, build_docx, build_letter
from resume_forge.messages import Inputs, Maker, Sentence
from test_messages import ASK, MASTER, NESSUS, FakeAI, cfg, made_run  # noqa: F401 (fixture)
from test_pasted_letter import BODY, word  # noqa: F401 (fixture)
from test_private_details import look_for
from test_regressions import CFG, FakeClient, default_extraction, keep_all_answer, make_master, tailor

OPEN = "Larkspur Hollow, OR (Open to Relocation)"
HEADER = ["Alex Rivera", f"{OPEN} | (555) 010-0199 | alex.rivera@example.com", "github.com/alex-rivera | linkedin.com/in/alex-rivera"]


def lines(path) -> list[str]:
    return ["".join(t.text or "" for t in p._p.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")) for p in Document(str(path)).paragraphs]


def no_pictures(path) -> bool:
    with zipfile.ZipFile(path) as z:
        inside = z.read("word/document.xml").decode()
        return not [n for n in z.namelist() if "/media/" in n] and not any(x in inside for x in ("<w:drawing", "<w:pict", "<v:shape", "<w:object"))


@pytest.fixture
def files(cfg, tmp_path, word):  # noqa: F811
    """One of each kind of file: a tailored resume, a pasted one, an AI letter and a pasted letter."""
    from resume_forge import pasted_letter, pasted_resume
    from test_pasted_letter import form
    from test_pasted_resume import RESUME
    cfg["output_dir"] = str(tmp_path / "out")
    plan = next(x for x in tailor(keep_all_answer({**make_master(), "header": HEADER}), tmp_path, {**make_master(), "header": HEADER})
                if isinstance(x, dict) and "header" in x)
    mine = {**MASTER, "header": HEADER}
    run = made_run()
    run["plan"] = {**run["plan"], "header": HEADER}
    draft = Maker(run, mine, Inputs("cover_letter"), cfg).draft([Sentence(NESSUS, ["exp1_b2"]), Sentence(ASK, [], 2)])
    pasted = pasted_letter.prepare(form(f"Dear X,\n\n{BODY}\n\nSincerely,\nAlex Rivera"), HEADER, mine, cfg)
    return {"resume": build_docx(plan, Settings(), tmp_path / "r.docx", "Alex Rivera"),
            "pasted resume": pasted_resume.make_files(pasted_resume.make_plan(pasted_resume.read(RESUME), mine), cfg, "X").files["docx"],
            "letter": build_letter(run["plan"], draft, tmp_path / "l.docx", "Alex Rivera"),
            "pasted letter": pasted_letter.make_files(pasted, {"header": HEADER}, cfg)["docx"]}


def test_every_kind_of_file_has_the_whole_header_in_words_and_pipes(files):
    for name, path in files.items():
        assert lines(path)[:3] == HEADER, name


def test_no_file_has_a_picture(files):
    for name, path in files.items():
        assert no_pictures(path), name


def test_no_ai_request_of_a_run_has_it(tmp_path):
    master = {**make_master(), "header": HEADER}
    client = FakeClient(keep_all_answer(master), extraction=default_extraction())
    tailor(keep_all_answer(master), tmp_path, master, client=client)
    sent = json.dumps([r["messages"] for r in client.requests])
    assert client.requests and "Relocation" not in sent and "Larkspur" not in sent


PROFILE = """work_countries: [Zedland]
needs_sponsorship: false
citizenship: [Zedland]
clearance: Zed Secret
locations: ["Zedburg, OR"]
willing_to_relocate: true
relocate_within: [United States]
"""


@pytest.mark.parametrize("kind", ["cold_email", "cover_letter", "linkedin_message", "connection_note"])
def test_no_request_for_a_message_has_the_header_or_the_profile(cfg, tmp_path, kind):  # noqa: F811
    (tmp_path / "p.yaml").write_text(PROFILE, encoding="utf-8")
    cfg["profile_file"] = str(tmp_path / "p.yaml")
    run = made_run()
    run["plan"] = {**run["plan"], "header": HEADER}
    run["jd_raw"] = "Location: Salem, OR\n" + (run.get("jd_raw") or "")
    ai = FakeAI((NESSUS, "exp1_b2"), (ASK,))
    try:
        Maker(run, {**MASTER, "header": HEADER}, Inputs(kind), cfg).write(ai)
    except Exception:       # noqa: BLE001 (what was sent is what counts, not whether this text is long enough)
        assert ai.calls
    sent = json.dumps([c["messages"] for c in ai.calls])
    assert ai.calls and not [x for x in ("Open to Relocation", "Larkspur", "Zed", "relocate for a job", "willing_to_relocate") if x in sent]


def test_the_privacy_test_still_knows_the_city():
    assert ("your city", "larkspur hollow") in look_for({"header": HEADER})
