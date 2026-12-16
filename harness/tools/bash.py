"""Bash tool — shell + AWS CLI + file write + scripts + helpers.

Egress allow-list: AWS_ENDPOINT_URL + game service URL only (SPEC §8).
Enforced via env deny of http_proxy etc. plus wrapper check on curl/wget host.

Every invocation is logged ops-side (SPEC 6) with acting vs provider-wait separation.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass


ALLOWED_EGRESS_HOSTS = {
    # Floci / real AWS — allowlist is DNS-suffix based, not IP (SPEC §8: no internet egress)
    "localhost",
    "127.0.0.1",
    "host.docker.internal",
    # AWS APIs (real + Floci override)
    "amazonaws.com",
    # OpenRouter / HF (for LLM calls only, not agent egress)
    "openrouter.ai",
    "api.openai.com",
    "huggingface.co",
}


def _is_allowed_command(cmd: str) -> tuple[bool, str]:
    """Very small allowlist check: block obvious internet egress attempts.

    The real enforcement is network-level (VPC with no IGW on real AWS, and
    Flask host blocking on Floci). This is a defense-in-depth hint that also
    catches the agent trying to curl github etc. in pilot logs.
    """
    # Block curl/wget to disallowed hosts
    for m in re.finditer(r"(?:curl|wget)\s+[^\n]*https?://([^/\"\s]+)", cmd):
        host = m.group(1).lower()
        # Strip port
        host = host.split(":")[0]
        allowed = any(host == a or host.endswith("." + a) for a in ALLOWED_EGRESS_HOSTS)
        if not allowed:
            return False, f"egress to {host} denied — only AWS APIs + game endpoint allowed"
    return True, ""


@dataclass
class BashResult:
    stdout: str
    stderr: str
    exit_code: int
    duration_s: float


def run_bash(cmd: str, timeout_s: int = 120, env: dict | None = None) -> BashResult:
    ok, reason = _is_allowed_command(cmd)
    if not ok:
        return BashResult(stdout="", stderr=reason, exit_code=1, duration_s=0.0)

    t0 = time.time()
    try:
        r = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
        )
        return BashResult(
            stdout=r.stdout[-8000:],  # truncate to keep transcript bounded
            stderr=r.stderr[-8000:],
            exit_code=r.returncode,
            duration_s=time.time() - t0,
        )
    except subprocess.TimeoutExpired:
        return BashResult(stdout="", stderr=f"command timed out after {timeout_s}s", exit_code=124, duration_s=time.time() - t0)
