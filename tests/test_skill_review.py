"""Skills review before tailoring (v2 plan, Section 4, step 3). Made-up data only.

Locked means the JD requires the item. A tool named in a bullet that is sure to be shown is
suggested as include but can be left out. Approved items are shown exactly: the AI only orders
them, nothing excluded comes back (not even a tool a shown bullet names), and nothing approved is
trimmed."""
from __future__ import annotations

import copy
import json

import pytest

from resume_forge.selection import make_selection

MASTER = {
    "header": ["Alex Doe", "Springfield | alex@example.com"],
    "experience": [{"id": "exp1", "bullets": [
        {"id": "exp1_b1", "text": "Monitored alerts in Splunk and triaged phishing reports for 40 users."},
        {"id": "exp1_b2", "text": "Wrote Python scripts to parse firewall logs every week."}]}],
    "projects": [
        {"id": "proj1", "name": "Home Detection Lab", "kind": "lab",
         "bullets": [{"id": "proj1_b1", "text": "Built a Wazuh lab to detect brute-force logins."}]},
        {"id": "proj2", "name": "Web App Review",
         "bullets": [{"id": "proj2_b1", "text": "Tested a sample web app for common flaws."}]}],
    "skills": [
        {"id": "sk1", "label": "Security Operations", "items": ["Splunk", "Wazuh", "Incident Response", "Threat Hunting"]},
        {"id": "sk2", "label": "Development", "items": ["Python", "Bash", "Git"]},
        {"id": "sk3", "label": "Cloud", "items": ["AWS", "Terraform"]}],
    "certifications": ["AWS Certified Cloud Practitioner"],
    "education": ["Master of Science in Cybersecurity"],
    "other_sections": [],
}
REQS = {"role_title": "SOC Analyst", "required_skills": ["Splunk", "Incident Response", "Microsoft Sentinel"],
        "preferred_skills": ["Python", "Azure"], "duties": []}


def review_for(cfg=None, master=MASTER, reqs=REQS):
    from resume_forge.skillreview import build_review
    sel = make_selection(master, cfg or {})
    return build_review(master, reqs, sel)


def scripted(replies):
    it = iter(replies)
    return lambda prompt="": next(it)


def row(review, item):
    return next(r for r in review.rows if r.item == item)


# ------------------------------------------------------------------ rows

def test_rows_are_numbered_and_grouped_by_master_category():
    r = review_for()
    assert [x.num for x in r.rows] == list(range(1, 10))
    assert [(x.label, x.item) for x in r.rows][:4] == [("Security Operations", "Splunk"), ("Security Operations", "Wazuh"),
                                                     ("Security Operations", "Incident Response"),
                                                     ("Security Operations", "Threat Hunting")]


def test_jd_status_and_matched_term():
    r = review_for()
    assert (row(r, "Splunk").jd, row(r, "Splunk").jd_term) == ("required", "Splunk")
    assert (row(r, "Python").jd, row(r, "Python").jd_term) == ("preferred", "Python")
    assert row(r, "Terraform").jd == "not in JD" and row(r, "Terraform").jd_term == ""


def test_strongest_evidence():
    r = review_for()
    assert row(r, "Splunk").evidence == "job"
    assert row(r, "Wazuh").evidence == "lab"
    assert row(r, "AWS").evidence == "cert"
    assert row(r, "Bash").evidence == "skills line only"


def test_only_jd_required_items_are_locked():
    r = review_for({"projects": {"required": ["Home Detection Lab"]}})
    assert row(r, "Splunk").locked and row(r, "Incident Response").locked
    assert not row(r, "Python").locked                         # preferred: not locked
    wazuh = row(r, "Wazuh")                                     # named in a required project's bullet
    assert wazuh.bullet_tool and not wazuh.locked and wazuh.suggested


def test_tool_in_an_optional_project_is_not_a_sure_bullet_tool():
    assert not row(review_for(), "Wazuh").bullet_tool


def test_gaps_and_skills_line_only_flags():
    r = review_for()
    assert [(g.term, g.group) for g in r.gaps] == [("Microsoft Sentinel", "required"), ("Azure", "preferred")]
    assert r.line_only_required() == ["Incident Response"]
    assert "Microsoft Sentinel" not in [x.item for x in r.rows]


# ------------------------------------------------------------ suggestions

def test_without_a_cap_every_item_is_suggested():
    r = review_for({"skills": {"max_lines": 0}})
    assert all(x.suggested for x in r.rows)


