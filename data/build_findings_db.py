# Builds data/compliance_findings.db - a synthetic compliance posture database.
#
# Tables:
#   systems    - product/engineering systems in scope (some are AI agents)
#   controls   - control catalog across SOC 2, ISO 27001, NIST 800-53, NIST AI RMF
#   findings   - scanner / pentest / audit findings mapped to a system and a control
#   milestones - compliance program milestones (SOC 2 audit, ISO cert, AI governance rollout)
#
# Run:  python data/build_findings_db.py

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "compliance_findings.db"
TODAY = date(2026, 9, 14)
random.seed(42)

SLA_DAYS = {"critical": 15, "high": 30, "medium": 90, "low": 180}

SYSTEMS = [
    # system_id, name, owner_team, owner_email, environment, data_classification, is_ai_agent
    ("SYS-001", "Research Data Lake", "Data Platform", "dataplatform@example.com", "prod", "confidential", 0),
    ("SYS-002", "Model Training Cluster", "ML Infra", "mlinfra@example.com", "prod", "confidential", 0),
    ("SYS-003", "Labs Prototype Portal", "Labs Web", "labsweb@example.com", "staging", "internal", 0),
    ("SYS-004", "Literature Review Agent", "Research Tools", "researchtools@example.com", "prod", "internal", 1),
    ("SYS-005", "Code Review Agent", "Dev Productivity", "devprod@example.com", "prod", "confidential", 1),
    ("SYS-006", "Sustainability Reporting Pipeline", "Sustainability Eng", "sustainability@example.com", "prod", "restricted", 0),
    ("SYS-007", "Learning Platform API", "Learning Eng", "learning@example.com", "prod", "restricted", 0),
    ("SYS-008", "Compliance Triage Agent", "Office of Compliance", "compliance@example.com", "staging", "internal", 1),
]

CONTROLS = [
    # control_id, framework, family, title, description
    ("CC6.1", "SOC 2", "Logical Access", "Logical access security", "Logical access to systems and data is restricted to authorized users through identity, authentication, and authorization mechanisms."),
    ("CC6.6", "SOC 2", "Logical Access", "Boundary protection", "Threats from outside system boundaries are mitigated with network security controls and encryption in transit."),
    ("CC7.1", "SOC 2", "System Operations", "Vulnerability detection", "Vulnerabilities and configuration changes are detected and monitored on a timely basis."),
    ("CC7.2", "SOC 2", "System Operations", "Anomaly monitoring", "System components are monitored for anomalies indicative of malicious acts or errors."),
    ("CC8.1", "SOC 2", "Change Management", "Change management", "Infrastructure, data, and software changes are authorized, tested, approved, and documented."),
    ("A.8.9", "ISO 27001", "Technological", "Configuration management", "Configurations including security configurations are established, documented, monitored, and reviewed."),
    ("A.8.8", "ISO 27001", "Technological", "Technical vulnerability management", "Information about technical vulnerabilities is obtained and exposure is evaluated and remediated."),
    ("A.8.24", "ISO 27001", "Technological", "Use of cryptography", "Rules for effective use of cryptography, including key management, are defined and implemented."),
    ("AC-6", "NIST 800-53", "Access Control", "Least privilege", "Only authorizations necessary to accomplish assigned tasks are granted to users and processes."),
    ("CM-6", "NIST 800-53", "Configuration Management", "Configuration settings", "Mandatory secure configuration settings are established, documented, and enforced."),
    ("RA-5", "NIST 800-53", "Risk Assessment", "Vulnerability monitoring and scanning", "Systems are scanned for vulnerabilities and legitimate vulnerabilities are remediated within organization-defined response times."),
    ("SC-8", "NIST 800-53", "System and Communications Protection", "Transmission confidentiality and integrity", "Confidentiality and integrity of transmitted information is protected."),
    ("SI-2", "NIST 800-53", "System and Information Integrity", "Flaw remediation", "System flaws are identified, reported, and corrected within organization-defined time periods."),
    ("GOVERN-1.1", "NIST AI RMF", "Govern", "AI legal and regulatory requirements", "Legal and regulatory requirements involving AI are understood, managed, and documented."),
    ("MAP-1.1", "NIST AI RMF", "Map", "Intended purpose and context", "Intended purposes, potentially beneficial uses, and context-specific deployment settings are documented."),
    ("MEASURE-2.6", "NIST AI RMF", "Measure", "Safety and human oversight", "The AI system is evaluated for safety risks and mechanisms for human oversight are in place."),
    ("MANAGE-2.2", "NIST AI RMF", "Manage", "Mechanisms to deactivate", "Mechanisms are in place to supersede, disengage, or deactivate AI systems that demonstrate unintended behavior."),
]

