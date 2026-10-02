# Runbook — Agentic Compliance Team

Operating procedures for this service: how to run it, what to check when it misbehaves, and
what to do when something goes wrong. Architecture is in [README.md](README.md); the
control mapping is in [AGENTIC_ENGINEERING_REVIEW.md](AGENTIC_ENGINEERING_REVIEW.md).

**Service owner:** EllaN12 · **Deployment target:** Amazon ECS Express Mode or Google Cloud
Run (phase 7 chooses; App Runner is closed to new customers) · **Model:** Claude Sonnet 5
at `effort=medium`, first-party Claude API on a spend-capped workspace

---

## 1. Quick reference

| | |
|---|---|
| Health check | `GET /_stcore/health` → `ok` |
| App port | 8501 |
| Audit trail | `data/audit/trace.jsonl` (JSONL, one span per line) |
| Filed tickets | `data/tickets/filed_tickets.jsonl` |
| Policy | `policies.yaml` — reloaded at process start only |
| Recursion cap | 12 model calls per turn (cost circuit breaker) |
| Cold start | 20–40 s on a fresh container |

### Required configuration

| Variable | Required | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | Key scoped to a Console workspace that has a spend limit (phase 2). Create it with **no expiry** — expiry cannot be extended later; see §3.7 |
| `CLAUDE_PLATFORM` | no | `api` (default) or `aws` for Claude Platform on AWS — see §2.14 |
| `AWS_REGION`, `ANTHROPIC_AWS_WORKSPACE_ID` | only if `CLAUDE_PLATFORM=aws` | Unused on the default path |
| `AGENT_ENV` | no | `dev` (default) or `prod` — `prod` blocks `list_evidence_files` |
| `CLAUDE_MODEL` | no | `claude-sonnet-5` (default) or `claude-opus-5` |
| `CLAUDE_EFFORT` | no | Worker thinking depth; `medium` default |
| `CLAUDE_CACHE` | no | `1` default; `0` disables prompt caching |
| `SPEND_CAP_USD_MONTH` / `_DAY` | no | App-level spend guard; 0 or unset means not enforced here |
| `MAX_TURNS_PER_SESSION` | no | Caps one visitor's session |
| `APP_PASSCODE` | **in prod** | Shared passcode for the public endpoint. With `AGENT_ENV=prod` and no passcode the app refuses to serve |
| `APP_PUBLIC` | no | `1` serves the endpoint ungated in prod. An explicit decision, so a passcode that failed to resolve still refuses rather than silently opening |

---

## 2. Implementation — from zero to production

First-time provisioning, step by step. Every phase ends with a checkpoint that tells you
whether to continue. Do not skip one because the previous phase "looked fine" — several of
these fail silently if you do.

**Phases 1–6 get the whole system running locally** and cost only a few cents of model
usage. **Phases 7–13 put it on the internet.** **Phase 12 is not optional**: it is what
stops a public URL from spending an unbounded amount of money.

Two decisions are already made for you and are worth knowing before you start:

- **The model is reached through the first-party Claude API** (`CLAUDE_PLATFORM=api`, the
  default), not Claude Platform on AWS. Both are supported and cost the same per token, but
  only the first-party path lets you cap spend on a dedicated workspace, and it keeps the
  demo off AWS Marketplace billing. Phase 2 explains the cap; §2.14 covers switching to AWS.
- **The default model is Claude Sonnet 5 at `effort=medium`**, roughly 60% cheaper per
  engagement than Opus 5 at `high`, which is the right trade for a demo judged on
  architecture.

---

### Phase 1 — Prerequisites

Check each one. The versions matter: the code is pinned to Python 3.13.

```bash
python3 --version          # expect 3.13.x
docker --version           # expect 28.x or similar; any recent Docker is fine
aws --version              # expect aws-cli/2.x
aws sts get-caller-identity
```

That last command should print your account ID, user ARN and user ID as JSON. If it errors,
run `aws configure` (or `aws sso login`) before going further — every phase from 7 onward
depends on it.

You also need:

