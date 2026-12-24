# *** HARNESS ***
#
# "A raw model is not an agent. It becomes one once a harness gives it state, tool
# execution, feedback loops, and enforceable constraints." (Day 1)
#
# This module is the deterministic scaffolding around the model:
#   1. Policy      - structural gating loaded from policies.yaml: which worker may call
#                    which tool, in which environment, at which tier (read / draft / act).
#                    (Day 5 "Policy Server", Day 3 read/draft/act ladder)
#   2. Guarded     - the pre-tool-call hook. Every tool call passes through it: policy
#      tool node    check -> argument hygiene -> execute -> audit. A denied call returns a
#                    "Policy Violation" ToolMessage so the model can self-correct.
#                    (Day 1 "hooks", Day 4 pillar 4)
#   3. Audit trail - JSONL spans (route / model / tool) with tokens, latency and status,
#                    attributable to a thread and a worker. (Day 4 pillars 6 & 7)
#
# Nothing here calls an LLM. It is the part of the system that is tested, not evaluated.

import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, TypedDict

import yaml
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from .config import PACKAGE_DIR

POLICY_PATH = Path(os.environ.get("AGENT_POLICY_PATH", PACKAGE_DIR / "policies.yaml"))
AUDIT_PATH = Path(os.environ.get("AGENT_AUDIT_PATH", PACKAGE_DIR / "data" / "audit" / "trace.jsonl"))
AGENT_ENV = os.environ.get("AGENT_ENV", "dev")

TIERS = ("read_only", "draft_only", "action_allowed")


# ----------------------------------------------------------------------------- policy

class PolicyViolation(Exception):
    pass


class Policy:
    """Structural gating (Day 5): deterministic, no LLM involved."""

    def __init__(self, config: dict, env: str = AGENT_ENV):
        self.config = config
        self.env = env
        self.workers: dict = config.get("workers", {})
        self.environments: dict = config.get("environments", {})
        self.evidence_catalogue: dict[str, str] = config.get("evidence_catalogue") or {}
        for name, spec in self.workers.items():
            if spec.get("tier") not in TIERS:
                raise ValueError(f"policy: worker {name} has invalid tier {spec.get('tier')!r}; expected one of {TIERS}")

    @classmethod
    def load(cls, path: Path = POLICY_PATH, env: str = AGENT_ENV) -> "Policy":
        with open(path) as f:
            return cls(yaml.safe_load(f) or {}, env=env)

    def tier(self, worker: str) -> str:
        return self.workers.get(worker, {}).get("tier", "read_only")

    def allowed_tools(self, worker: str) -> list[str]:
        return list(self.workers.get(worker, {}).get("allowed_tools", []))

    def blocked_in_env(self, tool: str) -> bool:
        return tool in self.environments.get(self.env, {}).get("blocked_tools", [])

    def is_tool_allowed(self, worker: str, tool: str) -> bool:
        if self.blocked_in_env(tool):
            return False
        return tool in self.allowed_tools(worker)

    def requires_approval(self, worker: str, tool: str) -> bool:
        """Action-allowed tools are gated behind explicit human approval (HITL checkpoint)."""
        return tool in self.workers.get(worker, {}).get("requires_approval", [])

    def check_tools_declared(self, worker: str, tools: list) -> list:
        """Fail loudly at construction if code binds a tool the policy never declared."""
        declared = set(self.allowed_tools(worker))
        undeclared = [t.name for t in tools if t.name not in declared]
        if undeclared:
            raise PolicyViolation(f"{worker} binds tools not declared in policies.yaml: {undeclared}")
        return [t for t in tools if not self.blocked_in_env(t.name)]


# ----------------------------------------------------------------------------- audit trail

