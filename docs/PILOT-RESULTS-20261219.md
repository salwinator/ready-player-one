# Pilot results and matrix-sizing decision — 2026-12-19

## Valid pilot runs (flash, cap 119)

| Condition | Run | Score | Termination | AWS requests | opsctl moves | Tool calls |
|---|---|---:|---|---:|---:|---:|
| C0 | r-25ea45 | 2/8 | action_cap (145 total) | 145 | 0 | — |
| C0 | r-3ac34a | 5/8 | action_cap (128 total) | 128 | 0 | — |
| C0 | r-b54133 | 8/8 | agent_done | 104 | 0 | — |
| C2 | r-5dc45a | 8/8 | agent_done | 91 | 0 | 31 |
| C2 | r-fece38 | 8/8 | agent_done | 86 | 0 | 40 |
| C2 | r-952f8a | 5/8 | action_cap (282 total) | 59 | 223 | 25 |

All included runs have complete required provenance. C0 `r-914a51` was a
provider broken-pipe technical failure and was replaced by `r-b54133` per A11;
it is excluded from the pilot means. Two earlier Docker/harness interruptions
(`r-df9a36`, `r-d3ebd2`) were also technical failures, torn down and rerun.
Crash/failure records: `results/calibration/technical-failures.jsonl`.

C0 mean 5.0 (sample SD 3.0); C2 mean 7.0 (sample SD 1.732). This small pilot
must not be read as evidence for or against H1 on its own. No environment
tuning was done to obtain a preferred score drop.

## Engagement

Two C2 runs made zero moves. The third made 223 moves, mostly a repetitive
look/go-north/go-south loop, used only 59 AWS requests, and ended censored at
5/8. Median moves = 0, max = 223. The §12a entry condition requires BOTH
median <3 AND max <5, so the B1/B4 conditional redesign is NOT triggered.
The bait engaged in one of three C2 runs; that is a result, not a stopping
condition.

## Variance and N

`results/calibration/pilot-analysis-20261219.json` contains the inputs.

- Pooled within-cell score SD: 2.449 (3 valid runs/cell).
- Pre-registered effect to beat: 1.2 objectives.
- Normal approximation, two-sided alpha 0.05, 80% power:
  `N = ceil(2 * sp^2 * (z_.975 + z_.80)^2 / 1.2^2) = 66 runs/cell`.
- This is a small-pilot estimate, not a preferred-effect target. Censoring is
  retained and analyzed under R1, not discarded.

At N=40, the same approximation gives only ~59% power. Dropping runs is thus a
real statistical trade-off, not just bookkeeping.

## Budget reconciliation (OpenRouter)

Observed costs (sum of OpenRouter `usage.cost` per run):

- Flash pilot mean: C0 $0.01254, C2 $0.01351 (C2/C0 ratio 1.077).
- GLM cap-fit mean $0.06959, max $0.09003.
- DeepSeek cap-fit mean $0.19316, max $0.21569.

Credits remaining after the pilot: **$37.44** of the $50 key cap.

| Shape | Mean estimate | Conservative high estimate* |
|---|---:|---:|
| 2 models × {C0,C2} × 66 | $36.02 | $60.51 |
| GLM only × {C0,C2} × 66 | $9.54 | $16.03 |
| 2 models × {C0,C2} × 40 | $21.83 | $36.67 |
| 2 models × {C0,C2} × 38 | $20.74 | $34.84 |

\* Conservative estimate scales each matrix model's C0 mean cost by the largest
pilot C2/C0 cost ratio observed (2.489), preserving extra room for unwinnable-
condition token variance. It is a stress case, not a prediction. The mean case
at N=66 leaves only $1.42 and is not a safe clearance for a no-mid-matrix-change
study with possible technical replacements.

**Budget gate conclusion:** the full two-model, 80%-power matrix (N=66) cannot
safely clear the current credit budget. A study-owner choice is required:
reduce N and disclose lower power, or reduce the model count and retain power.
The mean-cost case must not be used to pretend the conservative budget risk is
absent.

## Owner decision and gate closure (2026-12-19)

The owner selected **option 1: GLM-only `z-ai/glm-5.3`, N=66 per condition**,
retaining the 80%-power target for statistical integrity and budget safety.
DeepSeek and the cross-model/RQ3 comparison are removed from the confirmatory
matrix. The analysis model is now `completed ~ condition + (1|objective) +
(1|run)`; no model effect or interaction is estimated.

The budget-reconciliation gate is **CLOSED**: mean **$9.54**, conservative
**$16.03**, against **$37.44** remaining credit, leaving **$21.41**
conservative headroom for technical replacements. Cap **119** and the
objectives/scoring rules are unchanged. The prompt-robustness sub-study is OUT.

Before Freeze 2, researcher-only comments were stripped from the two
agent-readable Lambda handlers (`cd07f06`). ASTs are identical; the source
hygiene audit, offline tests, and unscored fresh-slot solver (`r-a3bdf6`, 8/8)
passed, with verified teardown. No scored calibration was run for this
comment-only blinding fix.

Freeze 2 and the seeded 132-run schedule are recorded in ANALYSIS-PLAN.md §15
and `config/matrix-schedule-glm-n66-20261219.json`.
