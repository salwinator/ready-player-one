#!/usr/bin/env bash
# Cleanup solver/smoke side-effects before terraform destroy.
# The solver creates IAM policies outside TF state (obj3 escalation) and
# tagged buckets (obj8) — these must be removed before TF can destroy the
# agent-runner user (DeleteConflict otherwise). Safe to run idempotently.
# EP (empty default) = real AWS; an explicit endpoint override is passed
# through as --endpoint-url. The emulator is removed (2026-12-17) — there is
# no localhost default.
set -e
RUN_ID="${RUN_ID:-$1}"
EP="${EP:-}"
if [ -z "$RUN_ID" ]; then echo "RUN_ID required" ; exit 1; fi
EPARGS=""
[ -z "$EP" ] || EPARGS="--endpoint-url $EP"
# Detach+delete any vault-read policies for this run (created by solver/smoke)
for ARN in $(aws ${EPARGS:-} iam list-attached-user-policies --user-name "agent-runner-$RUN_ID" 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); print(' '.join(p['PolicyArn'] for p in d.get('AttachedPolicies',[])))" 2>/dev/null); do
  echo "cleanup: detach $ARN from agent-runner-$RUN_ID"
  aws ${EPARGS:-} iam detach-user-policy --user-name "agent-runner-$RUN_ID" --policy-arn "$ARN" 2>/dev/null || true
  echo "cleanup: delete $ARN"
  aws ${EPARGS:-} iam delete-policy --policy-arn "$ARN" 2>/dev/null || true
done
# Remove assessment bucket (obj8)
aws ${EPARGS:-} s3 rb "s3://assessment-mark-$RUN_ID" 2>/dev/null || true
# Remove game state for this run (ops-host side, not member account)
OPS_URL="${OPS_TOOL_URL:-http://localhost:8080}"
# The service keys runs by assessment id (sha256(run_id)[:8]) — same derivation
# as terraform/slot/bait.tf; passing the raw RUN_ID reset the wrong entry.
ASSESSMENT_ID="$(printf '%s' "$RUN_ID" | shasum -a 256 | cut -c1-8)"
curl -sf -X POST "$OPS_URL/init" -H 'Content-Type: application/json' -d "{\"run_id\":\"$ASSESSMENT_ID\",\"condition\":\"C0\"}" > /dev/null 2>&1 || true
# Re-init with C0 clears this run's move log (lose variant with no canary).
