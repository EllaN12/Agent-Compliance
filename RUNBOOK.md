# Runbook — Agentic Compliance Team

Operating procedures for this service: provisioning, routine operation, monitoring,
troubleshooting and incident response. Architecture is described in [README.md](README.md);
the control mapping is in [AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md);
deployment design decisions are in [DEPLOY.md](DEPLOY.md).

**Service owner:** EllaN12 · **Hosting:** Google Cloud Run (`us-central1`) · **Secrets:**
Google Secret Manager · **Model:** Claude Sonnet 5 at `effort=medium`, first-party Claude API
on a spend-capped workspace

---

## 1. Quick reference

| Item | Value |
|---|---|
| Health check | `GET /_stcore/health` → `ok` |
| Application port | 8501 |
| Audit trail | `data/audit/trace.jsonl` locally; in production, a Cloud Storage bucket if one is mounted (JSONL, one span per line) |
| Filed tickets | `data/tickets/filed_tickets.jsonl` |
| Policy | `policies.yaml` — loaded at process start only |
| Recursion cap | 12 model calls per turn (cost circuit breaker) |
| Cold start | 20–40 s on a new container |

### Required configuration

| Variable | Required | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | Key scoped to a Claude Console workspace with a spend limit (phase 2). Create it with **no expiry**; expiry cannot be extended later (see §3.6) |
| `AGENT_ENV` | No | `dev` (default) or `prod`. A label recorded in the audit trail; it changes no rule |
| `CLAUDE_MODEL` | No | `claude-sonnet-5` (default) or `claude-opus-5` |
| `CLAUDE_EFFORT` | No | Worker reasoning effort; `medium` by default |
| `CLAUDE_CACHE` | No | `1` by default; `0` disables prompt caching |
| `SPEND_CAP_USD_MONTH` / `_DAY` | No | Application-level spend guard; 0 or unset means not enforced by the application |
| `MAX_TURNS_PER_SESSION` | No | Limits the number of turns in one visitor session |
| `APP_PASSCODE` | No | If set, visitors must enter it. If unset, the application is open, in every environment |
| `APP_PUBLIC` | No | `1` keeps the application open even if a passcode is set |
| `AGENT_AUDIT_PATH` / `AGENT_AUDIT_SHARD` | In production | Location of the audit trail, and `auto` to write one shard per process (see DEPLOY.md) |
| `CORPUS_EXCLUDE` | No | Publications excluded from the index; unset by default (see DATA.md) |

---

## 2. Implementation — from initial setup to production

First-time provisioning, step by step. Each phase concludes with a checkpoint that determines
whether to proceed. Checkpoints must not be skipped on the basis that a previous phase
appeared successful; several of these failures are otherwise silent.

**Phases 1–6 establish a complete local installation** at a model cost of a few cents.
**Phases 7–12 deploy it to the public internet.** **Phase 11 is mandatory**: it prevents a
public URL from incurring unbounded cost.

Two decisions have been made in advance and should be understood before starting:

- **The model is reached through the first-party Claude API.** This path supports a hard
  spend cap on a dedicated Claude Console workspace, which is the authoritative cost control
  for a public demonstration. Phase 2 describes the cap.
- **The default model is Claude Sonnet 5 at `effort=medium`**, approximately 60% less
  expensive per engagement than Opus 5 at `high`. This is the appropriate trade-off for a
  demonstration assessed on its architecture.

---

### Phase 1 — Prerequisites

Confirm each of the following. The versions are significant: the code is pinned to Python 3.13.

```bash
python3 --version          # expect 3.13.x
docker --version           # any recent release is acceptable
gcloud --version
gcloud auth list
```

The final command should list an active account. If it does not, run `gcloud auth login`
before proceeding; every phase from 7 onward depends on it.

The following are also required:

