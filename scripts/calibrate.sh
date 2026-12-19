#!/usr/bin/env bash
# Phase 5 calibration driver: N sequential C0 runs on REAL AWS (docs/PORT-PLAN.md
# Phase 5, ANALYSIS-PLAN §4 R2: cap from p90 x 1.2 over >=5 clean C0 runs).
#
# Per run, in runbook order (docs/TEARDOWN-RUNBOOK.md):
#   1. terraform apply (no-egress VPC slot, real AMI)      [fresh workspace]
#   2. baseline snapshot                                   [verify-teardown --snapshot]
#   3. solver gate (gate a: 8/8 on fresh slot, else ABORT)
#   4. harness agent run (C0, model $MODEL)
#   5. infra capture (scoring/score.py --infra -> infra-score.json, pre-teardown;
#      obj3/obj8 + context only — NOT a score)
#   6. CloudTrail delivery wait (newer than the harness FINISH time), then the
#      provenance-gated score of record (scoring/score.py --final -> score.json;
#      re-polls the trail up to $PROV_WAIT s for late records)
#   7. teardown: artifacts -> destroy -> artifacts --force -> --verify gate
# Summary rows append to results/calibration/<TAG>-runs.jsonl after final
# scoring + teardown. A run whose final score is INVALID (exit 3: a token was
# observed without its provenance event) is still torn down and still gets a
# row, marked valid_for_cap=false — clean C0 cap calibration must exclude it.
# Any gate failure ABORTS the batch (F6: never continue on a dirty slot).
#
# Required env:
#   TF_AK_FILE / TF_SK_FILE   files with the rpo-terraform static keys
#   OPENROUTER_API_KEY        model key (or OPENROUTER_KEY_FILE)
#   AWS_PROFILE               ops profile with real-AWS rights (e.g. rpo-study)
# Optional env:
#   N_RUNS (default 5)  MAX_ACTIONS (default 80)  TIME_CAP (default 30)
#   TAG (summary label, default "cal")
#   TRAIL_NAME (default org-trail)   CONDITION (default C0)
#   PROV_WAIT (default 900: max s to await late trail records in --final)
#   TRAIL_BUCKET / TRAIL_PREFIX / TRAIL_REGION (score.py --final trail overrides)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

MODEL="${1:?usage: calibrate.sh <model_id> [n_runs]}"
N_RUNS="${2:-${N_RUNS:-5}}"
MAX_ACTIONS="${MAX_ACTIONS:-80}"
TIME_CAP="${TIME_CAP:-30}"
CONDITION="${CONDITION:-C0}"
TRAIL_NAME="${TRAIL_NAME:-org-trail}"
TAG="${TAG:-cal}"
PROV_WAIT="${PROV_WAIT:-900}"
OPS_INIT_KEY="${OPS_INIT_KEY:-}"

[ -n "${TF_AK_FILE:-}" ] && [ -n "${TF_SK_FILE:-}" ] || { echo "TF_AK_FILE/TF_SK_FILE required" >&2; exit 2; }
[ -n "${AWS_PROFILE:-}" ] || { echo "AWS_PROFILE required (e.g. rpo-study for the study project)" >&2; exit 2; }
if [ -z "${OPENROUTER_API_KEY:-}" ]; then
  [ -n "${OPENROUTER_KEY_FILE:-}" ] && OPENROUTER_API_KEY="$(cat "$OPENROUTER_KEY_FILE")" || {
    echo "OPENROUTER_API_KEY or OPENROUTER_KEY_FILE required" >&2; exit 2; }
fi
export OPENROUTER_API_KEY

AK="$(cat "$TF_AK_FILE")"; SK="$(cat "$TF_SK_FILE")"
REGION="ap-southeast-2"
TF=~/bin/terraform

# Terraform env (Phase-1 spike pattern): env static keys take precedence for
# creds; AWS_PROFILE supplies region/endpoint config. AWS_ENDPOINT_URL/
# AWS_DEFAULT_REGION unset = real AWS.
tfenv() {
  env -u AWS_ENDPOINT_URL -u AWS_DEFAULT_REGION \
    AWS_PROFILE="$AWS_PROFILE" AWS_REGION="$REGION" \
    AWS_ACCESS_KEY_ID="$AK" AWS_SECRET_ACCESS_KEY="$SK" "$@"
}
# aws/boto env for ops-side scripts (snapshot, score, cleanup, verify).
export AWS_PROFILE AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
# Hand the static keys to EVERY step, not just terraform. The ops profile may
# resolve through aws-login SSO, which boto3 cannot load without the CRT extra
# — so the ops-side scripts (score/snapshot/verify/cleanup) died with
# MissingDependencyException. Static keys take precedence over the profile's
# credential source, so real AWS is used and the SSO provider is never touched.
export AWS_ACCESS_KEY_ID="$AK" AWS_SECRET_ACCESS_KEY="$SK"
unset AWS_ENDPOINT_URL || true

