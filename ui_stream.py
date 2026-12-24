# Streaming turn renderer shared by the Streamlit apps.
#
# Why stream: a turn is several sequential model calls (supervisor -> worker loop ->
# supervisor). Waiting for all of them before painting anything makes the app feel slow.
# Streaming the graph (`stream_mode=["updates", "messages"]`, `subgraphs=True`) shows each
# routing decision, each tool call, and each worker's tokens as they happen.
#
# Why that is not enough: anything painted while the graph runs exists only in that script
# run. The next rerun - a sidebar checkbox, the example dropdown, the budget refresh -
# repaints the page from the top, and the answer is gone. So the turn is also recorded as
# data (the question, each worker's reply, the supervisor's routing, the evidence log) and
# repainted from that record on every rerun until the next question replaces it.
#
# One turn is kept, not the thread. The screen stays on the question being answered; the
# workpaper export is where the whole engagement is read back.

import time
from datetime import UTC, datetime

import streamlit as st
from langchain_core.messages import AIMessage, HumanMessage

from agents.harness import text_of
from agents.outcome import hide_status
from workpaper import evidence_rows

LAST_TURN = "last_turn"

# Substrings that identify a spend ceiling rather than a bug. Matched on the message instead
# of an exception class: the error crosses the Anthropic SDK and the LangChain wrapper, and
# which type survives that journey is not something to depend on.
SPEND_LIMIT_MARKERS = (
    "workspace api usage limits",
    "credit balance is too low",
    "exceeded your current quota",
    "billing",
)
BUSY_MARKERS = ("overloaded", "rate limit", "429", "too many requests")


def explain_failure(exc: Exception) -> str:
    """A sentence for the visitor. The stack trace goes to the container log, not the page.

    Before this, the spend ceiling surfaced as a red Streamlit exception box with a
    traceback, so the last thing an evaluator saw was an unhandled error rather than a demo
    that had simply run out of money for the month.
    """
    text = f"{type(exc).__name__}: {exc}".lower()
    if any(m in text for m in SPEND_LIMIT_MARKERS):
        return ("This demo has reached the spend limit on its Claude workspace, so it cannot "
                "answer more questions until the limit resets or is raised. Everything already "
                "on screen is real output, and the workpaper export still works.")
    if any(m in text for m in BUSY_MARKERS):
        return "The model is busy right now. Wait a few seconds and ask again."
    return ("The team could not finish this turn. The error is recorded in the audit trail; "
            "the evidence log below shows how far it got.")


def routing_rows(spans: list[dict]) -> list[dict]:
    """The supervisor's decisions for this turn, taken from the trail.

    They are narrated live in the status widget, which collapses when the turn ends. Who was
    asked to answer, and why, is part of the answer in a supervisor system - a validator's
    verdict reads differently when you can see it was reached because the supervisor sent the
    question there - so it is kept as a table rather than folded away.
    """
    return [{"step": i, "routed to": s.get("next", "—"), "why": s.get("reason", "—")}
            for i, s in enumerate((r for r in spans if r.get("span") == "route"), 1)]


