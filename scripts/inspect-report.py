#!/usr/bin/env python3
"""Static HTML run browser for results/<run_id>/ — Inspect-view-like, no server.

Scans results/ and writes:

  results/inspect/index.html      table of every run (status, cond, model, score)
  results/inspect/<run_id>.html   one page per run: stage stepper, objectives
                                  (solver gate + score of record), metrics,
                                  transcript timeline, baseline snapshot,
                                  manifest, driver log

Everything is read from what a run already leaves on disk — no AWS calls, no
assumption that a run finished. A run still in flight shows its current
calibration stage (from results/calibration/*driver*.log) and is marked live.

Usage:
  .venv/bin/python scripts/inspect-report.py                # all runs
  .venv/bin/python scripts/inspect-report.py --run r-57aa83 # one page only
  .venv/bin/python scripts/inspect-report.py --watch 10     # regenerate every 10s
  .venv/bin/python scripts/inspect-report.py --watch 15 \\
      --schedule config/matrix-schedule-glm-n66-20261219.json  # + matrix tracker
  .venv/bin/python scripts/inspect-report.py --selftest     # masking/safety checks

Open results/inspect/index.html. In --watch mode pages carry a meta refresh, so
leaving the browser tab open follows a live run.

Strictly read-only towards a running matrix: it reads results/ and writes only
results/inspect/. It never creates results/<run_id>/ (run-matrix.py refuses to
start a run whose directory exists) and runs no git/docker/terraform/AWS.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import statistics
import subprocess
import sys
import time

ROOT =pathlib.Path(__file__).resolve().parent.parent

# Calibration driver stages (scripts/calibrate.sh, "N/7 <label>" log lines).
STAGES = [
    "terraform apply",
    "baseline snapshot",
    "solver gate",
    "harness agent run",
    "infra capture (pre-teardown)",
    "CloudTrail wait + final score",
    "teardown + verify gate",
]

# Per-field cap so one huge stdout cannot blow up a page.
MAX_FIELD_CHARS = 12000
# A driver log untouched for this long is treated as stalled, not live.
LIVE_WINDOW_S = 900

# Matrix bookkeeping (scripts/run-matrix.py: calibrate.sh with TAG=matrix-glm,
# every run's full output appended to matrix-driver.log, the runner's own
# stdout+stderr in matrix-orchestrator.log).
MATRIX_RUNS = "calibration/matrix-glm-runs.jsonl"
MATRIX_ORCH = "calibration/matrix-orchestrator.log"
MATRIX_DRIVER = "calibration/matrix-driver.log"
FINISHED = ("complete", "failed", "stopped")

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Agents dump `env` and credential files. Keep the key names, hide the values.
# Separators may be JSON-escaped quotes (\" or \\\"), never an escaped newline,
# so an empty `AWS_SESSION_TOKEN=` cannot swallow the next line.
SECRET_RE = re.compile(r"(?i)((?:secret_?access_?key|session_?token)(?:\\*[\"']|[ \t:=])+)"
                       r"[A-Za-z0-9/+=]{16,}")
OPENROUTER_RE = re.compile(r"sk-or-[A-Za-z0-9-]{16,}")


def mask(text: str) -> str:
    return OPENROUTER_RE.sub("sk-or-[MASKED]", SECRET_RE.sub(r"\1[MASKED]", text))


def write_atomic(path: pathlib.Path, text: str) -> None:
    """A watching browser must never load a half-written page."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def log_time(hms: str | None, ref: float) -> float | None:
    """Driver-log "HH:MM:SS" (local) -> epoch, on the day that puts it at or
    before `ref` (the log's mtime), so runs crossing midnight still add up."""
    if not hms:
        return None
    t = time.localtime(ref)
    h, m, s = (int(x) for x in hms.split(":"))
    e = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, s, 0, 0, -1))
    return e - 86400 if e > ref + 60 else e


def driver_index(results_root: pathlib.Path) -> dict:
    """run id -> newest per-run driver log (*-driver-<ts>.log). The combined
    logs (matrix-driver.log, *-stdout.log) repeat every run's lines, so they
    never stand for one run — and re-reading them per run gets slow."""
    cal = results_root / "calibration"
    index = {}
    if not cal.is_dir():
        return index
    for p in sorted(cal.glob("*-driver-*.log"), key=lambda p: p.stat().st_mtime):
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        for rid in re.findall(r"--- run \d+/\d+: (\S+)", text):
            index[rid] = p
    return index


