"""A turn must survive a rerun.

Everything painted while the graph streams lives only in that script run. Any widget - the
approval checkbox, the example dropdown, a download button - reruns the script and repaints
the page from the top. Before the turn was recorded, that silently wiped the answer and the
supervisor's routing off the screen, and no test caught it because the app still loaded
without an exception. These tests pin the repaint instead.

They drive ui_stream directly rather than app.py, so they need no API key.
"""

from streamlit.testing.v1 import AppTest

TURN = {
    "prompt": "Validate the code review agent manifest.",
    "answers": [
        ("Control_Validator", "## Manifest validation\n**FAIL** - the manifest grants merge rights."),
        ("Remediation_Writer", "## Draft ticket\n**One ticket** for the merge permission."),
    ],
    "routes": [
        {"step": 1, "routed to": "Control_Validator", "why": "The request names an evidence file."},
        {"step": 2, "routed to": "FINISH", "why": "The check has been reported."},
    ],
    "evidence": [{"worker": "Control_Validator", "action": "check_agent_manifest",
                  "input": "filename=manifest_code_review_agent.json", "status": "FAIL",
                  "result": "agent may merge without human approval"}],
    "summary": "Done in 9.1s",
    "chart_json": "",
}

SCRIPT = """
import streamlit as st
from ui_stream import LAST_TURN, render_turn
st.session_state.setdefault(LAST_TURN, %r)
st.button("rerun me")
render_turn(st.session_state[LAST_TURN])
"""


def run(turn=TURN):
    return AppTest.from_string(SCRIPT % turn, default_timeout=60).run()


def test_every_worker_reply_is_on_screen():
    at = run()
    assert at.exception == []
    bubbles = [m.markdown[0].value for m in at.chat_message if m.markdown]
    assert bubbles[0] == TURN["prompt"]                      # the question
    assert "Manifest validation" in bubbles[1]               # Control_Validator
    assert "Draft ticket" in bubbles[2]                      # Remediation_Writer


def test_the_supervisor_routing_is_a_table_not_a_collapsed_status():
    at = run()
    routing = at.dataframe[0].value
    assert list(routing.columns) == ["step", "routed to", "why"]
    assert list(routing["routed to"]) == ["Control_Validator", "FINISH"]


def test_the_evidence_log_is_the_last_table():
    at = run()
    assert list(at.dataframe[-1].value.columns) == ["worker", "action", "input", "status", "result"]
    assert at.dataframe[-1].value["status"][0] == "FAIL"


def test_a_widget_rerun_does_not_wipe_the_answer():
    at = run()
    before = [m.markdown[0].value for m in at.chat_message if m.markdown]
    at.button[0].click().run()
    assert at.exception == []
    assert [m.markdown[0].value for m in at.chat_message if m.markdown] == before
    assert len(at.dataframe) == 2


def test_a_turn_that_executed_nothing_says_so_rather_than_showing_an_empty_table():
    at = run(dict(TURN, evidence=[]))
    assert len(at.dataframe) == 1                            # routing only
    assert any("Nothing was executed this turn" in c.value for c in at.caption)
