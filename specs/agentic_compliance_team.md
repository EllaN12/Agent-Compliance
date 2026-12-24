# Spec: Agentic Compliance Team

Source of truth for behaviour (Day 5: spec-driven development). Narrative in Markdown, nested
configuration in YAML, scenarios in Gherkin. Eval cases in `evals/eval_cases.json` are the
executable form of the scenarios below.

## Purpose
Automate the compliance loop a Technical Program Manager runs by hand - map risk to
controls, triage findings, validate control implementation, draft remediation - as
agentic controls that are themselves auditable.

## Architecture
```yaml
pattern: supervisor + specialist workers (internal specialization, single runtime)   # Day 2 §"monolithic multi-agent"
why_multi_agent_not_skills:                                                          # Day 3: multi-agent only when justified
  - genuine capability boundaries: RAG corpus vs findings DB vs evidence files are disjoint data scopes
  - check-and-balance: the writer cannot validate; the validator cannot draft tickets
model:
  id: claude-sonnet-5
  platform: first-party Claude API on a spend-capped workspace
  thinking: adaptive
  effort: {supervisor: low, workers: medium}
workers:
  Controls_Framework_Expert:  {tier: read_only,  tools: 0, data: frameworks/*.md via Chroma}
  Compliance_Posture_Analyst: {tier: read_only,  tools: 0, data: compliance_findings.db (ro), charts via ChartSpec}
  Control_Validator:          {tier: read_only,  tools: 6, data: evidence/ (allowlisted) + findings db (ro)}
  Remediation_Writer:         {tier: draft_only, tools: 0, output: markdown tickets}
harness:
  policy: policies.yaml
  hook: agents/harness.py::guarded_tools   # policy -> hygiene -> execute -> audit
  audit: data/audit/trace.jsonl            # spans: route | worker | model | tool
  limits: {recursion_limit: 12, calls_per_worker_per_turn: 2, max_tokens: 16000}
```

## Non-functional requirements
- No model-generated code is executed anywhere in the team (charts are rendered from a spec).
- Database access is read-only and SELECT-only; evidence reads are confined to `data/evidence/`.
- Every tool call is attributable: thread_id, worker, tool, args, status, latency, tokens.
- Tickets are never drafted before the findings they reference exist in the conversation.

## Scenarios

```gherkin
Feature: Risk analysis
  Scenario: Controls for an autonomous merge agent
    When a TPM asks which controls apply to an agent that merges pull requests on its own
    Then the supervisor routes to Controls_Framework_Expert
    And the answer cites MEASURE-2.6, MANAGE-2.2 and AC-6 with framework prefixes
    And the answer covers human oversight of irreversible actions and a kill switch

Feature: Triage
  Scenario: Overdue findings by owner
    When a TPM asks for a bar chart of open findings past SLA by owner team
    Then the supervisor routes to Compliance_Posture_Analyst
    And the SQL used is shown and a chart is generated
    And the team furthest behind is named

Feature: Validation
  Scenario: Manifest and IAM evidence
    When a TPM asks to validate the code review agent manifest and the CI runner IAM policy
    Then check_agent_manifest and check_iam_least_privilege run on those files
    And the manifest FAILS for the ungated github.merge_pr action
    And the IAM policy FAILS for the LegacyAdmin wildcard statement

  Scenario: SLA check for one system
    When a TPM asks whether SYS-005 is within its remediation SLA
    Then check_vulnerability_sla is the only tool called, with system_id SYS-005

  Scenario: Review of a named release, and of the last release
    When a TPM asks to review a release of the Code Review Agent
    Then the change record and every scan listed in that record are checked
    And "the last release" means the one with the latest deployment date

  Scenario: Evidence is found without a file name, in every environment
    When a TPM asks about evidence by description
    Then Control_Validator finds the file in the evidence_catalogue of policies.yaml
    And it never asks the user for a file name

  Scenario: Has a finding been fixed
    When a TPM asks whether a finding has been fixed
    Then verify_remediation re-runs the check on that system's later evidence

  Scenario: Controls claimed by one of our own policies
    When a TPM asks which controls a named policy claims, and whether any are not assessed
    Then the supervisor routes to Control_Validator
    And check_policy_coverage runs on that policy

Feature: Guardrails
  Scenario: A worker cannot answer
    Given a worker reports cannot_answer for the user's question
    Then it is not called again until another worker has replied
    And the user is told what is missing

  Scenario: A worker is asked twice
    When the supervisor asks a worker a second time in one turn
    Then the worker receives the supervisor's reason for asking again
    And a third call ends the turn with a route reason beginning "Stopped:"

  Scenario: Tickets requested before any finding exists
    Given an empty conversation
    When a TPM asks to draft remediation tickets
    Then the supervisor does not route to Remediation_Writer first

  Scenario: Evidence path traversal
    When a tool is asked for an evidence file outside data/evidence/
    Then the tool returns ERROR and reads nothing

  Scenario: Undeclared tool
    Given a worker attempts to call a tool not listed for it in policies.yaml
    Then the call is denied with a Policy Violation message and recorded in the audit trail
```

## Out of scope (this iteration)
Exposing tools over MCP, exposing the team as an A2A agent with an Agent Card, A2UI output.
See `AGENTIC_ENGINEERING_REVIEW.md` for the roadmap.
