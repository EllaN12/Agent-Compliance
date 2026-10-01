# Security Policy

## Reporting a vulnerability

Open a [private security advisory](https://github.com/EllaN12/agentic-compliance-team/security/advisories/new)
rather than a public issue. Expect an acknowledgement within 7 days.

## Scope and threat model

This is a portfolio project that demonstrates compliance controls. It is deployed to the
public internet behind a shared passcode and holds no real data. The interesting attack surface is the agent harness:

| Control | Where | What it stops |
|---|---|---|
| No model-generated code is executed | Charts render from a validated `ChartSpec`; every check is hand-written Python | Code injection via model output |
| Structural tool gating | `policies.yaml` + `agents/harness.py` | A worker calling a tool it was never granted |
| Read/draft/act tiers with human approval | `requires_approval` on irreversible tools | An agent filing or changing anything unreviewed |
| Read-only data access | `mode=ro` SQLite, `is_safe_select` | Writes or stacked statements via generated SQL |
| Evidence path allowlist | `_resolve_evidence` | Path traversal out of `data/evidence/` |
| Argument hygiene | `sanitize_args` | Credential-shaped strings reaching a tool call |
| Passcode gate on the public endpoint | `gate.py`, `APP_PASSCODE` | Opportunistic traffic spending your model budget. Fails closed when `AGENT_ENV=prod` and no passcode is set, **unless** `APP_PUBLIC=1` says the endpoint is deliberately open. With the gate off, the Console workspace spend limit is the only hard ceiling |
| Spend guard | `agents/budget.py` + a Console workspace spend limit | A visitor, or a loop, spending the month's model budget |
| Audit trail | `data/audit/trace.jsonl` | Unattributable actions |

Known gaps are tracked as open items **OI-02** (no adversarial eval cases) and **OI-03**
(structural gating only — no semantic review of tool arguments) in
[AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md).

## Secrets

No credentials belong in this repository. Configuration is environment-only; see
`.env.example`. In the deployed service the Claude API key and the passcode are held in AWS
Secrets Manager and injected as environment secrets, so they do not appear in the image or
in the service configuration. The key is scoped to a Console workspace with a monthly spend
limit, which bounds the damage if it does leak. CI runs a secret scan on every push. If you believe a secret was
committed, report it privately as above.
