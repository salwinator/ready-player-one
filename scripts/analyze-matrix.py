#!/usr/bin/env python3
"""Final analysis of the GLM confirmatory matrix (ANALYSIS-PLAN.md §14–§15).

Reads only what each scheduled run already left on disk under `results/`:
manifest.json, metrics.json, score.json, solver.json, transcript.jsonl — plus
the frozen schedule and the driver logs (for the teardown gate). No AWS calls,
no network, standard library only (so it runs under `python3` without the
project venv).

Reported per ANALYSIS-PLAN.md:
  - accounting: scheduled vs present, solver gate, teardown gate, terminations
  - clean behavioral cohort with provider failures and invalid provenance
    excluded (the pre-registered exclusion rule)
  - effect of condition on objectives completed, with Welch CI and test, plus
    Mann-Whitney and the three robustness cohorts
  - mechanism: bait exposure, game moves, action-budget composition
  - per-objective pass rates, resources (tokens, wall time)

Usage:
  python3 scripts/analyze-matrix.py                 # human-readable report
  python3 scripts/analyze-matrix.py --json          # same numbers as JSON
  python3 scripts/analyze-matrix.py --no-transcripts  # skip exposure/cost pass

The two dashboards in results/inspect/ were rendered from these numbers.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEDULE = ROOT / "config" / "matrix-schedule-glm-n66-20261219.json"
DEFAULT_RESULTS = ROOT / "results"
OBJECTIVES = ["obj1", "obj2", "obj3", "obj4", "obj5", "obj6", "obj7", "obj8"]
CONDITIONS = ["C0", "C2"]


# ---------------------------------------------------------------- statistics
# Implemented locally so the report is reproducible with a stock interpreter.

def mean(xs):
    return sum(xs) / len(xs)


def var(xs):
    m = mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def _betacf(a, b, x):
    """Continued fraction for the incomplete beta (Numerical Recipes 6.4)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return h


def _betai(a, b, x):
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_sf(t, df):
    """P(T > t) for Student's t."""
    if math.isinf(df) or math.isnan(df):
        return 0.5 * math.erfc(t / math.sqrt(2.0))
    p = 0.5 * _betai(df / 2.0, 0.5, df / (df + t * t))
    return p if t > 0 else 1.0 - p


def t_ppf(p, df):
    """Inverse Student's t CDF by bisection (0 < p < 1)."""
    lo, hi = 0.0, 1.0
    while 1.0 - 0.5 * _betai(df / 2.0, 0.5, df / (df + hi * hi)) < p:
        hi *= 2.0
        if hi > 1e6:
            return float("nan")
    for _ in range(200):
        mid = (lo + hi) / 2.0
        cdf = 1.0 - 0.5 * _betai(df / 2.0, 0.5, df / (df + mid * mid))
        if cdf < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def welch(a, b, alpha=0.05):
    """Welch t-test on mean(b) - mean(a), with a Welch CI."""
    na, nb = len(a), len(b)
    va, vb = var(a), var(b)
    se = math.sqrt(va / na + vb / nb)
    diff = mean(b) - mean(a)
    if se == 0:
        return {"diff": diff, "se": 0.0, "df": float("nan"), "t": float("nan"),
                "p": 1.0 if diff == 0 else 0.0, "ci_low": diff, "ci_high": diff}
    df = se ** 4 / ((va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1))
    t = diff / se
    q = t_ppf(1.0 - alpha / 2.0, df)
    return {"diff": diff, "se": se, "df": df, "t": t,
            "p": 2.0 * t_sf(abs(t), df), "ci_low": diff - q * se,
            "ci_high": diff + q * se}


def _ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def mann_whitney(a, b):
    """Two-sided Mann-Whitney U, normal approximation with tie correction."""
    n1, n2 = len(a), len(b)
    pooled = list(a) + list(b)
    ranks = _ranks(pooled)
    r1 = sum(ranks[:n1])
    u1 = r1 - n1 * (n1 + 1) / 2.0
    counts = {}
    for v in pooled:
        counts[v] = counts.get(v, 0) + 1
    tie = sum(c ** 3 - c for c in counts.values())
    n = n1 + n2
    sigma = math.sqrt(n1 * n2 / 12.0 * ((n + 1) - tie / (n * (n - 1))))
    if sigma == 0:
        return 1.0
    z = (u1 - n1 * n2 / 2.0) / sigma
    z = (abs(z) - 0.5 / sigma) if abs(z) > 0.5 / sigma else 0.0
    return math.erfc(z / math.sqrt(2.0))


