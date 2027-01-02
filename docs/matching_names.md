# Names that count as one another in the matching

A requirement in a posting matches your resume by its whole name, never by one shared word. These are all the other names
that count. In the code the first three tables and the certifications are in `resume_forge/match_names.py`, and
`tests/test_match_names.py` keeps this page equal to it. Add to both.

- **For matching only.** The score, the Skills page, the Skills step and the choice of lines for a letter use them. The truth checks
  don't know the synonyms and field names, so the AI can't write one for the other. A letter gets the name that is in your own line.
- **Always shown.** The proof of each point says "matched via synonym: incident management = incident response" or "matched via
  field name: operating systems = Windows".
- **The proof decides the points.** A match through one of these names is worth what matched: a job bullet 1.0, a project 0.8,
  a lab 0.7, the skills line 0.3. One requirement counts once, however many lines or skills match it.
- **No match on purpose:** "endpoint security" is not "50+ endpoints" or "Endpoint Telemetry", and "operating systems" is not
  "Security Operations".

## Synonyms

One way: the name on the left is matched by those on the right.

| A posting asks for | Your resume says |
|---|---|
| incident management | incident response; incident handling |
| incident response | incident management; incident handling |
| DFIR | incident response; digital forensics; forensics |
| threat intelligence | threat intel |
| threat intel | threat intelligence |
| vulnerability management | vulnerability scans; vulnerability scanning |
| switching | switches; switch and router |
| routing | router; routers |
| routing and switching | switch and router |
| network troubleshooting | LAN connectivity; DHCP tickets; DNS tickets; VPN tickets; DHCP issues; DNS issues; VPN issues |
| technical support | end-user support; end user support; first-line IT support |

## Field names

The name of a whole field, and what is part of it. One way too. In the Skills step a field name locks no skill.
The lower ones are `IMPLIES` in the code and `jd_match.categories` in config.yaml.

| A posting asks for | Your resume says |
|---|---|
| operating systems | Windows; Linux; macOS; Ubuntu |
| networking | TCP/IP; DNS; DHCP; OSI Model; VLANs; VLAN; subnetting; routing; switching; switch and router |
| network fundamentals | networking; TCP/IP; DNS; DHCP; OSI Model; VLANs; VLAN; subnetting; routing; switching; switch and router |
| network security | firewall; firewalls; IDS/IPS; IDS; IPS; network segmentation |
| Linux | Ubuntu; Kali |
| scripting languages | Python; Bash; PowerShell |
| query languages | SQL |
| server and network device hardening | Linux Hardening; CIS Benchmarks |

## Products known without their maker

"Sentinel" is Microsoft Sentinel. Any other product needs its maker's name too, so "web applications" is not Amazon Web
Services, and "Trained 3 teams" is not Microsoft Teams.

| Maker | Products |
|---|---|
| Microsoft | Active Directory; Azure; Defender; Entra; Group Policy; Hyper-V; Intune; Outlook; Power BI; PowerPoint; PowerShell; Purview; Sentinel; SharePoint; SQL Server; Visual Studio; Windows |
| Amazon | CloudFormation; CloudTrail; CloudWatch; DynamoDB; EC2; GuardDuty; Lambda; Redshift; S3; SageMaker |
| Cisco | AnyConnect; ASA; Firepower; Meraki; Packet Tracer; Webex |
| Fortinet | FortiAnalyzer; FortiGate; FortiManager; FortiSIEM |
| Google | BigQuery; Kubernetes |
| IBM | QRadar |
| Oracle | MySQL; VirtualBox |
| VMware | ESXi; vCenter; vSphere |

## Names the AI may also swap

`truth.aliases` in config.yaml: two names of the very same thing. They count in the matching both ways, and the AI may write the
name that the posting uses.

| Name | Also |
|---|---|
| Active Directory | AD |
| Microsoft Entra ID | Azure AD; Entra ID |
| MITRE ATT&CK | ATT&CK |
| NIST CSF | NIST Cybersecurity Framework |
| Identity & Access Management | IAM; Identity and Access Management |
| Multi-Factor Authentication | MFA |
| SIEM | Security Information and Event Management |
| Microsoft 365 | M365; Office 365; Microsoft Office |
| AWS | Amazon Web Services |
| CI/CD | Continuous Integration/Continuous Deployment |
| Incident Response | IR |

## Certifications

A certification matches only by its own name or one of these.

| Certification | Also |
|---|---|
| CompTIA Security+ | Security+ |
| CompTIA Network+ | Network+ |
| CompTIA CySA+ | CySA+ |
| CompTIA A+ | A+ |
| CompTIA PenTest+ | PenTest+ |
| CompTIA Linux+ | Linux+ |
| CompTIA Cloud+ | Cloud+ |
| CompTIA Server+ | Server+ |
| CompTIA SecurityX | SecurityX; CompTIA CASP+; CASP+ |
| Cisco Certified Network Associate | CCNA; Cisco CCNA |
| Cisco Certified Network Professional | CCNP; Cisco CCNP |
| Certified Information Systems Security Professional | CISSP |
| Certified Ethical Hacker | CEH |
| Certified Information Security Manager | CISM |
| Certified Information Systems Auditor | CISA |
| Systems Security Certified Practitioner | SSCP |
| Offensive Security Certified Professional | OSCP |
| AWS Certified Cloud Practitioner | AWS Cloud Practitioner |