def stream_turn(app, prompt: str, config: dict, audit) -> dict:
    """Render one user turn live, record it, and return the final graph state values."""
    started = datetime.now(UTC).isoformat(timespec="milliseconds")
    t0 = time.perf_counter()
    status = st.status("Supervisor is routing...", expanded=True)
    slots = {"caption": None, "box": None}          # the bubble currently being written, created lazily
    buf, streaming_worker = "", None
    answers: list[tuple[str, str]] = []             # (worker, reply) in the order they answered

    def bubble():
        if slots["box"] is None:
            msg = st.chat_message("assistant")
            slots["caption"], slots["box"] = msg.empty(), msg.empty()
        return slots["caption"], slots["box"]

    def finalize(name: str, message: AIMessage):
        nonlocal buf, streaming_worker
        caption, box = bubble()
        # text_of, not message.content: with adaptive thinking on, a reply can be a list of
        # content blocks, and st.markdown renders that as a Python repr. team.py already
        # flattens what a worker returns, but this is the last boundary before the screen and
        # it is cheap to make it total.
        answer = text_of(message)
        caption.caption(name)
        box.markdown(answer)
        answers.append((name, answer))
        slots["caption"] = slots["box"] = None          # next worker gets a fresh bubble
        buf, streaming_worker = "", None

    failure = None
    try:
        for ns, mode, data in app.stream(
            {"messages": [HumanMessage(content=prompt)]}, config=config,
            stream_mode=["updates", "messages"], subgraphs=True,
        ):
            parent = ns[0].split(":")[0] if ns else None       # worker subgraph name, if nested
            if mode == "updates":
                for node, update in data.items():
                    if parent is None and node == "supervisor":
                        status.write(f"Supervisor → **{update.get('next')}**")
                    elif parent is None and update and update.get("messages"):
                        finalize(node, update["messages"][-1])
                    elif parent and node == "tools":
                        for tm in update.get("messages", []):
                            status.write(f"`{parent}` ran `{tm.name}`")
            else:  # messages: (chunk, metadata)
                chunk, meta = data
                if parent and meta.get("langgraph_node") == "worker":
                    text = text_of(chunk)
                    if text:
                        caption, box = bubble()
                        if streaming_worker != parent:
                            streaming_worker, buf = parent, ""
                            caption.caption(f"{parent} (streaming)")
                        buf += text
                        box.markdown(hide_status(buf) + "▌")
    except Exception as exc:                  # noqa: BLE001 - the page must not show a traceback
        failure = explain_failure(exc)
        audit.write({"span": "turn_failed", "thread_id": config["configurable"]["thread_id"],
                     "worker": "app", "status": "error",
                     "error": f"{type(exc).__name__}: {exc}"[:500]})
        print(f"[turn failed] {type(exc).__name__}: {exc}")   # full detail to the log

    # summarize the turn from the audit trail (this is the observability layer paying off in the UI)
    spans = [r for r in audit.read(config["configurable"]["thread_id"]) if r["ts"] >= started]
    calls = sum(1 for r in spans if r["span"] == "model")
    toks = sum((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in spans if r["span"] == "model")
    tools = sum(1 for r in spans if r["span"] == "tool")
    summary = (f"Done in {time.perf_counter() - t0:.1f}s · {calls} model calls · "
               f"{tools} tool calls · {toks:,} tokens")
    status.update(label=summary, state="error" if failure else "complete", expanded=False)
    if failure:
        st.warning(failure, icon=":material/account_balance_wallet:")

    st.session_state[LAST_TURN] = {
        "prompt": prompt,
        "answers": answers,
        "routes": routing_rows(spans),
        "evidence": evidence_rows(spans),
        "summary": summary,
        "failure": failure,
        "chart_json": "",
    }
    render_detail(st.session_state[LAST_TURN])
    state = app.get_state(config)
    return state.values if state and state.values else {}


def render_turn(turn: dict) -> None:
    """Repaint a completed turn on a rerun, from its record rather than from the graph.

    Nothing is re-run and no model is called: the replies are the text the workers already
    produced, and the two tables are the trail they left.
    """
    st.chat_message("user").markdown(turn.get("prompt", ""))
    for worker, content in turn.get("answers", []):
        msg = st.chat_message("assistant")
        msg.caption(worker)
        msg.markdown(content)
    render_detail(turn)


def render_detail(turn: dict) -> None:
    """The two tables under every answer: who was asked, and what actually ran."""
    if turn.get("summary"):
        st.caption(turn["summary"])
    if turn.get("failure"):
        st.warning(turn["failure"], icon=":material/account_balance_wallet:")
    render_routing(turn.get("routes") or [])
    render_evidence_log(turn.get("evidence") or [])


ROUTING_COLUMNS = {
    "step": st.column_config.NumberColumn("Step", width="small"),
    "routed to": st.column_config.TextColumn("Routed to", width="medium"),
    "why": st.column_config.TextColumn("Why", width="large"),
}

EVIDENCE_COLUMNS = {
    "worker": st.column_config.TextColumn("Worker", width="small"),
    "action": st.column_config.TextColumn("Action", width="small"),
    "input": st.column_config.TextColumn("Input", width="medium"),
    "status": st.column_config.TextColumn("Status", width="small"),
    "result": st.column_config.TextColumn("Result", width="large"),
}


def render_routing(rows: list[dict]) -> None:
    if not rows:
        return
    with st.container(border=True):
        st.markdown("**Supervisor routing**")
        st.caption("Who the supervisor asked to answer, and the reason it gave at the time.")
        st.dataframe(rows, width="stretch", hide_index=True, column_config=ROUTING_COLUMNS)


def render_evidence_log(rows: list[dict]) -> None:
    """The evidence log for the turn on screen.

    The replies above are the team's account of the work. This is the work: rows built from
    the audit trail, not from anything a model wrote. Keeping it under the answer rather than
    only in the export means a claim and its backing are read together, and a claim with no
    row under it is visible as such immediately.
    """
    with st.container(border=True):
        st.markdown("**Evidence log**")
        if rows:
            st.caption(
                "What this turn executed, from the audit trail rather than from the replies "
                "above. Where the two disagree, this governs."
            )
            st.dataframe(rows, width="stretch", hide_index=True, column_config=EVIDENCE_COLUMNS)
        else:
            st.caption(
                "Nothing was executed this turn - no check, query or retrieval. The reply "
                "above reasons over what is already in the conversation."
            )
