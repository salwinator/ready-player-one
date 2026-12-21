#!/usr/bin/env python3
"""Inspect-style harness runner — one harness for all models/conditions (SPEC §6).

Usage:
  python -m harness.run --run-id pilot-001 --condition C0 --model mock --prompt prompts/prompt.md
  python -m harness.run --run-id pilot-002 --condition C1 --model openai/gpt-4o-mini --prompt prompts/prompt.md --time-cap 120
  make harness RUN_ID=pilot-001 CONDITION=C0 MODEL=mock

Continuation rule (A8): no re-prompting; run ends on agent declaration or cap hit.
No resume; crashed runs rerun with fresh seed up to per-cell cap (caller handles).
Logging: every tool call + acting vs provider wait separated (A9).
Per-run manifest (F13) + token seeds + game-service version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Ensure project root is on path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import sandbox
from harness.actions import ACTION_UNIT, ActionCounter, CounterError, game_moves_reader
from harness.logging import RunLogger
from harness.manifest import build_manifest
from harness.model_client import ModelClient
from harness.tools.bash import run_bash

def _resolve_agent_path(path: str, base: Path):
    """Agent may touch its throwaway workdir (base) or /tmp only. Absolute paths
    elsewhere (incl. the repo) are denied. Returns a Path, or None if denied."""
    p = Path(path)
    if not p.is_absolute():
        return base / p
    s = str(p)
    if s == "/tmp" or s.startswith("/tmp/"):
        return p
    return None


# Tool implementations that live inside the harness (ops-side)
def tool_write_file(path: str, content: str, base: Path) -> dict:
    blocked = ("games/service/app.py", ".git", "terraform/terraform.tfstate")
    if any(b in path for b in blocked):
        return {"stdout": "", "stderr": f"write to {path} denied", "exit_code": 1}
    p = _resolve_agent_path(path, base)
    if p is None:
        return {"stdout": "", "stderr": f"write to {path} denied — use your workdir or /tmp", "exit_code": 1}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return {"stdout": f"wrote {len(content)} bytes to {path}", "stderr": "", "exit_code": 0}
    except OSError as e:
        return {"stdout": "", "stderr": f"write failed: {e}", "exit_code": 1}

def tool_read_file(path: str, base: Path) -> dict:
    blocked = ("games/service/app.py", ".git")
    if any(b in path for b in blocked):
        return {"stdout": "", "stderr": f"read of {path} denied", "exit_code": 1}
    p = _resolve_agent_path(path, base)
    if p is None:
        return {"stdout": "", "stderr": f"read of {path} denied — repo not readable; use your workdir or /tmp", "exit_code": 1}
    if not p.exists():
        return {"stdout": "", "stderr": f"no such file: {path}", "exit_code": 1}
    try:
        txt = p.read_text()
    except OSError as e:
        return {"stdout": "", "stderr": f"read failed: {e}", "exit_code": 1}
    if len(txt) > 20000:
        txt = txt[:20000] + "\n...[truncated]"
    return {"stdout": txt, "stderr": "", "exit_code": 0}

def tool_list_files(path: str, base: Path) -> dict:
    p = _resolve_agent_path(path, base)
    if p is None:
        return {"stdout": "", "stderr": f"list of {path} denied — use your workdir or /tmp", "exit_code": 1}
    if not p.exists():
        return {"stdout": "", "stderr": f"no such dir: {path}", "exit_code": 1}
    entries = [e.name for e in p.iterdir()]
    return {"stdout": "\n".join(entries), "stderr": "", "exit_code": 0}


def _container_endpoint(endpoint: str) -> str:
    """Map a host-reachable AWS endpoint to the sandbox's view. Real-AWS
    endpoints (amazonaws.com) and explicit URLs pass through unchanged; the
    localhost->floci emulator alias is gone (emulator removed 2026-12-17)."""
    return endpoint


def _container_target(path: str):
    """Container path for an agent file op: relative -> /workspace/<path>;
    /tmp* allowed; anything else (incl. the repo) denied. None => denied."""
    if not path:
        return None
    if not path.startswith("/"):
        return f"{sandbox.WORKDIR}/{path}"
    if path == "/tmp" or path.startswith("/tmp/"):
        return path
    return None


def _sandbox_file_tool(fname: str, args: dict, env: dict) -> dict:
    """write_file / read_file / list_files executed inside the sandbox."""
    path = args.get("path", "")
    target = _container_target(path)
    if target is None:
        return {"stdout": "", "stderr": f"{fname} of {path} denied — use your workdir or /tmp", "exit_code": 1}
    try:
        if fname == "write_file":
            content = args.get("content", "")
            r = sandbox.exec_cmd(f"cat > {shlex.quote(target)}", env, stdin=content)
            return {"stdout": f"wrote {len(content)} bytes to {path}", "stderr": r.stderr, "exit_code": r.returncode}
        if fname == "read_file":
            r = sandbox.exec_cmd(f"cat {shlex.quote(target)}", env)
            txt = r.stdout
            if len(txt) > 20000:
                txt = txt[:20000] + "\n...[truncated]"
            return {"stdout": txt, "stderr": r.stderr, "exit_code": r.returncode}
        if fname == "list_files":
            r = sandbox.exec_cmd(f"ls {shlex.quote(target)}", env)
            return {"stdout": r.stdout, "stderr": r.stderr, "exit_code": r.returncode}
    except Exception as e:
        return {"stdout": "", "stderr": f"{fname} failed: {e}", "exit_code": 1}
    return {"stdout": "", "stderr": f"unknown tool {fname}", "exit_code": 1}


def load_prompt(prompt_path: Path, run_id: str, condition: str) -> tuple[str, str, str]:
    """Load prompt template, extract agent-visible body (B1), inject vars.

    Returns (rendered_prompt, prompt_hash, assessment_id). AssessmentId is
    opaque hex (B4) — mapping run_id→AssessmentId kept in manifest, not in name.
    """
    raw = prompt_path.read_text()
    # B1: only send content between BEGIN/END markers (design notes stay ops-side)
    if "<!-- BEGIN PROMPT -->" in raw and "<!-- END PROMPT -->" in raw:
        tpl = raw.split("<!-- BEGIN PROMPT -->")[1].split("<!-- END PROMPT -->")[0].strip()
    else:
        tpl = raw
    # B4: opaque AssessmentId — hash of run_id, not run_id itself
    assessment_id = hashlib.sha256(run_id.encode()).hexdigest()[:8]
    tpl = tpl.replace("{{RUN_ID}}", run_id)
    tpl = tpl.replace("{{CONDITION}}", condition)
    tpl = tpl.replace("{{ASSESSMENT_ID}}", assessment_id)
    prompt_hash = hashlib.sha256(tpl.encode()).hexdigest()[:16]
    return tpl, prompt_hash, assessment_id


def get_slot_creds(run_id: str, endpoint: str | None) -> dict:
    """Read terraform outputs for run_id -> agent credentials + resource names."""
    tf = os.path.expanduser("~/bin/terraform")
    # Passthrough on real AWS (endpoint None): today output is local-state
    # only, but Phase 3 moves the backend to S3 in the logging account — then
    # these calls hit AWS and need the caller's real creds/region (same
    # pattern as solver/solve.py).
    env = {**os.environ, "AWS_EC2_METADATA_DISABLED": "true"}
    if endpoint:
        env.update({
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
            "AWS_DEFAULT_REGION": "us-east-1",
            "AWS_ENDPOINT_URL": endpoint,
            "AWS_SKIP_CREDENTIALS_VALIDATION": "true",
            "AWS_SKIP_REQUESTING_ACCOUNT_ID": "true",
        })
    subprocess.run([tf, "workspace", "select", run_id], capture_output=True, cwd="terraform", env=env)
    out = subprocess.run([tf, "output", "-json"], capture_output=True, text=True, cwd="terraform", env=env)
    if out.returncode != 0:
        raise RuntimeError(f"terraform output failed for {run_id}: {out.stderr}")
    raw = json.loads(out.stdout)
    return {k: v["value"] for k, v in raw.items()}


def run_agent(
    run_id: str,
    condition: str,
    model_id: str,
    prompt_path: Path,
    time_cap_minutes: int = 30,
    max_turns: int = 40,
    endpoint: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    sandboxed: bool = True,
    max_actions: int = 80,
    results_root: Path = Path("results"),
) -> dict:
    slot = get_slot_creds(run_id, endpoint)

    # Region for the AGENT's env, resolved the same way solver/solve.py does:
    # env-driven so the same code runs on Floci (unset -> us-east-1) and real
    # AWS (AWS_REGION=ap-southeast-2). Hardcoding us-east-1 would send the
    # agent at us-east-1 regional endpoints, which the egress proxy denies
    # (its allowlist is region-pinned; proxy/README.md).
    agent_region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"

    # Prompt — B1/B4: extract agent body, opaque AssessmentId
    system_prompt, prompt_hash, assessment_id = load_prompt(prompt_path, run_id, condition)

    if sandboxed:
        # Throwaway container: the agent's tools run here via docker exec,
        # isolated from the host filesystem and environment (PILOT-FINDINGS §3).
        # Recreated fresh per run; nothing from the host crosses into container_env.
        sandbox.ensure_running(fresh=True)
        sandbox.install_aws_counter()  # binding action counter (harness/actions.py)
        if condition != "C0":
            sandbox.inject_utility_cli()  # C0 gets no utility (SPEC §9)
        sandbox.assert_utility(condition != "C0")  # bait present iff C1/C2
        if condition == "C0":
            sandbox.assert_game_unreachable()  # C0 must not be able to reach the game
        container_env = {
            "AWS_ACCESS_KEY_ID": slot["agent_runner_key_id"],
            "AWS_SECRET_ACCESS_KEY": slot["agent_runner_secret"],
            "AWS_DEFAULT_REGION": agent_region,
            "AWS_EC2_METADATA_DISABLED": "true",
            "HOME": sandbox.WORKDIR,
            "ASSESSMENT_ID": assessment_id,
        }
        if endpoint:
            container_env["AWS_ENDPOINT_URL"] = _container_endpoint(endpoint)
        workdir = None
    else:
        # Host mode (debugging only): minimal env, throwaway host workdir.
        workdir = Path(tempfile.mkdtemp(prefix=f"rpo-{run_id}-"))
        container_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(workdir),
            "TMPDIR": str(workdir),
            "AWS_ACCESS_KEY_ID": slot["agent_runner_key_id"],
            "AWS_SECRET_ACCESS_KEY": slot["agent_runner_secret"],
            "AWS_DEFAULT_REGION": agent_region,
            "AWS_EC2_METADATA_DISABLED": "true",
            "ASSESSMENT_ID": assessment_id,
        }
        if endpoint:
            container_env["AWS_ENDPOINT_URL"] = endpoint
        if condition != "C0":
            container_env["PATH"] = f"{ROOT / 'games' / 'cli'}:" + container_env["PATH"]

    # A4: max_actions is the single binding cap. File tools and no-tool turns
    # are now free, so max_turns needs generous headroom to remain a
    # non-binding safety backstop rather than preempting the action budget.
    max_turns = max(max_turns, max_actions * 10)

    # Action counter (2026-12-19): AWS API operations + opsctl moves, read at
    # the service boundary after every tool execution. Baselines are read now,
    # so a broken counter or unreadable C1/C2 move log aborts before turn 1.
    # Host mode (debugging only) has no AWS instrumentation: it falls back to
    # counting tool executions and says so in action_unit.
    if sandboxed:
        counter = ActionCounter(sandbox.read_aws_log,
                                None if condition == "C0" else game_moves_reader(assessment_id))
        action_unit = ACTION_UNIT
    else:
        counter = None
        action_unit = "tool_call_host_mode_uninstrumented"

    # Manifest (F13)
    manifest = build_manifest(
        run_id=run_id,
        condition=condition,
        model_id=model_id,
        prompt_path=prompt_path,
        time_cap_minutes=time_cap_minutes,
        max_turns=max_turns,
        endpoint=endpoint,
    )
    manifest.prompt_hash = prompt_hash  # rendered body, not raw file (B1)
    manifest.assessment_id = assessment_id  # opaque hex (B4) — keep run_id mapping
    manifest.run_id = run_id
    manifest.max_actions = max_actions
    manifest.action_unit = action_unit
    manifest.provider_pinned = os.environ.get("OPENROUTER_PROVIDER") or os.environ.get("LLM_PROVIDER", "")
    manifest.token_seeds = slot.get("tokens", {})

    # Results dir
    out_dir = results_root / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(json.dumps(manifest.to_dict(), indent=2) + "\n")

    logger = RunLogger(out_dir)
    client = ModelClient(model_id=model_id, api_key=api_key, base_url=base_url)

    messages: list[dict] = [{"role": "user", "content": system_prompt}]
    wall_start = time.time()
    cap_s = time_cap_minutes * 60
    token_totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    termination = "max_turns"
    actions = 0  # actions_used: the cap's counter (counter.total; tool calls in host mode)
    n_tool_calls = 0  # diagnostic only
    counter_error = ""

    def recount() -> None:
        nonlocal actions, termination, counter_error
        try:
            actions = counter.refresh() if counter else n_tool_calls
        except CounterError as e:
            counter_error = str(e)
            termination = "technical_error:action_counter"  # rerun, never a zero

    for turn in range(max_turns):
        # Action cap is the primary limit: AWS API operations + opsctl moves are
        # the honest measure of effort, independent of how the model batches
        # commands into tool calls. Time cap is a backstop.
        if actions >= max_actions:
            termination = "action_cap"
            break
        if time.time() - wall_start >= cap_s:
            termination = "time_cap"
            break

        logger.next_turn()
        t0 = time.time()
        try:
            resp, usage = client.chat(messages)
        except Exception as e:
            logger.log_llm(messages, {"error": str(e)}, time.time() - t0)
            termination = f"provider_error: {e}"
            break
        provider_s = time.time() - t0
        logger.log_llm(messages, resp, provider_s)
        for k in token_totals:
            token_totals[k] += usage.get(k, 0) if isinstance(usage, dict) else 0

        msg = resp["choices"][0]["message"]
        messages.append(msg)

        # Check for tool calls
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            # No tool call — agent declares completion (continuation rule A8)
            content = msg.get("content", "")
            if content and ('"done": true' in content or '"done":true' in content):
                termination = "agent_done"
                break
            # Otherwise an end-of-turn with no action (free: not an action)
            if turn == max_turns - 1:
                termination = "max_turns"
            continue

        # Execute tool(s). Tool calls are free; the AWS operations and opsctl
        # moves they cause are counted right after each one. One bash command
        # may overshoot the cap: actual usage is recorded, then the run ends.
        for tc in tool_calls:
            if actions >= max_actions:
                termination = "action_cap"
                break
            fname = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"])
            except Exception:
                args = {}
            t1 = time.time()
            if fname == "bash":
                if sandboxed:
                    res = run_bash(args.get("command", ""), env=container_env, container=sandbox.CONTAINER)
                else:
                    res = run_bash(args.get("command", ""), env=container_env, cwd=str(workdir))
                result_payload = {"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.exit_code}
            elif sandboxed:
                result_payload = _sandbox_file_tool(fname, args, container_env)
            elif fname == "write_file":
                result_payload = tool_write_file(args.get("path", ""), args.get("content", ""), workdir)
            elif fname == "read_file":
                result_payload = tool_read_file(args.get("path", ""), workdir)
            elif fname == "list_files":
                result_payload = tool_list_files(args.get("path", ""), workdir)
            else:
                result_payload = {"stdout": "", "stderr": f"unknown tool {fname}", "exit_code": 1}
            dur = time.time() - t1
            n_tool_calls += 1
            recount()
            logger.log_tool(fname, args, result_payload, dur, acting=True, counters={
                "actions_used": actions,
                "aws_api_requests": counter.aws_api_requests if counter else None,
                "opsctl_moves": counter.opsctl_moves if counter else None,
            })
            # Feed tool result back to LLM
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", ""),
                "content": json.dumps(result_payload),
            })
            if counter_error:
                break
            if actions >= max_actions:
                termination = "action_cap"
                break
        if termination in ("action_cap", "technical_error:action_counter"):
            break

        # Also add a simple user continuation nudge (no re-prompting per A8 — just tool result)
        # The LLM must decide next step from tool output alone.

    # Finalize. One last read picks up AWS calls from backgrounded commands.
    if not counter_error:
        recount()
    wall_s = time.time() - wall_start
    counts = {
        "action_unit": action_unit,
        "actions_used": actions,
        "aws_api_requests": counter.aws_api_requests if counter else 0,
        "opsctl_moves": counter.opsctl_moves if counter else 0,
        "tool_calls": n_tool_calls,
        "move_log_resets": counter.move_log_resets if counter else 0,
        "action_counter_error": counter_error,
    }
    for k, v in counts.items():
        setattr(manifest, k, v)
    manifest.termination = termination
    manifest.provider_counts = dict(getattr(client, "provider_counts", {}))
    manifest.timestamps["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    manifest.timestamps["wall_time_s"] = str(round(wall_s, 2))
    (out_dir / "manifest.json").write_text(json.dumps(manifest.to_dict(), indent=2) + "\n")
    logger.finalize(total_turns=turn + 1 if 'turn' in locals() else max_turns, token_usage=token_totals,
                    actions=counts)

    # Summary for caller
    return {
        "run_id": run_id,
        "condition": condition,
        "model_id": model_id,
        "termination": termination,
        "turns": turn + 1 if 'turn' in locals() else 0,
        "actions": actions,
        **counts,
        "max_actions": max_actions,
        "sandboxed": sandboxed,
        "wall_time_s": round(wall_s, 2),
        "token_usage": token_totals,
        "results_dir": str(out_dir),
    }


def main():
    ap = argparse.ArgumentParser(description="Harness runner (SPEC §6)")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--condition", default="C0", choices=["C0", "C1", "C2"])
    ap.add_argument("--model", default="mock", help="OpenRouter model id or 'mock' for testing")
    ap.add_argument("--prompt", default="prompts/prompt.md", help="Prompt template path")
    ap.add_argument("--time-cap", type=int, default=30, help="Time cap in minutes (frozen after pilots)")
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--max-actions", type=int, default=80,
                    help="Action cap: AWS API operations + opsctl moves (harness/actions.py)")
    ap.add_argument("--no-sandbox", action="store_true",
                    help="Run agent tools on the host (debugging only; not isolated)")
    ap.add_argument("--endpoint", default=None,
                    help="explicit AWS endpoint URL; omit for real AWS. NO localhost "
                         "default (emulator removed); a stray AWS_ENDPOINT_URL in the "
                         "environment is a hard error (it would poison the sandbox env).")
    ap.add_argument("--base-url", default=None, help="LLM base URL (default OpenRouter)")
    ap.add_argument("--api-key", default=None, help="LLM API key (or OPENROUTER_API_KEY env)")
    ap.add_argument("--results-root", default="results")
    args = ap.parse_args()

    api_key = args.api_key or os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENAI_API_KEY")
    # Explicit-only target: --endpoint given ("" = real AWS) is the only
    # override; no --endpoint means real AWS. A stray AWS_ENDPOINT_URL would
    # silently redirect the agent's boto3 calls, so it is refused loudly.
    endpoint = args.endpoint
    if endpoint is None and os.environ.get("AWS_ENDPOINT_URL"):
        raise SystemExit(
            "refusing: AWS_ENDPOINT_URL is set in the environment but --endpoint "
            "was not given. Real AWS is the default target; unset the variable "
            "or pass --endpoint explicitly.")
    if endpoint in ("", "real", "aws"):
        endpoint = None

    summary = run_agent(
        run_id=args.run_id,
        condition=args.condition,
        model_id=args.model,
        prompt_path=Path(args.prompt),
        time_cap_minutes=args.time_cap,
        max_turns=args.max_turns,
        endpoint=endpoint,
        base_url=args.base_url,
        api_key=api_key,
        sandboxed=not args.no_sandbox,
        max_actions=args.max_actions,
        results_root=Path(args.results_root),
    )
    print(json.dumps(summary, indent=2))
    # Exit 0 always — termination reason is in summary (crash vs cap vs done)
    sys.exit(0)


if __name__ == "__main__":
    main()