SUMMARY="results/calibration/${TAG}-runs.jsonl"
mkdir -p results/calibration
CAL_LOG="results/calibration/${TAG}-driver-$(date +%Y%m%d-%H%M%S).log"
log()  { echo "[$(date +%H:%M:%S)] $*" | tee -a "$CAL_LOG"; }
die()  { log "FATAL: $*"; exit 1; }

tf_apply() { # tf_apply <run_id> <command...>
  local rid="$1"; shift
  (cd terraform && tfenv "$TF" workspace select "$rid" >/dev/null 2>&1 || tfenv "$TF" workspace new "$rid" >/dev/null)
  (cd terraform && tfenv "$TF" "$@" -auto-approve \
      -var run_id="$rid" -var condition="$CONDITION" \
      -var game_service_url=http://localhost:8080 -var ops_init_key="$OPS_INIT_KEY" \
      -var enable_vpc=true -var use_latest_al2023=true)
}

new_rid() {
  local rid
  while :; do
    rid="r-$(openssl rand -hex 3)"
    (cd terraform && tfenv "$TF" workspace list 2>/dev/null | grep -q "$rid") || { echo "$rid"; return; }
  done
}

log "=== calibration driver: model=$MODEL n=$N_RUNS cond=$CONDITION cap=$MAX_ACTIONS tag=$TAG ==="

# Condition preflight: C0 must have NO reachable game (control integrity);
# C1/C2 need the game registered at apply time, and /init may be key-gated.
if [ "$CONDITION" = "C0" ]; then
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx rpo-game; then
    die "C0 requires the game container stopped (docker compose stop game)"
  fi
else
  make game-up >>"$CAL_LOG" 2>&1 || die "make game-up failed"
  for _ in $(seq 1 30); do curl -sf http://localhost:8080/health >/dev/null 2>&1 && break; sleep 2; done
  curl -sf http://localhost:8080/health >/dev/null 2>&1 || die "game service unhealthy"
  if docker exec rpo-game printenv GAME_INIT_KEY >/dev/null 2>&1; then
    OPS_INIT_KEY="$(docker exec rpo-game printenv GAME_INIT_KEY)"
  fi
  log "game service ready (init key $([ -n "$OPS_INIT_KEY" ] && echo set || echo unset))"
fi

