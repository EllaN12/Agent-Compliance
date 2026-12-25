# Harness + eval-scoring tests - no LLM, no API key.
# Run from the project directory:  python tests/test_harness.py

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_core.language_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from langchain_core.tools import tool  # noqa: E402

from agents.control_validator import VALIDATOR_TOOLS  # noqa: E402
from agents.harness import AuditLog, Policy, PolicyViolation, create_tool_worker, sanitize_args  # noqa: E402
from evals.trajectory import (  # noqa: E402
    ExpectedCall,
    build_judge_prompts,
    match_trajectory,
    parse_judge,
    pass_at_k,
    rubric_keyword_score,
    trigger_score,
)

REAL_WORKERS = {"Control_Validator": VALIDATOR_TOOLS}
FIRST_WORKER = "Control_Validator"
FIRST_TOOL_ARGS = {}                       # list_evidence_files takes no arguments
WRITER = "Remediation_Writer"


failures = 0


def check(label, cond, detail=""):
    global failures
    failures += not cond
    print(f"{'ok ' if cond else 'BAD'} {label} {detail}")


class ScriptedLLM(BaseChatModel):
    """Returns pre-scripted AIMessages so the guarded worker loop runs offline."""
    script: list
    calls: int = 0

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        msg = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


@tool
def forbidden_tool(x: str) -> dict:
    """A tool no worker is allowed to call."""
    return {"status": "ok"}


@tool
def dangerous_action(target: str) -> dict:
    """An action-allowed tool that must be gated behind human approval."""
    return {"status": "ok", "detail": f"acted on {target}"}


# ---------------------------------------------------------------- policy: every bound tool is declared
policy = Policy.load()
for worker, tools in REAL_WORKERS.items():
    try:
        policy.check_tools_declared(worker, tools)
        check(f"policy declares every tool bound by {worker}", True)
    except PolicyViolation as exc:
        check(f"policy declares every tool bound by {worker}", False, str(exc))
try:
    policy.check_tools_declared(FIRST_WORKER, [forbidden_tool])
    check("undeclared tool rejected", False)
except PolicyViolation:
    check("undeclared tool rejected at construction", True)

prod = Policy(policy.config, env="prod")
differs = [(w, t) for w in policy.workers for t in policy.allowed_tools(w)
           if prod.is_tool_allowed(w, t) != policy.is_tool_allowed(w, t)
           or prod.requires_approval(w, t) != policy.requires_approval(w, t)]
check("prod and dev allow exactly the same tools", not differs, str(differs))
# The writer is the team's only action_allowed worker: it may file a ticket, and every
# tool it may file with must be gated behind human approval.
check("writer is action_allowed", policy.tier(WRITER) == "action_allowed")
check("every writer tool requires approval",
      bool(policy.allowed_tools(WRITER))
      and all(policy.requires_approval(WRITER, t) for t in policy.allowed_tools(WRITER)),
      policy.allowed_tools(WRITER))
check("no read_only worker may act",
      all(policy.allowed_tools(w) == [] or policy.tier(w) == "read_only"
          for w in policy.workers if policy.tier(w) == "read_only"))

