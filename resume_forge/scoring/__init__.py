"""Pure-code scoring (resume_forge_v2_plan.md Section 5). No AI calls.

gate.py       5.1 truth check: re-checks the final shown text against the master; pass or fail.
quality.py    5.2 Layer A: resume quality, 0 to 100. Never sees the job description.
ats.py        5.4 Layer C: ATS check of the exported .docx and .pdf; pass, warn or fail per check.
scorecard.py  the Scores section of report.md, <base>_scores.json, and _UNVERIFIED file names.
common.py     contact and date helpers shared by Layer A and Layer C.
"""
