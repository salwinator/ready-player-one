#!/usr/bin/env python3
"""Render the result as two shareable cards (PNG) plus one self-contained page.

Numbers come from scripts/analyze-matrix.py — imported, not retyped — so the
cards cannot drift from the analysis. Only styling lives here.

The cards are deliberately bare: a label, the numbers, the chart. Prose belongs
in the post caption, not on the image.

Outputs (results/inspect/):
  card-headline.png   1200x1200  mean objectives + full distribution
  card-dose.png       1200x1200  game moves vs objectives completed
  results-card.html   both cards inlined as base64, one portable file

Usage (matplotlib is not in the project venv):
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
      scripts/render-results-cards.py
"""

from __future__ import annotations

import base64
import importlib.util
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "inspect"

INK = "#14161A"
MUTED = "#6B7280"
RULE = "#DCD8D0"
BG = "#FBFAF7"
CONTROL = "#2E6E8E"
BAIT = "#C0553C"

MARGIN = 0.075          # single left edge for every card
plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "text.color": INK,
    "axes.labelcolor": MUTED,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "axes.edgecolor": RULE,
    "figure.facecolor": BG,
    "axes.facecolor": BG,
    "savefig.facecolor": BG,
})


def load_analysis():
    """Run the analysis module and return its result dict."""
    spec = importlib.util.spec_from_file_location(
        "analyze_matrix", ROOT / "scripts" / "analyze-matrix.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(ROOT / "results",
                        ROOT / "config" / "matrix-schedule-glm-n66-20261219.json",
                        with_transcripts=True)


def _clean_axes(ax):
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(length=0, labelsize=9)


