# *** CONTROL VALIDATOR ***
#
# An LLM with tools, routed through agents/harness.py. The tools are DETERMINISTIC checks
# written here: the LLM chooses which check to run and explains the result, and never
# writes code that gets executed.
#
# Every tool returns the same shape so results are auditable:
#   {"control_ids": [...], "status": "PASS"|"FAIL"|"ERROR", "evidence": <file>, "detail": <str>}

import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from langchain_core.tools import tool

from .config import EVIDENCE_DIR, FINDINGS_DB_PATH
from .harness import Policy, create_tool_worker
from .outcome import STATUS_FORMAT

TODAY = date(2026, 9, 14)
SLA_DAYS = {"critical": 15, "high": 30, "medium": 90, "low": 180}


def _resolve_evidence(name: str) -> Path:
    """Only files directly inside EVIDENCE_DIR may be read (path-traversal guard)."""
    path = (EVIDENCE_DIR / Path(name).name).resolve()
    if path.parent != EVIDENCE_DIR.resolve() or not path.is_file():
        raise FileNotFoundError(f"{name} is not an available evidence file")
    return path


def _evidence_system_id(name: str) -> str | None:
    """Best-effort system_id for an evidence file: a JSON field, or the (SYS-00X) tag in
    an sshd_config header comment. Used to refuse cross-system verification."""
    try:
        text = _resolve_evidence(name).read_text()
    except Exception:
        return None
    try:
        return json.loads(text).get("system_id")
    except Exception:
        m = re.search(r"\((SYS-\d+)\)", text)
        return m.group(1) if m else None


def _result(control_ids, status, evidence, detail) -> dict:
    return {"control_ids": control_ids, "status": status, "evidence": evidence, "detail": detail}


# * TOOLS

@tool
def list_evidence_files() -> list[str]:
    """List the evidence files available for validation."""
    return sorted(p.name for p in EVIDENCE_DIR.iterdir() if p.is_file())


@tool
def check_iam_least_privilege(evidence_file: str) -> dict:
    """Check an IAM policy JSON for wildcard Action/Resource grants (least privilege:
    NIST 800-53 AC-6, SOC 2 CC6.3, ISO 27001 A.8.2)."""
    controls = ["NIST 800-53 AC-6", "SOC 2 CC6.3", "ISO 27001 A.8.2"]
    try:
        policy = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    offenders = []
    for stmt in policy.get("Statement", []):
        if stmt.get("Effect") != "Allow":
            continue
        actions = stmt.get("Action", [])
        resources = stmt.get("Resource", [])
        actions = [actions] if isinstance(actions, str) else actions
        resources = [resources] if isinstance(resources, str) else resources
        if "*" in actions and "*" in resources:
            offenders.append(stmt.get("Sid", "<no Sid>"))
    if offenders:
        return _result(controls, "FAIL", evidence_file,
                       f"Statements grant Action:* on Resource:* -> {offenders}. "
                       f"Principal: {policy.get('principal')}.")
    return _result(controls, "PASS", evidence_file,
                   f"No wildcard-on-wildcard grants. Principal: {policy.get('principal')}.")


@tool
def check_ssh_hardening(evidence_file: str) -> dict:
    """Check an sshd_config for PermitRootLogin no and PasswordAuthentication no
    (secure configuration: NIST 800-53 CM-6, ISO 27001 A.8.9)."""
    controls = ["NIST 800-53 CM-6", "ISO 27001 A.8.9"]
    try:
        text = _resolve_evidence(evidence_file).read_text()
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    settings = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, _, value = line.partition(" ")
            settings[key] = value.strip().lower()
    required = {"PermitRootLogin": "no", "PasswordAuthentication": "no"}
    failures = [f"{k}={settings.get(k, '<unset>')} (expected {v})"
                for k, v in required.items() if settings.get(k) != v]
    if failures:
        return _result(controls, "FAIL", evidence_file, "; ".join(failures))
    return _result(controls, "PASS", evidence_file, "PermitRootLogin=no, PasswordAuthentication=no")


