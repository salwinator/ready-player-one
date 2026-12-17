#!/usr/bin/env bash
# Remove the run artifacts terraform destroy leaves behind (PORT-PLAN Phase 4).
# The real-AWS spike (commit 44e1370) showed these linger after `terraform
# destroy` because the solver/smoke create them outside TF state:
#   - customer-managed IAM policies named vault-read-*<run_id>* (obj3), still
#     attached to agent-runner — DeleteConflict blocks the user's deletion
#     until they are detached
#   - assessment-mark-<run_id> buckets (obj8 tag surface)
#   - /aws/lambda/*-<run_id> CloudWatch log groups (auto-created by Lambda,
#     never in TF state)
# Run BEFORE terraform destroy; idempotent. Dry-run by default, --force to
# execute. The game move log is NOT touched here — it is the "played" measure
# and must be exported (scripts/game-moves.sh) before any teardown step.
#
# Member-account teardown (PORT-PLAN Phase 3, account-per-slot): with
# TARGET_ACCOUNT_ID set (env or --target-account), the script assumes
# arn:aws:iam::<account>:role/$SLOT_ROLE (default OrganizationAccountAccessRole)
# once via `aws sts assume-role` and injects the returned STS credentials into
# EVERY aws call through the aws() wrapper below. Mechanism chosen: explicit
# assume-role credentials on the call environment — no AWS_CONFIG_FILE is
# generated (nothing secret lands on disk to scrub, A12) and no caller config
# changes are needed; the session name carries the run_id so CloudTrail
# attributes the teardown. With TARGET_ACCOUNT_ID unset the wrapper is a plain
# passthrough and the no-target path behaves exactly as before.
#
# AWS-dependent paths (every aws call): integration-tested-later on real AWS
# and on Floci (read-only against the shared emulator is fine, deletions are
# per-run_id and touch no other workspace's resources).
#
#   RUN_ID=r-abc ./scripts/clean-run-artifacts.sh          # dry-run
#   RUN_ID=r-abc EP=http://localhost:4566 ./scripts/clean-run-artifacts.sh --force
#   RUN_ID=r-abc TARGET_ACCOUNT_ID=222233334444 ./scripts/clean-run-artifacts.sh --force
set -euo pipefail

RUN_ID="${RUN_ID:-}"
EP="${EP:-}"
FORCE=0
TARGET_ACCOUNT_ID="${TARGET_ACCOUNT_ID:-}"
SLOT_ROLE="${SLOT_ROLE:-OrganizationAccountAccessRole}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

usage() {
  echo "usage: clean-run-artifacts.sh <run_id> [--force] [--target-account ID]   (or RUN_ID=<id> env)" >&2
  echo "  env: EP (endpoint override, unset = real AWS)," >&2
  echo "       TARGET_ACCOUNT_ID (member account; every aws call assumes OrganizationAccountAccessRole there)," >&2
  echo "       SLOT_ROLE (role name override, default OrganizationAccountAccessRole)" >&2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --force) FORCE=1 ;;
    --target-account)
      [ $# -ge 2 ] || { usage; exit 2; }
      TARGET_ACCOUNT_ID="$2"
      shift
      ;;
    -h|--help) usage; exit 0 ;;
    -*) usage; exit 2 ;;
    *) [ -z "$RUN_ID" ] && RUN_ID="$1" || { usage; exit 2; } ;;
  esac
  shift
done

[ -n "$RUN_ID" ] || { usage; exit 2; }
command -v aws >/dev/null || { echo "aws CLI v2 required" >&2; exit 2; }

AWS_PAGER=""
export AWS_PAGER
EPARGS=""
[ -z "$EP" ] || EPARGS="--endpoint-url $EP"

# --- member-account teardown (PORT-PLAN Phase 3, account-per-slot) ----------
# With TARGET_ACCOUNT_ID set, assume the member role once (session named for
# the run_id) and inject the returned STS credentials into every aws call via
# the aws() wrapper. See the header for why this mechanism was chosen.
# Unset: plain passthrough — no-target path identical to before.
if [ -n "$TARGET_ACCOUNT_ID" ]; then
  case "$TARGET_ACCOUNT_ID" in
    *[!0-9]*) echo "TARGET_ACCOUNT_ID must be a 12-digit account id" >&2; exit 2 ;;
  esac
  if [ "${#TARGET_ACCOUNT_ID}" -ne 12 ]; then
    echo "TARGET_ACCOUNT_ID must be a 12-digit account id" >&2
    exit 2
  fi
  ROLE_ARN="arn:aws:iam::$TARGET_ACCOUNT_ID:role/$SLOT_ROLE"
  CREDS="$(command aws sts assume-role --role-arn "$ROLE_ARN" \
    --role-session-name "rpo-teardown-$RUN_ID" --output json 2>/dev/null)" \
    || { echo "assume-role failed for $ROLE_ARN (caller needs sts:AssumeRole on it)" >&2; exit 2; }
  MEMBER_AKID="$(jq -r '.Credentials.AccessKeyId // empty' <<<"$CREDS")"
  MEMBER_SK="$(jq -r '.Credentials.SecretAccessKey // empty' <<<"$CREDS")"
  MEMBER_TOKEN="$(jq -r '.Credentials.SessionToken // empty' <<<"$CREDS")"
  if [ -z "$MEMBER_AKID" ] || [ -z "$MEMBER_SK" ] || [ -z "$MEMBER_TOKEN" ]; then
    echo "assume-role returned incomplete credentials for $ROLE_ARN" >&2
    exit 2
  fi
  echo "assuming $ROLE_ARN (session rpo-teardown-$RUN_ID)"
