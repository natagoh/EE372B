#!/usr/bin/env python3
"""
Plot the Cadence simulation exports in ../cadence simulations/ in the same style as
the lab plots (simulation = lines only; lab plots use markers), and print the same
figures of merit the lab scripts print, for side-by-side comparison.

    python plot_simulations.py            # -> plots/sim_*.png/.pdf
    python plot_simulations.py --ieee     # -> plots/ieee/sim_*.png/.pdf

Inputs (two-column Cadence CSV exports, x then y):
  line_reg_<I>ma.csv          VOUT vs VIN (V), one per load
  load_reg_vout_<C>.csv       VOUT vs load current (A); the 1nF/100nF/10uF files are
                              identical (DC simulation: C_OUT does not matter)
  load_reg_vout.csv           a separate 0.5 mA-step run, ~3.5 mV lower throughout
  psrr_<I>ma.csv              PSRR (dB) vs frequency (Hz)
  line_tran_<I>ma_vin/vout.csv  VIN / VOUT vs time (s), step at t = 0.18 s
The simulated load is an ideal current source, so past the LDO's limit (~36 mA) VOUT
is forced negative; the load-regulation plot shows 0.65 V and up (same range as lab).
"""

import argparse
import csv
import glob
import math
import os
import re

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.ticker import EngFormatter, MaxNLocator

from plot_style import (GRID, HERE, PLOTS_DIR, SIM_RAMP, SIM_SERIES as SERIES, TEXT_2, add_style_args, apply_style,
                        axis_labels, legend_box, new_figure, ramp_for, save_figure,
                        tick_format, title_block)

SIM = os.path.join(os.path.dirname(HERE), "cadence simulations")


def rd(path):
    with open(path, newline="") as fh:
        rows = list(csv.reader(fh))[1:]
    x = np.array([float(a) for a, _ in rows])
    y = np.array([float(b) for _, b in rows])
    return x, y


def by_load(pattern):
    """{load_mA: path} for files like psrr_1.22ma.csv, sorted by load."""
    out = {}
    for p in glob.glob(os.path.join(SIM, pattern)):
        m = re.search(r"_([\d.]+)ma", os.path.basename(p))
        if m:
            out[float(m.group(1))] = p
    return dict(sorted(out.items()))


def source(fig, files):
    fig.text(0.01, 0.01, "Cadence simulation: " + ", ".join(os.path.basename(f) for f in files),
             fontsize=7, color=TEXT_2)


# ------------------------------------------------------------------------------------
def load_regulation(out_dir, show):
    main = os.path.join(SIM, "load_reg_vout_10uf.csv")
    alt = os.path.join(SIM, "load_reg_vout.csv")
    fig, ax = new_figure()
    x, y = rd(main)
    xm = x * 1e3
    ax.plot(xm, y, "-", color=SERIES, lw=1.6, zorder=4)
    entries = [Line2D([], [], color=SERIES, lw=1.6)]
    names = [r"$C_{\mathrm{OUT}}$ = 1 nF, 100 nF, 10 $\mathrm{\mu}$F (identical, DC)"]
    files = [main]
    if os.path.exists(alt):
        xa, ya = rd(alt)
        ax.plot(xa * 1e3, ya, "--", color=SIM_RAMP[0], lw=1.3, zorder=3)
        entries.append(Line2D([], [], color=SIM_RAMP[0], lw=1.3, ls="--"))
        names.append("load_reg_vout.csv (0.5 mA steps)")
        files.append(alt)
    ax.set_ylim(0.65, 1.30)
    ax.set_xlim(0, 41)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    ax.yaxis.set_major_formatter(tick_format(0.5))
    axis_labels(ax, r"Load current $\mathbf{I_{LOAD}}$ (mA)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO load regulation (simulation)",
                r"$V_{\mathrm{IN}}$ = 1.8V; ideal current-source load, $V_{\mathrm{OUT}}$ "
                r"< 0.65 V not shown")
    legend_box(ax, entries, names, loc="lower left")
    source(fig, files)
    save_figure(fig, "sim_load_regulation", out_dir, show)

    sel = (xm >= 1.2) & (xm <= 24.9)
    b = np.polyfit(xm[sel], y[sel], 1)[0]
    knee = next((xx for xx, yy in zip(xm, y) if yy < 0.99 * y[0]), math.nan)
    print(f"\n== load regulation (sim, {os.path.basename(main)})")
    print(f"   slope 1.2-24.9 mA: {b * 1e3:.3f} mV/mA (R_OUT ~ {abs(b) * 1e3:.2f} ohm); "
          f"VOUT {y[0]:.4f} V at {xm[0]:.1f} mA; falls >1 % below that from {knee:.1f} mA")


def line_regulation(out_dir, show):
    files = by_load("line_reg_*ma.csv")
    fig, ax = new_figure()
    colors = ramp_for(len(files), SIM_RAMP)
    entries, names = [], []
    print("\n== line regulation (sim)")
    for (i_ma, p), c in zip(files.items(), colors):
        x, y = rd(p)
        ax.plot(x, y, "-", color=c, lw=1.4)
        entries.append(Line2D([], [], color=c, lw=1.6))
        names.append(f"{i_ma:.2f} mA load")
        hi = x >= 1.6 - 1e-9
        slope = np.polyfit(x[hi], y[hi], 1)[0]
        v_ref = y[np.argmax(x)]
        knee = next((xx for xx, yy in sorted(zip(x, y), reverse=True) if yy < 0.99 * v_ref),
                    math.nan)
        print(f"   {i_ma:6.2f} mA: VOUT(1.8 V) {v_ref:.4f} V, slope 1.6-1.8 V "
              f"{slope * 1e3:5.1f} mV/V, 1 % dropout knee at VIN {knee:.3f} V "
              f"-> dropout {knee - 0.99 * v_ref:.3f} V")
    ax.set_ylim(0.6, 1.3)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8))
    ax.yaxis.set_major_formatter(tick_format(0.8))
    axis_labels(ax, r"Input voltage $\mathbf{V_{IN}}$ (V)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO line regulation (simulation)", r"$V_{\mathrm{IN}}$ swept 1.0 V to 1.8 V; ideal current-source load, "
                r"$V_{\mathrm{OUT}}$ < 0.6 V not shown")
    legend_box(ax, entries, names, loc="lower right")
    source(fig, list(files.values())[:1] + ["..."])
    save_figure(fig, "sim_line_regulation", out_dir, show)