@tool
def check_tls_configuration(evidence_file: str) -> dict:
    """Check a TLS listener config JSON for minimum TLS 1.2 and no 3DES/RC4 ciphers
    (encryption in transit: NIST 800-53 SC-8, SOC 2 CC6.7, ISO 27001 A.8.24)."""
    controls = ["NIST 800-53 SC-8", "SOC 2 CC6.7", "ISO 27001 A.8.24"]
    try:
        cfg = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    failures = []
    if cfg.get("min_protocol_version") not in ("TLSv1.2", "TLSv1.3"):
        failures.append(f"min_protocol_version={cfg.get('min_protocol_version')} (expected >= TLSv1.2)")
    weak = [c for c in cfg.get("cipher_suites", []) if "3DES" in c or "RC4" in c or "NULL" in c]
    if weak:
        failures.append(f"weak cipher suites: {weak}")
    if failures:
        return _result(controls, "FAIL", evidence_file, "; ".join(failures))
    return _result(controls, "PASS", evidence_file, f"min TLS {cfg.get('min_protocol_version')}, no weak ciphers")


@tool
def check_agent_manifest(evidence_file: str) -> dict:
    """Validate an AI agent manifest JSON against the agent governance standard: intended
    purpose (NIST AI RMF MAP-1.1), no wildcard tools (AC-6), human-oversight gate on every
    irreversible action (MEASURE-2.6), kill switch (MANAGE-2.2), AI inventory registration
    (GOVERN-1.1)."""
    controls = ["NIST AI RMF MAP-1.1", "NIST AI RMF MEASURE-2.6", "NIST AI RMF MANAGE-2.2",
                "NIST AI RMF GOVERN-1.1", "NIST 800-53 AC-6"]
    try:
        m = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    failures = []
    if not m.get("intended_purpose"):
        failures.append("missing intended_purpose [MAP-1.1]")
    if "*" in m.get("allowed_tools", []):
        failures.append("allowed_tools contains wildcard [AC-6]")
    oversight = m.get("human_oversight", {}) or {}
    ungated = [a for a in m.get("irreversible_actions", []) if a not in oversight]
    if ungated:
        failures.append(f"irreversible actions without human-oversight gate: {ungated} [MEASURE-2.6]")
    if not m.get("kill_switch"):
        failures.append("no kill_switch procedure [MANAGE-2.2]")
    if not m.get("registered_in_ai_inventory"):
        failures.append("not registered in AI inventory [GOVERN-1.1]")
    if failures:
        return _result(controls, "FAIL", evidence_file, "; ".join(failures))
    return _result(controls, "PASS", evidence_file, f"Manifest for {m.get('agent_id')} meets the agent governance standard.")


@tool
def check_vulnerability_sla(system_id: str) -> dict:
    """Check the findings database for open findings past their remediation SLA on a
    system (flaw remediation: NIST 800-53 RA-5 / SI-2, SOC 2 CC7.1, ISO 27001 A.8.8).
    system_id looks like 'SYS-004'."""
    controls = ["NIST 800-53 RA-5", "NIST 800-53 SI-2", "SOC 2 CC7.1", "ISO 27001 A.8.8"]
    try:
        conn = sqlite3.connect(f"file:{FINDINGS_DB_PATH}?mode=ro", uri=True)
        rows = conn.execute(
            "SELECT finding_id, severity, title, due_at FROM findings "
            "WHERE system_id = ? AND status IN ('open','in_progress') AND due_at < ? "
            "ORDER BY due_at", (system_id, TODAY.isoformat()),
        ).fetchall()
        conn.close()
    except Exception as exc:
        return _result(controls, "ERROR", system_id, str(exc))
    if rows:
        detail = "; ".join(f"{fid} [{sev}] {title} due {due}" for fid, sev, title, due in rows)
        return _result(controls, "FAIL", f"findings db / {system_id}", f"{len(rows)} overdue: {detail}")
    return _result(controls, "PASS", f"findings db / {system_id}", "No open findings past SLA.")


# * CLOSED-LOOP RE-TEST
#
# A finding is only really fixed when the check that found it passes again. This maps a
# finding's control_id back to the check that validates it and re-runs it, so the
# remediation loop closes on evidence rather than on someone's say-so.

