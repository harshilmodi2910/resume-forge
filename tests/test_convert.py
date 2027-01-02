import json

import pytest

from resume_forge.convert import (ConversionError, build_master, ensure_master, split_sections)
from resume_forge.extract import Line, extract
from resume_forge.textutil import clean_line, find_dates, split_top_level


def test_clean_line():
    assert clean_line("A\u00a0B\u200b \u201cq\u201d \u2019s") == 'A B "q" \'s'
    assert clean_line("Title      Jan 2024 - Present  ") == "Title\tJan 2024 - Present"
    assert clean_line("a  |   b") == "a | b"


def test_find_dates():
    assert find_dates("Network Analyst  April 2024 - January 2025".replace("  ", " ")) == \
        ("Network Analyst", "April 2024 - January 2025")
    assert find_dates("Jun 2024 - Present") == ("", "Jun 2024 - Present")
    assert find_dates("Ubuntu 22.04 Benchmark") is None


def test_split_top_level():
    assert split_top_level("AWS (EC2, S3), Git, Linux (Debian, Ubuntu)") == \
        ["AWS (EC2, S3)", "Git", "Linux (Debian, Ubuntu)"]
    assert split_top_level("AWS (EC2, S3, IAM, VPC), Cloud Architecture") == \
        ["AWS (EC2, S3, IAM, VPC)", "Cloud Architecture"]
    # only commas split: pipes and semicolons stay inside the item
    assert split_top_level("OSI Model | Windows Server, Bash; Zsh") == ["OSI Model | Windows Server", "Bash; Zsh"]


def test_sample_structure(sample_master):
    m = sample_master
    assert m["header"] == ["Jordan Avery",
                           "Arlington, VA | (555) 010-0147 | jordan.avery@example.com",
                           "example.com/in/jordan-avery | example.com/jordan-avery/portfolio"]
    assert len(m["summary"]) == 1
    assert [s["label"] for s in m["skills"]][:2] == ["Security Operations", "Cloud & Identity"]
    assert "AWS (IAM, EC2, S3)" in m["skills"][1]["items"]
    e1, e2 = m["experience"]
    assert (e1["title"], e1["company"], e1["location"], e1["dates"]) == \
        ("Junior Security Analyst", "Northwind Data Systems", "Reston, VA", "Jun 2024 - Present")
    assert (e2["title"], e2["company"], e2["location"], e2["dates"]) == \
        ("IT Support Specialist", "Bluegate Health Services", "Fairfax, VA", "Aug 2022 - May 2024")
    assert len(e1["bullets"]) == 5 and e1["bullets"][0]["id"] == "exp1_b1"
    p1, p2, p3 = m["projects"]
    assert p1["name"] == "Azure Sentinel Home Lab | Microsoft Sentinel, Azure, KQL"
    assert p1["context"] == "Home Lab Project"
    assert p1["links"][0]["url"].startswith("https://example.com/")
    assert p1["kind"] == "home lab project"
    assert p2["dates"] == "Spring 2025"
    assert p3["kind"] == "academic project"
    assert m["certifications"][0].startswith("CompTIA Security+")
    assert m["education"][0] == "Master of Science in Information Security\tMay 2025"
    assert m["other_sections"][0]["heading"] == "VOLUNTEER"


def test_master_wording_report(sample_master):
    from resume_forge.convert import describe
    from resume_forge.rules import master_wording_report
    report = master_wording_report(sample_master)
    # The sample has "Utilized" in exp2_b3 on purpose
    assert any(r.startswith("exp2_b3") and "banned words: utilized" in r for r in report)
    m = {"experience": [{"bullets": [
        {"id": "exp1_b1", "text": "Responsible for firewall rules \u2014 I reviewed them weekly, ensuring compliance."},
        {"id": "exp1_b2", "text": "Helped with patching for [N systems] across the office network and the branch sites!"},
    ]}], "projects": []}
    r = " | ".join(master_wording_report(m))
    for expected in ("em or en dash", "first person", "filler 'responsible for'", "-ing ending 'ensuring'",
                     "filler 'helped with'", "placeholder", "exclamation", "words (rule is 12 to 30)"):
        assert expected in r, expected
    assert "Wording problems in the master" in describe(sample_master)


def test_header_in_word_header_area(tmp_path, sample_mod):
    path = sample_mod.build(tmp_path / "hdr.docx", header_area=True)
    m = build_master(extract(path), "hdr.docx", "x")
    assert m["header"][0] == "Jordan Avery"
    assert len(m["header"]) == 3


def test_project_link_after_pipe_leaves_no_separator():
    url = "github.com/example/soc-lab"
    lines = [Line("Jane Doe", bold=True), Line("Projects", bold=True),
             Line(f"SOC Lab | Wazuh, Sysmon | {url}", bold=True, links=[{"text": url, "url": "https://" + url}]),
             Line("Set up Wazuh at home and forwarded the Sysmon events of one laptop.", bullet=True),
             Line(f"Gap Review | Graduate Team Project | {url}", links=[{"text": url, "url": "https://" + url}]),
             Line("Compared a library's rules with NIST CSF and wrote 2 pages for the class.", bullet=True)]
    m = build_master(lines, "x", "h")
    assert [p["name"] for p in m["projects"]] == ["SOC Lab | Wazuh, Sysmon", "Gap Review | Graduate Team Project"]
    assert m["projects"][1]["kind"] == "academic project"


def test_verify_fails_on_unparseable_job():
    lines = [Line("Jane Doe", bold=True), Line("Experience", bold=True),
             Line("Some Company without dates"), Line("Did a thing for a while", bullet=True),
             Line("Education", bold=True), Line("BS, Somewhere")]
    with pytest.raises(ConversionError):
        build_master(lines, "x", "h")


def test_unknown_heading_goes_to_other():
    lines = [Line("Jane Doe", bold=True), Line("Skills", bold=True), Line("Tools: Git, Bash"),
             Line("AWARDS", bold=True), Line("Dean's List 2023")]
    m = build_master(lines, "x", "h")
    assert m["other_sections"] == [{"heading": "AWARDS", "lines": ["Dean's List 2023"]}]
    header, sections = split_sections(lines)
    assert [s[0] for s in sections] == ["skills", "other"]


def test_ensure_master_hash_backup_and_hand_edits(tmp_path, sample_docx, monkeypatch):
    out = tmp_path / "master.json"
    d1 = ensure_master(sample_docx, out, assume_yes=True)
    assert out.exists() and d1["source_hash"]
    # unchanged file -> no reconversion
    assert ensure_master(sample_docx, out) == d1
    # hand-edited + changed source -> asks; answering no keeps the edit
    data = json.loads(out.read_text())
    data["edited_by_hand"] = True
    data["source_hash"] = "changed"
    out.write_text(json.dumps(data))
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    assert ensure_master(sample_docx, out)["edited_by_hand"] is True
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    ensure_master(sample_docx, out)
    assert (tmp_path / "master.backup.json").exists()
