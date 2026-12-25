"""Access gate for the public deployment.

The app spends real money on every turn, so a public URL is an open invitation to drain the
workspace budget - Day 4 calls this denial-of-wallet. A shared passcode is not an identity
system; it is enough to keep the endpoint off opportunistic traffic, and honest about that.

Behaviour, the same in every environment:
  APP_PASSCODE set                       gate on
  APP_PASSCODE set, APP_PUBLIC=1         open; the secret can stay in the store
  no passcode                            open

There used to be a production-only rule that refused to serve with no passcode and no
APP_PUBLIC. It was removed so the deployed app and a local run behave alike. The consequence:
a passcode that fails to reach the service leaves it open instead of stopping it, so check the
page itself after a deploy that is meant to be gated.

With the gate off, the ONLY hard ceiling on spend is the Claude Console workspace limit,
because the API enforces it. SPEND_CAP_USD_* and MAX_TURNS_PER_SESSION are advisory - they
are code running inside the thing being limited, and anyone who can reach the endpoint can
start a fresh session. Set the workspace limit before turning the gate off. See SECURITY.md.
"""

import hmac
import os

import streamlit as st

PASSCODE = os.environ.get("APP_PASSCODE", "")
IS_PUBLIC = os.environ.get("APP_PUBLIC", "") == "1"


def require_passcode() -> None:
    """Halt the script unless the visitor may proceed."""
    if IS_PUBLIC:
        return   # deliberately ungated; the workspace spend limit is the backstop

    if not PASSCODE:
        return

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
