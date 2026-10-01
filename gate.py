"""Access gate for the public deployment.

The app spends real money on every turn, so a public URL is an open invitation to drain the
workspace budget - Day 4 calls this denial-of-wallet. A shared passcode is not an identity
system; it is enough to keep the endpoint off opportunistic traffic, and honest about that.

Behaviour:
  AGENT_ENV=prod, APP_PASSCODE set       gate on
  AGENT_ENV=prod, no passcode            REFUSES to serve - a missing passcode is almost
                                         always an accident, and the accident is an ungated
                                         paid endpoint
  AGENT_ENV=prod, no passcode, APP_PUBLIC=1
                                         serves ungated, deliberately
  AGENT_ENV=dev                          no gate unless APP_PASSCODE is set

APP_PUBLIC exists so that "open to everyone" is a decision someone made and can be seen to
have made, rather than a variable someone forgot. Deleting the gate entirely would have
removed the distinction between those two, which is the only part of this worth keeping: a
secret that fails to resolve looks exactly like a secret nobody configured, and without the
flag both would silently serve.

With the gate off, the ONLY hard ceiling on spend is the Claude Console workspace limit,
because the API enforces it. SPEND_CAP_USD_* and MAX_TURNS_PER_SESSION are advisory - they
are code running inside the thing being limited, and anyone who can reach the endpoint can
start a fresh session. Set the workspace limit before turning the gate off. See SECURITY.md.
"""

import hmac
import os

import streamlit as st

PASSCODE = os.environ.get("APP_PASSCODE", "")
IS_PROD = os.environ.get("AGENT_ENV", "dev") == "prod"
IS_PUBLIC = os.environ.get("APP_PUBLIC", "") == "1"


def require_passcode() -> None:
    """Halt the script unless the visitor may proceed."""
    if IS_PUBLIC:
        return   # deliberately ungated; the workspace spend limit is the backstop

    if IS_PROD and not PASSCODE:
        st.error(
            "This deployment is misconfigured: APP_PASSCODE is not set while AGENT_ENV=prod. "
            "Refusing to serve an ungated public endpoint. Set APP_PUBLIC=1 if you meant to."
        )
        st.stop()

    if not PASSCODE:
        return  # local development

    if st.session_state.get("_authenticated"):
        return

    st.markdown("### Access")
    st.caption("This demo calls a paid model on every turn, so it is passcode protected.")
    entered = st.text_input("Passcode", type="password", key="_passcode_input")
    if entered:
        if hmac.compare_digest(entered, PASSCODE):
            st.session_state["_authenticated"] = True
            st.rerun()
        else:
            st.error("Incorrect passcode.")
    st.stop()
