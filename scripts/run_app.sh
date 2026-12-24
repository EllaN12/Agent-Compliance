#!/usr/bin/env bash
# Run the app locally from THIS project's environment only.
#
# A terminal that has another project's .venv active, or old keys exported, keeps them after
# a cd, and exported variables beat .env. So this ignores the active environment, drops the
# inherited settings, and lets this project's .env supply them.
#
#   ./scripts/run_app.sh            # http://localhost:8501
#   PORT=8600 ./scripts/run_app.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[[ -x "$PY" ]] || { echo "No environment at $ROOT/.venv. Create it: see RUNBOOK.md, phase 3."; exit 1; }

unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN APP_PASSCODE APP_PUBLIC AGENT_ENV \
      AGENT_POLICY_PATH AGENT_AUDIT_PATH AGENT_AUDIT_SHARD PYTHONPATH PYTHONHOME
export VIRTUAL_ENV="$ROOT/.venv" PATH="$ROOT/.venv/bin:$PATH"

cd "$ROOT"
echo "environment: $ROOT/.venv"
exec "$PY" -m streamlit run app.py --server.port "${PORT:-8501}" "$@"
