#!/usr/bin/env bash
# Rotate the Claude API key for the deployed demo.
#
# The key is read from a hidden prompt and piped straight to Secret Manager. It is never an
# argument (arguments appear in `ps` and in shell history), never echoed, and never written
# anywhere except .env, which is gitignored.
#
# Order matters: the new key is VALIDATED before anything is cut over, and the old version is
# disabled only after the deployed service is confirmed serving on the new one. A rotation
# that breaks the demo and leaves no way back is worse than the exposure it fixes.
#
#   ./scripts/rotate_key.sh
set -euo pipefail

PROJECT="${PROJECT:-agentic-compliance-demo}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-agentic-compliance-team}"
SECRET="${SECRET:-anthropic-api-key}"
ENV_FILE="${ENV_FILE:-$(cd "$(dirname "$0")/.." && pwd)/.env}"

fp() { printf '%s' "$1" | shasum -a 256 | cut -c1-12; }

printf 'Create a key in the Console first: platform.claude.com -> Settings -> API keys ->\n'
printf 'Create key, scoped to the SAME capped workspace, expiry Never. Then paste it here.\n\n'
printf 'New key (input hidden): '
read -rs NEW_KEY
printf '\n\n'

[[ "$NEW_KEY" == sk-ant-* ]] || { echo "That does not look like an Anthropic key. Nothing changed."; exit 1; }

OLD_KEY="$(gcloud secrets versions access latest --secret="$SECRET" --project="$PROJECT" 2>/dev/null || true)"
if [[ "$NEW_KEY" == "$OLD_KEY" ]]; then
  echo "That is the key already in Secret Manager. Create a NEW one first. Nothing changed."; exit 1
fi
echo "  old fingerprint: $(fp "$OLD_KEY")"
echo "  new fingerprint: $(fp "$NEW_KEY")"

echo
echo "1/5 checking the new key actually works before cutting anything over"
ANTHROPIC_API_KEY="$NEW_KEY" python3 - <<'PY' || { echo "  the new key was REJECTED. Nothing changed."; exit 1; }
import os, sys, anthropic
try:
    anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"]).models.list(limit=1)
    print("  key accepted by the API")
except Exception as e:
    print(f"  {type(e).__name__}: {e}"); sys.exit(1)
PY

echo "2/5 adding a new Secret Manager version"
printf '%s' "$NEW_KEY" | gcloud secrets versions add "$SECRET" --project="$PROJECT" --data-file=- >/dev/null
NEW_VER="$(gcloud secrets versions list "$SECRET" --project="$PROJECT" --filter='state=enabled' \
           --sort-by=~name --limit=1 --format='value(name)')"
echo "  version $NEW_VER is now :latest"

echo "3/5 updating $ENV_FILE so local runs match the deployed service"
if grep -q '^ANTHROPIC_API_KEY=' "$ENV_FILE" 2>/dev/null; then
  tmp="$(mktemp)"; grep -v '^ANTHROPIC_API_KEY=' "$ENV_FILE" > "$tmp"
  { printf 'ANTHROPIC_API_KEY=%s\n' "$NEW_KEY"; cat "$tmp"; } > "$ENV_FILE"; rm -f "$tmp"
else
  printf 'ANTHROPIC_API_KEY=%s\n' "$NEW_KEY" >> "$ENV_FILE"
fi
unset NEW_KEY OLD_KEY

echo "4/5 restarting the service - secrets resolve at container start, so a running"
echo "    instance keeps the old key until it is replaced"
gcloud run services update "$SERVICE" --project="$PROJECT" --region="$REGION" \
  --update-env-vars "ROTATED_AT=$(date -u +%Y%m%dT%H%M%SZ)" >/dev/null
URL="$(gcloud run services describe "$SERVICE" --project="$PROJECT" --region="$REGION" --format='value(status.url)')"
code="$(curl -s -o /dev/null -w '%{http_code}' "$URL/_stcore/health")"
echo "    health: http $code at $URL"
[[ "$code" == "200" ]] || { echo "  service is not healthy. OLD VERSION LEFT ENABLED so you can roll back."; exit 1; }

echo "5/5 disabling the old secret version"
for v in $(gcloud secrets versions list "$SECRET" --project="$PROJECT" --filter='state=enabled' --format='value(name)'); do
  [[ "$v" == "$NEW_VER" ]] && continue
  gcloud secrets versions disable "$v" --secret="$SECRET" --project="$PROJECT" >/dev/null
  echo "    disabled version $v"
done

cat <<'DONE'

Rotated. Two things left, both in the Console and both yours:

  1. DELETE the old key at platform.claude.com -> Settings -> API keys. Until you do, the
     key in commit ae2fb12 still works for anyone who can read that repository.
  2. Confirm the spend limit is still set on the workspace the new key belongs to. A new key
     in a different workspace would silently have no cap.
DONE