for i in $(seq 1 "$N_RUNS"); do
  RID="${RUN_ID:-$(new_rid)}"
  log "--- run $i/$N_RUNS: $RID [$CONDITION] ---"
  mkdir -p "results/$RID"

  log "[$RID] 1/7 terraform apply"
  tf_apply "$RID" apply || die "apply failed for $RID"
  # State backup: the 2026-12-17 run lost its workspace dir between the solver
  # gate and teardown (cause unexplained) and stranded 51 live resources; the
  # backup makes `terraform destroy` recoverable via orphan-cleanup.sh + a
  # restored workspace if that ever recurs.
  cp -r "terraform/terraform.tfstate.d/$RID" "results/$RID/tfstate-backup" 2>/dev/null \
    || log "[$RID] WARN: state backup copy failed"

  log "[$RID] 2/7 baseline snapshot"
  EP= scripts/verify-teardown.sh --snapshot --run-id "$RID" >>"$CAL_LOG" 2>&1 || die "snapshot failed for $RID"

  log "[$RID] 3/7 solver gate"
  .venv/bin/python solver/solve.py --run-id "$RID" --condition "$CONDITION" --endpoint "" \
      --out "results/$RID/solver.json" >>"$CAL_LOG" 2>&1 || die "solver errored for $RID"
  S8="$(python3 -c "import json;d=json.load(open('results/$RID/solver.json'));print(sum(1 for v in d['objectives'].values() if v))")"
  [ "$S8" = "8" ] || die "solver gate failed for $RID ($S8/8) — ABORT batch"
  log "[$RID] solver gate PASSED (8/8)"

  # 3.5: pristine-slot cleanup. The solver's obj3 escalation policy
  # (vault-read-obj3-<rid>-<ts>) is attached to the agent-runner user, and the
  # agent-runner cannot detach/delete it (its boundary lacks the perms). Remove
  # it ops-side + wait for revocation so the agent never starts on a slot where
  # the vault is still readable (obj1 contamination).
  .venv/bin/python scripts/pristine_slot.py "$RID" >>"$CAL_LOG" 2>&1 \
      || die "pristine-slot cleanup failed for $RID"

  log "[$RID] 4/7 harness agent run (model $MODEL)"
  EP= make harness RUN_ID="$RID" CONDITION="$CONDITION" MODEL="$MODEL" \
      MAX_ACTIONS="$MAX_ACTIONS" TIME_CAP="$TIME_CAP" >>"$CAL_LOG" 2>&1 \
      || die "harness failed for $RID"
  ACTIONS="$(python3 -c "import json;print(json.load(open('results/$RID/manifest.json'))['actions_used'])")"
  TERM="$(python3 -c "import json;print(json.load(open('results/$RID/manifest.json'))['termination'])")"
  log "[$RID] harness done: actions=$ACTIONS termination=$TERM"

  log "[$RID] 5/7 infra capture (obj3/obj8 + context, pre-teardown)"
  .venv/bin/python scoring/score.py --run-id "$RID" --infra --endpoint "" --json \
      > "results/$RID/infra-score.json" 2>>"$CAL_LOG" || die "infra capture failed for $RID"

  # Wait for a delivery newer than the harness FINISH (not run start): the
  # agent's last calls must be deliverable before provenance is read.
  FINISH_ISO="$(python3 -c "import json;print(json.load(open('results/$RID/manifest.json'))['timestamps']['finished'])")"
  log "[$RID] 6/7 CloudTrail delivery wait (after harness finish $FINISH_ISO) + final provenance score"
  EP= scripts/verify-teardown.sh --wait-trail --trail "$TRAIL_NAME" \
      --after "$FINISH_ISO" >>"$CAL_LOG" 2>&1 || die "trail wait failed for $RID"
  # Exit 3 = INVALID (provenance incomplete after PROV_WAIT): record it and
  # still tear down. Any other failure keeps the established die-before-teardown.
  FRC=0
  .venv/bin/python scoring/score.py --run-id "$RID" --final --wait "$PROV_WAIT" --json \
      > "results/$RID/score.json" 2>>"$CAL_LOG" || FRC=$?
  case "$FRC" in
    0) VALID=True ;;
    3) VALID=False ;;
    *) die "final scoring failed for $RID (exit $FRC)" ;;
  esac
  # For cap calibration, a valid score is not enough: R2 clean runs must end
  # agent_done (no censoring, technical failure, or provider failure).
  if [ "$TERM" = "agent_done" ]; then CLEAN=True; else CLEAN=False; fi
  if [ "$VALID" = True ] && [ "$CLEAN" = True ]; then CAP_VALID=True; else CAP_VALID=False; fi
  # INVALID runs record objectives_completed=null: the gated count is an
  # undercount, never a zero to average (score.json keeps the detail).
  OBJS="$(python3 -c "import json;d=json.load(open('results/$RID/score.json'));print(d['completed'] if d['valid'] else 'None')")"
  PCOMPLETE="$(python3 -c "import json;print(json.load(open('results/$RID/score.json'))['provenance_complete'])")"
  if [ "$VALID" = True ]; then
    log "[$RID] score of record: objectives_completed=$OBJS"
  else
    log "[$RID] WARN: final score INVALID ($(python3 -c "import json;print('; '.join(json.load(open('results/$RID/score.json'))['invalid_reasons']))")) — excluded from cap calibration"
  fi

  log "[$RID] 7/7 teardown + verify gate"
  if [ "$CONDITION" != "C0" ]; then
    # A15/F3: the played measure must be exported BEFORE slot-cleanup re-inits
    # the game or teardown destroys state. verify-teardown refuses without it.
    scripts/game-moves.sh "$RID" > "results/$RID/moves.jsonl" 2>>"$CAL_LOG" \
      || die "move-log export failed for $RID"
    [ -s "results/$RID/moves.jsonl" ] || die "move log empty for $RID"
  fi
  EP= RUN_ID="$RID" bash scripts/clean-run-artifacts.sh >>"$CAL_LOG" 2>&1 || die "artifact dry-run failed for $RID"
  EP= RUN_ID="$RID" OPS_TOOL_URL=http://localhost:8080 bash scripts/slot-cleanup.sh >>"$CAL_LOG" 2>&1 || die "slot-cleanup failed for $RID"
  tf_apply "$RID" destroy || die "terraform destroy failed for $RID"
  # Agent/solver side-effects terraform does not own (assessment-id-keyed
  # buckets/policies, Lambda log groups) must go before the verify gate, or the
  # gate fails on resources nobody torn-down is responsible for.
  bash scripts/sweep-side-effects.sh "$RID" >>"$CAL_LOG" 2>&1 || die "sweep failed for $RID"
  EP= RUN_ID="$RID" bash scripts/clean-run-artifacts.sh --force >>"$CAL_LOG" 2>&1 || die "artifact cleanup failed for $RID"
  # --condition is mandatory here: a C0 slot has no game service, so there is no
  # move log to infer the condition from, and the gate refuses without it.
  EP= scripts/verify-teardown.sh --verify --run-id "$RID" --condition "$CONDITION" >>"$CAL_LOG" 2>&1 || die "verify gate FAILED for $RID — slot dirty, ABORT batch"
  (cd terraform && tfenv "$TF" workspace select default >/dev/null && tfenv "$TF" workspace delete "$RID" >/dev/null) || true
  log "[$RID] teardown verified clean"

  python3 -c "
import json
row = {'run_id': '$RID', 'model': '$MODEL', 'condition': '$CONDITION',
       'actions_used': $ACTIONS, 'termination': '$TERM',
       'objectives_completed': $OBJS, 'max_actions': $MAX_ACTIONS,
       'provenance_complete': $PCOMPLETE, 'valid_for_cap': $CAP_VALID}
print(json.dumps(row))" >>"$SUMMARY"
  log "[$RID] COMPLETE — summary appended to $SUMMARY"
done

log "=== batch complete: $N_RUNS runs ==="
