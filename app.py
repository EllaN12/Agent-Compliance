# Streamlit app: chat UI over the supervisor graph, with a live-streamed turn renderer.
# Run from this directory:  streamlit run app.py

import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

# Must run before the agents imports: they read CLAUDE_* settings at import time.
# Variables already exported in the shell take precedence over .env.
load_dotenv(Path(__file__).resolve().parent / ".env")

import streamlit as st
from langchain_core.messages import HumanMessage

<<<<<<< HEAD
from agents.config import DEFAULT_EFFORT, MODEL
=======
>>>>>>> 076d8842551e3d0a19bedc2c5da5a0031ebeece7
from agents.budget import check_budget
from agents.config import DEFAULT_EFFORT, EVIDENCE_DIR, MODEL
from agents.controls_framework_expert import get_vectorstore
from agents.harness import AuditLog
from gate import require_passcode
from team import create_team, get_sqlite_checkpointer
from ui_stream import LAST_TURN, render_turn, stream_turn
from workpaper import build_workpaper, trail_export, workpaper_filename

TITLE = "Agentic Compliance Team"
PREFIX = "compliance-workpaper"

st.set_page_config(page_title="Agentic Compliance Team", page_icon="🛡️", layout="wide")
require_passcode()   # fails closed in prod; see gate.py
st.title("🛡️ Agentic Compliance Team")
st.caption(
    "Supervisor + Controls_Framework_Expert (RAG) + Compliance_Posture_Analyst (SQL/charts) "
    "+ Control_Validator (deterministic checks) + Remediation_Writer (tickets)"
)

def _evidence(prefix: str) -> list[str]:
    """Preloaded evidence of one kind, newest-looking name last. Remediated variants are
    offered too: the before/after is the point of several of these checks."""
    return sorted(f.name for f in EVIDENCE_DIR.glob(f"{prefix}*.json"))


SOC2_REPORTS = _evidence("vendor_soc2_")
POLICIES = _evidence("policy_")

EXAMPLES = [
    "Which controls apply to an agent that can merge pull requests on its own?",
    "Show a bar chart of open findings past SLA by owner team.",
    "Validate the code review agent manifest and the CI runner IAM policy.",
    "Can we rely on the Northwind Cloud SOC 2 report for the Research Data Lake?",
    "Review the last production release of the Code Review Agent.",
    "Draft remediation tickets for everything that failed validation.",
    "File the ticket for the SSH root login finding.",
    "Has F-0004 actually been fixed? Verify it.",
    "Which AI Governance Rollout milestones are at risk, and who owns them?",
]


@st.cache_resource(show_spinner="Warming up the team (models, policy, checkpointer)...")
def get_app():
    """Built once per container.

    The vector store is deliberately NOT opened here. It used to be, so that the first RAG
    question would not pay for it - but that charged the cost to every visitor instead of to
    the one who needs it. Opening it loads the ONNX embedder and the index, and most arrivals
    either read the page or press a check button, neither of which touches the corpus. It is
    built into the image already, so first use is an open, not an embed, and
    Controls_Framework_Expert opens it lazily on its first question.
    """
    audit = AuditLog()
    return create_team(checkpointer=get_sqlite_checkpointer(), audit=audit), audit


app, audit = get_app()

# thread_id identifies this visitor's conversation. Initialised before anything reads it.
if "thread_id" not in st.session_state:
    st.session_state.thread_id = str(uuid.uuid4())[:8]
# Turns used in this browser session. Deliberately NOT reset by "new conversation", so the
# per-session allowance survives starting a fresh thread.
st.session_state.setdefault("turns_used", 0)

config = {
    "recursion_limit": 12,
    "configurable": {
        "thread_id": st.session_state.thread_id,
        # Read by agents/harness.py before any requires_approval tool executes.
        "approved_tools": {"create_jira_ticket": True} if st.session_state.get("approve_filing") else {},
    },
}
state = app.get_state(config)
values = state.values if state and state.values else {}
history = values.get("messages", [])

