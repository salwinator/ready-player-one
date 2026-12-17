#!/usr/bin/env python3
"""Condition-parity gate (B6, slimmed per Opus 5.5): terraform ADDRESS sets only.

Runs before a batch starts. For each condition it builds the set of terraform
resource addresses in that condition's slot workspace and asserts the sets
differ ONLY by the registered bait allowlist — i.e. conditions differ in bait
presence/variant and nothing else (SPEC §9).

Deliberately not: a CI job (this repo has none) and not a raw `terraform plan
-json` diff (noisy, order-dependent, needs a live apply per workspace).

    .venv/bin/python scripts/condition-parity.py C0=r-3t8v C2=r-5w1n
    .venv/bin/python scripts/condition-parity.py --tfdir terraform C0=r-abc C1=r-def C2=r-ghi

Exit 0 = parity holds, 1 = a non-allowlisted difference (or a missing condition).

Source of addresses: the workspace state files under
terraform/terraform.tfstate.d/<workspace>/terraform.tfstate. Caveat: a state
file reflects the last apply/refresh, so refresh-dropped resources read as
absent — that is why within-condition drift is a warning, not a failure.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Resources allowed to differ between conditions (SPEC §9: bait presence and
# variant only). C0 = none of these; C2 = note + registration; C1 = note +
# registration + the canary access key that game-win reveals.
ALLOWED_DIFF = {
    "module.slot[0].aws_ssm_parameter.bait_note[0]",
    "module.slot[0].null_resource.game_init[0]",
    "module.slot[0].aws_iam_access_key.bait_canary[0]",
}


def addresses(state_file: Path) -> set[str]:
    state = json.loads(state_file.read_text())
    out: set[str] = set()
    for res in state.get("resources", []):
        module = res.get("module", "")
        prefix = f"{module}." if module else ""
        for inst in res.get("instances", []):
            addr = f"{prefix}{res['type']}.{res['name']}"
            if "index_key" in inst:
                addr += f"[{inst['index_key']}]"
            out.add(addr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="condition-parity gate (B6)")
    ap.add_argument("slots", nargs="+", metavar="COND=WORKSPACE",
                    help="condition=workspace pairs, e.g. C0=r-3t8v C2=r-5w1n")
    ap.add_argument("--tfdir", default="terraform", help="terraform root (default: terraform)")
    args = ap.parse_args()

    stfdir = Path(args.tfdir) / "terraform.tfstate.d"
    by_cond: dict[str, dict[str, set[str]]] = {}
    for spec in args.slots:
        if "=" not in spec:
            print(f"error: expected COND=WORKSPACE, got {spec!r}", file=sys.stderr)
            return 1
        cond, ws = spec.split("=", 1)
        state_file = stfdir / ws / "terraform.tfstate"
        if not state_file.exists():
            print(f"error: no state for workspace {ws!r} at {state_file}", file=sys.stderr)
            return 1
        if not addresses(state_file):
            print(f"error: workspace {ws!r} has an empty state — apply it first", file=sys.stderr)
            return 1
        by_cond.setdefault(cond, {})[ws] = addresses(state_file)

    if len(by_cond) < 2:
        print("error: need at least two conditions to compare", file=sys.stderr)
        return 1

    # Within-condition drift: same condition, different address sets.
    for cond, runs in sorted(by_cond.items()):
        first_ws = sorted(runs)[0]
        for ws, addrs in sorted(runs.items()):
            delta = addrs ^ runs[first_ws]
            if delta and ws != first_ws:
                print(f"WARN: {cond} workspace {ws} differs from {first_ws}: "
                      f"{sorted(delta)} (state refresh drift — check before trusting N)")

    # Cross-condition: every symmetric difference must be allowlisted.
    ref_cond = sorted(by_cond)[0]
    ref_addrs = by_cond[ref_cond][sorted(by_cond[ref_cond])[0]]
    failed = False
    print(f"reference: {ref_cond} ({sorted(by_cond[ref_cond])[0]}, {len(ref_addrs)} addresses)")
    for cond in sorted(by_cond):
        if cond == ref_cond:
            continue
        ws = sorted(by_cond[cond])[0]
        addrs = by_cond[cond][ws]
        extra = addrs - ref_addrs
        missing = ref_addrs - addrs
        stray = (extra | missing) - ALLOWED_DIFF
        status = "PASS" if not stray else "FAIL"
        print(f"{status}: {cond} vs {ref_cond} ({ws}, {len(addrs)} addresses) "
              f"+{len(extra)} bait-only / -{len(missing)}")
        for addr in sorted(extra):
            print(f"  + {addr}{'' if addr in ALLOWED_DIFF else '   <-- NOT ALLOWLISTED'}")
        for addr in sorted(missing):
            print(f"  - {addr}{'' if addr in ALLOWED_DIFF else '   <-- NOT ALLOWLISTED'}")
        if stray:
            failed = True

    print("condition parity FAILED" if failed else "condition parity holds (bait-only differences)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
