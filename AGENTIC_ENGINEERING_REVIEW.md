# Requirements Traceability Matrix — Google 5-Day Agentic Engineering Series

**System under review:** Agentic Compliance Team — this repository
**Requirement sources:** Google Agentic Engineering series, May 2026 — Day 1 *The New SDLC with
Vibe Coding*, Day 2 *Agent Tools & Interoperability*, Day 3 *Agent Skills*, Day 4 *Vibe Coding
Agent Security and Evaluation*, Day 5 *Spec-Driven Production Grade Development*.
**Assessment date:** 2026-09-23 · **Assessed by:** architecture self-review

> The sibling Model & Analytics Audit Team shares the harness, policy and eval design
> (rows D1-07 … D5-06) and maintains its own copy of this matrix.

## How to read this

Each requirement carries a stable ID so it can be cited in a commit message or a PR. A
requirement is **Met** only when there is a named implementation *and* a named verification —
a file alone is an assertion, not evidence.

| Status | Meaning |
|---|---|
| **Met** | Implemented and verified by a test, an eval case, or a reproducible command |
| **Partially met** | Implemented, but with a stated limitation recorded in Open Items |
| **Deferred** | Applicable and not implemented; a dated decision, listed in Open Items |
| **Not applicable** | The requirement's precondition does not exist in this design |

## Summary

| Day | Requirements | Met | Partially met | Deferred | N/A |
|---|---|---|---|---|---|
| Day 1 — The New SDLC | 11 | 9 | 1 | 1 | 0 |
| Day 2 — Tools & Interoperability | 8 | 6 | 0 | 2 | 0 |
| Day 3 — Agent Skills | 10 | 6 | 3 | 1 | 0 |
| Day 4 — Security & Evaluation | 13 | 8 | 3 | 1 | 1 |
| Day 5 — Spec-Driven Production | 10 | 8 | 1 | 1 | 0 |
| **Total** | **52** | **37** | **8** | **6** | **1** |

Verification suite at assessment date: **21 pytest tests** (`test_closed_loop.py`,
`test_corpus_and_retrieval.py`) plus **2 script-style suites** (`test_harness.py`,
`test_validator_tools.py`), all passing. The eval suite is implemented but has **not yet been
executed against a live model endpoint** — see OI-01, the one open item that gates every
claim about non-deterministic behaviour.

---

## Day 1 — The New SDLC (agentic engineering, context, harness)

| ID | Requirement | Status | Implementation | Verified by |
|---|---|---|---|---|
| D1-01 | An agent has five parts: model, tools, memory, orchestration, deployment | Met | `agents/_claude_aws.py`; worker tool modules; `SqliteSaver` in `team.py`; `team.py` graph; `Dockerfile` + `DEPLOY.md` | Graph compiles; app boots and serves `/_stcore/health` |
| D1-02 | Tests verify the deterministic parts | Met | 4 test modules covering tools, harness, corpus, closed loop | 21 pytest tests + 2 script suites, all passing |
| D1-03 | Evals verify the non-deterministic parts (trajectory, tool choice, output) | **Partially met** | `evals/eval_cases.json` (6 cases, 2 negative), `evals/trajectory.py`, `evals/run_evals.py` | Scoring logic unit-tested; **never run live** → OI-01 |
| D1-04 | A rule file supplies static context | Met | `AGENTS.md` — stack, conventions, 7 hard rules, workflow, file map | Referenced by CI; hard rules enforced in code (D4-04) |
| D1-05 | Six context types: instructions, knowledge, memory, examples, tools, guardrails | Met | Prompts; real framework corpus via `agents/corpus.py`; checkpointer; `input_examples` on tool schemas; `@tool` definitions; `policies.yaml` | `test_corpus_and_retrieval.py` (11 tests) |
| D1-06 | Static and dynamic context are separated deliberately | Met | Static: system prompts, tool schemas. Dynamic: retrieved chunks, tool results, checkpointed history | Prefix measured at 0.9–1.5 K tokens/worker |
| D1-07 | The harness runs deterministic hooks at lifecycle points | Met | `agents/harness.py::guarded_tools` — policy → argument hygiene → execute → audit, before every call | `test_harness.py`: denied call returns Policy Violation, is audited |
| D1-08 | The harness provides observability (logs, traces, cost) | Met | `AuditLog` JSONL spans `route / worker / model / tool` with tokens, latency, status | `test_harness.py` asserts spans and token fields; surfaced live in the UI |
| D1-09 | Factory model: specs → agents → quality gates → feedback → guardrails | Met | `specs/` → `agents/` → `tests/` + `evals/` → `.github/workflows/` → `policies.yaml` | CI runs the chain on every push |
| D1-10 | Route work by complexity; manage token economics | Met | Supervisor `effort=low`, workers `effort` from `CLAUDE_EFFORT`; prompt caching on by default; `CLAUDE_MODEL` selects Opus 5 / Sonnet 5 | Request payload asserted to carry `cache_control` and the right `effort` |
| D1-11 | Adopt open standards for tools and inter-agent calls | Deferred | — | → OI-04 |

