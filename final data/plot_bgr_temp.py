#!/usr/bin/env python3
"""
Plot the bandgap reference vs temperature (bgr_vs_temp.csv: order, temp_c, vbgr_v).

    python plot_bgr_temp.py          # -> plots/bgr_vs_temp.png/.pdf
    python plot_bgr_temp.py --ieee   # -> plots/ieee/

All readings are drawn alike and joined in temperature order. Prints the box-method temperature coefficient
(max - min) / (mean x temperature span) and the least-squares slope.
"""

import argparse
import csv
import os

import numpy as np
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from plot_style import (HERE, PLOTS_DIR, SERIES, add_style_args, apply_style, axis_labels,
                        legend_box, new_figure, save_figure, source_note, title_block)


def main():
    ap = argparse.ArgumentParser(description="Plot V_BGR vs temperature.")
    ap.add_argument("csv", nargs="?", default=os.path.join(HERE, "bgr_vs_temp.csv"))
    ap.add_argument("--out", default=PLOTS_DIR)
    ap.add_argument("--show", action="store_true")
    add_style_args(ap)
    args = ap.parse_args()
    with open(args.csv, newline="") as fh:
        rows = [r for r in csv.DictReader(l for l in fh if not l.startswith("#"))]
    t = np.array([float(r["temp_c"]) for r in rows])
    v = np.array([float(r["vbgr_v"]) for r in rows])
    span_t = t.max() - t.min()
    tc_box = (v.max() - v.min()) / (v.mean() * span_t) * 1e6
    slope = np.polyfit(t, v, 1)[0]

    apply_style(args.show, ieee=args.ieee)
    fig, ax = new_figure()
    o = np.argsort(t)                     # all readings alike, joined in temperature order
    ax.plot(t[o], v[o] * 1e3, "-", color=SERIES, lw=1.2, marker="o", ms=5, zorder=4)
    entries = [Line2D([], [], color=SERIES, lw=1.2, marker="o", ms=5)]
    names = [r"$V_{\mathrm{BGR}}$, measured"]
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(lambda y, _: f"{y:.1f}")
    pad = 0.15 * (v.max() - v.min()) * 1e3
    ax.set_ylim(v.min() * 1e3 - pad, v.max() * 1e3 + pad)
    axis_labels(ax, "Temperature (°C)", r"$\mathbf{V_{BGR}}$ (mV)")
    title_block(ax, "Bandgap reference vs temperature",
                f"{t.min():.1f} to {t.max():.1f} °C; box-method TC {tc_box:.0f} ppm/°C")
    legend_box(ax, entries, names, loc="upper left")
    source_note(fig, args.csv)
    save_figure(fig, "bgr_vs_temp", args.out, args.show)
    print(f"\nV_BGR {v.min():.6f} .. {v.max():.6f} V over {t.min():.1f} .. {t.max():.1f} C "
          f"(spread {(v.max() - v.min()) * 1e3:.3f} mV); box TC {tc_box:.1f} ppm/C; "
          f"LS slope {slope * 1e6:+.1f} uV/C = {slope / v.mean() * 1e6:+.1f} ppm/C")


if __name__ == "__main__":
    main()
