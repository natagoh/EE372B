#!/usr/bin/env python3
"""
Plot a VOUT-only startup capture scraped from the scope screen (startup_scope_*.csv:
time_s, ch2_volts, clipped), in the same style as the other lab plots.

    python plot_startup_scope.py                 # newest startup_scope_*.csv here
    python plot_startup_scope.py startup_scope_20261205-160701.csv
    python plot_startup_scope.py --ieee          # -> plots/ieee/

t = 0 is VOUT's own rising edge (the scope trigger); there is no VIN trace, so any
delay between VIN coming up and VOUT starting to rise is not included. Samples at
the scope's ADC range ends are clipped: the true level there is beyond the dashed
range line (pre-startup level below it, the first overshoot above it).
Writes plots/startup_scope.png/.pdf and prints the settling numbers.
"""

import argparse
import csv
import glob
import os

import numpy as np
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from plot_style import (HERE, PLOTS_DIR, SERIES, TEXT_2, add_style_args, apply_style,
                        axis_labels, legend_box, new_figure, save_figure, source_note,
                        tick_format, title_block)


def read(path):
    with open(path, newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and not r[0].startswith("#")]
    hdr, rows = rows[0], rows[1:]
    d = {k: np.array([float(r[i]) for r in rows]) for i, k in enumerate(hdr)}
    return d["time_s"], d["ch2_volts"], d.get("clipped", np.zeros(len(rows))).astype(bool)


def main():
    ap = argparse.ArgumentParser(description="Plot a VOUT-only startup scope capture.")
    ap.add_argument("csv", nargs="?")
    ap.add_argument("--out", default=PLOTS_DIR)
    ap.add_argument("--show", action="store_true")
    add_style_args(ap)
    args = ap.parse_args()
    src = args.csv or max(glob.glob(os.path.join(HERE, "startup_scope_*.csv")),
                          key=os.path.getmtime, default=None)
    if not src:
        raise SystemExit("No startup_scope_*.csv here.")
    apply_style(args.show, ieee=args.ieee)
    t, v, clip = read(src)
    lo, hi = v.min(), v.max()
    final = float(np.median(v[-200:]))
    t_edge = t[int(np.argmax(v > lo + 0.02))]
    x = (t - t_edge) * 1e3
    out1 = np.where(np.abs(v - final) > 0.01 * final)[0]
    t_set = x[min(out1[-1] + 1, len(x) - 1)]
    top = np.where(v >= hi - 1e-6)[0]
    after = x > x[top[-1]]
    i_min = np.flatnonzero(after)[np.argmin(v[after])]

    fig, ax = new_figure()
    ax.plot(x, v, "-", color=SERIES, lw=1.2, zorder=4)
    for lvl in (lo, hi):
        ax.axhline(lvl, color=TEXT_2, lw=0.8, ls="--", zorder=2)
    ax.axhspan(final * 0.99, final * 1.01, color=SERIES, alpha=0.10, lw=0, zorder=1)
    ax.axvline(t_set, color=TEXT_2, lw=0.8, ls=":", zorder=2)
    ax.annotate(f"within 1 %\nafter {t_set:.1f} ms", (t_set, lo + 0.62 * (hi - lo)),
                xytext=(-4, 0), textcoords="offset points", fontsize=8, color=TEXT_2,
                ha="right", va="center")
    ax.annotate(f"{v[i_min]:.3f} V", (x[i_min], v[i_min]), xytext=(6, -2),
                textcoords="offset points", fontsize=8, color=TEXT_2)
    ax.annotate(f"final {final:.4f} V", (x[0], final * 1.01), xytext=(4, 3),
                textcoords="offset points", fontsize=8, color=TEXT_2, ha="left")
    ax.set_xlim(x[0], x[-1])
    pad = 0.04 * (hi - lo)
    ax.set_ylim(lo - pad, hi + pad)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=10, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=8, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(tick_format(hi - lo))
    axis_labels(ax, r"Time from $\mathbf{V_{OUT}}$ rising edge (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO startup", r"$V_{\mathrm{OUT}}$ only (no $V_{\mathrm{IN}}$ trace); "
                "flat sections at the dashed lines are beyond the scope range")
    legend_box(ax, [Line2D([], [], color=SERIES, lw=1.6),
                    Line2D([], [], color=TEXT_2, lw=0.8, ls="--"),
                    Line2D([], [], color=SERIES, alpha=0.25, lw=6)],
               [r"$V_{\mathrm{OUT}}$", "scope range limit", r"$\pm$1 % of final"],
               loc="center left", bbox_to_anchor=(0.02, 0.62))
    source_note(fig, src)
    save_figure(fig, "startup_scope", args.out, args.show)

    print(f"\n== {os.path.basename(src)}  (t = 0 at VOUT rising edge)")
    print(f"   final {final:.4f} V; above the {hi:.3f} V range limit from {x[top[0]]:.2f} "
          f"to {x[top[-1]]:.2f} ms; undershoot {v[i_min]:.4f} V at {x[i_min]:.2f} ms; "
          f"within 1 % of final after {t_set:.2f} ms")


if __name__ == "__main__":
    main()