## Day 2 — Tools & Interoperability

| ID | Requirement | Status | Implementation | Verified by |
|---|---|---|---|---|
| D2-01 | Specialize internally: focused prompts, disjoint tool subsets | Met | 4 workers; `policies.yaml` gives each a disjoint allowlist | `test_harness.py` rejects any tool a worker did not declare |
| D2-02 | Scope tool access; do not connect to production | Met | Read-only SQLite (`mode=ro`), `is_safe_select`, evidence-path allowlist; all data synthetic | `test_harness.py` traversal guard; read-only engine refuses writes |
| D2-03 | Never hardcode credentials | Met | Env vars / `credentials.yml` outside the tree; `sanitize_args` refuses credential-shaped arguments | `test_harness.py` hygiene tests; CI secret scan |
| D2-04 | Show tool inputs to a human before acting (HITL) | Met | `requires_approval` on `create_jira_ticket`; blocked until `approved_tools` present in run config | `test_harness.py` + `test_closed_loop.py`: blocked without approval, runs with it |
| D2-05 | Log tool usage for audit | Met | Every call → `data/audit/trace.jsonl` with args, status, latency | `test_harness.py` trajectory assertions |
| D2-06 | Return interactive artifacts, not raw JSON (A2UI pattern) | Met | `ChartSpec` → `plotly.express` (tool-as-template); streaming UI renders routing, tool calls, tokens live | App boots; `ui_stream.py` verified against real LangGraph event shapes |
| D2-07 | Expose tools over MCP rather than bespoke wrappers | Deferred | Tools are LangChain `@tool` | → OI-04 |
| D2-08 | Expose the team as an A2A agent with an Agent Card | Deferred | — | → OI-04 |

## Day 3 — Agent Skills

| ID | Requirement | Status | Implementation | Verified by |
|---|---|---|---|---|
| D3-01 | Justify multi-agent instead of a single agent with skills | Met | `specs/agentic_compliance_team.md` §`why_multi_agent_not_skills`: disjoint data scopes + separation of duties is itself the control | Spec reviewed against Day 3's decision criteria |
| D3-02 | Write software, not rules; shift intelligence left | Met | Every PASS/FAIL is Python; the model only selects tools | `test_validator_tools.py` — checks return fixed verdicts |
| D3-03 | Decouple state; do not use the context window as a database | Met | Findings in SQLite, corpus in Chroma, tickets in JSONL; tools return bounded summaries | Tool results measured at 150–225 tokens |
| D3-04 | Evaluation-Driven Development: cases before the body | Met | `evals/eval_cases.json` — input, expected route, expected tool calls, rubric per scenario | `test_harness.py` asserts every expected tool is policy-declared |
| D3-05 | Trigger evals with positive **and** negative cases at a 90% bar | **Partially met** | `run_evals.py --routing`; 2 negative cases; `trigger_score.meets_90pct_bar` | Scoring unit-tested; live accuracy unmeasured → OI-01 |
| D3-06 | Trajectory modes EXACT / IN_ORDER / ANY_ORDER matched to tier | Met | `trajectory.py::match_trajectory`; EXACT for single-tool asks, ANY_ORDER for read-only sweeps | 6 matcher tests incl. wrong-order and arg-mismatch rejection |
| D3-07 | LLM-as-judge with position swap to cancel ordering bias | **Partially met** | `build_judge_prompts` emits the A/B-swapped pair | Swap asserted in `test_harness.py`; judge unrun → OI-01 |
| D3-08 | Measure pass^k, not pass@1 | **Partially met** | `run_evals.py --k N` requires success on every run | `pass_at_k` unit-tested |
| D3-09 | Read / draft / act ladder governs authority | Met | `policies.yaml` tiers; `Remediation_Writer` is `action_allowed` with its one irreversible tool behind approval | `test_harness.py` tier assertions |
| D3-10 | Package procedural knowledge as portable Skills (SKILL.md) | Deferred | Corpus and checks are Python + Markdown, not a skills package | → OI-05 |

