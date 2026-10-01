# Deploying the Streamlit app

The `Dockerfile` pre-computes everything it can — synthetic data, remediated evidence
fixtures, the RAG vector store — so a fresh container only imports Python and builds the
graph. The image is plain: port `8501`, health check `/_stcore/health`, no host assumptions.

## Why this document changed

**AWS App Runner stopped accepting new customers on 30 April 2026.** Existing services keep
running and keep getting security and availability work, but no new features and no new
onboarding. AWS points new deployments at **Amazon ECS Express Mode**. If you have never run
an App Runner service in your account, that path is closed to you, which is why the runbook
no longer uses it.

It is not a like-for-like swap on price, and the difference is large enough to drive the
choice rather than follow it.

## What it costs to host this

Order of magnitude, `us-east-1`, confirm on each provider's calculator. At portfolio traffic
the Claude bill is a few dollars a month; the container is the larger line.

| Host | Idle cost / month | Why |
|---|---|---|
| **Google Cloud Run**, min instances 0 | **~$0** | scales to zero, no load balancer to pay for, and the free tier (180k vCPU-seconds, 360k GiB-seconds, 2M requests) covers portfolio traffic several times over |
| **ECS Express Mode**, min 1 task | **~$50** | ALB ~$16 plus Fargate 1 vCPU / 2 GB billed continuously ~$36 |
| ECS Express Mode, min 1 task, ARM64 | ~$45 | Graviton takes roughly 20% off the Fargate line |
| ECS Express Mode, min 0 tasks | ~$16–18 | only the ALB, which is billed whether or not a task is running |
| AWS App Runner, min size 1 | ~$10–20 | **closed to new customers** — listed only to explain the jump |
| AWS Lightsail container | $7 Nano / $10 Micro / $20 Small | flat rate with HTTPS included, but Nano is 512 MB and Micro is 1 GB; this image wants 2 GB, so the honest line is Small at $20 |

The jump from App Runner to Express Mode is not Express Mode being expensive. App Runner
billed **provisioned memory while idle and vCPU only while serving**; Fargate bills both
continuously. Nothing in Express Mode gives that back, and the ALB it provisions for you is a
fixed cost that survives scaling to zero.

**Recommendation.** If monthly cost matters — and for a portfolio demo an employer clicks
once, it should — deploy to Cloud Run. The app is a container with no AWS dependency at
runtime: `CLAUDE_PLATFORM=api` (the default) talks to the Anthropic API directly, so the host
has no say in the model path. Use ECS Express Mode if you want everything inside one AWS
account and the ~$45–50 is acceptable.

One thing you give up off AWS: `CLAUDE_PLATFORM=aws` uses SigV4 from an instance role, which
means no long-lived key in the environment. Elsewhere that is unavailable, so you are on
`CLAUDE_PLATFORM=api` with a key in a secret store. See `SECURITY.md` — the key is scoped to
one Console workspace with a hard spend limit, and that limit is what actually bounds the
damage.

## Where the time goes (and what was done about it)

A turn is several *sequential* model calls: supervisor → worker (1–3 calls with tools) →
supervisor. No host changes that. What changes how fast the app *feels*:

| Lever | Effect | Where |
|---|---|---|
| **Streaming** the graph (`updates` + `messages`, subgraphs) | routing, tool calls and worker tokens appear as they happen instead of after the whole turn | `ui_stream.py` |
| **Prompt caching** on by default | the stable prefix is a cache hit, so lower time-to-first-token and ~10% input price | `agents/_claude_aws.py` (`CLAUDE_CACHE`) |
| Sonnet 5 at `effort=medium` as the default | ~60% cheaper per engagement than Opus 5 at `high`; raise both for the recorded eval run | `agents/_claude_aws.py`, Dockerfile env |
| Supervisor at `effort=low` | routing is a bounded decision | `team.py` |
| Warm-up in `@st.cache_resource` | graph, clients, checkpointer and vector store built once per container, not per session | `app.py` |
| Build-time data and vector store | no first-request penalty | `Dockerfile` |
| One warm instance | avoids a cold start, ~20–40 s for this image | min instances 1 / `minTaskCount` 1 |