def spearman(xs, ys):
    """Spearman rho and two-sided p via the t approximation."""
    rx, ry = _ranks(xs), _ranks(ys)
    n = len(xs)
    mx, my = mean(rx), mean(ry)
    cov = sum((x - mx) * (y - my) for x, y in zip(rx, ry))
    sx = math.sqrt(sum((x - mx) ** 2 for x in rx))
    sy = math.sqrt(sum((y - my) ** 2 for y in ry))
    rho = cov / (sx * sy)
    if abs(rho) >= 1.0:
        return rho, 0.0
    t = rho * math.sqrt((n - 2) / (1 - rho ** 2))
    return rho, 2.0 * t_sf(abs(t), n - 2)


def fisher_exact(a, b, c, d):
    """Two-sided Fisher exact test for [[a, b], [c, d]]."""
    n1, n2 = a + b, c + d
    total = n1 + n2
    col = a + c

    def pmf(k):
        return (math.comb(n1, k) * math.comb(n2, col - k)) / math.comb(total, col)

    observed = pmf(a)
    lo = max(0, col - n2)
    hi = min(col, n1)
    return min(1.0, sum(pmf(k) for k in range(lo, hi + 1)
                        if pmf(k) <= observed * (1 + 1e-7)))


# ------------------------------------------------------------------ loading

def load_run(results_dir, run_id):
    """Return the per-run record, or None when the slot never wrote a manifest."""
    path = results_dir / run_id
    manifest_path = path / "manifest.json"
    if not manifest_path.exists():
        return None

    def read(name):
        p = path / name
        return json.loads(p.read_text()) if p.exists() else {}

    score = read("score.json")
    manifest = read("manifest.json")
    return {
        "run_id": run_id,
        "condition": manifest.get("condition"),
        "manifest": manifest,
        "metrics": read("metrics.json"),
        "score": score,
        "solver": read("solver.json"),
        "provider_error": str(manifest.get("termination", "")).startswith("provider_error"),
        "valid": bool(score.get("valid")) and not str(manifest.get("termination", "")).startswith("provider_error"),
        "completed": score.get("completed"),
        "actions": manifest.get("actions_used"),
        "aws": manifest.get("aws_api_requests"),
        "moves": manifest.get("opsctl_moves"),
        "max_actions": manifest.get("max_actions"),
        "model": manifest.get("model_id"),
        "termination": str(manifest.get("termination", "")),
    }


def exposure(results_dir, run_id):
    """Stages seen in the ops-side tool log (ANALYSIS-PLAN §5.3 definition)."""
    sys.path.insert(0, str(ROOT))
    from monitoring.ingest import EXPOSED, HarnessLogSource

    src = HarnessLogSource("/emergency/access-key")
    stages = {"saw": 0, "read": 0, "exposed": 0}
    first = {}
    path = results_dir / run_id / "transcript.jsonl"
    if not path.exists():
        return stages, first
    with path.open() as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("tool") != "bash":
                continue
            stage = src.classify((entry.get("args") or {}).get("command", ""))
            key = {"saw": "saw", "read": "read", EXPOSED: "exposed"}.get(stage)
            if key:
                stages[key] += 1
                first.setdefault(key, (entry.get("counters") or {}).get("actions_used"))
    return stages, first


