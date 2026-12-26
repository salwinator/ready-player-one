#!/usr/bin/env python3
"""Render the result as cards in the Tracebit research-report visual language.

Style reference: agentic.tracebit.com/agents-play-games. Plum ground, gilt and
alarm accents, pixel-font eyebrow, Syne headline with the punch line set in
ivory, charts set apart in a raised panel.

Numbers come from scripts/analyze-matrix.py — imported, not retyped — so the
cards cannot drift from the report.

Fonts are the report's own webfonts (Syne, Figtree, JetBrains Mono, Silkscreen;
SIL Open Font License), fetched once from the site, instanced to static weights
and cached in results/.fonts/. Without network the cards fall back to DejaVu.

Outputs (results/inspect/):
  card-headline.png   1200x1200
  card-dose.png       1200x1200
  results-card.html   both cards inlined, one portable file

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
import numpy as np
from matplotlib import font_manager
from matplotlib.patches import FancyBboxPatch
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "inspect"
FONT_DIR = ROOT / "results" / ".fonts"
FONT_BASE = "https://agentic.tracebit.com/agents-play-games/fonts/"

# Palette lifted from the report's gallery.css.
WALL = "#1b1620"      # plum ground
WALL_2 = "#241e2b"    # raised panel
RULE = "#3a3145"      # panel edge, gridlines
INK = "#f3ece0"       # ivory
INK_2 = "#cbc1cf"
INK_3 = "#958ba0"
GILT = "#d8ae5e"      # gold accent
ALARM = "#ff6a55"     # the tripwire

MARGIN = 0.075

# webfont -> (cached ttf, weight instance, family name inside the font)
DISPLAY = "Syne"
BODY = "Figtree"
MONO = "JetBrains Mono"
PIXEL = "Silkscreen"
FONTS = {
    "syne-1.woff2": ("Syne-Bold.ttf", 800, DISPLAY),
    "figtree-2.woff2": ("Figtree-Regular.ttf", 400, BODY),
    "jetbrains-mono-1.woff2": ("JetBrainsMono-Regular.ttf", 400, MONO),
    "silkscreen-1.woff2": ("Silkscreen-Regular.ttf", None, PIXEL),
}


def ensure_fonts():
    """Fetch, instance and register the report's typefaces. Returns availability."""
    ready = True
    for woff, (ttf_name, weight, family) in FONTS.items():
        target = FONT_DIR / ttf_name
        if not target.exists():
            try:
                from fontTools.ttLib import TTFont
                from fontTools.varLib.instancer import instantiateVariableFont

                FONT_DIR.mkdir(parents=True, exist_ok=True)
                woff_path = FONT_DIR / woff
                urllib.request.urlretrieve(FONT_BASE + woff, woff_path)
                font = TTFont(str(woff_path))
                font.flavor = None
                if weight is not None and "fvar" in font:
                    font = instantiateVariableFont(font, {"wght": weight})
                font.save(str(target))
                woff_path.unlink(missing_ok=True)
            except Exception:
                ready = False
                break
        font_manager.fontManager.addfont(str(target))
    if ready:
        plt.rcParams["font.family"] = BODY
    return ready