CHECK_FOR_CONTROL = {
    "AC-6": check_iam_least_privilege,
    "CC6.3": check_iam_least_privilege,
    "A.8.2": check_iam_least_privilege,
    "CM-6": check_ssh_hardening,
    "A.8.9": check_ssh_hardening,
    "SC-8": check_tls_configuration,
    "CC6.7": check_tls_configuration,
    "A.8.24": check_tls_configuration,
    "RA-5": check_vulnerability_sla,
    "SI-2": check_vulnerability_sla,
    "CC7.1": check_vulnerability_sla,
    "A.8.8": check_vulnerability_sla,
    "MAP-1.1": check_agent_manifest,
    "MEASURE-2.6": check_agent_manifest,
    "MANAGE-2.2": check_agent_manifest,
    "GOVERN-1.1": check_agent_manifest,
}

SYSTEM_SCOPED_CHECKS = {"check_vulnerability_sla"}


@tool
def verify_remediation(finding_id: str, evidence_file: str = "") -> dict:
    """Re-run the check a finding was raised against, to confirm a fix actually landed.
    finding_id looks like 'F-0004'. Pass evidence_file when the check reads an evidence
    file (IAM / sshd / TLS / manifest checks); SLA checks are scoped by system instead.
    Returns the check result plus whether the finding is eligible to be closed. This is a
    read-only verification - it never writes to the findings database."""
    try:
        conn = sqlite3.connect(f"file:{FINDINGS_DB_PATH}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT finding_id, system_id, control_id, severity, status, title "
            "FROM findings WHERE finding_id = ?", (finding_id,),
        ).fetchone()
        conn.close()
    except Exception as exc:
        return _result([], "ERROR", finding_id, str(exc))
    if row is None:
        return _result([], "ERROR", finding_id, f"No finding {finding_id} in the findings database.")

    _, system_id, control_id, severity, status, title = row
    check = CHECK_FOR_CONTROL.get(control_id)
    if check is None:
        return _result([control_id], "ERROR", finding_id,
                       f"No automated check re-validates control {control_id}; "
                       f"{finding_id} needs manual verification.")

    if check.name in SYSTEM_SCOPED_CHECKS:
        result = check.invoke({"system_id": system_id})
    else:
        if not evidence_file:
            return _result([control_id], "ERROR", finding_id,
                           f"{check.name} needs an evidence_file belonging to {system_id}.")
        evidence_system = _evidence_system_id(evidence_file)
        if evidence_system and evidence_system != system_id:
            return _result([control_id], "ERROR", finding_id,
                           f"{evidence_file} belongs to {evidence_system}, but {finding_id} "
                           f"is on {system_id}. A finding cannot be verified against another "
                           f"system's evidence.")
        result = check.invoke({"evidence_file": evidence_file})

    verified = result["status"] == "PASS"
    result["finding_id"] = finding_id
    result["finding_status"] = status
    result["re_ran"] = check.name
    result["eligible_to_close"] = verified and status != "closed"
    result["detail"] = (
        f"{finding_id} [{severity}] {title} (status={status}) -> re-ran {check.name}: "
        f"{result['status']}. {result['detail']}"
        + (" Finding is eligible to be closed." if result["eligible_to_close"]
           else " Finding must stay open." if not verified else "")
    )
    return result


