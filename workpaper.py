"""Export a session as a workpaper.

The chat is a narration. The audit trail is the record of what was actually run - which
check, against which evidence, with what arguments, and what it returned. A workpaper that
carried only the prose would be an account of an assessment rather than evidence of one, so
this exports both and says plainly which one governs if they disagree.

Nothing here calls a model: it is formatting over state that already exists, so the button
costs nothing and cannot fail on a spend cap.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from agents.harness import text_of
from langchain_core.messages import AIMessage, HumanMessage


def _fmt_args(args: dict) -> str:
    if not args:
        return "—"
    return ", ".join(f"{k}={v}" for k, v in args.items())


def _one_line(text: str, limit: int = 300) -> str:
    return " ".join(str(text).split())[:limit]


def _cell(value) -> str:
    """Escape a pipe so one argument value cannot break the Markdown table around it."""
    return str(value).replace("|", "\\|")


def evidence_rows(spans: list[dict]) -> list[dict]:
    """What the team actually executed, in order, as plain rows.

    Three kinds of span count as evidence, because each one is something that ran against
    data rather than something a model said about data: a check against an evidence file,
    a query against the findings database, and a retrieval from the control corpus. A reply
    that produced none of the three was narration over context already in the thread, and
    an empty log says exactly that.

    The definition lives here, in one place, because the same log is drawn twice - beneath
    the answer on screen and in the exported workpaper. Two definitions would drift, and the
    first time they disagreed the log would stop being worth reading.
    """
    rows: list[dict] = []
    for s in spans:
        kind, worker = s.get("span"), s.get("worker", "—")
        if kind == "tool":
            rows.append({
                "worker": worker,
                "action": s.get("tool", "—"),
                "input": _fmt_args(s.get("args") or {}),
                "status": s.get("status", "—"),
                "result": _one_line(s.get("result") or "—"),
            })
        elif kind == "worker" and s.get("sql"):
            # The analyst reaches the database through a SQL subgraph rather than a tool, so
            # the query is the evidence. It is read-only and SELECT-only before it runs.
            rows.append({
                "worker": worker,
                "action": "sql_query",
                "input": _one_line(s["sql"], 400),
                "status": "error" if s.get("error") else "ok",
                "result": _one_line(s.get("error") or "returned to the analyst"),
            })
        elif kind == "worker" and s.get("sources"):
            # The framework expert cites control text it retrieved. Naming the passages is
            # what makes the citations in its answer checkable.
            sources = list(s["sources"])
            rows.append({
                "worker": worker,
                "action": "corpus_retrieval",
                "input": _one_line(", ".join(sources), 400),
                "status": "ok",
                "result": f"{len(sources)} control passage(s) grounded the answer",
            })
    return rows


def evidence_table_md(rows: list[dict]) -> list[str]:
    """The same rows as a Markdown table, for the workpaper."""
    out = ["| # | Worker | Action | Input | Status | Result |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        out.append(
            f"| {i} | {_cell(r['worker'])} | `{_cell(r['action'])}` | {_cell(r['input'])} | "
            f"**{_cell(r['status'])}** | {_cell(r['result'])[:220]} |"
        )
    return out


def build_workpaper(title: str, thread_id: str, messages: list, audit, *,
                    model: str, effort: str, env: str) -> str:
    """Render one engagement as Markdown: header, conversation, evidence log."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    spans = audit.read(thread_id)
    tools = [s for s in spans if s.get("span") == "tool"]
    model_calls = [s for s in spans if s.get("span") == "model"]
    routes = [s for s in spans if s.get("span") == "route"]
    tokens = sum((s.get("input_tokens") or 0) + (s.get("output_tokens") or 0) for s in model_calls)

    out = [
        f"# {title} — workpaper",
        "",
        f"| | |",
        f"|---|---|",
        f"| Engagement | `{thread_id}` |",
        f"| Generated | {now} |",
        f"| Model | `{model}`, effort `{effort}` |",
        f"| Environment | `{env}` |",
        f"| Tool calls | {len(tools)} |",
        f"| Model calls | {len(model_calls)} ({tokens:,} tokens) |",
        "",
        "> The conversation below is the team's narration. The evidence log is the record of "
        "what was actually executed. Where the two disagree, the evidence log governs.",
        "",
        "---",
        "",
        "## Assessment",
        "",
    ]

    if not messages:
        out.append("_No questions were asked in this engagement._\n")
    for m in messages:
        if isinstance(m, HumanMessage):
            out += ["### Question", "", text_of(m).strip(), ""]
        elif isinstance(m, AIMessage):
            who = getattr(m, "name", None) or "assistant"
            out += [f"**{who}**", "", text_of(m).strip(), ""]

    out += ["---", "", "## Evidence log", "",
            "Every check, query and retrieval executed during this engagement, in order, as "
            "recorded in the audit trail. `status` is returned by the check itself, not by "
            "the model.", ""]

    rows = evidence_rows(spans)
    if rows:
        out += evidence_table_md(rows)
    else:
        out.append("_Nothing was executed in this engagement: the replies above are narration._")

    if routes:
        out += ["", "### Routing", "",
                "Why each worker was chosen, as recorded by the supervisor.", "",
                "| Step | Routed to | Reason |", "|---|---|---|"]
        for i, r in enumerate(routes, 1):
            reason = str(r.get("reason") or "—").replace("|", "\\|")
            out.append(f"| {i} | {r.get('next','—')} | {reason[:200]} |")

    out += ["", "---", "",
            "_All data in this system is synthetic. Generated by an automated assessment; "
            "findings require human review before they are relied upon._", ""]
    return "\n".join(out)


def workpaper_filename(prefix: str, thread_id: str) -> str:
    return f"{prefix}-{thread_id}-{datetime.now(timezone.utc):%Y%m%d-%H%M}.md"


def trail_export(thread_id: str, audit) -> str:
    """The raw audit trail for this engagement, one JSON object per line."""
    return "\n".join(json.dumps(s, default=str) for s in audit.read(thread_id))
