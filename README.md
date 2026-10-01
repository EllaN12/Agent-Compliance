# Agentic Compliance Team

A supervisor-orchestrated multi-agent team that automates the compliance loop a
Technical Program Manager runs by hand: **analyze risk → triage findings → validate
controls → draft remediation**. LangGraph / LangChain 1.x, running **Claude Sonnet 5**.

**Live demo:** <https://agentic-compliance-team-asd5c5ecia-uc.a.run.app> — no passcode, but
every question spends real money, so there are caps. Deployed on **Google Cloud Run**; it
scales to zero, so the first visit after an idle period waits roughly half a minute while the
container warms up and shows a spinner.

```
                 ┌──────────────────────┐
   user ───────▶ │      supervisor      │ ──▶ FINISH
                 └──────────┬───────────┘
        ┌───────────┬───────┴───────┬────────────────┐
        ▼           ▼               ▼                ▼
 Controls_     Compliance_     Control_        Remediation_
 Framework_    Posture_        Validator       Writer
 Expert        Analyst
 (RAG over     (NL→SQL→        (deterministic  (structured
  NIST, ISO,    table/chart     PASS/FAIL       tickets from
  NIST, AI RMF) → summary)      checks)         the conversation)
```

| Worker | Pattern | Job-description responsibility |
|---|---|---|
| `Controls_Framework_Expert` | RAG | *Identify, assess, and advise on compliance risks and controls* |
| `Compliance_Posture_Analyst` | NL→SQL | *Manage compliance programs… track success criteria… communicate status* |
| `Control_Validator` | tool-calling | *Validate control implementation*; assess third-party assurance |
| `Remediation_Writer` | structured output | *Support enterprise-wide remediation initiatives* |
| `supervisor` | `04` supervisor | *Automate risk analysis, triage issues* |

## Controls built into the team itself

Because this is a compliance tool, the scaffold demonstrates the controls it preaches:

- **No LLM-generated code is executed.** Charts come from a structured `ChartSpec`
  rendered by `plotly.express`; validator checks are hand-written Python tools the LLM can
  only *select*, not author. (Contrast with `03`, which `exec()`s model output.)
- **Read-only data access.** The findings DB is opened with `mode=ro` and only `SELECT`
  statements pass `is_safe_select()`.
- **Evidence allowlist.** The validator can only read files directly inside
  `data/evidence/` (path-traversal guard in `_resolve_evidence`).
- **Development activity is evidence too.** The validator reads static analysis results,
  software composition analysis and CI/CD change records, not just configuration state —
  so "was this change authorised, and what shipped with it" is answerable from tools.
- **Policy coverage is measured against the catalogue.** `check_policy_coverage` compares
  what the policies claim with the controls the organisation is actually assessed against,
  so a control nobody has written a policy for shows up as a gap rather than an assumption.
- **Third-party assurance is judged, not filed.** `check_vendor_soc2_report` resolves six
  reliance questions at once — opinion, coverage against the reliance date, trust services
  scope, carved-out subservice organisations, complementary user entity controls we have
  not met, and testing exceptions — so a report cannot pass by being merely present.
- **Auditable results.** Every check returns `{control_ids, status, evidence, detail}`.
- **Separation of duties.** The supervisor prompt forbids workers from doing each other's
  jobs (e.g. only `Remediation_Writer` drafts tickets, and only after facts are gathered).

## Repository documents

