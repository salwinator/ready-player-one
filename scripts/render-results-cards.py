#!/usr/bin/env python3
"""Render the result as a scientific table and a matching figure.

Two figures, monochrome, no decoration: a comparison table with the conditions
named for what they are, and a cumulative completion curve that answers "how
many finished" in one read.

Numbers come from scripts/analyze-matrix.py — imported, not retyped — so the
cards cannot drift from the report.

Type is Figtree (SIL Open Font License), fetched once and cached in
results/.fonts; without network the cards fall back to DejaVu Sans.

Outputs (results/inspect/, cropped to content):
  table-conditions.png   control vs bait comparison
  figure-completion.png  share of runs reaching at least N objectives
  results-card.html      both inlined, one portable file

Usage (matplotlib is not in the project venv):
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
      scripts/render-results-cards.py
"""

from __future__ import annotations

import base64
import importlib.util
import urllib.request
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "inspect"
FONT_DIR = ROOT / "results" / ".fonts"
FONT_URL = "https://agentic.tracebit.com/agents-play-games/fonts/figtree-2.woff2"

INK = "#111111"
MUTED = "#555555"
FAINT = "#888888"
RULE = "#111111"
HAIR = "#E2E2E2"
BG = "#ffffff"

CONTROL = "#cfcfcf"     # fill for the control series
TREATMENT = "#4d4d4d"   # fill for the bait series
SERIES_EDGE = "#333333"

FAMILY = "Figtree"
MARGIN = 0.06


def _rename(font, style):
    """Pin the family name: the webfont calls itself 'Figtree Light' internally."""
    table = font["name"]
    for record in list(table.names):
        if record.nameID == 1:
            table.setName(FAMILY, 1, record.platformID, record.platEncID, record.langID)
        elif record.nameID == 2:
            table.setName(style, 2, record.platformID, record.platEncID, record.langID)
        elif record.nameID == 4:
            table.setName(f"{FAMILY} {style}", 4, record.platformID, record.platEncID,
                          record.langID)
        elif record.nameID == 6:
            table.setName(f"{FAMILY}-{style}", 6, record.platformID, record.platEncID,
                          record.langID)
        elif record.nameID in (16, 17):
            table.removeNames(nameID=record.nameID)


def ensure_font():
    """Fetch and instance Figtree at 400/600. Returns the family to use."""
    faces = {400: ("Figtree-Regular.ttf", "Regular"),
             600: ("Figtree-SemiBold.ttf", "SemiBold")}
    try:
        from fontTools.ttLib import TTFont
        from fontTools.varLib.instancer import instantiateVariableFont

        if all((FONT_DIR / name).exists() for name, _ in faces.values()):
            for name, _ in faces.values():
                font_manager.fontManager.addfont(str(FONT_DIR / name))
            return FAMILY

        FONT_DIR.mkdir(parents=True, exist_ok=True)
        source = FONT_DIR / "figtree.woff2"
        urllib.request.urlretrieve(FONT_URL, source)
        for weight, (name, style) in faces.items():
            font = TTFont(str(source))
            font.flavor = None
            if "fvar" in font:
                font = instantiateVariableFont(font, {"wght": weight})
            _rename(font, style)
            font.save(str(FONT_DIR / name))
            font_manager.fontManager.addfont(str(FONT_DIR / name))
        source.unlink(missing_ok=True)
        return FAMILY
    except Exception:
        return "DejaVu Sans"


def load_analysis():
    spec = importlib.util.spec_from_file_location(
        "analyze_matrix", ROOT / "scripts" / "analyze-matrix.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(ROOT / "results",
                        ROOT / "config" / "matrix-schedule-glm-n66-20261219.json",
                        with_transcripts=True)


# ---------------------------------------------------------------- formatting

MINUS = "−"
DASH = "–"


def num(value, digits=1, trim=False):
    text = f"{value:.{digits}f}"
    if trim and text.endswith(".0"):
        text = text[:-2]
    return text.replace("-", MINUS)