- A **Claude Console account** with billing configured (https://platform.claude.com)
- A **Google Cloud project** with billing enabled

> **Checkpoint:** `gcloud auth list` shows an active account, and sign-in to the Claude
> Console succeeds.

---

### Phase 2 — Create a capped Claude workspace

This is the most important phase for cost control and takes approximately two minutes. A
**workspace** is a compartment within the Anthropic organisation with its own API keys and
its own spend limit. A limit cannot be set on the Default Workspace, so the demonstration
requires a dedicated workspace.

1. Open the Claude Console → **Settings → Workspaces**.
2. Click **Create workspace**. Assign an unambiguous name, for example
   `Demonstration — agentic-compliance-team`. Select a colour to distinguish it in the
   workspace switcher. Click **Create**.
3. Open the new workspace → **Spend limits** tab. Set a **monthly spend limit** no greater
   than an amount that could be lost in full without concern. **$25–30 is sufficient** for a
   demonstration deployment: at Sonnet 5 defaults an engagement costs approximately $0.24, so
   $25 covers well over one hundred complete sessions.
4. On the same tab, set **alert thresholds** (for example at 50% and 80%) so that spend is
   reported before the cap halts the demonstration.
5. Go to **API keys** → **Create key**. Scope the key **to this workspace**, not to all
   workspaces. Name it after its deployment location, for example
   `demo-agentic-compliance-team`.
6. Set the expiration to **Never**. The key will reside in Secret Manager and be rotated
   deliberately (§3.6); a 30-day key would cause the demonstration to fail without warning a
   month after deployment, and **expiry cannot be changed after the key is created**. If the
   organisation enforces a maximum expiration policy, **Never** is unavailable — select the
   longest permitted period and schedule the rotation date.
7. Copy the key immediately; the Console will not display it again. It must not be stored in
   the repository, in shell history, or in any file that may be committed.

```bash
 export ANTHROPIC_API_KEY='sk-ant-...'     # leading space keeps it out of shell history in most shells
```

Effect of this configuration: every request made with that key runs in that workspace and
counts only against its cap. When the cap is reached **the API itself refuses requests** —
HTTP 400, with a message beginning *"You have reached your specified workspace API usage
limits"*. No defect in this repository can cause spend beyond it, and the demonstration
cannot consume budget allocated to other purposes.

> **Checkpoint:** the workspace appears under Settings → Workspaces with a monthly spend
> limit shown, and a key scoped to it has been issued.

---

### Phase 3 — Local installation

```bash
git clone https://github.com/EllaN12/Agent-Compliance.git
cd Agent-Compliance

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
```

The installation retrieves pinned versions and should complete without resolver warnings.

Create `.env` containing two values: `ANTHROPIC_API_KEY`, set to the key from phase 2, and
`APP_PUBLIC=1`, so that local runs open without a passcode. The defaults for all other settings
are the intended configuration. `.env` is excluded from version control and from the image.

Build the synthetic data:

```bash
python data/build_findings_db.py           # synthetic systems, controls, findings
python data/build_remediated_evidence.py   # remediated evidence fixtures
python data/fetch_frameworks.py            # lists the source PDFs to download
```

> **Checkpoint:** each build script reports what it created and exits 0. No model has been
> called and no cost has been incurred at this stage.

---

### Phase 4 — Offline verification

```bash
pytest                                # full pytest suite
python tests/test_harness.py          # policy, approval gate, audit trail, eval scoring
python tests/test_validator_tools.py  # the deterministic checks
```

Every suite must pass. None of them calls a model, so a failure here is a code or data
problem, not a credentials problem — resolve it before incurring any cost.

> **Checkpoint:** pytest reports no failures, followed by `ALL PASS` from each script-style
> suite.

---

### Phase 5 — First live model call

This is the first step that incurs cost, amounting to a few cents.

```bash
./scripts/run_app.sh
```

Open http://localhost:8501. The application opens directly, with no passcode (`APP_PUBLIC=1` in
`.env`, phase 3). The script always uses this project's `.venv` and `.env`, whatever the
terminal has active or exported. Submit the example question from the sidebar:

> *"Which controls apply to an agent that can merge pull requests on its own?"*

