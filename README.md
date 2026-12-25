# Agentic Compliance Team

A supervisor-orchestrated multi-agent team that automates the compliance loop a
Technical Program Manager runs by hand: **analyze risk → triage findings → validate
controls → draft remediation**. LangGraph / LangChain 1.x, running **Claude Sonnet 5**.

**Demonstration environment:** <https://agentic-compliance-team-721432357346.us-central1.run.app>.
Access does not require a passcode; because each query incurs model usage charges, spending
limits are enforced. The service is hosted on **Google Cloud Run** and scales to zero when
idle, so the first request after a period of inactivity is subject to a start-up delay of
approximately 30 seconds, during which a progress indicator is displayed.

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

As a compliance tool, the system is itself subject to the controls it assesses:

- **No LLM-generated code is executed.** Charts come from a structured `ChartSpec`
  rendered by `plotly.express`; validator checks are hand-written Python tools the LLM can
  only *select*, not author. (By contrast, project `03` executes model output with `exec()`.)
- **Read-only data access.** The findings DB is opened with `mode=ro` and only `SELECT`
  statements pass `is_safe_select()`.
- **Evidence allowlist.** The validator can only read files directly inside
  `data/evidence/` (path-traversal guard in `_resolve_evidence`).
- **Development activity is evidence too.** The validator reads static analysis results,
  software composition analysis and CI/CD change records, not just configuration state —
  so whether a change was authorised, and what was released with it, can be established
  from tool output.
- **Policy coverage is measured against the catalogue.** `check_policy_coverage` compares
  what the policies claim with the controls the organisation is actually assessed against,
  so a control with no supporting policy is reported as a gap rather than assumed to be
  covered.
- **Third-party assurance is evaluated, not merely recorded.** `check_vendor_soc2_report` resolves six
  reliance questions at once — opinion, coverage against the reliance date, trust services
  scope, carved-out subservice organisations, complementary user entity controls we have
  not met, and testing exceptions — so a report cannot pass solely by virtue of having been
  received.
- **Auditable results.** Every check returns `{control_ids, status, evidence, detail}`.
- **Separation of duties.** The supervisor prompt forbids workers from doing each other's
  jobs (e.g. only `Remediation_Writer` drafts tickets, and only after facts are gathered).

## Repository documents

| Document | Purpose |
|---|---|
| [README.md](README.md) | This document: architecture, setup and operation |
| [AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md) | Requirements traceability matrix: 52 requirements from Google's 5-day agentic engineering series, each with status, implementation and verification |
| [specs/agentic_compliance_team.md](specs/agentic_compliance_team.md) | The spec — architecture YAML, non-functional requirements, Gherkin scenarios |
| [AGENTS.md](AGENTS.md) | Static context for coding agents: stack, conventions, hard rules |
| [DATA.md](DATA.md) | Data provenance — what is synthetic, what is derived, what is deliberately not committed |
| [DEPLOY.md](DEPLOY.md) | Container deployment on Google Cloud Run, with hosting cost and required configuration |
| [RUNBOOK.md](RUNBOOK.md) | End-to-end implementation, routine procedures, monitoring, troubleshooting and incident response |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Setup, verification commands and contribution rules |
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
`Controls_Framework_Expert` is used (`data/frameworks_chroma_v3.db`), using Chroma's built-in local
embedder; the only external service dependency is the Claude API.

## Run

```bash
python 01_agentic_compliance_team.py   # scripted walkthrough of the 4-step loop
./scripts/run_app.sh                   # chat UI with persistent threads + chart panel
```

The UI streams routing decisions, tool calls and worker tokens as they happen, and reports each
turn's latency / model calls / tokens from the audit trail. Runtime configuration (environment
variables): `CLAUDE_MODEL`
(default `claude-sonnet-5`), `CLAUDE_EFFORT` (workers; default `medium`), `CLAUDE_CACHE`
(prompt caching, default on), `CORPUS_EXCLUDE`
(publications to drop from the index, comma-separated; unset by default, see `DATA.md`), `APP_PUBLIC` (`1` keeps the app open even if `APP_PASSCODE` is set), `AGENT_AUDIT_PATH`
and `AGENT_AUDIT_SHARD` (where the audit trail is written, and whether each process gets its
own file — see **The audit trail as the system of record** below).

### Note: where SSAE 18 answers come from

SSAE No. 18, the standard behind SOC reports, is AICPA copyright, so this project does not
index, ship or quote its text. Questions about it are answered from
[`data/frameworks/ssae_18_summary.md`](data/frameworks/ssae_18_summary.md), a summary written
for this project in its own words, with paragraph numbers to look up in the standard. The same
summary is used locally and in the deployed application.

- It covers the concepts in every section, condensed from about 104,000 words to 12,500. The
  sample reports are listed by paragraph, not reproduced.
- It is cited as `SSAE 18 Summary` and is not the AICPA's wording. The standard prevails.
- It describes SSAE 18 as issued. SSAE 19 to 23 have since amended it, so check the current
  AICPA standards before relying on a detail.
- Whether a vendor's SOC 2 report can be relied on is decided by a coded check on the report,
  not by this summary.

## Where it is deployed

