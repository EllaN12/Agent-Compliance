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
from agents.remediation_writer import create_remediation_writer
from agents.supervisor import SUBAGENT_NAMES, create_supervisor_agent

# * GRAPH STATE

class GraphState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    next: str
    num_steps: Annotated[int, operator.add]
    chart_json: str  # most recent chart from the analyst, for the UI


def get_last_human_message(msgs: Sequence[BaseMessage]) -> HumanMessage:
    for m in reversed(msgs):
        if isinstance(m, HumanMessage):
            return m
    raise ValueError("No HumanMessage in state")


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
        with audit.span("route", thread_id_of(config), "supervisor") as rec:
            route = supervisor_agent.invoke({"messages": state["messages"]})
            rec["next"], rec["reason"] = route.next, route.reason
        print(f"[supervisor] -> {route.next}: {route.reason}")
        return {"next": route.next, "num_steps": 1}

    def framework_expert_node(state: GraphState, config: RunnableConfig):
        question = get_last_human_message(state["messages"]).content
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
                "on_retrieve": note_sources,
            })
        return {"messages": [AIMessage(content=answer, name="Controls_Framework_Expert")], "num_steps": 1}

    def posture_analyst_node(state: GraphState, config: RunnableConfig):
        question = get_last_human_message(state["messages"]).content
        with audit.span("worker", thread_id_of(config), "Compliance_Posture_Analyst", tier=policy.tier("Compliance_Posture_Analyst")) as rec:
            result = posture_analyst.invoke({"question": question, "chat_history": list(state["messages"])[:-1]})
            rec["sql"] = result.get("sql_query")
            rec["error"] = result.get("error") or None
        content = result["summary"]
        if result.get("sql_query"):
            content += f"\n\n```sql\n{result['sql_query']}\n```"
        if result.get("chart_json"):
            content += "\n\n(Chart generated - see chart panel.)"
        return {
            "messages": [AIMessage(content=content, name="Compliance_Posture_Analyst")],
            "chart_json": result.get("chart_json", ""),
            "num_steps": 1,
        }

    def control_validator_node(state: GraphState, config: RunnableConfig):
        # The validator gets the whole conversation so it can act on findings the
        # analyst surfaced ("validate the systems above").
        with audit.span("worker", thread_id_of(config), "Control_Validator", tier=policy.tier("Control_Validator")):
            result = control_validator.invoke({"messages": list(state["messages"])}, config=config)
        answer = text_of(result["messages"][-1])
        return {"messages": [AIMessage(content=answer, name="Control_Validator")], "num_steps": 1}

    def remediation_writer_node(state: GraphState, config: RunnableConfig):
        # Gets the whole conversation so it can draft from what the other workers found,
        # and so an approval granted on this thread reaches the filing tool.
        with audit.span("worker", thread_id_of(config), "Remediation_Writer", tier=policy.tier("Remediation_Writer")):
            result = remediation_writer.invoke({"messages": list(state["messages"])}, config=config)
        tickets = text_of(result["messages"][-1])
        return {"messages": [AIMessage(content=tickets, name="Remediation_Writer")], "num_steps": 1}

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
