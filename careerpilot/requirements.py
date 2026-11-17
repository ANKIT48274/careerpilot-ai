"""Deterministic job-requirement extraction.

A curated catalogue maps JD wording to canonical skills. Unknown tokens are
ignored rather than guessed, so gaps reported later are real gaps.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textutil import sanitize_text

# (canonical, category, aliases)
SKILL_CATALOG: list[tuple[str, str, set[str]]] = [
    # Offensive security
    ("Penetration testing", "offensive", {"penetration testing", "penetration test", "penetration tester", "pentest", "pentesting", "ethical hacking"}),
    ("Vulnerability assessment", "offensive", {"vulnerability assessment", "vulnerability assessments", "vapt", "vulnerability management"}),
    ("Web application security", "offensive", {"web application security", "web app security", "owasp", "web application testing"}),
    ("Burp Suite", "offensive", {"burp suite", "burp"}),
    ("Metasploit", "offensive", {"metasploit"}),
    ("Nmap", "offensive", {"nmap"}),
    ("Red teaming", "offensive", {"red team", "red teaming", "adversary simulation", "red team operator"}),
    ("Exploit development", "offensive", {"exploit development", "exploitation", "exploit"}),
    ("Reverse engineering", "offensive", {"reverse engineering", "malware analysis"}),
    ("Mobile application security", "offensive", {"mobile application security", "android security", "ios security"}),
    ("Cloud penetration testing", "offensive", {"cloud penetration testing", "cloud pentest"}),
    # Defensive / SOC
    ("Security operations", "defensive", {"security operations", "soc", "security operations center"}),
    ("SIEM", "defensive", {"siem", "splunk", "elastic security", "qradar", "sentinel"}),
    ("Incident response", "defensive", {"incident response", "incident handling", "dfir"}),
    ("Threat hunting", "defensive", {"threat hunting", "threat detection"}),
    ("Log analysis", "defensive", {"log analysis", "log monitoring", "event analysis"}),
    ("Malware analysis", "defensive", {"malware analysis", "malware triage"}),
    ("Digital forensics", "defensive", {"digital forensics", "forensics"}),
    ("Threat intelligence", "defensive", {"threat intelligence", "cti", "osint"}),
    ("Vulnerability management", "defensive", {"vulnerability management", "patch management"}),
    # Network / infra
    ("Network security", "network", {"network security", "network defence", "network defense"}),
    ("Firewall", "network", {"firewall", "firewall rules", "fortigate", "palo alto", "checkpoint"}),
    ("Routing and switching", "network", {"routing", "switching", "bgp", "ospf", "vlan", "ccna", "ccnp"}),
    ("TCP/IP", "network", {"tcp/ip", "tcp ip", "ip addressing", "subnetting"}),
    ("Network enumeration", "network", {"network enumeration", "port scanning", "network scanning"}),
    ("VPN", "network", {"vpn", "ipsec", "wireguard"}),
    ("DNS", "network", {"dns"}),
    ("Proxy and load balancing", "network", {"load balancer", "reverse proxy", "nginx", "haproxy"}),
    ("Wireshark", "network", {"wireshark", "packet capture", "packet analysis", "tcpdump"}),
    ("Linux administration", "infrastructure", {"linux", "unix", "bash", "shell scripting"}),
    ("Windows Server", "infrastructure", {"windows server", "active directory", "group policy"}),
    ("Virtualisation", "infrastructure", {"virtualisation", "virtualization", "vmware", "proxmox", "hyper-v"}),
    ("Containers", "infrastructure", {"docker", "kubernetes", "container", "containers"}),
    ("CI/CD", "infrastructure", {"ci/cd", "jenkins", "github actions", "gitlab ci"}),
    ("Infrastructure as code", "infrastructure", {"terraform", "ansible", "infrastructure as code"}),
    # Cloud
    ("AWS", "cloud", {"aws", "amazon web services"}),
    ("Azure", "cloud", {"azure", "microsoft azure"}),
    ("GCP", "cloud", {"gcp", "google cloud"}),
    ("Cloud security", "cloud", {"cloud security", "cloud security posture", "cspm"}),
    ("Identity and access management", "cloud", {"identity and access management", "iam", "sso", "okta"}),
    # AI security
    ("AI security", "ai", {"ai security", "artificial intelligence security", "machine learning security", "ml security"}),
    ("LLM security", "ai", {"llm security", "large language model security", "prompt injection", "model security"}),
    ("AI red teaming", "ai", {"ai red teaming", "ai red team", "adversarial machine learning"}),
    ("AI governance", "ai", {"ai governance", "ai risk", "responsible ai", "model risk"}),
    ("Python", "programming", {"python", "python3"}),
    ("JavaScript", "programming", {"javascript", "node.js", "nodejs"}),
    ("Go", "programming", {"golang", "go language"}),
    ("Bash", "programming", {"bash", "shell"}),
    ("PowerShell", "programming", {"powershell"}),
    ("SQL", "programming", {"sql", "mysql", "postgresql", "sqlite"}),
    ("C/C++", "programming", {"c++", "c language"}),
    ("Java", "programming", {"java"}),
    ("Regex", "programming", {"regular expression", "regex"}),
    # Automation / tooling
    ("Workflow automation", "automation", {"n8n", "workflow automation", "soar", "automation"}),
    ("Git", "tooling", {"git", "github", "gitlab"}),
    ("Jira", "tooling", {"jira", "confluence"}),
    ("Ticketing systems", "tooling", {"ticketing", "service now", "servicenow", "freshservice"}),
    ("n8n", "automation", {"n8n"}),
    # Soft / process
    ("Report writing", "process", {"report writing", "documentation", "technical writing"}),
    ("Client communication", "soft", {"client communication", "stakeholder communication", "customer communication"}),
    ("Compliance", "process", {"iso 27001", "soc 2", "pci dss", "gdpr", "hipaa", "compliance"}),
    ("Risk management", "process", {"risk assessment", "risk management"}),
    ("ITIL", "process", {"itil", "service management"}),
    ("Scripting", "programming", {"scripting"}),
    # Network engineering (non-security)
    ("Network monitoring", "network", {"network monitoring", "zabbix", "nagios", "solarwinds"}),
    ("Cisco", "network", {"cisco", "ios-xe", "nexus"}),
    ("Juniper", "network", {"juniper", "junos"}),
    ("MPLS", "network", {"mpls"}),
    ("Wireless networking", "network", {"wireless", "wifi", "802.11"}),
    ("SD-WAN", "network", {"sd-wan", "sdwan"}),
    ("IT support", "infrastructure", {"it support", "desktop support", "helpdesk", "help desk"}),
    ("Backup and recovery", "infrastructure", {"backup", "disaster recovery"}),
    ("Monitoring", "infrastructure", {"monitoring", "observability", "grafana", "prometheus"}),
]

CERT_CATALOG: list[tuple[str, set[str]]] = [
    ("OSCP", {"oscp", "offensive security certified professional"}),
    ("OSWE", {"oswe"}),
    ("OSCE", {"osce"}),
    ("CEH", {"ceh", "certified ethical hacker"}),
    ("eJPT", {"ejpt", "ejptv2"}),
    ("CompTIA Security+", {"security+", "comptia security"}),
    ("CompTIA Network+", {"network+", "comptia network"}),
    ("CCNA", {"ccna"}),
    ("CCNP", {"ccnp"}),
    ("CISSP", {"cissp"}),
    ("CISM", {"cism"}),
    ("AWS Certified Security", {"aws certified security", "aws security specialty"}),
    ("Azure Security Engineer", {"azure security engineer", "az-500"}),
    ("Google Cloud Security", {"google cloud security"}),
    ("HTB COAE", {"coae", "offensive ai expert"}),
    ("HTB CPTS", {"cpts"}),
    ("SANS GIAC", {"giac", "gcih", "gcfa", "gpen"}),
    ("CISA", {"cisa"}),
    ("ITIL Foundation", {"itil foundation"}),
    ("Cisco CyberOps", {"cyberops", "200-201"}),
]

_PREFERRED = re.compile(r"(preferred|preferable|nice to have|good to have|bonus|advantage|desirable|plus)", re.I)
_MANDATORY = re.compile(r"(required|must have|must-have|minimum|mandatory|essential|strongly)", re.I)
_EXP_RE = re.compile(r"\b(\d{1,2})\s*(?:\+|-|–|to)\s*(\d{1,2})\s*(?:years?|yrs?)|\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", re.I)


def _alias_pattern(aliases: set[str]) -> re.Pattern[str]:
    parts = sorted((re.escape(a) for a in aliases), key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(" + "|".join(parts) + r")(?![a-z0-9])", re.I)


_COMPILED_SKILLS = [(name, cat, _alias_pattern(aliases)) for name, cat, aliases in SKILL_CATALOG]
_COMPILED_CERTS = [(name, _alias_pattern(aliases)) for name, aliases in CERT_CATALOG]


def _line_role(line: str, section: str) -> str:
    if _PREFERRED.search(line) or section == "preferred":
        return "preferred"
    if _MANDATORY.search(line) or section == "required":
        return "mandatory"
    return "context"


@dataclass
class Requirements:
    mandatory: list[str] = field(default_factory=list)
    preferred: list[str] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)
    categories: dict[str, str] = field(default_factory=dict)
    years_min: float | None = None
    years_max: float | None = None
    mentions_transferable: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "mandatory": self.mandatory,
            "preferred": self.preferred,
            "certifications": self.certifications,
            "years_min": self.years_min,
            "years_max": self.years_max,
        }


_SECTION_HEADINGS = {
    "required": re.compile(r"^(requirements?|qualifications?|required skills|must[- ]haves?|mandatory|what you(?:'|’)ll need|who you are|minimum qualifications)\s*:?\s*$", re.I),
    "preferred": re.compile(r"^(preferred|preferred qualifications|nice[- ]to[- ]haves?|good to have|bonus|desired|desirable)\s*:?\s*$", re.I),
    "other": re.compile(r"^(responsibilities|about|benefits|perks|what you(?:'|’)ll do|the role|about us|compensation)\s*:?\s*$", re.I),
}


def extract_requirements(description: str, title: str = "") -> Requirements:
    text = sanitize_text(description, 30000)
    result = Requirements()
    section = "context"
    mandatory: list[str] = []
    preferred: list[str] = []
    certs: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for name, pattern in _SECTION_HEADINGS.items():
            if pattern.match(line):
                section = name
                break
        role = _line_role(line, section)
        if role == "context" and section == "context":
            # Without sections, treat requirement-like bullets as mandatory.
            role = "mandatory" if len(line) < 400 else "context"
        for name, category, pattern in _COMPILED_SKILLS:
            if pattern.search(line):
                bucket = preferred if role == "preferred" else mandatory
                if name not in bucket:
                    bucket.append(name)
                    result.categories.setdefault(name, category)
        for name, pattern in _COMPILED_CERTS:
            if pattern.search(line) and name not in certs:
                certs.append(name)

    # Title keywords also count as mandatory context.
    for name, category, pattern in _COMPILED_SKILLS:
        if pattern.search(title) and name not in mandatory:
            mandatory.append(name)
            result.categories.setdefault(name, category)

    m = _EXP_RE.search(text)
    if m:
        if m.group(1) and m.group(2):
            result.years_min, result.years_max = float(m.group(1)), float(m.group(2))
        elif m.group(3):
            result.years_min, result.years_max = float(m.group(3)), None

    result.mandatory = mandatory[:40]
    result.preferred = [p for p in preferred if p not in mandatory][:30]
    result.certifications = certs[:15]
    return result


def save_requirements(db, job_id: str, req: Requirements) -> None:
    rows = []
    for skill in req.mandatory:
        rows.append((job_id, "mandatory", skill))
    for skill in req.preferred:
        rows.append((job_id, "preferred", skill))
    for cert in req.certifications:
        rows.append((job_id, "certification", cert))
    if rows:
        db.executemany(
            "INSERT OR IGNORE INTO job_requirement(job_id, kind, skill) VALUES (?,?,?)", rows
        )


def load_requirements(db, job_id: str) -> Requirements:
    req = Requirements()
    for row in db.query("SELECT kind, skill FROM job_requirement WHERE job_id = ?", (job_id,)):
        if row["kind"] == "mandatory":
            req.mandatory.append(row["skill"])
        elif row["kind"] == "preferred":
            req.preferred.append(row["skill"])
        elif row["kind"] == "certification":
            req.certifications.append(row["skill"])
    return req
