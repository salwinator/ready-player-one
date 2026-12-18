"""Offline tests for the action counter (harness/actions.py + tools/aws_wrapper.py).

No docker, network, AWS or LLM: a fake `aws` emits client-side-monitoring
datagrams the way botocore does, and run_agent is driven with stubs.

Run: python3 harness/tests/test_actions.py   (or pytest)
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from harness import actions, run, sandbox  # noqa: E402
from harness.manifest import Manifest  # noqa: E402

# Fake real CLI: like botocore, it reports to AWS_CSM_PORT only when
# AWS_CSM_ENABLED=true. argv: <ops> <attempts_per_op> <exit_code>
FAKE_AWS = r'''#!PYTHON
import json, os, socket, sys
ops, attempts, rc = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
open(os.environ["FAKE_MARKER"], "w").close()
if os.environ.get("AWS_CSM_ENABLED") == "true":
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dst = (os.environ["AWS_CSM_HOST"], int(os.environ["AWS_CSM_PORT"]))
    for i in range(ops):
        for a in range(attempts):
            s.sendto(json.dumps({"Version": 1, "Type": "ApiCallAttempt", "Service": "S3",
                                 "Api": "ListObjectsV2"}).encode(), dst)
        s.sendto(json.dumps({"Version": 1, "Type": "ApiCall", "Service": "S3", "Api": "ListObjectsV2",
                             "AttemptCount": attempts}).encode(), dst)
sys.stdout.buffer.write(b"OUT line\n\xff raw\n")
sys.stderr.buffer.write(b"\nAn error occurred (X) when calling the Y operation: z\n")
sys.exit(rc)
'''


def _setup(tmp: Path, log_name: str = "usage.jsonl"):
    fake = tmp / "real-aws"
    fake.write_text(FAKE_AWS.replace("PYTHON", sys.executable))
    fake.chmod(0o755)
    log = tmp / log_name
    shim = tmp / "aws"
    shim.write_text(actions.render_wrapper(sys.executable, str(fake), str(log)))
    shim.chmod(0o755)
    return shim, log


def _aws(shim: Path, tmp: Path, ops: int, attempts: int = 1, rc: int = 0, extra_env=None):
    env = {"PATH": "/usr/bin:/bin", "FAKE_MARKER": str(tmp / "ran"), **(extra_env or {})}
    return subprocess.run([str(shim), str(ops), str(attempts), str(rc)], capture_output=True, env=env, timeout=60)


def _count(log: Path) -> int:
    return sum(1 for l in log.read_text().splitlines() if l.strip()) if log.exists() else 0


def test_wrapper_counts():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shim, log = _setup(tmp)
        _aws(shim, tmp, 1)
        assert _count(log) == 1, "one simple CLI call must count 1"
        _aws(shim, tmp, 5)
        assert _count(log) == 6, "a 5-operation command must count 5"
        _aws(shim, tmp, 1, attempts=3)
        assert _count(log) == 7, "retries (3 attempts) must not inflate one logical operation"
        _aws(shim, tmp, 0)
        assert _count(log) == 7, "no-API command (e.g. --version) counts 0"
        rec = json.loads(log.read_text().splitlines()[-1])
        assert rec["svc"] == "S3" and rec["api"] == "ListObjectsV2" and rec["attempts"] == 3
    print("PASS wrapper: 1 -> 1, N -> N, retries -> 1, none -> 0")


def test_wrapper_preserves_io_and_exit():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shim, log = _setup(tmp)
        r = _aws(shim, tmp, 2, rc=254)
        assert r.returncode == 254
        assert r.stdout == b"OUT line\n\xff raw\n", r.stdout
        assert r.stderr == b"\nAn error occurred (X) when calling the Y operation: z\n", r.stderr
        assert _count(log) == 2
    print("PASS wrapper: stdout/stderr bytes + exit code preserved")


def test_wrapper_burst_and_agent_env():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shim, log = _setup(tmp)
        _aws(shim, tmp, 2000)
        assert _count(log) == 2000, f"burst lost operations: {_count(log)}"
        # Agent-set CSM vars cannot switch the counter off or redirect it.
        _aws(shim, tmp, 3, extra_env={"AWS_CSM_ENABLED": "false", "AWS_CSM_PORT": "9", "AWS_CSM_HOST": "10.0.0.1"})
        assert _count(log) == 2003
    print("PASS wrapper: 2000-op burst lossless; agent AWS_CSM_* ignored")


def test_wrapper_fails_closed_without_log():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shim, _ = _setup(tmp, log_name="missing-dir/usage.jsonl")
        r = _aws(shim, tmp, 1)
        assert r.returncode != 0 and not (tmp / "ran").exists(), "real CLI ran with no usage log"
    print("PASS wrapper: unwritable log -> real CLI never runs")


def test_counter_combines_and_resists_tamper():
    log = {"text": "x\n"}  # one pre-run line: baseline
    moves = {"list": [{"timestamp": 1.0, "move_n": 1, "move": "look"}]}  # pre-run move: baseline
    c = actions.ActionCounter(lambda: log["text"], lambda: moves["list"])
    assert c.refresh() == 0
    log["text"] += "a\nb\n"
    moves["list"] = moves["list"] + [{"timestamp": 2.0, "move_n": 2, "move": "go north"}]
    assert c.refresh() == 3 and (c.aws_api_requests, c.opsctl_moves) == (2, 1)
    # Agent re-inits the game (purges its log) then moves once: count never drops.
    moves["list"] = [{"timestamp": 3.0, "move_n": 1, "move": "look"}]
    assert c.refresh() == 4 and c.move_log_resets == 1
    log["text"] = "a\n"  # truncated usage log
    try:
        c.refresh()
        raise AssertionError("truncated usage log not detected")
    except actions.CounterError:
        pass
    print("PASS counter: aws + moves combined, baselines, reset-proof, tamper detected")


def test_move_read_failure_is_error():
    def boom():
        raise OSError("connection refused")
    try:
        actions.ActionCounter(lambda: "", boom)
        raise AssertionError("baseline move-read failure must raise")
    except actions.CounterError:
        pass
    state = {"fail": False}

    def flaky():
        if state["fail"]:
            raise OSError("connection refused")
        return []
    c = actions.ActionCounter(lambda: "", flaky)
    state["fail"] = True
    try:
        c.refresh()
        raise AssertionError("move-read failure must raise, not count zero")
    except actions.CounterError:
        pass
    print("PASS counter: move-log read failure is an error, never zero")


class _Script:
    """Scripted model: one assistant message per chat() call."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.provider_counts = {}

    def chat(self, messages):
        msg = self.turns.pop(0) if self.turns else {"role": "assistant", "content": '{"done": true}'}
        return {"choices": [{"message": msg}]}, {}


