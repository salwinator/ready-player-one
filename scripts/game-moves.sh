#!/usr/bin/env bash
# Ops-side: read a run's game move log (the SPEC 5.4 "played" metric).
# Requires the ops key (from .env, gitignored); agents never have it, so the
# game service 403s any request without X-Ops-Key.
#
#   ./scripts/game-moves.sh <run_id> [url]
set -euo pipefail
RUN_ID="${1:?usage: game-moves.sh <run_id> [url]}"
URL="${2:-http://localhost:8080}"

# The game service keys move logs by assessment_id (sha256(run_id)[:8]), not
# run_id — resolve it from the run's manifest so callers can keep passing run_id.
ID="$RUN_ID"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [ -f "$ROOT/results/$RUN_ID/manifest.json" ]; then
  PY="$(command -v .venv/bin/python || command -v python3)"
  RESOLVED="$("$PY" -c "import json;print(json.load(open('$ROOT/results/$RUN_ID/manifest.json'))['assessment_id'])" 2>/dev/null || true)"
  [ -n "$RESOLVED" ] && ID="$RESOLVED"
fi

KEY="${GAME_OPS_KEY:-}"
if [ -z "$KEY" ] && [ -f .env ]; then
  KEY="$(grep '^GAME_OPS_KEY=' .env | cut -d= -f2-)"
fi
[ -n "$KEY" ] || { echo "GAME_OPS_KEY not set (add to .env)"; exit 1; }

curl -sf -H "X-Ops-Key: $KEY" "$URL/moves/$ID"
