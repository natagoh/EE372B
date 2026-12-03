#!/usr/bin/env python3
"""
Plot LDO / bandgap startup captures from pico/capture_startup.py.

    python plot_startup.py                      # newest startup_*.csv in this folder
    python plot_startup.py startup_run1.csv
    python plot_startup.py --ieee               # IEEE style -> plots/ieee/
    python plot_startup.py --xmax 60            # zoom the time axis (ms after VIN edge)

Writes plots/startup.png/.pdf: stacked VIN / VOUT / V_BGR (if captured) vs time, one
colour per load, t = 0 where VIN crosses 50 % of its final value. Prints the startup
times (from the matching *_summary.csv if present, else recomputed the same way:
t90 = time to 90 % of final, t_1% = settled within +/-1 % of final).
"""

import argparse
import csv
import glob
import math
import os
from collections import OrderedDict

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from plot_style import (GRID, HERE, PLOTS_DIR, TEXT_2, add_style_args, apply_style,
                        axis_labels, legend_box, ramp_for, save_figure, tick_format,
                        title_block)


def crossing(t, v, level, start=0):
    for i in range(max(1, start), len(v)):
        if v[i - 1] < level <= v[i]:
            return t[i - 1] + (level - v[i - 1]) / (v[i] - v[i - 1]) * (t[i] - t[i - 1])
    return math.nan


def metrics(t, v, t0):
    n = len(v)
    final = float(np.median(v[int(0.8 * n):]))
    start = float(np.median(v[: max(1, int(0.05 * n))]))
    i0 = int(np.searchsorted(t, t0))
    t90 = crossing(t, v, start + 0.9 * (final - start), i0)
    out = np.where(np.abs(v - final) > 0.01 * abs(final))[0]
    out = out[out >= i0]
    t_set = t[min(out[-1] + 1, n - 1)] if len(out) else t[i0]
    return final, t90 - t0, t_set - t0, float(v[i0:].max()) - final


def read(path):
    with open(path, newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and not r[0].startswith("#")]
    hdr = rows[0]
    caps = OrderedDict()
    for r in rows[1:]:
        d = dict(zip(hdr, r))
        c = caps.setdefault(d["load_code"], {"i_ma": float(d["i_load_mA"]), "t": [], "vin": [],
                                             "vout": [], "vbgr": [], "note": d.get("note", ""),
                                             "cout": d.get("cout_config", "")})
        c["t"].append(float(d["time_s"]))
        c["vin"].append(float(d["vin_v"]))
        c["vout"].append(float(d["vout_v"]))
        if d.get("vbgr_v"):
            c["vbgr"].append(float(d["vbgr_v"]))
    for c in caps.values():
        for k in ("t", "vin", "vout", "vbgr"):
            c[k] = np.array(c[k])
        fin = float(np.median(c["vin"][int(0.8 * len(c["vin"])):]))
        c["t0"] = crossing(c["t"], c["vin"], 0.5 * fin)
        c["x"] = (c["t"] - c["t0"]) * 1e3                       # ms from the VIN edge
    return caps


def main():
    ap = argparse.ArgumentParser(description="Plot LDO / BGR startup.")
    ap.add_argument("csv", nargs="?", help="startup_*.csv (default: newest here)")
    ap.add_argument("--xmax", type=float, help="time axis end (ms after the VIN edge)")
    ap.add_argument("--out", default=PLOTS_DIR, help="output folder")
    ap.add_argument("--show", action="store_true")
    add_style_args(ap)
    args = ap.parse_args()

    src = args.csv or next(iter(sorted(
        (f for f in glob.glob(os.path.join(HERE, "startup_*.csv")) if not f.endswith("_summary.csv")),
        key=os.path.getmtime, reverse=True)), None)
    if not src:
        raise SystemExit("No startup_*.csv here - run pico/capture_startup.py first.")
    apply_style(args.show, ieee=args.ieee)
    caps = read(src)
    have_bgr = any(len(c["vbgr"]) for c in caps.values())
    panels = [("vin", r"$\mathbf{V_{IN}}$ (V)"), ("vout", r"$\mathbf{V_{OUT}}$ (V)")]
    if have_bgr:
        panels.append(("vbgr", r"$\mathbf{V_{BGR}}$ (V)"))

    fig, axes = plt.subplots(len(panels), 1, sharex=True, figsize=(7, 2.3 * len(panels) + 1.4),
                             dpi=150)
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.97, top=0.88, bottom=0.11, hspace=0.12)
    colors = ramp_for(len(caps))
    x_lo = max(c["x"][0] for c in caps.values())
    x_hi = args.xmax or min(c["x"][-1] for c in caps.values())
    for ax, (key, ylabel) in zip(axes, panels):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        ys = []
        for k, (c, col) in enumerate(zip(caps.values(), colors)):
            if not len(c[key]):
                continue
            m = (c["x"] >= x_lo) & (c["x"] <= x_hi)
            ax.plot(c["x"][m], c[key][m], "-", color=col, lw=1.3, zorder=10 - k)
            ys += list(c[key][m])
        span = (max(ys) - min(ys)) or 0.1
        ax.set_ylim(min(ys) - 0.06 * span, max(ys) + 0.1 * span)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
        ax.yaxis.set_major_formatter(tick_format(span))
        axis_labels(ax, "", ylabel)
    axes[-1].set_xlim(x_lo, x_hi)
    axis_labels(axes[-1], r"Time from $\mathbf{V_{IN}}$ rising edge (ms)", panels[-1][1])
    fig.align_ylabels(axes)
    cout = next((c["cout"] for c in caps.values() if c["cout"]), "")
    title_block(axes[0], "LDO startup", r"$V_{\mathrm{IN}}$ 0 $\rightarrow$ "
                f"{max(float(np.median(c['vin'][-100:])) for c in caps.values()):.2f} V"
                + (f", C_OUT {cout}" if cout else ""))
    entries = [Line2D([], [], color=col, lw=1.6) for col in colors]
    names = [f"{c['i_ma']:.2f} mA load" for c in caps.values()]
    legend_box(axes[1], entries, names, loc="lower right")
    fig.text(0.01, 0.01, f"source: {os.path.basename(src)}", fontsize=7, color=TEXT_2)
    save_figure(fig, "startup", args.out, args.show, tight=False)

    print(f"\n== {os.path.basename(src)}   (times from VIN crossing 50 %)")
    print(f"{'load':>9} {'VOUT final':>10} {'t90':>8} {'t_1%':>8} {'ovs':>7}"
          + (f" {'BGR final':>10} {'t90':>8} {'t_1%':>8}" if have_bgr else ""))
    for c in caps.values():
        f, t90, t1, ov = metrics(c["t"], c["vout"], c["t0"])
        line = f"{c['i_ma']:6.2f} mA {f:10.4f} {t90 * 1e3:6.2f}ms {t1 * 1e3:6.2f}ms {ov * 1e3:+5.0f}mV"
        if len(c["vbgr"]):
            fb, b90, b1, _ = metrics(c["t"], c["vbgr"], c["t0"])
            line += f" {fb:10.4f} {b90 * 1e3:6.2f}ms {b1 * 1e3:6.2f}ms"
        print(line + (f"  ({c['note']})" if c["note"] else ""))


if __name__ == "__main__":
    main()