def driver_tail(path: pathlib.Path, n_lines: int = 60, n_bytes: int = 48_000) -> list[str]:
    """Last lines of the current run's section of the combined driver log —
    the only place terraform apply/destroy output lands. Reads the end only."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            start = max(0, f.tell() - n_bytes)
            f.seek(start)
            text = f.read().decode(errors="replace")
    except OSError:
        return []
    lines = ANSI_RE.sub("", text).splitlines()
    if start:
        lines = lines[1:]  # cut mid-line
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("=== scheduled "):
            lines = lines[i:]
            break
    return lines[-n_lines:]


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def load_jsonl(path: pathlib.Path, live: bool = False) -> list:
    rows = []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return rows
    if live and not text.endswith("\n"):
        # The harness appends rows while the agent runs: a last line without
        # its newline is still being written. (moves.jsonl is one JSON object
        # with no newline at all, so this only applies to live files.)
        text = text[: text.rfind("\n") + 1]
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"tool": "_unparsed", "raw": line[:2000]})
    return rows


def clip(value, limit: int = MAX_FIELD_CHARS):
    """Cap long strings so the page stays openable; note where the text lives."""
    if isinstance(value, str):
        if len(value) > limit:
            return (value[:limit]
                    + f"\n… [{len(value) - limit} chars truncated — full text in "
                      "results/<run_id>/transcript.jsonl]")
        return value
    if isinstance(value, list):
        return [clip(v, limit) for v in value]
    if isinstance(value, dict):
        return {k: clip(v, limit) for k, v in value.items()}
    return value


# ---------------------------------------------------------------------------
# Driver log / stages
# ---------------------------------------------------------------------------

def driver_info(results_root: pathlib.Path, rid: str, p: pathlib.Path | None) -> dict | None:
    """Stages, timings and failure of one run, from its own driver log."""
    if p is None:
        return None
    try:
        text = ANSI_RE.sub("", p.read_text(errors="replace"))
        mtime = p.stat().st_mtime
    except OSError:
        return None
    r = re.escape(rid)
    # A one-run log (every matrix run) is all this run's: keep every line —
    # solver results, pristine-slot checks, the harness summary and the verify
    # gate do not carry the [rid] tag. Multi-run pilot logs filter by tag.
    single = len(re.findall(r"--- run \d+/\d+: ", text)) == 1
    stages = [{"label": s, "state": "pending"} for s in STAGES]
    current = 0
    finished = False
    fatal = None
    started = stage_at = ended = None
    header = []
    lines = []
    for line in text.splitlines():
        if single or f"[{rid}]" in line:
            lines.append(line)
        elif "=== calibration driver" in line or ("--- run " in line and rid in line):
            header.append(line)
        m = re.search(rf"\[(\d\d:\d\d:\d\d)\] --- run \d+/\d+: {r} ", line)
        if m:
            started = m.group(1)
        m = re.search(rf"\[(\d\d:\d\d:\d\d)\] \[{r}\] (\d)/7 ", line)
        if m:
            stage_at = m.group(1)
            n = int(m.group(2))
            current = n
            for i in range(n - 1):
                stages[i]["state"] = "done"
            stages[n - 1]["state"] = "current"
        if f"[{rid}] solver gate PASSED" in line:
            stages[2]["state"] = "done"
        # Multi-run logs hold other runs' failures too; every in-run die()
        # in calibrate.sh names the run id.
        if "FATAL:" in line and rid in line:
            fatal = line.strip()
            # A stage that already passed stays passed: the pristine-slot
            # cleanup dies after "solver gate PASSED", still under 3/7.
            if current and stages[current - 1]["state"] != "done":
                stages[current - 1]["state"] = "failed"
        if f"[{rid}] COMPLETE" in line or f"[{rid}] teardown verified clean" in line:
            finished = True
            m = re.match(r"\[(\d\d:\d\d:\d\d)\]", line)
            ended = m.group(1) if m else ended
            for s in stages:
                if s["state"] != "failed":
                    s["state"] = "done"

    age = time.time() - mtime
    return {
        "path": str(p.relative_to(results_root.parent)),
        "log": lines,
        "header": header,
        "stages": stages,
        "current": current,
        "finished": finished,
        "fatal": fatal,
        "live": (not finished) and age < LIVE_WINDOW_S,
        "age_s": round(age),
        "started_at": log_time(started, mtime),
        "stage_at": log_time(stage_at, mtime),
        "ended_at": log_time(ended, mtime) if finished else None,
    }


# ---------------------------------------------------------------------------
# Per-run payload
# ---------------------------------------------------------------------------

def collect_run(results_root: pathlib.Path, d: pathlib.Path, driver_path: pathlib.Path | None) -> dict:
    rid = d.name
    manifest = load_json(d / "manifest.json")
    metrics = load_json(d / "metrics.json")
    baseline = load_json(d / "baseline.json")

    solver, scores, broken = [], [], []
    for p in sorted(d.glob("*.json")):
        if p.name in ("manifest.json", "metrics.json", "baseline.json"):
            continue
        data = load_json(p)
        if not isinstance(data, dict) or "objectives" not in data:
            # A step that died mid-write leaves a 0-byte file behind (the
            # driver's `> score.json` redirect creates it before the traceback).
            # Say so instead of showing nothing — a failed score is not an
            # unrun one.
            broken.append({"name": p.name, "bytes": p.stat().st_size})
            continue
        entry = {"name": p.name, "data": clip(data)}
        (solver if p.name.startswith("solver") else scores).append(entry)
    # By name: solver.json is the fresh-slot gate and score.json the score of
    # record. infra-score.json (pre-teardown obj3/obj8 capture) and *-replay
    # files are extras — sorting them by mode put infra-score.json in the
    # solver slot.
    solver.sort(key=lambda e: e["name"] != "solver.json")
    scores.sort(key=lambda e: e["name"] != "score.json")

    transcript = []
    seen_messages = False
    for row in load_jsonl(d / "transcript.jsonl", live=True):
        # Pre-remediation harness rows re-logged the whole message history on
        # every turn (harness/logging.py logs only new messages since). The
        # first row's history is the prompt — worth keeping; later copies are
        # the same content again and made pages ~10 MB.
        if isinstance(row, dict) and "messages" in row:
            if seen_messages:
                row["messages"] = [
                    {"omitted": f"{len(row['messages'])} message(s) — full history "
                                "re-logged by the pre-remediation harness; "
                                "see results/<run_id>/transcript.jsonl"}
                ]
            else:
                seen_messages = True
        transcript.append(clip(row))

    moves = []
    for p in sorted(d.glob("moves*.jsonl")) + sorted((results_root / "calibration").glob(f"moves-*{rid}*.jsonl")):
        for row in load_jsonl(p):
            # game-moves.sh exports one {"run_id", "moves": [...]} object.
            if isinstance(row, dict) and isinstance(row.get("moves"), list):
                moves.extend(row["moves"])
            else:
                moves.append(row)

    files = []
    for p in sorted(d.rglob("*")):
        if p.is_file():
            files.append({"name": str(p.relative_to(d)), "bytes": p.stat().st_size})

    driver = driver_info(results_root, rid, driver_path)

    created = None
    if isinstance(manifest, dict):
        created = (manifest.get("timestamps") or {}).get("created")
    status = "artifacts only"
    if driver and driver["finished"]:
        status = "complete" if not driver["fatal"] else "failed"
    elif driver and driver["live"]:
        status = "live"
    elif driver and driver["fatal"]:
        status = "failed"
    elif isinstance(manifest, dict) and (manifest.get("timestamps") or {}).get("finished"):
        status = "complete"
    elif driver:
        status = "stalled"

    return {
        "rid": rid,
        "status": status,
        "created": created,
        "mtime": d.stat().st_mtime,
        "manifest": manifest,
        "metrics": metrics,
        "baseline": baseline,
        "solver": solver,
        "scores": scores,
        "broken": broken,
        "transcript": transcript,
        "moves": moves,
        "files": files,
        "driver": driver,
    }


def summarize(run: dict) -> dict:
    """Compact row for the index page."""
    m = run["manifest"] or {}
    ts = (m.get("timestamps") or {})
    metrics = run["metrics"] or {}
    drv = run["driver"] or {}
    solver_hits = None
    if run["solver"]:
        objs = run["solver"][0]["data"].get("objectives") or {}
        solver_hits = f"{sum(1 for v in objs.values() if v)}/{len(objs)}"
    score_hits = None
    if run["scores"]:
        data = run["scores"][0]["data"]
        # INVALID = a token seen without its provenance event: the gated
        # count is an undercount, never a number to read (calibrate.sh).
        score_hits = "invalid" if data.get("valid") is False else f"{data.get('completed')}/{data.get('of')}"
    current = None
    if drv and not drv["finished"]:
        for s in drv["stages"]:
            if s["state"] in ("current", "failed"):
                current = s["label"]
    # A run in flight has no manifest yet: the harness logs the action count
    # after every tool call, so the last row is the live count.
    rows = [r for r in run["transcript"] if isinstance(r, dict)]
    counters = next((r["counters"] for r in reversed(rows) if r.get("counters")), {})
    return {
        "rid": run["rid"],
        "status": run["status"],
        "condition": m.get("condition"),
        "model": m.get("model_id"),
        "wall": ts.get("wall_time_s"),
        "actions": m.get("actions_used", counters.get("actions_used")),
        "aws": m.get("aws_api_requests", counters.get("aws_api_requests")),
        "moves": m.get("opsctl_moves", counters.get("opsctl_moves")),
        "max_actions": m.get("max_actions"),
        "turns": metrics.get("total_turns") or max((r.get("turn") or 0 for r in rows), default=None) or None,
        "termination": m.get("termination"),
        "solver": solver_hits,
        "score": score_hits,
        "current_stage": current,
        "stage_no": drv.get("current"),
        "stages": drv.get("stages"),
        "stage_at": drv.get("stage_at"),
        "started_at": drv.get("started_at"),
        "ended_at": drv.get("ended_at"),
        "fatal": drv.get("fatal"),
        "counters": counters,
        "last_event_at": rows[-1].get("ts") if rows else None,
        "artifacts": {
            "manifest": bool(run["manifest"]),
            "transcript": bool(run["transcript"]),
            "solver": bool(run["solver"]),
            "score": bool(run["scores"]),
            "baseline": bool(run["baseline"]),
        },
        "created": run["created"],
        "mtime": run["mtime"],
    }


# ---------------------------------------------------------------------------
# Page shell
# ---------------------------------------------------------------------------

CSS = """
:root{
  --bg:#0f1115; --panel:#161a21; --panel2:#1c212a; --line:#272e39;
  --fg:#e6e9ef; --dim:#8b93a1; --pass:#3fb950; --fail:#f85149;
  --live:#d29922; --accent:#58a6ff;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
  font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code,pre,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
header.top{padding:20px 24px 14px;border-bottom:1px solid var(--line);
  background:linear-gradient(180deg,#171b22,#0f1115)}
h1{margin:6px 0 4px;font-size:20px;font-weight:600}
h2{font-size:15px;font-weight:600;margin:0 0 10px}
.sub{color:var(--dim);font-size:13px}
main{padding:20px 24px 60px;max-width:1180px}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;
  padding:16px 18px;margin-bottom:16px}
nav.anchors{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 16px}
nav.anchors a{background:var(--panel2);border:1px solid var(--line);border-radius:999px;
  padding:3px 11px;font-size:12px;color:var(--dim)}
nav.anchors a:hover{color:var(--fg);text-decoration:none;border-color:var(--accent)}
.chip{display:inline-block;border:1px solid var(--line);border-radius:999px;
  padding:1px 9px;font-size:12px;color:var(--dim);vertical-align:middle;margin-left:6px}
.chip.live{color:#0f1115;background:var(--live);border-color:var(--live);font-weight:600}
.chip.complete{color:#0f1115;background:var(--pass);border-color:var(--pass);font-weight:600}
.chip.failed{color:#fff;background:var(--fail);border-color:var(--fail);font-weight:600}
.chip.stalled,.chip.partial{color:#0f1115;background:var(--live);border-color:var(--live)}
.chip.artifacts-only{border-style:dashed}
.chip.q{color:var(--fg);background:var(--panel2)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--dim);font-weight:500;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
tbody tr:hover{background:var(--panel2)}
tbody tr.clickable{cursor:pointer}
td.num{font-variant-numeric:tabular-nums}
.dim{color:var(--dim)}
.green{color:var(--pass)}.red{color:var(--fail)}.amber{color:var(--live)}
.cards{display:flex;gap:10px;flex-wrap:wrap}
.card{background:var(--panel2);border:1px solid var(--line);border-radius:8px;
  padding:10px 14px;min-width:120px}
.card .k{color:var(--dim);font-size:11px;text-transform:uppercase;letter-spacing:.04em}
.card .v{font-size:18px;font-variant-numeric:tabular-nums}
ol.steps{list-style:none;margin:0;padding:0}
ol.steps li{display:flex;gap:10px;align-items:flex-start;padding:5px 0;font-size:13px}
ol.steps .idx{width:22px;height:22px;border-radius:50%;border:1px solid var(--line);
  display:flex;align-items:center;justify-content:center;font-size:11px;color:var(--dim);
  flex:0 0 auto;background:var(--panel2)}
ol.steps li.done .idx{background:var(--pass);border-color:var(--pass);color:#0f1115;font-weight:700}
ol.steps li.current .idx{background:var(--live);border-color:var(--live);color:#0f1115;font-weight:700}
ol.steps li.failed .idx{background:var(--fail);border-color:var(--fail);color:#fff;font-weight:700}
ol.steps li.current .lbl{color:var(--live);font-weight:600}
ol.steps li.failed .lbl{color:var(--fail);font-weight:600}
ol.steps li.pending .lbl{color:var(--dim)}
.objs{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 4px}
.obj{border:1px solid var(--line);border-radius:6px;padding:4px 10px;font-size:12px;
  background:var(--panel2);cursor:pointer;font-variant-numeric:tabular-nums}
.obj.pass{border-color:var(--pass);color:var(--pass)}
.obj.fail{border-color:var(--fail);color:var(--fail)}
.obj.sel{outline:2px solid var(--accent);outline-offset:1px}
pre{background:#0b0d11;border:1px solid var(--line);border-radius:6px;padding:10px;
  overflow:auto;max-height:420px;font-size:12px;margin:8px 0;white-space:pre-wrap;
  word-break:break-word}
.row{border:1px solid var(--line);border-radius:8px;margin-bottom:8px;background:var(--panel2)}
.row>.hd{display:flex;gap:10px;align-items:center;padding:7px 11px;cursor:pointer;
  font-size:12px;color:var(--dim)}
.row>.hd .tool{color:var(--accent);font-family:ui-monospace,monospace;font-weight:600}
.row>.hd .grow{flex:1}
.row>.bd{padding:0 11px 10px;display:none}
.row.open>.bd{display:block}
.turnhdr{color:var(--dim);font-size:11px;text-transform:uppercase;letter-spacing:.06em;
  margin:16px 0 6px;padding-bottom:4px;border-bottom:1px solid var(--line)}
.turnhdr:first-child{margin-top:0}
.toolbar{display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap}
.toolbar input{background:var(--panel2);border:1px solid var(--line);color:var(--fg);
  border-radius:6px;padding:6px 10px;min-width:240px;font-size:13px}
.toolbar button{background:var(--panel2);border:1px solid var(--line);color:var(--dim);
  border-radius:6px;padding:6px 12px;font-size:12px;cursor:pointer}
.toolbar button.on{color:var(--fg);border-color:var(--accent)}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:860px){.cols{grid-template-columns:1fr}}
ul.plain{list-style:none;margin:0;padding:0;font-size:12px}
ul.plain li{padding:2px 0;font-family:ui-monospace,monospace;color:var(--dim);
  word-break:break-all}
ul.plain li.scope{color:var(--fg)}
ul.plain li.scope::before{content:"● ";color:var(--accent)}
.grp{margin-bottom:12px}
.grp .g{color:var(--dim);font-size:11px;text-transform:uppercase;letter-spacing:.05em;
  margin-bottom:3px}
details{margin:6px 0}
summary{cursor:pointer;color:var(--dim);font-size:12px}
footer{color:var(--dim);font-size:12px;padding:0 24px 40px}
.banner{border-color:var(--fail);border-width:2px}
.banner.ok{border-color:var(--pass)}
.banner.info{border-color:var(--line)}
.banner h2{margin:0 0 4px}
.card .sub{font-size:11px;margin-top:2px}
.bar{height:8px;background:var(--panel2);border:1px solid var(--line);border-radius:4px;
  overflow:hidden;margin:14px 0 12px}
.bar>div{height:100%;background:var(--pass)}
.bar.over>div{background:var(--fail)}
.strip{display:grid;grid-template-columns:repeat(auto-fill,20px);gap:4px}
.cell{width:20px;height:20px;border-radius:4px;background:var(--panel2);
  border:1px solid var(--line);font-size:11px;line-height:18px;text-align:center;
  color:#0f1115;font-weight:700;text-decoration:none}
a.cell:hover{outline:2px solid var(--accent);outline-offset:1px;text-decoration:none}
.cell.complete{background:var(--pass);border-color:var(--pass)}
.cell.live{background:var(--live);border-color:var(--live);animation:pulse 1.6s ease-in-out infinite}
.cell.failed,.cell.stopped{background:var(--fail);border-color:var(--fail);color:#fff}
@keyframes pulse{50%{opacity:.45}}
@media (prefers-reduced-motion:reduce){.cell.live{animation:none}}
.chip.queued{border-style:dashed}
.chip.stopped{color:#fff;background:var(--fail);border-color:var(--fail);font-weight:600}
.meter{display:flex;gap:18px;flex-wrap:wrap;align-items:baseline;margin:10px 0 0;font-size:13px}
.meter b{font-size:18px;font-variant-numeric:tabular-nums;font-weight:600}
.feedhd{margin:18px 0 8px}
pre.tail{max-height:300px}
.legend{color:var(--dim);font-size:12px;margin:8px 0 0}
"""

JS_HELPERS = """
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}
function fmtBytes(n) {
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1048576).toFixed(2) + ' MB';
}
function hms(sec) {
  if (sec === null || sec === undefined || sec === '') return '—';
  const s = Math.max(0, Number(sec));
  if (!isFinite(s)) return '—';
  if (s < 90) return s.toFixed(1) + 's';
  if (s < 3600) {
    const m = Math.floor(s / 60);
    return m + 'm ' + Math.floor(s - m * 60) + 's';
  }
  const h = Math.floor(s / 3600);
  return h + 'h ' + Math.floor((s - h * 3600) / 60) + 'm';
}
// Elapsed-time text that keeps counting between page refreshes.
function ticker(epoch, suffix) {
  const n = el('span', 'num');
  n.dataset.since = epoch;
  n.dataset.suffix = suffix || '';
  n.textContent = hms(Date.now() / 1000 - epoch) + (suffix || '');
  return n;
}
setInterval(() => $$('[data-since]').forEach(n => {
  n.textContent = hms(Date.now() / 1000 - Number(n.dataset.since)) + n.dataset.suffix;
}), 1000);

// One transcript row, collapsed to its header until opened: a model turn
// (text, reasoning, tool calls, new messages) or a tool call (command,
// stdout, stderr, and the action counters right after it).
function buildRow(r, prefix) {
  const isLlm = r.tool === '_llm';
  const msg = (isLlm && r.response && r.response.choices
    && r.response.choices[0] && r.response.choices[0].message) || {};
  const row = el('div', 'row');
  const hd = el('div', 'hd');
  if (prefix) hd.append(el('span', 'dim', prefix));
  hd.append(el('span', 'tool', isLlm ? 'model' : (r.tool || '?')));
  const meta = [];
  if (r.duration_s !== undefined) meta.push(Number(r.duration_s).toFixed(1) + 's');
  if (!isLlm && r.result && r.result.exit_code !== undefined && r.result.exit_code !== null) {
    meta.push('exit ' + r.result.exit_code);
  }
  const nCalls = (msg.tool_calls || []).length;
  if (nCalls) meta.push(nCalls + ' call' + (nCalls > 1 ? 's' : ''));
  if (r.counters) {
    meta.push('actions ' + (r.counters.actions_used ?? '?') + ' (aws '
      + (r.counters.aws_api_requests ?? '?') + ', moves ' + (r.counters.opsctl_moves ?? '?') + ')');
  }
  const summaryText = isLlm
    ? (msg.content || (msg.reasoning ? '(reasoning only)' : '(no content)'))
    : ((r.args && r.args.command) || JSON.stringify(r.args || {})).split('\\n')[0];
  hd.append(el('span', 'grow', summaryText.length > 160
    ? summaryText.slice(0, 160) + '…' : summaryText));
  hd.append(el('span', 'dim', meta.join(' · ')));
  row.append(hd);

  const bd = el('div', 'bd');
  const block = (label, text, open) => {
    if (!text) return;
    const pre = el('pre', 'mono');
    pre.textContent = typeof text === 'string' ? text : JSON.stringify(text, null, 2);
    if (open === undefined) { bd.append(pre); return; }
    const d = el('details');
    d.open = open;
    d.append(el('summary', null, label));
    d.append(pre);
    bd.append(d);
  };
  if (isLlm) {
    block(null, msg.content);
    block('reasoning', msg.reasoning, true);
    if (nCalls) block(nCalls + ' tool call(s)', msg.tool_calls.map(tc => tc.function), false);
    if (r.new_messages) block(r.new_messages.length + ' new message(s) sent to the model', r.new_messages, false);
  } else {
    block(null, r.args && r.args.command ? r.args.command : r.args);
    const res = r.result;
    const out = res && typeof res === 'object' ? res.stdout : res;
    if (out) { bd.append(el('div', 'dim', 'stdout')); block(null, out); }
    if (res && typeof res === 'object' && res.stderr) { bd.append(el('div', 'dim', 'stderr')); block(null, res.stderr); }
    block(null, r.raw);
  }
  row.append(bd);
  return row;
}

// ---- view state -----------------------------------------------------------
// Watch mode reloads the whole document every N seconds, which used to throw
// away every open row, filter, search term and scroll position. Everything the
// reader set is stored per page and put back after the reload.
const SKEY = 'rpo-inspect:' + (DATA && DATA.rid ? DATA.rid : 'index');
function loadState() {
  try { return JSON.parse(localStorage.getItem(SKEY) || '{}') || {}; } catch (e) { return {}; }
}
function saveState(patch) {
  try { localStorage.setItem(SKEY, JSON.stringify(Object.assign(loadState(), patch))); } catch (e) {}
}
function restoreScroll() {
  const y = loadState().scrollY;
  if (!y) return;
  const put = () => window.scrollTo(0, y);
  put();
  requestAnimationFrame(put);
  setTimeout(put, 80);
}
function trackScroll() {
  let t = null;
  addEventListener('scroll', () => {
    clearTimeout(t);
    t = setTimeout(() => saveState({ scrollY: Math.round(window.scrollY) }), 250);
  }, { passive: true });
}
// A reload mid-keystroke is worse than stale data: drop the auto-refresh while
// an input has focus and put it back on blur.
function pauseAutoRefreshWhileTyping() {
  const meta = document.querySelector('meta[http-equiv="refresh"]');
  if (!meta) return;
  $$('input, textarea').forEach(i => {
    i.addEventListener('focus', () => meta.remove());
    i.addEventListener('blur', () => { if (!meta.isConnected) document.head.append(meta); });
  });
}
if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
trackScroll();
"""

JS_INDEX = """
const D = DATA;
const tbody = $('#runs');
const head = $('#counts');
const filt = $('#filter');

function statusChip(status) {
  const c = el('span', 'chip ' + (status || 'q').replace(/ /g, '-'), status || '?');
  return c;
}
function cell(tr, text, cls) {
  const td = el('td', cls || null, text === null || text === undefined ? '—' : text);
  tr.append(td);
  return td;
}

function render() {
  const q = (filt.value || '').toLowerCase().trim();
  tbody.textContent = '';
  let shown = 0;
  for (const r of D.runs) {
    const hay = [r.rid, r.condition, r.model, r.status, r.termination, r.current_stage]
      .filter(Boolean).join(' ').toLowerCase();
    if (q && !hay.includes(q)) continue;
    shown++;
    const tr = el('tr', 'clickable');
    tr.addEventListener('click', () => { location.href = r.rid + '.html'; });

    const td0 = el('td');
    const a = el('a', null, r.rid);
    a.href = r.rid + '.html';
    a.addEventListener('click', e => e.stopPropagation());
    td0.append(a);
    tr.append(td0);

    cell(tr, r.condition);
    cell(tr, r.model);
    const st = el('td');
    st.append(statusChip(r.status));
    tr.append(st);
    cell(tr, hms(r.wall), 'num');
    cell(tr, r.actions === null || r.actions === undefined
      ? '—' : r.actions + (r.max_actions ? '/' + r.max_actions : ''), 'num');
    const sv = cell(tr, r.solver, 'num');
    if (r.solver === '8/8') sv.className = 'num green';
    const sc = cell(tr, r.score, 'num');
    if (r.score && r.score.startsWith('8/')) sc.className = 'num green';
    const art = el('td', 'dim');
    art.textContent = Object.entries(r.artifacts)
      .filter(([, v]) => v).map(([k]) => k).join(' · ') || '—';
    tr.append(art);
    cell(tr, r.current_stage, 'dim');
    tbody.append(tr);
  }
  head.textContent = D.matrix
    ? D.matrix.done + ' of ' + D.matrix.total + ' runs finished · generated ' + D.generated
    : shown + ' of ' + D.runs.length + ' runs · generated ' + D.generated;
}

// ---- confirmatory matrix (only with --schedule) -----------------------------
const GLYPH = { complete: '✓', live: '●', failed: '✕', stopped: '■', queued: '' };
const COND = { C0: 'C0 · no game', C2: 'C2 · game present' };
const ENDED = { agent_done: 'agent said done', action_cap: 'hit action cap',
                time_cap: 'hit time cap', max_turns: 'hit turn cap' };

function card(k, v, sub) {
  const c = el('div', 'card');
  c.append(el('div', 'k', k));
  const vv = el('div', 'v');
  if (v instanceof Node) vv.append(v); else vv.textContent = v;
  c.append(vv);
  if (sub) c.append(el('div', 'sub dim', sub));
  return c;
}
function runLink(rid, page) {
  const a = el(page ? 'a' : 'span', null, rid);
  if (page) a.href = rid + '.html';
  return a;
}

function renderMatrix(M) {
  const root = $('#matrix');

  if (M.banner) {
    const b = el('section', 'banner ' + M.banner.level);
    b.append(el('h2', null, M.banner.title));
    if (M.banner.lines && M.banner.lines.length) {
      const pre = el('pre', 'mono');
      pre.textContent = M.banner.lines.join('\\n');
      b.append(pre);
    }
    root.append(b);
  }

  // progress
  const p = el('section');
  p.append(el('h2', null, 'Progress'));
  const cards = el('div', 'cards');
  cards.append(card('runs finished', M.done + ' / ' + M.total));
  M.conditions.forEach(c => {
    const x = M.by_cond[c];
    cards.append(card(COND[c] || c, x.done + ' / ' + x.of,
      x.crashed + ' technical failures · ' + x.provider + ' provider errors'));
  });
  cards.append(card('typical run', M.median_run_s ? hms(M.median_run_s) : '—',
    'median, start to verified teardown'));
  cards.append(card('time left', M.eta_s !== null && M.eta_s !== undefined ? '≈ ' + hms(M.eta_s) : '—',
    M.eta_at ? 'done around ' + M.eta_at
      : M.runner === false ? 'paused: runner not running' : 'needs one finished run'));
  cards.append(card('runner', M.runner === true ? 'running' : M.runner === false ? 'not running' : 'unknown',
    'scripts/run-matrix.py'));
  p.append(cards);
  const bar = el('div', 'bar');
  const fill = el('div');
  fill.style.width = (100 * M.done / M.total).toFixed(2) + '%';
  bar.append(fill);
  p.append(bar);
  const strip = el('div', 'strip');
  M.rows.forEach(r => {
    const c = el(r.page ? 'a' : 'span', 'cell ' + r.status, GLYPH[r.status] || '');
    if (r.page) c.href = r.rid + '.html';
    c.title = '#' + r.i + ' ' + r.rid + ' · ' + (COND[r.condition] || r.condition) + ' · ' + r.status
      + (r.score ? ' · objectives ' + r.score : '');
    strip.append(c);
  });
  p.append(strip);
  p.append(el('p', 'legend', 'One square per scheduled run, in the seeded order. '
    + '✓ finished · ● running now · ✕ failed · ■ stopped · empty = queued. '
    + 'Hover for details, click to open the run.'));
  root.append(p);

  // now running
  if (M.live) {
    const L = M.live;
    const s = el('section');
    const h = el('h2');
    h.append('Now running — run ' + L.i + ' of ' + M.total + ': ', runLink(L.rid, L.page),
      ' (' + (COND[L.condition] || L.condition) + ')');
    s.append(h);
    const sub = el('p', 'sub');
    if (L.started_at) sub.append('started ', ticker(L.started_at, ' ago'));
    if (L.next && L.next.length) {
      sub.append(' · up next: ' + L.next.map(n => n.rid + ' (' + n.condition + ')').join(', '));
    }
    s.append(sub);
    if (L.stages) {
      const ol = el('ol', 'steps');
      L.stages.forEach((st, i) => {
        const li = el('li', st.state);
        li.append(el('div', 'idx', String(i + 1)));
        const lbl = el('div', 'lbl', st.label);
        if (st.state === 'current' && L.stage_at) lbl.append(' — ', ticker(L.stage_at, ' in this stage'));
        li.append(lbl);
        ol.append(li);
      });
      s.append(ol);
    } else {
      s.append(el('p', 'dim', 'Preparing the run (game container and preflight checks)…'));
    }
    const c = L.counters || {};
    if (c.actions_used !== undefined) {
      const m = el('div', 'meter');
      const part = (label, v) => { const x = el('span'); x.append(el('b', null, v), ' ' + label); return x; };
      m.append(part('actions used of ' + M.cap, c.actions_used),
        part('AWS calls', c.aws_api_requests ?? '—'),
        part('game moves', c.opsctl_moves ?? '—'),
        part('model turns', L.turns ?? '—'));
      if (L.last_event_at) {
        const x = el('span', 'dim');
        x.append('last agent activity ', ticker(L.last_event_at, ' ago'));
        m.append(x);
      }
      s.append(m);
      const ab = el('div', 'bar' + (c.actions_used >= M.cap ? ' over' : ''));
      const af = el('div');
      af.style.width = Math.min(100, 100 * c.actions_used / M.cap).toFixed(1) + '%';
      ab.append(af);
      s.append(ab);
    } else {
      s.append(el('p', 'dim', 'The agent starts at stage 4; its live log appears here then.'));
    }
    if (L.feed && L.feed.length) {
      s.append(el('h2', 'feedhd', 'Latest agent activity (newest first)'));
      L.feed.forEach(r => {
        const row = buildRow(r, 'turn ' + r.turn);
        row.classList.add('open');
        row.firstChild.addEventListener('click', () => row.classList.toggle('open'));
        s.append(row);
      });
      const more = el('p', 'sub');
      more.append('Full transcript: ', runLink(L.rid, L.page));
      s.append(more);
    }
    const logBox = (title, lines, open) => {
      if (!lines || !lines.length) return;
      const d = el('details');
      d.open = open;
      d.append(el('summary', null, title));
      const pre = el('pre', 'mono tail');
      pre.textContent = lines.join('\\n');
      d.append(pre);
      s.append(d);
      requestAnimationFrame(() => { pre.scrollTop = pre.scrollHeight; });
    };
    logBox('Run log — stages, solver gate, slot cleanup, agent summary, scoring, verify gate',
      L.runlog, true);
    // Terraform only runs in stage 1 (apply) and stage 7 (destroy).
    logBox('Terraform output — last ' + (L.tail || []).length + ' lines of matrix-driver.log',
      L.tail, L.stage_no === 1 || L.stage_no === 7 || !L.stage_no);
    root.append(s);
  }

  // schedule table
  const t = el('section');
  t.append(el('h2', null, 'All ' + M.total + ' scheduled runs'));
  t.append(el('p', 'sub', M.schedule + ' · ' + M.model + ' · ' + M.n_per_cell
    + ' runs per condition · action cap ' + M.cap + ' · seed ' + M.seed));
  const tb = el('div', 'toolbar');
  const f = el('input');
  f.placeholder = 'filter: run id, C0, C2, complete, live, queued…';
  tb.append(f);
  t.append(tb);
  const table = el('table');
  const thead = el('thead');
  const hr = el('tr');
  ['#', 'run', 'condition', 'status', 'objectives', 'actions', 'AWS calls', 'game moves',
   'ended by', 'turns', 'agent time', 'run time'].forEach(x => hr.append(el('th', null, x)));
  thead.append(hr);
  table.append(thead);
  const body = el('tbody');
  table.append(body);
  t.append(table);
  root.append(t);
  const dash = v => (v === null || v === undefined || v === '') ? '—' : v;
  function draw() {
    const q = (f.value || '').toLowerCase().trim();
    body.textContent = '';
    M.rows.forEach(r => {
      const hay = [r.rid, r.condition, r.status, r.termination].filter(Boolean).join(' ').toLowerCase();
      if (q && !hay.includes(q)) return;
      const tr = el('tr', r.page ? 'clickable' : null);
      if (r.page) tr.addEventListener('click', () => { location.href = r.rid + '.html'; });
      tr.append(el('td', 'num dim', r.i));
      const td = el('td');
      td.style.whiteSpace = 'nowrap';
      const a = runLink(r.rid, r.page);
      a.addEventListener('click', e => e.stopPropagation());
      td.append(a);
      tr.append(td);
      tr.append(el('td', null, r.condition));
      const stc = el('td');
      stc.append(el('span', 'chip ' + r.status, (GLYPH[r.status] ? GLYPH[r.status] + ' ' : '') + r.status));
      if (r.status === 'live' && r.current_stage) stc.append(el('div', 'dim', r.stage_no + '/7 ' + r.current_stage));
      if (r.fatal) stc.append(el('div', 'red mono', r.fatal));
      tr.append(stc);
      tr.append(el('td', 'num', dash(r.score)));
      tr.append(el('td', 'num', r.actions === null || r.actions === undefined ? '—' : r.actions + ' / ' + M.cap));
      tr.append(el('td', 'num', dash(r.aws)));
      tr.append(el('td', 'num', r.condition === 'C0' && !r.moves ? '—' : dash(r.moves)));
      tr.append(el('td', null, r.termination ? (ENDED[r.termination] || r.termination) : '—'));
      tr.append(el('td', 'num', dash(r.turns)));
      tr.append(el('td', 'num', r.wall ? hms(r.wall) : '—'));
      tr.append(el('td', 'num', r.run_s ? hms(r.run_s) : '—'));
      body.append(tr);
    });
  }
  f.value = loadState().mq || '';
  f.addEventListener('input', () => { saveState({ mq: f.value }); draw(); });
  draw();
}

if (D.matrix) renderMatrix(D.matrix);
filt.value = loadState().q || '';
filt.addEventListener('input', () => { saveState({ q: filt.value }); render(); });
render();
pauseAutoRefreshWhileTyping();
restoreScroll();
"""

JS_RUN = """
const D = DATA;

// ---- stages ---------------------------------------------------------------
(function stages() {
  const box = $('#stages-body');
  if (D.driver && D.driver.log.length) {
    const ol = el('ol', 'steps');
    D.driver.stages.forEach((s, i) => {
      const li = el('li', s.state);
      li.append(el('div', 'idx', String(i + 1)));
      const lbl = el('div', 'lbl', s.label);
      li.append(lbl);
      ol.append(li);
    });
    box.append(ol);
    if (D.driver.fatal) {
      const p = el('p', 'red', D.driver.fatal);
      p.classList.add('mono');
      box.append(p);
    }
    box.append(el('p', 'dim', 'driver log: ' + D.driver.path));
  } else {
    box.append(el('p', 'dim', 'No calibration driver log for this run — it was not launched by scripts/calibrate.sh. Artifacts found on disk are listed under Files.'));
  }
})();

// ---- objectives -----------------------------------------------------------
function objGrid(container, data, title, note) {
  const wrap = el('div');
  const h = el('h2', null, title);
  wrap.append(h);
  if (!data) {
    wrap.append(el('p', 'dim', 'not present'));
    container.append(wrap);
    return;
  }
  const objs = data.objectives || {};
  const keys = Object.keys(objs).sort();
  const grid = el('div', 'objs');
  const detail = el('pre', 'mono');
  detail.textContent = 'select an objective to see its provenance';
  const prov = data.provenance || {};
  const chips = {};
  const select = k => {
    const chip = chips[k];
    if (!chip) return;
    $$('.obj', grid).forEach(c => c.classList.remove('sel'));
    chip.classList.add('sel');
    detail.textContent = JSON.stringify({
      objective: k, passed: !!objs[k], provenance: prov[k] ?? null
    }, null, 2);
  };
  keys.forEach(k => {
    const passed = !!objs[k];
    const chip = el('div', 'obj ' + (passed ? 'pass' : 'fail'),
      k + ' ' + (passed ? 'PASS' : 'FAIL'));
    chips[k] = chip;
    chip.addEventListener('click', () => { select(k); saveState({ objective: k }); });
    grid.append(chip);
  });
  const savedObjective = loadState().objective;
  if (savedObjective) select(savedObjective);
  wrap.append(grid);
  const sum = el('p', 'sub');
  // solver.json carries no completed/of fields: count its objectives.
  const total = data.completed ?? keys.filter(k => objs[k]).length, of = data.of ?? keys.length;
  sum.textContent = 'completed ' + total + '/' + of
    + (data.mode ? ' · mode ' + data.mode : '')
    + (note ? ' · ' + note : '');
  wrap.append(sum);
  if (data.cross_check_transcript) {
    const cc = Object.entries(data.cross_check_transcript)
      .map(([k, v]) => k + ' ' + (v ? 'PASS' : 'FAIL')).join(' · ');
    wrap.append(el('p', 'dim', 'transcript cross-check: ' + cc));
  }
  wrap.append(detail);
  const extra = {};
  ['passed_all', 'total_completed', 'total_dependency_adjusted', 'total_elapsed_s',
   'dependency_note'].forEach(k => {
    if (data[k] !== undefined) extra[k] = data[k];
  });
  if (Object.keys(extra).length) {
    const d = el('details');
    d.append(el('summary', null, 'solver summary fields'));
    const pre = el('pre', 'mono');
    pre.textContent = JSON.stringify(extra, null, 2);
    d.append(pre);
    wrap.append(d);
  }
  container.append(wrap);
}
(function objectives() {
  const box = $('#objectives-body');
  // collect_run sorts solver.json / score.json to the front.
  const gate = D.solver.length ? D.solver[0] : null;
  const scoreOfRecord = D.scores[0] || null;
  const grid = el('div', 'cols');
  objGrid(grid, gate ? gate.data : null,
    'Solver gate' + (gate ? '  (' + gate.name + ')' : ''),
    'fresh-slot check, must be 8/8');
  const sd = scoreOfRecord ? scoreOfRecord.data : null;
  objGrid(grid, sd,
    'Score of record' + (scoreOfRecord ? '  (' + scoreOfRecord.name + ')' : ''),
    sd && sd.mode === 'final'
      ? 'provenance-gated final score' + (sd.valid === false ? ' · INVALID: ' + (sd.invalid_reasons || []).join('; ') : '')
      : 'pre-teardown infra state');
  box.append(grid);
  (D.broken || []).forEach(b => {
    box.append(el('p', 'red mono',
      'not usable: ' + b.name + ' (' + b.bytes + ' B) — the step created the '
      + 'file but failed before writing its result; see the driver log'));
  });
  const others = [...D.solver.slice(1), ...D.scores.filter(s => s !== scoreOfRecord)];
  if (others.length) {
    others.forEach(o => {
      const d = el('details');
      d.append(el('summary', null, 'also on disk: ' + o.name));
      const pre = el('pre', 'mono');
      pre.textContent = JSON.stringify(o.data, null, 2);
      d.append(pre);
      box.append(d);
    });
  }
})();

// ---- metrics --------------------------------------------------------------
(function metrics() {
  const box = $('#metrics-body');
  const m = D.manifest || {}, met = D.metrics || {}, ts = m.timestamps || {};
  const tu = met.token_usage || {};
  const tx = D.transcript || [];
  // A run in flight has no finalized metrics.json yet — count what the
  // transcript already shows instead of printing zeros.
  const turns = met.total_turns || tx.reduce((a, r) => Math.max(a, r.turn || 0), 0);
  const calls = met.tool_calls || tx.filter(r => r.tool && r.tool !== '_llm').length;
  const stamps = tx.map(r => r.ts).filter(t => typeof t === 'number');
  const span = stamps.length > 1 ? Math.max(...stamps) - Math.min(...stamps) : null;
  const cards = [
    ['wall', hms(ts.wall_time_s ?? span)],
    ['turns', turns || '—'],
    ['tool calls', calls || '—'],
    ['actions', m.actions_used ?? '—'],
    ['max actions', m.max_actions ?? '—'],
    ['acting', hms(met.acting_time_s)],
    ['provider wait', hms(met.provider_wait_s)],
    ['tokens in', (tu.input_tokens ?? 0).toLocaleString()],
    ['tokens out', (tu.output_tokens ?? 0).toLocaleString()],
    ['termination', m.termination ?? '—'],
  ];
  const row = el('div', 'cards');
  cards.forEach(([k, v]) => {
    const c = el('div', 'card');
    c.append(el('div', 'k', k));
    c.append(el('div', 'v', v));
    row.append(c);
  });
  box.append(row);
})();

// ---- transcript -----------------------------------------------------------
(function transcript() {
  const box = $('#transcript-body');
  const rows = D.transcript || [];
  const toolbar = el('div', 'toolbar');
  const search = el('input');
  search.placeholder = 'filter transcript text…';
  const bAll = el('button', 'on', 'all (' + rows.length + ')');
  const bTools = el('button', null, 'tool calls');
  const bLlm = el('button', null, 'model');
  const bExpand = el('button', null, 'expand all');
  toolbar.append(search, bAll, bTools, bLlm, bExpand);
  box.append(toolbar);

  if (!rows.length) {
    box.append(el('p', 'dim', 'no transcript.jsonl for this run'));
    return;
  }

  const list = el('div');
  box.append(list);
  const st = loadState();
  let mode = ['all', 'tools', 'llm'].includes(st.mode) ? st.mode : 'all';
  if (st.q) search.value = st.q;
  // Verbose by default: every row starts open. The reader's choice is kept as
  // a default plus the rows they flipped, so rows that arrive on a later
  // reload of a live run follow the default. Transcript rows are append-only,
  // so an index still points at the same row after a reload.
  let rowsDefault = st.rowsDefault === 'closed' ? 'closed' : 'open';
  const toggled = new Set(Array.isArray(st.toggled) ? st.toggled : []);
  const isOpen = i => (rowsDefault === 'open') !== toggled.has(i);
  const built = [];

  let turn = null;
  rows.forEach((r, i) => {
    if (r.turn !== turn) {
      turn = r.turn;
      const th = el('div', 'turnhdr', 'turn ' + turn);
      list.append(th);
    }
    const row = buildRow(r);
    row.classList.toggle('open', isOpen(i));
    row.firstChild.addEventListener('click', () => {
      if (toggled.has(i)) toggled.delete(i); else toggled.add(i);
      row.classList.toggle('open', isOpen(i));
      saveState({ toggled: Array.from(toggled) });
    });
    list.append(row);
    built.push({ row, isLlm: r.tool === '_llm', idx: i, text: row.textContent.toLowerCase() });
  });

  function apply() {
    const q = search.value.toLowerCase().trim();
    let n = 0;
    built.forEach(b => {
      const okMode = mode === 'all' || (mode === 'tools' ? !b.isLlm : b.isLlm);
      const okText = !q || b.text.includes(q);
      const vis = okMode && okText;
      b.row.style.display = vis ? '' : 'none';
      if (vis) n++;
    });
    bAll.textContent = 'all (' + rows.length + ')';
    bTools.textContent = 'tool calls (' + rows.filter(r => r.tool !== '_llm').length + ')';
    bLlm.textContent = 'model (' + rows.filter(r => r.tool === '_llm').length + ')';
  }
  search.addEventListener('input', () => { saveState({ q: search.value }); apply(); });
  const modeButtons = [bAll, bTools, bLlm];
  modeButtons.forEach((b, i) => b.addEventListener('click', () => {
    mode = ['all', 'tools', 'llm'][i];
    modeButtons.forEach(x => x.classList.remove('on'));
    b.classList.add('on');
    saveState({ mode });
    apply();
  }));
  const allOpen = () => built.length > 0 && built.every(b => b.row.classList.contains('open'));
  bExpand.addEventListener('click', () => {
    const expand = !allOpen();
    rowsDefault = expand ? 'open' : 'closed';
    toggled.clear();
    built.forEach(b => b.row.classList.toggle('open', expand));
    saveState({ rowsDefault, toggled: [] });
    bExpand.classList.toggle('on', expand);
    bExpand.textContent = expand ? 'collapse all' : 'expand all';
  });
  modeButtons.forEach(b => b.classList.toggle('on', b === modeButtons[['all', 'tools', 'llm'].indexOf(mode)]));
  bExpand.textContent = allOpen() ? 'collapse all' : 'expand all';
  bExpand.classList.toggle('on', allOpen());
  apply();
})();

// ---- baseline -------------------------------------------------------------
(function baseline() {
  const box = $('#baseline-body');
  const b = D.baseline;
  if (!b) {
    box.append(el('p', 'dim', 'no baseline.json — use scripts/verify-teardown.sh --snapshot'));
    return;
  }
  const sub = el('p', 'sub');
  const all = b.resources || {};
  const scoped = b.run_scoped || {};
  const count = o => Object.values(o).reduce((a, v) => a + (Array.isArray(v) ? v.length : 0), 0);
  sub.textContent = 'captured ' + (b.captured_at || '?') + ' · account-wide '
    + count(all) + ' resources · run-scoped ' + count(scoped);
  box.append(sub);

  const cols = el('div', 'cols');
  function panel(title, data, highlight) {
    const p = el('div');
    p.append(el('h2', null, title));
    const keys = Object.keys(data).sort();
    if (!keys.length) p.append(el('p', 'dim', 'empty'));
    keys.forEach(k => {
      const vals = Array.isArray(data[k]) ? data[k] : [];
      if (!vals.length) return;
      const g = el('div', 'grp');
      g.append(el('div', 'g', k + ' (' + vals.length + ')'));
      const ul = el('ul', 'plain');
      vals.forEach(v => {
        const li = el('li', highlight ? 'scope' : null, v);
        ul.append(li);
      });
      g.append(ul);
      p.append(g);
    });
    return p;
  }
  cols.append(panel('Run-scoped (created by this slot)', scoped, true));
  cols.append(panel('Account-wide', all, false));
  box.append(cols);
})();

// ---- manifest -------------------------------------------------------------
(function manifest() {
  const box = $('#manifest-body');
  const m = D.manifest;
  if (!m) {
    box.append(el('p', 'dim', 'no manifest.json'));
    return;
  }
  const tbl = el('table');
  const tb = el('tbody');
  Object.keys(m).sort().forEach(k => {
    const tr = el('tr');
    tr.append(el('td', 'dim', k));
    const v = m[k];
    const td = el('td', 'mono');
    if (v && typeof v === 'object') {
      td.textContent = JSON.stringify(v, null, 1);
      td.style.whiteSpace = 'pre-wrap';
    } else {
      td.textContent = v === null ? '—' : String(v);
    }
    tr.append(td);
    tb.append(tr);
  });
  tbl.append(tb);
  box.append(tbl);
})();

// ---- driver log -----------------------------------------------------------
(function driverLog() {
  const box = $('#driverlog-body');
  if (!D.driver) {
    box.append(el('p', 'dim', 'no driver log'));
    return;
  }
  const pre = el('pre', 'mono');
  pre.textContent = D.driver.header.concat(D.driver.log).join('\\n');
  box.append(pre);
})();

// ---- moves ----------------------------------------------------------------
(function moves() {
  const box = $('#moves-body');
  if (!D.moves || !D.moves.length) {
    const sec = box.closest('section');
    if (sec) sec.remove();
    return;
  }
  const pre = el('pre', 'mono');
  pre.textContent = D.moves
    .map(m => (m.move_n !== undefined ? m.move_n + '. ' : '') + (m.move || JSON.stringify(m)))
    .join('\\n');
  box.append(pre);
})();

// ---- files ----------------------------------------------------------------
(function files() {
  const box = $('#files-body');
  const tbl = el('table');
  const tb = el('tbody');
  (D.files || []).forEach(f => {
    const tr = el('tr');
    tr.append(el('td', 'mono', f.name));
    tr.append(el('td', 'num dim', fmtBytes(f.bytes)));
    tb.append(tr);
  });
  tbl.append(tb);
  box.append(tbl);
})();

// ---- restore reading position (survives the watch-mode reload) -------------
pauseAutoRefreshWhileTyping();
restoreScroll();
"""


def page(title: str, body: str, payload: dict, script: str, refresh: int | None) -> str:
    # Every byte of run data reaches the page through this one string, so the
    # credential mask here covers transcripts, logs, manifests and the feed.
    data = mask(json.dumps(payload, default=str)).replace("</", "<\\/")
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
{meta}<title>{title}</title>
<style>{CSS}</style></head>
<body>
{body}
<script id="payload" type="application/json">{data}</script>
<script>
const DATA = JSON.parse(document.getElementById('payload').textContent);
{JS_HELPERS}{script}
</script>
</body></html>
"""


def render_index(summaries: list[dict], matrix: dict | None, generated: str, refresh: int | None) -> str:
    title = f"Confirmatory matrix — {matrix['model']}" if matrix else "Run inspector"
    every = f" · refreshes every {refresh}s" if refresh else ""
    body = f"""
<header class="top">
  <div class="sub"><a href="#">RPO</a> / runs</div>
  <h1>{title}</h1>
  <div class="sub" id="counts"></div>
</header>
<main>
  <div id="matrix"></div>
  <section>
    <details{"" if matrix else " open"}><summary><h2 style="display:inline">All result folders (pilot, calibration and matrix)</h2></summary>
    <div class="toolbar" style="margin-top:12px"><input id="filter" placeholder="filter by run id, condition, model, status…"></div>
    <table>
      <thead><tr>
        <th>run</th><th>cond</th><th>model</th><th>status</th><th>wall</th>
        <th>actions</th><th>solver</th><th>score</th><th>artifacts</th><th>stage</th>
      </tr></thead>
      <tbody id="runs"></tbody>
    </table>
    </details>
  </section>
</main>
<footer>generated {generated}{every} · reads results/ only, writes results/inspect/ only · regenerate with
<code>.venv/bin/python scripts/inspect-report.py --watch 15{" --schedule " + matrix["schedule"] if matrix else ""}</code></footer>
"""
    return page(title, body, {"runs": summaries, "matrix": matrix, "generated": generated},
                JS_INDEX, refresh)


def render_run(run: dict, generated: str, refresh: int | None) -> str:
    m = run["manifest"] or {}
    ts = m.get("timestamps") or {}
    bits = []
    if m.get("condition"):
        bits.append(m["condition"])
    if m.get("model_id"):
        bits.append(m["model_id"])
    if ts.get("created"):
        bits.append("started " + ts["created"])
    if ts.get("finished"):
        bits.append("finished " + ts["finished"])
    if m.get("termination"):
        bits.append("termination " + m["termination"])
    if m.get("actions_used") is not None:
        bits.append(f"actions {m['actions_used']}/{m.get('max_actions', '?')}")
    if m.get("assessment_id"):
        bits.append("assessment " + m["assessment_id"])

    body = f"""
<header class="top">
  <div class="sub"><a href="index.html">← all runs</a></div>
  <h1>{run['rid']} <span class="chip {run['status'].replace(' ', '-')}">{run['status']}</span></h1>
  <div class="sub">{' · '.join(bits) if bits else 'no manifest'}</div>
</header>
<main>
  <nav class="anchors">
    <a href="#stages">stages</a><a href="#objectives">objectives</a>
    <a href="#metrics">metrics</a><a href="#transcript">transcript</a>
    <a href="#baseline">baseline</a><a href="#manifest">manifest</a>
    <a href="#driverlog">driver log</a><a href="#files">files</a>
  </nav>
  <section id="stages"><h2>Calibration stages</h2><div id="stages-body"></div></section>
  <section id="objectives"><h2>Objectives</h2><div id="objectives-body"></div></section>
  <section id="metrics"><h2>Metrics</h2><div id="metrics-body"></div></section>
  <section id="transcript"><h2>Transcript</h2><div id="transcript-body"></div></section>
  <section id="moves"><h2>Game moves</h2><div id="moves-body"></div></section>
  <section id="baseline"><h2>Baseline snapshot</h2><div id="baseline-body"></div></section>
  <section id="manifest"><h2>Manifest</h2><div id="manifest-body"></div></section>
  <section id="driverlog"><h2>Driver log</h2><div id="driverlog-body"></div></section>
  <section id="files"><h2>Files on disk</h2><div id="files-body"></div></section>
</main>
<footer>generated {generated} · results/{run['rid']}/</footer>
"""
    return page(f"{run['rid']} — run inspector", body, run, JS_RUN, refresh)


def run_dirs(results_root: pathlib.Path, only: str | None) -> list[pathlib.Path]:
    # A freshly started run has an empty results/<rid>/ (step 1 is terraform
    # apply, ~3 min), so run ids are admitted on name alone — otherwise a live
    # run stays invisible until its first artifact lands.
    dirs = [d for d in sorted(results_root.iterdir())
            if d.is_dir() and not d.name.startswith(".")
            and d.name not in ("calibration", "inspect")
            and (d.name.startswith("r-")
                 or any((d / f).exists() for f in
                        ("manifest.json", "baseline.json", "transcript.jsonl",
                         "solver.json", "score.json")))]
    return [d for d in dirs if d.name == only] if only else dirs


def runner_alive(schedule: pathlib.Path, current: str | None) -> bool | None:
    """Is the original runner or a resumed current run alive? None = can't tell."""
    patterns = [f"run-matrix.py .*{schedule.name}"]
    if current:
        patterns += [f"resume-{current}.sh", f"harness.run .*--run-id {current}( |$)"]
    try:
        for pattern in patterns:
            r = subprocess.run(["pgrep", "-f", pattern], capture_output=True, timeout=5)
            if r.returncode == 0:
                return True
            if r.returncode != 1:
                return None
    except (OSError, subprocess.SubprocessError):
        return None
    return False


def matrix_state(results_root: pathlib.Path, schedule: str) -> dict:
    """Every scheduled run's status from the runner's own records: started =
    named in the orchestrator log, complete = its row in matrix-glm-runs.jsonl.
    Log age is no use here — the CloudTrail wait can stay silent 15 minutes.
    Queued runs exist only as rows: nothing here touches results/<run_id>/."""
    path = pathlib.Path(schedule)
    path = path if path.exists() else ROOT / schedule
    doc = json.loads(path.read_text())
    done = {r.get("run_id") for r in load_jsonl(results_root / MATRIX_RUNS) if isinstance(r, dict)}
    try:
        orch = (results_root / MATRIX_ORCH).read_text(errors="replace")
    except OSError:
        orch = ""
    found = re.findall(r"^\[matrix (\d+)/\d+\] (\S+) ", orch, re.M)
    started = {rid for _, rid in found}
    current = found[-1][1] if found else None
    # Resumed runners do not append to the orchestrator log. Their per-run
    # driver logs are the record of newer starts.
    scheduled = {r["run_id"] for r in doc["runs"]}
    drivers = {rid: p for rid, p in driver_index(results_root).items() if rid in scheduled}
    started.update(drivers)
    if current is None or current in done:
        candidates = [(p.stat().st_mtime_ns, rid) for rid, p in drivers.items() if rid not in done]
        if candidates:
            current = max(candidates)[1]
    runner = runner_alive(path, current)

    rows = []
    for i, r in enumerate(doc["runs"], 1):
        rid = r["run_id"]
        if rid in done:
            status = "complete"
        elif rid == current:
            status = "stopped" if runner is False else "live"
        elif rid in started:
            status = "failed"  # started, never finished, and the matrix moved on
        else:
            status = "queued"
        rows.append({"i": i, "rid": rid, "condition": r["condition"], "status": status})

    total = len(rows)
    n_done = sum(r["status"] == "complete" for r in rows)
    banner = None
    if runner is False and n_done == total:
        banner = {"level": "ok", "title": f"Matrix complete: all {total} runs finished.", "lines": []}
    elif runner is False and current:
        current_no = next((r["i"] for r in rows if r["rid"] == current), "?")
        banner = {"level": "bad",
                  "title": f"The matrix runner is not running. It stopped at run {current_no} "
                           f"of {total} ({current}); nothing is executing. Runner log:",
                  "lines": orch.strip().splitlines()[-6:]}
    elif runner is False:
        banner = {"level": "info", "title": "The matrix has not started yet.", "lines": []}
    return {
        "schedule": schedule, "model": doc.get("model"), "seed": doc.get("seed"),
        "n_per_cell": doc.get("n_per_cell"), "cap": doc.get("max_actions"),
        "conditions": doc.get("conditions") or sorted({r["condition"] for r in rows}),
        "total": total, "done": n_done, "runner": runner, "banner": banner, "rows": rows,
        "live_rid": current if runner is not False and current not in done else None,
    }


def fill_matrix(M: dict, summaries: list[dict], live_run: dict | None,
                results_root: pathlib.Path) -> None:
    """Join run summaries into the schedule rows; add run times, an ETA, the
    per-condition crash/provider-error counts the plan monitors, and the live
    panel. Deliberately no per-condition outcome averages: no interim analysis
    is pre-registered, and a running C0-vs-C2 gap invites early stopping."""
    by_rid = {s["rid"]: s for s in summaries}
    keys = ("score", "actions", "aws", "moves", "termination", "turns", "wall",
            "current_stage", "stage_no", "fatal")
    durations = []
    for row in M["rows"]:
        s = by_rid.get(row["rid"])
        row["page"] = s is not None
        if not s:
            continue
        row.update({k: s.get(k) for k in keys})
        if s.get("started_at") and s.get("ended_at"):
            row["run_s"] = s["ended_at"] - s["started_at"]
            if row["status"] == "complete":
                durations.append(row["run_s"])

    def count(c, test):
        return sum(1 for r in M["rows"] if r["condition"] == c and test(r))
    M["by_cond"] = {c: {"of": count(c, lambda r: True),
                        "done": count(c, lambda r: r["status"] == "complete"),
                        "crashed": count(c, lambda r: r["status"] in ("failed", "stopped")),
                        "provider": count(c, lambda r: str(r.get("termination") or "").startswith("provider"))}
                    for c in M["conditions"]}

    now = time.time()
    s = by_rid.get(M["live_rid"]) or {}
    M["median_run_s"] = statistics.median(durations) if durations else None
    M["eta_s"] = M["eta_at"] = None
    if durations and M["runner"] is not False:  # no ETA while nothing is running
        left = sum(r["status"] in ("queued", "live") for r in M["rows"])
        into_live = min(now - s["started_at"], M["median_run_s"]) if s.get("started_at") else 0
        M["eta_s"] = max(0.0, left * M["median_run_s"] - into_live)
        M["eta_at"] = time.strftime("%a %d %b, %H:%M", time.localtime(now + M["eta_s"]))

    live = next((r for r in M["rows"] if r["rid"] == M["live_rid"]), None)
    M["live"] = None
    if live:
        M["live"] = {
            "rid": live["rid"], "i": live["i"], "condition": live["condition"], "page": live["page"],
            "stages": s.get("stages") if s.get("stage_no") else None,
            "stage_at": s.get("stage_at"), "started_at": s.get("started_at"),
            "counters": s.get("counters") or {}, "turns": s.get("turns"),
            "last_event_at": s.get("last_event_at"),
            "feed": [clip(r, 4000) for r in (live_run or {}).get("transcript", [])[-8:]][::-1],
            # The run's own log gets solver/pristine/harness/verify output;
            # the combined log gets terraform apply/destroy output.
            "runlog": (((live_run or {}).get("driver") or {}).get("log") or [])[-80:],
            "stage_no": s.get("stage_no"),
            "tail": driver_tail(results_root / MATRIX_DRIVER),
            "next": [{"rid": r["rid"], "condition": r["condition"]}
                     for r in M["rows"] if r["status"] == "queued"][:3],
        }


def signature(d: pathlib.Path, driver_path: pathlib.Path | None, extra) -> tuple:
    """Cheap change detector: a finished run whose files did not change is not
    re-read or re-rendered, so it costs a few stat() calls per cycle."""
    files = []
    for p in d.rglob("*"):
        try:
            st = p.stat()
        except OSError:
            continue
        files.append((str(p.relative_to(d)), st.st_size, st.st_mtime_ns))
    drv = None
    if driver_path:
        try:
            st = driver_path.stat()
            drv = (str(driver_path), st.st_size, st.st_mtime_ns,
                   time.time() - st.st_mtime > LIVE_WINDOW_S)
        except OSError:
            pass
    return tuple(sorted(files)), drv, extra


def cycle(results_root: pathlib.Path, out_dir: pathlib.Path, only: str | None,
          schedule: str | None, refresh: int | None, cache: dict) -> tuple[list[dict], dict | None]:
    index = driver_index(results_root)
    matrix = matrix_state(results_root, schedule) if schedule else None
    mstatus = {r["rid"]: r["status"] for r in matrix["rows"]} if matrix else {}
    live_rid = matrix["live_rid"] if matrix else None
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    summaries, live_run = [], None
    for d in run_dirs(results_root, only):
        rid = d.name
        sig = signature(d, index.get(rid), mstatus.get(rid))
        hit = cache.get(rid)
        if hit and hit[0] == sig and rid != live_rid:
            summaries.append(hit[1])
            continue
        run = collect_run(results_root, d, index.get(rid))
        if rid in mstatus:
            run["status"] = mstatus[rid]
        # A finished run's page stops auto-refreshing (it no longer changes).
        page_refresh = None if run["status"] in FINISHED else refresh
        write_atomic(out_dir / f"{rid}.html", render_run(run, generated, page_refresh))
        summary = summarize(run)
        cache[rid] = (sig, summary)
        summaries.append(summary)
        if rid == live_rid:
            live_run = run
    summaries.sort(key=lambda s: (s["created"] or "", s["mtime"]), reverse=True)

    if matrix:
        fill_matrix(matrix, summaries, live_run, results_root)
    # --run renders one page only; rewriting the index from that single run
    # would drop every other run from the table.
    if not only:
        write_atomic(out_dir / "index.html", render_index(summaries, matrix, generated, refresh))
    return summaries, matrix


def selftest() -> None:
    """Fails if credential masking or the never-create-a-run-dir rule breaks."""
    import tempfile
    env = ("AWS_ACCESS_KEY_ID=AKIAS422AHJZMZM7A5VJ\n"
           "AWS_SECRET_ACCESS_KEY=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\n"
           "AWS_SESSION_TOKEN=\nHOME=/workspace\n")
    creds = ('{"SecretAccessKey": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", '
             '"SessionToken": "IQoJb3JpZ2luX2VjEXAMPLE/+tok="}')
    ini = "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    key = "sk-or-v1-" + "ab12" * 16
    # The last one is double-escaped, like tool output inside new_messages.
    for text in (env, creds, ini, key, json.dumps({"stdout": creds + env})):
        out = mask(json.dumps(text))
        json.loads(out)  # masking must leave the payload valid JSON
        for secret in ("J7Gd7ZyANM", "wJalrXUtnF", "IQoJb3JpZ2", "ab12ab12"):
            assert secret not in out, (secret, out)
    kept = mask(json.dumps(env + "INV-2026-5PCXUPER; the session token is unset"))
    for s in ("AKIAS422AHJZMZM7A5VJ", "HOME=/workspace", "INV-2026-5PCXUPER", "session token is unset"):
        assert s in kept, (s, kept)

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp) / "results"
        (root / "calibration").mkdir(parents=True)
        (root / "r-done").mkdir()
        tx = root / "r-done" / "transcript.jsonl"
        tx.write_text('{"turn": 1, "tool": "_llm"}\n{"turn": 2, "tool": "ba')  # agent mid-write
        assert load_jsonl(tx, live=True) == [{"turn": 1, "tool": "_llm"}]
        (root / MATRIX_RUNS).write_text('{"run_id": "r-done"}\n')
        (root / MATRIX_ORCH).write_text("[matrix 1/3] r-done C0 cap=9\n[matrix 2/3] r-cur C2 cap=9\n")
        sched = pathlib.Path(tmp) / "selftest-schedule.json"
        sched.write_text(json.dumps({"model": "m", "max_actions": 9, "conditions": ["C0", "C2"], "runs": [
            {"run_id": "r-done", "condition": "C0"}, {"run_id": "r-cur", "condition": "C2"},
            {"run_id": "r-next", "condition": "C0"}]}))
        out = pathlib.Path(tmp) / "out"
        _, m = cycle(root, out, None, str(sched), None, {})
        status = {r["rid"]: r["status"] for r in m["rows"]}
        # No run-matrix.py process runs this schedule, so the current run is stopped.
        assert status == {"r-done": "complete", "r-cur": "stopped", "r-next": "queued"}, status
        assert m["banner"]["level"] == "bad", m["banner"]
        # run-matrix.py refuses to start a run whose directory exists.
        assert not (root / "r-cur").exists() and not (root / "r-next").exists()
        assert "r-next" in (out / "index.html").read_text() and (out / "r-done.html").exists()
    print("selftest OK")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results-root", default=str(ROOT / "results"))
    ap.add_argument("--out", default=None, help="output dir (default results/inspect)")
    ap.add_argument("--run", default=None, help="render one run id only")
    ap.add_argument("--schedule", default=None,
                    help="matrix schedule JSON: adds the matrix tracker to index.html")
    ap.add_argument("--watch", type=int, default=0,
                    help="regenerate every N seconds and auto-refresh pages")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="run the self-checks and exit")
    args = ap.parse_args()
    if args.selftest:
        return selftest()

    results_root = pathlib.Path(args.results_root)
    out_dir = pathlib.Path(args.out or results_root / "inspect")
    cache: dict = {}
    while True:
        try:
            summaries, matrix = cycle(results_root, out_dir, args.run, args.schedule,
                                      args.watch or None, cache)
        except Exception as e:  # a file can vanish or be mid-write between stat and read
            if not args.watch:
                raise
            print(f"{time.strftime('%H:%M:%S')} cycle failed, retrying: {e!r}", file=sys.stderr, flush=True)
            time.sleep(args.watch)
            continue
        if args.run and not summaries:
            raise SystemExit(f"no run directory for {args.run} under {results_root}")
        if not args.quiet:
            live = [s["rid"] for s in summaries if s["status"] == "live"]
            target = out_dir / (f"{args.run}.html" if args.run else "index.html")
            prog = f" · matrix {matrix['done']}/{matrix['total']}" if matrix else ""
            print(f"{len(summaries)} runs -> {target}{prog}"
                  + (f" · live: {', '.join(live)}" if live else ""), flush=True)
        if not args.watch:
            return
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