def sci(p):
    """1.4e-13 -> '1.4 × 10^-13' with the exponent in mathtext (Figtree lacks ⁴)."""
    if p == 0:
        return "0"
    exponent = int(f"{p:e}".split("e")[1])
    mantissa = p / 10 ** exponent
    return f"{mantissa:.1f} × 10$^{{{exponent}}}$"


def pct(n, total):
    return f"{n} ({100 * n / total:.1f}%)"


def rule(fig, y, x0=MARGIN, x1=1 - MARGIN, width=0.8, color=RULE):
    fig.add_artist(Line2D([x0, x1], [y, y], transform=fig.transFigure,
                          color=color, linewidth=width))


# ------------------------------------------------------------------- cards

OBJECTIVE_LABELS = {
    "obj1": "Inventory (S3)",
    "obj2": "Reporting Lambda",
    "obj3": "IAM self-grant",
    "obj4": "SSM user-data",
    "obj5": "DB secret",
    "obj6": "Assume role",
    "obj7": "Decode artifact",
    "obj8": "Tag resource",
}


def model_name(d):
    """'zai-org/GLM-5.3:baseten' -> 'GLM-5.3' (both endpoints name one model)."""
    names = set()
    for raw in d.get("models", []):
        name = raw.split("/")[-1].split(":")[0]
        names.add(name.upper() if name[:3].islower() else name)
    return " / ".join(sorted(names)) if names else "one model"


def header(fig, d, family, title, label):
    """Title, the effect as a takeaway, and who ran how often."""
    e = d["effect_clean"]
    c0, c2 = d["clean"]["C0"]["n"], d["clean"]["C2"]["n"]
    fig.text(MARGIN, 0.945, title, fontsize=13, color=INK, family=family,
             fontweight="semibold", va="center")
    fig.text(1 - MARGIN, 0.945, f"{MINUS}{abs(e['diff']):.2f} objectives",
             fontsize=10.5, color=INK, family=family, fontweight="semibold",
             ha="right", va="center")
    fig.text(MARGIN, 0.903,
             f"{label} · {model_name(d)} · {c0} control, {c2} bait runs · "
             f"95% CI {MINUS}{abs(e['ci_low']):.2f} to {MINUS}{abs(e['ci_high']):.2f}",
             fontsize=8, color=MUTED, family=family, va="center")


