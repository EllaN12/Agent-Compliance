# Supervisor graph.
#
# A supervisor routes between workers, every worker reports back to it, and the
# supervisor decides when the request is answered and the turn should FINISH.
# Conversation memory is a SqliteSaver checkpointer keyed by thread_id.

import operator
import sqlite3
from collections.abc import Sequence
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from agents.compliance_posture_analyst import create_compliance_posture_analyst
from agents.config import CHECKPOINT_DB_PATH, get_llm
from agents.control_validator import create_control_validator
from agents.controls_framework_expert import create_controls_framework_expert
from agents.harness import AuditLog, Policy, text_of, thread_id_of
from agents.outcome import ANSWERED, CANNOT_ANSWER, PARTIAL, split_outcome
from agents.remediation_writer import create_remediation_writer
from agents.supervisor import SUBAGENT_NAMES, create_supervisor_agent

# * GRAPH STATE

class GraphState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    next: str
    num_steps: Annotated[int, operator.add]
    retry_note: str  # supervisor's guidance when it asks a worker a second time
    chart_json: str  # most recent chart from the analyst, for the UI


def get_last_human_message(msgs: Sequence[BaseMessage]) -> HumanMessage:
    for m in reversed(msgs):
        if isinstance(m, HumanMessage):
            return m
    raise ValueError("No HumanMessage in state")


# * TURN CONTROL
#
# The prompt asks the supervisor not to re-ask a worker that cannot help. The graph enforces
# it, because a turn that loops ends in an error instead of the answer already given.

MAX_CALLS_PER_WORKER = 2     # the first call and one retry, per user question


def replies_this_turn(msgs: Sequence[BaseMessage]) -> list[AIMessage]:
    """Worker replies since the user last spoke, oldest first."""
    replies = []
    for m in reversed(msgs):
        if isinstance(m, HumanMessage):
            break
        if isinstance(m, AIMessage):
            replies.append(m)
    return replies[::-1]


def outcome_of(m: AIMessage) -> tuple[str, str]:
    return m.additional_kwargs.get("outcome", ANSWERED), m.additional_kwargs.get("missing", "")


def stop_reason(replies: list[AIMessage], worker: str) -> str | None:
    """Why `worker` must not be called again this turn, or None if it may be."""
    if sum(m.name == worker for m in replies) >= MAX_CALLS_PER_WORKER:
        return f"{worker} was already asked {MAX_CALLS_PER_WORKER} times this turn"
    # Lifted once another worker has replied: a writer with no findings to draft from can
    # succeed after the analyst has supplied them.
    if replies and replies[-1].name == worker and outcome_of(replies[-1])[0] == CANNOT_ANSWER:
        return f"{worker} reported that it cannot answer this"
    return None


def turn_status(replies: list[AIMessage]) -> str:
    """What the supervisor is told about this turn's replies, or "" before the first one."""
    if not replies:
        return ""
    lines = ["Worker status this turn:"]
    for m in replies:
        outcome, missing = outcome_of(m)
        lines.append(f"- {m.name}: {outcome}" + (f" - {missing}" if missing else ""))
    unavailable = [w for w in SUBAGENT_NAMES if stop_reason(replies, w)]
    if unavailable:
        lines.append(f"Not available for another call: {', '.join(unavailable)}.")
    return "\n".join(lines) + "\n\n"


def retry_note(replies: list[AIMessage], worker: str, reason: str) -> str:
    """Guidance for a second call. Without it a retry gets identical input and repeats itself."""
    previous = [m for m in replies if m.name == worker]
    if not previous:
        return ""
    missing = outcome_of(previous[-1])[1]
    return ("You already replied to this question in this turn. The supervisor is asking again "
            f"because: {reason}" + (f"\nYou said this was missing: {missing}" if missing else "")
            + "\nReply with one complete answer that replaces your earlier one and adds what was missing.")


def as_reply(name: str, text: str, rec: dict, outcome: str | None = None, missing: str = "") -> AIMessage:
    """A worker's text as a team message, with its status line moved into metadata.

    `outcome` overrides the worker's own claim where code already knows better."""
    body, claimed, claimed_missing = split_outcome(text)
    if outcome is None:
        outcome, missing = claimed, claimed_missing
    rec["outcome"] = outcome
    if missing:
        rec["missing"] = missing
    return AIMessage(content=body or missing or "No answer was produced.", name=name,
                     additional_kwargs={"outcome": outcome, "missing": missing})


# * TEAM FACTORY