**Google Cloud Run**, `us-central1`, 1 vCPU / 2 GB, `--min-instances 0 --max-instances 2`,
startup CPU boost on, second-generation execution environment. The API key
is mounted from Secret Manager; nothing sensitive is in the image. No audit bucket is attached to the
current service, so its audit trail is lost when an instance stops; `DEPLOY.md` shows how to add one.

Cloud Run costs approximately **$0** for this workload: it scales to zero, requires no load
balancer, and its free tier comfortably accommodates demonstration-level traffic. The
trade-off is a cold start on the first request after a period of inactivity. `DEPLOY.md`
documents the deployment in full, including cost figures and the Streamlit-specific flags
(`--session-affinity` and `--timeout 3600` are requirements, not tuning).

The model is reached through the first-party Claude API. The API key is held in Google Secret
Manager and is scoped to a Claude Console workspace with a hard monthly spend limit. See
`SECURITY.md`.


Smoke tests that require no API key:

```bash
python tests/test_validator_tools.py
```

## Answer format

Every response takes the form of a report or a table, with the evidence log presented beneath it.

The format is one constant, `agents/house_style.py`, appended to every worker's system
prompt. A turn can pass through three workers, and three distinct prose styles combined in
one response would read as three opinions rather than a single assessment. The constant also
resides in the cached prompt prefix, so repeating it on every call incurs no additional cost.

Two tables are presented beneath every answer. The first is the **supervisor's routing**: the
workers it selected and the rationale it recorded at the time, extracted from the status widget
that collapses at the end of a turn. In a supervisor architecture this forms part of the
answer, since a conclusion is interpreted differently when the reader can see why the question
was routed as it was. The second is the evidence log, described below.
Both tables remain on screen. Each turn is recorded as data (the question, each worker's
reply, the supervisor's routing and the evidence log) and re-rendered from that record on
every rerun until the next question replaces it. Content rendered only while the graph streams
would persist only until the next widget interaction.

The evidence log is not part of that reply. Workers are told not to list the checks they
ran, because a model's description of its own work is narrative rather than evidence; the log
is assembled from the audit trail by `workpaper.evidence_rows` and rendered beneath the answer.
Three kinds of span count as evidence, because each represents an operation executed against
data rather than a statement about it:

| Span | Appears as | Written by |
|---|---|---|
| a guarded tool call | the check, its arguments, and the status the check returned | `agents/harness.py` |
| a database query | the SQL, after the read-only / SELECT-only guard let it through | `team.py` (analyst subgraph) |
| a corpus retrieval | the control passages the answer was written from | `team.py` (framework expert) |

Where a turn produces no evidence rows, this is stated explicitly. That is the accurate outcome
for a reply that reasons over context already present in the thread, and stating it prevents
the absence of evidence from being inferred from silence.

The same rows are exported by the workpaper button, which is why the definition lives in one
function: a log on screen that disagreed with the log in the export would be unreliable. Where the reply and the log disagree, the log governs.

## The audit trail as the system of record

`agents/budget.py` computes spend by reading the audit trail back, so where that trail lives
decides whether a spend cap means anything.

On a container filesystem the trail is specific to each instance and is lost on restart. On
Cloud Run at `--min-instances 0`, this reduced `SPEND_CAP_USD_MONTH=25` to a limit of $25
since the current container started: after an overnight scale-to-zero, recorded spend reset to
zero. The control was, in effect, telemetry presented as a cap.

Pointing `AGENT_AUDIT_PATH` at mounted shared storage fixes the lifetime, but object stores
have no append semantics, so two instances writing one object corrupt each other.
Accordingly, `AGENT_AUDIT_SHARD=auto` gives each process its own file and every read globs and merges
them, in **timestamp** order rather than file order — `tool_trajectory` feeds the trajectory
evals and the UI slices a turn with `ts >= started`, and interleaved shards in arbitrary order
would silently corrupt both. A torn final line is skipped rather than raised on, because
another instance may be mid-flush and a partial read that returned zero spend would disable
the cap precisely when it is under load.

When the variable is unset, the trail remains a single file, which is appropriate for local
development.

**None of this makes the application-level caps authoritative.** They are code executing
within the system they are intended to limit, and a visitor obtains a new session and a new
turn counter by reloading the page. The only hard ceiling is the spend limit on the Claude Console workspace, because
the API enforces it. When that limit is reached, the application displays a single message
stating that the demonstration budget is exhausted; previously, the visitor was shown a stack
trace.

## Harness (Google 5-Day Agentic Engineering alignment)

| Layer | Where | Function |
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
./scripts/py.sh evals/run_evals.py --all --k 2   # needs ANTHROPIC_API_KEY; writes evals/last_run.json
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
│   ├── _claude_aws.py               Claude API client + runtime configuration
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
├── tests/                           pytest suites + 2 script-style suites
└── .github/workflows/               CI gate
```

## Extending

- **Real scanner data:** replace `build_findings_db.py` with an export from your
  vulnerability scanner / GRC tool; keep the four-table schema.
- **More checks:** add a `@tool` in `control_validator.py` that returns `_result(...)`
  and append it to `VALIDATOR_TOOLS`. The supervisor prompt does not need to change.
- **Ticket sink:** `Remediation_Writer` returns structured `RemediationTicket` objects -
  connect `RemediationPlan.tickets` to Jira/Buganizer behind a human approval gate.
