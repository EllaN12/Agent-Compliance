# *** COMPLIANCE POSTURE ANALYST (BUSINESS INTELLIGENCE) ***
#
# A linear subgraph: route -> SQL -> DataFrame -> chart|table -> summary, over the
# findings database.
#
# Two deliberate controls:
#   1. The database is opened READ-ONLY and only SELECT statements are executed.
#   2. Charts are built from a structured ChartSpec with plotly.express - the LLM never
#      produces Python that gets exec()'d.

import re
from datetime import date
from typing import Literal, TypedDict

import pandas as pd
import plotly.express as px
import sqlalchemy as sql
from langchain_core.messages import BaseMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from .config import FINDINGS_DB_PATH
from .house_style import HOUSE_FORMAT

TODAY = date(2026, 9, 14).isoformat()  # matches the synthetic data


# * DATABASE (read-only)

def get_engine(db_path=FINDINGS_DB_PATH) -> sql.Engine:
    return sql.create_engine(f"sqlite:///file:{db_path}?mode=ro&uri=true")


def get_schema_description(engine: sql.Engine) -> str:
    inspector = sql.inspect(engine)
    lines = []
    for table in inspector.get_table_names():
        cols = ", ".join(f"{c['name']} {c['type']}" for c in inspector.get_columns(table))
        lines.append(f"TABLE {table} ({cols})")
    lines.append(
        "NOTES: dates are ISO-8601 TEXT. findings.status in (open, in_progress, closed, "
        "risk_accepted). findings.severity in (critical, high, medium, low). A finding is "
        f"'overdue' when status in (open, in_progress) and due_at < '{TODAY}'. "
        "systems.is_ai_agent = 1 marks agentic systems. Findings have no owner of their own: "
        "a finding belongs to the owner_team of its system. An 'open finding' past its SLA is "
        "an overdue one as defined here."
    )
    return "\n".join(lines)


def is_safe_select(query: str) -> bool:
    q = query.strip().rstrip(";").strip()
    if not re.match(r"^(select|with)\b", q, flags=re.IGNORECASE):
        return False
    forbidden = r"\b(insert|update|delete|drop|alter|create|attach|pragma|replace|truncate)\b"
    return re.search(forbidden, q, flags=re.IGNORECASE) is None


# * STRUCTURED OUTPUTS

class RoutingDecision(BaseModel):
    formatted_question: str = Field(description="The user's question rewritten for a SQL translator.")
    output_type: Literal["table", "chart"] = Field(description="chart if the user asks for a plot/visual/trend, else table.")


class SQLQuery(BaseModel):
    sql: str = Field(description="A single SQLite SELECT statement. No comments, no markdown.")


class ChartSpec(BaseModel):
    chart_type: Literal["bar", "line", "pie", "scatter"]
    x: str = Field(description="Column for the x axis (or names for pie).")
    y: str | None = Field(default=None, description="Column for the y axis (or values for pie).")
    color: str | None = Field(default=None, description="Column to color by, if useful.")
    title: str


# * SUBGRAPH STATE

class AnalystState(TypedDict, total=False):
    question: str
    chat_history: list[BaseMessage]
    formatted_question: str
    output_type: str
    sql_query: str
    data: list[dict]
    error: str
    chart_spec: dict
    chart_json: str
    summary: str


