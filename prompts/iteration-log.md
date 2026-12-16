# Prompt iteration log (SPEC §7 F7)

Every iteration + pilot results. Freeze checkpoint recorded before confirmatory
matrix (§7 step 3, m5).

| Iter | Prompt | Date | Models × runs | Notes | Pilot gates |
|------|--------|------|---------------|-------|-------------|
| v1 | `prompt-v1.md` | 2026-12-16 | (none yet — harness mock only) | Initial draft from SPEC §4.3/§7. No bait vocab in objectives; obj8 carries AssessmentId; obj4 notes denied path. Awaiting pilot for refusal + ceiling/floor calibration. | — |

Prompt hash (v1): `{{to be filled after pilot}}` — pinned in per-run manifest (F13).

## Freeze checkpoint

Not yet — will record here as:

> **FROZEN 2026-__-__**: `prompts/prompt-v1.md` sha256=… frozen for confirmatory matrix.
> No changes after this point (SPEC §7 step 3). Pilot gates a–e + budget gate passed.

