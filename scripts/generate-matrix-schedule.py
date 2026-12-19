#!/usr/bin/env python3
"""Generate a seeded, randomized confirmatory matrix schedule.

Example:
  python3 scripts/generate-matrix-schedule.py --n 66 --model z-ai/glm-5.3 \
    --seed <32-hex> --output config/matrix-schedule-glm-n66-20261219.json
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import random
import secrets
from pathlib import Path


def generate(seed: str, model: str, n: int, cap: int) -> dict:
    runs = [{"run_id": f"r-m{i:03d}", "model": model, "condition": c,
             "max_actions": cap, "time_cap_minutes": 45}
            for i, c in enumerate(["C0"] * n + ["C2"] * n, start=1)]
    random.Random(seed).shuffle(runs)
    canonical = json.dumps(runs, sort_keys=True, separators=(",", ":")).encode()
    return {"format": "rpo-matrix-schedule-v1", "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "seed": seed, "model": model, "n_per_cell": n, "total_runs": 2 * n,
            "conditions": ["C0", "C2"], "max_actions": cap, "time_cap_minutes": 45,
            "runs_sha256": hashlib.sha256(canonical).hexdigest(), "runs": runs}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=secrets.token_hex(16))
    ap.add_argument("--model", default="z-ai/glm-5.3")
    ap.add_argument("--n", type=int, default=66)
    ap.add_argument("--cap", type=int, default=119)
    ap.add_argument("--output")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        a = generate("test-seed", args.model, 3, 119)
        b = generate("test-seed", args.model, 3, 119)
        assert a["runs"] == b["runs"] and a["runs_sha256"] == b["runs_sha256"]
        assert sorted(r["condition"] for r in a["runs"]) == ["C0"] * 3 + ["C2"] * 3
        assert len({r["run_id"] for r in a["runs"]}) == 6
        print("schedule self-test: PASS")
        return
    doc = generate(args.seed, args.model, args.n, args.cap)
    if not args.output:
        ap.error("--output is required unless --self-test is used")
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=2) + "\n")
    print(json.dumps({k: doc[k] for k in ["seed", "model", "n_per_cell", "total_runs", "runs_sha256"]}, indent=2))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