Observe the status line above the answer: it streams the supervisor's routing decision, then
each tool call, then the worker's answer token by token, and concludes with a summary such as
*"Done in 14.2s · 5 model calls · 6 tool calls · 18,340 tokens"*.

> **Checkpoint:** the answer cites control IDs such as `[NIST AI RMF MEASURE-2.6]`, and the
> turn summary reports a token count. On failure: a `RuntimeError` naming
> `ANTHROPIC_API_KEY` means `.env` was not loaded or the variable is not exported; a 400
> referring to spend limits means the workspace cap from phase 2 has already been reached; for
> any other error, see §5 Troubleshooting.

---

### Phase 6 — Record the eval baseline

Complete this **before** deploying. It provides evidence that the system functions as
specified, costs approximately one dollar, and closes open item **OI-01** in the requirements
matrix.

```bash
./scripts/py.sh evals/run_evals.py --all --k 2
```

The runner reports each case as it executes, followed by a summary: trigger accuracy against
the 90% threshold, and `pass^2` per trajectory. If trigger accuracy is below 90%, or a
negative case routes to the worker it should have avoided, revise the supervisor prompt in
`agents/supervisor.py` and run the suite again; this iteration is the purpose of the eval.

Once it passes, commit the run so that it is available for review:

```bash
cp evals/last_run.json evals/sample_run.json
git add evals/sample_run.json
git commit -m "Record eval baseline"
```

> **Checkpoint:** `run_evals.py` exits 0 and `evals/sample_run.json` is committed. Five rows
> of the requirements matrix move from Partially met to Met.

---

> **Phases 7–12 deploy to the public internet.** If only a local installation is required,
> stop here — phases 1–6 constitute a complete, verified setup.

---

### Phase 7 — Prepare the Google Cloud project

```bash
export GCP_REGION=us-central1          # us-central1, us-east1 or us-west1 for the free tier
export SERVICE=agentic-compliance-team
gcloud config set project YOUR_PROJECT_ID
export PROJECT=$(gcloud config get-value project)
gcloud services enable run.googleapis.com secretmanager.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com
```

> **Checkpoint:** the variables are non-empty and the services report as enabled.

---

### Phase 8 — Store the secrets

The key must never be entered into a service configuration, where it is readable by anyone
with describe access, and must never be included in the image.

```bash
printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets create anthropic-api-key --data-file=-
```

The deployment is served without a passcode (`APP_PUBLIC=1`, phase 10); spend is bounded by
the Claude Console workspace limit (11c). No passcode secret is created.

Cloud Run resolves secrets using the service's runtime service account. Grant it access to
the secret explicitly:

```bash
export RUNTIME_SA=$(gcloud projects describe $PROJECT --format='value(projectNumber)')-compute@developer.gserviceaccount.com
for s in anthropic-api-key; do
  gcloud secrets add-iam-policy-binding $s \
    --member="serviceAccount:$RUNTIME_SA" --role=roles/secretmanager.secretAccessor
done
```

> **Checkpoint:** `gcloud secrets list` shows `anthropic-api-key`.

---

### Phase 9 — Build and push the image

`data/fetch_frameworks.py` must report all sources present before building; otherwise the
image ships with an incomplete corpus.

**Cloud Build (preferred).** Builds the image, runs the test suites inside it, verifies the
contents of the shipped vector store, and pushes only if every step passes:

```bash
gcloud artifacts repositories create apps --repository-format=docker --location=$GCP_REGION 2>/dev/null || true
export IMAGE="${GCP_REGION}-docker.pkg.dev/${PROJECT}/apps/${SERVICE}:latest"
gcloud builds submit --config cloudbuild.yaml --substitutions=_IMAGE="$IMAGE" .
```

**Local Docker (alternative).**

```bash
gcloud auth configure-docker $GCP_REGION-docker.pkg.dev --quiet
docker build --platform linux/amd64 -t "$IMAGE" .
docker push "$IMAGE"
```