# ---------------------------------------------------------------- guarded worker loop (offline)
with tempfile.TemporaryDirectory() as tmp:
    audit = AuditLog(Path(tmp) / "trace.jsonl")
    # 1. worker calls one allowed tool and one forbidden tool, then answers
    first_tool = policy.allowed_tools(FIRST_WORKER)[0]
    script = [
        AIMessage(content="", tool_calls=[
            {"name": first_tool, "args": FIRST_TOOL_ARGS, "id": "c1"},
            {"name": "forbidden_tool", "args": {"x": "1"}, "id": "c2"},
        ]),
        AIMessage(content="done"),
    ]
    worker = create_tool_worker(ScriptedLLM(script=script), REAL_WORKERS[FIRST_WORKER], "sys", FIRST_WORKER,
                                policy=policy, audit=audit)
    out = worker.invoke({"messages": [HumanMessage(content="go")]}, config={"configurable": {"thread_id": "t1"}})
    tool_msgs = [m for m in out["messages"] if isinstance(m, ToolMessage)]
    check("allowed tool executed", any(m.name == first_tool and "Policy Violation" not in m.content for m in tool_msgs))
    check("forbidden tool denied with Policy Violation", any(m.name == "forbidden_tool" and "Policy Violation" in m.content for m in tool_msgs))
    traj = audit.tool_trajectory("t1")
    check("audit trail has both tool spans", [t["tool"] for t in traj] == [first_tool, "forbidden_tool"], str([t["tool"] for t in traj]))
    check("denied call recorded as denied", traj[1]["status"] == "denied")
    spans = audit.read("t1")
    check("model spans recorded with token fields", any(s["span"] == "model" and "input_tokens" in s for s in spans))

    # 2. action-allowed tool is gated until approved
    gated = Policy({"workers": {"Actor": {"tier": "action_allowed", "allowed_tools": ["dangerous_action"],
                                          "requires_approval": ["dangerous_action"]}}}, env="dev")
    script = [AIMessage(content="", tool_calls=[{"name": "dangerous_action", "args": {"target": "prod-db"}, "id": "a1"}]),
              AIMessage(content="stopped")]
    actor = create_tool_worker(ScriptedLLM(script=script), [dangerous_action], "sys", "Actor", policy=gated, audit=audit)
    out = actor.invoke({"messages": [HumanMessage(content="do it")]}, config={"configurable": {"thread_id": "t2"}})
    tm = [m for m in out["messages"] if isinstance(m, ToolMessage)][0]
    check("action tool blocked pending approval", "approval required" in tm.content.lower())
    out = create_tool_worker(ScriptedLLM(script=script), [dangerous_action], "sys", "Actor", policy=gated, audit=audit).invoke(
        {"messages": [HumanMessage(content="do it")]},
        config={"configurable": {"thread_id": "t3", "approved_tools": {"dangerous_action": True}}})
    tm = [m for m in out["messages"] if isinstance(m, ToolMessage)][0]
    check("action tool runs once approved", "acted on prod-db" in tm.content)

    # 3. argument hygiene
    _, v = sanitize_args({"note": "key AKIAABCDEFGHIJKLMNOP leaked"})
    check("credential-shaped argument flagged", bool(v))
    _, v = sanitize_args({"table": "trades"})
    check("clean argument passes", not v)

# ---------------------------------------------------------------- eval scoring
actual = [{"tool": "a", "args": {"x": 1}}, {"tool": "b", "args": {}}, {"tool": "c", "args": {}}]
check("EXACT match", match_trajectory([ExpectedCall("a", {"x": 1}), ExpectedCall("b"), ExpectedCall("c")], actual, "EXACT")[0])
check("EXACT rejects extra call", not match_trajectory([ExpectedCall("a"), ExpectedCall("b")], actual, "EXACT")[0])
check("IN_ORDER subsequence", match_trajectory([ExpectedCall("a"), ExpectedCall("c")], actual, "IN_ORDER")[0])
check("IN_ORDER rejects wrong order", not match_trajectory([ExpectedCall("c"), ExpectedCall("a")], actual, "IN_ORDER")[0])
check("ANY_ORDER accepts any order", match_trajectory([ExpectedCall("c"), ExpectedCall("a")], actual, "ANY_ORDER")[0])
check("args_contains mismatch fails", not match_trajectory([ExpectedCall("a", {"x": 2})], actual, "ANY_ORDER")[0])
t = trigger_score([("W1", "W1"), ("W2", "W2"), ("W3", "W1")])
check("trigger accuracy computed", t["accuracy"] == 0.667 and not t["meets_90pct_bar"])
check("pass^k requires every run", pass_at_k([True, True, False])["pass_hat_k"] is False and pass_at_k([True, True])["pass_hat_k"] is True)
p = build_judge_prompts("ans", "ref", ["r1"])
check("judge prompts are position-swapped", p[0][0] == "A" and "CANDIDATE A:\nans" in p[0][1] and "CANDIDATE B:\nans" in p[1][1])
check("judge score parsed", parse_judge("A", "ITEMS: A\nSCORE_A: 4") == 4 and parse_judge("B", "nothing") is None)
check("rubric keyword proxy", rubric_keyword_score("The verdict is NOT_BLESSED on 2026-08-14", ["x. must_mention: NOT_BLESSED", "y. must_mention: 2026-08-14|other", "no marker"])["score"] == 1.0)

# eval cases file is well-formed and every expected tool is declared in the policy
cases = json.loads((Path(__file__).resolve().parent.parent / "evals" / "eval_cases.json").read_text())["cases"]
bad = [(c["case_id"], e["tool"]) for c in cases if c.get("expected_worker")
       for e in c["expected_tool_calls"] if e["tool"] not in policy.allowed_tools(c["expected_worker"])]
check(f"{len(cases)} eval cases reference only declared tools", not bad, str(bad))
check("eval set has negative trigger cases", any(c.get("negative") for c in cases))

print("\nALL PASS" if not failures else f"\n{failures} FAILURE(S)")
sys.exit(1 if failures else 0)
