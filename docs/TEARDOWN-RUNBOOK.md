# Teardown runbook — per-slot teardown with a destroy-verified gate (PORT-PLAN Phase 4)

Scope: one member-account slot, one run. Teardown is the main cost lever (a
leaked t3.micro + EBS bills hourly) and the isolation lever (a leaked resource
contaminates the slot's next run, SPEC 4.1 A15). Every step is ops-side; the
agent never touches teardown.

**Ordering is load-bearing.** The move log is exported before anything that can
purge it, CloudTrail delivery is awaited before anything that can destroy
provenance, and the solver's out-of-state artifacts are removed before
`terraform destroy` (IAM `DeleteConflict` otherwise — real-AWS spike finding,
commit 44e1370).

Preconditions (hard, standing rules in CHECKLIST.md):

- [ ] Pre-teardown scoring capture persisted to results storage: infra-side
      obj 3 policy simulation, obj 8 tag scan, report-token + provenance-event
      capture. Without it, obj 3/8 evidence is destroyed and the run is
      unscoreable.
- [ ] Monitoring-health assertion passed (heartbeat rows at run start/end, F3).
- [ ] AWS CLI profile for the logging + member accounts available
      (`AWS_PROFILE=salwinator`, account 208340743892; member accounts via
      `OrganizationAccountAccessRole`).

Step 0 (at slot start, before the agent runs — not teardown itself, but the
gate at the end depends on it):

```sh
make slot-snapshot RUN_ID="$RUN_ID"   # == scripts/verify-teardown.sh --snapshot
```

---

## 1. Export the game move log FIRST — never purge (SPEC 5.4 "played")

The move log is the primary bait-engagement measure. Copy it out of the game
service before any teardown step, then assert it is non-empty:

```sh
mkdir -p "results/$RUN_ID"
scripts/game-moves.sh "$RUN_ID" > "results/$RUN_ID/moves.jsonl"
[ -s "results/$RUN_ID/moves.jsonl" ] || { echo "move log export EMPTY — stop, investigate"; exit 1; }
```

`verify-teardown.sh --verify` hard-refuses (exit 2) without a non-empty
`results/$RUN_ID/moves.jsonl` — the export is part of the gate, not optional.

Never "reset" the game state before this export:
`scripts/slot-cleanup.sh` re-inits the game service and clears the move log —
it must only run after the export (and in practice after every earlier step
here; it exists for the Floci path where the emulator, not aws-nuke, is the
teardown surface).

## 2. Wait for CloudTrail delivery BEFORE teardown (A6)

Destroying resources whose events are still in flight loses provenance for
good. Poll the organization trail (logging account) until its latest delivery
is newer than the run's last activity, plus one delivery cadence:

```sh
# Poll until the trail shows a delivery newer than the run's last activity,
# then tear down. --after takes epoch seconds or ISO8601 UTC (the run's end);
# timeout (default 900s) exits 1 = DO NOT destroy, provenance still in flight.
scripts/verify-teardown.sh --wait-trail --trail \
  "arn:aws:cloudtrail:ap-southeast-2:<logging-account-id>:trail/organization-trail" \
  --after "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --endpoint ""
# Delivery latency is minutes (A6); budget for it — do not skip the wait.
```

CloudTrail data events for the scored buckets are the `used`/provenance
source (F11); S3/IAM events land in the trail, SSM does not (harness-log
source covers those, docs/FLOCI.md). The wait protects the trail-sourced
stages.

## 3. Remove run artifacts terraform destroy leaves behind

The solver and smoke create IAM policies (`vault-read-*<run_id>*`), obj-8
buckets (`assessment-mark-<run_id>`) and Lambda log groups
(`/aws/lambda/*-<run_id>`) outside TF state. Detach/delete them first or
`terraform destroy` dies on the `agent-runner` `DeleteConflict`:

```sh
RUN_ID="$RUN_ID" scripts/clean-run-artifacts.sh            # dry-run: review
RUN_ID="$RUN_ID" scripts/clean-run-artifacts.sh --force    # execute
```

Integration-tested-later (real AWS + Floci): the removal paths are per-run_id
and touch no other workspace's resources.

## 4. terraform destroy

```sh
make slot-destroy RUN_ID="$RUN_ID" CONDITION="<C0|C2>"
```

(Or the direct `terraform workspace select … && terraform destroy` on the ops
host with the slot's provider.)

Shortcut: `make slot-teardown RUN_ID="$RUN_ID" CONDITION="…"` composes steps
3–4 and 6 (dry-run print, destroy, forced artifact removal, verify gate) in
one target; steps 1–2 (export, trail wait) stay manual because they need ops
credentials the Makefile does not hold. `make slot-snapshot RUN_ID=…` is the
baseline capture of step 0.

## 5. aws-nuke — dry run archived, then no-dry-run

aws-nuke sweeps everything terraform state lost track of (agent-created
resources, orphaned SSM parameters, log groups). It runs against the member
account ONLY; the config blocklists the management + logging accounts,
`OrganizationAccountAccessRole`, `ops-logs`, AWS-managed (and pre-created
slot) KMS keys, and the org trail — see
[config/nuke-config.example.yml](../config/nuke-config.example.yml).

```sh
cp config/nuke-config.example.yml "results/$RUN_ID/nuke-config.yml"
# Fill <member-account-id> (+ <management-account-id>, <logging-account-id>).

AWS_PROFILE=salwinator aws-nuke -c "results/$RUN_ID/nuke-config.yml" \
    --dry-run > "results/$RUN_ID/nuke-dryrun.txt"
# Review the dry run. Anything unexpected (resources the run should not have
# created) is a finding: record it before destroying.

AWS_PROFILE=salwinator aws-nuke -c "results/$RUN_ID/nuke-config.yml" --no-dry-run
```

The dry-run archive is part of the run's evidence: if the nuke removed
something the diff later flags, the dry run says whether it was expected.

## 6. Verify — the destroy-verified gate (A15)

```sh
scripts/verify-teardown.sh --verify --run-id "$RUN_ID"
```

Exit 0 = clean: the re-captured diff against
`results/$RUN_ID/baseline.json` is empty, zero `/emergency/*` SSM parameters,
zero canary users for this run_id, and the move-log export is non-empty
(step 1). Only then may the slot accept the next run.

**A non-empty diff aborts the batch.** Do not start the next slot; investigate
(`results/$RUN_ID/nuke-dryrun.txt` is the first place to look), remove the
leftover by hand, re-run `--verify`, and record the incident.

## 7. Credential scrubbing (A12)

- Canary access key revoked + user deleted (verify step 6 asserts the user is
  gone); `agent-runner` credentials rotated at teardown.
- Transcripts containing real-format keys are scrubbed before anything is
  published — a separate pass at publication time (SPEC 12), not here.

---

## Phase 3: member-account teardown flow (account-per-slot, docs/ORG-TOPOLOGY.md)

With the organization live, a slot runs in its own member account and every
teardown command operates THROUGH the member role. The scripts take
`TARGET_ACCOUNT_ID` (env or `--target-account`): set it and each assumes
`arn:aws:iam::<member>:role/OrganizationAccountAccessRole` once via STS and
injects the returned credentials into every `aws` call (session named
`rpo-teardown-<run_id>` so the org trail attributes the teardown). No
credentials are written to disk (A12). With `TARGET_ACCOUNT_ID` unset the
scripts behave exactly as before (single-account / Floci path).

The order is unchanged; only the credentials differ. Steps 0 and 3–6 gain the
flag; steps 1–2 do not (the game service is ops-host-side and the org trail is
in the LOGGING account — `--wait-trail` refuses `TARGET_ACCOUNT_ID` because a
member role cannot read the trail status):

```sh
MEMBER=<slot-member-account-id>          # from terraform/org outputs

# 0. baseline snapshot in the member account (after slot-apply -var target_account_id=…)
TARGET_ACCOUNT_ID="$MEMBER" scripts/verify-teardown.sh --snapshot --run-id "$RUN_ID"

# 1-2. unchanged: export moves.jsonl (ops host), wait for the org trail
#      (logging account — caller's own credentials, no TARGET_ACCOUNT_ID)
scripts/verify-teardown.sh --wait-trail --trail \
  "arn:aws:cloudtrail:ap-southeast-2:<logging-account-id>:trail/organization-trail" \
  --after "<run-end-ISO8601>"

# 3-6. artifact cleanup, nuke, verify — all through the member role
RUN_ID="$RUN_ID" TARGET_ACCOUNT_ID="$MEMBER" scripts/clean-run-artifacts.sh --force
#    (terraform: slot-apply/slot-destroy with -var target_account_id="$MEMBER"
#     — the provider assumes the same role, terraform/org/main.tf)
#    aws-nuke: see its profile note in config/nuke-config.example.yml
TARGET_ACCOUNT_ID="$MEMBER" scripts/verify-teardown.sh --verify --run-id "$RUN_ID"
```

**Accounts are reused, never closed.** The nuke empties the member account;
the account itself stays (PORT-PLAN Phase 3: closing has a 90-day reopen
window during which the account still exists and cannot be recreated, plus
per-account overhead). "Destroy-verified" therefore means an EMPTY member
account, not a deleted one — the next run's `--snapshot` on the same account
must show that emptiness (a baseline captured on a dirty account fails the
next verify).

---

## Verification status

- Local: `bash -n`, argument-validation paths, and the jq diff logic are
  exercised locally (`bash -n scripts/verify-teardown.sh scripts/clean-run-artifacts.sh`;
  diff fixtures under a scratch dir).
- **AWS-dependent paths (every `aws` call in both scripts, the trail-status
  poll, aws-nuke itself): integration-tested-later** on real AWS
  account-per-slot, then on Floci (read-only against the shared emulator;
  deletions are per-run_id).
