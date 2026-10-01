"""Assessing a vendor SOC 2 report for reliance - deterministic, no model involved.

A SOC 2 report is not a control framework; it is evidence about a third party. The
judgement a compliance function actually makes on receiving one is whether it supports
reliance, and that turns on six things at once: the opinion, the period, the scope, the
subservice organisations, the complementary user entity controls, and the exceptions.
"""
from datetime import date

from agents.control_validator import check_vendor_soc2_report as check

NORTHWIND = "vendor_soc2_northwind_cloud.json"
ATLAS = "vendor_soc2_atlas_identity.json"


def test_a_qualified_stale_report_does_not_support_reliance():
    r = check.invoke({"evidence_file": NORTHWIND})
    assert r["status"] == "FAIL"
    assert r["reliance"] == "does not support reliance without remediation"


def test_every_reliance_dimension_is_reported_not_just_the_first():
    """A report can fail for several independent reasons; reporting only the opinion
    would hide the CUECs, which is the line most often skipped."""
    m = check.invoke({"evidence_file": NORTHWIND})["metrics"]
    assert m["opinion"] == "qualified"
    assert m["gap_days"] == 349
    assert m["carved_out_without_report"] == ["Pinnacle Data Centers, LLC"]
    assert m["cuecs_unmet"] == ["CUEC-02", "CUEC-04"]
    assert m["testing_exceptions"] == ["CC6.2", "CC7.2"]


def test_unmet_cuecs_are_named_so_they_can_be_assigned():
    detail = check.invoke({"evidence_file": NORTHWIND})["detail"]
    assert "CUEC-02" in detail and "CUEC-04" in detail


def test_a_carve_out_without_its_own_report_is_a_gap_in_assurance():
    """Carve-out means the subservice organisation's controls were not tested. Without
    that organisation's own report, the chain of assurance has a hole in it."""
    assert "Pinnacle" in check.invoke({"evidence_file": NORTHWIND})["detail"]


def test_a_clean_report_still_warns_while_the_bridge_letter_has_lapsed():
    r = check.invoke({"evidence_file": ATLAS})
    assert r["status"] == "WARN"
    assert r["metrics"]["gap_days"] == 14


def test_a_clean_report_inside_its_coverage_supports_reliance():
    r = check.invoke({"evidence_file": ATLAS, "reliance_date": "2026-08-15"})
    assert r["status"] == "PASS"
    assert r["reliance"] == "supports reliance"


def test_the_bridge_letter_extends_coverage_beyond_the_period_end():
    """Without the bridge letter Atlas would be 76 days past its period end; with it, 14."""
    m = check.invoke({"evidence_file": ATLAS})["metrics"]
    assert m["period"].endswith("2026-06-30")
    assert m["bridge_letter_through"] == "2026-08-31"
    assert m["gap_days"] < (date(2026, 9, 14) - date(2026, 6, 30)).days


def test_reliance_ages_out_as_the_reliance_date_moves():
    """The same report stops supporting reliance once the gap exceeds 90 days."""
    assert check.invoke({"evidence_file": ATLAS, "reliance_date": "2026-10-01"})["status"] == "WARN"
    assert check.invoke({"evidence_file": ATLAS, "reliance_date": "2027-03-01"})["status"] == "FAIL"


def test_it_refuses_evidence_that_is_not_a_soc2_report():
    assert check.invoke({"evidence_file": "sshd_config_bastion"})["status"] == "ERROR"


def test_it_cites_the_attestation_standard_not_just_the_criteria():
    """The question 'can we rely on this report' is governed by the attestation standard."""
    assert "SSAE 18 AT-C Section 205" in check.invoke({"evidence_file": ATLAS})["control_ids"]