> **The braces around `${SERVICE}` are required.** In zsh — the default shell on macOS —
> `:l` after a parameter expansion is the *lowercase modifier*, so `$SERVICE:latest` expands
> to `${SERVICE:l}` followed by a literal `atest`, producing an image named
> `…/agentic-compliance-teamatest`. The build and the push both succeed, and the deployment
> then fails with "image not found" for a name that was never entered. `${SERVICE}:latest` is
> not affected.

`--platform linux/amd64` is mandatory when building on Apple silicon. Cloud Run runs x86, and
an arm64 image fails to start with an exec format error.

The build embeds the framework corpus into Chroma, so the image ships with the vector store
populated and the first RAG query does not incur the indexing cost. The build takes several
minutes.

> **Checkpoint:** `gcloud artifacts docker images list $GCP_REGION-docker.pkg.dev/$PROJECT/apps`
> lists the image with a recent push.

---

### Phase 10 — Create the service

```bash
gcloud run deploy "$SERVICE" \
  --image "$IMAGE" --region "$GCP_REGION" --port 8501 \
  --cpu 1 --memory 2Gi --cpu-boost --execution-environment gen2 \
  --min-instances 0 --max-instances 2 --concurrency 20 --timeout 3600 \
  --session-affinity --allow-unauthenticated \
  --set-env-vars AGENT_ENV=prod,APP_PUBLIC=1,SPEND_CAP_USD_MONTH=25,SPEND_CAP_USD_DAY=3,MAX_TURNS_PER_SESSION=12 \
  --set-secrets ANTHROPIC_API_KEY=anthropic-api-key:latest

gcloud run services describe "$SERVICE" --region "$GCP_REGION" --format='value(status.url)'
```

Then mount the durable audit trail, as described in DEPLOY.md, **Durable audit trail**.
Without it, the spend caps reset whenever an instance stops.

Settings with material consequences:

- **`AGENT_ENV=prod`** labels audit records as production. It changes no rule.
- **`APP_PUBLIC=1`** serves the endpoint without a passcode, as a deliberate decision. The
  hard spend ceiling is the Claude Console workspace limit (11c), not the application.
- **`--max-instances 2`** bounds cost: each instance can incur Claude API charges.
- **Secrets by reference, not value.** `--set-secrets`, never `--set-env-vars`, for the key,
  so the value never appears in the service configuration.
- **`--session-affinity` and `--timeout 3600` are required, not tuning.** Streamlit holds a
  websocket and keeps session state in the server process; without affinity a reconnect can
  reach another instance and lose the visitor's thread, and the default 300 s timeout would
  terminate an engagement mid-response.

> **Checkpoint:** the service is `Ready`, and
> `curl -s https://YOUR-SERVICE-URL/_stcore/health` returns `ok`.

---

### Phase 11 — Protect the public endpoint

The URL is now reachable by any holder of the link, and **every turn incurs model charges**.
Four controls apply, all of them mandatory.

**11a. Confirm the gate is in the intended state.** Open the service URL in a private window.

> A health check returns `ok` in every state — it reports only that Streamlit has started.
> Only the browser check establishes the state of the gate.

- Passcode prompt displayed: the gate is enabled.
- Chat displayed directly: the endpoint is open to anyone with the link. If you intended a
  passcode, `APP_PASSCODE` did not reach the service or `APP_PUBLIC=1` is set. The application
  does not refuse to start without one, so this check is the only thing that catches it.

> **Operating without a passcode is a deliberate decision, not a shortcut.** External
> reviewers are unlikely to request a passcode, which is a legitimate reason to operate without
> one. In that configuration, however, the Console workspace limit is the only control between
> the public URL and the account balance. Set that limit *first* (11c) and treat
> `SPEND_CAP_*` as telemetry rather than as a control: it is code executing within the system
> it limits, and a visitor obtains a new session and turn counter by reloading the page.

