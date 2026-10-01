"""Policies and procedures as evidence - deterministic, no model involved.

These check two things a compliance function can establish from a document alone: whether
the policy is *governed* (approved, owned, current) and which catalogue controls it
*claims*. Neither establishes that the policy text is adequate. Adequacy is a judgement
about prose against control text, and that belongs to Controls_Framework_Expert - a check
that returned PASS/FAIL on it would be asserting something it cannot know.
"""
from agents.control_validator import check_policy_coverage, check_policy_governance

DRAFT = "policy_access_control.json"
APPROVED = "policy_access_control_remediated.json"
VULN = "policy_vulnerability_management.json"


# ---------------------------------------------------------------- governance

def test_a_policy_nobody_approved_is_a_draft_however_long_it_has_been_in_use():
    r = check_policy_governance.invoke({"evidence_file": DRAFT})
    assert r["status"] == "FAIL"
    assert "never been formally approved" in r["detail"]
    assert r["metrics"]["approved_by"] is None


def test_an_overdue_review_is_reported_with_the_due_date_and_the_lag():
    r = check_policy_governance.invoke({"evidence_file": DRAFT})
    assert r["metrics"]["days_overdue"] > 300
    assert "review overdue by" in r["detail"] and "due 2025-" in r["detail"]


def test_an_expired_exception_is_an_acceptance_nobody_renewed():
    r = check_policy_governance.invoke({"evidence_file": DRAFT})
    assert r["metrics"]["expired_exceptions"] == ["EXC-04"]


def test_an_approved_current_policy_passes():
    r = check_policy_governance.invoke({"evidence_file": APPROVED})
    assert r["status"] == "PASS"
    assert r["metrics"]["expired_exceptions"] == []


def test_it_refuses_evidence_that_is_not_a_policy():
    assert check_policy_governance.invoke(
        {"evidence_file": "sshd_config_bastion"})["status"] == "ERROR"


# ---------------------------------------------------------------- coverage, one policy

def test_a_policy_claiming_a_control_we_are_not_assessed_against_is_flagged():
    """A stale claim inflates apparent coverage. AC-17 is not in the catalogue."""
    r = check_policy_coverage.invoke({"evidence_file": DRAFT})
    assert r["metrics"]["not_in_catalogue"] == ["AC-17"]
    assert r["status"] == "WARN"


def test_coverage_counts_only_catalogue_controls():
    r = check_policy_coverage.invoke({"evidence_file": DRAFT})
    assert set(r["metrics"]["in_catalogue"]) == {"AC-6", "CC6.1", "CC6.6", "SC-8", "A.8.24"}


def test_a_policy_with_no_stale_claims_passes():
    r = check_policy_coverage.invoke({"evidence_file": VULN})
    assert r["status"] == "PASS"
    assert r["metrics"]["not_in_catalogue"] == []


# ---------------------------------------------------------------- coverage, organisation-wide

def test_the_org_wide_gap_names_controls_no_policy_addresses():
    """The finding that matters: the catalogue includes four NIST AI RMF controls and no
    policy takes any of them on. The organisation is assessed against controls it has not
    written down anywhere."""
    r = check_policy_coverage.invoke({})
    assert r["status"] == "FAIL"
    assert r["metrics"]["uncovered"] == ["GOVERN-1.1", "MANAGE-2.2", "MAP-1.1", "MEASURE-2.6"]
    assert list(r["metrics"]["uncovered_by_framework"]) == ["NIST AI RMF"]


def test_the_org_wide_gap_shows_which_policy_covers_what():
    per_policy = check_policy_coverage.invoke({})["metrics"]["policies_reviewed"]
    assert "POL-AC-001" in per_policy and "POL-VM-002" in per_policy
    assert "CC8.1" in per_policy["POL-VM-002"]


def test_remediated_policies_are_excluded_from_the_org_wide_view():
    """Otherwise a policy counts twice and coverage looks better than it is."""
    per_policy = check_policy_coverage.invoke({})["metrics"]["policies_reviewed"]
    assert len(per_policy) == 2