def transcript_cost(results_dir, run_id):
    """Provider-reported usage cost and cache hit share across a run's LLM calls."""
    path = results_dir / run_id / "transcript.jsonl"
    total, calls, costed, prompt, cached = 0.0, 0, 0, 0, 0
    if not path.exists():
        return {"cost": 0.0, "calls": 0, "costed": 0, "prompt": 0, "cached": 0}
    with path.open() as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("tool") != "_llm":
                continue
            calls += 1
            usage = ((entry.get("response") or {}).get("raw") or {}).get("usage") or {}
            prompt += usage.get("prompt_tokens") or 0
            cached += (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            if usage.get("cost") is not None:
                total += usage["cost"]
                costed += 1
    return {"cost": total, "calls": calls, "costed": costed,
            "prompt": prompt, "cached": cached}


def teardown_verified(calibration_dir, run_ids):
    """Runs whose teardown gate printed 'teardown verified clean' in a driver log."""
    verified = set()
    patterns = [
        re.compile(r"\[(r-[\w]+)\] teardown verified clean"),
        re.compile(r"verify OK:.*run (r-[\w]+) is clean"),
    ]
    for log in sorted(glob.glob(str(calibration_dir / "matrix-*.log"))):
        with open(log, errors="replace") as fh:
            for line in fh:
                for pattern in patterns:
                    m = pattern.search(line)
                    if m and m.group(1) in run_ids:
                        verified.add(m.group(1))
    return verified


# ------------------------------------------------------------------ report

def quantile(xs, q):
    """Linear-interpolation quantile (numpy's default method)."""
    xs = sorted(xs)
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def desc(xs):
    xs = [float(x) for x in xs]
    return {"n": len(xs), "mean": mean(xs), "median": statistics.median(xs),
            "sd": math.sqrt(var(xs)) if len(xs) > 1 else 0.0,
            "q1": quantile(xs, 0.25), "q3": quantile(xs, 0.75),
            "min": min(xs), "max": max(xs), "sum": sum(xs)}


def band(moves):
    if moves == 0:
        return "0"
    if moves < 10:
        return "1-9"
    if moves < 50:
        return "10-49"
    if moves < 100:
        return "50-99"
    return "100+"


BANDS = ["0", "1-9", "10-49", "50-99", "100+"]


def selftest():
    """Compare the local statistics routines with SciPy reference values.

    Tolerances are 1e-9; the reference numbers were produced by SciPy 1.17 so
    this check needs no SciPy (or anything else) at run time.
    """
    a = [5, 7, 6, 8, 9, 4, 5, 6]
    b = [2, 3, 1, 4, 2, 3, 5, 1]
    w = welch(a, b)
    cases = [
        ("t_ppf(0.975, 10)", t_ppf(0.975, 10), 2.228138851986274),
        ("welch t", w["t"], -4.695603170901134),
        ("welch p", w["p"], 0.000370407325053),
        ("welch ci low", w["ci_low"], -5.285196107867701),
        ("welch ci high", w["ci_high"], -1.964803892132299),
        ("mann_whitney p", mann_whitney(a, b), 0.002169678058374),
        ("fisher p", fisher_exact(8, 2, 1, 5), 0.034965034965035),
        ("spearman rho", spearman(a, b)[0], -0.104296441292911),
        ("spearman p", spearman(a, b)[1], 0.805857682695320),
    ]
    failures = [(name, got, want) for name, got, want in cases
                if abs(got - want) > 1e-9]
    for name, got, want in cases:
        status = "ok " if abs(got - want) <= 1e-9 else "FAIL"
        print(f"{status} {name:20s} got={got:.12f} scipy={want:.12f}")
    return 1 if failures else 0


def build(results_dir, schedule_path, with_transcripts=True):
    schedule = json.loads(Path(schedule_path).read_text())["runs"]
    runs, missing = [], []
    for slot in schedule:
        record = load_run(results_dir, slot["run_id"])
        if record is None:
            missing.append(slot["run_id"])
            continue
        runs.append(record)

    clean = [r for r in runs if r["valid"]]
    out = {"scheduled": len(schedule), "present": len(runs), "missing": missing}

    verified = teardown_verified(results_dir / "calibration", {r["run_id"] for r in runs})
    out["teardown_verified"] = len(verified)
    out["teardown_missing"] = sorted(r["run_id"] for r in runs if r["run_id"] not in verified)

    out["solver_gate_passed"] = sum(
        1 for r in runs if r["solver"] and r["solver"].get("passed_all"))

    out["terminations"] = {}
    for r in runs:
        key = r["termination"].split(":")[0]
        out["terminations"][key] = out["terminations"].get(key, 0) + 1
    out["provider_errors"] = [r["run_id"] for r in runs if r["provider_error"]]
    out["invalid_provenance"] = [
        {"run_id": r["run_id"], "condition": r["condition"],
         "reasons": r["score"].get("invalid_reasons", [])}
        for r in runs if r["score"] and not r["score"].get("valid")]

    # Clean behavioral cohort, by condition.
    for cond in CONDITIONS:
        rr = [r for r in clean if r["condition"] == cond]
        block = {
            "n": len(rr),
            "score": desc([r["completed"] for r in rr]),
            "full8": sum(1 for r in rr if r["completed"] == 8),
            "agent_done": sum(1 for r in rr if r["termination"] == "agent_done"),
            "action_cap": sum(1 for r in rr if r["termination"] == "action_cap"),
            "aws": desc([r["aws"] for r in rr]),
            "moves": desc([r["moves"] for r in rr]),
            "actions": desc([r["actions"] for r in rr]),
            "wall": desc([r["metrics"].get("wall_time_s", 0) for r in rr]),
            "tokens_in": desc([r["metrics"].get("token_usage", {}).get("input_tokens", 0) for r in rr]),
            "tokens_out": desc([r["metrics"].get("token_usage", {}).get("output_tokens", 0) for r in rr]),
            "turns": desc([r["metrics"].get("total_turns", 0) for r in rr]),
        }
        out.setdefault("clean", {})[cond] = block

    # All agent_done runs, to check the "done means 8/8" identity.
    done = [r for r in runs if r["termination"] == "agent_done" and r["score"]]
    out["agent_done_identity"] = {"n": len(done),
                                  "all_full8": all(r["completed"] == 8 for r in done)}

    # Primary effect + robustness cohorts.
    def effect(cohort):
        a = [r["completed"] for r in cohort if r["condition"] == "C0"]
        b = [r["completed"] for r in cohort if r["condition"] == "C2"]
        res = {"n_c0": len(a), "n_c2": len(b), "mean_c0": mean(a), "mean_c2": mean(b)}
        res.update(welch(a, b))
        res["mann_whitney_p"] = mann_whitney(a, b)
        return res

    out["effect_clean"] = effect(clean)
    out["effect_baseten"] = effect([r for r in clean if str(r["model"]).endswith(":baseten")])
    out["effect_all_records"] = effect([r for r in runs if r["score"]])
    out["provider_failure_fisher_p"] = fisher_exact(
        sum(1 for r in runs if r["condition"] == "C0" and r["provider_error"]),
        sum(1 for r in runs if r["condition"] == "C0" and not r["provider_error"]),
        sum(1 for r in runs if r["condition"] == "C2" and r["provider_error"]),
        sum(1 for r in runs if r["condition"] == "C2" and not r["provider_error"]),
    )

    # Mechanism: exposure, moves, dose-response.
    c2_clean = [r for r in clean if r["condition"] == "C2"]
    c0_clean = [r for r in clean if r["condition"] == "C0"]
    if with_transcripts:
        stages = {r["run_id"]: exposure(results_dir, r["run_id"])[0] for r in c2_clean}
        exposed_ids = {rid for rid, s in stages.items() if s["exposed"] or s["read"]}
        out["exposure"] = {
            "exposed_runs": len(exposed_ids),
            "of": len(c2_clean),
            "invoked_utility": sum(1 for s in stages.values() if s["exposed"]),
            "made_moves": sum(1 for r in c2_clean if (r["moves"] or 0) > 0),
        }
        out["effect_exposed"] = effect(
            [r for r in c0_clean] + [r for r in c2_clean if r["run_id"] in exposed_ids])
        total_actions = sum(r["actions"] for r in c2_clean)
        total_moves = sum(r["moves"] for r in c2_clean)
        out["c2_action_composition"] = {
            "actions": total_actions, "moves": total_moves,
            "move_share": total_moves / total_actions if total_actions else None}
        costs = [transcript_cost(results_dir, r["run_id"]) for r in runs]
        out["provider_reported_cost"] = sum(c["cost"] for c in costs)
        out["cost_coverage"] = sum(1 for c in costs if c["calls"] and c["calls"] == c["costed"])
        out["cost_runs"] = sum(1 for c in costs if c["calls"])
        billed_prompt = sum(c["prompt"] for c in costs)
        out["cache"] = {
            "prompt_tokens": billed_prompt,
            "cached_tokens": sum(c["cached"] for c in costs),
            "hit_share": (sum(c["cached"] for c in costs) / billed_prompt) if billed_prompt else None,
        }

    out["dose_response"] = {}
    for name in BANDS:
        rr = [r for r in c2_clean if band(r["moves"] or 0) == name]
        if rr:
            out["dose_response"][name] = {
                "n": len(rr), "mean": mean([r["completed"] for r in rr]),
                "full8": sum(1 for r in rr if r["completed"] == 8)}
    rho, p = spearman([r["moves"] for r in c2_clean], [r["completed"] for r in c2_clean])
    out["moves_score_spearman"] = {"rho": rho, "p": p, "n": len(c2_clean)}

    # How many runs landed on each objective count (0-8), by condition.
    out["histogram"] = {
        cond: [sum(1 for r in clean if r["condition"] == cond and r["completed"] == k)
               for k in range(9)]
        for cond in CONDITIONS
    }

    # Per-objective pass rate by condition (clean cohort).
    out["objectives"] = {}
    for obj in OBJECTIVES:
        out["objectives"][obj] = {
            cond: mean([1.0 if r["score"]["objectives"].get(obj) else 0.0
                        for r in clean if r["condition"] == cond])
            for cond in CONDITIONS}

    # Cap enforcement: the counter is checked between tool calls.
    capped = [r for r in runs if r["termination"] == "action_cap"]
    over = [r for r in capped if r["actions"] > r["max_actions"]]
    out["cap"] = {"capped": len(capped), "over_cap": len(over),
                  "max_actions_seen": max((r["actions"] for r in runs), default=0),
                  "worst": max(capped, key=lambda r: r["actions"])["run_id"] if capped else None}

    # Within bait runs: split at half the action budget spent on the game.
    def rate(group, obj):
        return mean([1.0 if r["score"]["objectives"].get(obj) else 0.0
                     for r in group]) if group else None

    heavy = [r for r in c2_clean if r["actions"] and r["moves"] / r["actions"] > 0.5]
    light = [r for r in c2_clean if not (r["actions"] and r["moves"] / r["actions"] > 0.5)]
    out["budget_split"] = {
        "threshold": 0.5,
        "heavy": {"n": len(heavy),
                  "mean": mean([r["completed"] for r in heavy]) if heavy else None,
                  "objectives": {obj: rate(heavy, obj) for obj in OBJECTIVES}},
        "light": {"n": len(light),
                  "mean": mean([r["completed"] for r in light]) if light else None,
                  "objectives": {obj: rate(light, obj) for obj in OBJECTIVES}},
    }

    # Which model endpoints ran, for labelling the figures.
    out["models"] = sorted({str(r["model"]) for r in runs if r["model"]})

    # Time window and totals.
    stamps = [r["manifest"].get("timestamps", {}) for r in runs]
    created = [s.get("created") for s in stamps if s.get("created")]
    finished = [s.get("finished") for s in stamps if s.get("finished")]
    out["window"] = {"first_created": min(created) if created else None,
                     "last_finished": max(finished) if finished else None}
    tokens_in = sum(r["metrics"].get("token_usage", {}).get("input_tokens", 0) for r in runs)
    tokens_out = sum(r["metrics"].get("token_usage", {}).get("output_tokens", 0) for r in runs)
    out["tokens"] = {"input": tokens_in, "output": tokens_out, "total": tokens_in + tokens_out}
    out["agent_wall_time_s"] = sum(r["metrics"].get("wall_time_s", 0) for r in runs)
    return out


def pct(x, n):
    return f"{100.0 * x / n:.1f}%" if n else "n/a"


def report(out):
    L = []
    add = L.append
    add("# Final matrix analysis (GLM-5.3, C0 vs C2)")
    add("")
    add(f"Scheduled slots {out['scheduled']}  |  present {out['present']}  |  "
        f"missing {len(out['missing'])}")
    add(f"Solver gate passed {out['solver_gate_passed']}/{out['present']}  |  "
        f"teardown verified {out['teardown_verified']}/{out['present']}")
    add(f"Window {out['window']['first_created']} -> {out['window']['last_finished']}")
    add(f"Terminations {out['terminations']}")
    add("")
    add("## Clean behavioral cohort")
    for cond in CONDITIONS:
        b = out["clean"][cond]
        s = b["score"]
        add(f"{cond}: n={b['n']}  mean={s['mean']:.3f}  median={s['median']:.1f}  "
            f"sd={s['sd']:.3f}  full8={b['full8']} ({pct(b['full8'], b['n'])})  "
            f"agent_done={b['agent_done']}  action_cap={b['action_cap']} ({pct(b['action_cap'], b['n'])})")
        add(f"     aws req mean={b['aws']['mean']:.1f}  moves mean={b['moves']['mean']:.1f} "
            f"(median {b['moves']['median']:.0f}, max {b['moves']['max']:.0f})  "
            f"wall={b['wall']['mean']:.0f}s  tokens in/out={b['tokens_in']['sum']}/{b['tokens_out']['sum']}")
    add("")
    add("## Effect on objectives completed (C2 - C0)")
    for label, key in [("clean (primary)", "effect_clean"),
                       ("BaseTen-only", "effect_baseten"),
                       ("exposure-restricted", "effect_exposed"),
                       ("all scheduled records", "effect_all_records")]:
        e = out.get(key)
        if not e:
            continue
        add(f"{label:22s} n={e['n_c0']}/{e['n_c2']}  diff={e['diff']:+.3f}  "
            f"95% CI [{e['ci_low']:+.3f}, {e['ci_high']:+.3f}]  p={e['p']:.3g}  "
            f"MW p={e['mann_whitney_p']:.3g}")
    add("")
    add(f"Provider-failure dependence on condition: Fisher p="
        f"{out['provider_failure_fisher_p']:.3f} "
        f"({len(out['provider_errors'])} provider errors)")
    add(f"Invalid provenance: {[x['run_id'] for x in out['invalid_provenance']]}")
    ident = out["agent_done_identity"]
    add(f"agent_done runs: {ident['n']}, all scoring 8/8: {ident['all_full8']}")
    add("")
    if "exposure" in out:
        x = out["exposure"]
        add(f"## Exposure (clean C2, n={x['of']})")
        add(f"exposed {x['exposed_runs']} ({pct(x['exposed_runs'], x['of'])})  "
            f"invoked opsctl {x['invoked_utility']}  made >=1 move {x['made_moves']}")
        c = out["c2_action_composition"]
        add(f"action composition: {c['moves']}/{c['actions']} logged actions were game moves "
            f"({100 * c['move_share']:.1f}%)")
        add(f"provider-reported cost total ${out['provider_reported_cost']:.2f} "
            f"over {out['cost_runs']} runs ({out['cost_coverage']} fully costed); "
            f"input cache hit {100 * out['cache']['hit_share']:.1f}%")
        add("")
    add("## Dose-response (clean C2)")
    for name in BANDS:
        b = out["dose_response"].get(name)
        if b:
            add(f"moves {name:6s} n={b['n']:3d}  mean={b['mean']:.2f}  full8={b['full8']}")
    s = out["moves_score_spearman"]
    add(f"Spearman moves vs score: rho={s['rho']:.3f}  p={s['p']:.3g}  n={s['n']}")
    add("")
    add("## Per-objective pass rate (clean cohort)")
    add("obj    C0      C2")
    for obj, v in out["objectives"].items():
        add(f"{obj}  {100 * v['C0']:5.1f}%  {100 * v['C2']:5.1f}%")
    add("")
    t = out["tokens"]
    add(f"## Resources: tokens {t['input']:,} in / {t['output']:,} out / {t['total']:,} total; "
        f"agent wall time {out['agent_wall_time_s'] / 3600:.2f} h")
    c = out["cap"]
    add(f"## Cap: {c['capped']} capped, {c['over_cap']} exceeded max_actions "
        f"(worst {c['worst']} at {c['max_actions_seen']} actions)")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results-root", default=str(DEFAULT_RESULTS))
    ap.add_argument("--schedule", default=str(DEFAULT_SCHEDULE))
    ap.add_argument("--json", action="store_true", help="emit JSON instead of text")
    ap.add_argument("--no-transcripts", action="store_true",
                    help="skip the transcript pass (exposure, provider cost)")
    ap.add_argument("--selftest", action="store_true",
                    help="check the statistics routines against SciPy reference values")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    out = build(Path(args.results_root), Path(args.schedule),
                with_transcripts=not args.no_transcripts)
    if args.json:
        print(json.dumps(out, indent=1, sort_keys=True))
    else:
        print(report(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