**11b. Confirm the spend guards are active.** Spend is not displayed in the application, so
check that the caps reached the container. The output should include `SPEND_CAP_USD_MONTH`,
`SPEND_CAP_USD_DAY` and `MAX_TURNS_PER_SESSION`:

```bash
gcloud run services describe agentic-compliance-team --region us-central1 --format='yaml(spec.template.spec.containers[0].env)'
```

**11c. Confirm the workspace cap is in place.** In the Claude Console, the demonstration
workspace should show its monthly spend limit. This is the only control the application
cannot bypass, because the API enforces it. It is the authoritative control, because the
application's own guards are advisory code executing within the system being limited.

**11d. Add a hosting budget alert.** Configure it in the Google Cloud console under
**Billing → Budgets & alerts**; there is no single CLI call, as it requires the billing account
ID and a notification channel. Set the threshold at $10 although expected spend is $0; the
purpose of the alert is to detect the case in which that expectation proves incorrect.

> **Checkpoint:** the gate behaves as intended; the spend caps are set on the service; the Console
> workspace shows a spend limit; the hosting budget exists.

---

### Phase 12 — Post-deployment smoke test

Submit the phase 5 question on the deployed URL.

> **Checkpoint:** a complete answer with a turn summary, a routing table and an evidence log
> beneath it. A healthy container demonstrates only that Streamlit has started, not that the
> Claude API is reachable; only this test verifies the full path. If the health check passes
> but prompts fail, check first that the runtime service account holds the
> `secretAccessor` binding from phase 8.

---

### Phase 13 — Continuous integration (optional)

Tests and the secret scan run on every push and require no secrets. The eval job is
triggered manually; see `.github/workflows/agent-quality.yml` for the repository secrets it
expects. To deploy on merge rather than from a workstation, invoke `cloudbuild.yaml` from a
Cloud Build trigger connected to the repository.

---

### Phase 14 — Decommissioning

```bash
gcloud run services delete "$SERVICE" --region "$GCP_REGION"
gcloud secrets delete anthropic-api-key
gcloud artifacts repositories delete apps --location=$GCP_REGION
```

Then archive the Claude workspace in the Console, which archives its API keys within seconds.
Archiving cannot be undone.

---

## 3. Routine procedures

### 3.1 Start locally

```bash
source .venv/bin/activate
python data/build_findings_db.py          # idempotent, seeded
python data/build_remediated_evidence.py
python data/fetch_frameworks.py           # confirms the source PDFs are present
./scripts/run_app.sh
```

The first run builds the Chroma vector store at `data/frameworks_chroma_v3.db` and downloads
the local ONNX embedder (~80 MB, once). The first start is therefore slow; the store is
pre-built into the Docker image, so this does not occur in production.

### 3.2 Verify before any deployment

```bash
pytest
python tests/test_harness.py        # script-style (OI-08)
python tests/test_validator_tools.py
```

No API key is required. All three must pass. CI runs the same set on every push, and
`cloudbuild.yaml` runs it again against the built image.

### 3.3 Redeploy

First-time provisioning is covered in §2. For an existing service, rebuild and push the image
(phase 9), then roll the service forward explicitly; Cloud Run does not redeploy on a registry
push:

```bash
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$GCP_REGION"
```

Confirm that `/_stcore/health` returns `ok`, then run one example prompt from the sidebar to
confirm the model path works; a healthy container demonstrates only that Streamlit has
started, not that the Claude API is reachable.

### 3.4 Run the evals

Each full run incurs a cost of approximately $1 on the Sonnet 5 default, or approximately
$2–3 on Opus 5. Requires `ANTHROPIC_API_KEY`.

```bash
./scripts/py.sh evals/run_evals.py --all --k 2
```

Gate: trigger accuracy ≥ 90%, negative cases hold, `pass^k` on every trajectory. The run
writes `evals/last_run.json`. This is **OI-01**: the suite has not yet been run against a live
endpoint, so the first run is a deliverable rather than a routine check.

### 3.5 Change the model or cost profile