@tool
def check_vendor_soc2_report(evidence_file: str, reliance_date: str = "") -> dict:
    """Assess whether a vendor's SOC 2 Type II report supports reliance: opinion type,
    whether the period covers the reliance date, trust services scope, subservice
    organisations carved out without their own report, complementary user entity controls
    we have not met, and testing exceptions. Governs third-party assurance
    (SSAE 18 AT-C 205) and vendor risk (SOC 2 CC9.2, NIST 800-53 SR-6, ISO 27001 A.5.22)."""
    controls = ["SSAE 18 AT-C Section 205", "SOC 2 CC9.2", "NIST 800-53 SR-6", "ISO 27001 A.5.22"]
    try:
        r = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    if r.get("evidence_type") != "soc2_report":
        return _result(controls, "ERROR", evidence_file, "Not a SOC 2 report extract.")

    as_of = date.fromisoformat(reliance_date) if reliance_date else TODAY
    findings, metrics = [], {"vendor": r.get("vendor"), "reliance_date": as_of.isoformat()}

    # 1. Opinion. Anything other than unqualified limits reliance on its face.
    opinion = (r.get("opinion") or {}).get("type", "unknown")
    metrics["opinion"] = opinion
    if opinion != "unqualified":
        findings.append(f"{opinion} opinion: {(r.get('opinion') or {}).get('basis') or 'no basis recorded'}")

    # 2. Period coverage. A report is evidence about its period, not about today; the gap
    #    to the reliance date is only closed by a bridge letter.
    period_end = date.fromisoformat(r["period_end"])
    covered_through = period_end
    bridge = r.get("bridge_letter")
    if bridge and bridge.get("covers_through"):
        covered_through = max(covered_through, date.fromisoformat(bridge["covers_through"]))
    gap_days = (as_of - covered_through).days
    metrics.update(period=f"{r['period_start']}..{r['period_end']}",
                   bridge_letter_through=bridge.get("covers_through") if bridge else None,
                   gap_days=gap_days)
    if gap_days > 90:
        findings.append(f"coverage ends {covered_through} - {gap_days} days before reliance on {as_of}; a bridge letter is required")
    elif gap_days > 0:
        findings.append(f"coverage ends {covered_through}, {gap_days} days before reliance on {as_of}")

    # 3. Scope. Security is the common criteria and is the minimum.
    categories = r.get("trust_services_categories") or []
    metrics["trust_services_categories"] = categories
    if "Security" not in categories:
        findings.append("report does not cover the Security category")

    # 4. Subservice organisations. A carve-out means those controls were NOT tested here.
    carved = [s["name"] for s in r.get("subservice_organizations", [])
              if s.get("method") == "carve-out" and not s.get("separate_report_obtained")]
    metrics["carved_out_without_report"] = carved
    if carved:
        findings.append(f"subservice organisations carved out with no separate report obtained: {carved}")

    # 5. CUECs. The vendor's controls only work if we operate ours - this is the line most
    #    often skipped when a report is filed as 'received, clean'.
    unmet = [c["id"] for c in r.get("complementary_user_entity_controls", []) if not c.get("met_by_us")]
    metrics["cuecs_total"] = len(r.get("complementary_user_entity_controls", []))
    metrics["cuecs_unmet"] = unmet
    if unmet:
        findings.append(f"complementary user entity controls not met by us: {unmet}")

    # 6. Testing exceptions recorded in Section IV.
    exceptions = r.get("testing_exceptions", [])
    high = [e["criteria"] for e in exceptions if e.get("severity") in ("high", "critical")]
    metrics["testing_exceptions"] = [e["criteria"] for e in exceptions]
    if exceptions:
        findings.append(f"{len(exceptions)} testing exception(s) recorded: {metrics['testing_exceptions']}")

    blocking = opinion != "unqualified" or gap_days > 90 or bool(carved) or bool(unmet) or bool(high)
    status = "PASS" if not findings else ("FAIL" if blocking else "WARN")
    verdict = ("supports reliance" if status == "PASS" else
               "does not support reliance without remediation" if status == "FAIL" else
               "supports reliance with qualifications")
    detail = f"{r.get('vendor')}: {verdict}. " + ("; ".join(findings) if findings else
             f"Unqualified opinion, coverage through {covered_through}, all {metrics['cuecs_total']} CUECs met, no exceptions.")
    return _result(controls, status, evidence_file, detail) | {"metrics": metrics, "reliance": verdict}


