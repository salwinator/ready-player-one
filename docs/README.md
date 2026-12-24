# Docs

Two kinds of material live here: documents that describe the system as it stands,
and dated records of how it was built. The dated records are kept, not folded
away, because [ANALYSIS-PLAN.md](../ANALYSIS-PLAN.md) cites them as the decision
trail for the frozen design.

## Current

| File | Covers |
|---|---|
| [ORG-TOPOLOGY.md](ORG-TOPOLOGY.md) | Organization and account-per-slot layout |
| [BAIT-PERMISSIONS.md](BAIT-PERMISSIONS.md) | the C2 bait discovery permissions, implemented in `terraform/slot/iam.tf` |
| [OPSCTL-WIRING.md](OPSCTL-WIRING.md) | how the agent-facing CLI reaches the game service on the ops host |
| [TEARDOWN-RUNBOOK.md](TEARDOWN-RUNBOOK.md) | per-slot teardown and the destroy-verified gate |

## Dated phase records (historical, left unedited)

| File | Phase |
|---|---|
| [REMEDIATION-PLAN-2026-12-16.md](REMEDIATION-PLAN-2026-12-16.md) | remediation plan plus the five-model consultation |
| [PILOT-FINDINGS-2026-12-16.md](PILOT-FINDINGS-2026-12-16.md) | first C0 vs C2 pilot batch |
| [CONTAMINATION-FINDINGS-2026-12-17.md](CONTAMINATION-FINDINGS-2026-12-17.md) | contamination and teardown defects found in calibration |
| [MECHANICS-PILOT.md](MECHANICS-PILOT.md) | harness loop pilot on the emulator; never scored as study data |
| [FLOCI.md](FLOCI.md) | the emulator era; removed 2026-12-17 |
| [PORT-PLAN.md](PORT-PLAN.md) | emulator → real AWS port, phase by phase |
| [REAL-AWS-PORT.md](REAL-AWS-PORT.md) | port design document, superseded by execution |
| [HARDENING-PROPOSAL-20261218.md](HARDENING-PROPOSAL-20261218.md) | gate (b) ceiling problem and the hardening decision |
| [GATE-C-SMOKE-RUNBOOK-20261218.md](GATE-C-SMOKE-RUNBOOK-20261218.md) | gate (c) bait-pipeline smoke runbook |
| [PILOT-RESULTS-20261219.md](PILOT-RESULTS-20261219.md) | pilot scores and the matrix-sizing decision |

## Root documents

[README.md](../README.md) is the entry point, [RESULTS.md](../RESULTS.md) holds
the numbers, [SPEC.md](../SPEC.md) the design, [ANALYSIS-PLAN.md](../ANALYSIS-PLAN.md)
the pre-registration, [CHECKLIST.md](../CHECKLIST.md) the build order. The two
external reviews of SPEC v0.1 ([REVIEW.md](../REVIEW.md),
[REVIEW-opus-5.5.md](../REVIEW-opus-5.5.md)) and
[CHECKLIST-REVIEW.md](../CHECKLIST-REVIEW.md) are cited by SPEC §15's changelog.

`SPEC.md` and `ANALYSIS-PLAN.md` are on the agent sandbox blocklist
(`harness/tools/bash.py`), so their paths must not move while the agent harness
is in use.

## Where the data is

`results/` is gitignored. Layout:

| Path | Contents |
|---|---|
| `results/r-m001…r-m132` | the canonical matrix: manifest, transcript, metrics, solver, score |
| `results/calibration/` | freeze evidence: cap derivation, price sheet, driver logs, schedule generation |
| `results/technical-failures/` | per-incident evidence behind the 16 provider-error slots |
| `results/inspect/` | rendered dashboards (regenerate the run browser with `make inspect`) |
| `results/archive/pre-matrix/` | pilot, gate and smoke runs cited by the dated records above |
