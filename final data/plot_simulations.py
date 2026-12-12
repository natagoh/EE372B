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
  load_tran_il.csv            load current (A) vs time: 1.2 <-> 20.4 mA, on at 0.21 s, off 0.31 s
  load_tran_vout_<C>.csv      VOUT vs time for C_OUT = 100n / 1u / 10u / 11u, and _with_esr
                              (10 uF + 124 ohm series ESR || 100 nF)
  temp_vout.csv               VOUT (V) vs temperature (C), -25 to 125 C
  temp_vbgr.csv               bandgap V_BGR (V) vs temperature (C), -25 to 125 C
  start_up.csv                VOUT (V) vs time (s) at power-up (VIN not exported)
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


LOAD_TRAN_CASES = [("100n", r"$C_{\mathrm{OUT}}$ = 100 nF"),
                   ("1u", r"$C_{\mathrm{OUT}}$ = 1 $\mathrm{\mu}$F"),
                   ("10u", r"$C_{\mathrm{OUT}}$ = 10 $\mathrm{\mu}$F"),
                   ("11u", r"$C_{\mathrm{OUT}}$ = 11 $\mathrm{\mu}$F"),
                   ("with_esr", r"(10 $\mathrm{\mu}$F + 124 $\Omega$) $\parallel$ 100 nF")]
LOAD_ON_S = 0.210     # simulated load-on edge (s); release at 0.310 s