| Document | What it is |
|---|---|
| [README.md](README.md) | This file — architecture, setup, how to run |
| [AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md) | Requirements traceability matrix: 52 requirements from Google's 5-day agentic engineering series, each with status, implementation and verification |
| [specs/agentic_compliance_team.md](specs/agentic_compliance_team.md) | The spec — architecture YAML, non-functional requirements, Gherkin scenarios |
| [AGENTS.md](AGENTS.md) | Static context for coding agents: stack, conventions, hard rules |
| [DATA.md](DATA.md) | Data provenance — what is synthetic, what is derived, what is deliberately not committed |
| [DEPLOY.md](DEPLOY.md) | Container deployment: Cloud Run (what is live) and ECS Express Mode, with what each costs |
| [RUNBOOK.md](RUNBOOK.md) | End-to-end implementation (13 phases), routine procedures, monitoring, troubleshooting, incident response |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Setup, verification commands, house rules |
| [SECURITY.md](SECURITY.md) | Threat model, the controls in the harness, disclosure process |
| [policies.yaml](policies.yaml) | Who may call which tool, in which environment, at which tier |
| [LICENSE](LICENSE) | MIT for the code; standards documents are not covered and not redistributed |

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...   # a key scoped to a Console workspace with a spend limit
python data/build_findings_db.py          # synthetic systems / controls / findings
python data/build_remediated_evidence.py  # remediated evidence fixtures
python data/fetch_frameworks.py           # lists the source PDFs to download - see DATA.md
```

The Chroma vector store for the framework corpus is built automatically the first time
`Controls_Framework_Expert` is used (`data/frameworks_chroma.db`), using Chroma's built-in local
embedder - the only cloud dependency is Claude on AWS.

## Run

```bash
python 01_agentic_compliance_team.py   # scripted walkthrough of the 4-step loop
streamlit run app.py                   # chat UI with persistent threads + chart panel
```

The UI streams routing decisions, tool calls and worker tokens as they happen, and reports each
turn's latency / model calls / tokens from the audit trail. Runtime knobs (env): `CLAUDE_MODEL`
(default `claude-sonnet-5`), `CLAUDE_EFFORT` (workers; default `medium`), `CLAUDE_CACHE`
(prompt caching, default on), `CLAUDE_PLATFORM` (`api` default | `aws`), `CORPUS_EXCLUDE`
(publications to drop from the index, comma-separated — the deployed image sets
`SSAE No. 18`; see `DATA.md`), `APP_PUBLIC` (`1` serves the endpoint with no passcode — an
explicit decision, so a passcode that failed to resolve still fails closed), `AGENT_AUDIT_PATH`
and `AGENT_AUDIT_SHARD` (where the audit trail is written, and whether each process gets its
own file — see **The audit trail is the ledger** below).

## Where it is deployed

**Google Cloud Run**, `us-central1`, 1 vCPU / 2 GB, `--min-instances 0 --max-instances 2`,
startup CPU boost on, second-generation execution environment. The API key and the audit
bucket are mounted from Secret Manager and Cloud Storage; nothing sensitive is in the image.

AWS App Runner was the original target. It **closed to new customers on 30 April 2026**, and
its documented successor, Amazon ECS Express Mode, is not a like-for-like swap on price: App
Runner billed provisioned memory while idle and vCPU only while serving, whereas Fargate bills
both continuously and Express Mode always provisions an Application Load Balancer, a fixed
charge that survives scaling to zero. That is roughly $50/month against App Runner's $10–20.

Cloud Run costs about **$0** for this workload — it scales to zero and has no load balancer to
pay for — and the free tier covers portfolio traffic several times over. The trade is a cold
start on the first visit. `DEPLOY.md` has both paths in full, with the numbers and the
Streamlit-specific flags (`--session-affinity` and `--timeout 3600` are requirements, not
tuning). The container has no AWS dependency at runtime, so the host does not constrain the
model path.

One thing the move costs: `CLAUDE_PLATFORM=aws` signs requests with SigV4 from a task role,
which is the only configuration with no long-lived key in it, and it exists only on AWS. On
Cloud Run the key lives in Secret Manager, scoped to a Console workspace with a hard spend
limit. See `SECURITY.md`.


Smoke tests that need no API key:

```bash
python tests/test_validator_tools.py
```

## Answer format

Every reply is a report or a table, and the evidence log sits underneath it.

The format is one constant, `agents/house_style.py`, appended to every worker's system
prompt. A turn can pass through three workers, and three prose styles stapled together read
as three opinions rather than one assessment. It also sits in the cached prompt prefix, so
repeating it on every call costs nothing.

Under every answer sit two tables. The first is the **supervisor's routing** — who it asked
to answer and the reason it gave at the time, lifted out of the status widget that collapses
when a turn ends. In a supervisor system that is part of the answer - a verdict reads
differently when you can see why the question was sent where it was.
Both stay on screen. A turn is recorded as data - the question, each worker's reply, the
supervisor's routing, the evidence log - and repainted from that record on every rerun until
the next question replaces it. Anything painted only while the graph streams would last until
the next widget click and no further.

The evidence log is not part of that reply. Workers are told not to list the checks they
ran, because a model's account of its own work is narration; the log is assembled from the
audit trail by `workpaper.evidence_rows` and rendered beneath the answer. Three kinds of
span count as evidence, because each one ran against data rather than being said about it:

| Span | Appears as | Written by |
|---|---|---|
| a guarded tool call | the check, its arguments, and the status the check returned | `agents/harness.py` |
| a database query | the SQL, after the read-only / SELECT-only guard let it through | `team.py` (analyst subgraph) |
| a corpus retrieval | the control passages the answer was written from | `team.py` (framework expert) |

A turn with no rows says so. That is the honest outcome for a reply reasoning over context
already in the thread, and it is visible immediately rather than being inferred from silence.

The same rows are exported by the workpaper button, which is why the definition lives in one
function: a log on screen that disagreed with the log in the export would not be worth
reading. Where the reply and the log disagree, the log governs.

## The audit trail is the ledger

`agents/budget.py` computes spend by reading the audit trail back, so where that trail lives
decides whether a spend cap means anything.

On a container filesystem it is per-instance and lost on restart. On Cloud Run at
`--min-instances 0` that turned `SPEND_CAP_USD_MONTH=25` into *"$25 since this container
happened to start"* — scale to zero overnight and the next morning began at zero. It was
telemetry wearing a cap's clothes.

Pointing `AGENT_AUDIT_PATH` at mounted shared storage fixes the lifetime, but object stores
have no append semantics, so two instances writing one object corrupt each other. So
`AGENT_AUDIT_SHARD=auto` gives each process its own file and every read globs and merges
them, in **timestamp** order rather than file order — `tool_trajectory` feeds the trajectory
evals and the UI slices a turn with `ts >= started`, and interleaved shards in arbitrary order
would quietly corrupt both. A torn final line is skipped rather than raised on, because
another instance may be mid-flush and a partial read that returned zero spend would disable
the cap exactly when it is being leaned on.

Unset, it stays one file, which is what a laptop wants.

**None of this makes the app-level caps authoritative.** They are code running inside the
thing being limited, and a visitor gets a fresh session and a fresh turn counter by reloading
the page. The only hard ceiling is the spend limit on the Claude Console workspace, because
the API enforces it. When it is reached the app shows one sentence saying the demo is out of
budget; before that was handled, it showed the visitor a stack trace.

## Harness (Google 5-Day Agentic Engineering alignment)

| Layer | Where | What it gives you |
|---|---|---|
| Rule file | `AGENTS.md` | static context: stack, conventions, hard rules, workflow |
| Spec | `specs/agentic_compliance_team.md` | source of truth: architecture YAML + Gherkin scenarios |
| Policy | `policies.yaml` | read / draft / act tiers, per-worker tool allowlists, env blocks, approval list |
| Hook | `agents/harness.py` | every tool call: policy check → argument hygiene → execute → audit |
| Audit trail | `data/audit/trace.jsonl` | route / worker / model / tool spans with tokens, latency, status |
| Evals | `evals/` | EDD cases; trigger (±), trajectory (EXACT/IN_ORDER/ANY_ORDER), position-swapped judge, pass^k |
| CI | `.github/workflows/agent-quality.yml` | tests + secret scan on push; evals on dispatch |

```bash
python tests/test_harness.py            # policy, gate, audit, scoring - no API key
python evals/run_evals.py --all --k 2   # needs AWS config; writes evals/last_run.json
```
Full scorecard: `AGENTIC_ENGINEERING_REVIEW.md`.

## Layout

```
.
├── app.py                           Streamlit UI (streams routing, tool calls, tokens)
├── ui_stream.py                     live turn renderer + routing and evidence tables
├── workpaper.py                     engagement export; defines what counts as evidence
├── gate.py                          passcode gate; APP_PUBLIC=1 opens it deliberately
├── team.py                          supervisor graph + checkpointer
├── 01_agentic_compliance_team.py    scripted walkthrough
├── policies.yaml                    tiers, tool allowlists, approval gates
├── agents/
│   ├── _claude_aws.py               model client (first-party API or AWS) + env knobs
│   ├── config.py                    paths and the LLM factory
│   ├── harness.py                   policy gating, guarded tool node, sharded audit trail
│   ├── house_style.py               one answer shape for every worker
│   ├── budget.py                    spend guard, computed from the audit trail
│   ├── corpus.py                    source documents → one chunk per control
│   ├── supervisor.py
│   ├── controls_framework_expert.py RAG over the framework corpus
│   ├── compliance_posture_analyst.py NL→SQL→chart over the findings database
│   ├── control_validator.py         deterministic checks + verify_remediation
│   └── remediation_writer.py        tickets; create_jira_ticket behind approval
├── data/
│   ├── build_findings_db.py         → compliance_findings.db
│   ├── build_remediated_evidence.py → remediated evidence fixtures
│   ├── fetch_frameworks.py          source-document manifest (see DATA.md)
│   ├── frameworks/                  *.md summaries; PDFs fetched locally, not committed
│   └── evidence/                    IAM / sshd / TLS / agent-manifest fixtures
├── evals/                           EDD cases, trajectory matcher, runner
├── specs/                           the spec and its Gherkin scenarios
├── tests/                           21 pytest tests + 2 script-style suites
└── .github/workflows/               CI gate
```

## Extending

- **Real scanner data:** replace `build_findings_db.py` with an export from your
  vulnerability scanner / GRC tool; keep the four-table schema.
- **More checks:** add a `@tool` in `control_validator.py` that returns `_result(...)`
  and append it to `VALIDATOR_TOOLS`. The supervisor prompt does not need to change.
- **Ticket sink:** `Remediation_Writer` returns structured `RemediationTicket` objects -
  wire `RemediationPlan.tickets` to Jira/Buganizer behind a human approval gate.
