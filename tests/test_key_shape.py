"""An obviously-wrong ANTHROPIC_API_KEY should fail at construction, not at the first turn.

The variable being non-empty was the only check. A placeholder - a key's name copied from the
Console, or an unedited template line - passed it and then surfaced as a 401 on the first
question, which reads as a broken deployment rather than a mis-set variable.
"""

import importlib
import os

import pytest


def make_llm_with(key, monkeypatch):
    monkeypatch.setenv("CLAUDE_PLATFORM", "api")
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    import agents._claude_aws as m
    importlib.reload(m)
    return m


def test_a_real_looking_key_is_accepted(monkeypatch):
    m = make_llm_with("sk-ant-api03-" + "x" * 90, monkeypatch)
    m.make_llm(__import__("pathlib").Path("/nonexistent/credentials.yml"))   # no network call


def test_a_placeholder_fails_with_a_message_that_names_the_problem(monkeypatch):
    m = make_llm_with("apikey-agentic-compliance-demo", monkeypatch)
    with pytest.raises(RuntimeError, match="does not look like an Anthropic key"):
        m.make_llm(__import__("pathlib").Path("/nonexistent/credentials.yml"))


def test_an_empty_key_still_gives_the_original_message(monkeypatch):
    m = make_llm_with("", monkeypatch)
    with pytest.raises(RuntimeError, match="needs ANTHROPIC_API_KEY"):
        m.make_llm(__import__("pathlib").Path("/nonexistent/credentials.yml"))


def test_the_error_never_prints_the_key(monkeypatch):
    secret = "totally-wrong-but-secret-value-12345"
    m = make_llm_with(secret, monkeypatch)
    with pytest.raises(RuntimeError) as e:
        m.make_llm(__import__("pathlib").Path("/nonexistent/credentials.yml"))
    assert secret not in str(e.value)
    assert secret[:4] in str(e.value)      # first four only, enough to recognise a paste error