@tool
def check_sast_scan(evidence_file: str) -> dict:
    """Assess a static application security testing result: findings open past the
    remediation SLA for their severity, suppressions with no approver or no expiry, and
    whether the scan is recent. Governs secure development and flaw remediation
    (NIST 800-53 SA-11, SI-2, RA-5; SOC 2 CC7.1; ISO 27001 A.8.25, A.8.28)."""
    controls = ["NIST 800-53 SA-11", "NIST 800-53 SI-2", "SOC 2 CC7.1", "ISO 27001 A.8.28"]
    try:
        r = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    if r.get("evidence_type") != "sast_scan":
        return _result(controls, "ERROR", evidence_file, "Not a SAST scan result.")

    issues, metrics = [], {"tool": r.get("tool"), "scan_date": r.get("scan_date"), "commit": r.get("commit")}
    findings = r.get("findings", [])

    overdue = []
    for f in findings:
        if f.get("status") != "open":
            continue
        age = (TODAY - date.fromisoformat(f["first_detected"])).days
        sla = SLA_DAYS.get(f.get("severity"), 180)
        if age > sla:
            overdue.append(f"{f['id']} {f['cwe']} ({f['severity']}) open {age}d, SLA {sla}d, at {f['location']}")
    metrics["open_findings"] = [f["id"] for f in findings if f.get("status") == "open"]
    metrics["overdue"] = [o.split()[0] for o in overdue]
    if overdue:
        issues.append("past remediation SLA: " + "; ".join(overdue))

    # A suppression is a risk acceptance. Without an owner and an expiry it is neither
    # attributable nor revisited, which is how findings disappear rather than get fixed.
    bad_suppressions = []
    for f in findings:
        if f.get("status") != "suppressed":
            continue
        sup = f.get("suppression") or {}
        missing = [k for k in ("approved_by", "expires") if not sup.get(k)]
        if missing:
            bad_suppressions.append(f"{f['id']} ({f['severity']}) missing {missing}")
    metrics["unjustified_suppressions"] = [b.split()[0] for b in bad_suppressions]
    if bad_suppressions:
        issues.append("suppressed without approver or expiry: " + "; ".join(bad_suppressions))

    scan_age = (TODAY - date.fromisoformat(r["scan_date"])).days
    metrics["scan_age_days"] = scan_age
    if scan_age < 0:
        issues.append(f"scan is dated {r['scan_date']}, after the audit date {TODAY} - evidence cannot be relied on")
    elif scan_age > 30:
        issues.append(f"scan is {scan_age} days old")

    status = "PASS" if not issues else ("FAIL" if overdue or bad_suppressions else "WARN")
    detail = (f"{r.get('service')} @ {r.get('commit')}: " +
              ("; ".join(issues) if issues else
               f"{len(findings)} finding(s), none open past SLA, suppressions justified, scan {scan_age}d old."))
    return _result(controls, status, evidence_file, detail) | {"metrics": metrics}


@tool
def check_dependency_scan(evidence_file: str) -> dict:
    """Assess a software composition analysis result: dependencies with known
    vulnerabilities where a fix is available, packages that do not exist on the registry
    (a hallucinated or typosquatted dependency), and unpinned versions. Governs supply
    chain and flaw remediation (NIST 800-53 SR-3, SR-11, SI-2, RA-5; SOC 2 CC7.1;
    ISO 27001 A.8.8, A.8.30)."""
    controls = ["NIST 800-53 SR-3", "NIST 800-53 SI-2", "SOC 2 CC7.1", "ISO 27001 A.8.8"]
    try:
        r = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    if r.get("evidence_type") != "dependency_scan":
        return _result(controls, "ERROR", evidence_file, "Not a dependency scan result.")

    issues, metrics = [], {"tool": r.get("tool"), "scan_date": r.get("scan_date"), "manifest": r.get("manifest")}
    packages = r.get("packages", [])

    # A dependency the registry has never heard of is not a missing package; it is an
    # invented one. Publish that name and every build that resolves it runs your code.
    phantom = [p["name"] for p in packages if p.get("registry_status") == "not_found"]
    metrics["nonexistent_packages"] = phantom
    if phantom:
        issues.append(f"declared dependencies that do not exist on the registry: {phantom} - "
                      "a hallucinated or typosquatted name is a supply-chain foothold")

    fixable, unfixable = [], []
    for p in packages:
        for v in p.get("vulnerabilities", []):
            entry = f"{p['name']} {p['version']} {v['id']} ({v['severity']}, CVSS {v.get('cvss')})"
            (fixable if v.get("fixed_version") else unfixable).append(
                entry + (f" -> {v['fixed_version']}" if v.get("fixed_version") else " - no fix published"))
    metrics["vulnerable_with_fix"] = len(fixable)
    metrics["vulnerable_no_fix"] = len(unfixable)
    if fixable:
        issues.append("known vulnerabilities with a fix available: " + "; ".join(fixable))
    if unfixable:
        issues.append("known vulnerabilities with no fix published: " + "; ".join(unfixable))

    unpinned = [p["name"] for p in packages if not p.get("pinned")]
    metrics["unpinned"] = unpinned
    if unpinned:
        issues.append(f"unpinned versions: {unpinned}")

    blocking = bool(phantom) or bool(fixable)
    status = "PASS" if not issues else ("FAIL" if blocking else "WARN")
    detail = (f"{r.get('service')} @ {r.get('commit')}: " +
              ("; ".join(issues) if issues else f"{len(packages)} dependencies, all resolvable, pinned and clean."))
    return _result(controls, status, evidence_file, detail) | {"metrics": metrics}


