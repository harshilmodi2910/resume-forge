"""AI suggestions for real numbers: none for a bullet that already has a number, and none that
repeat a number the bullet already states. Made-up data only."""
from __future__ import annotations

from resume_forge.tailor import filter_suggestions

MASTER = {
    "experience": [{"id": "exp1", "bullets": [
        {"id": "exp1_b1", "text": "Sorted phishing reports from staff, tagging them with MITRE ATT&CK "
                                  "techniques."},
        {"id": "exp1_b2", "text": "Automated copies of router settings with Python; closed 8+ printer Jira tickets "
                                  "a week for two offices."},
        {"id": "exp1_b3", "text": "Supported 40 users through two office moves."}]}],
    "projects": [{"id": "proj1", "name": "Lab", "bullets": [
        {"id": "proj1_b1", "text": "Built a Wazuh lab and wrote detection notes."}]}],
    "certifications": ["CompTIA Security+ | 2024"],
}


def kept(*sugs):
    out, notes = filter_suggestions(list(sugs), MASTER)
    return out, notes


def test_bullet_without_a_number_keeps_its_suggestion():
    s = "Add a concrete number for how many MITRE ATT&CK techniques were mapped in exp1_b1."
    assert kept(s)[0] == [s]


def test_bullet_named_by_id_that_has_a_number_is_skipped():
    out, notes = kept("Specify the average time saved by the Python automation in exp1_b2.")
    assert out == []
    assert any("exp1_b2" in n and "already has a number" in n for n in notes)


def test_bullet_found_by_its_words_that_has_a_number_is_skipped():
    out, _ = kept("Include the number of Jira tickets resolved per month for a clearer impact metric.")
    assert out == []


def test_number_words_count_as_numbers():
    assert kept("Say how many office moves you supported in exp1_b3.")[0] == []


def test_suggestion_repeating_a_number_from_a_bullet_is_dropped():
    out, notes = kept("Mention that you supported 40 users.")
    assert out == []
    assert any("repeats 40" in n for n in notes)


def test_vague_suggestion_matching_no_bullet_is_kept():
    s = "Quantify the size of the detection rule set."
    assert kept(s)[0] == [s]


def test_suggestion_for_a_listed_certification_is_still_dropped():
    out, notes = kept("Earn the CompTIA Security+ certification.")
    assert out == [] and any("already lists" in n for n in notes)


def test_digits_in_a_bullet_id_are_not_numbers():
    master = {"experience": [{"id": "exp1", "bullets": [
        {"id": "exp1_b1", "text": "Handled Tier 1 escalations for the help desk."}]}],
        "projects": [], "certifications": []}
    out, notes = filter_suggestions(["Say how many escalations you handled in exp1_b1."], master)
    assert out == []
    assert notes and "already has a number" in notes[0] and "repeats" not in notes[0]
