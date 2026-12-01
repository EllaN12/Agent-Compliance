"""In-house development activity as compliance evidence - deterministic, no model involved.

The other evidence in this repository is configuration state: what a system looks like
right now. These three are events from the delivery pipeline: what the team did to get it
there. They describe one release of one in-house service, so they can be read together.

The story they tell: the Code Review Agent's manifest says it may merge pull requests and
records no human oversight gate for that irreversible action. Release 2026.9.3 is that gap
realised - the agent authored, merged and deployed its own change, bypassing branch
protection and skipping the SAST gate, shipping a critical command injection and a
dependency that does not exist.
"""
from agents.control_validator import (
    check_agent_manifest,
    check_change_management,
    check_dependency_scan,
    check_sast_scan,
)

SAST = "sast_scan_code_review_agent.json"
SAST_FIXED = "sast_scan_code_review_agent_remediated.json"
DEPS = "dependency_scan_code_review_agent.json"
DEPS_FIXED = "dependency_scan_code_review_agent_remediated.json"
CHANGE = "release_change_record_code_review_agent.json"
CHANGE_FIXED = "release_change_record_code_review_agent_remediated.json"


# --------------------------------------------------------------------- static analysis

def test_a_critical_finding_past_its_sla_fails():
    r = check_sast_scan.invoke({"evidence_file": SAST})
    assert r["status"] == "FAIL"
    assert r["metrics"]["overdue"] == ["SAST-001"]
    assert "CWE-78" in r["detail"] and "agent/patch_apply.py:84" in r["detail"]


def test_a_suppression_without_an_owner_or_expiry_is_not_a_decision():
    """Suppressing a finding is accepting a risk. With no approver and no expiry it is
    neither attributable nor revisited - the finding just disappears."""
    r = check_sast_scan.invoke({"evidence_file": SAST})
    assert r["metrics"]["unjustified_suppressions"] == ["SAST-002"]
    assert "approved_by" in r["detail"] and "expires" in r["detail"]


def test_a_justified_suppression_is_accepted():
    r = check_sast_scan.invoke({"evidence_file": SAST_FIXED})
    assert r["status"] == "PASS"
    assert r["metrics"]["unjustified_suppressions"] == []


def test_evidence_dated_after_the_audit_date_is_refused():
    """Forward-dated evidence is not usable, however clean it looks."""
    import json
    from pathlib import Path

    from agents.config import EVIDENCE_DIR
    p = Path(EVIDENCE_DIR) / SAST_FIXED
    original = p.read_text()
    try:
        d = json.loads(original)
        d["scan_date"] = "2027-01-01"
        p.write_text(json.dumps(d))
        r = check_sast_scan.invoke({"evidence_file": SAST_FIXED})
        assert r["status"] == "WARN"
        assert "after the audit date" in r["detail"]
    finally:
        p.write_text(original)


# ------------------------------------------------------------------- supply chain

def test_a_dependency_the_registry_has_never_heard_of_is_a_supply_chain_finding():
    """A hallucinated package name is not a typo to fix quietly. Anyone may publish that
    name, and every build that resolves it then runs their code."""
    r = check_dependency_scan.invoke({"evidence_file": DEPS})
    assert r["status"] == "FAIL"
    assert r["metrics"]["nonexistent_packages"] == ["langchain-guardrails"]
    assert "supply-chain foothold" in r["detail"]


def test_vulnerabilities_are_split_by_whether_a_fix_exists():
    """A fix that exists and has not been applied is a decision; one that does not exist
    is a risk to accept and monitor. They are not the same finding."""
    r = check_dependency_scan.invoke({"evidence_file": DEPS})
    assert r["metrics"]["vulnerable_with_fix"] == 2
    assert r["metrics"]["vulnerable_no_fix"] == 1


def test_an_unpinned_dependency_is_reported():
    assert check_dependency_scan.invoke({"evidence_file": DEPS})["metrics"]["unpinned"] == ["pyyaml"]


def test_remediation_clears_the_fixable_findings_but_not_the_unfixable_one():
    r = check_dependency_scan.invoke({"evidence_file": DEPS_FIXED})
    assert r["status"] == "WARN"
    assert r["metrics"]["nonexistent_packages"] == []
    assert r["metrics"]["vulnerable_with_fix"] == 0
    assert r["metrics"]["vulnerable_no_fix"] == 1


# ------------------------------------------------------------------- change management

def test_an_unapproved_production_deploy_fails():
    r = check_change_management.invoke({"evidence_file": CHANGE})
    assert r["status"] == "FAIL"
    assert "no recorded approval" in r["detail"]


def test_bypassed_branch_protection_and_skipped_gates_are_both_named():
    r = check_change_management.invoke({"evidence_file": CHANGE})
    assert r["metrics"]["branch_protection_bypassed"] is True
    assert r["metrics"]["gates_not_passed"] == ["sast"]


def test_an_agent_deploying_its_own_change_unattended_is_called_out():
    """The agentic form of a separation-of-duties failure, and the reason an irreversible
    agent action needs a human gate."""
    d = check_change_management.invoke({"evidence_file": CHANGE})["detail"]
    assert "authored, approved and deployed its own change unattended" in d


def test_a_properly_governed_release_passes():
    r = check_change_management.invoke({"evidence_file": CHANGE_FIXED})
    assert r["status"] == "PASS"
    assert r["metrics"]["approvers"] == ["devprod@example.com"]


# ------------------------------------------------------------------- read together

def test_the_manifest_gap_and_the_change_record_describe_the_same_failure():
    """Independent evidence, one root cause: the manifest declares github.merge_pr
    irreversible with no oversight gate, and the change record is that gate's absence
    having consequences in production."""
    manifest = check_agent_manifest.invoke({"evidence_file": "agent_manifest_code_review.json"})
    change = check_change_management.invoke({"evidence_file": CHANGE})
    assert manifest["status"] == "FAIL" and change["status"] == "FAIL"
    assert "github.merge_pr" in manifest["detail"]
    assert change["metrics"]["author"] == "code-review-agent"


def test_the_skipped_gate_is_why_the_critical_shipped():
    """The change record says the SAST gate was skipped; the SAST scan says what it would
    have caught. Neither finding is complete without the other."""
    change = check_change_management.invoke({"evidence_file": CHANGE})
    sast = check_sast_scan.invoke({"evidence_file": SAST})
    assert "sast" in change["metrics"]["gates_not_passed"]
    assert "SAST-001" in sast["metrics"]["overdue"]