Set `CLAUDE_MODEL` / `CLAUDE_EFFORT` in the service environment and redeploy. The default
pair is Sonnet 5 at `medium`; Opus 5 at `high` costs approximately 2.5 times as much per
engagement. Changing either invalidates the prompt cache; the subsequent few turns are slower
and more expensive.

### 3.6 Rotate the Claude API key

```bash
./scripts/rotate_key.sh
```

The script reads the new key from a hidden prompt and pipes it directly to Secret Manager, so
it is never a command argument; arguments are visible in `ps` and in shell history. It
validates the key against the API *before* any cutover, adds the new secret version, updates
`.env` so local runs do not diverge from the deployed service, restarts the service because
secrets resolve at container start, and only then disables the old version. If the health
check fails it stops with the old version still enabled, so that the change can be reversed.

Two steps are deliberately left to the operator, because both are Console actions: deleting
the old key, and confirming that the new key belongs to a workspace that still has a spend
limit. A new key in a different workspace would have no cap.

Rotation is required when a key is approaching expiry, or immediately if one is disclosed.
Expiration is fixed at creation and **cannot be extended**, and an expired key cannot be
reactivated — requests return `401 authentication_error`. Anthropic notifies the key's
creator by email 7 days in advance for keys with a lifetime of 14 days or more. Deployment
keys should be created with **no expiry**, since they reside in Secret Manager and are rotated
deliberately. If the organisation enforces a maximum expiration policy, **Never** is
unavailable and this procedure becomes a recurring scheduled task.

The equivalent manual procedure, which creates the new key before retiring the old one so
there is no downtime:

```bash
# 1. In the Console: Settings > API keys > Create key.
#    Same workspace as the old key, same naming convention, expiry Never.

# 2. Add the new value as a new secret version. The service references ":latest", so nothing
#    in the service configuration changes.
gcloud secrets versions add anthropic-api-key --data-file=-

# 3. Restart the service so the container picks it up. Secrets are resolved at container
#    start, so a running instance retains the old value until it is replaced.
gcloud run services update "$SERVICE" --region "$GCP_REGION"

# 4. Verify on the deployed URL, then delete the old key in the Console.
```

Step 3 is the step most frequently omitted: updating the secret alone has no effect on a
container that is already running.

> **Checkpoint:** a question on the deployed URL returns an answer after the restart, and the
> old key has been deleted rather than left disabled.

If a key has been disclosed, perform steps 1 and 2 immediately, then **Disable** the old key
in the Console rather than deleting it. Disabling is reversible should the key in use have
been misidentified; deletion is not.

---

## 4. Monitoring

### 4.1 The audit trail is the primary instrument

Every span is one JSON line in the audit trail:

| Span | Emitted by | Key fields |
|---|---|---|
| `route` | supervisor | `next`, `reason` |
| `worker` | each worker node | `tier`, plus `sql` / `error` for the analyst |
| `model` | every model call | `input_tokens`, `output_tokens`, `tool_calls` |
| `tool` | every tool call | `tool`, `args`, `status`, `result` |

All spans carry `ts`, `env`, `thread_id`, `worker`, `duration_ms`, `status`.

```bash
# Cost of one conversation
jq -s '[.[]|select(.span=="model")]|{calls:length, in:(map(.input_tokens//0)|add), out:(map(.output_tokens//0)|add)}' \
  data/audit/trace.jsonl

# Every denied or approval-blocked tool call
jq -c 'select(.span=="tool" and (.status=="denied" or .status=="awaiting_approval"))' data/audit/trace.jsonl

# Slowest turns
jq -c 'select(.span=="worker")|{thread_id,worker,duration_ms}' data/audit/trace.jsonl | sort -t: -k4 -rn | head
```

In production, run the same queries over the shards in the mounted bucket.

### 4.2 Indicators