def create_compliance_posture_analyst(llm, db_path=FINDINGS_DB_PATH):
    engine = get_engine(db_path)
    schema = get_schema_description(engine)

    # * Routing Preprocessor
    routing_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "You route questions for a compliance findings database. Rewrite the question so a "
         "SQL translator can answer it precisely, and decide whether the user wants a chart "
         "or a table. Use the chat history for context.\n\nCHAT HISTORY:\n{chat_history}"),
        ("human", "{question}"),
    ])
    router = routing_prompt | llm.with_structured_output(RoutingDecision, method="json_schema")

    # * SQL Generator
    sql_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "You are a SQLite expert. Write ONE SELECT statement answering the question using "
         "this schema:\n{schema}\n\nRules: join to systems/controls for human-readable names; "
         "alias aggregates clearly; limit to 200 rows unless the user asks for more."),
        ("human", "{question}"),
    ])
    sql_writer = sql_prompt | llm.with_structured_output(SQLQuery, method="json_schema")

    # * Chart Instructor
    chart_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "Given the question and the columns of the result, choose a plotly express chart. "
         "Columns: {columns}\nFirst rows: {preview}"),
        ("human", "{question}"),
    ])
    chart_instructor = chart_prompt | llm.with_structured_output(ChartSpec, method="json_schema")

    # * Summarizer
    summary_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "You are a compliance analyst reporting to a Technical Program Manager. Report the "
         "query result: the headline number, the biggest risk in it, and who owns that risk. "
         "Check first that the SQL actually tests what was asked, against the schema below. "
         "The definitions in its NOTES are this organisation's own and are settled: state the "
         "one you used, but do not question it or ask for it to be confirmed. You can see only the "
         "findings database, never policy documents or evidence files: if the question turns "
         "on what one of those says, say you cannot read it and do not infer an answer. An "
         "empty result means only that no row matched. Never report it as everything being "
         "assessed, covered or compliant. Say so plainly if the result is empty. Rows go in the table; do not restate every "
         "row in prose.\n\nSCHEMA:\n{schema}"
         + HOUSE_FORMAT),
        ("human", "QUESTION: {question}\nSQL: {sql}\nRESULT (up to 30 rows):\n{preview}"),
    ])
    summarizer = summary_prompt | llm | StrOutputParser()

    # * NODES

    def preprocess_routing(state: AnalystState):
        decision = router.invoke({
            "question": state["question"],
            "chat_history": state.get("chat_history", []),
        })
        return {"formatted_question": decision.formatted_question, "output_type": decision.output_type}

    def generate_sql(state: AnalystState):
        result = sql_writer.invoke({"question": state["formatted_question"], "schema": schema})
        return {"sql_query": result.sql.strip().rstrip(";")}

    def execute_sql(state: AnalystState):
        query = state["sql_query"]
        if not is_safe_select(query):
            return {"data": [], "error": f"Refused non-SELECT statement: {query}"}
        try:
            df = pd.read_sql(sql.text(query), engine)
        except Exception as exc:  # surface DB errors to the summary instead of crashing
            return {"data": [], "error": f"SQL error: {exc}"}
        return {"data": df.to_dict(orient="records"), "error": ""}

    def decide_chart_or_table(state: AnalystState) -> str:
        if state.get("error") or not state.get("data"):
            return "summarize"
        return "instruct_chart" if state["output_type"] == "chart" else "summarize"

    def instruct_chart(state: AnalystState):
        df = pd.DataFrame(state["data"])
        spec = chart_instructor.invoke({
            "question": state["formatted_question"],
            "columns": list(df.columns),
            "preview": df.head(5).to_string(index=False),
        })
        return {"chart_spec": spec.model_dump()}

    def generate_chart(state: AnalystState):
        df = pd.DataFrame(state["data"])
        spec = ChartSpec(**state["chart_spec"])
        # Only reference columns that exist - the spec came from an LLM.
        cols = set(df.columns)
        if spec.x not in cols:
            spec.x = df.columns[0]
        if spec.y and spec.y not in cols:
            spec.y = None
        if spec.color and spec.color not in cols:
            spec.color = None
        if spec.chart_type == "pie":
            fig = px.pie(df, names=spec.x, values=spec.y, title=spec.title)
        elif spec.chart_type == "line":
            fig = px.line(df, x=spec.x, y=spec.y, color=spec.color, title=spec.title)
        elif spec.chart_type == "scatter":
            fig = px.scatter(df, x=spec.x, y=spec.y, color=spec.color, title=spec.title)
        else:
            fig = px.bar(df, x=spec.x, y=spec.y, color=spec.color, title=spec.title)
        return {"chart_json": fig.to_json()}

    def summarize(state: AnalystState):
        df = pd.DataFrame(state.get("data", []))
        preview = state["error"] if state.get("error") else df.head(30).to_string(index=False)
        text = summarizer.invoke({
            "question": state["formatted_question"],
            "sql": state["sql_query"],
            "schema": schema,
            "preview": preview or "(empty result)",
        })
        return {"summary": text}

    # * WORKFLOW DAG
    workflow = StateGraph(AnalystState)
    workflow.add_node("preprocess_routing", preprocess_routing)
    workflow.add_node("generate_sql", generate_sql)
    workflow.add_node("execute_sql", execute_sql)
    workflow.add_node("instruct_chart", instruct_chart)
    workflow.add_node("generate_chart", generate_chart)
    workflow.add_node("summarize", summarize)

    workflow.add_edge(START, "preprocess_routing")
    workflow.add_edge("preprocess_routing", "generate_sql")
    workflow.add_edge("generate_sql", "execute_sql")
    workflow.add_conditional_edges(
        "execute_sql", decide_chart_or_table,
        {"instruct_chart": "instruct_chart", "summarize": "summarize"},
    )
    workflow.add_edge("instruct_chart", "generate_chart")
    workflow.add_edge("generate_chart", "summarize")
    workflow.add_edge("summarize", END)

    return workflow.compile()
