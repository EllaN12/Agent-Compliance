#!/usr/bin/env bash
# Run Python from THIS project's environment, with THIS project's .env.
#
# Plain `python` is whichever .venv the terminal has active, and every project's prompt says
# just (.venv). The eval runner does not read .env itself, so it is loaded here.
#
#   ./scripts/py.sh evals/run_evals.py --all --k 2
#   ./scripts/py.sh -m pytest
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" ]] || { echo "No environment at $ROOT/.venv. Create it: see RUNBOOK.md, phase 3."; exit 1; }
[[ -f "$ROOT/.env" ]] || { echo "No $ROOT/.env. Create it: see RUNBOOK.md, phase 3."; exit 1; }

unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN APP_PASSCODE APP_PUBLIC AGENT_ENV \
      AGENT_POLICY_PATH AGENT_AUDIT_PATH AGENT_AUDIT_SHARD PYTHONPATH PYTHONHOME
export VIRTUAL_ENV="$ROOT/.venv" PATH="$ROOT/.venv/bin:$PATH"

cd "$ROOT"
echo "environment: $ROOT/.venv" >&2
exec "$PY" -m dotenv -f "$ROOT/.env" run -- "$PY" "$@"