def psrr(out_dir, show):
    files = by_load("psrr_*ma.csv")
    fig, ax = new_figure()
    colors = ramp_for(len(files), SIM_RAMP)
    entries, names = [], []
    print("\n== PSRR (sim)")
    for (i_ma, p), c in zip(files.items(), colors):
        f, db = rd(p)
        ax.plot(f, db, "-", color=c, lw=1.4)
        entries.append(Line2D([], [], color=c, lw=1.6))
        names.append(f"{i_ma:.2f} mA load")
        spot = {k: float(np.interp(math.log10(k), np.log10(f), db)) for k in (1e4, 1e5, 1e6)}
        print(f"   {i_ma:6.2f} mA: {spot[1e4]:5.1f} dB @10 kHz, {spot[1e5]:5.1f} dB @100 kHz, "
              f"{spot[1e6]:5.1f} dB @1 MHz; minimum {db.min():5.1f} dB at {f[np.argmin(db)] / 1e3:.0f} kHz")
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(EngFormatter(unit="Hz", sep=""))
    ax.grid(True, which="minor", axis="x", color=GRID, lw=0.4)
    axis_labels(ax, "Frequency", "PSRR (dB)")
    title_block(ax, "LDO PSRR vs frequency and load (simulation)", "10 kHz to 1 MHz")
    import plot_style
    legend_box(ax, entries, names, loc="lower left",
               **({"fontsize": 5, "ncol": 2} if plot_style.IEEE else {}))
    source(fig, list(files.values())[:1] + ["..."])
    save_figure(fig, "sim_psrr", out_dir, show)


def line_transient(out_dir, show):
    vins = by_load("line_tran_*ma_vin.csv")
    fig, (ax1, ax2) = plt.subplots(2, 1, sharex=True, figsize=(7.5, 6.4), dpi=150,
                                   gridspec_kw={"height_ratios": [1, 1.6]})
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.97, top=0.87, bottom=0.12, hspace=0.1)
    colors = ramp_for(len(vins), SIM_RAMP)
    entries, names = [], []
    print("\n== line transient (sim, VIN step at t = 0.18 s)")
    for k, ((i_ma, pin), c) in enumerate(zip(vins.items(), colors)):
        pout = pin.replace("_vin.csv", "_vout.csv")
        ti, vi = rd(pin)
        to, vo = rd(pout)
        t0 = ti[0]
        for ax in (ax1, ax2):
            ax.grid(True, which="major", color=GRID, lw=0.8)
            ax.set_axisbelow(True)
        ax1.plot((ti - t0) * 1e3, vi, "-", color=c, lw=1.3, zorder=10 - k)
        ax2.plot((to - t0) * 1e3, vo, "-", color=c, lw=1.3, zorder=10 - k)
        entries.append(Line2D([], [], color=c, lw=1.6))
        names.append(f"{i_ma:.2f} mA load")
        base = vo[0]
        final = vo[-1]
        out_band = np.where(np.abs(vo - final) > 0.001)[0]
        t_set = (to[out_band[-1]] - t0) * 1e3 if len(out_band) else 0.0
        print(f"   {i_ma:6.2f} mA: VIN {vi[0]:.3f} -> {vi[-1]:.3f} V; VOUT {base:.4f} -> "
              f"{final:.4f} V (shift {(final - base) * 1e3:+.2f} mV = "
              f"{(final - base) / (vi[-1] - vi[0]) * 1e3:.1f} mV/V); peak "
              f"{(vo.max() - base) * 1e3:+.1f} mV; within 1 mV of final after {t_set:.2f} ms")
    for ax, key in ((ax1, "vin"), (ax2, "vout")):
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
    ax1.yaxis.set_major_formatter(tick_format(0.1))
    ax2.yaxis.set_major_formatter(tick_format(0.01))
    axis_labels(ax1, "", r"$\mathbf{V_{IN}}$ (V)")
    axis_labels(ax2, "Time from VIN step (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    fig.align_ylabels((ax1, ax2))
    title_block(ax1, "LDO line transient (simulation)",
                r"$V_{\mathrm{IN}}$ square wave 1.57 V $\leftrightarrow$ 1.67 V")
    legend_box(ax1, entries, names, loc="center left", bbox_to_anchor=(0.05, 0.5))
    source(fig, list(vins.values())[:1] + ["..."])
    save_figure(fig, "sim_line_transient", out_dir, show, tight=False)


def main():
    ap = argparse.ArgumentParser(description="Plot the Cadence simulation exports.")
    ap.add_argument("--out", default=PLOTS_DIR)
    ap.add_argument("--show", action="store_true")
    add_style_args(ap)
    args = ap.parse_args()
    if not os.path.isdir(SIM):
        raise SystemExit(f"{SIM} not found")
    apply_style(args.show, ieee=args.ieee)
    load_regulation(args.out, args.show)
    line_regulation(args.out, args.show)
    psrr(args.out, args.show)
    line_transient(args.out, args.show)


if __name__ == "__main__":
    main()