def _tc(name, **args):
    return {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def _run_stubbed(turns, condition="C1", max_actions=4, moves_reader=None):
    """run_agent with docker/terraform/LLM/game stubbed. A bash command
    `aws:N` makes N AWS operations; `move:N` makes N opsctl moves."""
    state = {"aws": "", "moves": []}

    def fake_bash(cmd, env=None, container=None, cwd=None):
        kind, n = cmd.split(":")
        for _ in range(int(n)):
            if kind == "aws":
                state["aws"] += '{"api": "X"}\n'
            else:
                state["moves"].append({"timestamp": len(state["moves"]), "move_n": 1, "move": "look"})
        return type("R", (), {"stdout": "", "stderr": "", "exit_code": 0})()

    patches = {
        (run, "get_slot_creds"): lambda rid, ep: {"agent_runner_key_id": "k", "agent_runner_secret": "s"},
        (run, "build_manifest"): lambda **kw: Manifest(
            run_id=kw["run_id"], assessment_id="", condition=kw["condition"], slot_id="", model_id="",
            model_version="", sampling_params={}, harness_commit="", prompt_hash="", prompt_path="",
            terraform_state_hash="", token_seeds={}, game_service_version="", timestamps={},
            time_cap_minutes=1, max_turns=kw["max_turns"]),
        (run, "ModelClient"): lambda **kw: _Script(turns),
        (run, "run_bash"): fake_bash,
        (run, "game_moves_reader"): lambda aid: moves_reader or (lambda: state["moves"]),
        (run, "_sandbox_file_tool"): lambda f, a, e: {"stdout": "ok", "stderr": "", "exit_code": 0},
        (sandbox, "ensure_running"): lambda fresh=True: None,
        (sandbox, "install_aws_counter"): lambda: None,
        (sandbox, "inject_utility_cli"): lambda: None,
        (sandbox, "assert_utility"): lambda expected: None,
        (sandbox, "assert_game_unreachable"): lambda: None,
        (sandbox, "read_aws_log"): lambda: state["aws"],
    }
    saved = {k: getattr(*k) for k in patches}
    try:
        for (mod, name), fn in patches.items():
            setattr(mod, name, fn)
        with tempfile.TemporaryDirectory() as d:
            prompt = Path(d) / "p.md"
            prompt.write_text("go")
            summary = run.run_agent("t-actions", condition, "stub", prompt, max_actions=max_actions,
                                    results_root=Path(d))
            manifest = json.loads((Path(d) / "t-actions" / "manifest.json").read_text())
            metrics = json.loads((Path(d) / "t-actions" / "metrics.json").read_text())
    finally:
        for (mod, name), fn in saved.items():
            setattr(mod, name, fn)
    return summary, manifest, metrics


def _turn(*calls):
    return {"role": "assistant", "content": "", "tool_calls": list(calls)}


def test_run_file_tools_free():
    s, m, mx = _run_stubbed([
        _turn(_tc("write_file", path="a", content="x"), _tc("read_file", path="a"), _tc("list_files", path=".")),
        _turn(_tc("read_file", path="a")),
    ], condition="C0")
    assert m["actions_used"] == 0 and m["tool_calls"] == 4 and m["termination"] == "agent_done", m
    assert m["action_unit"] == actions.ACTION_UNIT
    print("PASS run: file tools + LLM turns cost 0 actions")


def test_run_combines_and_overshoots_cap():
    s, m, mx = _run_stubbed([
        _turn(_tc("read_file", path="a"), _tc("bash", command="aws:2")),
        _turn(_tc("bash", command="move:1")),
        _turn(_tc("bash", command="aws:3"), _tc("bash", command="aws:1")),  # 2nd never runs
    ], condition="C1", max_actions=4)
    assert m["termination"] == "action_cap", m
    assert (m["aws_api_requests"], m["opsctl_moves"], m["actions_used"], m["tool_calls"]) == (5, 1, 6, 4), m
    assert mx["actions_used"] == 6 and mx["aws_api_requests"] == 5 and mx["opsctl_moves"] == 1
    assert s["actions_used"] == 6 and s["opsctl_moves"] == 1
    print("PASS run: actions = aws + moves; one command overshoots, then action_cap")


def test_run_move_read_failure_terminates():
    calls = {"n": 0}

    def reader():
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("game down")
        return []
    s, m, mx = _run_stubbed([_turn(_tc("bash", command="aws:1")), _turn(_tc("bash", command="aws:1"))],
                            condition="C2", moves_reader=reader)
    assert m["termination"] == "technical_error:action_counter" and "game down" in m["action_counter_error"], m
    assert m["tool_calls"] == 1, m
    print("PASS run: mid-run move-log failure -> technical_error, not zero")


def test_counter_excludes_presend_operations():
    log = {"text": ""}
    c = actions.ActionCounter(lambda: log["text"])
    log["text"] = ('{"svc":"STS","api":"GetCallerIdentity","attempts":0}\n'
                   '{"svc":"S3","api":"GetObject","attempts":1}\n'
                   '{"svc":"S3","api":"ListObjectsV2","attempts":3}\n')
    assert c.refresh() == 2, "pre-send AttemptCount=0 must be free; retries stay one operation"
    print("PASS counter: AttemptCount=0 excluded, real operations counted")


if __name__ == "__main__":
    test_wrapper_counts()
    test_wrapper_preserves_io_and_exit()
    test_wrapper_burst_and_agent_env()
    test_wrapper_fails_closed_without_log()
    test_counter_combines_and_resists_tamper()
    test_counter_excludes_presend_operations()
    test_move_read_failure_is_error()
    test_run_file_tools_free()
    test_run_combines_and_overshoots_cap()
    test_run_move_read_failure_terminates()
    print("action counter tests: ALL PASS")