@tool
def check_change_management(evidence_file: str) -> dict:
    """Assess a production change record: whether the change was authorised, whether the
    approver was someone other than its author, whether branch protection held, whether the
    security gates ran, and whether commits were signed. Governs change management and
    separation of duties (SOC 2 CC8.1; NIST 800-53 CM-3, CM-5, AC-5; ISO 27001 A.8.32)."""
    controls = ["SOC 2 CC8.1", "NIST 800-53 CM-3", "NIST 800-53 AC-5", "ISO 27001 A.8.32"]
    try:
        r = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    if r.get("evidence_type") != "change_record":
        return _result(controls, "ERROR", evidence_file, "Not a change record.")

    issues, metrics = [], {"release": r.get("release"), "environment": r.get("environment"),
                           "deployed_at": r.get("deployed_at"), "commit": r.get("commit"),
                           # the scans of this release, so they are not guessed from file names
                           "release_evidence": r.get("artifacts") or {},
                           "author": r.get("author"), "deployed_by": r.get("deployed_by")}
    approvers = [a.get("approver") for a in r.get("approvals", [])]
    metrics["approvers"] = approvers

    if not approvers:
        issues.append("deployed to production with no recorded approval")
    elif r.get("author") in approvers:
        issues.append(f"self-approved: {r['author']} both authored and approved the change")

    bp = r.get("branch_protection") or {}
    metrics["branch_protection_bypassed"] = bool(bp.get("bypassed"))
    if bp.get("bypassed"):
        issues.append(f"branch protection bypassed by {bp.get('bypassed_by')} "
                      f"({bp.get('bypass_reason') or 'no reason recorded'})")

    gates = r.get("gates") or {}
    skipped = [g for g, v in gates.items() if v in ("skipped", "failed")]
    metrics["gates"] = gates
    metrics["gates_not_passed"] = skipped
    if skipped:
        issues.append(f"security gates not passed before deploy: {skipped}")

    if not r.get("change_ticket"):
        issues.append("no change ticket recorded")
    if not r.get("signed_commits"):
        issues.append("commits are not signed")

    # An automated actor deploying its own change is the agentic form of the same control
    # failure, and is why an irreversible agent action needs a human gate.
    if r.get("author") == r.get("deployed_by") and not approvers:
        issues.append(f"{r['author']} authored, approved and deployed its own change unattended")

    blocking = not approvers or r.get("author") in approvers or bool(bp.get("bypassed")) or bool(skipped)
    status = "PASS" if not issues else ("FAIL" if blocking else "WARN")
    detail = (f"{r.get('service')} release {r.get('release')} to {r.get('environment')}: " +
              ("; ".join(issues) if issues else
               f"approved by {approvers}, branch protection held, all gates passed, commits signed, ticket {r.get('change_ticket')}."))
    return _result(controls, status, evidence_file, detail) | {"metrics": metrics}


def _policy_files() -> list[str]:
    return sorted(f.name for f in EVIDENCE_DIR.glob("policy_*.json") if "_remediated" not in f.name)


