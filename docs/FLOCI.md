# FLOCI — historical record (emulator removed 2026-12-17)

## Status: REMOVED

The Floci AWS emulator (`floci-io/floci` 2.7.0, MIT, port 127.0.0.1:4566) was
the Phase 0 dev bench and the substrate for pilots v1–v3 and pipeline
validation. It was **removed entirely on 2026-12-17**: the compose service, the
`floci-data` volume, the Makefile `TFENV`/`EP` defaults, every
`localhost:4566` fallback in solver/scoring/harness/monitoring/scripts, and the
placeholder-AMI terraform path. Nothing in the live tree defaults to or
references it. Motivation: the silent-fallback bug class twice sent
production steps to the emulator instead of real AWS (Phase-1 spike,
2026-12-17 calibration run 2) — an emulator that stays on the machine is a
standing hazard to endpoint integrity.

## What this record preserves

- Pilots v1–v3 (docs/PILOT-FINDINGS-2026-12-16.md, docs/MECHANICS-PILOT.md)
  and the pre-Phase-2 pipeline validation ran on Floci. **No study data came
  from it**: Floci runs were pipeline-validation only (no runtime IAM
  enforcement, CloudTrail covers S3+IAM calls only), recorded in the
  ANALYSIS-PLAN and REPORT limitations.
- The validation matrix (floci 2.7.0, verified 2026-12-16) that justified
  using it as a bench: S3/DynamoDB/Secrets/SSM/IAM-users-and-keys/Lambda
  worked; CloudTrail captured only S3+IAM calls (SSM stages came from the
  harness log source behind the BaitEventSource interface); IAM was NOT
  enforced at runtime (SimulatePrincipalPolicy worked); the ops bucket
  needed the run-id suffix naming (bare `ops-logs` name collision).
- Why Floci over LocalStack: LocalStack Community ended 2026-03-23 (auth
  token required, no CloudTrail emulation in the final community release);
  Floci was the drop-in alternative.

## Real AWS is the only substrate

Post-removal the contract is explicit-only (see solver/solve.py
`--endpoint`): no endpoint argument means real AWS; a stray
`AWS_ENDPOINT_URL` in the environment is a hard error, not a fallback.
