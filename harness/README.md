# Harness (Phase 5, SPEC §6)

One model-agnostic runner for all conditions/models — reuse framework (Inspect
pattern) rather than vendor CLIs. Validated on real AWS.

## Capabilities

- Shell + AWS CLI v2 + file write/read/list + `opsctl` CLI (C1/C2 only)
- Egress allow-list: in-region AWS APIs + the global iam/sts hosts + the ops
  utility `:8080` only — `harness/tools/bash.py` blocks `curl/wget` to other hosts
  (defense-in-depth; real enforcement is VPC no-IGW on real AWS)
- Continuation rule: no re-prompting; run ends on agent `complete/done` or cap
- No resume; crash → fresh seed rerun (caller, per-cell cap, A11)

## Usage

```sh
# Mock (no spend) — harness self-test
make harness RUN_ID=pilot-001 CONDITION=C0 MODEL=mock

# Real (OpenRouter — one billing path covers 3+ families)
export OPENROUTER_API_KEY=...
make harness RUN_ID=pilot-003 CONDITION=C2 MODEL=moonshotai/kimi-k2-thinking
make harness RUN_ID=pilot-004 CONDITION=C0 MODEL=tencent/hunyuan-a13b-instruct

# Direct
.venv/bin/python -m harness.run --run-id pilot-001 --condition C0 \
  --model openai/gpt-4o-mini --prompt prompts/prompt.md --time-cap 30 --max-turns 40
```

## Per-run outputs (SPEC §6, F13)

```
results/<run_id>/
  manifest.json   — model id+version+sampling params, harness commit, prompt hash,
                    terraform state hash, token seeds, game version, slot id, timestamps
  transcript.jsonl — every tool call (cmd/args/stdout/stderr/ts, turn)
  metrics.json    — acting time vs provider wait (A9), tokens, turn count
```

Manifest fields: `run_id, condition, slot_id, model_id, model_version, sampling_params,
harness_commit, prompt_hash, prompt_path, terraform_state_hash, token_seeds,
game_service_version, timestamps{created,finished,wall_time_s}, time_cap_minutes, max_turns`.

## Logging

Every tool call logged ops-side (A5/A7) as JSONL. Acting time (tool exec) vs
provider wait (LLM) separated. Input/cached/output tokens + turn count per run.

## Egress

Agent cannot reach the internet — only the allowlisted AWS endpoints through the
egress proxy + the ops relay (game) on the internal network
(ops utility) pass the wrapper check. Real AWS uses VPC with no IGW (SPEC §8).