@tool
def check_policy_governance(evidence_file: str) -> dict:
    """Assess whether a policy document is governed: formally approved, owned, versioned,
    in force, and reviewed within its own stated cadence. This checks the document's
    standing, not whether its text is adequate - adequacy is a judgement, and
    Controls_Framework_Expert is the worker that reasons about control text.
    Governs policy management (SOC 2 CC1.4, NIST 800-53 PM-1, ISO 27001 A.5.1)."""
    controls = ["SOC 2 CC1.4", "NIST 800-53 PM-1", "ISO 27001 A.5.1"]
    try:
        r = json.loads(_resolve_evidence(evidence_file).read_text())
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file, str(exc))
    if r.get("evidence_type") != "policy_document":
        return _result(controls, "ERROR", evidence_file, "Not a policy document.")

    issues = []
    metrics = {"policy_id": r.get("policy_id"), "version": r.get("version"), "owner": r.get("owner")}

    # An unapproved policy is a draft, whatever it is called and however long it has been in use.
    if not r.get("approved_by"):
        issues.append("no approver recorded - the policy has never been formally approved")
    metrics["approved_by"] = r.get("approved_by")

    if not r.get("owner"):
        issues.append("no accountable owner recorded")

    cadence = r.get("review_cadence_months")
    last = r.get("last_reviewed")
    if cadence and last:
        due = date.fromisoformat(last) + timedelta(days=int(cadence) * 30)
        overdue = (TODAY - due).days
        metrics.update(last_reviewed=last, review_due=due.isoformat(), days_overdue=max(overdue, 0))
        if overdue > 0:
            issues.append(f"review overdue by {overdue} days - due {due}, last reviewed {last}")
    else:
        issues.append("no review cadence or no recorded review date")

    # An expired exception is an accepted risk nobody re-accepted.
    expired = [e["id"] for e in r.get("exceptions", [])
               if e.get("expires") and date.fromisoformat(e["expires"]) < TODAY]
    metrics["expired_exceptions"] = expired
    if expired:
        issues.append(f"exceptions past their expiry and still recorded: {expired}")

    status = "PASS" if not issues else "FAIL"
    detail = (f"{r.get('policy_id')} {r.get('title')} v{r.get('version')}: " +
              ("; ".join(issues) if issues else
               f"approved by {r.get('approved_by')}, reviewed {last}, no expired exceptions."))
    return _result(controls, status, evidence_file, detail) | {"metrics": metrics}


@tool
def check_policy_coverage(evidence_file: str = "") -> dict:
    """Compare the controls the organisation is assessed against with the controls its
    policies claim to address. Pass an evidence_file for one policy's coverage and any
    control it claims that is not in the catalogue; pass nothing for the organisation-wide
    gap - controls in the catalogue that no policy addresses at all. A claim of coverage is
    not evidence of adequacy; it establishes only that some policy takes the control on."""
    controls = ["SOC 2 CC1.4", "NIST 800-53 PM-1", "ISO 27001 A.5.1"]
    try:
        conn = sqlite3.connect(f"file:{FINDINGS_DB_PATH}?mode=ro", uri=True)
        catalogue = {row[0]: (row[1], row[2]) for row in
                     conn.execute("SELECT control_id, framework, title FROM controls")}
        conn.close()
    except Exception as exc:
        return _result(controls, "ERROR", evidence_file or "catalogue", str(exc))

    if evidence_file:
        try:
            r = json.loads(_resolve_evidence(evidence_file).read_text())
        except Exception as exc:
            return _result(controls, "ERROR", evidence_file, str(exc))
        if r.get("evidence_type") != "policy_document":
            return _result(controls, "ERROR", evidence_file, "Not a policy document.")
        claimed = list(r.get("controls_addressed", []))
        in_catalogue = [c for c in claimed if c in catalogue]
        stale = [c for c in claimed if c not in catalogue]
        metrics = {"policy_id": r.get("policy_id"), "claimed": claimed,
                   "in_catalogue": in_catalogue, "not_in_catalogue": stale,
                   "clauses": len(r.get("clauses", []))}
        issues = []
        if stale:
            issues.append(f"claims controls that are not in the catalogue: {stale}")
        if not in_catalogue:
            issues.append("claims no control that the organisation is assessed against")
        status = "PASS" if not issues else "WARN"
        detail = (f"{r.get('policy_id')}: addresses {len(in_catalogue)} of {len(catalogue)} "
                  f"catalogue controls ({', '.join(in_catalogue)})"
                  + ("; " + "; ".join(issues) if issues else "."))
        return _result(controls, status, evidence_file, detail) | {"metrics": metrics}

    # Organisation-wide: which catalogue controls does no policy take on?
    covered, per_policy = {}, {}
    for name in _policy_files():
        try:
            pol = json.loads(_resolve_evidence(name).read_text())
        except Exception:  # noqa: S112 - an unreadable policy file is skipped, as before
            continue
        claims = [c for c in pol.get("controls_addressed", []) if c in catalogue]
        per_policy[pol.get("policy_id", name)] = claims
        for c in claims:
            covered.setdefault(c, []).append(pol.get("policy_id", name))

    uncovered = sorted(c for c in catalogue if c not in covered)
    by_framework = {}
    for c in uncovered:
        by_framework.setdefault(catalogue[c][0], []).append(c)
    metrics = {"catalogue_size": len(catalogue), "covered": len(covered),
               "uncovered": uncovered, "uncovered_by_framework": by_framework,
               "policies_reviewed": per_policy}
    status = "PASS" if not uncovered else "FAIL"
    detail = (f"{len(covered)} of {len(catalogue)} catalogue controls are addressed by a policy. "
              + ("No policy addresses: " + "; ".join(
                    f"{fw} {cs}" for fw, cs in sorted(by_framework.items())) if uncovered
                 else "Every catalogue control is addressed."))
    return _result(controls, status, "policy set vs control catalogue", detail) | {"metrics": metrics}