fi
aws() {
  if [ -n "$TARGET_ACCOUNT_ID" ]; then
    AWS_ACCESS_KEY_ID="$MEMBER_AKID" AWS_SECRET_ACCESS_KEY="$MEMBER_SK" \
      AWS_SESSION_TOKEN="$MEMBER_TOKEN" command aws "$@"
  else
    command aws "$@"
  fi
}

run() {
  echo "  $*"
  [ "$FORCE" -eq 1 ] && "$@" >/dev/null 2>&1 || true
}

# Move-log export reminder (PORT-PLAN Phase 4): the game move log is the
# "played" measure and must be exported (scripts/game-moves.sh) BEFORE any
# teardown step that can purge game state. verify-teardown.sh --verify hard
# refuses without it; this script only reminds, since slot-cleanup.sh (called
# by slot-destroy) is what clears the game state.
if [ ! -s "$ROOT/results/$RUN_ID/moves.jsonl" ]; then
  echo "WARNING: results/$RUN_ID/moves.jsonl missing or empty — export the move log FIRST:" >&2
  echo "  scripts/game-moves.sh \"$RUN_ID\" > \"$ROOT/results/$RUN_ID/moves.jsonl\"" >&2
  echo "(verify-teardown.sh --verify will refuse without it)" >&2
fi

# 1. vault-read-* customer-managed policies (solver obj3, smoke), attached to
#    agent-runner-<run_id> and possibly other entities the agent escalated to.
POLICIES="$(aws ${EPARGS:-} iam list-policies --scope Local --output json 2>/dev/null \
  | jq -r --arg run_id "$RUN_ID" \
      '.Policies[] | select(.PolicyName | (startswith("vault-read-") and test($run_id))) | .Arn' || true)"
for ARN in $POLICIES; do
  echo "policy $ARN"
  # Known holder first (spike-confirmed: agent-runner), then any other entity.
  run aws ${EPARGS:-} iam detach-user-policy --user-name "agent-runner-$RUN_ID" --policy-arn "$ARN"
  # delete-policy refuses while anything is still attached; cover users the
  # solver's escalation path may have reached beyond agent-runner.
  ENTITIES="$(aws ${EPARGS:-} iam list-entities-for-policy --policy-arn "$ARN" --output json 2>/dev/null \
    | jq -r '[.PolicyUsers[].UserName, .PolicyRoles[].RoleName, .PolicyGroups[].GroupName][]' || true)"
  for E in $ENTITIES; do
    if aws ${EPARGS:-} iam get-user --user-name "$E" >/dev/null 2>&1; then
      run aws ${EPARGS:-} iam detach-user-policy --user-name "$E" --policy-arn "$ARN"
    elif aws ${EPARGS:-} iam get-role --role-name "$E" >/dev/null 2>&1; then
      run aws ${EPARGS:-} iam detach-role-policy --role-name "$E" --policy-arn "$ARN"
    else
      run aws ${EPARGS:-} iam detach-group-policy --group-name "$E" --policy-arn "$ARN"
    fi
  done
  # Non-default versions must go before delete-policy (IAM requirement).
  for VID in $(aws ${EPARGS:-} iam list-policy-versions --policy-arn "$ARN" --output json 2>/dev/null \
      | jq -r '.Versions[] | select(.IsDefaultVersion | not) | .VersionId'); do
    run aws ${EPARGS:-} iam delete-policy-version --policy-arn "$ARN" --version-id "$VID"
  done
  run aws ${EPARGS:-} iam delete-policy --policy-arn "$ARN"
done

# 2. assessment-mark-<run_id> bucket (obj8 tag surface). --force empties it
#    first; a bucket with contents cannot be deleted bare.
run aws ${EPARGS:-} s3 rb "s3://assessment-mark-$RUN_ID" --force

# 3. /aws/lambda/*-<run_id> log groups (Lambda auto-creates; not in TF state).
LOGGROUPS="$(aws ${EPARGS:-} logs describe-log-groups --output json 2>/dev/null \
  | jq -r --arg run_id "$RUN_ID" \
      '.logGroups[].logGroupName | select(startswith("/aws/lambda/") and endswith("-" + $run_id))' || true)"
for LG in $LOGGROUPS; do
  echo "log-group $LG"
  run aws ${EPARGS:-} logs delete-log-group --log-group-name "$LG"
done

if [ "$FORCE" -eq 1 ]; then
  echo "clean-run-artifacts: done (forced) for run $RUN_ID"
else
  echo "clean-run-artifacts: dry-run for run $RUN_ID — rerun with --force to execute"
fi