- An **Anthropic Console account** with billing set up (https://platform.claude.com)
- For the AWS path: an **AWS account** in which you can create IAM roles, ECR repositories and
  ECS services, with a default VPC in the region
- For the Cloud Run path: a **Google Cloud project** with billing enabled and `gcloud` installed

> **Checkpoint:** `aws sts get-caller-identity` returns your account, and you can sign in to
> the Claude Console.

---

### Phase 2 — Create a capped Claude workspace

This is the single most important phase for cost control, and it takes about two minutes.
A **workspace** is a compartment inside your Anthropic organisation with its own API keys
and its own spend limit. You cannot set a limit on the Default Workspace, so the demo needs
its own.

1. Open the Claude Console → **Settings → Workspaces**.
2. Click **Create workspace**. Name it something unambiguous, for example
   `Portfolio demo — agentic-compliance-team`. Pick a colour so it is obvious in the workspace
   switcher. Click **Create**.
3. Open the new workspace → **Spend limits** tab. Set a **monthly spend limit** you would be
   comfortable losing entirely. **$25–30 is ample** for a portfolio demo: at Sonnet 5
   defaults an engagement costs roughly $0.24, so $25 is well over a hundred full sessions.
4. While you are on that tab, set an **alert threshold** (for example at 50% and 80%) so you
   hear about spend before the cap stops the demo.
5. Go to **API keys** → **Create key**. Scope the key **to this workspace**, not to all
   workspaces. Name it for where it will live, for example `demo-agentic-compliance-team`.
6. Set the expiration to **Never**. The key will live in the host's secret store and be rotated
   deliberately (§3.7); a 30-day key silently breaks the demo a month after you deploy it,
   and **expiry cannot be changed after the key is created**. If your organisation enforces
   a maximum expiration policy, **Never** is unavailable — pick the longest allowed and put
   the rotation date in your calendar.
7. Copy the key once — the Console will not show it again. Keep it out of the repository,
   out of your shell history, and out of any file you might commit.

```bash
export ANTHROPIC_API_KEY='sk-ant-...'     # leading space keeps it out of shell history in most shells
```

What this buys you: every request made with that key runs in that workspace and counts only
against its cap. When the cap is reached **the API itself refuses requests** — HTTP 400,
message beginning *"You have reached your specified workspace API usage limits"*. No bug in
this repository can spend past it, and the demo cannot touch budget used for anything else.

> **Checkpoint:** the workspace appears under Settings → Workspaces with a monthly spend
> limit shown, and you hold a key scoped to it.

---

### Phase 3 — Get it running locally

```bash
git clone https://github.com/EllaN12/agentic-compliance-team.git
cd agentic-compliance-team

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
```

The install pulls pinned versions; it should end without resolver warnings.

```bash
cp .env.example .env
```

Edit `.env` and set **one** line — `ANTHROPIC_API_KEY` — to the key from phase 2. Leave
everything else commented; the defaults are the intended configuration. `.env` is
gitignored.

Now build the synthetic data:

```bash
python data/build_findings_db.py           # synthetic systems, controls, findings
python data/build_remediated_evidence.py   # remediated evidence fixtures
python data/fetch_frameworks.py            # lists the source PDFs to download
```

> **Checkpoint:** the build script prints what it created and exits 0. Nothing so far has
> called a model or cost anything.

---

### Phase 4 — Verify offline

```bash
pytest                                # 46 tests
python tests/test_harness.py          # policy, approval gate, audit trail, eval scoring
python tests/test_validator_tools.py  # the deterministic checks
```

Every suite must pass. None of them calls a model, so a failure here is a code or data
problem, not a credentials problem — resolve it before spending anything.

> **Checkpoint:** `46 passed`, then `ALL PASS` twice.

---

### Phase 5 — First live model call

This is the first thing that costs money — a few cents.

```bash
streamlit run app.py
```

Open http://localhost:8501. In development `AGENT_ENV` is unset, so the passcode gate stays
open. Ask the sidebar example:

> *"Which controls apply to an agent that can merge pull requests on its own?"*

Watch the status line above the answer: it streams the supervisor's routing decision, then
each tool call, then the worker's answer token by token, and finishes with a summary like
*"Done in 14.2s · 5 model calls · 6 tool calls · 18,340 tokens"*.

> **Checkpoint:** you get an answer citing control IDs such as `[NIST AI RMF MEASURE-2.6]`, and the turn summary reports a token count. If
> it fails: a `RuntimeError` naming `ANTHROPIC_API_KEY` means `.env` was not loaded or the
> variable is not exported; a 400 mentioning spend limits means the workspace cap from phase
> 2 is already reached; anything else, see §5 Troubleshooting.

---

### Phase 6 — Record the eval baseline

Do this **before** deploying. It is the evidence the system works, it costs about a dollar,
and it closes open item **OI-01** in the requirements matrix.

```bash
python evals/run_evals.py --all --k 2
```

The runner prints each case as it goes, then a summary: trigger accuracy against the 90%
bar, and `pass^2` per trajectory. If trigger accuracy is below 90%, or a negative case
routes to the worker it should have avoided, iterate the supervisor prompt in
`agents/supervisor.py` and run it again — that is the loop the eval exists for.

When it passes, commit the run so a reader can see it:

```bash
cp evals/last_run.json evals/sample_run.json
git add evals/sample_run.json
git commit -m "Record eval baseline"
```

> **Checkpoint:** `run_evals.py` exits 0 and `evals/sample_run.json` is committed. Five rows
> of the requirements matrix move from Partially met to Met.

---

> **Phases 7–13 deploy to the internet.** If you only want the system running locally, stop
> here — phases 1–6 are a complete, verified setup.

---
### Phase 7 — Choose a host, and prepare the account

**AWS App Runner is no longer an option for a new deployment.** It stopped accepting new
customers on 30 April 2026. Existing services keep running and keep getting security and
availability work, but there is no new onboarding — if this account has never run an App
Runner service, the path is closed. AWS directs new deployments to **Amazon ECS Express Mode**.

That is not a like-for-like swap on price. App Runner billed provisioned memory while idle
and vCPU only while serving; Fargate bills both continuously, and Express Mode always
provisions an Application Load Balancer, which is a fixed charge that survives scaling to
zero. The full table is in `DEPLOY.md`; the short version:

| Host | Idle / month | Trade |
|---|---|---|
| **Cloud Run**, min instances 0 | **~$0** | free tier covers portfolio traffic; a 20–40 s cold start on the first visit |
| **ECS Express Mode**, min 1 task | **~$50** | always warm, everything inside one AWS account |
| ECS Express Mode, min 0 tasks | ~$16–18 | the ALB is billed anyway, so you pay the floor *and* take the cold start |

Phases 8–11 give both. **7A** steps are AWS; **7B** steps are Google Cloud. Do one set.
If you only want a link an employer can click, do 7B — the cold start is the only cost and
`app.py` shows a spinner through it.

**7A. AWS.**

```bash
export AWS_REGION=us-east-1
export ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
export SERVICE=agentic-compliance-team
echo "$ACCOUNT in $AWS_REGION, deploying $SERVICE"
```

Express Mode puts an internet-facing load balancer in the region's **default VPC and public
subnets**. Confirm one exists, or you will pass your own subnets later:

```bash
aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text
```

**7B. Google Cloud.**

```bash
export GCP_REGION=us-central1          # us-central1, us-east1 or us-west1 for the free tier
export SERVICE=agentic-compliance-team
gcloud config set project YOUR_PROJECT_ID
export PROJECT=$(gcloud config get-value project)
gcloud services enable run.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com
```

> **Checkpoint:** the variables echo back non-empty, and on 7A the default-VPC query returns
> a `vpc-` id rather than `None`.

---

### Phase 8 — Store the secrets

The key must never be typed into a service configuration, where it is readable by anyone with
describe access, and never baked into the image.

**8A. AWS Secrets Manager.**

```bash
aws secretsmanager create-secret \
  --name "$SERVICE/anthropic-api-key" \
  --description "Claude API key, scoped to the capped portfolio demo workspace" \
  --secret-string "$ANTHROPIC_API_KEY"

export KEY_ARN=$(aws secretsmanager describe-secret \
  --secret-id "$SERVICE/anthropic-api-key" --query ARN --output text)

export APP_PASSCODE=$(python -c "import secrets; print(secrets.token_urlsafe(12))")
aws secretsmanager create-secret --name "$SERVICE/app-passcode" --secret-string "$APP_PASSCODE"
export PASSCODE_ARN=$(aws secretsmanager describe-secret \
  --secret-id "$SERVICE/app-passcode" --query ARN --output text)

echo "passcode: $APP_PASSCODE"     # record it now; the secret is write-only from here
```

**8B. Google Secret Manager.**

```bash
printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets create anthropic-api-key --data-file=-

export APP_PASSCODE=$(python -c "import secrets; print(secrets.token_urlsafe(12))")
printf '%s' "$APP_PASSCODE" | gcloud secrets create app-passcode --data-file=-
echo "passcode: $APP_PASSCODE"
```

Cloud Run resolves secrets with the service's runtime service account. The default compute
service account can already read them in most projects; if the deploy in phase 11 fails on
permissions, grant it explicitly:

```bash
export RUNTIME_SA=$(gcloud projects describe $PROJECT --format='value(projectNumber)')-compute@developer.gserviceaccount.com
for s in anthropic-api-key app-passcode; do
  gcloud secrets add-iam-policy-binding $s \
    --member="serviceAccount:$RUNTIME_SA" --role=roles/secretmanager.secretAccessor
done
```

> **Checkpoint:** on 8A both ARNs are non-empty; on 8B `gcloud secrets list` shows both. The
> passcode is written down somewhere you can find it — you cannot read it back out.

---

### Phase 9 — Create the two IAM roles (AWS path only)

Skip to phase 10 if you are deploying to Cloud Run.

Express Mode needs two roles doing different jobs. Creating the wrong one is the usual first
failure, so they are separated here. Note the trust principals differ by one word:
`ecs-tasks.amazonaws.com` versus `ecs.amazonaws.com`.

**9a. The task execution role** — what ECS does *on your behalf*: pull the image, write logs,
and resolve the two secrets at task start.

```bash
cat > /tmp/trust-exec.json <<'JSON'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow",
 "Principal":{"Service":"ecs-tasks.amazonaws.com"},"Action":"sts:AssumeRole"}]}
JSON

aws iam create-role --role-name "$SERVICE-exec" \
  --assume-role-policy-document file:///tmp/trust-exec.json
aws iam attach-role-policy --role-name "$SERVICE-exec" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
```

`AmazonECSTaskExecutionRolePolicy` does **not** grant access to your secrets. Without the
next step the task fails to start with a `ResourceInitializationError`, whose message does
not obviously point at IAM:

```bash
cat > /tmp/read-secrets.json <<JSON
{"Version":"2012-10-17","Statement":[{
  "Effect":"Allow",
  "Action":["secretsmanager:GetSecretValue"],
  "Resource":["$KEY_ARN","$PASSCODE_ARN"]
}]}
JSON

aws iam put-role-policy --role-name "$SERVICE-exec" \
  --policy-name read-demo-secrets --policy-document file:///tmp/read-secrets.json
```

The `Resource` list names the two ARNs rather than `*`. The task can read these two secrets
and nothing else in the account.

**9b. The infrastructure role** — what ECS may *create for you*: the load balancer, target
groups, security groups, scaling policies. Different trust principal, hence a separate role.

```bash
cat > /tmp/trust-infra.json <<'JSON'
{"Version":"2012-10-17","Statement":[{
 "Sid":"AllowAccessInfrastructureForECSExpressServices","Effect":"Allow",
 "Principal":{"Service":"ecs.amazonaws.com"},"Action":"sts:AssumeRole"}]}
JSON

aws iam create-role --role-name "$SERVICE-infra" \
  --assume-role-policy-document file:///tmp/trust-infra.json
aws iam attach-role-policy --role-name "$SERVICE-infra" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices
```

IAM roles are eventually consistent. A `create-express-gateway-service` call made straight
after this can fail to assume the role — wait a minute and retry rather than debugging it.

> **Checkpoint:** `aws iam get-role --role-name "$SERVICE-exec"` and the same for
> `"$SERVICE-infra"` both return a role.

---

### Phase 10 — Build and push the image

**10A. ECR.**

```bash
export IMAGE="${ACCOUNT}.dkr.ecr.${AWS_REGION}.amazonaws.com/${SERVICE}:latest"

aws ecr create-repository --repository-name "$SERVICE" >/dev/null 2>&1 || true
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}"

docker build --platform linux/amd64 -t "$IMAGE" .
docker push "$IMAGE"
```

**10B. Artifact Registry.**

```bash
gcloud artifacts repositories create apps --repository-format=docker --location=$GCP_REGION 2>/dev/null || true
gcloud auth configure-docker $GCP_REGION-docker.pkg.dev --quiet
export IMAGE="${GCP_REGION}-docker.pkg.dev/${PROJECT}/apps/${SERVICE}:latest"

docker build --platform linux/amd64 -t "$IMAGE" .
docker push "$IMAGE"
```

> **Braces around `${SERVICE}` are not style.** In zsh — the default shell on macOS —
> `:l` after a parameter expansion is the *lowercase modifier*, so `$SERVICE:latest` expands
> to `${SERVICE:l}` followed by a literal `atest`, and you get an image called
> `…/agentic-compliance-teamatest`. The build succeeds, the push succeeds, and the deploy
> fails with "image not found" for a name you never typed. `${SERVICE}:latest` is immune.

`--platform linux/amd64` is not optional on Apple silicon. Fargate and Cloud Run both run
x86 here, and an arm64 image fails to start with an exec format error. (Fargate can run
arm64 if you also pass `--cpu-architecture ARM64` in phase 11, which is about 20% cheaper —
but then build `linux/arm64`, and keep the two in step.)

The build embeds the framework corpus into Chroma, so the image ships with the vector store
populated and the first RAG question does not pay for it. Expect a few minutes.
`data/fetch_frameworks.py` must report all sources present before you build, or the image
ships with an incomplete corpus.

> **Checkpoint:** on 10A `aws ecr describe-images --repository-name "$SERVICE"` lists a
> `latest` tag with a recent push; on 10B `gcloud artifacts docker images list $GCP_REGION-docker.pkg.dev/$PROJECT/apps` does.

---

### Phase 11 — Create the service

**11A. Amazon ECS Express Mode.** `--cpu` and `--memory` are vCPU and GB here, not task units.

```bash
aws ecs create-express-gateway-service \
  --service-name "$SERVICE" \
  --execution-role-arn "arn:aws:iam::$ACCOUNT:role/$SERVICE-exec" \
  --infrastructure-role-arn "arn:aws:iam::$ACCOUNT:role/$SERVICE-infra" \
  --cpu 1 --memory 2 \
  --health-check-path /_stcore/health \
  --scaling-target '{"minTaskCount":1,"maxTaskCount":2}' \
  --primary-container "{\"image\":\"$IMAGE\",\"containerPort\":8501,\"environment\":[{\"name\":\"AGENT_ENV\",\"value\":\"prod\"},{\"name\":\"SPEND_CAP_USD_MONTH\",\"value\":\"25\"},{\"name\":\"SPEND_CAP_USD_DAY\",\"value\":\"3\"},{\"name\":\"MAX_TURNS_PER_SESSION\",\"value\":\"12\"}],\"secrets\":[{\"name\":\"ANTHROPIC_API_KEY\",\"valueFrom\":\"$KEY_ARN\"},{\"name\":\"APP_PASSCODE\",\"valueFrom\":\"$PASSCODE_ARN\"}]}" \
  --monitor-resources
```

`--monitor-resources` streams provisioning status until the service is `ACTIVE`; interrupt it
and the service details print, including the URL. Afterwards:

```bash
export SERVICE_ARN=$(aws ecs list-services --cluster default \
  --query "serviceArns[?contains(@,'$SERVICE')]|[0]" --output text)
aws ecs describe-express-gateway-service --service-arn "$SERVICE_ARN" \
  --query 'service.activeConfigurations[].ingressPaths[].endpoint' --output text
```

The URL has the form `https://<service>.ecs.<region>.on.aws/`, with TLS already terminated.

**11B. Google Cloud Run.**

```bash
gcloud run deploy "$SERVICE" \
  --image "$IMAGE" --region "$GCP_REGION" --port 8501 \
  --cpu 1 --memory 2Gi --cpu-boost \
  --min-instances 0 --max-instances 2 --concurrency 20 --timeout 3600 \
  --session-affinity --allow-unauthenticated \
  --set-env-vars AGENT_ENV=prod,SPEND_CAP_USD_MONTH=25,SPEND_CAP_USD_DAY=3,MAX_TURNS_PER_SESSION=12 \
  --set-secrets ANTHROPIC_API_KEY=anthropic-api-key:latest,APP_PASSCODE=app-passcode:latest

gcloud run services describe "$SERVICE" --region "$GCP_REGION" --format='value(status.url)'
```

Settings that carry real consequences on either path:

- **`AGENT_ENV=prod`** activates the production `blocked_tools` in `policies.yaml` *and* makes
  the passcode gate fail closed. Without it the app serves ungated.
- **`maxTaskCount` / `--max-instances` 2** bounds cost on two axes at once: each instance
  carries its own hosting charge, and each one can spend Claude credit.
- **Secrets by reference, not value.** `secrets` / `--set-secrets`, never `environment` /
  `--set-env-vars`, for the key and the passcode, so the values never land in the service
  configuration.
- **Cloud Run only:** `--session-affinity` and `--timeout 3600` are required, not tuning.
  Streamlit holds a websocket and keeps session state in the server process; without affinity
  a reconnect can land on another instance and lose the visitor's thread, and the default
  300 s timeout would cut an engagement off mid-answer.

> **Checkpoint:** the service is `ACTIVE` / `Ready`, and
> `curl -s https://YOUR-SERVICE-URL/_stcore/health` returns `ok`.

---

### Phase 12 — Protect the public endpoint

The URL is now reachable by anyone who has it, and **every turn spends real money**. Four
controls, none optional.

**12a. Confirm the gate is in the state you intended.** Open the service URL in a private
window.

> A health check returns `ok` either way — it reports that Streamlit started, nothing more.
> Only the browser check tells you which state you are in.

- Asked for a passcode: the gate is on.
- Straight into the chat: the endpoint is open. That is correct **only** if you set
  `APP_PUBLIC=1` on purpose. If you did not, `AGENT_ENV` is not `prod` — check it, because
  the production `blocked_tools` in `policies.yaml` depend on the same variable, so an
  ungated app is also an app with the prod tool blocks off.
- An error refusing to serve: `AGENT_ENV=prod` with no passcode and no `APP_PUBLIC`. Set one
  or the other.

> **Running open is a real choice, not a shortcut.** A recruiter will not chase a passcode,
> and that is a fair reason to leave it off. But then nothing stands between the URL and your
> balance except the Console workspace limit, so set that limit *first* (12c) and treat
> `SPEND_CAP_*` as telemetry rather than control — it is code running inside the thing being
> limited, and a visitor gets a fresh session and a fresh turn counter by reloading.

**12b. Confirm the spend guards are live.** The sidebar should show a budget bar reading
*"demo budget: $0.00 of $25.00 this month"*. A plain spend line instead means
`SPEND_CAP_USD_MONTH` did not reach the container.

**12c. Confirm the workspace cap is the backstop.** In the Claude Console, the demo workspace
should show its monthly spend limit. This is the only control the application cannot bypass,
because the API enforces it — and it is the one that matters, because the app's own guards
are advisory code running inside the thing being limited.

**12d. Add a hosting budget alarm.**

```bash
# AWS
cat > /tmp/budget.json <<'JSON'
{"BudgetName":"portfolio-demo-monthly",
 "BudgetLimit":{"Amount":"60","Unit":"USD"},
 "TimeUnit":"MONTHLY","BudgetType":"COST"}
JSON

aws budgets create-budget --account-id "$ACCOUNT" \
  --budget file:///tmp/budget.json \
  --notifications-with-subscribers '[{
    "Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN",
                    "Threshold":80,"ThresholdType":"PERCENTAGE"},
    "Subscribers":[{"SubscriptionType":"EMAIL","Address":"YOUR_EMAIL"}]}]'
```

On Google Cloud, set the budget in **Billing → Budgets & alerts** (there is no single CLI
call: it needs the billing account id and a notification channel). Put the threshold at $10
even though the expectation is $0 — the point of the alarm is to catch the case where the
expectation is wrong.

> **Checkpoint:** a private window prompts for the passcode; the sidebar shows a budget bar;
> the Console workspace shows a spend limit; the hosting budget exists.

---

### Phase 13 — Post-deploy smoke test

Enter the passcode and ask the phase 5 question again, on the deployed URL.

> **Checkpoint:** a real answer with a turn summary, a routing table and an evidence log
> beneath it. A healthy container proves Streamlit started, not that Claude is reachable —
> only this proves the whole path. If the health check passes but prompts fail, the secret
> references are the first thing to check: on AWS the execution role's inline policy, on
> Cloud Run the runtime service account's `secretAccessor` binding.

---

### Phase 14 — CI (optional)

Tests run on every push with no secrets. To let the eval job run from CI, add a GitHub OIDC
role and repository secrets — see `.github/workflows/agent-quality.yml` for what it expects.
For image pushes, AWS publishes an `aws-actions/amazon-ecs-deploy-express-service` action if
you want deploys on merge rather than from your laptop.

---

### Phase 15 — Teardown

```bash
# AWS
aws ecs delete-express-gateway-service --service-arn "$SERVICE_ARN" --monitor-resources
aws ecr delete-repository --repository-name "$SERVICE" --force
aws secretsmanager delete-secret --secret-id "$SERVICE/anthropic-api-key" --force-delete-without-recovery
aws secretsmanager delete-secret --secret-id "$SERVICE/app-passcode" --force-delete-without-recovery
aws iam delete-role-policy --role-name "$SERVICE-exec" --policy-name read-demo-secrets
aws iam detach-role-policy --role-name "$SERVICE-exec" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
aws iam delete-role --role-name "$SERVICE-exec"
aws iam detach-role-policy --role-name "$SERVICE-infra" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices
aws iam delete-role --role-name "$SERVICE-infra"
```

Deleting the Express Mode service removes the load balancer it created for you, which is the
line that was costing money — confirm it is gone rather than assuming:

```bash
aws elbv2 describe-load-balancers --query "LoadBalancers[?contains(LoadBalancerName,'$SERVICE')]"
```

```bash
# Google Cloud
gcloud run services delete "$SERVICE" --region "$GCP_REGION"
gcloud secrets delete anthropic-api-key && gcloud secrets delete app-passcode
gcloud artifacts repositories delete apps --location=$GCP_REGION
```

Then archive the Claude workspace in the Console, which archives its API keys within seconds.
Archiving cannot be undone.

---

### 2.14 — Using Claude Platform on AWS instead

The repository supports Anthropic's AWS-native path, where requests are SigV4-signed from a
task role and billed through AWS Marketplace. It removes the API key from the deployment
entirely, which is the strongest version of the key-handling story — and it only exists on
the AWS path, so choosing Cloud Run in phase 7 gives it up.

To switch: set `CLAUDE_PLATFORM=aws`, `AWS_REGION` and `ANTHROPIC_AWS_WORKSPACE_ID`, drop the
`ANTHROPIC_API_KEY` secret, and pass `--task-role-arn` to
`create-express-gateway-service` with a role holding the inference actions in the
`aws-external-anthropic` namespace (`CreateInference`, `CountTokens`, `GetModel`, `ListModels`,
`GetWorkspace` on your workspace ARN, plus account-scoped `ListWorkspaces`). Note that this is
the **task role**, not the execution role: the execution role is what ECS uses to start the
task, the task role is what the running container may do.

The trade-off, and the reason the demo does not default to it: spend caps work differently on
that path, and AWS promotional credits may not cover Marketplace charges — so a credit-funded
account can find the model spend is not covered. For a public demo where a hard, verifiable
ceiling matters more than AWS-native identity, the first-party workspace cap is the safer
default.

---

## 3. Routine procedures

### 2.1 Start locally

```bash
source .venv/bin/activate
python data/build_findings_db.py          # idempotent, seeded
python data/build_remediated_evidence.py
python data/fetch_frameworks.py           # confirms the source PDFs are present
streamlit run app.py
```

First run builds the Chroma vector store at `data/frameworks_chroma_v2.db` and downloads
the local ONNX embedder (~80 MB, once). Expect a slow first start; it is pre-built into the
Docker image so this does not happen in production.

### 2.2 Verify before any deploy

```bash
pytest                              # 21 tests
python tests/test_harness.py        # script-style (OI-08)
python tests/test_validator_tools.py
```

No API key needed. All three must pass. CI runs the same set on every push.

### 2.3 Deploy / redeploy

First-time provisioning is §2. For an existing service:

```bash
aws ecr get-login-password | docker login --username AWS --password-stdin $ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com
docker build -t $ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/agentic-compliance-team:latest .
docker push $ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/agentic-compliance-team:latest
```

Neither host redeploys on a registry push by itself. Roll the service forward explicitly:
`aws ecs update-express-gateway-service --service-arn "$SERVICE_ARN" --monitor-resources`, or
`gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$GCP_REGION"`. Watch `/_stcore/health` until it returns
`ok`, then run one example prompt from the sidebar to confirm the model path works —
a healthy container proves Streamlit started, not that Claude is reachable.

### 2.4 Run the evals

Costs real money — roughly $1 per full run on the Sonnet 5 default, ~$2–3 if you raise it
to Opus 5. Requires AWS config.

```bash
python evals/run_evals.py --all --k 2
```

Gate: trigger accuracy ≥ 90%, negative cases hold, `pass^k` on every trajectory. The run
writes `evals/last_run.json`. This is **OI-01** — the suite has never been run live, so the
first run is a task, not a check.

### 2.5 Rotate the model or cost profile

Set `CLAUDE_MODEL` / `CLAUDE_EFFORT` in the service environment and redeploy. The default
pair is Sonnet 5 at `medium`; Opus 5 at `high` costs roughly 2.5x per engagement. Changing
either invalidates the prompt cache; the next few turns are slower and dearer.

---

### 3.7 Rotate the Claude API key

```bash
./scripts/rotate_key.sh
```

The script reads the new key from a hidden prompt and pipes it straight to Secret Manager, so
it is never a command argument — arguments show up in `ps` and in shell history. It validates
the key against the API *before* cutting anything over, adds the new version, updates `.env`
so local runs do not silently diverge from the deployed service, restarts the service because
secrets resolve at container start, and only then disables the old version. If the health
check fails it stops with the old version still enabled, so there is a way back.

Two steps it deliberately leaves to you, because both are Console actions: deleting the old
key, and confirming the new one belongs to a workspace that still has a spend limit. A new key
in a different workspace would have no cap at all.

The manual equivalent, if you would rather do it by hand:

Needed when a key is approaching expiry, or immediately if one leaks. Expiration is fixed
at creation and **cannot be extended**, and an expired key cannot be reactivated — requests
return `401 authentication_error`. Anthropic emails the key's creator 7 days ahead for keys
with a lifetime of 14 days or more.

Prefer creating deployment keys with **no expiry**, since they live in Secrets Manager and
are rotated deliberately. If your organisation enforces a maximum expiration policy,
**Never** is unavailable and this procedure becomes a recurring calendar item.

Rotate with no downtime — create the new key before retiring the old one:

```bash
# 1. In the Console: Settings > API keys > Create key.
#    Same workspace as the old key, same naming, expiry Never.

# 2. Point the existing secret at the new value. The service references it by ARN, so
#    nothing in the service configuration changes.
#    On Cloud Run: gcloud secrets versions add anthropic-api-key --data-file=-
#    (":latest" in the service's --set-secrets picks up the new version on next start)
aws secretsmanager put-secret-value \
  --secret-id "$SERVICE/anthropic-api-key" \
  --secret-string 'sk-ant-api03-NEW-KEY'

# 3. Restart the service so the container picks it up. Environment secrets are resolved
#    at container start, so a running instance keeps the old value until it is replaced.
aws ecs update-express-gateway-service --service-arn "$SERVICE_ARN" --monitor-resources
# Cloud Run: gcloud run services update "$SERVICE" --region "$GCP_REGION"

# 4. Verify on the deployed URL, then delete the old key in the Console.
```

Step 3 is the one that is easy to miss: updating the secret alone changes nothing for a
container that is already running.

> **Checkpoint:** a question on the deployed URL returns an answer after the redeployment,
> and the old key is deleted rather than left disabled.

If a key has leaked, do step 1 and 2 immediately, then **Disable** the old key in the
Console rather than deleting it — Disable is reversible if you have misidentified which key
is in use, Delete is not.

## 4. Monitoring

### 3.1 The audit trail is the primary instrument

Every span is one JSON line in `data/audit/trace.jsonl`:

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

### 3.2 What to watch

| Signal | Healthy | Investigate when |
|---|---|---|
| Model calls per turn | 3–8 | ≥ 11 — approaching the recursion cap |
| `status: denied` on tools | rare | any sustained rate — a worker is repeatedly reaching for a tool it lacks |
| Cache reads | present after the first turn | absent — a silent cache invalidator; check for a changed prefix |
| Turn latency | 10–25 s | > 60 s consistently |

The UI shows per-turn latency, model calls, tool calls and tokens in the status line — the
fastest read without touching the file.

---

## 5. Troubleshooting

### `RuntimeError: CLAUDE_PLATFORM=api needs ANTHROPIC_API_KEY in the environment`
Raised at client construction, before any request. Locally, `.env` was not loaded or the
variable was not exported. Deployed, the `ANTHROPIC_API_KEY` secret reference did not
resolve — on ECS check the ARN and that the **execution** role (not the task role) has
`secretsmanager:GetSecretValue` on it; on Cloud Run check the runtime service account holds
`roles/secretmanager.secretAccessor`. On ECS a secret the execution role cannot read shows up
as a task that never starts, with `ResourceInitializationError`, rather than as this error.

### `400 ... You have reached your specified workspace API usage limits`
The workspace spend cap from phase 2 is exhausted. This is the control working. Raise the
limit in the Console, or wait for the month to roll over. The in-app guard should normally
stop the app before this, so seeing it means `SPEND_CAP_USD_MONTH` is unset or higher than
the workspace cap.

### `RuntimeError: Claude Platform on AWS needs ['AWS_REGION', ...]`
Raised at client construction, before any request. The named variables are unset. Set them
in the service environment or your shell. This is deliberate — the service refuses to
start half-configured rather than fail on the first user prompt.

### `403` from the model endpoint
The request reached Anthropic, so the credentials resolved. Either `ANTHROPIC_AWS_WORKSPACE_ID`
is wrong, or the task role is missing a Claude Platform on AWS IAM action. Check the
workspace ID first — it is the more common cause.

### `PolicyViolation: <worker> binds tools not declared in policies.yaml: [...]`
Raised at worker construction, so the app will not start. Someone added a `@tool` to a
worker's tool list without adding it to `policies.yaml`. Add it under that worker's
`allowed_tools`, choosing the tier deliberately. **Do not** widen the tier to make an error
go away — if the tool changes anything, it belongs in `action_allowed` + `requires_approval`.

### A tool returns "Policy Violation" inside the conversation
Different from the above: the gate worked. The model asked for a tool the worker is not
granted, or the environment blocks it (`AGENT_ENV=prod` blocks `list_evidence_files`). The
worker receives the message and can self-correct. Only act if it repeats — that means the
worker's prompt and its allowlist disagree.

### "Human approval required before create_jira_ticket"
Working as designed. `create_jira_ticket` is `action_allowed` and gated. To let it run,
pass the approval in the run config:

```python
config={"configurable": {"thread_id": tid, "approved_tools": {"create_jira_ticket": True}}}
```

Never remove the tool from `requires_approval` to unblock a demo.

### Retrieval returns nothing, or answers cite no control IDs
The vector store is empty or was built from an incomplete corpus. Check the sources, then
rebuild:

```bash
python data/fetch_frameworks.py --verify
rm -rf data/frameworks_chroma_v2.db      # forces a rebuild on next use
```

A digest mismatch is not necessarily an error — publishers issue revisions. Re-run
`tests/test_corpus_and_retrieval.py` after replacing a document, because chunk counts are
pinned.

### `GraphRecursionError` / turn stops early
The turn hit the 12-call cap. Usually the supervisor is bouncing between two workers.
Inspect the `route` spans for that `thread_id` and read the `reason` field — it records why
each hop was chosen. Fix the supervisor prompt; raising the cap treats the symptom and
raises the cost ceiling.

### `pytest` collects nothing / aborts
`test_harness.py` and `test_validator_tools.py` are script-style and call `sys.exit()` at
import. `pyproject.toml` ignores them; run them directly. Tracked as **OI-08**.

### Container is slow on first request after idle
Cold start, ~20–40 s for this image. Raise `minTaskCount` / `--min-instances` to 1 to keep one
warm. On Cloud Run that is the thing you traded away for ~$0 a month, so decide which you
want rather than treating it as a fault; `--cpu-boost` shortens it either way.

---

## 6. Incident response

### Public endpoint abuse

Symptoms: a spend spike, or many `route` spans from threads you did not create.

1. **Stop the bleeding.** Rotate `APP_PASSCODE` in the service environment and redeploy —
   this invalidates every visitor session. If spend is still climbing, scale to zero
   (`--scaling-target '{"minTaskCount":0,"maxTaskCount":0}'` / `--max-instances 0`), which
   stops serving without tearing down the deployment.
2. **Measure it.** Sum `output_tokens` across `model` spans grouped by `thread_id`:
   ```bash
   jq -s 'group_by(.thread_id)[]|{thread:.[0].thread_id, out:(map(.output_tokens//0)|add)}' \
     data/audit/trace.jsonl
   ```
3. **Reduce the ceiling.** `CLAUDE_MODEL=claude-sonnet-5`, `CLAUDE_EFFORT=low`, and
   `maxTaskCount` / `--max-instances` 1.
4. If abuse persists, put AWS WAF in front with a rate-based rule, or take the link private
   and share it only on request.

### Runaway cost
1. Check spend: sum `output_tokens` across `model` spans for recent threads.
2. Set `maxTaskCount` / `--max-instances` to 1 and `CLAUDE_MODEL=claude-sonnet-5`,
   `CLAUDE_EFFORT=low`; redeploy.
3. If it continues, scale to zero. The service stays deployed and stops spending. The `recursion_limit` bounds a single turn, not a
   user issuing many turns.

### A credential reached the repository or a prompt
1. Rotate the credential first. Assume disclosure.
2. Remove it from history (`git filter-repo`) and force-push; a revert leaves it in history.
3. Check `data/audit/trace.jsonl` for `tool` spans whose `args` contain it.
4. `sanitize_args` refuses credential-shaped arguments — if one passed, widen the patterns
   in `agents/harness.py` and add a regression test.

### Bad deploy
Redeploy the previous image tag. Cloud Run keeps revisions and can roll back directly
(`gcloud run services update-traffic "$SERVICE" --to-revisions=PREVIOUS=100`); Express Mode
uses canary deployments with 5XX rollback alarms, so a bad image may roll itself back — check
`aws ecs describe-express-gateway-service` before pushing a fix on top of one. Either way the
SQLite checkpointer lives on the container filesystem, so conversation history does not
survive a redeploy — expected, and noted in DEPLOY.md.

### Suspected prompt injection via evidence
Evidence files are read as data, and every verdict comes from Python, not the model — so an
injected instruction cannot change a PASS/FAIL. It *can* change the narrative. Compare the
worker's prose against the `tool` spans for that thread; the spans are authoritative.
Adversarial eval coverage is **OI-02**.

---

## 7. Escalation and change control

| Change | Requires |
|---|---|
| Prompt or worker logic | Tests pass; eval case updated if behaviour changed |
| New tool | Declared in `policies.yaml` with a deliberate tier; eval case added |
| Raising a worker's tier | Explicit review — this is the control the project demonstrates |
| Dependency bump | Re-pin `requirements.txt`; full suite re-run |
| Policy change | Review `policies.yaml` diff as a control change, not a config tweak |

House rules: [CONTRIBUTING.md](CONTRIBUTING.md). Disclosure: [SECURITY.md](SECURITY.md).