LONG = copy.deepcopy(MASTER)
LONG["skills"][2]["items"] = ["AWS"] + [f"Cloud Platform Service Number {n}" for n in range(1, 13)]


def test_suggestions_fit_the_line_cap_and_keep_locked_items():
    r = review_for({"skills": {"max_lines": 4, "min_items_kept_ratio": 0}}, master=LONG)
    assert r.lines({s["id"]: s["items"] for s in LONG["skills"]}) > 4 >= r.lines()
    assert all(x.suggested for x in r.rows if x.locked)
    assert not all(x.suggested for x in r.rows)
    assert all(x.reason for x in r.rows)


def test_include_starts_as_the_suggestion_and_reset_restores_it():
    r = review_for({"skills": {"max_lines": 4, "min_items_kept_ratio": 0}}, master=LONG)
    assert [x.include for x in r.rows] == [x.suggested for x in r.rows]
    free = next(x for x in r.rows if not x.locked)
    r.toggle([free.num])
    assert free.include != free.suggested
    r.reset()
    assert [x.include for x in r.rows] == [x.suggested for x in r.rows]


# ------------------------------------------------------------ terminal input

@pytest.mark.parametrize("text,want", [
    ("5", ("toggle", [5])), ("3, 7-9", ("toggle", [3, 7, 8, 9])), ("2 4", ("toggle", [2, 4])),
    ("c", ("confirm", None)), ("confirm", ("confirm", None)), ("q", ("quit", None)), ("r", ("reset", None)),
    ("", ("show", None)), ("?", ("help", None)),
])
def test_parse_command(text, want):
    from resume_forge.skillreview import parse_command
    assert parse_command(text, 9) == want


@pytest.mark.parametrize("text", ["0", "10", "4-12", "abc", "9-3"])
def test_parse_command_rejects_bad_input(text):
    from resume_forge.skillreview import parse_command
    kind, msg = parse_command(text, 9)
    assert kind == "error" and msg


def test_locked_items_cannot_be_toggled():
    r = review_for()
    splunk = row(r, "Splunk")
    msgs = r.toggle([splunk.num])
    assert splunk.include and "locked" in " ".join(msgs).lower()


def test_bullet_tool_can_be_excluded():
    r = review_for({"projects": {"required": ["Home Detection Lab"]}})
    wazuh = row(r, "Wazuh")
    r.toggle([wazuh.num])
    assert not wazuh.include and "Wazuh" not in r.approved().get("sk1", [])


def test_run_review_with_scripted_input():
    from resume_forge.skillreview import run_review
    r = review_for()
    bash = row(r, "Bash")
    out: list[str] = []
    approved = run_review(r, scripted(["99", str(bash.num), "c"]), out.append)
    assert ("Bash" in approved.get("sk2", [])) != bash.suggested
    assert any("99" in line for line in out)                   # the bad number is reported
    assert any("Gaps" in line for line in out)


def test_run_review_quit_returns_none():
    from resume_forge.skillreview import run_review
    assert run_review(review_for(), scripted(["q"]), lambda s: None) is None


def test_no_terminal_without_auto_stops():
    from resume_forge.skillreview import choose_skills
    with pytest.raises(SystemExit) as e:
        choose_skills(review_for(), "review", is_tty=False)
    assert "--skills auto" in str(e.value)


def test_auto_uses_the_suggestions():
    from resume_forge.skillreview import choose_skills
    r = review_for({"skills": {"max_lines": 4, "min_items_kept_ratio": 0}}, master=LONG)
    assert choose_skills(r, "auto", is_tty=False) == r.suggested_approved()


def test_approved_keeps_master_order():
    r = review_for()
    for x in r.rows:
        x.include = x.item in ("Git", "Python", "Splunk", "Incident Response")
    assert r.approved() == {"sk1": ["Splunk", "Incident Response"], "sk2": ["Python", "Git"]}


# ------------------------------------------------------------ using the choices

APPROVED = {"sk1": ["Splunk", "Incident Response"], "sk2": ["Python", "Git"]}


def test_only_approved_items_reach_the_tailoring_payload():
    from resume_forge.skillreview import restrict_skills
    from resume_forge.tailor import build_payload
    sel = make_selection(MASTER, {})
    payload = build_payload(restrict_skills(MASTER, APPROVED), REQS, "off", sel)
    assert payload["skills"] == [{"id": "sk1", "label": "Security Operations", "items": ["Splunk", "Incident Response"]},
                                 {"id": "sk2", "label": "Development", "items": ["Python", "Git"]}]
    assert MASTER["skills"][0]["items"][1] == "Wazuh"           # the master itself is not changed


