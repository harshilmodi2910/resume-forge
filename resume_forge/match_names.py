"""Every name that counts as another one in the matching of jdmatch.py. The only place in the code; docs/matching_names.md
has the same lists (tests/test_match_names.py keeps them equal).

For matching only. The truth checks never read this file, so the AI may not write one of these names for the other. The names
it may swap are truth.aliases in config.yaml, and they count in the matching too."""
from __future__ import annotations

# A requirement -> the names and phrases that say the same. One way: a name that works both ways has two lines.
SYNONYMS = {
    "incident management": ["incident response", "incident handling"],
    "incident response": ["incident management", "incident handling"],
    "DFIR": ["incident response", "digital forensics", "forensics"],
    "threat intelligence": ["threat intel"],
    "threat intel": ["threat intelligence"],
    "vulnerability management": ["vulnerability scans", "vulnerability scanning"],
    "switching": ["switches", "switch and router"],
    "routing": ["router", "routers"],
    "routing and switching": ["switch and router"],
    "network troubleshooting": ["LAN connectivity", "DHCP tickets", "DNS tickets", "VPN tickets", "DHCP issues", "DNS issues", "VPN issues"],
    "technical support": ["end-user support", "end user support", "first-line IT support"],
}

# The name of a whole field -> what is part of it. One way: "DNS" is networking, and "networking" is not DNS.
FIELDS = {
    "operating systems": ["Windows", "Linux", "macOS", "Ubuntu"],
    "networking": ["TCP/IP", "DNS", "DHCP", "OSI Model", "VLANs", "VLAN", "subnetting", "routing", "switching", "switch and router"],
    "network fundamentals": ["networking", "TCP/IP", "DNS", "DHCP", "OSI Model", "VLANs", "VLAN", "subnetting", "routing", "switching", "switch and router"],
    "network security": ["firewall", "firewalls", "IDS/IPS", "IDS", "IPS", "network segmentation"],
}

# A general name -> the specific names that prove it. More can be added in config.yaml under jd_match.implies.
IMPLIES = {"Linux": ["Ubuntu", "Kali"]}

# A maker -> its products that are known without its name: "Sentinel" is Microsoft Sentinel. For any other product the maker's
# name must be there too: "web" is not Amazon Web Services, and "routers" are not Cisco routers.
PRODUCTS = {
    "Microsoft": ["Active Directory", "Azure", "Defender", "Entra", "Group Policy", "Hyper-V", "Intune", "Outlook", "Power BI", "PowerPoint",
                  "PowerShell", "Purview", "Sentinel", "SharePoint", "SQL Server", "Visual Studio", "Windows"],
    "Amazon": ["CloudFormation", "CloudTrail", "CloudWatch", "DynamoDB", "EC2", "GuardDuty", "Lambda", "Redshift", "S3", "SageMaker"],
    "Cisco": ["AnyConnect", "ASA", "Firepower", "Meraki", "Packet Tracer", "Webex"],
    "Fortinet": ["FortiAnalyzer", "FortiGate", "FortiManager", "FortiSIEM"],
    "Google": ["BigQuery", "Kubernetes"],
    "IBM": ["QRadar"],
    "Oracle": ["MySQL", "VirtualBox"],
    "VMware": ["ESXi", "vCenter", "vSphere"],
}

# Names of the same certification. Add more in config.yaml under jd_match.certifications. A name
# not listed here still counts as a certification when it says so ("Certified", "certification").
CERTIFICATIONS = [
    ["CompTIA Security+", "Security+"], ["CompTIA Network+", "Network+"], ["CompTIA CySA+", "CySA+"],
    ["CompTIA A+", "A+"], ["CompTIA PenTest+", "PenTest+"], ["CompTIA Linux+", "Linux+"],
    ["CompTIA Cloud+", "Cloud+"], ["CompTIA Server+", "Server+"],
    ["CompTIA SecurityX", "SecurityX", "CompTIA CASP+", "CASP+"],
    ["Cisco Certified Network Associate", "CCNA", "Cisco CCNA"],
    ["Cisco Certified Network Professional", "CCNP", "Cisco CCNP"],
    ["Certified Information Systems Security Professional", "CISSP"], ["Certified Ethical Hacker", "CEH"],
    ["Certified Information Security Manager", "CISM"], ["Certified Information Systems Auditor", "CISA"],
    ["Systems Security Certified Practitioner", "SSCP"], ["Offensive Security Certified Professional", "OSCP"],
    ["AWS Certified Cloud Practitioner", "AWS Cloud Practitioner"],
]