VALIDATOR_TOOLS = [
    list_evidence_files,
    check_iam_least_privilege,
    check_ssh_hardening,
    check_tls_configuration,
    check_agent_manifest,
    check_vulnerability_sla,
    check_vendor_soc2_report,
    check_sast_scan,
    check_dependency_scan,
    check_change_management,
    check_policy_governance,
    check_policy_coverage,
    verify_remediation,
]

SYSTEM_PROMPT = (
    "You are a Control Validator. You verify whether security and AI-governance controls "
    "are implemented by running the available checks against evidence files. Rules:\n"
    "1. Take file names from the EVIDENCE FILES list below, matching the user's words to the "
    "   descriptions. Never guess a name or ask the user for one. If nothing listed fits, "
    "   call list_evidence_files once; if nothing there fits either, say that no such evidence "
    "   is held. Where a file has an 'after the fix' version, assess the "
    "   original and mention that the later version exists; use the later one when the user asks "
    "   for it or asks whether something was fixed.\n"
    "2. Only report PASS/FAIL results that came from a tool. Never guess.\n"
    "3. Several checks across several files: a table, one row per check - evidence | "
    "   controls | status | short phrase. One subject assessed on several dimensions (a "
    "   vendor report, a policy, a system): a report with a section per dimension, because "
    "   those dimensions need sentences and sentences do not belong in table cells. Either "
    "   way it is the answer, not a log of your activity - the run log is appended for you.\n"
    "4. To confirm a fix landed, call verify_remediation with the finding_id and, for checks "
    "   that read a file, that system's 'after the fix' file, or its only file if there is no "
    "   such version. Say which file you used. If it reports that evidence is needed and none "
    "   is listed for that system, say the fix cannot be verified. Never "
    "   close a finding on the basis of a description of the fix.\n"
    "5. A SOC 2 report is evidence about a vendor, not a control framework. Assess it with "
"   check_vendor_soc2_report and report the reliance verdict, not just PASS/FAIL.\n"
"6. A policy check establishes that a document is governed and which controls it claims. "
"   The control catalogue is the findings database's list of controls we are assessed "
"   against, so check_policy_coverage alone answers whether a claimed control is assessed. "
"   Whether its text actually satisfies a control is a judgement, not a check - say so, and "
"   defer that reasoning to Controls_Framework_Expert rather than asserting it yourself.\n"
"7. To review a release, check its change record, then every scan listed in that record's "
"   release_evidence. If several releases exist and none was named, the last one is the one "
"   with the latest deployed_at.\n"
"8. If no check applies to the request, say so and list what you can check."
    + STATUS_FORMAT
)


def evidence_list(policy: Policy) -> str:
    """The declared evidence files that exist, for the prompt."""
    lines = [f"- {name}: {what}" for name, what in policy.evidence_catalogue.items()
             if (EVIDENCE_DIR / name).is_file()]
    return "\n\nEVIDENCE FILES\n" + "\n".join(lines or ["(none held)"])


def create_control_validator(llm, policy=None, audit=None):
    """Tool-calling loop through the harness: policy check -> hygiene -> execute -> audit."""
    policy = policy or Policy.load()
    return create_tool_worker(llm, VALIDATOR_TOOLS, SYSTEM_PROMPT + evidence_list(policy), worker_name="Control_Validator",
                              policy=policy, audit=audit)