def test_approved_items_are_shown_exactly_in_ai_order():
    from resume_forge.tailor import build_skills
    sel = make_selection(MASTER, {"skills": {"always_keep_categories": ["Cloud"]}})
    ai = [{"id": "sk2", "label": "Development", "items": ["Git"]},
          {"id": "sk1", "label": "Security Operations", "items": ["Splunk"]}]
    shown = ["Built a Wazuh lab to detect brute-force logins."]   # names an excluded tool
    notes: list[str] = []
    skills, _ = build_skills(MASTER, ai, sel, shown, notes, approved=APPROVED)
    assert [(s["id"], s["items"]) for s in skills] == [("sk2", ["Git", "Python"]),
                                                       ("sk1", ["Splunk", "Incident Response"])]


def test_approved_items_are_never_trimmed_by_the_cap():
    from resume_forge.tailor import build_skills
    sel = make_selection(MASTER, {"skills": {"max_lines": 1}})
    notes: list[str] = []
    info: dict = {}
    skills, _ = build_skills(MASTER, [], sel, [], notes, approved=APPROVED, info=info)
    assert {s["id"]: s["items"] for s in skills} == APPROVED
    assert info.get("cap_missed") and any("approved" in n for n in notes)


def test_fitter_never_trims_approved_items():
    from resume_forge.fit import Fitter
    plan = {"selection": make_selection(MASTER, {}), "skills_approved": True,
            "skills": [{"id": k, "label": k, "items": list(v)} for k, v in APPROVED.items()],
            "protected_skills": []}
    f = Fitter(plan, "Alex Doe", "x.docx", "x.pdf", None, "off")
    assert {(k, i) for k, v in APPROVED.items() for i in v} <= f.protected


# ------------------------------------------------------------ saved with the run

def test_review_saved_as_json_and_report_lines(tmp_path):
    from resume_forge.skillreview import write_review
    r = review_for()
    r.toggle([row(r, "Bash").num])
    path = write_review(tmp_path / "x_skills.json", r, mode="review")
    data = json.loads(path.read_text(encoding="utf-8"))
    bash = next(x for x in data["rows"] if x["item"] == "Bash")
    assert bash["include"] != bash["suggested"] and data["mode"] == "review"
    assert data["approved"] == r.approved()
    assert [g["term"] for g in data["gaps"]] == ["Microsoft Sentinel", "Azure"]
    text = "\n".join(r.report_lines())
    assert "## Skills review" in text and "learn or skip" in text and "Microsoft Sentinel" in text
    assert "changed from the suggestion" in text and "Bash" in text


def test_review_does_not_change_the_master():
    before = copy.deepcopy(MASTER)
    r = review_for()
    r.toggle([1, 2, 3])
    assert MASTER == before


def test_review_with_no_input_stops_cleanly():
    from resume_forge.skillreview import choose_skills

    def closed(prompt=""):
        raise EOFError
    with pytest.raises(SystemExit) as e:
        choose_skills(review_for(), "review", is_tty=True, read=closed, out=lambda s: None)
    assert "--skills auto" in str(e.value)


# ------------------------------------------------------------------ table width

LONG_MASTER = copy.deepcopy(MASTER)
LONG_MASTER["skills"][0]["items"].append("Phishing & Email Header Analysis (SPF, DKIM, DMARC, ARC, BIMI)")


@pytest.mark.parametrize("width", [80, 100, 120, 200])
def test_table_fits_the_terminal_width(width):
    r = review_for({"skills": {"max_lines": 2}}, master=LONG_MASTER)
    lines = [ln for block in r.table_lines(width) for ln in block.split("\n")]
    assert all(len(ln) < width for ln in lines), max(lines, key=len)


def test_table_uses_short_reasons_and_keeps_the_long_ones_for_the_report():
    r = review_for({"skills": {"max_lines": 2}})
    rows = [ln for ln in r.table_lines(200) if ln.lstrip()[:1].isdigit()]
    splunk = next(ln for ln in rows if "Splunk" in ln)
    assert splunk.endswith("include: JD requires")
    assert not any("the JD requires it" in ln for ln in rows)
    assert row(r, "Splunk").reason == "the JD requires it"


def test_wide_terminal_shows_full_names():
    r = review_for(master=LONG_MASTER)
    assert any("Phishing & Email Header Analysis (SPF, DKIM, DMARC, ARC, BIMI)" in ln for ln in r.table_lines(220))
