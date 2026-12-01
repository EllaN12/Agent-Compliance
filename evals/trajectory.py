# Deterministic scoring for agent evals (Day 3 "Evaluation Toolkit", Day 4 "trajectory quality").
#
# Tests check the tools (deterministic). Evals check the non-deterministic parts:
#   trigger    - did the supervisor route to the right worker (positive AND negative cases)?
#   trajectory - did the worker call the right tools, in the right order (EXACT / IN_ORDER / ANY_ORDER)?
#   output     - does the final answer satisfy a rubric (LLM-as-judge, position-swapped)?
#   pass^k     - did it succeed on every one of k runs, not just once?
#
# Nothing in this module calls a model; run_evals.py supplies the trajectories and judge calls.

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

TrajectoryMode = Literal["EXACT", "IN_ORDER", "ANY_ORDER"]


@dataclass
class ExpectedCall:
    tool: str
    args_contains: dict = field(default_factory=dict)  # subset match on arguments

    def matches(self, actual: dict) -> bool:
        if actual.get("tool") != self.tool:
            return False
        args = actual.get("args") or {}
        return all(str(args.get(k)) == str(v) for k, v in self.args_contains.items())


def match_trajectory(expected: list[ExpectedCall], actual: list[dict], mode: TrajectoryMode) -> tuple[bool, str]:
    """Compare expected tool calls with the audit-log trajectory.
    EXACT: same calls, same order, nothing else. IN_ORDER: expected appear as an ordered
    subsequence. ANY_ORDER: every expected call appears somewhere (read-only tier)."""
    if mode == "EXACT":
        if len(expected) != len(actual):
            return False, f"expected {len(expected)} calls, got {len(actual)}: {[a['tool'] for a in actual]}"
        for i, (e, a) in enumerate(zip(expected, actual, strict=True)):
            if not e.matches(a):
                return False, f"position {i}: expected {e.tool}{e.args_contains or ''}, got {a['tool']}{a.get('args') or ''}"
        return True, "exact match"
    if mode == "IN_ORDER":
        i = 0
        for a in actual:
            if i < len(expected) and expected[i].matches(a):
                i += 1
        if i < len(expected):
            return False, f"missing (in order) from {expected[i].tool}: got {[a['tool'] for a in actual]}"
        return True, "ordered subsequence match"
    if mode == "ANY_ORDER":
        missing = [e.tool for e in expected if not any(e.matches(a) for a in actual)]
        if missing:
            return False, f"missing {missing}: got {[a['tool'] for a in actual]}"
        return True, "all expected calls present"
    raise ValueError(f"unknown trajectory mode {mode}")


def trigger_score(results: list[tuple[str, str]]) -> dict:
    """results: [(expected_worker, routed_worker)]. Reports accuracy against the 90% bar."""
    correct = sum(1 for e, r in results if e == r)
    n = len(results)
    acc = correct / n if n else 0.0
    return {"n": n, "correct": correct, "accuracy": round(acc, 3), "meets_90pct_bar": acc >= 0.90}


def pass_at_k(run_results: list[bool]) -> dict:
    """pass^k: success on EVERY run. pass@1 for comparison."""
    k = len(run_results)
    return {"k": k, "pass_hat_k": all(run_results) if k else False,
            "pass_rate": round(sum(run_results) / k, 3) if k else 0.0}


JUDGE_PROMPT = """You are grading an AI worker's answer against a rubric. Two candidate answers follow,
labelled A and B. One is the answer under test, the other is a reference. For EACH rubric
item, say which candidate satisfies it better (A, B, or TIE). Then give an overall score 1-5
for candidate {label} only.

RUBRIC:
{rubric}

CANDIDATE A:
{a}

CANDIDATE B:
{b}

Respond in exactly this format:
ITEMS: <comma-separated A/B/TIE per rubric item>
SCORE_{label}: <1-5>
"""


def build_judge_prompts(answer: str, reference: str, rubric: list[str]) -> list[tuple[str, str]]:
    """Position-swapped pair (Day 3 non-negotiable): the answer under test is A in one prompt
    and B in the other, so ordering bias cancels."""
    rubric_text = "\n".join(f"{i+1}. {r}" for i, r in enumerate(rubric))
    return [
        ("A", JUDGE_PROMPT.format(label="A", rubric=rubric_text, a=answer, b=reference)),
        ("B", JUDGE_PROMPT.format(label="B", rubric=rubric_text, a=reference, b=answer)),
    ]


def parse_judge(label: str, text: str) -> int | None:
    m = re.search(rf"SCORE_{label}\s*:\s*([1-5])", text)
    return int(m.group(1)) if m else None


def judge_score(scores: list[int | None]) -> float | None:
    valid = [s for s in scores if s is not None]
    return round(sum(valid) / len(valid), 2) if valid else None


def rubric_keyword_score(answer: str, rubric: list[str]) -> dict:
    """Cheap offline proxy for output quality: each rubric item may carry `must_mention: x|y`
    markers; the item passes if any alternative appears in the answer (case-insensitive)."""
    hits, checks = 0, 0
    for item in rubric:
        m = re.search(r"must_mention:\s*(.+)$", item)
        if not m:
            continue
        checks += 1
        if any(alt.strip().lower() in answer.lower() for alt in m.group(1).split("|")):
            hits += 1
    return {"checked": checks, "hit": hits, "score": round(hits / checks, 2) if checks else None}
