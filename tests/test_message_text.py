"""A worker's reply must leave the worker as text.

With adaptive thinking on, a final reply is a list of content blocks. Before this was
handled, a Remediation_Writer turn put the Python repr of that list on screen - the base64
thinking signature and all - and the same repr into the exported workpaper, which is a
document an auditor reads.
"""

from langchain_core.messages import AIMessage

from agents.harness import text_of


def test_a_plain_string_reply_is_unchanged():
    assert text_of(AIMessage(content="## Findings\n**FAIL**")) == "## Findings\n**FAIL**"


def test_thinking_blocks_are_dropped_and_text_kept():
    msg = AIMessage(content=[
        {"type": "thinking", "thinking": "", "signature": "ErMdCqQBCBIYAipAdL9A5EsNQbxu"},
        {"type": "text", "text": "## Drafted tickets\n**Four findings.**"},
    ])
    out = text_of(msg)
    assert out == "## Drafted tickets\n**Four findings.**"
    assert "ErMdCqQB" not in out          # no signature leaks into the workpaper


def test_several_text_blocks_are_joined():
    msg = AIMessage(content=[{"type": "text", "text": "first"},
                             {"type": "thinking", "thinking": "hidden"},
                             {"type": "text", "text": "second"}])
    assert text_of(msg) == "first\nsecond"


def test_a_reply_that_is_only_thinking_comes_back_empty_not_as_a_repr():
    msg = AIMessage(content=[{"type": "thinking", "thinking": "hidden", "signature": "abc"}])
    assert text_of(msg) == ""


def test_tool_use_blocks_are_not_rendered_as_prose():
    msg = AIMessage(content=[{"type": "text", "text": "Running the check."},
                             {"type": "tool_use", "id": "t1", "name": "check_tls_configuration",
                              "input": {"evidence_file": "tls_config_edge.json"}}])
    assert text_of(msg) == "Running the check."
