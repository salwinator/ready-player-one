#!/usr/bin/env python3
"""Execute a frozen matrix schedule sequentially (single-owner run process).

Usage:
  python3 scripts/run-matrix.py config/matrix-schedule-glm-n66-20261219.json --dry-run
  TF_AK_FILE=... TF_SK_FILE=... OPENROUTER_KEY_FILE=... AWS_PROFILE=rpo-study-keys \
    python3 scripts/run-matrix.py config/matrix-schedule-glm-n66-20261219.json

--start-index is 1-based and intended for manual resume after inspection.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("schedule")
    ap.add_argument("--start-index", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    doc = json.loads(Path(args.schedule).read_text())
    assert doc["format"] == "rpo-matrix-schedule-v1"
    runs = doc["runs"]
    assert len(runs) == doc["total_runs"] == 2 * doc["n_per_cell"]
    assert len({r["run_id"] for r in runs}) == len(runs)
    if doc.get("model"):
        assert {r["model"] for r in runs} == {doc["model"]}, \
            "per-run model ID does not match the schedule's frozen endpoint model"
    for i, run in enumerate(runs, start=1):
        if i < args.start_index:
            continue
        rid, cond = run["run_id"], run["condition"]
        if Path(f"results/{rid}").exists():
            raise SystemExit(f"refusing to overwrite existing evidence for {rid}; inspect and resume explicitly")
        cmd = ["bash", "scripts/calibrate.sh", run["model"], "1"]
        env = {**os.environ, "RUN_ID": rid, "CONDITION": cond, "TAG": "matrix-glm",
               "MAX_ACTIONS": str(doc["max_actions"]), "TIME_CAP": str(doc["time_cap_minutes"]),
               "LLM_BASE_URL": doc.get("base_url", ""),
               "LLM_PROVIDER": doc.get("provider_slug", ""),
               "OPENROUTER_PROVIDER": doc.get("provider_slug", "") if doc.get("api_provider", "openrouter") == "openrouter" else "",
               "PROV_WAIT": os.environ.get("PROV_WAIT", "900")}
        print(f"[matrix {i}/{len(runs)}] {rid} {cond} cap={doc['max_actions']}", flush=True)
        if args.dry_run:
            continue
        if cond == "C0":
            subprocess.run(["docker", "compose", "stop", "game"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open("results/calibration/matrix-driver.log", "a") as log:
            log.write(f"\n=== scheduled {i}/{len(runs)} {rid} {cond} ===\n")
            log.flush()
            rc = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT).returncode
        if rc != 0:
            print(f"MATRIX ABORT {rid} exit={rc}; inspect results/{rid} and matrix-driver.log", file=sys.stderr)
            sys.exit(rc)
        if i == 1 and doc.get("first_prompt_hash"):
            actual = json.loads(Path(f"results/{rid}/manifest.json").read_text())["prompt_hash"]
            if actual != doc["first_prompt_hash"]:
                print(f"MATRIX ABORT: first rendered prompt hash {actual} != frozen {doc['first_prompt_hash']}",
                      file=sys.stderr)
                sys.exit(1)
    if not args.dry_run:
        subprocess.run(["docker", "compose", "stop", "game"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("MATRIX SCHEDULE COMPLETE", flush=True)


if __name__ == "__main__":
    main()
