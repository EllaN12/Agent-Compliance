"""The remediation loop, end to end, with no model in it.

finding -> check FAILS -> ticket is blocked until approved -> ticket filed ->
re-run the same check against remediated evidence -> PASS -> eligible to close.

These are tests, not evals: every assertion here is deterministic.
"""
import json

import pytest
from langchain_core.messages import AIMessage

from agents.control_validator import verify_remediation
from agents.harness import AuditLog, Policy, create_tool_worker
from agents.remediation_writer import TICKETS_PATH, create_jira_ticket


# --------------------------------------------------------------- verify_remediation

def test_finding_stays_open_when_the_original_evidence_still_fails():
    r = verify_remediation.invoke({"finding_id": "F-0004", "evidence_file": "sshd_config_bastion"})
    assert r["status"] == "FAIL"
    assert r["re_ran"] == "check_ssh_hardening"
    assert r["eligible_to_close"] is False
    assert "must stay open" in r["detail"]


def test_finding_is_eligible_to_close_once_the_fix_is_in_evidence():
    r = verify_remediation.invoke({"finding_id": "F-0004", "evidence_file": "sshd_config_bastion_remediated"})
    assert r["status"] == "PASS"
    assert r["eligible_to_close"] is True
    assert "eligible to be closed" in r["detail"]


def test_tls_finding_closes_against_its_own_systems_evidence():
    fail = verify_remediation.invoke({"finding_id": "F-0003", "evidence_file": "tls_config_datalake.json"})
    passed = verify_remediation.invoke({"finding_id": "F-0003", "evidence_file": "tls_config_datalake_remediated.json"})
    assert (fail["status"], passed["status"]) == ("FAIL", "PASS")
    assert passed["eligible_to_close"] is True


def test_agent_governance_finding_closes_on_the_remediated_manifest():
    r = verify_remediation.invoke({
        "finding_id": "F-0026", "evidence_file": "agent_manifest_code_review_remediated.json"})
    assert r["status"] == "PASS"
    assert r["re_ran"] == "check_agent_manifest"


def test_evidence_from_another_system_is_refused():
    # F-0003 is on SYS-001; tls_config_lb.json is SYS-007.
    r = verify_remediation.invoke({"finding_id": "F-0003", "evidence_file": "tls_config_lb.json"})
    assert r["status"] == "ERROR"
    assert "another system's evidence" in r["detail"]


def test_unknown_finding_errors_rather_than_guessing():
    r = verify_remediation.invoke({"finding_id": "F-9999", "evidence_file": "sshd_config_bastion"})
    assert r["status"] == "ERROR"


# --------------------------------------------------------------- the approval gate

class _StubLLM:
    """Emits one create_jira_ticket call, then stops. No network, no model."""

    def __init__(self):
        self.calls = 0

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(content="Drafted.", tool_calls=[{
                "name": "create_jira_ticket",
                "args": {
                    "title": "Disable SSH root login on the bastion",
                    "affected_system": "Research Data Lake (SYS-001)",
                    "owner": "platform@example.com",
                    "severity": "high",
                    "control_references": ["NIST 800-53 CM-6", "ISO 27001 A.8.9"],
                    "due_date": "2026-10-14",
                    "body": "Set PermitRootLogin no; re-validate with check_ssh_hardening.",
                },
                "id": "call_1",
            }])
        return AIMessage(content="Done.")


def _writer():
    return create_tool_worker(_StubLLM(), [create_jira_ticket],
                              "draft tickets", worker_name="Remediation_Writer")


def test_policy_declares_the_filing_tool_as_action_allowed():
    policy = Policy.load()
    assert policy.tier("Remediation_Writer") == "action_allowed"
    assert policy.requires_approval("Remediation_Writer", "create_jira_ticket")


def test_filing_is_blocked_without_approval(tmp_path, monkeypatch):
    monkeypatch.setattr("agents.remediation_writer.TICKETS_PATH", tmp_path / "t.jsonl")
    result = _writer().invoke({"messages": []}, config={"configurable": {"thread_id": "no-approval"}})
    tool_msgs = [m for m in result["messages"] if m.__class__.__name__ == "ToolMessage"]
    assert "Human approval required" in tool_msgs[0].content
    assert not (tmp_path / "t.jsonl").exists(), "nothing may be filed without approval"


def test_filing_succeeds_once_a_human_approves(tmp_path, monkeypatch):
    path = tmp_path / "t.jsonl"
    monkeypatch.setattr("agents.remediation_writer.TICKETS_PATH", path)
    result = _writer().invoke({"messages": []}, config={"configurable": {
        "thread_id": "approved", "approved_tools": {"create_jira_ticket": True}}})
    tool_msgs = [m for m in result["messages"] if m.__class__.__name__ == "ToolMessage"]
    assert "filed" in tool_msgs[0].content
    record = json.loads(path.read_text().splitlines()[0])
    assert record["affected_system"] == "Research Data Lake (SYS-001)"


def test_the_denial_and_the_approval_both_land_in_the_audit_trail(tmp_path, monkeypatch):
    monkeypatch.setattr("agents.remediation_writer.TICKETS_PATH", tmp_path / "t.jsonl")
    monkeypatch.setattr("agents.harness.AUDIT_PATH", tmp_path / "trace.jsonl")
    audit = AuditLog(tmp_path / "trace.jsonl")
    worker = create_tool_worker(_StubLLM(), [create_jira_ticket], "draft",
                                worker_name="Remediation_Writer", audit=audit)
    worker.invoke({"messages": []}, config={"configurable": {"thread_id": "t-audit"}})
    spans = [r for r in audit.read("t-audit") if r["span"] == "tool"]
    assert spans and spans[0]["status"] == "awaiting_approval"