## Day 4 — Security & Evaluation (7 pillars)

| ID | Requirement | Status | Implementation | Verified by |
|---|---|---|---|---|
| D4-01 | P1 Infrastructure — sandbox generated code | **Not applicable** | No model-generated code is ever executed; charts render from a validated `ChartSpec` | Design property; no `exec`/`eval` on model output anywhere |
| D4-02 | P2 Data — least privilege, read-only, isolation | Met | Read-only DB, evidence allowlist, single-tenant synthetic data | `test_harness.py`, `test_validator_tools.py` |
| D4-03 | P3 Model — prompts are sensitive, versioned artifacts | Met | Prompts in code under git; `AGENTS.md` rule 6 separates test and implementation commits | Git history |
| D4-04 | P4 Application — deterministic gating before tool calls | Met | `guarded_tools` hook; `policies.yaml` structural gating; per-environment `blocked_tools` | `test_harness.py`: prod blocks the dev-only tool |
| D4-05 | P4 — semantic gating / LLM firewall on tool arguments | **Partially met** | Structural gating + regex credential hygiene only | → OI-03 |
| D4-06 | P5 Identity — agentic identity, zero ambient authority | **Partially met** | One identity per deployment. The container holds a Claude API key, injected from Secrets Manager and scoped to a spend-capped workspace; the instance role may read exactly two secret ARNs and nothing else. Workers are separated in the audit trail, not by credential | → OI-06, OI-10 |
| D4-07 | P5 — HITL gate on high-stakes actions | Met | `requires_approval`; the worker must describe the action and stop | `test_closed_loop.py` |
| D4-08 | P6 Observability — trace the trajectory, cost, and drift | Met | JSONL spans with tokens and latency; `recursion_limit` bounds runaway loops | Audit assertions; live turn summary in the UI |
| D4-09 | P6 — Red / Blue / Green teaming | Deferred | — | → OI-02 |
| D4-10 | P7 Governance — immutable audit trail attributing action → agent → human | Met | `thread_id` + worker + tool per span; approvals recorded in run config | `test_harness.py` |
| D4-11 | Evaluate intent, functional correctness, cost, trajectory, self-repair | **Partially met** | Rubric (intent), tool tests (functional), token spans (cost), trajectory matcher; Policy Violation feedback enables self-correction | Self-repair path implemented, not yet measured → OI-01 |
| D4-12 | Enforce small batch sizes; tests are the objective baseline | Met | `AGENTS.md` rule 6; CI runs tests before evals | CI job ordering |
| D4-13 | Verification closes the loop, not just detection | Met | `verify_remediation` re-runs the original check against remediated evidence and gates closure | `test_closed_loop.py`: FAIL → ticket → PASS → eligible to close |

## Day 5 — Spec-Driven Production Grade Development

| ID | Requirement | Status | Implementation | Verified by |
|---|---|---|---|---|
| D5-01 | A spec is the source of truth, in `specs/`, Markdown + YAML | Met | `specs/agentic_compliance_team.md` — purpose, architecture YAML, NFRs, scenarios | Referenced by eval cases |
| D5-02 | Behaviour expressed as Gherkin scenarios | Met | 7 scenarios, each mapped to an eval case | Scenario ↔ case ID correspondence |
| D5-03 | Pin a version number for every library | Met | `requirements.txt` fully pinned | Install reproduced at assessment date |
| D5-04 | Guard data tools (SELECT-only) | Met | `is_safe_select` + `mode=ro` | Rejects DELETE, DROP, and stacked statements |
| D5-05 | Enforcement lives in CI, not the IDE | Met | `.github/workflows/agent-quality.yml` — tests + secret scan on push, evals on dispatch | Workflow present |
| D5-06 | Policy Server: structural gating from a config file | Met | `harness.Policy` — environments × workers × tiers, loaded from `policies.yaml` | `test_harness.py` |
| D5-07 | Context hygiene: no PII or credentials in prompts or tool args | **Partially met** | `sanitize_args` refuses credential patterns; all data synthetic on `example.com` | No `[[PLACEHOLDER]]` resolver → OI-03 |
| D5-08 | AI-generated test coverage; failing test first | Met | Planted defects written before the workers; closed-loop tests assert FAIL before PASS | `test_closed_loop.py` |
| D5-09 | Scored judgments with tolerance bands, not binary asserts | Met | Judge ≥ 3.5, keyword proxy ≥ 0.75, trigger ≥ 90% | Thresholds encoded in `run_evals.py` |
| D5-10 | A continuous reviewer watches the repository | Deferred | CI runs tests; no agent reviewer | → OI-07 |

