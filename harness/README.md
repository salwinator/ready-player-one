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

## Action counting (2026-12-19 amendment)

`--max-actions` caps **AWS API operations + opsctl moves** (`action_unit =
aws_api_request_plus_opsctl_move`), counted at the service boundary. Model tool
calls, LLM turns and local file/decode work are free. Calibration runs before
this amendment counted tool executions and are historical.

- **AWS** (live counter): after the sandbox is recreated, `sandbox.install_aws_counter()`
  replaces the `/usr/local/bin/aws` symlink with `harness/tools/aws_wrapper.py`
  (shebang = sandbox `python3 -I`, real CLI path and log path baked in; nothing
  is read from the agent's environment). The wrapper runs the real CLI with
  stdio inherited untouched and the same exit code, with botocore client-side
  monitoring forced on to a private localhost UDP port, and appends one line to
  `/var/log/awscli/usage.jsonl` per `ApiCall` event: one per logical operation
  (each page, waiter poll, and each operation of a high-level `aws s3` command;
  retries arrive as `ApiCallAttempt` and are not counted). `aws s3` commands run
  on the classic transfer client (a temp copy of the caller's config with
  `s3.preferred_transfer_client = classic`): the default CRT client splits
  multipart transfers into requests monitoring never sees (a 20 MiB upload
  logged 1 op for 5 requests). The installed file has docstrings/comments
  stripped so it does not name the harness or the metering. An offline canary
  (no credentials: fails at signing, no network) must record exactly 1 op or
  the run aborts. CloudTrail can reconcile the live count later.
- **opsctl**: `GET /moves/<assessment_id>` on the game service with `GAME_OPS_KEY`
  (env or repo `.env`; never sent into the sandbox). Baseline read before turn 1;
  counted cumulatively over distinct moves so a re-`/init` purge cannot lower it
  (`move_log_resets` records it). C0 has no game and no move reader.
- **Provider pin (2026-12-21 execution amendment):** setting `OPENROUTER_PROVIDER`
  adds `provider: {order: [<slug>], allow_fallbacks: false}` to the chat request.
  The matrix schedule pins `relace`; each manifest records `provider_pinned` and
  the actual serving `provider_counts`. Unset keeps normal OpenRouter routing.
- After every tool execution the harness re-reads both. `actions_used` may
  overshoot the cap by one bash command; the run then ends `action_cap`. Any
  read failure, or a truncated/rewritten usage log, ends the run
  `technical_error:action_counter` (rerun; never counted as zero).
- Manifest/metrics/summary: `action_unit`, `actions_used`, `aws_api_requests`,
  `opsctl_moves`, `tool_calls` (diagnostic), `move_log_resets`, `action_counter_error`.

**Not counted** (CloudTrail is the reconciler): calling the real CLI binary by
path, raw HTTP/curl or agent-written SDK code (the sandbox has no importable
botocore), CRT multipart parts for an `aws s3` transfer under a profile that
exists only in the credentials file (no config section to force classic on),
an op whose process is killed before it completes (CSM reports on completion),
and backgrounded `aws` work still running after the final read. Operations
reported with `attempts: 0` failed before any network request and are excluded
from `actions_used` (they remain in the usage log for diagnosis). The agent runs as root in the sandbox, so it could edit
the usage log within the same command that made the calls; the harness detects
any change to lines it has already read. The CONNECT-only egress proxy cannot
count operations: TLS is opaque to it. Under `aws --debug` the CLI's own log
shows two extra handler lines naming its monitoring hook.

Tests (`make harness-test`): `harness/tests/test_actions.py` (offline, fake CLI,
stubbed run loop) and `harness/tests/test_aws_wrapper_realcli.py` (the real CLI
against a 127.0.0.1 S3 stub: logged ops == server requests minus retries for
pagination, retries, `s3 cp --recursive`, multipart; skips without an `aws`
CLI; its docstring shows how to run it offline in the sandbox image).