def create_team(checkpointer=None, llm=None, audit: AuditLog | None = None):
    # Routing is a bounded decision -> low effort; analysis and drafting stay at high (Day 1: route
    # by task complexity, but with one model and one cache namespace).
    supervisor_llm = get_llm(effort="low") if llm is None else llm
    llm = llm or get_llm()  # workers: CLAUDE_EFFORT (default medium)
    audit = audit or AuditLog()
    policy = Policy.load()

    supervisor_agent = create_supervisor_agent(supervisor_llm)
    framework_expert = create_controls_framework_expert(llm)
    posture_analyst = create_compliance_posture_analyst(llm)
    control_validator = create_control_validator(llm, policy=policy, audit=audit)
    remediation_writer = create_remediation_writer(llm, policy=policy, audit=audit)

    # * NODES

    def supervisor_node(state: GraphState, config: RunnableConfig):
        replies = replies_this_turn(state["messages"])
        with audit.span("route", thread_id_of(config), "supervisor") as rec:
            route = supervisor_agent.invoke({"messages": state["messages"],
                                             "turn_status": turn_status(replies)})
            next_worker, reason, note = route.next, route.reason, ""
            if next_worker != "FINISH":
                stopped = stop_reason(replies, next_worker)
                if stopped:
                    next_worker = "FINISH"
                    reason = f"Stopped: {stopped}. The supervisor wanted another call: {reason}"
                else:
                    note = retry_note(replies, next_worker, reason)
            rec["next"], rec["reason"] = next_worker, reason
        print(f"[supervisor] -> {next_worker}: {reason}")
        return {"next": next_worker, "retry_note": note, "num_steps": 1}

    def question_for(state: GraphState) -> str:
        question, note = text_of(get_last_human_message(state["messages"])), state.get("retry_note")
        return f"{question}\n\n({note})" if note else question

    def conversation_for(state: GraphState) -> list[BaseMessage]:
        note = state.get("retry_note")
        return [*state["messages"], HumanMessage(content=note)] if note else list(state["messages"])

    def framework_expert_node(state: GraphState, config: RunnableConfig):
        question = text_of(get_last_human_message(state["messages"]))
        with audit.span("worker", thread_id_of(config), "Controls_Framework_Expert", tier=policy.tier("Controls_Framework_Expert")) as rec:
            def note_sources(docs):
                # Record which control passages the answer was written from, so the evidence
                # log can show them. The citations in the answer are the model's claim about
                # its sources; this is the retriever's record of them.
                rec["sources"] = sorted({
                    f"{d.metadata.get('framework', '?')} {d.metadata.get('control', '')}".strip()
                    for d in docs
                })
            answer = framework_expert({
                "question": question,
                "chat_history": list(state["messages"])[:-1],
                # Kept apart from the question, which is also the search query.
                "guidance": state.get("retry_note", ""),
                "on_retrieve": note_sources,
            })
            reply = as_reply("Controls_Framework_Expert", answer, rec)
        return {"messages": [reply], "num_steps": 1}

    def posture_analyst_node(state: GraphState, config: RunnableConfig):
        question = question_for(state)
        with audit.span("worker", thread_id_of(config), "Compliance_Posture_Analyst", tier=policy.tier("Compliance_Posture_Analyst")) as rec:
            result = posture_analyst.invoke({"question": question, "chat_history": list(state["messages"])[:-1]})
            rec["sql"] = result.get("sql_query")
            rec["error"] = result.get("error") or None
            # A failed query answered nothing, whatever the summary says about it.
            failed = {"outcome": PARTIAL, "missing": result["error"]} if result.get("error") else {}
            reply = as_reply("Compliance_Posture_Analyst", result["summary"], rec, **failed)
        content = reply.content
        if result.get("sql_query"):
            content += f"\n\n```sql\n{result['sql_query']}\n```"
        if result.get("chart_json"):
            content += "\n\n(Chart generated - see chart panel.)"
        reply.content = content
        return {
            "messages": [reply],
            "chart_json": result.get("chart_json", ""),
            "num_steps": 1,
        }

    def control_validator_node(state: GraphState, config: RunnableConfig):
        # The validator gets the whole conversation so it can act on findings the
        # analyst surfaced ("validate the systems above").
        with audit.span("worker", thread_id_of(config), "Control_Validator", tier=policy.tier("Control_Validator")) as rec:
            result = control_validator.invoke({"messages": conversation_for(state)}, config=config)
            reply = as_reply("Control_Validator", text_of(result["messages"][-1]), rec)
        return {"messages": [reply], "num_steps": 1}

    def remediation_writer_node(state: GraphState, config: RunnableConfig):
        # Gets the whole conversation so it can draft from what the other workers found,
        # and so an approval granted on this thread reaches the filing tool.
        with audit.span("worker", thread_id_of(config), "Remediation_Writer", tier=policy.tier("Remediation_Writer")) as rec:
            result = remediation_writer.invoke({"messages": conversation_for(state)}, config=config)
            reply = as_reply("Remediation_Writer", text_of(result["messages"][-1]), rec)
        return {"messages": [reply], "num_steps": 1}

    # * WORKFLOW DAG

    workflow = StateGraph(GraphState)
    workflow.add_node("supervisor", supervisor_node)
    workflow.add_node("Controls_Framework_Expert", framework_expert_node)
    workflow.add_node("Compliance_Posture_Analyst", posture_analyst_node)
    workflow.add_node("Control_Validator", control_validator_node)
    workflow.add_node("Remediation_Writer", remediation_writer_node)

    for member in SUBAGENT_NAMES:
        workflow.add_edge(member, "supervisor")

    conditional_map = {name: name for name in SUBAGENT_NAMES}
    conditional_map["FINISH"] = END
    workflow.add_conditional_edges("supervisor", lambda x: x["next"], conditional_map)
    workflow.add_edge(START, "supervisor")

    return workflow.compile(checkpointer=checkpointer)


def get_sqlite_checkpointer(path=CHECKPOINT_DB_PATH) -> SqliteSaver:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    return SqliteSaver(conn)


def run(app, text: str, thread_id: str = "1", recursion_limit: int = 12):
    result = app.invoke(
        {"messages": [HumanMessage(content=text)]},
        config={"recursion_limit": recursion_limit, "configurable": {"thread_id": thread_id}},
    )
    for m in result["messages"]:
        name = getattr(m, "name", None)
        print(f"--- {name or m.type} ---\n{m.content}\n")
    return result
