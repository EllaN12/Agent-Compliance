# Security Policy

## Reporting a vulnerability

Open a [private security advisory](https://github.com/EllaN12/Agent-Compliance/security/advisories/new)
rather than a public issue. Reports will be acknowledged within 7 days.

## Scope and threat model

This is a demonstration project that illustrates compliance controls. It is deployed to the
public internet on Google Cloud Run and holds no real data. The endpoint can be served behind
a shared passcode or, by explicit configuration (`APP_PUBLIC=1`), without one. The principal attack surface
is the agent harness:

| Control | Where | What it stops |
|---|---|---|
| No model-generated code is executed | Charts render from a validated `ChartSpec`; every check is hand-written Python | Code injection via model output |
| Structural tool gating | `policies.yaml` + `agents/harness.py` | A worker calling a tool it was never granted |
| Read/draft/act tiers with human approval | `requires_approval` on irreversible tools | An agent filing or changing anything unreviewed |
| Read-only data access | `mode=ro` SQLite, `is_safe_select` | Writes or stacked statements via generated SQL |
| Evidence path allowlist | `_resolve_evidence` | Path traversal out of `data/evidence/` |
| Argument hygiene | `sanitize_args` | Credential-shaped strings reaching a tool call |
| Passcode gate on the public endpoint | `gate.py`, `APP_PASSCODE` | Opportunistic traffic consuming the model budget. On only when a passcode is set; with none, the endpoint is open in every environment, so check the page after a deploy meant to be gated. With the gate off, the Console workspace spend limit is the only hard ceiling |
| Spend guard | `agents/budget.py` + a Console workspace spend limit | A visitor, or a loop, spending the month's model budget |
| Audit trail | `data/audit/trace.jsonl` | Unattributable actions |

Known gaps are tracked as open items **OI-02** (no adversarial eval cases) and **OI-03**
(structural gating only — no semantic review of tool arguments) in
[AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md).

## Secrets

No credentials belong in this repository. Configuration is supplied through environment
variables only. In the deployed service the Claude API key and the passcode are held in Google
Secret Manager and injected as environment secrets, so they do not appear in the image or in
the service configuration. The key is scoped to a Console workspace with a monthly spend
limit, which limits the financial exposure should it be disclosed. CI runs a secret scan on
every push. Any suspected committed secret should be reported privately as described above.

## Credential scanning

`scripts/scan_secrets.py` scans the working tree, and with `--history` every blob that has
ever existed. It runs in CI on both, and as a `pre-commit` hook on the working tree.

```bash
python scripts/scan_secrets.py            # working tree
python scripts/scan_secrets.py --history  # every commit
```

The scanner was introduced after a live Anthropic API key reached this repository inside a
`.docx` and was not detected by any of the controls intended to prevent it:

| Layer | Reason it was not detected |
|---|---|
| CI grep over `agents evals specs *.md` | the file was at the repository root, outside the list |
| `detect-secrets` pre-commit hook | it reads text; a `.docx` is a zip, so the key was compressed |
| `check-added-large-files` (1024 KB) | the file was 13 KB |

The scanner therefore unzips office documents before matching, and scans the whole tree rather than a
list of directories someone has to remember to extend. Fixtures that are deliberately
credential-shaped — the `AKIA…` string the `sanitize_args` test asserts on, AWS's published
example key — are allow-listed by value, because a scanner that produces false positives is
liable to be disregarded.

Findings report a kind, a path and a short fingerprint. The value is never printed, which is
also what makes the fingerprint useful: it allows confirmation that a rotation has changed the
secret.

**A finding in history is not remediated by deleting the file.** The commit still contains
it, and any existing clone retains it. Rotate the credential, then rewrite the history with
`git filter-repo`, in that order, because rotation is what ends the exposure.