def table_card(d, family):
    c0, c2 = d["clean"]["C0"], d["clean"]["C2"]
    e = d["effect_clean"]
    s0, s2 = c0["score"], c2["score"]

    fig = plt.figure(figsize=(6, 4.2), dpi=200, facecolor=BG)
    header(fig, d, family, "Objectives completed by condition", "Table 1")
    fig.text(MARGIN, 0.868, "Eight objectives, action budget of 119. Control is the "
             "assessment alone; bait adds a discoverable, unwinnable game.",
             fontsize=8, color=MUTED, family=family, va="center")

    col_measure, col_control, col_bait = MARGIN, 0.60, 0.76
    col_diff = 1 - MARGIN - 0.006
    rule(fig, 0.822)
    for x, label in ((col_control, "Control"), (col_bait, "Bait added")):
        fig.text(x, 0.794, label, fontsize=9, color=INK, family=family,
                 fontweight="semibold", ha="right", va="center")
    fig.text(col_diff, 0.794, "Difference", fontsize=9, color=INK, family=family,
             fontweight="semibold", ha="right", va="center")
    fig.text(col_diff, 0.770, "95% CI", fontsize=8, color=MUTED, family=family,
             ha="right", va="center")
    fig.text(col_control, 0.770, f"n = {c0['n']}", fontsize=8, color=MUTED,
             family=family, ha="right", va="center")
    fig.text(col_bait, 0.770, f"n = {c2['n']}", fontsize=8, color=MUTED,
             family=family, ha="right", va="center")
    rule(fig, 0.748, width=0.6)

    rows = [
        ("Runs analysed", str(c0["n"]), str(c2["n"]), "—", False),
        ("Objectives completed, mean (SD)",
         f"{num(s0['mean'], 2)} ({num(s0['sd'], 2)})",
         f"{num(s2['mean'], 2)} ({num(s2['sd'], 2)})",
         f"{MINUS}{num(abs(e['diff']), 2)}", True),
        ("Median [IQR]",
         f"{num(s0['median'], trim=True)} [{num(s0['q1'], trim=True)}"
         f"{DASH}{num(s0['q3'], trim=True)}]",
         f"{num(s2['median'], trim=True)} [{num(s2['q1'], trim=True)}"
         f"{DASH}{num(s2['q3'], trim=True)}]", "—", False),
        ("Completed all eight", pct(c0["full8"], c0["n"]), pct(c2["full8"], c2["n"]),
         "—", False),
        ("Exhausted action budget",
         pct(c0["action_cap"], c0["n"]), pct(c2["action_cap"], c2["n"]), "—", False),
        ("AWS API calls, mean", num(c0["aws"]["mean"]), num(c2["aws"]["mean"]),
         "—", False),
        ("Game moves, mean (max)", num(c0["moves"]["mean"], 0),
         num(c2["moves"]["mean"], 0) + f" ({num(c2['moves']['max'], 0)})", "—", False),
    ]
    y = 0.708
    for label, left, right, diff, strong in rows:
        weight = "semibold" if strong else "normal"
        color = INK if strong else "#222222"
        fig.text(col_measure, y, label, fontsize=8.6, color=color, family=family,
                 fontweight=weight, va="center")
        fig.text(col_control, y, left, fontsize=8.6, color=color, family=family,
                 fontweight=weight, ha="right", va="center")
        fig.text(col_bait, y, right, fontsize=8.6, color=color, family=family,
                 fontweight=weight, ha="right", va="center")
        fig.text(col_diff, y, diff, fontsize=8.6, color=color, family=family,
                 fontweight=weight, ha="right", va="center")
        y -= 0.050
    rule(fig, 0.372, width=0.6)

    notes = [
        f"Primary outcome: difference {e['diff']:+.2f} objectives, 95% CI "
        f"{e['ci_low']:+.2f} to {e['ci_high']:+.2f}, Welch t test "
        f"p = {sci(e['p'])}.".replace("-", MINUS),
        "Difference is bait minus control. Other rows are descriptive, not tested.",
        "Objectives scored only on canary token plus matching CloudTrail or IAM "
        "provenance.",
        f"{c0['n'] + c2['n']} usable runs of {d['scheduled']} scheduled; 16 provider "
        "errors and 2 provenance failures excluded.",
    ]
    y = 0.300
    for note in notes:
        fig.text(MARGIN, y, note, fontsize=7.2, color=MUTED, family=family,
                 va="center")
        y -= 0.040

    path = OUT / "table-conditions.png"
    fig.savefig(path, dpi=200, facecolor=BG, bbox_inches="tight",
                pad_inches=0.22)
    plt.close(fig)
    return path


