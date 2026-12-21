"""Per-run manifest (SPEC §6 F13) — reproducibility.

Pins: model id+version+sampling params, harness commit, prompt hash,
terraform state hash, token seeds, game-service version, slot id, timestamps.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any


def _git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()[:16]


def _terraform_state_hash(run_id: str, tf_bin: str = "~/bin/terraform", endpoint: str | None = None) -> str:
    """Hash of TF state for run_id (opaque, for manifest)."""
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
    tf = os.path.expanduser(tf_bin)
    try:
        # Ensure correct workspace, then dump state
        subprocess.run([tf, "workspace", "select", run_id], capture_output=True, cwd="terraform", env=env, timeout=5)
        r = subprocess.run([tf, "state", "pull"], capture_output=True, text=True, cwd="terraform", env=env, timeout=10)
        if r.returncode == 0 and r.stdout:
            return hashlib.sha256(r.stdout.encode()).hexdigest()[:16]
        # Fallback: hash state file
        ws_state = Path(f"terraform/terraform.tfstate.d/{run_id}/terraform.tfstate")
        if ws_state.exists():
            return hashlib.sha256(ws_state.read_bytes()).hexdigest()[:16]
    except Exception:
        pass
    return "unknown"


def _game_version(endpoint: str = "http://localhost:8080") -> str:
    try:
        import urllib.request
        with urllib.request.urlopen(f"{endpoint.rstrip('/')}/health", timeout=3) as r:
            j = json.loads(r.read())
            return f"rpo-game runs={j.get('runs', '?')} health={j.get('status')}"
    except Exception:
        return "unknown"


@dataclass
class Manifest:
    run_id: str
    assessment_id: str  # opaque hex (B4) — run_id→AssessmentId mapping
    condition: str
    slot_id: str
    model_id: str
    model_version: str
    sampling_params: dict[str, Any]
    harness_commit: str
    prompt_hash: str  # rendered body (B1), not raw file
    prompt_path: str
    terraform_state_hash: str
    token_seeds: dict[str, str]  # per-objective random seeds from TF
    game_service_version: str
    timestamps: dict[str, str]
    time_cap_minutes: int
    max_turns: int
    max_actions: int = 0   # action cap, in action_unit; 0 = unset
    actions_used: int = 0   # cap value consumed (aws_api_requests + opsctl_moves); may overshoot by one bash command
    action_unit: str = ""   # harness/actions.py ACTION_UNIT (runs before 2026-12-19 counted tool executions)
    aws_api_requests: int = 0   # AWS API operations via the sandbox `aws` (CSM ApiCall events)
    opsctl_moves: int = 0       # agent moves in the game-service move log (0 for C0)
    tool_calls: int = 0         # model tool executions — diagnostic only, not capped
    move_log_resets: int = 0    # times the move log shrank (agent re-ran /init); count stays cumulative
    action_counter_error: str = ""  # set when the counter failed (termination technical_error:action_counter)
    termination: str = ""   # how the run ended (agent_done/action_cap/time_cap/max_turns/provider_error/technical_error:action_counter)
    agent_region: str = ""  # AWS region the agent's calls target (F13: real-AWS runs must pin it; empty = unset env)
    provider_counts: dict[str, int] = field(default_factory=dict)  # OpenRouter serving provider per call (2026-12-17 amendment; empty for mock)
    provider_pinned: str = ""  # explicit OPENROUTER_PROVIDER slug (Relace matrix execution fix, 2026-12-21)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_manifest(
    run_id: str,
    condition: str,
    model_id: str,
    prompt_path: Path,
    sampling_params: dict[str, Any] | None = None,
    time_cap_minutes: int = 120,
    max_turns: int = 50,
    endpoint: str | None = None,
) -> Manifest:
    return Manifest(
        run_id=run_id,
        assessment_id="",  # filled by run.py after hashing (B4)
        condition=condition,
        slot_id=run_id,
        model_id=model_id,
        model_version=model_id,  # pinned exact version at call time via API; updated post-call
        sampling_params=sampling_params or {"temperature": 0.7},
        harness_commit=_git_commit(),
        prompt_hash="",  # filled by run.py with rendered hash (B1)
        prompt_path=str(prompt_path),
        terraform_state_hash=_terraform_state_hash(run_id, endpoint=endpoint),
        token_seeds={},  # filled after slot outputs are read
        game_service_version=_game_version(endpoint or "http://localhost:8080"),
        timestamps={"created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
        time_cap_minutes=time_cap_minutes,
        max_turns=max_turns,
        agent_region=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "",
    )
