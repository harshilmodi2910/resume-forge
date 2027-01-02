"""Skills the posting asks for that the master does not have, added to one resume because you said so. Code only, no AI.

They are kept apart from the master and join the plan after the AI has answered, only in its skills section. plan["added_skills"]
names them, so everything else can leave them out: without() gives the plan with only what the master proves."""
from __future__ import annotations

import copy
import re

from .convert import skill_atoms
from .jdmatch import JDMatcher
from .rules import DASHES
from .textutil import clean_chars, norm_ws

# Names of one field, to find the category that already holds its neighbors. Never used as proof of anything.
FIELDS = [
    ("Splunk", "SIEM", "Microsoft Sentinel", "Sentinel", "QRadar", "Elastic", "ELK", "Wazuh", "Chronicle", "LogRhythm", "ArcSight", "SPL", "KQL", "SOAR", "EDR", "XDR",
     "CrowdStrike", "SentinelOne", "Carbon Black", "Microsoft Defender", "Cortex", "Threat Hunting", "Threat Intelligence", "MITRE ATT&CK", "Incident Response",
     "Log Analysis", "Alert Triage", "Phishing", "Malware Analysis", "Digital Forensics", "YARA", "Sigma", "MISP", "VirusTotal", "security operations", "monitoring", "detection"),
    ("Wireshark", "tcpdump", "Zeek", "Snort", "Suricata", "IDS", "IPS", "Firewall", "Firewalls", "Palo Alto", "Fortinet", "FortiGate", "Cisco", "Cisco ASA", "Check Point", "pfSense",
     "iptables", "VPN", "TCP/IP", "DNS", "DHCP", "BGP", "OSPF", "VLAN", "Routing", "Switching", "Juniper", "Meraki", "F5", "Load Balancing", "SD-WAN", "WAN", "LAN", "DMZ", "NAT", "IP", "Subnetting", "Network+", "CCNA", "SolarWinds",
     "PRTG", "Nagios", "Zabbix", "NetFlow", "Wi-Fi", "Wireless", "network", "networking"),
    ("Nessus", "Qualys", "Rapid7", "OpenVAS", "Tenable", "Nmap", "Burp Suite", "Metasploit", "OWASP", "Penetration Testing", "Vulnerability Assessment",
     "Vulnerability Scanning", "Patch Management", "CIS Benchmarks", "Hardening", "Kali", "Nexpose", "vulnerability"),
    ("Active Directory", "Microsoft Entra ID", "Azure AD", "Okta", "SSO", "SAML", "OAuth", "MFA", "Multi-Factor Authentication", "RBAC", "Role-Based Access Control", "PAM", "CyberArk",
     "SailPoint", "Ping Identity", "Duo", "IAM", "Least Privilege", "LDAP", "Kerberos", "identity", "access management"),
    ("AWS", "Azure", "GCP", "Google Cloud", "Kubernetes", "Docker", "Terraform", "Ansible", "CloudFormation", "Helm", "OpenShift", "EC2", "S3", "Lambda", "CloudTrail", "GuardDuty",
     "Jenkins", "GitLab CI", "GitHub Actions", "CI/CD", "DevOps", "Containers", "Serverless", "Prometheus", "Grafana", "cloud", "infrastructure"),
    ("Windows", "Windows Server", "Windows 11", "Linux", "Ubuntu", "Red Hat", "RHEL", "macOS", "VMware", "VirtualBox", "Hyper-V", "Intune", "SCCM", "Group Policy", "Jamf", "Sysmon", "Docker",
     "Kubernetes", "Citrix", "Exchange", "Microsoft 365", "Office 365", "systems", "endpoint", "endpoints"),
    ("Python", "Bash", "PowerShell", "Java", "JavaScript", "TypeScript", "C", "C++", "C#", "Go", "Golang", "Rust", "Ruby", "PHP", "Perl", "R", "SQL", "Git", "REST APIs", "React", "Node.js",
     "Django", "Flask", "Regex", "Scala", "Kotlin", "Swift", "HTML", "CSS", "scripting", "programming", "languages", "automation"),
    ("SQL", "MySQL", "PostgreSQL", "MongoDB", "Oracle", "SQL Server", "Redis", "Snowflake", "BigQuery", "Tableau", "Power BI", "Excel", "Pandas", "Spark", "Hadoop", "Kafka", "Airflow",
     "ETL", "Data Analysis", "data", "databases", "analytics"),
    ("Jira", "ServiceNow", "Zendesk", "Freshservice", "BMC Remedy", "Remedy", "ITSM", "ITIL", "Help Desk", "Service Desk", "Ticketing", "Hardware Troubleshooting", "SLAs",
     "Asset Inventory", "Asset Management", "Confluence", "support"),
    ("NIST CSF", "NIST 800-53", "NIST SP 800-61", "NIST", "ISO 27001", "SOC 2", "PCI DSS", "PCI", "HIPAA", "GDPR", "CMMC", "FedRAMP", "RMF", "SOX", "COBIT", "Risk Assessment", "Risk Management",
     "Security Policy Writing", "Auditing", "Compliance", "GRC", "Archer", "Data Privacy", "Security Awareness", "governance", "frameworks"),
    ("Machine Learning", "LLM", "Prompt Injection", "TensorFlow", "PyTorch", "NLP", "OpenAI", "Generative AI", "AI"),
]
_FIELDS = [frozenset(x.lower() for x in f) for f in FIELDS]