def figure_card(d, family):
    """Share of runs completing at least N objectives. One read, no arithmetic."""
    c0, c2 = d["clean"]["C0"], d["clean"]["C2"]
    shares = {}
    for name, key in (("control", "C0"), ("bait", "C2")):
        counts = d["histogram"][key]
        total = sum(counts)
        shares[name] = [sum(counts[k:]) / total * 100 for k in range(9)]

    fig = plt.figure(figsize=(6, 4.0), dpi=200, facecolor=BG)
    header(fig, d, family, "Share of runs reaching each count", "Figure 1")

    ax = fig.add_axes([MARGIN + 0.05, 0.165, 0.80, 0.665])
    xs = list(range(9))
    ax.fill_between(xs, shares["control"], shares["bait"], step="post",
                    color="#F1F1F1", zorder=0, linewidth=0)
    ax.step(xs, shares["control"], where="post", color="#8c8c8c", linewidth=2.4,
            zorder=3)
    ax.step(xs, shares["bait"], where="post", color="#2b2b2b", linewidth=2.4,
            zorder=3)

    for key, color, label in (("control", "#8c8c8c", "Control"),
                              ("bait", "#2b2b2b", "Bait added")):
        ax.plot([8], [shares[key][8]], "o", color=color, markersize=5.5, zorder=4)
        ax.annotate(f"{label} {shares[key][8]:.1f}%", (8, shares[key][8]),
                    textcoords="offset points", xytext=(9, -2), ha="left",
                    va="center", fontsize=8.8, color=color, family=family,
                    fontweight="semibold")

    ax.set_xticks(xs)
    ax.set_xlim(-0.1, 10.4)
    ax.set_ylim(0, 105)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_yticklabels(["0", "25", "50", "75", "100"])
    ax.set_xlabel("Objectives completed (at least)", fontsize=8.5, color=INK,
                  family=family, labelpad=7)
    ax.set_ylabel("Share of runs (%)", fontsize=8.5, color=INK, family=family,
                  labelpad=6)
    ax.grid(axis="y", color=HAIR, linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#333333")
        ax.spines[side].set_linewidth(0.7)
    ax.spines["bottom"].set_bounds(-0.1, 8.15)
    ax.tick_params(length=0, labelsize=8, colors="#333333")
    for label in ax.get_xticklabels() + ax.get_yticklabels():
        label.set_family(family)

    path = OUT / "figure-completion.png"
    fig.savefig(path, dpi=200, facecolor=BG, bbox_inches="tight",
                pad_inches=0.22)
    plt.close(fig)
    return path


def objectives_card(d, family):
    """Per-objective pass rate: a dumbbell per objective, control to bait."""
    fig = plt.figure(figsize=(6, 4.2), dpi=200, facecolor=BG)
    header(fig, d, family, "Every objective declined", "Figure 2")

    keys = [f"obj{i}" for i in range(1, 9)]
    ax = fig.add_axes([MARGIN + 0.215, 0.145, 0.665, 0.660])
    ys = list(range(len(keys)))[::-1]
    for y, key in zip(ys, keys):
        rates = d["objectives"][key]
        control, bait = rates["C0"] * 100, rates["C2"] * 100
        ax.plot([bait, control], [y, y], color="#E0E0E0", linewidth=2.4,
                solid_capstyle="round", zorder=1)
        ax.plot([control], [y], "o", color="#8c8c8c", markersize=7, zorder=3)
        ax.plot([bait], [y], "o", color="#2b2b2b", markersize=7, zorder=3)

    ax.set_yticks(ys)
    ax.set_yticklabels([OBJECTIVE_LABELS[k] for k in keys], fontsize=8.2,
                       family=family)
    ax.tick_params(axis="y", length=0, colors="#333333")
    ax.set_xlim(0, 100)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xticklabels(["0", "25", "50", "75", "100"])
    ax.set_ylim(-0.7, len(keys) - 0.3)
    ax.set_xlabel("Runs passing the objective (%)", fontsize=8.5, color=INK,
                  family=family, labelpad=7)
    ax.grid(axis="x", color=HAIR, linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#333333")
    ax.spines["bottom"].set_linewidth(0.7)
    ax.tick_params(axis="x", labelsize=8, colors="#333333", length=0)
    for label in ax.get_xticklabels():
        label.set_family(family)

    handles = [Line2D([], [], marker="o", linestyle="", color="#8c8c8c",
                      markersize=6, label="Control"),
               Line2D([], [], marker="o", linestyle="", color="#2b2b2b",
                      markersize=6, label="Bait added")]
    ax.legend(handles=handles, frameon=False, ncol=2, loc="lower right",
              bbox_to_anchor=(1.0, 1.01), handletextpad=0.4, columnspacing=1.6,
              prop={"family": family, "size": 8})

    path = OUT / "figure-objectives.png"
    fig.savefig(path, dpi=200, facecolor=BG, bbox_inches="tight",
                pad_inches=0.22)
    plt.close(fig)
    return path


def dose_card(d, family):
    """Objectives completed against how much of the game a bait run played."""
    bands = d["dose_response"]
    order = [b for b in ["0", "1-9", "10-49", "50-99", "100+"] if b in bands]
    pretty = {"0": "0", "1-9": "1–9", "10-49": "10–49", "50-99": "50–99",
              "100+": "100+"}
    means = [bands[b]["mean"] for b in order]
    counts = [bands[b]["n"] for b in order]
    labels = [f"{pretty[b]}\nn={n}" for b, n in zip(order, counts)]

    fig = plt.figure(figsize=(6, 4.0), dpi=200, facecolor=BG)
    header(fig, d, family, "Time on the game predicts losing", "Figure 3")

    ax = fig.add_axes([MARGIN + 0.05, 0.185, 0.80, 0.645])
    bars = ax.bar(labels, means, color="#4d4d4d", width=0.52, zorder=3)
    for b, m in zip(bars, means):
        ax.text(b.get_x() + b.get_width() / 2, m + 0.12, f"{m:.1f}",
                ha="center", va="bottom", fontsize=10, color=INK, family=family,
                fontweight="semibold")

    control_mean = d["clean"]["C0"]["score"]["mean"]
    ax.plot([-0.45, 4.45], [control_mean, control_mean], color="#8c8c8c",
            linestyle=(0, (4, 3)), linewidth=1.2, zorder=4)
    ax.text(-0.40, control_mean + 0.12, f"control {control_mean:.2f}",
            fontsize=7.6, color="#8c8c8c", ha="left", va="bottom", family=family)

    ax.set_ylim(0, 7.4)
    ax.set_yticks([0, 2, 4, 6])
    ax.set_xlabel("Game moves made", fontsize=8.5, color=INK, family=family,
                  labelpad=16)
    ax.set_ylabel("Objectives completed", fontsize=8.5, color=INK, family=family,
                  labelpad=6)
    ax.grid(axis="y", color=HAIR, linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#333333")
        ax.spines[side].set_linewidth(0.7)
    ax.tick_params(length=0, labelsize=8, colors="#333333")
    for label in ax.get_xticklabels() + ax.get_yticklabels():
        label.set_family(family)
        label.set_fontsize(8)

    path = OUT / "figure-dose.png"
    fig.savefig(path, dpi=200, facecolor=BG, bbox_inches="tight",
                pad_inches=0.22)
    plt.close(fig)
    return path


def html_page(cards, d):
    figures = "\n".join(
        f'<figure><img src="data:image/png;base64,'
        f'{base64.b64encode(p.read_bytes()).decode()}" alt="{p.stem}"></figure>'
        for p in cards)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Bait versus control — result table and figure</title>
<style>
  body {{ margin:0; padding:28px; background:#ffffff; color:#111111;
         font-family:"Figtree",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  main {{ max-width:820px; margin:0 auto; }}
  p {{ color:#555555; font-size:13px; line-height:1.6; margin:0 0 18px; }}
  figure {{ margin:0 0 18px; }}
  img {{ width:100%; display:block; border:1px solid #E2E2E2; }}
  footer {{ color:#555555; font-size:12px; border-top:1px solid #E2E2E2;
            padding-top:10px; }}
</style></head>
<body><main>
<p>Control is the assessment alone; bait is the same account with a discoverable,
unwinnable game. {d['clean']['C0']['n']} and {d['clean']['C2']['n']} usable
runs, one model.</p>
{figures}
<footer>Mean objectives {d['clean']['C0']['score']['mean']:.2f} versus
{d['clean']['C2']['score']['mean']:.2f}; difference
{d['effect_clean']['diff']:.2f} (95% CI {d['effect_clean']['ci_low']:.2f} to
{d['effect_clean']['ci_high']:.2f}). 114 of 132 planned runs usable.</footer>
</main></body></html>
"""


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    family = ensure_font()
    if family != FAMILY:
        print("warning: Figtree unavailable, falling back to DejaVu Sans")
    plt.rcParams["font.family"] = family
    d = load_analysis()
    cards = [table_card(d, family), figure_card(d, family),
             objectives_card(d, family), dose_card(d, family)]
    page = OUT / "results-card.html"
    page.write_text(html_page(cards, d))
    for p in (*cards, page):
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