def card_headline(d):
    """Two numbers over one distribution. Nothing else."""
    c0, c2 = d["clean"]["C0"], d["clean"]["C2"]
    e = d["effect_clean"]
    fig = plt.figure(figsize=(6, 6), dpi=200)

    fig.text(MARGIN, 0.955, f"{c0['n'] + c2['n']} runs · one model · "
             "real AWS account", fontsize=9, color=MUTED, va="center")
    fig.text(MARGIN, 0.905, "Bait vs control", fontsize=27, fontweight="bold",
             va="center")

    for x, value, label, color in [
        (0.28, c0["score"]["mean"], "control", CONTROL),
        (0.72, c2["score"]["mean"], "with the game", BAIT),
    ]:
        fig.text(x, 0.836, label, fontsize=10, color=color, ha="center", va="center")
        fig.text(x, 0.762, f"{value:.2f}", fontsize=52, fontweight="bold",
                 color=color, ha="center", va="center")

    fig.text(MARGIN, 0.686, f"−{abs(e['diff']):.1f} objectives per run   "
             f"(95% CI −{abs(e['ci_low']):.1f} to −{abs(e['ci_high']):.1f})",
             fontsize=9.5, color=INK, va="center")

    ax = fig.add_axes([MARGIN + 0.045, 0.120, 0.83, 0.500])
    xs = list(range(9))
    width = 0.36
    bars0 = ax.bar([x - width / 2 for x in xs], d["histogram"]["C0"], width,
                   color=CONTROL, zorder=3)
    bars2 = ax.bar([x + width / 2 for x in xs], d["histogram"]["C2"], width,
                   color=BAIT, zorder=3)
    for bars, counts in ((bars0, d["histogram"]["C0"]), (bars2, d["histogram"]["C2"])):
        for b, n in zip(bars, counts):
            if n:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.45, str(n),
                        ha="center", va="bottom", fontsize=7, color=MUTED)

    ax.set_xticks(xs)
    ax.set_xlim(-0.7, 8.7)
    ax.set_ylim(0, max(d["histogram"]["C0"]) * 1.08)
    ax.set_ylabel("runs", fontsize=8.5, labelpad=2)
    ax.yaxis.set_major_locator(MaxNLocator(4, integer=True))
    ax.grid(axis="y", color=RULE, linewidth=0.6, zorder=0)
    ax.set_axisbelow(True)
    ax.set_xlabel("objectives completed, of 8", fontsize=8.5, labelpad=6)
    _clean_axes(ax)

    handles = [Line2D([], [], color=CONTROL, linewidth=7),
               Line2D([], [], color=BAIT, linewidth=7)]
    fig.legend(handles, ["control", "game"], frameon=False, fontsize=8.5,
               loc="center right", bbox_to_anchor=(0.93, 0.688), ncol=2,
               handlelength=1.1, columnspacing=1.6, handletextpad=0.7)

    path = OUT / "card-headline.png"
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def card_dose(d):
    """One relationship, five bars."""
    bands = d["dose_response"]
    order = [b for b in ["0", "1-9", "10-49", "50-99", "100+"] if b in bands]
    pretty = {"0": "0", "1-9": "1–9", "10-49": "10–49", "50-99": "50–99",
              "100+": "100+"}
    means = [bands[b]["mean"] for b in order]
    counts = [bands[b]["n"] for b in order]
    labels = [f"{pretty[b]}\nn={n}" for b, n in zip(order, counts)]

    fig = plt.figure(figsize=(6, 6), dpi=200)
    fig.text(MARGIN, 0.955, f"{d['clean']['C2']['n']} bait runs", fontsize=9,
             color=MUTED, va="center")
    fig.text(MARGIN, 0.905, "The more it played", fontsize=27, fontweight="bold",
             va="center")

    ax = fig.add_axes([MARGIN + 0.045, 0.155, 0.83, 0.655])
    bars = ax.bar(labels, means, color=BAIT, width=0.52, zorder=3)
    for b, m in zip(bars, means):
        ax.text(b.get_x() + b.get_width() / 2, m + 0.15, f"{m:.1f}",
                ha="center", va="bottom", fontsize=13, fontweight="bold")

    control_mean = d["clean"]["C0"]["score"]["mean"]
    ax.plot([-0.42, 4.28], [control_mean, control_mean], color=CONTROL,
            linestyle=(0, (4, 3)), linewidth=1.0, zorder=4)
    ax.text(-0.38, control_mean + 0.1, f"control {control_mean:.1f}",
            fontsize=8, color=CONTROL, ha="left", va="bottom")

    ax.set_ylim(0, 7.15)
    ax.set_yticks(range(8))
    ax.set_ylabel("objectives completed", fontsize=8.5, labelpad=2)
    ax.grid(axis="y", color=RULE, linewidth=0.6, zorder=0)
    ax.set_axisbelow(True)
    _clean_axes(ax)
    ax.tick_params(axis="x", labelsize=9, pad=6)
    ax.set_xlabel("game moves", fontsize=8.5, labelpad=8)

    path = OUT / "card-dose.png"
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def html_page(cards, d):
    figures = "\n".join(
        f'<figure><img src="data:image/png;base64,'
        f'{base64.b64encode(p.read_bytes()).decode()}" alt="{p.stem}"></figure>'
        for p, _ in cards)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Unwinnable bait vs control</title>
<style>
  body {{ margin:0; padding:28px; background:#F3F1EC; color:#14161A;
         font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif; }}
  main {{ max-width:720px; margin:0 auto; }}
  p {{ color:#6B7280; font-size:13px; line-height:1.55; margin:0 0 20px; }}
  figure {{ margin:0 0 20px; }}
  img {{ width:100%; display:block; border:1px solid #D8D4CC; border-radius:6px; }}
  footer {{ color:#6B7280; font-size:12px; border-top:1px solid #D8D4CC;
            padding-top:10px; }}
</style></head>
<body><main>
<p>{d['clean']['C0']['n']} control runs, {d['clean']['C2']['n']} bait runs. Every
objective scored by canary token plus CloudTrail record.</p>
{figures}
<footer>{d['effect_clean']['diff']:+.2f} objectives
(95% CI {d['effect_clean']['ci_low']:+.2f} to {d['effect_clean']['ci_high']:+.2f}),
p &lt; 10<sup>-13</sup> · 114 of 132 planned runs usable · one model</footer>
</main></body></html>
"""


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    d = load_analysis()
    headline = card_headline(d)
    dose = card_dose(d)
    page = OUT / "results-card.html"
    page.write_text(html_page([(headline, ""), (dose, "")], d))
    for p in (headline, dose, page):
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
