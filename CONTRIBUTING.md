# Contributing

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # fill in AWS_REGION and ANTHROPIC_AWS_WORKSPACE_ID

python data/build_findings_db.py        # synthetic findings database
python data/build_remediated_evidence.py # remediated evidence fixtures
python data/fetch_frameworks.py         # tells you which source PDFs to download
```

## Verify before you push

```bash
pytest                              # 21 tests
python tests/test_harness.py        # script-style, run directly (OI-08)
python tests/test_validator_tools.py
```

None of the above needs an API key. Only the eval suite calls a model:

```bash
python evals/run_evals.py --all --k 2
```

## House rules

These are enforced by review, and some by CI. The full set is in [AGENTS.md](AGENTS.md).

1. **Never execute model-generated code.** Charts come from a `ChartSpec`; checks are
   hand-written. A PR that introduces `exec`/`eval` on model output will be rejected.
2. **Every tool a worker binds must be declared in `policies.yaml`.** The harness refuses
   to construct a worker otherwise, so this fails fast rather than in review.
3. **Anything irreversible is `action_allowed` + `requires_approval`.** Writers stay
   draft-only unless the tier is raised deliberately.
4. **Database access is read-only.** `mode=ro` plus `is_safe_select`.
5. **Do not change tests and implementation in the same commit.** The test is the
   objective baseline; keeping them separate is what makes it one.
6. **Pin dependencies.** Exact versions in `requirements.txt`.
7. **No credentials in code, prompts, tests, or evidence files.**

## Changing behaviour

Behaviour is specified in `specs/agentic_compliance_team.md` as Gherkin scenarios, and
each scenario maps to a case in `evals/eval_cases.json`. Change the spec and the eval case
in the same PR as the code — a behaviour change with no scenario is not reviewable.

Requirements are tracked with stable IDs in
[AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md); cite the ID (e.g. `D4-05`)
in the PR description when a change moves one.