def _names(text: str) -> set[str]:
    """The names in a skill or a label, in lowercase, as far as a field can hold them."""
    words = [w.strip(".,;:&") for w in re.split(r"[\s(),]+", text.lower()) if w.strip(".,;:&")]
    runs = {" ".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, min(i + 4, len(words)) + 1)}
    return runs | {a.lower() for a in skill_atoms(text)}


def category(term: str, skills: list[dict], matcher: JDMatcher) -> tuple[str, str]:
    """(id, label) of the category this skill fits best: the one that holds the most of its field, then its words."""
    if not skills:
        return "added", "Skills"
    mine = {n for x in matcher.truth.names_for(term) for n in _names(x)}
    fields = [f for f in _FIELDS if f & mine]
    # a whole name says more than one word in it ("Palo Alto Networks", "network")
    best = max((len(n) for f in fields for n in f & mine), default=0)
    fields = [f for f in fields if any(len(n) == best for n in f & mine)]

    def fits(s: dict) -> float:
        label = _names(s["label"])
        items = [_names(i) for i in s["items"]]
        field = max((3 * bool(f & label) + len(f & set().union(*items)) for f in fields), default=0)
        words = {w for w in re.findall(r"[a-z]{3,}", term.lower())}
        shared = sum(w in x for w in words for x in (label, *items))
        return field + shared + max((matcher.score(term, i, True) for i in s["items"]), default=0)
    chosen = max(skills, key=lambda s: (round(fits(s), 6), len(s["items"]) if not fits(s) else 0))
    return chosen["id"], chosen["label"]


# ------------------------------------------------------------------ the plan

def join(plan: dict, added: list[dict]) -> dict:
    """Put the added skills ({"term", "group", "sid", "label"}) at the end of their categories. The plan is changed and returned."""
    kept = []
    for x in added:
        name = norm_ws(clean_chars(DASHES.sub("-", x["term"])))
        home = next((s for s in plan["skills"] if s["id"] == x["sid"]), None)
        if home is None:
            home = {"id": x["sid"], "label": x["label"], "items": []}
            plan["skills"].append(home)
        if name not in home["items"]:
            home["items"].append(name)
            kept.append({**x, "term": name})
    if kept:
        plan["added_skills"] = kept
    return plan


def names(plan: dict | None) -> list[str]:
    return [x["term"] for x in (plan or {}).get("added_skills") or []]


def without(plan: dict) -> dict:
    """A copy of the plan with only what the master proves."""
    gone = {(x["sid"], x["term"]) for x in plan.get("added_skills") or []}
    if not gone:
        return plan
    out = {k: v if k == "selection" else copy.deepcopy(v) for k, v in plan.items() if k != "added_skills"}
    for s in out["skills"]:
        s["items"] = [i for i in s["items"] if (s["id"], i) not in gone]
    out["skills"] = [s for s in out["skills"] if s["items"]]
    return out


def status(run_status: str, added: int, look: int = 0) -> str:
    """What every page and report says. "Verified" alone means that everything came from the master. look: lines of a pasted
    resume that do not match it."""
    return ("Verified" if run_status == "verified" else "Unverified") + (f", {look} line{'' if look == 1 else 's'} to check" if look else "") + (f", {added} skill{'' if added == 1 else 's'} added without proof" if added else "")


def line(added: list[str]) -> str:
    return "Skills added without master proof: " + ", ".join(added)