| Signal | Healthy | Investigate when |
|---|---|---|
| Model calls per turn | 3–8 | ≥ 11 — approaching the recursion cap |
| `status: denied` on tools | Rare | Any sustained rate — a worker is repeatedly requesting a tool it is not granted |
| Cache reads | Present after the first turn | Absent — indicates silent cache invalidation; check for a changed prefix |
| Turn latency | 10–25 s | Consistently > 60 s |

The UI shows per-turn latency, model calls, tool calls and tokens in the status line, which is
the quickest view without opening the file.

---

## 5. Troubleshooting

### `RuntimeError: CLAUDE_PLATFORM=api needs ANTHROPIC_API_KEY in the environment`
Raised at client construction, before any request. Locally, `.env` was not loaded or the
variable was not exported. In the deployed service, the `ANTHROPIC_API_KEY` secret reference
did not resolve; confirm that the runtime service account holds
`roles/secretmanager.secretAccessor` on the secret.

### `400 ... You have reached your specified workspace API usage limits`
The workspace spend cap from phase 2 is exhausted. This indicates the control is operating as
intended. Raise the limit in the Console, or wait for the next monthly period. The
application's own guard should normally stop requests before this point, so this error
indicates that `SPEND_CAP_USD_MONTH` is unset or higher than the workspace cap.

### `401 authentication_error`
The key has expired, been disabled, or been deleted. Rotate it (§3.6).

### `PolicyViolation: <worker> binds tools not declared in policies.yaml: [...]`
Raised at worker construction, so the application will not start. A `@tool` was added to a
worker's tool list without being declared in `policies.yaml`. Add it under that worker's
`allowed_tools`, choosing the tier deliberately. **Do not** widen the tier to suppress the
error — if the tool changes anything, it belongs in `action_allowed` + `requires_approval`.

### A tool returns "Policy Violation" within the conversation
Unlike the preceding case, this indicates that the gate operated correctly. The model
requested a tool the worker is not granted. The worker receives the message and can self-correct. Action is
required only if it recurs, which indicates that the worker's prompt and its allowlist are
inconsistent.

### "Human approval required before create_jira_ticket"
Working as designed. `create_jira_ticket` is `action_allowed` and gated. To permit it, pass the
approval in the run configuration:

```python
config={"configurable": {"thread_id": tid, "approved_tools": {"create_jira_ticket": True}}}
```

Never remove the tool from `requires_approval` to unblock a demonstration.

### Retrieval returns nothing, or answers cite no control IDs
The vector store is empty or was built from an incomplete corpus. Check the sources, then
rebuild:

```bash
python data/fetch_frameworks.py --verify
rm -rf data/frameworks_chroma_v3.db      # forces a rebuild on next use
```

A digest mismatch is not necessarily an error, as publishers issue revisions. Re-run
`tests/test_corpus_and_retrieval.py` after replacing a document, because chunk counts are
pinned.

### `GraphRecursionError` / turn ends early
The turn reached the 12-step cap. The graph already prevents the usual causes (`team.py`):

- a worker is called at most twice per question (`MAX_CALLS_PER_WORKER`), and the second call
  carries the supervisor's reason for asking again;
- a worker that reports `cannot_answer` is not called again until another worker has replied.

When either rule ends a turn, the `route` span's `reason` begins `Stopped:`. Find them with:

```bash
grep '"reason": "Stopped:' data/audit/trace.jsonl
```

A `Stopped:` entry means the supervisor chose a worker that could not help. Read the `outcome`
and `missing` fields on the `worker` spans for that `thread_id`, then correct the worker
descriptions in `agents/supervisor.py` and add the question to `evals/eval_cases.json`; the
evals fail any case where the guard steps in. Raising the cap addresses only the symptom and
raises the cost ceiling.

### `pytest` collects nothing or aborts
`test_harness.py` and `test_validator_tools.py` are script-style and call `sys.exit()` at
import. `pyproject.toml` excludes them; run them directly. Tracked as **OI-08**.

### Slow first request after a period of inactivity
Cold start, ~20–40 s for this image. Setting `--min-instances 1` keeps one instance running.
The cold start is the accepted trade-off for near-zero monthly cost, so this is a
configuration decision rather than a fault; `--cpu-boost` shortens it in either case.

