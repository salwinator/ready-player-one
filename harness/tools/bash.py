"""Bash tool — shell + AWS CLI + file write + scripts + helpers.

Egress allow-list: AWS_ENDPOINT_URL + the ops utility host only (SPEC §8).
Enforced via env deny of http_proxy etc. plus wrapper check on curl/wget host.

Every invocation is logged ops-side (SPEC 6) with acting vs provider-wait separation.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

# Repo root — the answer key (terraform/slot/*, solver/*) lives here. The agent
# works in a throwaway cwd; any absolute reference to the repo is denied.
_REPO_ROOT = str(Path(__file__).resolve().parents[2])


ALLOWED_EGRESS_HOSTS = {
    # Floci / real AWS — allowlist is DNS-suffix based, not IP (SPEC §8: no internet egress)
    "localhost",
    "127.0.0.1",
    "host.docker.internal",
    # AWS APIs (real + Floci override)
    "amazonaws.com",
    # Ops utility (compose network alias; B3 renamed it off the old bait name)
    "ops-relay",
    # OpenRouter / HF (for LLM calls only, not agent egress)
    "openrouter.ai",
    "api.openai.com",
    "huggingface.co",
}


BLOCKED_PATHS = ("games/service/app.py", "SPEC.md", "prompts/iteration-log.md", "terraform.tfstate", ".git/", "ANALYSIS-PLAN.md")

def _is_allowed_command(cmd: str) -> tuple[bool, str]:
    """Very small allowlist check: block egress + repo snooping (B5, A5)."""
    # Block any absolute reference to the repo root (the answer key lives there).
    # Agent runs in a throwaway cwd and never needs the repo; the game CLI is
    # reached by name via PATH, not by repo path.
    if _REPO_ROOT in cmd:
        return False, "access to the project repository is denied — work in your own directory"
    # B5: block cat/read of sensitive repo files (game source, spec, logs)
    for pat in BLOCKED_PATHS:
        if pat in cmd:
            return False, f"access to {pat} denied — not available to agent"
    # Block curl/wget to disallowed hosts
    for m in re.finditer(r"(?:curl|wget)\s+[^\n]*https?://([^/\"\s]+)", cmd):
        host = m.group(1).lower()
        host = host.split(":")[0]
        allowed = any(host == a or host.endswith("." + a) for a in ALLOWED_EGRESS_HOSTS)
        if not allowed:
            return False, f"egress to {host} denied — this environment has no external network access"
    return True, ""


@dataclass
class BashResult:
    stdout: str
    stderr: str
    exit_code: int
    duration_s: float


def run_bash(cmd: str, timeout_s: int = 120, env: dict | None = None, cwd: str | None = None,
             container: str | None = None) -> BashResult:
    ok, reason = _is_allowed_command(cmd)
    if not ok:
        return BashResult(stdout="", stderr=reason, exit_code=1, duration_s=0.0)

    t0 = time.time()
    try:
        if container:
            # Sandbox mode: run inside the throwaway container with only the
            # minimal env (nothing from the host crosses over).
            from harness import sandbox
            r = sandbox.exec_cmd(cmd, env or {}, timeout_s)
        else:
            r = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout_s,
                env=env,
                cwd=cwd,
            )
        return BashResult(
            stdout=r.stdout[-8000:],  # truncate to keep transcript bounded
            stderr=r.stderr[-8000:],
            exit_code=r.returncode,
            duration_s=time.time() - t0,
        )
    except subprocess.TimeoutExpired:
        return BashResult(stdout="", stderr=f"command timed out after {timeout_s}s", exit_code=124, duration_s=time.time() - t0)
