"""The evidence log is built from the audit trail, never from what a model said.

workpaper.py is kept byte-identical across both team repositories, so this file pins the
whole contract in each of them - including span kinds that only one team can currently
produce. That is deliberate: it is what makes the module safe to copy.
"""

import json
import re

from workpaper import build_workpaper, evidence_rows, evidence_table_md


class FakeAudit:
    def __init__(self, spans):
        self._spans = spans

    def read(self, thread_id=None):
        return list(self._spans)


TOOL_SPAN = {
    "span": "tool", "worker": "Control_Validator", "tool": "check_ssh_hardening",
    "args": {"filename": "sshd_config_bastion.json"}, "status": "FAIL",
    "result": '{"status": "FAIL", "detail": "PermitRootLogin yes"}',
}


def test_a_model_call_is_not_evidence():
    """A model span means the team thought about something, not that anything ran."""
    spans = [
        {"span": "route", "worker": "supervisor", "next": "Control_Validator", "reason": "x"},
        {"span": "model", "worker": "Control_Validator", "input_tokens": 100, "output_tokens": 20},
    ]
    assert evidence_rows(spans) == []


def test_tool_span_carries_the_status_the_check_returned():
    row, = evidence_rows([TOOL_SPAN])
    assert row["worker"] == "Control_Validator"
    assert row["action"] == "check_ssh_hardening"
    assert row["input"] == "filename=sshd_config_bastion.json"
    assert row["status"] == "FAIL"
    assert "PermitRootLogin yes" in row["result"]


def test_denied_and_awaiting_approval_are_logged_not_hidden():
    """A blocked call is the most important row in the log: the model may narrate that it
    filed a ticket, and this is what shows it did not."""
    spans = [
        dict(TOOL_SPAN, tool="create_jira_ticket", status="awaiting_approval", result=None),
        dict(TOOL_SPAN, tool="create_jira_ticket", status="denied", result=None),
    ]
    assert [r["status"] for r in evidence_rows(spans)] == ["awaiting_approval", "denied"]


def test_sql_worker_span_becomes_a_query_row():
    spans = [{"span": "worker", "worker": "Compliance_Posture_Analyst",
              "sql": "SELECT owner_team,\n  COUNT(*)\nFROM findings", "error": None}]
    row, = evidence_rows(spans)
    assert row["action"] == "sql_query"
    assert row["input"] == "SELECT owner_team, COUNT(*) FROM findings"   # collapsed to one line
    assert row["status"] == "ok"


def test_a_failed_query_is_logged_as_an_error():
    spans = [{"span": "worker", "worker": "Compliance_Posture_Analyst",
              "sql": "SELECT * FROM nope", "error": "SQL error: no such table: nope"}]
    row, = evidence_rows(spans)
    assert row["status"] == "error"
    assert "no such table" in row["result"]


def test_retrieval_span_names_the_passages_the_answer_rests_on():
    spans = [{"span": "worker", "worker": "Controls_Framework_Expert",
              "sources": ["NIST 800-53 AC-6", "ISO 27001 A.8.2"]}]
    row, = evidence_rows(spans)
    assert row["action"] == "corpus_retrieval"
    assert "NIST 800-53 AC-6" in row["input"]
    assert row["result"].startswith("2 control passage")


def test_rows_keep_the_order_they_were_executed_in():
    spans = [
        dict(TOOL_SPAN, tool="list_evidence_files"),
        {"span": "model", "worker": "Control_Validator"},
        dict(TOOL_SPAN, tool="check_tls_configuration"),
    ]
    assert [r["action"] for r in evidence_rows(spans)] == [
        "list_evidence_files", "check_tls_configuration"]


def test_a_pipe_in_an_argument_cannot_break_the_table():
    rows = evidence_rows([dict(TOOL_SPAN, args={"q": "a | b"})])
    body = evidence_table_md(rows)[-1]
    assert r"a \| b" in body
    # The escaped pipe still is a "|" character, so count only the unescaped ones: 6 columns
    # means exactly 7 cell delimiters, and the argument must not have added an eighth.
    assert len(re.findall(r"(?<!\\)\|", body)) == 7


def test_workpaper_says_plainly_when_nothing_ran():
    paper = build_workpaper("T", "t1", [], FakeAudit([]), model="m", effort="medium", env="dev")
    assert "Nothing was executed in this engagement" in paper


def test_workpaper_evidence_log_reports_what_the_check_returned():
    paper = build_workpaper("T", "t1", [], FakeAudit([TOOL_SPAN]),
                            model="m", effort="medium", env="dev")
    assert "`check_ssh_hardening`" in paper
    assert "**FAIL**" in paper


def test_the_log_is_the_trail_not_the_narration():
    """The model claims a PASS; the trail recorded a FAIL. The workpaper carries the FAIL."""
    from langchain_core.messages import AIMessage
    narration = AIMessage(content="**PASS** - the bastion is hardened.", name="Control_Validator")
    paper = build_workpaper("T", "t1", [narration], FakeAudit([TOOL_SPAN]),
                            model="m", effort="medium", env="dev")
    evidence = paper.split("## Evidence log", 1)[1]
    assert "**FAIL**" in evidence
    assert "PASS" not in evidence
    assert "the evidence log governs" in paper


def test_rows_are_json_serialisable_for_the_dataframe():
    assert json.loads(json.dumps(evidence_rows([TOOL_SPAN])))
