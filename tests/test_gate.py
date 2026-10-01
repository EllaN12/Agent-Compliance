"""The gate's three states, and the distinction that makes the middle one worth having.

A missing APP_PASSCODE and a deliberately public endpoint look identical from inside the
process: both are "prod with no passcode". The difference is whether someone chose it.
APP_PUBLIC is that choice, so a secret that failed to resolve still refuses to serve.
"""

import importlib
import os

import pytest
from streamlit.testing.v1 import AppTest

SCRIPT = """
import streamlit as st
from gate import require_passcode
require_passcode()
st.write("SERVED")
"""


def run(**env):
    for k in ("AGENT_ENV", "APP_PASSCODE", "APP_PUBLIC"):
        os.environ.pop(k, None)
    os.environ.update({k: v for k, v in env.items() if v is not None})
    import gate
    importlib.reload(gate)
    return AppTest.from_string(SCRIPT, default_timeout=30).run()


@pytest.fixture(autouse=True)
def clean_env():
    before = {k: os.environ.get(k) for k in ("AGENT_ENV", "APP_PASSCODE", "APP_PUBLIC")}
    yield
    for k, v in before.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v


def served(at):
    return any(m.value == "SERVED" for m in at.markdown)


def test_dev_with_no_passcode_serves():
    assert served(run())


def test_prod_with_a_passcode_shows_the_gate_and_does_not_serve():
    at = run(AGENT_ENV="prod", APP_PASSCODE="s3cret")
    assert not served(at)
    assert any("Access" in m.value for m in at.markdown)


def test_prod_with_no_passcode_refuses_rather_than_serving_ungated():
    """The accident case. A secret that fails to resolve must not look like a decision."""
    at = run(AGENT_ENV="prod")
    assert not served(at)
    assert any("Refusing to serve" in e.value for e in at.error)


def test_app_public_serves_ungated_in_prod():
    """The decision case."""
    at = run(AGENT_ENV="prod", APP_PUBLIC="1")
    assert served(at)
    assert not at.error


def test_app_public_overrides_a_passcode_that_is_set():
    """So turning the gate off does not require also deleting the secret - the secret stays
    in the store and the service stops referencing it."""
    at = run(AGENT_ENV="prod", APP_PASSCODE="s3cret", APP_PUBLIC="1")
    assert served(at)


def test_only_the_exact_string_1_opens_it():
    """A truthy-looking value must not open a paid endpoint by accident."""
    for value in ("0", "true", "yes", "", "TRUE"):
        at = run(AGENT_ENV="prod", APP_PUBLIC=value)
        assert not served(at), f"APP_PUBLIC={value!r} served ungated"
