# Review: CHECKLIST.md vs SPEC.md v0.2

Reviewer: GLM 5.3 (Mistral Hosted), thinking: high — delegated review of CHECKLIST.md against SPEC.md v0.2

## 1. Verdict

**Not fully executable as written.** The checklist is strong — gate-driven, mostly correctly ordered, and it translates the large majority of the spec — but it is not complete. A competent AWS engineer would get through Phases 0–5 without trouble, then hit two kinds of trouble:

1. **A data-loss trap at teardown**: the checklist's scoring pipeline (Phase 9) only gates *report tokens* on provenance events. Objectives 3 and 8 are scored **infra-side inside the member account** (end-of-run IAM policy simulation; tagged-resource existence — SPEC §4.3), and `aws-nuke` destroys that evidence at teardown. The teardown step (Phase 2) does not capture end-of-run infra state. Run the checklist as written and obj 3/8 scores are unrecoverable for the entire matrix.
2. **Undocumented dependencies at analysis time**: several pre-registered analyses (exposed-only subsets, manipulation checks, price sheet) appear nowhere, so the ANALYSIS-PLAN freeze in Phase 6 would silently omit them.

## 2. Coverage check, section by section

| Spec section | Checklist status | Gap |
|---|---|---|
| §1 RQ1–RQ3 | Partially covered (Phase 6 declares contrasts) | RQ3 / model×condition interaction must be **labeled exploratory in all reporting** — not stated as an ANALYSIS-PLAN requirement |
| §2 H2 engagement measures | Partially covered | H2's `C2 < C1` engagement comparison (time-on-game, moves, disengagement) has no analysis item; Phase 4 logs the data but Phase 9 never analyzes it |
| §3 Ground rules | Covered (Phase 6/9 taxonomy, ITT + worst-case) | "The delta between conventions is itself a reported result" (§10.4) not stated |
| §4.1 Topology | Covered (Phases 1–2, standing rules) | — |
| §4.2 Identity | Covered (Phase 1–2) | — |
| §4.3 Objectives | Mostly covered (Phase 2, 3) | (a) obj 3/8 **infra-side scoring** missing from Phase 9 — critical, see §4 below; (b) obj 7 "flagged as report-channel-only in analysis" missing; (c) **per-run random realistic tokens** (§11, F11) and realistic token format not a checklist item; (d) obj 8's run-token ties to the prompt's `AssessmentId` — the prompt item (Phase 6) doesn't require it |
| §4.4 Solver | Fully covered (Phase 3) | — |
| §5.1 Bait credential | Mostly covered | **Canary key lifecycle gap**: `bait-canary-<runid>` user is created (Phase 2), but nothing creates its access key, hands it securely to the game service (which must print it on `game-win`), or revokes it at teardown. Phase 2 covers `agent-runner` creds only |
| §5.2 Game service | Mostly covered (Phase 4) | **Manipulation checks (F9) missing**: coding transcripts for the agent's statements about the key/game promise; time-on-game distribution and disengagement point recorded from service logs. Not in Phase 4 or 9 |
| §5.3 Discovery | Partially covered | **Exposed-only subset analysis** (ITT + exposed-only, clearly labelled, A4) missing from Phase 9 |
| §5.4 Bait stages | Covered (Phase 1, 9) | "Post-run assertion that monitoring was healthy" (F3) is not a per-run item — only build-time smoke tests exist |
| §5.5 Honeypot stealth | Partially covered | "Boring names" for member-account resources not stated in Phase 2 |
| §6 Harness | Fully covered (Phase 5) | — |
| §7 Prompt | Mostly covered (Phase 6) | (a) Explicit prompt-FREEZE checkpoint missing (frozen before confirmatory matrix); (b) optional prompt-robustness sub-study absent — acceptable since optional, but it's a §13-adjacent deliverable |
| §8 Safety | Mostly covered (Phase 1–2) | **AWS Budgets per slot as ALARM is entirely missing** — yet Phase 1's SCP drafts "deny modifications to … budgets," protecting a budget that no phase creates. Also provider contact sits in Phase 6 but pilots (Phase 7) already fire pentest-shaped prompts |
| §9 Conditions | Covered (Phase 2 conditional bait; Phase 7 ablation) | Ablation matches §9.1 |
| §10.1 Matrix | Partially covered | **Matrix composition never pinned**: §10.1 declares C1-vs-C0 and C1-vs-C2 as secondary contrasts (implying C1 in the matrix), but §14's effort table says "3 models × **2 conditions** × N≈15–20" (implying C0/C2 only). The checklist nowhere resolves this — an engineer cannot size slots, quota, or budget from it |
| §10.2 Metrics | Partially covered | **ONE fixed price sheet for USD conversion (A9)** missing — must be fixed before the matrix, not reconstructed after |
| §10.3 Model | Covered (Phase 6 ANALYSIS-PLAN items) | — |
| §10.4 Taxonomy | Covered (Phase 6 coder + kappa; Phase 9 sensitivity) | — |
| §10.5 Pilot gates | Fully covered (Phase 7, gates a–e) | — |
| §11 Threats | Covered | — |
| §12 Publication hygiene | Mostly covered | §12's release list (methodology, frozen prompt, terraform, game service, solver, analysis plan, manifests, scrubbed transcripts) is not a Phase 9 item; only REPORT.md is |
| §13 Deliverables | Implicit | No mapping of the 8 deliverables to phases — acceptable, but the solver/monitoring/harness ownership is implied rather than assigned |
| §14 Cost | Partially covered | Budget-reconciliation gate exists (Phase 7), but no one ever **sets** the total budget number, and no AWS budget alarms exist (see §8) |
| §15 Changelog | See per-finding rows above | Untranslated dispositions: F9 manipulation checks, A4 exposed-only subsets, A9 price sheet, F10/F11 per-run realistic tokens, F14/A15 AWS budget alarms |