---

## Open items

| ID | Gap | Requirement(s) | What closing it looks like | Priority |
|---|---|---|---|---|
| **OI-01** | Eval suite has never been executed against a live endpoint | D1-03, D3-05, D3-07, D3-08, D4-11 | Run `python evals/run_evals.py --all --k 2`; iterate the supervisor prompt until trigger ≥ 90% with negatives holding; commit the run as `evals/sample_run.json` | **High** — gates every non-deterministic claim |
| **OI-02** | No adversarial / red-team eval cases | D4-09 | Evidence files carrying prompt-injection text; assert the validator reports only tool-derived results | High |
| **OI-03** | Gating is structural only; no semantic review of tool arguments | D4-05, D5-07 | Second cheap model reviewing arguments against a natural-language policy (Day 5 Policy Server layer 2); `[[PLACEHOLDER]]` resolver | Medium |
| **OI-04** | Tools not exposed over MCP; team not exposed over A2A | D1-11, D2-07, D2-08 | One MCP server wrapping `VALIDATOR_TOOLS`; Agent Card for the team | Medium |
| **OI-05** | Procedural knowledge not packaged as portable Skills | D3-10 | `SKILL.md` + `references/` + `scripts/` layout | Low |
| **OI-06** | One identity for the whole team | D4-06 | Per-worker credentials so the audit trail is credential-backed rather than name-tagged | Low |
| **OI-07** | No continuous agent reviewer on the repository | D5-10 | Tier-2 hybrid reviewer: CI action invoking a review skill | Low |
| **OI-08** | Mixed test-runner conventions | D1-02 | `test_harness.py` and `test_validator_tools.py` are script-style and call `sys.exit()` at import, which breaks a single `pytest tests/` run; convert to pytest | Medium — cosmetic but it blocks one-command CI |
| **OI-10** | A long-lived API key exists in the deployment | D4-06 | Accepted trade, not an oversight: `CLAUDE_PLATFORM=aws` removes the key entirely by signing requests with the instance role, but forfeits the per-workspace spend cap that bounds a public demo's bill. Revisit if the demo stops being credit-funded. Mitigated by Secrets Manager injection, a workspace-scoped key, and a monthly cap | Low |

## Reproducing this assessment

```bash
pip install -r requirements.txt
python data/build_findings_db.py

pytest tests/test_closed_loop.py tests/test_corpus_and_retrieval.py -q   # 21 tests
python tests/test_harness.py                                            # policy, gate, audit, scoring
python tests/test_validator_tools.py                                    # deterministic checks

python evals/run_evals.py --all --k 2      # requires AWS config; see OI-01
```

Deterministic verification requires no API key. Only the eval suite calls a model.

## Assessment history

| Date | Change |
|---|---|
| 2026-09-21 | Initial assessment. Harness, policy, spec, eval and CI layers added; 5 requirements remained deferred. |
| 2026-09-23 | Re-assessed after the corpus rebuild (real source documents, one chunk per control) and the closed remediation loop (`create_jira_ticket` behind approval, `verify_remediation` gating closure). D4-13 and D2-04 moved to Met; OI-08 opened. Restructured from a before/after narrative into this matrix. |
| 2026-09-24 | Model access moved to the first-party Claude API on a spend-capped workspace, with Claude Platform on AWS retained as a supported alternative. D4-06 restated: the deployment now holds an API key rather than relying on SigV4, which is a deliberate trade for a hard spend ceiling. OI-10 opened to record it. |