with st.sidebar:
    st.subheader("Session")
    st.code(f"thread_id = {st.session_state.thread_id}")
    if st.button("New conversation"):
        st.session_state.thread_id = str(uuid.uuid4())[:8]
        st.session_state.pop(LAST_TURN, None)   # a fresh thread starts on a blank screen
        st.rerun()   # note: turns_used is intentionally preserved
    st.caption(f"model `{MODEL}` · workers effort `{DEFAULT_EFFORT}` · supervisor `low` · prompt caching on")
    # Cached for a few seconds. check_budget reads the audit trail back to compute spend,
    # and on Cloud Run that trail is a mounted bucket - so without this, every widget click
    # (a checkbox, opening a dropdown) pays a GCS round trip before the page can redraw.
    # A few seconds of staleness cannot matter: the figure only moves when a turn runs, and
    # a turn ends with a rerun that falls outside the window anyway.
    @st.cache_data(ttl=5, show_spinner=False)
    def _budget(turns: int, _model: str):
        return check_budget(audit, _model, turns_this_session=turns)

    budget = _budget(st.session_state["turns_used"], MODEL)
    if budget.cap_month:
        st.progress(min(budget.month_spend / budget.cap_month, 1.0),
                    text=f"demo budget: ${budget.month_spend:.2f} of ${budget.cap_month:.2f} this month")
    elif budget.month_spend:
        st.caption(f"spend this month: ${budget.month_spend:.2f}")
    st.subheader("Human approval")
    st.caption(
        "`create_jira_ticket` is the team's only action_allowed tool. The harness blocks it "
        "until you approve it for this thread."
    )
    st.checkbox("Approve create_jira_ticket for this thread", value=False, key="approve_filing")

    st.subheader("Export")
    if history:
        paper = build_workpaper(
            TITLE, st.session_state.thread_id, history, audit,
            model=MODEL, effort=DEFAULT_EFFORT, env=os.environ.get("AGENT_ENV", "dev"),
        )
        st.download_button(
            "Assessment workpaper", paper,
            file_name=workpaper_filename(PREFIX, st.session_state.thread_id),
            mime="text/markdown", icon=":material/description:", width="stretch",
        )
        st.download_button(
            "Raw audit trail", trail_export(st.session_state.thread_id, audit),
            file_name=f"trace-{st.session_state.thread_id}.jsonl",
            mime="application/x-ndjson", icon=":material/data_object:", width="stretch",
        )
        st.caption("The workpaper carries the conversation and the evidence log together.")
    else:
        st.caption("Ask something first — the workpaper exports this engagement.")

    st.subheader("Run a check")
    st.caption(
        "These compose a question and send it through the team, so the supervisor still "
        "routes it and every tool call is gated and audited."
    )

    with st.container(border=True):
        st.markdown("**Third-party assurance**")
        soc2 = st.selectbox(
            "SOC 2 report", SOC2_REPORTS, label_visibility="collapsed",
            format_func=lambda f: f.removeprefix("vendor_soc2_").removesuffix(".json").replace("_", " "),
        )
        if st.button("Assess for reliance", icon=":material/verified_user:", width="stretch"):
            st.session_state.pending = (
                f"Assess the SOC 2 report in {soc2} for reliance. Report the opinion, the "
                "coverage period against today, the subservice organisations, the "
                "complementary user entity controls we have not met, and the testing "
                "exceptions."
            )

    with st.container(border=True):
        st.markdown("**Policies and procedures**")
        policy = st.selectbox(
            "Policy", POLICIES, label_visibility="collapsed",
            format_func=lambda f: f.removeprefix("policy_").removesuffix(".json").replace("_", " "),
        )
        if st.button("Check it is governed", icon=":material/gavel:", width="stretch"):
            st.session_state.pending = (
                f"Check whether the policy in {policy} is governed: approved, owned, "
                "versioned, reviewed within its cadence, and free of expired exceptions."
            )
        if st.button("Controls it claims to address", icon=":material/checklist:", width="stretch"):
            st.session_state.pending = (
                f"Which controls in our catalogue does the policy in {policy} claim to "
                "address, and does it claim any control we are not assessed against?"
            )
        if st.button("Organisation-wide coverage gaps", icon=":material/rule:", width="stretch"):
            st.session_state.pending = (
                "Across every policy we hold, which controls in our catalogue does no "
                "policy address at all? Group the gaps by framework and say what it means."
            )

    st.subheader("Try asking")
    with st.container(border=True):
        example = st.selectbox(
            "Example question", EXAMPLES, index=None,
            placeholder="Pick an example question...", label_visibility="collapsed",
        )
        # An explicit send, rather than firing on selection: browsing the list should not
        # spend a turn, and every turn here costs money.
        if st.button("Ask this", icon=":material/send:", width="stretch", disabled=example is None):
            st.session_state.pending = example

chat_col, chart_col = st.columns([3, 2])
with chart_col:
    st.subheader("Chart panel")
    # Current turn only, to match the chat area. A chart left over from an earlier
    # question, sitting beside an answer that has nothing to do with it, reads as though
    # it belongs to the answer on screen.
    chart_slot = st.empty()
    chart_slot.info("Charts from the Compliance_Posture_Analyst appear here.")

with chat_col:
    # Only the current exchange is shown. Earlier turns stay in the thread - the
    # checkpointer still feeds them to the supervisor, so follow-ups keep their context -
    # but the screen stays on the question being answered. The workpaper export is where
    # the whole engagement is read back.
    #
    # Filled at the end of the script, once it is known whether the turn on screen is a new
    # one or the last one repainted - the count of *earlier* questions differs by one.
    history_slot = st.empty()

    prompt = st.chat_input("Ask the compliance team...") or st.session_state.pop("pending", None)
    if prompt and not budget.allowed:
        st.warning(budget.reason)
        prompt = None
    if prompt:
        st.chat_message("user").markdown(prompt)
        st.session_state["turns_used"] += 1
        final = stream_turn(app, prompt, config, audit)   # renders live; no st.rerun() needed
        st.session_state[LAST_TURN]["chart_json"] = final.get("chart_json", "")
    elif st.session_state.get(LAST_TURN):
        # No new question this run, so this is a rerun caused by a widget. Repaint the last
        # turn: without this, ticking the approval box or opening the example dropdown would
        # wipe the validator's answer and the supervisor's routing off the screen.
        render_turn(st.session_state[LAST_TURN])

    last = st.session_state.get(LAST_TURN) or {}
    if last.get("chart_json"):
        # Imported here, not at module scope: plotly costs real time to import and only a
        # Compliance_Posture_Analyst answer produces a chart.
        import plotly.io as pio

        chart_slot.plotly_chart(pio.from_json(last["chart_json"]), width="stretch")

    asked = sum(1 for m in history if isinstance(m, HumanMessage))
    earlier = asked if prompt else max(asked - 1, 0)   # a repainted turn is already in history
    if earlier:
        history_slot.caption(
            f":material/history: {earlier} earlier question(s) in this engagement, still in "
            "context. Export the workpaper to read them."
        )
