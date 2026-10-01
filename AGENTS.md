# AGENTS.md

Static context for coding agents working in this repository (Day 1: "start with ten lines:
stack, conventions, hard rules, workflow - add a rule every time the agent does something it
should not do again"). Keep this tight; task-specific detail lives in each project's `specs/`.

## Stack
- Python 3.13, LangGraph 1.x + LangChain 1.x, Claude Sonnet 5 via `langchain_anthropic`, first-party
  Claude API by default; Claude Platform on AWS supported via `CLAUDE_PLATFORM=aws`
  (`anthropic.AnthropicAWS`, SigV4). See `agents/_claude_aws.py`. No OpenAI.
- SQLite for data, Chroma (local embedder) for RAG, Streamlit for UI, sklearn for models.
- Exact versions pinned in `requirements.txt`. Do not loosen pins.

## Repository

Standalone. The sibling Model & Analytics Audit Team lives in its own repository and
shares the harness, policy and eval design, but no code.

## Conventions
- One worker = one file in `agents/`, one job, its own system prompt, its own tool list.
- Tools are `@tool` functions that return the uniform `result(...)` shape:
  `{test, status: PASS|WARN|FAIL|ERROR|INFO, detail, metrics}`. Status comes from code, never
  from the model.
- Structured outputs use `with_structured_output(Schema, method="json_schema")`.
- No `temperature`; effort is set per role (`supervisor` low, workers high).
- A short header comment naming the module's role, then `# * SECTION` comments.

## Hard rules
1. Never execute model-generated code. Charts come from a `ChartSpec`; checks are hand-written.
2. Database access is read-only (`mode=ro`) and SELECT-only (`is_safe_select`).
3. Every tool a worker binds must be declared in `policies.yaml`; the harness refuses otherwise.
4. Writers are draft-only. Any tool that mutates the world is `action_allowed` + `requires_approval`.
5. No credentials in code, prompts, tests or evidence files. Env vars / `credentials.yml` only.
6. Do not touch `tests/` and implementation in the same change (Day 4: tests are the baseline).
7. Do not add a worker when a tool on an existing worker would do (Day 3).
8. The evidence log is built from the audit trail, never written by a model. Workers answer
   in the house format (`agents/house_style.py`) and are told not to narrate what they ran.

## Workflow
```bash
python data/build_findings_db.py         # synthetic findings database
python data/build_remediated_evidence.py # remediated evidence fixtures
python data/fetch_frameworks.py          # which source PDFs to download (see DATA.md)
pytest tests/test_closed_loop.py tests/test_corpus_and_retrieval.py
python tests/test_harness.py             # script-style (OI-08)
python tests/test_validator_tools.py     # script-style (OI-08)
python evals/run_evals.py --all   # trigger / trajectory / judge evals (needs AWS config)
streamlit run app.py
```
A change ships when tests pass AND evals meet the gate (trigger >= 90%, negatives hold,
pass^k on trajectories). A passing demo is not a passing eval.

## Where things live
- `specs/`           technical design + Gherkin scenarios (source of truth for behaviour)
- `policies.yaml`    who may call what, where, at which tier (read / draft / act)
- `agents/harness.py` policy gating, guarded tool node, JSONL audit trail
- `evals/`           EDD cases + runner; `data/audit/trace.jsonl` is the trajectory source
