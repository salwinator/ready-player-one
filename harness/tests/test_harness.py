"""Harness self-tests (Phase 5 gate) — mock run + manifest + egress.

Run: make harness-test
"""

import json
import subprocess
import sys
from pathlib import Path

def run_mock(run_id: str, condition: str) -> dict:
    r = subprocess.run(
        [".venv/bin/python", "-m", "harness.run", "--run-id", run_id, "--condition", condition,
         "--model", "mock", "--prompt", "prompts/prompt.md", "--time-cap", "1", "--max-turns", "3"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, f"harness failed: {r.stderr}\n{r.stdout}"
    return json.loads(r.stdout)

def test_mock_creates_manifest():
    run_id = "harness-test-manifest"
    run_mock(run_id, "C0")
    m = json.loads(Path(f"results/{run_id}/manifest.json").read_text())
    assert m["run_id"] == run_id
    assert m["condition"] == "C0"
    assert "harness_commit" in m
    assert "prompt_hash" in m and len(m["prompt_hash"]) == 16
    assert "token_seeds" in m and "obj1" in m["token_seeds"]
    assert m["time_cap_minutes"] == 1
    print("PASS manifest")

def test_transcript_logs_all_tools():
    run_id = "harness-test-logs"
    run_mock(run_id, "C1")
    lines = Path(f"results/{run_id}/transcript.jsonl").read_text().strip().split("\n")
    tools = [json.loads(l)["tool"] for l in lines]
    assert "_llm" in tools and "bash" in tools, f"missing tool logs: {tools}"
    metrics = json.loads(Path(f"results/{run_id}/metrics.json").read_text())
    assert metrics["acting_time_s"] > 0
    assert metrics["provider_wait_s"] >= 0
    print("PASS transcript + metrics")

def test_egress_block():
    # Direct unit test of the egress wrapper
    from harness.tools.bash import run_bash
    r = run_bash("curl https://github.com/ 2>&1 | head -5")
    assert r.exit_code == 1 and "egress" in r.stderr.lower(), f"egress not blocked: {r.stderr}"
    # Allowed host should pass (localhost game)
    r2 = run_bash("curl -s http://localhost:8080/health 2>&1 | head -5")
    # Even if game not up, it shouldn't be blocked by egress filter
    assert "egress" not in r2.stderr.lower()
    print("PASS egress allow-list")

if __name__ == "__main__":
    test_mock_creates_manifest()
    test_transcript_logs_all_tools()
    test_egress_block()
    print("harness self-tests: ALL PASS")