class AuditLog:
    """Append-only JSONL trace. One record per span, attributable to thread + worker.

    Sharded, because the trail is also the spend ledger. agents/budget.py computes spend by
    reading it back, so where it lives decides whether a spend cap means anything:

      - On a container filesystem it is per-instance and lost on restart. On Cloud Run at
        --min-instances 0 that makes a "monthly" cap really "since this container started".
      - Pointed at shared storage (AGENT_AUDIT_PATH on a mounted bucket) it survives, but
        two instances appending to one object corrupt each other - object stores do not
        have append semantics.

    So each process writes its own file and every read globs them all. AGENT_AUDIT_SHARD
    names the shard; "auto" takes a per-process id, which is what a container wants. Unset
    means one file, exactly as before, which is what a laptop wants.
    """

    def __init__(self, path: Path = AUDIT_PATH):
        path = Path(path)
        self.dir = path.parent
        self.pattern = f"{path.stem}*{path.suffix}"
        shard = os.environ.get("AGENT_AUDIT_SHARD", "")
        if shard == "auto":
            shard = uuid.uuid4().hex[:8]
        self.path = self.dir / f"{path.stem}-{shard}{path.suffix}" if shard else path
        self.dir.mkdir(parents=True, exist_ok=True)

    def write(self, record: dict) -> None:
        record = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "env": AGENT_ENV, **record}
        with open(self.path, "a") as f:
            f.write(json.dumps(record, default=str) + "\n")

    @contextmanager
    def span(self, kind: str, thread_id: str, worker: str, **fields):
        t0 = time.perf_counter()
        rec = {"span": kind, "thread_id": thread_id, "worker": worker, **fields}
        try:
            yield rec
            rec.setdefault("status", "ok")
        except Exception as exc:
            rec["status"] = "error"
            rec["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            rec["duration_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            self.write(rec)

    def read(self, thread_id: str | None = None) -> list[dict]:
        """Every shard, merged in timestamp order.

        Ordering matters beyond tidiness: tool_trajectory feeds the trajectory evals, and
        ui_stream selects a turn with `ts >= started`. File order would interleave shards
        arbitrarily; timestamp order is the order things actually happened.
        """
        rows: list[dict] = []
        for shard in sorted(self.dir.glob(self.pattern)):
            try:
                text = shard.read_text()
            except OSError:          # a shard being written by another instance, or vanished
                continue
            for line in text.splitlines():
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue         # a partially flushed final line; the rest is still good
        rows.sort(key=lambda r: r.get("ts") or "")
        return [r for r in rows if thread_id is None or r.get("thread_id") == thread_id]

    def tool_trajectory(self, thread_id: str) -> list[dict]:
        """Ordered tool calls for a thread - the input to trajectory evals."""
        return [{"worker": r["worker"], "tool": r["tool"], "args": r.get("args", {}), "status": r.get("status")}
                for r in self.read(thread_id) if r.get("span") == "tool"]


def thread_id_of(config: RunnableConfig | None) -> str:
    return str(((config or {}).get("configurable") or {}).get("thread_id", "no-thread"))


def text_of(message: BaseMessage) -> str:
    """The visible text of a worker's reply, with thinking and other non-text blocks dropped.

    With adaptive thinking on, a final reply is a list of content blocks rather than a string.
    Handed to st.markdown or to the workpaper, that list prints as a Python repr - and it also
    carries the model's private reasoning into a document an auditor reads. Both are fixed by
    taking the text once, at the boundary where a worker's answer becomes the team's answer.

    The worker's own loop keeps the raw blocks: the Messages API needs them intact when tool
    results are passed back within a turn. Only what leaves the worker is flattened.
    """
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    return "\n".join(
        b.get("text", "") for b in content
        if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


def usage_of(message: BaseMessage) -> dict:
    u = getattr(message, "usage_metadata", None) or {}
    return {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}


# ----------------------------------------------------------------------------- argument hygiene

SECRET_PATTERNS = [
    re.compile(r"(?i)\b(sk-ant-[a-z0-9\-]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})\b"),
    re.compile(r"(?i)\b(password|secret|api[_-]?key|token)\s*[:=]\s*\S+"),
]


def sanitize_args(args: dict) -> tuple[dict, list[str]]:
    """Context hygiene (Day 5): refuse tool arguments that carry credential-shaped strings.
    Returns (args, violations)."""
    violations = []
    for k, v in args.items():
        if isinstance(v, str):
            for pat in SECRET_PATTERNS:
                if pat.search(v):
                    violations.append(f"argument {k!r} looks like it contains a credential")
                    break
    return args, violations


# ----------------------------------------------------------------------------- guarded tool worker

class WorkerState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _summarize(result) -> str:
    if isinstance(result, dict):
        return json.dumps({k: result[k] for k in ("test", "status", "verdict", "detail") if k in result}, default=str)[:300]
    return str(result)[:300]


def create_tool_worker(llm, tools: list, system_prompt: str, worker_name: str,
                       policy: Policy | None = None, audit: AuditLog | None = None):
    """LLM -> (guarded tools -> LLM)* -> final answer.

    Same shape as LangGraph's prebuilt ToolNode loop, with the pre-tool-call hook
    (policy + hygiene + audit) that the prebuilt node does not have."""
    policy = policy or Policy.load()
    audit = audit or AuditLog()
    tools = policy.check_tools_declared(worker_name, tools)
    tools_by_name = {t.name: t for t in tools}
    llm_with_tools = llm.bind_tools(tools)

    def call_model(state: WorkerState, config: RunnableConfig):
        messages = list(state["messages"])
        # Claude 5 rejects assistant prefill: the request must end on a user turn. When the
        # team conversation ends on another worker's reply, hand off with a user turn that
        # is sent to the model but not stored in state.
        if messages and isinstance(messages[-1], AIMessage) and not messages[-1].tool_calls:
            messages.append(HumanMessage(
                content=f"You are {worker_name}. Act on the latest user request using the "
                        "conversation above."))
        with audit.span("model", thread_id_of(config), worker_name) as rec:
            response = llm_with_tools.invoke([SystemMessage(content=system_prompt)] + messages)
            rec.update(usage_of(response))
            rec["tool_calls"] = [tc["name"] for tc in getattr(response, "tool_calls", [])]
        return {"messages": [response]}

    def guarded_tools(state: WorkerState, config: RunnableConfig):
        last: AIMessage = state["messages"][-1]
        out = []
        for call in last.tool_calls:
            name, args, call_id = call["name"], dict(call.get("args") or {}), call["id"]
            with audit.span("tool", thread_id_of(config), worker_name, tool=name, args=args) as rec:
                if not policy.is_tool_allowed(worker_name, name):
                    rec["status"] = "denied"
                    content = f"Policy Violation: {worker_name} may not call {name} in env {policy.env}."
                elif policy.requires_approval(worker_name, name) and not (config or {}).get("configurable", {}).get("approved_tools", {}).get(name):
                    rec["status"] = "awaiting_approval"
                    content = f"Human approval required before {name} can run (action-allowed tier). Describe the intended action and stop."
                else:
                    _, violations = sanitize_args(args)
                    if violations:
                        rec["status"] = "denied"
                        content = "Policy Violation: " + "; ".join(violations)
                    else:
                        result = tools_by_name[name].invoke(args)
                        rec["status"] = result.get("status", "ok") if isinstance(result, dict) else "ok"
                        rec["result"] = _summarize(result)
                        content = json.dumps(result, default=str) if not isinstance(result, str) else result
            out.append(ToolMessage(content=content, name=name, tool_call_id=call_id))
        return {"messages": out}

    def route(state: WorkerState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    workflow = StateGraph(WorkerState)
    workflow.add_node("worker", call_model)
    workflow.add_node("tools", guarded_tools)
    workflow.add_edge(START, "worker")
    workflow.add_conditional_edges("worker", route, {"tools": "tools", END: END})
    workflow.add_edge("tools", "worker")
    return workflow.compile()