def load_transient(out_dir, show):
    """Load step 1.2 <-> 20.4 mA. Top: load current over the whole run (ms). Middle: VOUT
    over the whole run (ms). Bottom: VOUT zoomed on the load-on and the release edge (us),
    one colour per C_OUT - the response is over within ~0.1 ms, so at the full time scale
    every C_OUT is the same square wave."""
    ti, il = rd(os.path.join(SIM, "load_tran_il.csv"))
    fig = plt.figure(figsize=(7.5, 8.6), dpi=150)
    fig.patch.set_facecolor("white")
    outer = fig.add_gridspec(2, 1, height_ratios=[2.0, 1.5], left=0.13, right=0.97,
                             top=0.9, bottom=0.08, hspace=0.28)
    top = outer[0].subgridspec(2, 1, height_ratios=[0.8, 1.2], hspace=0.08)
    bot = outer[1].subgridspec(1, 2, wspace=0.08)
    ax1 = fig.add_subplot(top[0])
    ax_full = fig.add_subplot(top[1], sharex=ax1)
    ax_on = fig.add_subplot(bot[0])
    ax_off = fig.add_subplot(bot[1], sharey=ax_on)
    for ax in (ax1, ax_full, ax_on, ax_off):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
    ax1.plot((ti - LOAD_ON_S) * 1e3, il * 1e3, "-", color=SERIES, lw=1.3)
    zoom_us = (-5.0, 60.0)
    colors = ramp_for(len(LOAD_TRAN_CASES), SIM_RAMP)
    entries, names, files = [], [], []
    print("\n== load transient (sim, 1.2 <-> 20.4 mA, on at 210 ms, off at 310 ms)")
    for k, ((key, label), c) in enumerate(zip(LOAD_TRAN_CASES, colors)):
        p = os.path.join(SIM, f"load_tran_vout_{key}.csv")
        if not os.path.exists(p):
            continue
        t, v = rd(p)
        ax_full.plot((t - LOAD_ON_S) * 1e3, v, "-", color=c, lw=1.1, zorder=3 + k)
        for ax, t0 in ((ax_on, LOAD_ON_S), (ax_off, LOAD_ON_S + 0.1)):
            x = (t - t0) * 1e6
            m = (x >= -1000) & (x <= 1000)     # xlim crops; keep the sparse points past it
            ax.plot(x[m], v[m], "-", color=c, lw=1.3, zorder=3 + k)
        entries.append(Line2D([], [], color=c, lw=1.6))
        names.append(label)
        files.append(p)
        msg = []
        for t0, kind in ((LOAD_ON_S, "on"), (LOAD_ON_S + 0.1, "off")):
            pre = v[(t < t0) & (t > t0 - 0.01)].mean()
            m = (t >= t0) & (t < t0 + 0.09)
            seg, ts = v[m], t[m]
            fin = seg[-5:].mean()
            pk = seg.min() if kind == "on" else seg.max()
            bad = np.where(np.abs(seg - fin) > 0.001)[0]
            st = (ts[bad[-1]] - t0) * 1e6 if len(bad) else 0.0
            msg.append(f"{kind}: {(fin - pre) * 1e3:+.1f} mV step, peak {(pk - pre) * 1e3:+.1f} mV, "
                       f"within 1 mV after {st:.0f} us")
        print(f"   {key:9s} " + " | ".join(msg))
    for ax in (ax_on, ax_off):
        ax.set_xlim(*zoom_us)
        ax.xaxis.set_major_locator(MaxNLocator(nbins=4, steps=[1, 2, 5, 10]))
    ax_off.tick_params(labelleft=False)
    ax1.yaxis.set_major_locator(MaxNLocator(nbins=4))
    ax_on.yaxis.set_major_locator(MaxNLocator(nbins=6))
    ax_on.yaxis.set_major_formatter(tick_format(0.05))
    ax1.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax_full.yaxis.set_major_locator(MaxNLocator(nbins=4))
    ax_full.yaxis.set_major_formatter(tick_format(0.05))
    ax1.tick_params(labelbottom=False)
    axis_labels(ax1, "", r"$\mathbf{I_{LOAD}}$ (mA)")
    axis_labels(ax_full, "Time from load-on edge (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    axis_labels(ax_on, r"Time from load-on edge ($\mathrm{\mu}$s)", r"$\mathbf{V_{OUT}}$ (V)")
    axis_labels(ax_off, r"Time from release edge ($\mathrm{\mu}$s)", "")
    fig.align_ylabels((ax1, ax_full, ax_on))
    title_block(ax1, "LDO load transient (simulation)",
                r"$I_{\mathrm{LOAD}}$ 1.2 $\leftrightarrow$ 20.4 mA, 100 ms per level, "
                r"$V_{\mathrm{IN}}$ = 1.8 V")
    import plot_style
    # empty space inside the high-load stretch of the I_LOAD panel
    legend_box(ax1, entries, names, loc="center left", bbox_to_anchor=(0.09, 0.5),
               **({"fontsize": 4.2, "handlelength": 1.0, "borderpad": 0.25} if plot_style.IEEE else {}))
    source(fig, files[:1] + ["..."])
    save_figure(fig, "sim_load_transient", out_dir, show, tight=False)


def vout_vs_temp(out_dir, show):
    p = os.path.join(SIM, "temp_vout.csv")
    if not os.path.exists(p):
        return
    t, v = rd(p)
    tc = (v.max() - v.min()) / (v.mean() * (t.max() - t.min())) * 1e6
    fig, ax = new_figure()
    ax.plot(t, v * 1e3, "-", color=SERIES, lw=1.6)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(lambda y, _: f"{y:.0f}")
    axis_labels(ax, "Temperature (°C)", r"$\mathbf{V_{OUT}}$ (mV)")
    title_block(ax, "LDO output vs temperature (simulation)",
                f"{t.min():.0f} to {t.max():.0f} °C; box-method TC {tc:.0f} ppm/°C")
    legend_box(ax, [Line2D([], [], color=SERIES, lw=1.6)], [r"$V_{\mathrm{OUT}}$, simulated"],
               loc="lower left")
    source(fig, [p])
    save_figure(fig, "sim_vout_vs_temp", out_dir, show)
    print(f"\n== VOUT vs temperature (sim): {v.min():.4f} .. {v.max():.4f} V over "
          f"{t.min():.0f} .. {t.max():.0f} C (span {(v.max() - v.min()) * 1e3:.2f} mV), "
          f"box TC {tc:.1f} ppm/C")


def startup(out_dir, show):
    """Simulated power-up. Only VOUT was exported, so t = 0 is VOUT's own rising edge (its
    0 V crossing), like the lab capture. Before the LDO regulates, the ideal current-source
    load drags VOUT negative (~-0.77 V)."""
    p = os.path.join(SIM, "start_up.csv")
    if not os.path.exists(p):
        return
    t, v = rd(p)
    fin = float(np.median(v[-20:]))
    ups = np.where((v[1:] >= 0) & (v[:-1] < 0))[0] + 1
    k0 = int(ups[-1])          # last rising 0 V crossing = the real startup edge (an earlier
                               # transient bump near 7 ms also crosses 0 V briefly)
    x = (t - t[k0]) * 1e3
    bad = np.where(np.abs(v - fin) > 0.01 * fin)[0]
    t_set = x[bad[-1] + 1]
    t90 = x[int(np.argmax((v >= 0.9 * fin) & (x >= 0)))]
    fig, ax = new_figure()
    ax.plot(x, v, "-", color=SERIES, lw=1.6)
    ax.axhspan(fin * 0.99, fin * 1.01, color=SERIES, alpha=0.12, lw=0)
    ax.set_xlim(x[0], 15)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(tick_format(1.0))
    axis_labels(ax, r"Time from $\mathbf{V_{OUT}}$ rising edge (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO startup (simulation)",
                f"within 1 % of {fin:.4f} V after {t_set:.2f} ms; negative before startup: "
                "ideal current-source load")
    legend_box(ax, [Line2D([], [], color=SERIES, lw=1.6),
                    Line2D([], [], color=SERIES, alpha=0.3, lw=6)],
               [r"$V_{\mathrm{OUT}}$, simulated", r"$\pm$1 % of final"], loc="center right")
    source(fig, [p])
    save_figure(fig, "sim_startup", out_dir, show)
    print(f"\n== startup (sim): VOUT rising edge (0 V crossing) at t = {t[k0] * 1e3:.3f} ms; "
          f"t90 {t90:.3f} ms, within 1 % of {fin:.4f} V after {t_set:.3f} ms; "
          f"overshoot {(v.max() - fin) * 1e3:+.2f} mV")


def vbgr_vs_temp(out_dir, show):
    p = os.path.join(SIM, "temp_vbgr.csv")
    if not os.path.exists(p):
        return
    t, v = rd(p)
    box = lambda lo, hi: (lambda vv: (vv.max() - vv.min()) / (vv.mean() * (hi - lo)) * 1e6)(
        np.interp(np.linspace(lo, hi, 300), t, v))
    fig, ax = new_figure()
    ax.plot(t, v * 1e3, "-", color=SERIES, lw=1.6)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(lambda y, _: f"{y:.0f}")
    axis_labels(ax, "Temperature (°C)", r"$\mathbf{V_{BGR}}$ (mV)")
    title_block(ax, "Bandgap reference vs temperature (simulation)",
                f"{t.min():.0f} to {t.max():.0f} °C; box-method TC {box(t.min(), t.max()):.0f} ppm/°C")
    legend_box(ax, [Line2D([], [], color=SERIES, lw=1.6)], [r"$V_{\mathrm{BGR}}$, simulated"],
               loc="lower left")
    source(fig, [p])
    save_figure(fig, "sim_vbgr_vs_temp", out_dir, show)
    lo, hi = 4.4, 19.6
    sl = np.polyfit(np.linspace(lo, hi, 50), np.interp(np.linspace(lo, hi, 50), t, v), 1)[0]
    print(f"\n== V_BGR vs temperature (sim): {np.interp(25, t, v):.6f} V at 25 C; box TC "
          f"{box(t.min(), t.max()):.1f} ppm/C over {t.min():.0f}..{t.max():.0f} C, "
          f"{box(lo, hi):.1f} ppm/C over {lo}..{hi} C; slope there {sl * 1e6:+.1f} uV/C")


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
    load_transient(args.out, args.show)
    vout_vs_temp(args.out, args.show)
    startup(args.out, args.show)
    vbgr_vs_temp(args.out, args.show)


if __name__ == "__main__":
    main()
