"""The gate: on when a passcode is set, open otherwise, and the same in every environment.

APP_PUBLIC=1 opens it even when a passcode is set.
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


ENVIRONMENTS = pytest.mark.parametrize("env", [None, "dev", "prod"])


@ENVIRONMENTS
def test_no_passcode_serves(env):
    at = run(AGENT_ENV=env)
    assert served(at)
    assert not at.error


@ENVIRONMENTS
def test_a_passcode_shows_the_gate_and_does_not_serve(env):
    at = run(AGENT_ENV=env, APP_PASSCODE="s3cret")
    assert not served(at)
    assert any("Access" in m.value for m in at.markdown)


@ENVIRONMENTS
def test_app_public_overrides_a_passcode_that_is_set(env):
    """So turning the gate off does not require also deleting the secret - the secret stays
    in the store and the service stops referencing it."""
    assert served(run(AGENT_ENV=env, APP_PASSCODE="s3cret", APP_PUBLIC="1"))


def test_only_the_exact_string_1_overrides_a_passcode():
    """A truthy-looking value must not open a gated endpoint by accident."""
    for value in ("0", "true", "yes", "", "TRUE"):
        at = run(APP_PASSCODE="s3cret", APP_PUBLIC=value)
        assert not served(at), f"APP_PUBLIC={value!r} served ungated"
