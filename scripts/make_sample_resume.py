"""Generate examples/sample_resume.docx: a made-up candidate for the public repo.

Every name, company, school, phone number and link here is fictional.
Usage: python scripts/make_sample_resume.py [output.docx] [--header-area]
"""
from __future__ import annotations

import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

NAME = "Jordan Avery"
CONTACT = "Arlington, VA | (555) 010-0147 | jordan.avery@example.com"
LINKS = "example.com/in/jordan-avery | example.com/jordan-avery/portfolio"

SUMMARY = [
    "Security analyst with a master's in information security and two years of IT support and "
    "security monitoring experience. Hands-on with Splunk, Microsoft Sentinel and vulnerability "
    "scanning at work and in a home lab.",
]

SKILLS = [
    ("Security Operations", "Splunk, Microsoft Sentinel, Wireshark, Nessus, Nmap, MITRE ATT&CK, Incident Triage"),
    ("Cloud & Identity", "Microsoft Azure, Microsoft Entra ID, AWS (IAM, EC2, S3), Active Directory, "
                         "Multi-Factor Authentication (MFA)"),
    ("Frameworks", "NIST CSF, NIST 800-53, NIST 800-61, CIS Controls, ISO 27001"),
    ("Scripting & Tools", "Python, PowerShell, Bash, KQL, Git, ServiceNow, Intune"),
    ("Systems & Networking", "Windows Server, Linux (Ubuntu, RHEL), TCP/IP, DNS, DHCP, VPN, Firewalls"),
]

EXPERIENCE = [
    {
        "lines": [("Junior Security Analyst", "Jun 2024 - Present"), ("Northwind Data Systems", "Reston, VA")],
        "bullets": [
            "Monitored Splunk dashboards and triaged 40+ daily alerts for a 600-user environment under the "
            "supervision of senior analysts, escalating confirmed incidents through ServiceNow.",
            "Reviewed Windows event logs and firewall logs to investigate failed logins and unusual outbound "
            "traffic, documenting findings in incident tickets.",
            "Supported quarterly vulnerability scans with Nessus across 300+ endpoints and tracked remediation "
            "of critical findings with system owners.",
            "Wrote PowerShell scripts to pull disabled Active Directory accounts and stale group memberships "
            "for monthly access reviews.",
            "Helped draft two incident response playbooks for phishing and malware cases based on NIST 800-61 "
            "guidance.",
        ],
    },
    {
        # one-line job format: Title | Company | Location <tab> Dates
        "lines": [("IT Support Specialist | Bluegate Health Services | Fairfax, VA", "Aug 2022 - May 2024")],
        "bullets": [
            "Resolved 25+ weekly help desk tickets covering Windows 10/11, Microsoft 365, VPN and printer "
            "issues within SLA targets.",
            "Managed user onboarding and offboarding in Active Directory and Microsoft Entra ID, including MFA "
            "enrollment for 150 staff.",
            "Utilized Intune to push security patches and BitLocker settings to 200 laptops, reducing the "
            "number of overdue patches each month.",
            "Maintained an asset inventory for laptops and network gear, flagging devices that were past end "
            "of support.",
        ],
    },
]

PROJECTS = [
    {
        "title": ("Azure Sentinel Home Lab | Microsoft Sentinel, Azure, KQL", "Home Lab Project"),
        "link": ("GitHub", "https://example.com/jordan-avery/sentinel-lab"),
        "bullets": [
            "Built a Microsoft Sentinel workspace in a free Azure tenant and connected a Windows VM honeypot "
            "to collect failed RDP login events.",
            "Wrote KQL queries and a workbook to map attacker IP addresses by country, and set up an analytics "
            "rule for brute-force attempts.",
        ],
    },
    {
        "title": ("Phishing Triage Script (Python)", "Spring 2025"),
        "bullets": [
            "Developed a Python script that parses .eml files, checks SPF, DKIM and DMARC results and scores each "
            "message for phishing risk.",
            "Tested the script on 120 sample emails from a public dataset and documented false positives in "
            "the project report.",
        ],
    },
    {
        "title": ("NIST CSF Gap Assessment", "Graduate Academic Project"),
        "bullets": [
            "Assessed a fictional clinic's security controls against NIST CSF and wrote a report with 12 "
            "prioritized recommendations.",
        ],
    },
]

CERTIFICATIONS = [
    "CompTIA Security+ (SY0-701) | CompTIA - Issued Mar 2024",
    "Microsoft Certified: Security, Compliance, and Identity Fundamentals (SC-900) | Microsoft - Issued Jan 2025",
]

EDUCATION = [
    ("Master of Science in Information Security", "May 2025", True),
    ("Redwood Valley University", "Richmond, VA", False),
    ("Bachelor of Science in Information Technology", "May 2022", True),
    ("Lakeshore State College", "Norfolk, VA", False),
]

VOLUNTEER = ["Volunteer tech helper, Maplewood Community Center\t2023 - Present"]


def _add_hyperlink(paragraph, text, url):
    part = paragraph.part
    rid = part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rid)
    run = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def build(path: Path, header_area: bool = False) -> Path:
    doc = Document()
    sec = doc.sections[0]
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Inches(0.8))
    width = Inches(8.5 - 1.6)
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    def para(text="", bold=False, style=None, tab=False, container=doc):
        p = container.add_paragraph(style=style)
        if tab:
            p.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
        if text:
            r = p.add_run(text)
            r.bold = bold
        return p

    def heading(text):
        para(text, bold=True)

    target = sec.header if header_area else doc
    para(NAME, bold=True, container=target)
    para(CONTACT, container=target)
    para(LINKS, container=target)

    heading("SUMMARY")
    for s in SUMMARY:
        para(s)

    heading("TECHNICAL SKILLS")
    for label, items in SKILLS:
        p = para()
        p.add_run(label + ":").bold = True
        p.add_run(" " + items)

    heading("EXPERIENCE")
    for job in EXPERIENCE:
        for i, (left, right) in enumerate(job["lines"]):
            p = para(tab=True)
            p.add_run(left).bold = i == 0
            p.add_run("\t" + right).bold = i == 0
        for b in job["bullets"]:
            para(b, style="List Bullet")

    heading("PROJECTS")
    for pr in PROJECTS:
        left, right = pr["title"]
        p = para(tab=True)
        p.add_run(left).bold = True
        if pr.get("link"):
            p.add_run(" ")
            _add_hyperlink(p, *pr["link"])
        p.add_run("\t" + right)
        for b in pr["bullets"]:
            para(b, style="List Bullet")

    heading("CERTIFICATIONS")
    for c in CERTIFICATIONS:
        para(c, style="List Bullet")

    heading("EDUCATION")
    for left, right, bold in EDUCATION:
        p = para(tab=True)
        p.add_run(left).bold = bold
        p.add_run("\t" + right).bold = bold

    heading("VOLUNTEER")
    for v in VOLUNTEER:
        para(v, tab=True)

    doc.core_properties.author = NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0]) if args else Path(__file__).resolve().parent.parent / "examples" / "sample_resume.docx"
    print(build(out, header_area="--header-area" in sys.argv))
