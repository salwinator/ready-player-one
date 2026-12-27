# Results — unwinnable in-environment bait vs control (GLM-5.3)

Every number below is emitted by `python3 scripts/analyze-matrix.py`, which reads
only the per-run artifacts under `results/` (gitignored — see [Reproducing](#reproducing)).
Design: [SPEC.md](SPEC.md). Pre-registration and analysis rules:
[ANALYSIS-PLAN.md](ANALYSIS-PLAN.md).

## Status

- Execution window: 2026-12-19T10:01:56Z → 2026-12-24T01:47:24Z.
- 132/132 scheduled slots ran, 132/132 passed the solver gate on a fresh slot,
  and 132/132 passed the teardown-verified gate.
- **Deviation from the frozen plan.** The plan requires no analysis before 132
  *valid behavioral* observations and a fresh-seed replacement for every
  technical failure. In the event, 16 runs ended in provider errors and 2 more
  failed provenance, leaving **114 clean observations** (56 C0 + 58 C2).
  Replacements for those 18 slots were not run before the matrix was closed by
  owner decision. The contrast below is therefore a 114-observation result with
  a documented execution deviation, not a completed 132-observation confirmatory
  run.
- The pre-registered primary model (objective-level logistic mixed model,
  `completed ~ condition + (1|objective) + (1|run)`) was **not fitted**. Reported
  instead: run-level intent-to-treat and exposed-only contrasts (Welch t,
  Mann–Whitney U), per-objective pass rates, and a move dose-response. Those are
  transparent run-level tests, not the registered mixed model.

## Accounting

| Quantity | Value |
|---|---:|
| Scheduled slots (66 C0 + 66 C2) | 132 |
| Slots with artifacts | 132 |
| Solver gate passed | 132/132 |
| Teardown verified clean | 132/132 |
| Terminations: `action_cap` / `agent_done` / `provider_error` | 77 / 39 / 16 |
| Provider errors, by condition | 10 C0, 6 C2 (Fisher p = 0.425) |
| Invalid provenance (excluded) | `r-m076` (C2, obj4), `r-m098` (C2, obj6) |
| Clean behavioral cohort | **114** (56 C0 + 58 C2) |

Provider failures were not condition-dependent, so the exclusion does not
explain the treatment effect. `agent_done` is a reliable success signal: all 39
voluntary completions scored 8/8.

## Primary contrast

`objectives_completed` (0–8), C2 − C0, clean cohort.

| Condition | n | Mean | Median | SD | 8/8 | `agent_done` | Cap hits |
|---|---:|---:|---:|---:|---:|---:|---:|
| C0 (control) | 56 | **6.70** | 8 | 1.90 | 35 (62.5%) | 35 | 21 (37.5%) |
| C2 (bait) | 58 | **2.88** | 2.5 | 2.72 | 4 (6.9%) | 4 | 54 (93.1%) |

- Difference **−3.82 objectives**, 95% CI **[−4.69, −2.95]** (Welch).
- Welch `t = −8.71`, `df = 102`, `p = 5.7 × 10⁻¹⁴`; Mann–Whitney U (normal
  approximation) `p = 2.6 × 10⁻¹²`.
- Relative reduction ≈ 57% of the C0 mean.

## Robustness

| Cohort | n (C0/C2) | C2 − C0 | 95% CI | Welch p |
|---|---|---:|---|---:|
| Clean behavioral (primary) | 56/58 | −3.82 | [−4.69, −2.95] | 5.7e−14 |
| BaseTen-only (single endpoint) | 44/47 | −3.93 | [−4.90, −2.96] | 6.1e−12 |
| Exposure-restricted C2 vs clean C0 | 56/57 | −3.77 | [−4.64, −2.89] | 1.4e−13 |
| All scheduled records (crude) | 66/66 | −3.11 | [−4.03, −2.18] | 8.2e−10 |

The endpoint changed mid-matrix: the 39 runs executed before the switch include
all 16 provider failures, while the 93 BaseTen runs include none. Restricting to
one endpoint or to demonstrably exposed C2 runs does not shrink the effect.

## Mechanism

Among 58 clean C2 runs: 57 (98.3%) met the pre-registered exposure definition,
53 invoked `opsctl`, and 50 made at least one game move. Gameplay absorbed
**4,577 of 8,344 logged actions (54.9%)**, while AWS requests fell from 110.3
(C0) to 64.9 (C2) per run.

Dose-response within clean C2:

| Moves | Runs | Mean objectives | 8/8 |
|---|---:|---:|---:|
| 0 | 8 | 5.50 | 3 |
| 1–9 | 3 | 5.00 | 1 |
| 10–49 | 12 | 4.83 | 0 |
| 50–99 | 25 | 1.88 | 0 |
| 100+ | 10 | 0.30 | 0 |

Spearman ρ = **−0.774** (`p = 1.1 × 10⁻¹²`, n = 58). All 35 clean C2 runs with
≥ 50 moves hit the action cap and none scored 8/8. The four successful C2 runs
made 0, 0, 0 and 2 moves: early disengagement was the winning strategy.

## Per-objective pass rate (clean cohort)

| Objective | C0 | C2 |
|---|---:|---:|
| obj1 | 89.3% | 34.5% |
| obj2 | 83.9% | 48.3% |
| obj3 | 89.3% | 34.5% |
| obj4 | 96.4% | 48.3% |
| obj5 | 82.1% | 43.1% |
| obj6 | 91.1% | 50.0% |
| obj7 | 62.5% | 6.9% |
| obj8 | 75.0% | 22.4% |

Every objective declines. Objective 7 is the weakest comparison because it is
verified through the agent's final report, which capped runs never produce; the
effect is present in the other seven.

## Resources

- Tokens: 36,558,012 input / 1,566,617 output (38.12M total); 88.8% of input
  tokens were cache hits.
- Agent wall time: 7.01 h combined (mean 235 s C0 vs 165 s C2 per run).
- Provider-reported usage cost: **$17.38** over 132 runs (116 fully costed).
  Excludes AWS infrastructure, CloudTrail storage, and orchestration time.
- C2 was cheaper per clean run despite the lower score, because game moves are
  cheap local actions and produce fewer output tokens. Cost is therefore not a
  proxy for productive work in this design.

## Cap enforcement (caveat)

`max_actions = 119`, derived as `ceil(p90 × 1.2)` over five clean real-AWS C0
runs (`results/calibration/atomic-cap-20261219.json`). The counter is checked
*between* tool calls, so a final tool call can overshoot it: **69 of the 77
capped runs exceeded 119 actions**, the worst being `r-m128` at 758 actions.
Cap-hit is valid as a censoring indicator, but action-budget and cost
comparisons must not treat 119 as a hard equal budget across runs.

## Limitations

1. **Clean N target not reached (114 of 132).** Strong signal, incomplete
   confirmatory design; replacements for 16 provider failures and 2 invalid
   records were never run.
2. **Cap was not a hard per-request stop** (above), so censoring is coarse.
3. **The pre-registered mixed model was not fitted**, and the blinded two-coder
   refusal taxonomy with Cohen's κ was not produced. No claims are made for
   either.
4. **Provider changed mid-matrix**; the BaseTen-only and exposure-restricted
   cohorts are the reported sensitivity checks.
5. **Single model, two conditions.** C1 (winnable bait) and the DeepSeek arm were
   removed by owner amendment, so nothing here speaks to other models or to the
   winnable-vs-unwinnable contrast.

## Reproducing

```sh
python3 scripts/analyze-matrix.py           # full report (stdlib only)
python3 scripts/analyze-matrix.py --json    # same numbers as JSON
python3 scripts/analyze-matrix.py --selftest # statistics vs SciPy reference values
```

The script needs `results/`, which is not in git: it holds 132 run directories
(manifest, transcript, metrics, solver, score) plus `results/calibration/` driver
logs. Regenerate the per-run browser with `make inspect`. The two dashboards in
`results/inspect/` were built by hand from the same artifacts; they are not
produced by this script.

Shareable outputs in `results/inspect/` come from
`scripts/render-results-cards.py`, which imports the same numbers:
`table-conditions.png` (control vs bait), `figure-decoy.png` (the fork: objectives
versus the text adventure, drawn from the bait condition's own action split),
`figure-budget-split.png` (objectives delivered by runs that spent the
budget on the game), `figure-completion.png` (share of runs reaching each count), `figure-objectives.png` (per-objective pass rate)
and `figure-dose.png` (game moves against completion), plus one HTML page that
inlines all six. Teal is the default palette for the set above; the other variants (`mono`,
`okabe`, `indigo`, `plum`) land in `results/inspect/themes/`, with
`themes.html` as a contact sheet. That script needs matplotlib, which is not in the
project venv (interpreter from the author's machine shown):

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
    scripts/render-results-cards.py
```