The cold start is the real cost of scaling to zero, and on Cloud Run it is what you trade for
$0. Startup CPU boost takes the edge off, and `app.py` already shows a spinner ("Warming up
the team…") rather than a blank page while it happens.

## Build and push the image

ECR, for the AWS path:

```bash
export AWS_REGION=us-east-1 ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
export IMAGE=$ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/agentic-compliance-team:latest
aws ecr create-repository --repository-name agentic-compliance-team >/dev/null 2>&1 || true
aws ecr get-login-password | docker login --username AWS --password-stdin $ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com
docker build --platform linux/amd64 -t $IMAGE .     # Fargate x86; use linux/arm64 with --cpu-architecture ARM64
docker push $IMAGE
```

Artifact Registry, for Cloud Run:

```bash
export PROJECT=$(gcloud config get-value project) GCP_REGION=us-central1   # a free-tier region
gcloud artifacts repositories create apps --repository-format=docker --location=$GCP_REGION 2>/dev/null || true
gcloud auth configure-docker $GCP_REGION-docker.pkg.dev
export IMAGE=$GCP_REGION-docker.pkg.dev/$PROJECT/apps/agentic-compliance-team:latest
docker build --platform linux/amd64 -t $IMAGE . && docker push $IMAGE
```

## Amazon ECS Express Mode

Express Mode provisions the Fargate service, an internet-facing Application Load Balancer
with SSL/TLS, auto-scaling, logging, and a URL of the form
`https://<service>.ecs.<region>.on.aws/`. It needs a **default VPC with public subnets** in
the region, or you pass your own with `--network-configuration`.

Two roles, with different jobs. Mixing them up is the usual first failure:

```bash
# 1. Task execution role - what ECS does ON YOUR BEHALF: pull the image, write logs, and
#    resolve the secrets below. Trust principal is ecs-tasks.amazonaws.com.
aws iam create-role --role-name ecsTaskExecutionRole --assume-role-policy-document '{
  "Version":"2012-10-17","Statement":[{"Effect":"Allow",
  "Principal":{"Service":"ecs-tasks.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name ecsTaskExecutionRole \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy

# 2. Infrastructure role - what ECS may CREATE for you: the ALB, target groups, security
#    groups, scaling policies. Trust principal is ecs.amazonaws.com, NOT ecs-tasks.
aws iam create-role --role-name ecsInfrastructureRoleForExpressServices --assume-role-policy-document '{
  "Version":"2012-10-17","Statement":[{"Sid":"AllowAccessInfrastructureForECSExpressServices",
  "Effect":"Allow","Principal":{"Service":"ecs.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name ecsInfrastructureRoleForExpressServices \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices
```

IAM roles are eventually consistent. A `create-express-gateway-service` call made straight
after creating them can fail to assume them; wait a minute and retry.

`AmazonECSTaskExecutionRolePolicy` does **not** grant access to your secrets. Without this
inline policy the task fails to start with a `ResourceInitializationError` whose message does
not obviously point at IAM:

```bash
aws iam put-role-policy --role-name ecsTaskExecutionRole --policy-name ReadDemoSecrets \
  --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"secretsmanager:GetSecretValue\",\"Resource\":[\"$KEY_ARN\",\"$PASSCODE_ARN\"]}]}"
```

Then create the service. `--cpu` and `--memory` are in vCPU and GB here, not task units:

```bash
aws ecs create-express-gateway-service \
  --service-name agentic-compliance-team \
  --execution-role-arn arn:aws:iam::$ACCOUNT:role/ecsTaskExecutionRole \
  --infrastructure-role-arn arn:aws:iam::$ACCOUNT:role/ecsInfrastructureRoleForExpressServices \
  --cpu 1 --memory 2 \
  --health-check-path /_stcore/health \
  --scaling-target '{"minTaskCount":1,"maxTaskCount":2}' \
  --primary-container "{\"image\":\"$IMAGE\",\"containerPort\":8501,\"environment\":[{\"name\":\"AGENT_ENV\",\"value\":\"prod\"},{\"name\":\"SPEND_CAP_USD_MONTH\",\"value\":\"20\"},{\"name\":\"SPEND_CAP_USD_DAY\",\"value\":\"3\"},{\"name\":\"MAX_TURNS_PER_SESSION\",\"value\":\"6\"}],\"secrets\":[{\"name\":\"ANTHROPIC_API_KEY\",\"valueFrom\":\"$KEY_ARN\"},{\"name\":\"APP_PASSCODE\",\"valueFrom\":\"$PASSCODE_ARN\"}]}" \
  --monitor-resources
```

- `secrets`, not `environment`, for the key and the passcode. They are resolved from Secrets
  Manager at task start and never appear in the service configuration.
- `maxTaskCount` 2 is a denial-of-wallet control, not a capacity decision. Every task can
  spend Claude credit, and the workspace limit is the only hard ceiling (`SECURITY.md`).
- `minTaskCount` 1 keeps it warm. The ALB is billed either way, so dropping to 0 saves the
  Fargate hours and buys a cold start — check the API accepts 0 before relying on it.
- `CLAUDE_MODEL` and `CLAUDE_EFFORT` already default to `claude-sonnet-5` / `medium` in the
  image, so set them here only to override.

Managing it afterwards:

```bash
aws ecs describe-express-gateway-service --service-arn <arn>   # config, status, the URL
aws ecs monitor-express-gateway-service  --service-arn <arn>   # watch a deployment
aws ecs update-express-gateway-service   --service-arn <arn> ...
aws ecs delete-express-gateway-service   --service-arn <arn> --monitor-resources
```

The URL is in the create and describe output at `activeConfigurations[].ingressPaths[].endpoint`.

## Google Cloud Run

```bash
gcloud services enable run.googleapis.com secretmanager.googleapis.com

printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets create anthropic-api-key --data-file=-
printf '%s' "$APP_PASSCODE"      | gcloud secrets create app-passcode      --data-file=-

gcloud run deploy agentic-compliance-team \
  --image "$IMAGE" --region "$GCP_REGION" --port 8501 \
  --cpu 1 --memory 2Gi --cpu-boost \
  --min-instances 0 --max-instances 2 --concurrency 20 --timeout 3600 \
  --session-affinity \
  --allow-unauthenticated \
  --set-env-vars AGENT_ENV=prod,SPEND_CAP_USD_MONTH=20,SPEND_CAP_USD_DAY=3,MAX_TURNS_PER_SESSION=6 \
  --set-secrets ANTHROPIC_API_KEY=anthropic-api-key:latest,APP_PASSCODE=app-passcode:latest
```

Four of those flags are load-bearing for Streamlit specifically:

- `--session-affinity`. Streamlit holds a websocket and keeps session state in the server
  process. Without affinity a reconnect can land on another instance, and the visitor's thread
  and turn counter are gone.
- `--timeout 3600`. The request timeout also bounds the websocket. The default 300 s would
  drop a visitor mid-engagement.
- `--max-instances 2`. Same denial-of-wallet reasoning as `maxTaskCount` above.
- `--cpu-boost`. Shortens the cold start you accepted by setting `--min-instances 0`.

`--allow-unauthenticated` is what makes it a public demo. `APP_PASSCODE` is the gate, and
`gate.py` refuses to serve at all if `AGENT_ENV=prod` and no passcode is set.

## Notes

- The SQLite checkpointer lives on the container's filesystem, so conversation history resets
  on a redeploy or a scale-to-zero. Fine for a demo; mount a volume or move to a hosted
  checkpointer for real use.
- `data/audit/trace.jsonl` is written inside the container. Pull it with `docker cp` locally,
  or ship it to CloudWatch / Cloud Logging by tailing stdout.
- Never bake `credentials.yml` or a key into the image. `.dockerignore` excludes the usual
  suspects; `SECURITY.md` has the scanning step.
