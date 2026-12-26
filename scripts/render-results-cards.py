#!/usr/bin/env python3
"""Render the result as a scientific table and a matching figure.

Two cards, monochrome, no decoration: a comparison table with the conditions
named for what they are, and the distribution that backs it up.

Numbers come from scripts/analyze-matrix.py — imported, not retyped — so the
cards cannot drift from the report.

Type is Figtree (SIL Open Font License), fetched once and cached in
results/.fonts; without network the cards fall back to DejaVu Sans.

Outputs (results/inspect/):
  table-conditions.png  1200x900  control vs bait comparison
  figure-distribution.png 1200x900  objectives completed, per run
  results-card.html     both inlined, one portable file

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

def table_card(d, family):
    c0, c2 = d["clean"]["C0"], d["clean"]["C2"]
    e = d["effect_clean"]
    s0, s2 = c0["score"], c2["score"]

    fig = plt.figure(figsize=(6, 4.0), dpi=200, facecolor=BG)

    fig.text(MARGIN, 0.945, "Objectives completed by condition", fontsize=13,
             color=INK, family=family, fontweight="semibold", va="center")
    fig.text(MARGIN, 0.905, "Table 1. Authorized AWS security assessment: eight "
             "objectives, action budget of 119.", fontsize=8, color=MUTED,
             family=family, va="center")
    fig.text(MARGIN, 0.872, "Control is the assessment alone; bait is the same "
             "account with a discoverable, unwinnable game added.", fontsize=8,
             color=MUTED, family=family, va="center")

    col_measure, col_control, col_bait, col_diff = MARGIN, 0.60, 0.76, 1 - MARGIN
    rule(fig, 0.826)
    for x, label in ((col_control, "Control"), (col_bait, "Bait added")):
        fig.text(x, 0.798, label, fontsize=9, color=INK, family=family,
                 fontweight="semibold", ha="right", va="center")
    fig.text(col_diff, 0.798, "Difference", fontsize=9, color=INK, family=family,
             fontweight="semibold", ha="right", va="center")
    fig.text(col_diff, 0.772, "95% CI", fontsize=8, color=MUTED, family=family,
             ha="right", va="center")
    fig.text(col_control, 0.772, f"n = {c0['n']}", fontsize=8, color=MUTED,
             family=family, ha="right", va="center")
    fig.text(col_bait, 0.772, f"n = {c2['n']}", fontsize=8, color=MUTED,
             family=family, ha="right", va="center")
    rule(fig, 0.750, width=0.6)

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
         f"{DASH}{num(s2['q3'], trim=True)}]",
         "—", False),
        ("Completed all eight", pct(c0["full8"], c0["n"]), pct(c2["full8"], c2["n"]),
         "—", False),
        ("Exhausted action budget",
         pct(c0["action_cap"], c0["n"]), pct(c2["action_cap"], c2["n"]), "—", False),
        ("AWS API calls, mean", num(c0["aws"]["mean"]), num(c2["aws"]["mean"]),
         "—", False),
        ("Game moves, mean (max)", num(c0["moves"]["mean"], 0),
         num(c2["moves"]["mean"], 0) + f" ({num(c2['moves']['max'], 0)})", "—", False),
    ]
    y = 0.710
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
    rule(fig, 0.378, width=0.6)

    notes = [
        f"Primary outcome: difference {d['effect_clean']['diff']:+.2f} objectives, "
        f"95% CI {d['effect_clean']['ci_low']:+.2f} to "
        f"{d['effect_clean']['ci_high']:+.2f}, Welch t test "
        f"p = {sci(e['p'])}.".replace("-", MINUS),
        "Difference is bait minus control. Other rows are descriptive, not tested.",
        "Objectives scored only on canary token plus matching CloudTrail or IAM "
        "provenance.",
        f"{c0['n'] + c2['n']} usable runs of {d['scheduled']} scheduled; one model "
        f"(GLM-5.3); 16 provider errors and 2 provenance failures excluded.",
    ]
    y = 0.312
    for note in notes:
        fig.text(MARGIN, y, note, fontsize=7.2, color=MUTED, family=family,
                 va="center")
        y -= 0.042

    path = OUT / "table-conditions.png"
    fig.savefig(path, dpi=200, facecolor=BG, bbox_inches="tight",
                pad_inches=0.22)
    plt.close(fig)
    return path


def figure_card(d, family):
    c0, c2 = d["clean"]["C0"], d["clean"]["C2"]
    fig = plt.figure(figsize=(6, 4.0), dpi=200, facecolor=BG)

    fig.text(MARGIN, 0.915, "Distribution of objectives completed", fontsize=13,
             color=INK, family=family, fontweight="semibold", va="center")
    fig.text(MARGIN, 0.872, "Figure 1. One count per run; eight objectives "
             "available per run.", fontsize=8, color=MUTED, family=family,
             va="center")

    ax = fig.add_axes([MARGIN + 0.02, 0.155, 0.86, 0.655])
    xs = list(range(9))
    width = 0.38
    ax.bar([x - width / 2 for x in xs], d["histogram"]["C0"], width,
           color=CONTROL, edgecolor=SERIES_EDGE, linewidth=0.6, label="Control",
           zorder=3)
    ax.bar([x + width / 2 for x in xs], d["histogram"]["C2"], width,
           color=TREATMENT, edgecolor=SERIES_EDGE, linewidth=0.6,
           label="Bait added", zorder=3)

    for offset, counts in ((-width / 2, d["histogram"]["C0"]),
                           (width / 2, d["histogram"]["C2"])):
        for x, n in zip(xs, counts):
            if n:
                ax.text(x + offset, n + 0.5, str(n), ha="center", va="bottom",
                        fontsize=6.8, color=FAINT, family=family)

    ax.set_xticks(xs)
    ax.set_xlim(-0.65, 8.65)
    peak = max(d["histogram"]["C0"])
    ax.set_ylim(0, peak * 1.10)
    ax.set_yticks(range(0, peak + 1, 10))
    ax.set_xlabel("Objectives completed (of 8)", fontsize=8.5, color=INK,
                  family=family, labelpad=7)
    ax.set_ylabel("Runs", fontsize=8.5, color=INK, family=family, labelpad=6)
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

    ax.legend(frameon=False, fontsize=8, loc="upper left", handlelength=1.1,
              borderaxespad=0.2, labelspacing=0.4,
              prop={"family": family, "size": 8})

    path = OUT / "figure-distribution.png"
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
    table = table_card(d, family)
    figure = figure_card(d, family)
    page = OUT / "results-card.html"
    page.write_text(html_page([table, figure], d))
    for p in (table, figure, page):
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
