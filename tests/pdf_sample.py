"""A made-up resume in the style of a real export, and a copy with the mistakes a bad export makes. test_pdf_text.py lets Microsoft Word make
the PDFs, so that the tests read what Word really writes (no PDF is kept in the repository)."""
import copy

PLAN = {
    "header": ["Alex Rivera", "Larkspur Hollow, OR (Open to Relocation) | (555) 010-0199 | alex.rivera@example.com",
               "github.com/alex-example | alex.example.com | linkedin.com/in/alex-example"],
    "header_links": [], "headings": {}, "summary": [], "certifications": ["CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2025"],
    "education": ["Master of Science (MS) in Information Assurance\tGPA: 3.70 | Dec 2026", "Example State University, Larkspur Hollow, OR",
                  "Bachelor of Science (BS) in Computing\tMay 2023", "Sample College, Salem, OR"],
    "education_bold": [True, False, True, False],
    "skills": [{"id": "s1", "label": "Security Operations (SOC)", "items": ["SIEM (Splunk, Wazuh)", "IOCs", "Tier 1/2 Triage", "MITRE ATT&CK", "Phishing Triage (DMARC, DKIM, SPF)"]},
               {"id": "s2", "label": "AI & Automation", "items": ["Python", "AI Risk Review (NIST AI RMF)", "CI/CD", "GitHub Actions"]},
               {"id": "s3", "label": "Networks", "items": ["VLANs", "TCP/IP", "802.1X", "Wireshark"]}],
    "experience": [
        {"id": "exp1", "title": "Security Analyst Intern", "company": "Example Networks", "location": "Larkspur Hollow, OR", "dates": "Jan 2024 - Present", "bullets": [
            {"id": "exp1_b1", "text": "Resolved 12+ weekly Tier 1/2 tickets on slow Wi-Fi and DNS faults within SLAs, and wrote up the cause of each for the network team."},
            {"id": "exp1_b2", "text": "Collected IOCs from phishing emails and blocked them on the mail gateway, cutting repeat reports by 30%."},
            {"id": "exp1_b3", "text": "Separated guest and staff devices into 6 VLANs under senior supervision, with least-privilege ACLs between them."}]},
        {"id": "exp2", "title": "Help Desk Assistant", "company": "Example Library", "location": "Salem, OR", "dates": "Jun 2021 - Dec 2023", "bullets": [
            {"id": "exp2_b1", "text": "Answered 20 help desk calls a day for library staff and kept end-to-end notes on every open request."}]}],
    "projects": [
        {"id": "proj1", "name": "Detection Home Lab | Wazuh, Sysmon", "context": "", "links": [], "selected": True, "bullets": [
            {"id": "proj1_b1", "text": "Built a detection lab with Wazuh and Sysmon, and tuned 14 rules for AI-written phishing pages."}]},
        {"id": "proj2", "name": "Log Checker | Python", "context": "", "links": [], "selected": True, "bullets": [
            {"id": "proj2_b1", "text": "Automated tests and releases with GitLab Pipelines (CI/CD), with a check of every dependency before each release."}]}],
}

BROKEN = copy.deepcopy(PLAN)
BROKEN["experience"][0]["bullets"][0]["text"] = PLAN["experience"][0]["bullets"][0]["text"].replace("Tier 1/2", "Tier $1/2")
BROKEN["projects"][0]["bullets"][0]["text"] = PLAN["projects"][0]["bullets"][0]["text"].replace("AI-written", "Al-written")
BROKEN["projects"][1]["bullets"][0]["text"] = PLAN["projects"][1]["bullets"][0]["text"].replace("(CI/CD)", "\ue0a1CI CD\ue0a2")