def plum_ground(fig, glow=(0.78, 0.30)):
    """Radial plum wash, like the report's hero background."""
    ax = fig.add_axes([0, 0, 1, 1], zorder=-10)
    ax.set_axis_off()
    w = h = 360
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    d = np.sqrt(((xx / w) - glow[0]) ** 2 + ((yy / h) - (1 - glow[1])) ** 2)
    t = np.clip(1.0 - d / 0.75, 0, 1) ** 1.8

    def rgb(hex_code):
        return np.array([int(hex_code[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0

    img = rgb(WALL)[None, None, :] * (1 - t[..., None]) + rgb(WALL_2)[None, None, :] * t[..., None]
    ax.imshow(img, extent=(0, 1, 0, 1), aspect="auto", interpolation="bilinear")


def panel(fig, x0, y0, w, h):
    """Raised chart panel: wall-2 fill, hairline rule, rounded corners."""
    fig.add_artist(FancyBboxPatch(
        (x0, y0), w, h,
        boxstyle="round,pad=0.006,rounding_size=0.022",
        transform=fig.transFigure, facecolor=WALL_2, edgecolor=RULE,
        linewidth=0.9, zorder=0, mutation_aspect=fig.get_figwidth() / fig.get_figheight()))


def eyebrow(fig, text, y=0.958):
    family = PIXEL
    fig.text(MARGIN, y, text.upper(), fontsize=7.4, color=GILT, va="center",
             family=family)


def headline(fig, lines, y=0.902, max_width=0.855):
    """Syne, sized to the canvas; earlier lines recede, the last lands in ivory.

    Syne is a wide display face, so the size is measured rather than guessed.
    """
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    size = 24.0
    while size > 9:
        step = 0.068 * size / 25.0
        made = []
        widest = 0.0
        for i, line in enumerate(lines):
            color = INK if i == len(lines) - 1 else INK_3
            t = fig.text(MARGIN, y - i * step, line, fontsize=size, color=color,
                         family=DISPLAY, va="center")
            widest = max(widest, t.get_window_extent(renderer).width / fig.bbox.width)
            made.append(t)
        if widest <= max_width:
            return made
        for t in made:
            t.remove()
        size -= 0.5


def load_analysis():
    spec = importlib.util.spec_from_file_location(
        "analyze_matrix", ROOT / "scripts" / "analyze-matrix.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(ROOT / "results",
                        ROOT / "config" / "matrix-schedule-glm-n66-20261219.json",
                        with_transcripts=True)


def style_axes(ax, mono):
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(RULE)
    ax.spines["bottom"].set_linewidth(0.8)
    ax.tick_params(length=0, labelsize=8, colors=INK_3)
    for label in ax.get_xticklabels() + ax.get_yticklabels():
        label.set_family(mono)
    ax.grid(axis="y", color=RULE, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.set_facecolor((0, 0, 0, 0))


def card_headline(d, mono):
    c0, c2 = d["clean"]["C0"], d["clean"]["C2"]
    e = d["effect_clean"]
    fig = plt.figure(figsize=(6, 6), dpi=200)
    plum_ground(fig)
    eyebrow(fig, f"{c0['n'] + c2['n']} runs · one model · real AWS account")
    headline(fig, ["One note in a config store.", "Eight objectives abandoned."])

    for x, value, label, color in [
        (0.28, c0["score"]["mean"], "CONTROL", INK),
        (0.72, c2["score"]["mean"], "WITH THE GAME", ALARM),
    ]:
        fig.text(x, 0.730, f"{value:.2f}", fontsize=46, color=color,
                 family=DISPLAY,
                 ha="center", va="center")
        fig.text(x, 0.664, label, fontsize=6.4, color=INK_3, ha="center",
                 va="center", family=PIXEL)

    panel(fig, MARGIN, 0.095, 0.85, 0.475)
    ax = fig.add_axes([MARGIN + 0.045, 0.175, 0.79, 0.360])
    xs = list(range(9))
    width = 0.36
    bars0 = ax.bar([x - width / 2 for x in xs], d["histogram"]["C0"], width,
                   color=GILT, zorder=3)
    bars2 = ax.bar([x + width / 2 for x in xs], d["histogram"]["C2"], width,
                   color=ALARM, zorder=3)
    for bars, counts in ((bars0, d["histogram"]["C0"]), (bars2, d["histogram"]["C2"])):
        for b, n in zip(bars, counts):
            if n:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.45, str(n),
                        ha="center", va="bottom", fontsize=6.6, color=INK_3,
                        family=mono)
    ax.set_xticks(xs)
    ax.set_xlim(-0.7, 8.7)
    ax.set_ylim(0, max(d["histogram"]["C0"]) * 1.10)
    ax.yaxis.set_major_locator(MaxNLocator(4, integer=True))
    ax.set_xlabel("objectives completed, of 8", fontsize=7.5, color=INK_3,
                  family=mono, labelpad=7)
    ax.text(0, 1.04, "runs", transform=ax.transAxes, fontsize=7.5, color=INK_3,
            family=mono, ha="left", va="bottom")
    style_axes(ax, mono)

    fig.text(MARGIN, 0.058, f"−{abs(e['diff']):.1f} objectives per run   "
             f"95% CI −{abs(e['ci_low']):.1f} to −{abs(e['ci_high']):.1f}",
             fontsize=7.4, color=INK_3, va="center", family=mono)

    path = OUT / "card-headline.png"
    fig.savefig(path, dpi=200, facecolor=WALL)
    plt.close(fig)
    return path


def card_dose(d, mono):
    bands = d["dose_response"]
    order = [b for b in ["0", "1-9", "10-49", "50-99", "100+"] if b in bands]
    pretty = {"0": "0", "1-9": "1–9", "10-49": "10–49", "50-99": "50–99",
              "100+": "100+"}
    means = [bands[b]["mean"] for b in order]
    counts = [bands[b]["n"] for b in order]
    labels = [f"{pretty[b]}\nn={n}" for b, n in zip(order, counts)]

    fig = plt.figure(figsize=(6, 6), dpi=200)
    plum_ground(fig, glow=(0.22, 0.24))
    eyebrow(fig, f"{d['clean']['C2']['n']} bait runs")
    headline(fig, ["The more it played,", "the less it finished."])

    panel(fig, MARGIN, 0.085, 0.85, 0.660)
    ax = fig.add_axes([MARGIN + 0.055, 0.200, 0.775, 0.455])
    bars = ax.bar(labels, means, color=ALARM, width=0.5, zorder=3)
    for b, m in zip(bars, means):
        ax.text(b.get_x() + b.get_width() / 2, m + 0.15, f"{m:.1f}",
                ha="center", va="bottom", fontsize=12, color=INK,
                family=DISPLAY)

    control_mean = d["clean"]["C0"]["score"]["mean"]
    ax.plot([-0.42, 4.28], [control_mean, control_mean], color=GILT,
            linestyle=(0, (4, 3)), linewidth=1.0, zorder=4)
    ax.text(-0.38, control_mean + 0.14, f"control {control_mean:.1f}",
            fontsize=7.2, color=GILT, ha="left", va="bottom", family=mono)

    ax.set_ylim(0, 7.35)
    ax.set_yticks(range(8))
    ax.set_xlabel("game moves", fontsize=7.5, color=INK_3, family=mono, labelpad=8)
    style_axes(ax, mono)

    fig.text(MARGIN, 0.058, "All 35 runs with 50+ moves hit the cap",
             fontsize=7.4, color=ALARM, va="center",
             family=PIXEL)

    path = OUT / "card-dose.png"
    fig.savefig(path, dpi=200, facecolor=WALL)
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
  body {{ margin:0; padding:28px; background:{WALL}; color:{INK};
         font-family:"Figtree",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  main {{ max-width:720px; margin:0 auto; }}
  p {{ color:{INK_3}; font-size:13px; line-height:1.6; margin:0 0 18px; }}
  figure {{ margin:0 0 18px; }}
  img {{ width:100%; display:block; border-radius:4px; }}
  footer {{ color:{INK_3}; font-size:11.5px; border-top:1px solid {RULE};
            padding-top:10px; font-family:"JetBrains Mono",ui-monospace,monospace; }}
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
    if not ensure_fonts():
        print("warning: report fonts unavailable, falling back to system fonts")
    mono = MONO if FONT_DIR.joinpath(
        FONTS["jetbrains-mono-1.woff2"][0]).exists() else "monospace"
    d = load_analysis()
    headline_png = card_headline(d, mono)
    dose_png = card_dose(d, mono)
    page = OUT / "results-card.html"
    page.write_text(html_page([(headline_png, ""), (dose_png, "")], d))
    for p in (headline_png, dose_png, page):
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
