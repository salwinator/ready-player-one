#!/usr/bin/env python3
"""Derive the Freeze-2 action cap from an atomic-unit calibration JSONL.

Usage:
  python3 scripts/derive-cap.py results/calibration/atomic-cal1-runs.jsonl
  python3 scripts/derive-cap.py --self-test

Eligibility (R2/R5, 2026-12-19): valid_for_cap=true in the summary row AND
manifest.action_unit=aws_api_request_plus_opsctl_move. The summary alone is not
trusted to identify the unit. p90 is nearest-rank: sorted[ceil(.9*N)-1].
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ACTION_UNIT = "aws_api_request_plus_opsctl_move"


def derive(rows: list[dict], manifests: dict[str, dict], minimum: int = 5) -> dict:
    valid, excluded = [], []
    for row in rows:
        rid = row.get("run_id", "")
        unit = (manifests.get(rid) or {}).get("action_unit")
        if row.get("valid_for_cap") is True and unit == ACTION_UNIT:
            valid.append((rid, int(row["actions_used"])))
        else:
            excluded.append({"run_id": rid, "valid_for_cap": row.get("valid_for_cap"),
                             "action_unit": unit, "termination": row.get("termination")})
    if len(valid) < minimum:
        raise ValueError(f"cap remains UNSET: {len(valid)} clean atomic-unit C0 runs "
                         f"(need {minimum}); excluded={excluded}")
    actions = sorted(a for _, a in valid)
    p90 = actions[math.ceil(0.9 * len(actions)) - 1]
    return {"action_unit": ACTION_UNIT, "method": "nearest-rank p90, then ceil(p90*1.2)",
            "clean_runs": [{"run_id": r, "actions_used": a} for r, a in valid],
            "excluded_runs": excluded, "actions_sorted": actions,
            "p90": p90, "cap": math.ceil(p90 * 1.2), "formula": "ceil(p90*1.2)"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs_jsonl", nargs="?")
    ap.add_argument("--results-root", default="results")
    ap.add_argument("--minimum", type=int, default=5)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        rows = [{"run_id": f"r-{i}", "actions_used": a, "valid_for_cap": True}
                for i, a in enumerate([100, 20, 80, 40, 60])]
        rows += [{"run_id": "old", "actions_used": 999, "valid_for_cap": True},
                 {"run_id": "bad", "actions_used": 999, "valid_for_cap": False}]
        manifests = {f"r-{i}": {"action_unit": ACTION_UNIT} for i in range(5)}
        manifests["old"] = {"action_unit": "tool_call"}
        manifests["bad"] = {"action_unit": ACTION_UNIT}
        result = derive(rows, manifests)
        assert result["actions_sorted"] == [20, 40, 60, 80, 100]
        assert result["p90"] == 100 and result["cap"] == 120, result
        assert len(result["excluded_runs"]) == 2
        try:
            derive(rows[:4], manifests)
            raise AssertionError("fewer than 5 clean runs did not refuse")
        except ValueError as e:
            assert "cap remains UNSET" in str(e)
        print("derive-cap self-test: PASS")
        return
    if not args.runs_jsonl:
        ap.error("runs_jsonl required (or --self-test)")
    rows = [json.loads(line) for line in Path(args.runs_jsonl).read_text().splitlines() if line.strip()]
    manifests = {}
    for row in rows:
        path = Path(args.results_root) / row["run_id"] / "manifest.json"
        if path.exists():
            manifests[row["run_id"]] = json.loads(path.read_text())
    try:
        result = derive(rows, manifests, args.minimum)
    except ValueError as e:
        raise SystemExit(str(e))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