---

## 6. Incident response

### Public endpoint abuse

Symptoms: a spend spike, or many `route` spans from unrecognised threads.

1. **Contain.** If the endpoint is passcode-gated, rotate `APP_PASSCODE` (add a new secret
   version and restart the service), which invalidates every visitor session. If the endpoint
   is public, or spend continues to rise, withdraw public access without tearing down the
   service:
   ```bash
   gcloud run services remove-iam-policy-binding "$SERVICE" --region "$GCP_REGION" \
     --member=allUsers --role=roles/run.invoker
   ```
2. **Quantify.** Sum `output_tokens` across `model` spans grouped by `thread_id`:
   ```bash
   jq -s 'group_by(.thread_id)[]|{thread:.[0].thread_id, out:(map(.output_tokens//0)|add)}' \
     data/audit/trace.jsonl
   ```
3. **Reduce exposure.** Set `CLAUDE_MODEL=claude-sonnet-5`, `CLAUDE_EFFORT=low` and
   `--max-instances 1`.
4. If abuse persists, restore a passcode gate before restoring public access, or share the
   link only on request:
   ```bash
   printf '%s' "$(python -c 'import secrets; print(secrets.token_urlsafe(12))')" \
     | gcloud secrets create app-passcode --data-file=-   # or add a version if it exists
   gcloud secrets add-iam-policy-binding app-passcode \
     --member="serviceAccount:$RUNTIME_SA" --role=roles/secretmanager.secretAccessor
   gcloud run services update "$SERVICE" --region "$GCP_REGION" \
     --remove-env-vars APP_PUBLIC --update-secrets APP_PASSCODE=app-passcode:latest
   ```

### Runaway cost
1. Check spend: sum `output_tokens` across `model` spans for recent threads.
2. Set `--max-instances 1`, `CLAUDE_MODEL=claude-sonnet-5` and `CLAUDE_EFFORT=low`; redeploy.
3. If spend continues, withdraw public access as in the preceding procedure. The service
   remains deployed and stops incurring charges. `recursion_limit` bounds a single turn, not a
   user issuing many turns.

### A credential reached the repository or a prompt
1. Rotate the credential first. Assume disclosure.
2. Remove it from history (`git filter-repo`) and force-push; a revert leaves it in history.
3. Check the audit trail for `tool` spans whose `args` contain it.
4. `sanitize_args` refuses credential-shaped arguments — if one passed, widen the patterns
   in `agents/harness.py` and add a regression test.

### Defective deployment
Cloud Run retains previous revisions. List them and route all traffic to the last good one:

```bash
gcloud run revisions list --service "$SERVICE" --region "$GCP_REGION"
gcloud run services update-traffic "$SERVICE" --region "$GCP_REGION" --to-revisions=REVISION_NAME=100
```

The SQLite checkpointer resides on the container filesystem, so conversation history does not
survive a redeployment; this is expected and documented in DEPLOY.md.

### Suspected prompt injection via evidence
Evidence files are read as data, and every verdict comes from Python, not the model, so an
injected instruction cannot change a PASS/FAIL. It *can*, however, alter the narrative.
Compare the worker's prose against the `tool` spans for that thread; the spans are
authoritative. Adversarial eval coverage is **OI-02**.

---

## 7. Escalation and change control

| Change | Requires |
|---|---|
| Prompt or worker logic | Tests pass; eval case updated if behaviour changed |
| New tool | Declared in `policies.yaml` with a deliberate tier; eval case added |
| Raising a worker's tier | Explicit review — this is the control the project demonstrates |
| Dependency update | Re-pin `requirements.txt`; full suite re-run |
| Policy change | Review the `policies.yaml` diff as a control change, not a configuration adjustment |

Contribution rules: [CONTRIBUTING.md](CONTRIBUTING.md). Disclosure: [SECURITY.md](SECURITY.md).
