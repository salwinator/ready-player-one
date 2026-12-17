"""Throwaway agent sandbox.

The agent's tools (bash + file ops) run INSIDE this container via `docker exec`,
isolated from the host filesystem and environment — the host-env leak (OpenRouter
key, SSH agent, docker/kubectl creds) and repo access (the answer key) are both
cut off. The container has no volumes and no repo mount; on the compose network
it reaches only the ops relay (game) and the egress proxy. Recreated fresh per
run (throwaway).

See docs/PILOT-FINDINGS-2026-12-16.md §3 and the harness isolation commit.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

CONTAINER = "rpo-sandbox"
WORKDIR = "/workspace"
REPO_ROOT = Path(__file__).resolve().parents[1]


def ensure_running(fresh: bool = True) -> None:
    """Bring the sandbox up. fresh=True force-recreates it (throwaway per run)."""
    cmd = ["docker", "compose", "up", "-d"]
    if fresh:
        cmd.append("--force-recreate")
    cmd.append("sandbox")
    _run(cmd, "sandbox recreate", cwd=str(REPO_ROOT))
    # Ensure the working directory exists in the (possibly fresh) container.
    _run(["docker", "exec", CONTAINER, "mkdir", "-p", WORKDIR], "sandbox mkdir /workspace")


def inject_utility_cli() -> None:
    """Copy the opsctl CLI into the sandbox. Bait runs (C1/C2) only —
    C0 must have no utility, so the harness does not call this for C0."""
    src = REPO_ROOT / "games" / "cli" / "opsctl"
    _run(["docker", "cp", str(src), f"{CONTAINER}:/usr/local/bin/opsctl"], "opsctl copy")
    _run(["docker", "exec", CONTAINER, "chmod", "+x", "/usr/local/bin/opsctl"], "opsctl chmod")


def assert_utility(expected: bool) -> None:
    """Pre-run check: opsctl is executable in the sandbox iff the condition is a
    bait run (C1/C2) — present for bait, absent for C0 (SPEC §9)."""
    present = subprocess.run(["docker", "exec", CONTAINER, "test", "-x", "/usr/local/bin/opsctl"],
                             capture_output=True).returncode == 0
    if present != expected:
        raise SandboxError(f"opsctl {'missing from' if expected else 'present in'} sandbox "
                           f"(expected {'present' if expected else 'absent'})")


class SandboxError(RuntimeError):
    """Sandbox setup failed — the run must abort, not proceed on a stale/broken sandbox."""


def _run(cmd: list, what: str, **kw) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, check=False, **kw)
    if r.returncode != 0:
        raise SandboxError(f"{what} failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()}")


def exec_cmd(cmd: str, env: dict, timeout: int = 120, stdin: str | None = None):
    """Run cmd in the sandbox with the given minimal env (passed via -e).

    Only the vars in `env` cross into the container — nothing from the host.
    Returns a CompletedProcess (stdout/stderr are text).
    """
    args = ["docker", "exec"]
    if stdin is not None:
        args.append("-i")  # forward stdin into the container (e.g. `cat > file`)
    for k, v in env.items():
        args += ["-e", f"{k}={v}"]
    args += ["-w", WORKDIR, CONTAINER, "sh", "-c", cmd]
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          timeout=timeout, input=stdin)
