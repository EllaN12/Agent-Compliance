# Deployment

The service is deployed as a container on **Google Cloud Run**. The model is reached through
the **first-party Claude API**, and the API key is held in **Google Secret
Manager**. Step-by-step provisioning is set out in [RUNBOOK.md](RUNBOOK.md) §2; this document
records the design decisions and the configuration that the deployment depends on.

The `Dockerfile` pre-computes everything it can (synthetic data, remediated evidence
fixtures and the RAG vector store), so a new container only imports Python and builds the
graph. The image is host-agnostic: port `8501`, health check `/_stcore/health`.

## Hosting cost

Figures are order-of-magnitude estimates and should be confirmed with the Google Cloud pricing
calculator. At demonstration traffic levels the Claude API charge is a few dollars a month.

| Configuration | Idle cost / month | Basis |
|---|---|---|
| **Google Cloud Run**, `us-central1`, min instances 0 | **~$0** | Scales to zero and requires no load balancer. The free tier (180k vCPU-seconds, 360k GiB-seconds, 2M requests per month) comfortably covers demonstration traffic |
| Google Cloud Run, min instances 1 | Billed continuously for one instance | Eliminates the cold start at the cost of a standing charge |

**Recommendation.** Retain `--min-instances 0`. The cold start is the only cost of scaling to
zero, and it is mitigated as described below.

The application has no dependency on the host for model access: it communicates with the
Claude API directly. The API key is scoped to one Claude Console workspace with a hard monthly
spend limit, and that limit is the control that bounds financial exposure (see
`SECURITY.md`).

## Latency and mitigations

A turn comprises several *sequential* model calls: supervisor → worker (1–3 calls with tools)
→ supervisor. The choice of host does not alter this. The following measures affect perceived
responsiveness:

| Measure | Effect | Location |
|---|---|---|
| **Streaming** the graph (`updates` + `messages`, subgraphs) | Routing, tool calls and worker tokens appear as they occur rather than after the whole turn | `ui_stream.py` |
| **Prompt caching**, enabled by default | The stable prefix is a cache hit, reducing time-to-first-token and input cost to ~10% | `agents/_claude_aws.py` (`CLAUDE_CACHE`) |
| Sonnet 5 at `effort=medium` as the default | ~60% lower cost per engagement than Opus 5 at `high`; both can be raised for the recorded eval run | `agents/_claude_aws.py`, Dockerfile environment |
| Supervisor at `effort=low` | Routing is a bounded decision | `team.py` |
| Warm-up in `@st.cache_resource` | Graph, clients, checkpointer and vector store are built once per container, not per session | `app.py` |
| Build-time data and vector store | No first-request penalty | `Dockerfile` |
| Startup CPU boost (`--cpu-boost`) | Shortens the cold start (~20–40 s for this image) | Cloud Run service configuration |

During a cold start `app.py` displays a progress indicator ("Warming up the team…") rather
than a blank page.

## Build and push the image

**Cloud Build (preferred).** `cloudbuild.yaml` builds the image, runs the test suites inside
it, verifies that the image holds the SSAE 18 summary and not the AICPA text, and pushes to Artifact
Registry only if every step passes.

```bash
gcloud builds submit --config cloudbuild.yaml .
```

**Local Docker (alternative).**

```bash
export PROJECT=$(gcloud config get-value project) GCP_REGION=us-central1   # a free-tier region
gcloud artifacts repositories create apps --repository-format=docker --location=$GCP_REGION 2>/dev/null || true
gcloud auth configure-docker $GCP_REGION-docker.pkg.dev
export IMAGE=$GCP_REGION-docker.pkg.dev/$PROJECT/apps/agentic-compliance-team:latest
docker build --platform linux/amd64 -t $IMAGE . && docker push $IMAGE
```

`--platform linux/amd64` is mandatory when building on Apple silicon; Cloud Run runs x86 and
an arm64 image fails to start with an exec format error.

## Deploy the service

```bash
gcloud services enable run.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com

printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets create anthropic-api-key --data-file=-

gcloud run deploy agentic-compliance-team \
  --image "$IMAGE" --region "$GCP_REGION" --port 8501 \
  --cpu 1 --memory 2Gi --cpu-boost --execution-environment gen2 \
  --min-instances 0 --max-instances 2 --concurrency 80 --timeout 3600 \
  --session-affinity \
  --allow-unauthenticated \
  --set-env-vars AGENT_ENV=prod,APP_PUBLIC=1,SPEND_CAP_USD_MONTH=25,SPEND_CAP_USD_DAY=3,MAX_TURNS_PER_SESSION=12 \
  --set-secrets ANTHROPIC_API_KEY=anthropic-api-key:latest
```

Five of these flags are required specifically for Streamlit or for cost control:

- `--session-affinity`. Streamlit holds a websocket and keeps session state in the server
  process. Without affinity a reconnect can reach another instance, and the visitor's thread
  and turn counter are lost.
- `--timeout 3600`. The request timeout also bounds the websocket. The default of 300 s would
  disconnect a visitor during an engagement.
- `--max-instances 2`. A denial-of-wallet control rather than a capacity decision: every
  instance can incur Claude API charges, and the workspace spend limit is the only hard
  ceiling (`SECURITY.md`).
- `--concurrency 80`. One page load fetches many small files at once. At 20, four visitors together
  had chart files rejected.
- `--cpu-boost`. Shortens the cold start accepted by setting `--min-instances 0`.

Secrets are passed by reference with `--set-secrets`, never by value with `--set-env-vars`, so
they do not appear in the service configuration.

### Access control

`--allow-unauthenticated` makes the service publicly reachable. Access is then governed by
`gate.py`:

| Configuration | Behaviour |
|---|---|
| `APP_PASSCODE` set | Visitors must enter the passcode |
| `APP_PUBLIC=1` | Served without a passcode, as an explicit decision. This is the configuration of the current demonstration environment |
| Neither | Served without a passcode |

The deployment runs with `APP_PUBLIC=1` and no passcode. The Claude Console workspace spend
limit is therefore the only hard ceiling on cost; set it before deploying. To gate the
endpoint again, create an `app-passcode` secret, attach it with
`--update-secrets APP_PASSCODE=app-passcode:latest` and remove `APP_PUBLIC`.

### Durable audit trail

`agents/budget.py` computes spend from the audit trail, so the trail must outlive individual
containers for the spend caps to be meaningful. The
current service has no bucket attached. To add one, writing one shard per process:

```bash
gcloud run services update agentic-compliance-team --region "$GCP_REGION" \
  --add-volume name=audit,type=cloud-storage,bucket=YOUR_AUDIT_BUCKET \
  --add-volume-mount volume=audit,mount-path=/mnt/audit \
  --update-env-vars AGENT_AUDIT_PATH=/mnt/audit/trace.jsonl,AGENT_AUDIT_SHARD=auto
```

The rationale is set out in README.md, **The audit trail as the system of record**.

## Notes

- The SQLite checkpointer resides on the container filesystem, so conversation history is
  reset on a redeployment or a scale-to-zero. This is acceptable for a demonstration; for
  production use, mount a volume or adopt a hosted checkpointer.
- Without a mounted bucket, `data/audit/trace.jsonl` is written inside the container and is
  lost when the instance stops.
- Never include `credentials.yml` or a key in the image. `.dockerignore` and `.gcloudignore`
  exclude common credential files; `SECURITY.md` describes the scanning step.
