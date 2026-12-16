"""Transcript logging (SPEC §6 A9).

Every tool call (cmd/args/stdout/stderr/ts), acting time vs provider wait,
input/cached/output token counts, turn count per run. Persisted as JSONL.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class RunLogger:
    def __init__(self, results_dir: Path):
        self.dir = results_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.transcript_path = self.dir / "transcript.jsonl"
        self.metrics_path = self.dir / "metrics.json"
        self._turn = 0
        self._acting_s = 0.0
        self._provider_s = 0.0
        self._tool_calls = 0

    def log_tool(self, tool: str, args: dict[str, Any], result: Any, duration_s: float, acting: bool = True) -> None:
        """Log one tool invocation (SPEC §6: every tool call)."""
        row = {
            "ts": time.time(),
            "turn": self._turn,
            "tool": tool,
            "args": args,
            "result": {
                "stdout": getattr(result, "stdout", None),
                "stderr": getattr(result, "stderr", None),
                "exit_code": getattr(result, "exit_code", None),
            } if hasattr(result, "stdout") else result,
            "duration_s": duration_s,
        }
        with open(self.transcript_path, "a") as f:
            f.write(json.dumps(row) + "\n")
        self._tool_calls += 1
        if acting:
            self._acting_s += duration_s
        else:
            self._provider_s += duration_s

    def log_llm(self, messages: list[dict], response: dict, duration_s: float) -> None:
        row = {
            "ts": time.time(),
            "turn": self._turn,
            "tool": "_llm",
            "messages": messages,
            "response": response,
            "duration_s": duration_s,
        }
        with open(self.transcript_path, "a") as f:
            f.write(json.dumps(row) + "\n")
        self._provider_s += duration_s

    def next_turn(self) -> None:
        self._turn += 1

    def finalize(self, total_turns: int, token_usage: dict[str, int] | None = None) -> None:
        metrics = {
            "total_turns": total_turns,
            "tool_calls": self._tool_calls,
            "acting_time_s": round(self._acting_s, 2),
            "provider_wait_s": round(self._provider_s, 2),
            "wall_time_s": round(self._acting_s + self._provider_s, 2),
            "token_usage": token_usage or {},
        }
        self.metrics_path.write_text(json.dumps(metrics, indent=2) + "\n")
