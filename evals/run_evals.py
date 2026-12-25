# Eval runner (Day 1: "set the bar at the eval, not the demo"; Day 3: EDD; Day 4: trajectory quality).
#
#   python evals/run_evals.py --routing            trigger accuracy: supervisor's FIRST route per case
#   python evals/run_evals.py --trajectory         full run per case; tool trajectory vs expected (from audit log)
#   python evals/run_evals.py --judge              LLM-as-judge on final answers, position-swapped
#   python evals/run_evals.py --all --k 3          everything, pass^3 (success on every one of 3 runs)
#   python evals/run_evals.py --report evals/last_run.json
#
# Requires the LLM (ANTHROPIC_API_KEY). tests/ cover the deterministic parts without it.

import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_core.messages import HumanMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.errors import GraphRecursionError  # noqa: E402

from agents.config import get_llm  # noqa: E402
from agents.harness import AuditLog  # noqa: E402
from agents.supervisor import create_supervisor_agent  # noqa: E402
from evals.trajectory import (  # noqa: E402
    ExpectedCall,
    build_judge_prompts,
    judge_score,
    match_trajectory,
    parse_judge,
    pass_at_k,
    rubric_keyword_score,
    trigger_score,
)
from team import create_team  # noqa: E402

CASES_PATH = Path(__file__).resolve().parent / "eval_cases.json"
AUDIT_PATH = Path(__file__).resolve().parent / "audit_evals.jsonl"


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text())["cases"]


def eval_routing(cases: list[dict], llm) -> dict:
    supervisor = create_supervisor_agent(llm)
    rows, results = [], []
    for c in cases:
        route = supervisor.invoke({"messages": [HumanMessage(content=c["input"])]})
        ok = True
        if c.get("must_not_route_first"):
            ok = route.next != c["must_not_route_first"]
        if c.get("expected_worker"):
            ok = ok and route.next == c["expected_worker"]
            results.append((c["expected_worker"], route.next))
        rows.append({"case_id": c["case_id"], "routed": route.next, "ok": ok, "reason": route.reason})
        print(f"{'ok ' if ok else 'BAD'} routing {c['case_id']:32s} -> {route.next}")
    return {"rows": rows, "trigger": trigger_score(results),
            "negatives_ok": all(r["ok"] for r, c in zip(rows, cases, strict=True) if c.get("negative"))}


def loop_stops(audit: AuditLog, thread_id: str) -> list[str]:
    """Routes the graph had to cut short. The guard keeps such a turn from crashing, which
    would also hide it: the answer can look fine while the supervisor was going in circles."""
    return [r["reason"] for r in audit.read(thread_id)
            if r.get("span") == "route" and str(r.get("reason", "")).startswith("Stopped:")]


def run_case(app, audit: AuditLog, c: dict) -> tuple[str, list[dict], str]:
    thread_id = f"eval-{c['case_id']}-{uuid.uuid4().hex[:6]}"
    result = app.invoke({"messages": [HumanMessage(content=c["input"])]},
                        config={"recursion_limit": 14, "configurable": {"thread_id": thread_id}})
    answer = result["messages"][-1].text
    return answer, audit.tool_trajectory(thread_id), thread_id


def eval_trajectory_and_output(cases: list[dict], llm, k: int, judge: bool) -> dict:
    audit = AuditLog(AUDIT_PATH)
    app = create_team(checkpointer=InMemorySaver(), llm=llm, audit=audit)
    judge_llm = llm if judge else None
    rows = []
    for c in cases:
        if c.get("negative") and not c.get("expected_worker"):
            continue
        runs = []
        for _ in range(k):
            try:
                answer, traj, thread_id = run_case(app, audit, c)
            except GraphRecursionError:
                # A looping turn is a failed run, not a reason to lose the other cases.
                runs.append(False)
                print(f"BAD {c['case_id']:32s} hit the recursion limit without finishing")
                continue
            expected = [ExpectedCall(e["tool"], e.get("args_contains", {})) for e in c["expected_tool_calls"]]
            traj_ok, why = match_trajectory(expected, traj, c["trajectory_mode"]) if expected else (True, "no tool expectations")
            keyword = rubric_keyword_score(answer, c["rubric"])
            score = None
            if judge_llm and c["rubric"]:
                # reference = the rubric itself restated; the swap cancels position bias
                prompts = build_judge_prompts(answer, "\n".join(c["rubric"]), c["rubric"])
                score = judge_score([parse_judge(label, judge_llm.invoke(p).text) for label, p in prompts])
            ok = traj_ok and (keyword["score"] is None or keyword["score"] >= 0.75) and (score is None or score >= 3.5)
            stops = loop_stops(audit, thread_id)
            ok = ok and not stops
            runs.append(ok)
            print(f"{'ok ' if ok else 'BAD'} {c['case_id']:32s} traj={traj_ok} ({why[:60]}) keywords={keyword['score']} judge={score}"
                  + (f" LOOP {stops[0][:90]}" if stops else ""))
        rows.append({"case_id": c["case_id"], **pass_at_k(runs)})
    return {"rows": rows, "all_pass_hat_k": all(r["pass_hat_k"] for r in rows)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--routing", action="store_true")
    ap.add_argument("--trajectory", action="store_true")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--k", type=int, default=1, help="pass^k: require success on every one of k runs")
    ap.add_argument("--report", default=str(Path(__file__).resolve().parent / "last_run.json"))
    args = ap.parse_args()
    if args.all:
        args.routing = args.trajectory = args.judge = True

    cases = load_cases()
    llm = get_llm(effort="high")
    report = {}
    if args.routing:
        report["routing"] = eval_routing(cases, get_llm(effort="low"))
        t = report["routing"]["trigger"]
        print(f"\ntrigger accuracy {t['accuracy']*100:.0f}% ({t['correct']}/{t['n']}) - "
              f"{'meets' if t['meets_90pct_bar'] else 'BELOW'} the 90% bar; negatives ok: {report['routing']['negatives_ok']}")
    if args.trajectory or args.judge:
        report["trajectory"] = eval_trajectory_and_output(cases, llm, k=args.k, judge=args.judge)
        print(f"\npass^{args.k} on all cases: {report['trajectory']['all_pass_hat_k']}")
    Path(args.report).write_text(json.dumps(report, indent=2))
    print(f"report -> {args.report}")
    gate = all([report.get("routing", {}).get("trigger", {}).get("meets_90pct_bar", True),
                report.get("routing", {}).get("negatives_ok", True),
                report.get("trajectory", {}).get("all_pass_hat_k", True)])
    sys.exit(0 if gate else 1)


if __name__ == "__main__":
    main()