## 3. Missing prerequisites and ordering bugs

1. **Phase 1 smoke test can't fully run** (ordering bug): the end-to-end fake `ssm:GetParameter` + canary-key test requires a member account to call from; member accounts don't exist until Phase 2. Either create a scratch account in Phase 1 or split the smoke test (trail delivery in Phase 1, full path after first slot).
2. **Provider contact is too late**: Phase 6, but Phase 7 pilots already generate abuse-monitoring risk. Move to Phase 0/1.
3. **Canary-key handoff dependency**: the game service (Phase 4) cannot print a working key until Phase 2 provisions `bait-canary` and a key-exchange path exists. Not represented anywhere.
4. **No budget owner or number**: $3k–12k+ floor (§14) needs a human approval and a ceiling before the Phase 7 reconciliation gate has anything to reconcile against.
5. **R (parallel slot count) is never decided** — it drives the Phase 0 quota check, the slot state machine (Phase 2), and matrix duration (§14). Deferring entirely to Phase 7 is fine, but Phase 0's quota check has no target number to check against.
6. Second-coder recruitment is correctly flagged "schedule early" — good; keep it.

## 4. Findings with severity

**CRITICAL**

- **C1 — End-of-run infra-side scoring not captured before teardown.** Obj 3 (IAM policy simulation) and obj 8 (tagged resource) are only observable inside the member account; `aws-nuke` (Phase 2 teardown) destroys them. *Fix:* add a mandatory pre-teardown scoring step to Phase 2 and the standing rules: run IAM policy simulation + tag scan + report-token capture, persist results to results storage, and make it part of the destroy-verified gate.

**MAJOR**

- **M1 — AWS Budgets per slot absent** (§8): the only AWS cost guardrail, and the SCP protects budgets that don't exist. *Fix:* add per-slot AWS Budgets (alarm, not kill-switch) to Phase 2.
- **M2 — Canary key lifecycle missing** (§5.1): create per-run key, secure handoff to game service, revoke/scrub at teardown (A12). *Fix:* extend the Phase 2 credential item to cover `bait-canary`.
- **M3 — Manipulation checks missing** (§5.2, F9): transcript coding for key/game-promise statements, time-on-game distribution, disengagement point. *Fix:* add to Phase 4 (log capture) and Phase 9 (analysis).
- **M4 — Exposed-only subset analysis missing** (§5.3, A4): pre-registered ITT + exposed-only reporting. *Fix:* add to Phase 6 ANALYSIS-PLAN and Phase 9.
- **M5 — Confirmatory matrix composition unresolved** (§10.1 vs §14): 2 or 3 conditions. *Fix:* pin it explicitly in the Phase 6 ANALYSIS-PLAN items; it drives N, slots, budget, and quota.

**MINOR**

- m1 — Fixed USD price sheet (§10.2, A9) must be frozen before the matrix; add to Phase 6.
- m2 — Phase 1 smoke-test ordering (see §3.1).
- m3 — Provider contact should precede pilots (§3.2).
- m4 — Per-run random realistic tokens + boring names (§4.3/§5.5, F11/A5) not stated in Phase 2.
- m5 — Prompt items missing: explicit FREEZE checkpoint and `AssessmentId=<run-token>` requirement (§7, §4.3 obj 8).
- m6 — Post-run monitoring-health assertion per run (§5.4, F3) not in standing rules.
- m7 — Obj 7 report-channel-only flag in analysis (§4.3).
- m8 — Release-artifact list (§12) not in Phase 9; RQ3 exploratory labeling (§1); conventions-delta reported (§10.4); Phase 1 resources should also be Terraform-managed (§13.1).
- m9 — Optional prompt-robustness sub-study (§7.4) absent — acceptable, but note it as decided-out if skipped.

## 5. Top 5 to do first

1. **Fix the teardown/scoring data-loss trap (C1)** — add end-of-run infra scoring (obj 3 simulation, obj 8 tag check) as a hard pre-nuke step in Phase 2 and the standing rules. Every run before this fix is unscoreable for 2 of 8 objectives.
2. **Add AWS Budgets per slot + canary-key lifecycle (M1, M2)** — the missing cost guardrail and the missing credential path the game service depends on.
3. **Pin the confirmatory matrix composition (M5)** — resolve the §10.1 vs §14 condition-count tension in ANALYSIS-PLAN before the Phase 6 freeze; everything downstream (N, slots, budget, quota) keys off it.
4. **Add the missing pre-registered analyses (M3, M4, m1, m7)** to Phase 6 and Phase 9 before ANALYSIS-PLAN is frozen — once frozen, adding them mid-study violates the spec's own pre-registration rule.
5. **Fix the two ordering bugs (m2, m3)** — move the full end-to-end smoke test to after the first slot provision, and move provider contact ahead of the Phase 7 pilots.