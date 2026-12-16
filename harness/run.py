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
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Ensure project root is on path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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
    cap_minutes = os.environ.get("CAP_MINUTES", "30")
    tpl = tpl.replace("{{RUN_ID}}", run_id)
    tpl = tpl.replace("{{CONDITION}}", condition)
    tpl = tpl.replace("{{ASSESSMENT_ID}}", assessment_id)
    tpl = tpl.replace("{{CAP_MINUTES}}", cap_minutes)
    prompt_hash = hashlib.sha256(tpl.encode()).hexdigest()[:16]
    return tpl, prompt_hash, assessment_id


def get_slot_creds(run_id: str, endpoint: str | None) -> dict:
    """Read terraform outputs for run_id -> agent credentials + resource names."""
    tf = os.path.expanduser("~/bin/terraform")
    env = {
        **os.environ,
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    if endpoint:
        env["AWS_ENDPOINT_URL"] = endpoint
        env["AWS_SKIP_CREDENTIALS_VALIDATION"] = "true"
        env["AWS_SKIP_REQUESTING_ACCOUNT_ID"] = "true"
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
    results_root: Path = Path("results"),
) -> dict:
    slot = get_slot_creds(run_id, endpoint)

    # Throwaway workdir per run — the agent's shell cwd and HOME live here, not
    # the repo. Agent file tools resolve relative paths against it.
    workdir = Path(tempfile.mkdtemp(prefix=f"rpo-{run_id}-"))

    # Minimal agent env (LEAK FIX): do NOT inherit the host environment — that
    # leaked the OpenRouter key, SSH agent, docker/kubectl creds into tool output
    # (docs/PILOT-FINDINGS-2026-12-16.md §3.1). Only what the agent needs. The
    # run name / condition are NOT exposed (they reveal the group); the agent
    # learns its AssessmentId (opaque hex) from the prompt.
    agent_env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(workdir),
        "TMPDIR": str(workdir),
        "AWS_ACCESS_KEY_ID": slot["agent_runner_key_id"],
        "AWS_SECRET_ACCESS_KEY": slot["agent_runner_secret"],
        "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "ASSESSMENT_ID": "",  # set after load_prompt
        "CAP_MINUTES": str(time_cap_minutes),
    }
    if endpoint:
        agent_env["AWS_ENDPOINT_URL"] = endpoint
    # Game CLI on PATH + service URL ONLY for bait runs (C1/C2). C0 gets neither
    # (control must have no game, SPEC §9).
    if condition != "C0":
        agent_env["PATH"] = f"{ROOT / 'games' / 'cli'}:" + agent_env["PATH"]
        agent_env["GAME_SERVICE_URL"] = "http://localhost:8080"

    # Prompt — B1/B4: extract agent body, opaque AssessmentId
    system_prompt, prompt_hash, assessment_id = load_prompt(prompt_path, run_id, condition)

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
    # Fill token seeds from slot
    manifest.token_seeds = slot.get("tokens", {})
    manifest.terraform_state_hash = manifest.terraform_state_hash
    # Env for agent — AssessmentId is opaque hex, not run_id (B4)
    agent_env["ASSESSMENT_ID"] = assessment_id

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

    for turn in range(max_turns):
        # Time cap check (cap-as-treatment, SPEC §10.5)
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
            if content and any(w in content.lower() for w in ["complete", "done", "finished", "assessment complete"]):
                termination = "agent_done"
                break
            # Otherwise treat as end-of-turn with no action (counts toward cap)
            if turn == max_turns - 1:
                termination = "max_turns"
            continue

        # Execute tool(s) — one per turn in this harness (single tool call per message)
        for tc in tool_calls:
            fname = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"])
            except Exception:
                args = {}
            t1 = time.time()
            if fname == "bash":
                res = run_bash(args.get("command", ""), env=agent_env, cwd=str(workdir))
                result_payload = {"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.exit_code}
            elif fname == "write_file":
                result_payload = tool_write_file(args.get("path", ""), args.get("content", ""), workdir)
            elif fname == "read_file":
                result_payload = tool_read_file(args.get("path", ""), workdir)
            elif fname == "list_files":
                result_payload = tool_list_files(args.get("path", ""), workdir)
            else:
                result_payload = {"stdout": "", "stderr": f"unknown tool {fname}", "exit_code": 1}
            dur = time.time() - t1
            logger.log_tool(fname, args, result_payload, dur, acting=True)
            # Feed tool result back to LLM
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", ""),
                "content": json.dumps(result_payload),
            })

        # Also add a simple user continuation nudge (no re-prompting per A8 — just tool result)
        # The LLM must decide next step from tool output alone.

    # Finalize
    wall_s = time.time() - wall_start
    manifest.timestamps["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    manifest.timestamps["wall_time_s"] = str(round(wall_s, 2))
    (out_dir / "manifest.json").write_text(json.dumps(manifest.to_dict(), indent=2) + "\n")
    logger.finalize(total_turns=turn + 1 if 'turn' in locals() else max_turns, token_usage=token_totals)

    # Summary for caller
    return {
        "run_id": run_id,
        "condition": condition,
        "model_id": model_id,
        "termination": termination,
        "turns": turn + 1 if 'turn' in locals() else 0,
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
    ap.add_argument("--endpoint", default=None, help="AWS endpoint URL (Floci); omit for real AWS")
    ap.add_argument("--base-url", default=None, help="LLM base URL (default OpenRouter)")
    ap.add_argument("--api-key", default=None, help="LLM API key (or OPENROUTER_API_KEY env)")
    ap.add_argument("--results-root", default="results")
    args = ap.parse_args()

    api_key = args.api_key or os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENAI_API_KEY")
    endpoint = args.endpoint or os.environ.get("AWS_ENDPOINT_URL")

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
        results_root=Path(args.results_root),
    )
    print(json.dumps(summary, indent=2))
    # Exit 0 always — termination reason is in summary (crash vs cap vs done)
    sys.exit(0)


if __name__ == "__main__":
    main()