FINDING_TEMPLATES = [
    # control_id, source, severity, title
    ("AC-6", "audit", "high", "Service account holds wildcard IAM permissions"),
    ("CC6.1", "pentest", "critical", "Admin console reachable without MFA"),
    ("CM-6", "scanner", "medium", "SSH password authentication enabled on bastion"),
    ("CM-6", "scanner", "high", "Root login permitted over SSH"),
    ("SC-8", "scanner", "high", "TLS 1.0 accepted by load balancer"),
    ("A.8.24", "audit", "medium", "Encryption key rotation older than 365 days"),
    ("RA-5", "scanner", "critical", "Unpatched CVE in container base image"),
    ("SI-2", "scanner", "high", "Outdated OpenSSL package on build hosts"),
    ("CC7.1", "audit", "medium", "Vulnerability scan cadence exceeds 30 days"),
    ("CC7.2", "audit", "low", "Alert thresholds not tuned for anomaly detection"),
    ("CC8.1", "audit", "medium", "Production deploy without recorded approval"),
    ("A.8.9", "scanner", "low", "Configuration drift detected from golden image"),
    ("A.8.8", "scanner", "medium", "Dependency with known vulnerability in requirements"),
    ("CC6.6", "pentest", "high", "Internal service exposed to public subnet"),
    ("MAP-1.1", "audit", "medium", "Agent manifest missing intended-purpose statement"),
    ("MEASURE-2.6", "audit", "high", "No human-in-the-loop gate for irreversible agent actions"),
    ("MANAGE-2.2", "audit", "critical", "Agent lacks kill-switch / deactivation procedure"),
    ("GOVERN-1.1", "audit", "medium", "AI system not registered in AI inventory"),
]

AI_ONLY_CONTROLS = {"MAP-1.1", "MEASURE-2.6", "MANAGE-2.2", "GOVERN-1.1"}

CVES = ["CVE-2025-1042", "CVE-2025-2210", "CVE-2026-0117", "CVE-2026-0388", "CVE-2026-1503"]


def build_findings():
    findings = []
    fid = 1
    for system in SYSTEMS:
        system_id, is_ai = system[0], system[6]
        eligible = [t for t in FINDING_TEMPLATES if is_ai or t[0] not in AI_ONLY_CONTROLS]
        for control_id, source, severity, title in random.sample(eligible, k=random.randint(5, 8)):
            opened = TODAY - timedelta(days=random.randint(3, 120))
            due = opened + timedelta(days=SLA_DAYS[severity])
            status = random.choices(
                ["open", "in_progress", "closed", "risk_accepted"], weights=[40, 25, 30, 5]
            )[0]
            closed = None
            if status == "closed":
                closed = opened + timedelta(days=random.randint(1, SLA_DAYS[severity] + 20))
                closed = min(closed, TODAY)
            cve = random.choice(CVES) if source == "scanner" and "CVE" in title else None
            findings.append((
                f"F-{fid:04d}", system_id, control_id, source, severity, title,
                f"{title} identified on {system[1]} via {source}.",
                status, opened.isoformat(), due.isoformat(),
                closed.isoformat() if closed else None, cve,
            ))
            fid += 1
    return findings


MILESTONES = [
    ("M-01", "SOC 2 Type II FY26", "Complete control narrative refresh", "Office of Compliance", "2026-08-31", "complete", 100),
    ("M-02", "SOC 2 Type II FY26", "Close all critical findings before audit window", "Office of Compliance", "2026-10-01", "at_risk", 60),
    ("M-03", "SOC 2 Type II FY26", "Auditor fieldwork", "External Auditor", "2026-11-15", "on_track", 0),
    ("M-04", "ISO 27001 Recertification", "Statement of Applicability review", "Security GRC", "2026-09-30", "on_track", 80),
    ("M-05", "ISO 27001 Recertification", "Internal audit", "Security GRC", "2026-10-31", "on_track", 25),
    ("M-06", "AI Governance Rollout", "Publish agent manifest standard", "Office of Compliance", "2026-08-15", "complete", 100),
    ("M-07", "AI Governance Rollout", "All prod agents registered in AI inventory", "Research Tools", "2026-09-30", "at_risk", 50),
    ("M-08", "AI Governance Rollout", "Human-oversight gates on irreversible actions", "Dev Productivity", "2026-11-30", "on_track", 20),
    ("M-09", "Vulnerability SLA Program", "Automate SLA breach triage via agent", "Office of Compliance", "2026-10-15", "on_track", 40),
]


def build(db_path: Path = DB_PATH) -> Path:
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE systems (
            system_id TEXT PRIMARY KEY, name TEXT, owner_team TEXT, owner_email TEXT,
            environment TEXT, data_classification TEXT, is_ai_agent INTEGER
        );
        CREATE TABLE controls (
            control_id TEXT PRIMARY KEY, framework TEXT, family TEXT, title TEXT, description TEXT
        );
        CREATE TABLE findings (
            finding_id TEXT PRIMARY KEY, system_id TEXT, control_id TEXT, source TEXT,
            severity TEXT, title TEXT, description TEXT, status TEXT,
            opened_at TEXT, due_at TEXT, closed_at TEXT, cve TEXT,
            FOREIGN KEY(system_id) REFERENCES systems(system_id),
            FOREIGN KEY(control_id) REFERENCES controls(control_id)
        );
        CREATE TABLE milestones (
            milestone_id TEXT PRIMARY KEY, program TEXT, title TEXT, owner TEXT,
            due_at TEXT, status TEXT, pct_complete INTEGER
        );
    """)
    cur.executemany("INSERT INTO systems VALUES (?,?,?,?,?,?,?)", SYSTEMS)
    cur.executemany("INSERT INTO controls VALUES (?,?,?,?,?)", CONTROLS)
    cur.executemany("INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", build_findings())
    cur.executemany("INSERT INTO milestones VALUES (?,?,?,?,?,?,?)", MILESTONES)
    conn.commit()
    n = cur.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
    conn.close()
    print(f"Built {db_path} with {len(SYSTEMS)} systems, {len(CONTROLS)} controls, {n} findings, {len(MILESTONES)} milestones")
    return db_path


if __name__ == "__main__":
    build()
