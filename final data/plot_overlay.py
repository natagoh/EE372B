#!/usr/bin/env python3
"""
Lab results overlaid on the Cadence simulation, one figure per measurement:
simulation = red line, lab = blue markers + line (same colour coding as the slides).

    python plot_overlay.py           # -> plots/overlay_*.png/.pdf
    python plot_overlay.py --ieee    # -> plots/ieee/overlay_*.png/.pdf

  overlay_load_regulation   VOUT vs load current: sim (DC) + lab, all three C_OUT
  overlay_line_regulation   VOUT vs VIN, one panel per load (sim and lab loads match)
  overlay_psrr              PSRR vs frequency, one panel per load
  overlay_line_transient    change in VIN / VOUT from the pre-step level vs time from the
                            VIN rising edge, one column per load (lab C_OUT = 10 uF)
  overlay_*_combined        the same three on ONE set of axes each (single-column size):
                            sim = red ramp, lab = blue ramp, light -> dark with load; each
                            legend entry is a red/blue pair for one load

Lab inputs are the same files the lab plots use; sim inputs are ../cadence simulations/.
"""

import argparse
import glob
import os
import statistics as st

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.legend_handler import HandlerTuple
from matplotlib.lines import Line2D
from matplotlib.ticker import EngFormatter, MaxNLocator

import plot_style
from plot_simulations import SIM, by_load, rd
from plot_style import (GRID, HERE, PLOTS_DIR, RAMP, SERIES, SIM_RAMP, SIM_SERIES, TEXT_2,
                        add_style_args, apply_style, axis_labels, legend_box, new_figure, ramp_for,
                        save_figure, tick_format, title_block)

LAB_LOADREG = sorted(glob.glob(os.path.join(HERE, "loadreg_cout_*.csv")))
LAB_LINEREG = os.path.join(HERE, "dropout_sweep_multiload.csv")
LAB_PSRR = os.path.join(HERE, "psrr_20261127-171822.csv")
LAB_LINETRAN = os.path.join(HERE, "line_tran_multiload_20261129-173135.csv")   # 10 uF

SIM_KW = dict(color=SIM_SERIES, lw=1.5, zorder=3)
LAB_KW = dict(color=SERIES, lw=1.0, marker="o", ms=2.6, zorder=4)
SIM_H = Line2D([], [], color=SIM_SERIES, lw=1.6)
LAB_H = Line2D([], [], color=SERIES, lw=1.0, marker="o", ms=3)


def nearest(d, x):
    """Entry of {load_mA: ...} closest to load x."""
    k = min(d, key=lambda k: abs(k - x))
    return k, d[k]


def grid_axes(nrows, ncols, figsize, sharex=True, sharey=True):
    fig, axes = plt.subplots(nrows, ncols, figsize=figsize, dpi=150, sharex=sharex,
                             sharey=sharey, squeeze=False)
    fig.patch.set_facecolor("white")
    for ax in axes.flat:
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
    return fig, axes


def panel_label(ax, text):
    """Load label above the panel (left-aligned title: kept in the IEEE version too)."""
    ax.set_title(text, loc="left", fontsize=8.5 if not plot_style.IEEE else 6.5,
                 color="black", pad=3)


def source(fig, text):
    fig.text(0.01, 0.01, text, fontsize=7, color=TEXT_2)


# ------------------------------------------------------------------------------------
def load_regulation(out_dir, show):
    """One sim trace and one lab trace per C_OUT. The sim exports for the three C_OUT are
    identical (DC analysis), so the red traces lie on top of each other; different dash
    patterns keep all three visible."""
    from plot_load_regulation import load_points, series_label
    fig, ax = new_figure()
    files = sorted(LAB_LOADREG, key=lambda p: series_label(p)[0] or 0)     # 1n, 100n, 10u
    sim_keys = {1e-9: "1nf", 1e-7: "100nf", 1e-5: "10uf"}     # C_OUT (F) -> sim file
    reds, blues = ramp_for(3, SIM_RAMP), ramp_for(3)
    dashes = ["-", (0, (5, 2)), (0, (1.5, 1.5))]
    widths = [2.4, 1.6, 1.2]
    pairs, names = [], []
    for k, (path, rc, bc, ls, lw, m) in enumerate(zip(files, reds, blues, dashes, widths,
                                                       ("o", "s", "^"))):
        cap, label = series_label(path)
        cval = min(sim_keys, key=lambda c: abs(np.log10(c / cap)))     # nearest value
        cval = sim_keys[cval]
        x, y = rd(os.path.join(SIM, f"load_reg_vout_{cval}.csv"))
        ax.plot(x * 1e3, y, color=rc, lw=lw, ls=ls, zorder=3 + k)
        _, pts = load_points(path)
        ax.plot([p["i_ma"] for p in pts], [p["vout"] for p in pts], "-", color=bc, lw=0.9,
                marker=m, ms=3.2, zorder=6 + k)
        pairs.append((Line2D([], [], color=rc, lw=min(lw, 1.6), ls=ls),
                      Line2D([], [], color=bc, lw=0.9, marker=m, ms=3)))
        names.append(label.replace("C_OUT", r"$C_{\mathrm{OUT}}$"))
    ax.set_xlim(0, 41)
    ax.set_ylim(0.65, 1.45)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    ax.yaxis.set_major_formatter(tick_format(0.5))
    axis_labels(ax, r"Load current $\mathbf{I_{LOAD}}$ (mA)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO load regulation: simulation vs lab",
                r"$V_{\mathrm{IN}}$ = 1.8 V; red = simulation (identical for every "
                r"$C_{\mathrm{OUT}}$, DC), blue = lab")
    pair_legend(ax, pairs, names, loc="lower left", title="sim / lab",
                title_fontsize=8 if not plot_style.IEEE else 5.5)
    source(fig, "sim: load_reg_vout_{1nf,100nf,10uf}.csv; lab: " +
           ", ".join(os.path.basename(p) for p in files))
    save_figure(fig, "overlay_load_regulation", out_dir, show)

def line_regulation(out_dir, show):
    from plot_line_regulation import load_multi
    sim = {k: rd(p) for k, p in by_load("line_reg_*ma.csv").items()}
    lab = load_multi(LAB_LINEREG)
    fig, axes = grid_axes(2, 4, (11, 5.6))
    fig.subplots_adjust(left=0.07, right=0.985, top=0.84, bottom=0.12, wspace=0.2,
                        hspace=0.28)
    for ax, (i_ma, _, pts) in zip(axes.flat, lab):
        ks, (xs, ys) = nearest(sim, i_ma)
        ax.plot(xs, ys, "-", **SIM_KW)
        ax.plot([p["vin"] for p in pts], [p["v_out"] for p in pts], "-", **LAB_KW)
        panel_label(ax, f"{i_ma:.1f} mA (sim {ks:.1f})")
    spare = axes.flat[len(lab)]
    spare.axis("off")
    spare.legend([SIM_H, LAB_H], ["Simulation", "Lab"], loc="center", frameon=True,
                 fancybox=False, edgecolor="black",
                 fontsize=9 if not plot_style.IEEE else 7)
    ax0 = axes[0, 0]
    ax0.set_ylim(0.6, 1.3)
    ax0.set_xlim(1.0, 1.8)
    ax0.yaxis.set_major_formatter(tick_format(0.5))
    for ax in axes[-1]:
        ax.xaxis.set_major_locator(MaxNLocator(nbins=4))
        ax.tick_params(labelbottom=True)
    for ax in axes[:, 0]:
        axis_labels(ax, "", r"$\mathbf{V_{OUT}}$ (V)")
    for ax in axes[-1, :3]:
        axis_labels(ax, r"$\mathbf{V_{IN}}$ (V)", ax.get_ylabel())
    axis_labels(axes[0, 3], r"$\mathbf{V_{IN}}$ (V)", "")
    axes[0, 3].tick_params(labelbottom=True)
    if not plot_style.IEEE:   # IEEE: title goes in the caption
        fig.suptitle("LDO line regulation: simulation vs lab", fontsize=13,
                     fontproperties=plot_style.helvetica_bold() if not plot_style.IEEE else None)
    fig.text(0.5, 0.905, r"$V_{\mathrm{OUT}}$ vs $V_{\mathrm{IN}}$, one panel per load; "
             r"sim load is an ideal current source, $V_{\mathrm{OUT}}$ < 0.6 V not shown",
             ha="center", fontsize=8.5, color=TEXT_2)
    source(fig, "sim: line_reg_*ma.csv; lab: " + os.path.basename(LAB_LINEREG))
    save_figure(fig, "overlay_line_regulation", out_dir, show, tight=False)


def psrr(out_dir, show):
    from plot_psrr import classify, load_csv
    sim = {k: rd(p) for k, p in by_load("psrr_*ma.csv").items()}
    groups, _ = load_csv(LAB_PSRR)
    classify(groups, True)
    fig, axes = grid_axes(2, 3, (10.5, 6.2))
    fig.subplots_adjust(left=0.07, right=0.985, top=0.84, bottom=0.11, wspace=0.18,
                        hspace=0.3)
    for ax, (i_ma, pts) in zip(axes.flat, groups.items()):
        ks, (f, db) = nearest(sim, i_ma)
        ax.plot(f, db, "-", **SIM_KW)
        ok = [p for p in pts if p["kind"] != "failed"]
        ax.plot([p["f"] for p in ok], [p["psrr"] for p in ok], "-", color=SERIES, lw=1.0,
                zorder=4)
        m = [p for p in ok if p["kind"] == "measured"]
        ax.plot([p["f"] for p in m], [p["psrr"] for p in m], "o", ms=2.4, color=SERIES,
                zorder=5)
        lb = [p for p in ok if p["kind"] != "measured"]
        ax.plot([p["f"] for p in lb], [p["psrr"] for p in lb], "v", ms=3.5, mfc="none",
                mec=SERIES, mew=0.9, zorder=5)
        panel_label(ax, f"{i_ma:.1f} mA (sim {ks:.1f})")
        ax.set_xscale("log")
        ax.grid(True, which="minor", axis="x", color=GRID, lw=0.4)
    spare = axes.flat[len(groups)]
    spare.axis("off")
    spare.legend([SIM_H, LAB_H, Line2D([], [], ls="none", marker="v", ms=4, mfc="none",
                                       mec=SERIES)],
                 ["Simulation", "Lab", "Lab lower bound\n(VOUT near noise floor)"],
                 loc="center", frameon=True, fancybox=False, edgecolor="black",
                 fontsize=9 if not plot_style.IEEE else 7)
    axes[0, 0].xaxis.set_major_formatter(EngFormatter(unit="Hz", sep=""))
    axes[0, 0].set_xlim(9e3, 1.1e6)
    axes[0, 0].set_ylim(0, 75)
    for ax in axes.flat[:len(groups)]:
        ax.tick_params(labelbottom=True)
    for ax in axes[:, 0]:
        axis_labels(ax, "", "PSRR (dB)")
    for ax in list(axes[-1, :2]) + [axes[0, 2]]:
        axis_labels(ax, "Frequency", ax.get_ylabel())
    if not plot_style.IEEE:   # IEEE: title goes in the caption
        fig.suptitle("LDO PSRR: simulation vs lab", fontsize=13,
                     fontproperties=plot_style.helvetica_bold() if not plot_style.IEEE else None)
    fig.text(0.5, 0.905, "one panel per load; lab ripple measured at the VIN pin",
             ha="center", fontsize=8.5, color=TEXT_2)
    source(fig, "sim: psrr_*ma.csv; lab: " + os.path.basename(LAB_PSRR))
    save_figure(fig, "overlay_psrr", out_dir, show, tight=False)


def line_transient(out_dir, show):
    from plot_line_transient import read_multiload
    sim = {}
    for k, pin in by_load("line_tran_*ma_vin.csv").items():
        ti, vi = rd(pin)
        to, vo = rd(pin.replace("_vin.csv", "_vout.csv"))
        sim[k] = ((ti - ti[0]) * 1e3, vi - vi[0], (to - ti[0]) * 1e3, vo - vo[0])
    caps = [c for c in read_multiload(LAB_LINETRAN).values() if not c["note"]]
    caps = [nearest({c["i_ma"]: c for c in caps}, k)[1] for k in sim]   # lab load per sim load
    fig, axes = grid_axes(2, len(sim), (10.5, 6.0), sharey="row")
    fig.subplots_adjust(left=0.08, right=0.985, top=0.84, bottom=0.11, wspace=0.12,
                        hspace=0.16)
    t_lo, t_hi = -2.0, 20.0
    for j, ((ks, (tsi, dvi, tso, dvo)), c) in enumerate(zip(sim.items(), caps)):
        t = np.array(c["t"])
        vin, vout = np.array(c["vin"]), np.array(c["vout"])
        pre = t < -1
        m = (t >= t_lo) & (t <= t_hi)
        axv, axo = axes[0, j], axes[1, j]
        axv.plot(t[m], (vin[m] - vin[pre].mean()) * 1e3, "-", color=SERIES, lw=1.0, zorder=4)
        axo.plot(t[m], (vout[m] - vout[pre].mean()) * 1e3, "-", color=SERIES, lw=1.0, zorder=4)
        axv.plot(tsi, dvi * 1e3, "-", **SIM_KW)
        axo.plot(tso, dvo * 1e3, "-", color=SIM_SERIES, lw=1.5, zorder=5)
        panel_label(axv, f"{c['i_ma']:.1f} mA (sim {ks:.1f})")
    axes[0, 0].set_xlim(t_lo, t_hi)
    for ax in axes[1]:
        ax.xaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
        axis_labels(ax, "Time from VIN rising edge (ms)", "")
    axis_labels(axes[0, 0], "", r"$\Delta \mathbf{V_{IN}}$ (mV)")
    axis_labels(axes[1, 0], "Time from VIN rising edge (ms)", r"$\Delta \mathbf{V_{OUT}}$ (mV)")
    fig.align_ylabels(axes[:, 0])
    legend_box(axes[1, -1], [SIM_H, Line2D([], [], color=SERIES, lw=1.0)],
               ["Simulation", r"Lab ($C_{\mathrm{OUT}}$ = 10 $\mathrm{\mu}$F)"],
               loc="lower right")
    if not plot_style.IEEE:   # IEEE: title goes in the caption
        fig.suptitle("LDO line transient: simulation vs lab", fontsize=13,
                     fontproperties=plot_style.helvetica_bold() if not plot_style.IEEE else None)
    fig.text(0.5, 0.905, "change from the pre-step level; sim VIN steps are ideal, lab edges take "
             "~0.7 ms; lab VIN at 4.8/9.6 mA starts below the CH1 range, so its step reads low", ha="center", fontsize=8.5, color=TEXT_2)
    source(fig, "sim: line_tran_*ma_vin/vout.csv; lab: " + os.path.basename(LAB_LINETRAN))
    save_figure(fig, "overlay_line_transient", out_dir, show, tight=False)


# ------------------------------------------------------------------ single-axis versions
def pair_legend(ax, pairs, labels, loc, **kw):
    """Legend whose entries are (sim, lab) handle pairs drawn side by side."""
    import plot_style as ps
    opts = dict(handler_map={tuple: HandlerTuple(ndivide=None, pad=0.3)},
                handlelength=2.6 if not ps.IEEE else 2.0)
    opts.update(kw)
    leg = ax.legend(pairs, labels, loc=loc, frameon=True, fancybox=False, framealpha=1.0,
                    fontsize=8 if not ps.IEEE else 5.5, borderpad=0.4, labelspacing=0.3, **opts)
    leg.get_frame().set_edgecolor("black")
    leg.get_frame().set_linewidth(0.6 if not ps.IEEE else 0.4)
    return leg


def sim_lab_handles(sc, lc, marker=True):
    return (Line2D([], [], color=sc, lw=1.5),
            Line2D([], [], color=lc, lw=1.0, marker="o" if marker else None, ms=2.5))


def line_regulation_combined(out_dir, show):
    from plot_line_regulation import load_multi
    sim = {k: rd(p) for k, p in by_load("line_reg_*ma.csv").items()}
    lab = load_multi(LAB_LINEREG)
    sc, lc = ramp_for(len(lab), SIM_RAMP), ramp_for(len(lab))
    fig, ax = new_figure()
    pairs, names = [], []
    for k, ((i_ma, _, pts), s_c, l_c) in enumerate(zip(lab, sc, lc)):
        ks, (xs, ys) = nearest(sim, i_ma)
        ax.plot(xs, ys, "-", color=s_c, lw=1.4, zorder=3)
        ax.plot([p["vin"] for p in pts], [p["v_out"] for p in pts], "-", color=l_c, lw=0.9,
                marker="o", ms=1.8, zorder=4)
        pairs.append(sim_lab_handles(s_c, l_c))
        names.append(f"{i_ma:.1f} mA")
    ax.set_xlim(1.0, 1.8)
    ax.set_ylim(0.6, 1.3)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8))
    ax.yaxis.set_major_formatter(tick_format(0.5))
    axis_labels(ax, r"Input voltage $\mathbf{V_{IN}}$ (V)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO line regulation: simulation vs lab",
                "red = simulation, blue = lab, darker = heavier load; "
                r"$V_{\mathrm{OUT}}$ < 0.6 V not shown")
    pair_legend(ax, pairs, names, loc="lower right", title="sim / lab",
                title_fontsize=8 if not plot_style.IEEE else 5.5)
    source(fig, "sim: line_reg_*ma.csv; lab: " + os.path.basename(LAB_LINEREG))
    save_figure(fig, "overlay_line_regulation_combined", out_dir, show)


def psrr_combined(out_dir, show):
    from plot_psrr import classify, load_csv
    sim = {k: rd(p) for k, p in by_load("psrr_*ma.csv").items()}
    groups, _ = load_csv(LAB_PSRR)
    classify(groups, True)
    n = len(groups)
    sc, lc = ramp_for(n, SIM_RAMP), ramp_for(n)
    fig, ax = new_figure()
    pairs, names = [], []
    for (i_ma, pts), s_c, l_c in zip(groups.items(), sc, lc):
        ks, (f, db) = nearest(sim, i_ma)
        ax.plot(f, db, "-", color=s_c, lw=1.4, zorder=3)
        ok = [p for p in pts if p["kind"] != "failed"]
        ax.plot([p["f"] for p in ok], [p["psrr"] for p in ok], "-", color=l_c, lw=0.8, zorder=4)
        lb = [p for p in ok if p["kind"] != "measured"]
        ax.plot([p["f"] for p in lb], [p["psrr"] for p in lb], "v", ms=2.8, mfc="none",
                mec=l_c, mew=0.7, zorder=5)
        pairs.append(sim_lab_handles(s_c, l_c, marker=False))
        names.append(f"{i_ma:.1f} mA")
    pairs.append((Line2D([], [], ls="none", marker="v", ms=3.5, mfc="none", mec=SERIES),))
    names.append("lab lower bound")
    ax.set_xscale("log")
    ax.set_xlim(9e3, 1.1e6)
    ax.set_ylim(0, 70)
    ax.xaxis.set_major_formatter(EngFormatter(unit="Hz", sep=""))
    ax.grid(True, which="minor", axis="x", color=GRID, lw=0.4)
    axis_labels(ax, "Frequency", "PSRR (dB)")
    title_block(ax, "LDO PSRR: simulation vs lab",
                "red = simulation, blue = lab, darker = heavier load")
    pair_legend(ax, pairs, names, loc="lower left", ncol=2, title="sim / lab",
                title_fontsize=8 if not plot_style.IEEE else 5.5,
                **({"columnspacing": 0.8} if plot_style.IEEE else {}))
    source(fig, "sim: psrr_*ma.csv; lab: " + os.path.basename(LAB_PSRR))
    save_figure(fig, "overlay_psrr_combined", out_dir, show)


def line_transient_combined(out_dir, show):
    from plot_line_transient import read_multiload
    sim = {}
    for k, pin in by_load("line_tran_*ma_vin.csv").items():
        ti, vi = rd(pin)
        to, vo = rd(pin.replace("_vin.csv", "_vout.csv"))
        sim[k] = ((ti - ti[0]) * 1e3, vi - vi[0], (to - ti[0]) * 1e3, vo - vo[0])
    caps = [c for c in read_multiload(LAB_LINETRAN).values() if not c["note"]]
    caps = [nearest({c["i_ma"]: c for c in caps}, k)[1] for k in sim]
    n = len(sim)
    sc, lc = ramp_for(n, SIM_RAMP), ramp_for(n)
    fig, (axv, axo) = plt.subplots(2, 1, sharex=True, figsize=(7.5, 6.4), dpi=150,
                                   gridspec_kw={"height_ratios": [1, 1.6]})
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.97, top=0.87, bottom=0.12, hspace=0.1)
    for ax in (axv, axo):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
    t_lo, t_hi = -2.0, 20.0
    pairs, names = [], []
    for (ks, (tsi, dvi, tso, dvo)), c, s_c, l_c in zip(sim.items(), caps, sc, lc):
        t = np.array(c["t"])
        vin, vout = np.array(c["vin"]), np.array(c["vout"])
        pre = t < -1
        m = (t >= t_lo) & (t <= t_hi)
        axv.plot(t[m], (vin[m] - vin[pre].mean()) * 1e3, "-", color=l_c, lw=0.9, zorder=4)
        axo.plot(t[m], (vout[m] - vout[pre].mean()) * 1e3, "-", color=l_c, lw=0.9, zorder=4)
        axv.plot(tsi, dvi * 1e3, "-", color=s_c, lw=1.4, zorder=3)
        axo.plot(tso, dvo * 1e3, "-", color=s_c, lw=1.4, zorder=5)
        pairs.append(sim_lab_handles(s_c, l_c, marker=False))
        names.append(f"{c['i_ma']:.1f} mA")
    axo.set_xlim(t_lo, t_hi)
    axo.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    axv.yaxis.set_major_locator(MaxNLocator(nbins=4))
    axo.yaxis.set_major_locator(MaxNLocator(nbins=6))
    axis_labels(axv, "", r"$\Delta \mathbf{V_{IN}}$ (mV)")
    axis_labels(axo, "Time from VIN rising edge (ms)", r"$\Delta \mathbf{V_{OUT}}$ (mV)")
    fig.align_ylabels((axv, axo))
    title_block(axv, "LDO line transient: simulation vs lab",
                "change from the pre-step level; red = simulation, blue = lab "
                r"($C_{\mathrm{OUT}}$ = 10 $\mathrm{\mu}$F)")
    pair_legend(axo, pairs, names, loc="upper right", title="sim / lab",
                title_fontsize=8 if not plot_style.IEEE else 5.5)
    source(fig, "sim: line_tran_*ma_vin/vout.csv; lab: " + os.path.basename(LAB_LINETRAN))
    save_figure(fig, "overlay_line_transient_combined", out_dir, show, tight=False)


def bgr_temp(out_dir, show):
    """Simulated V_BGR vs temperature (red line) with the bench readings (blue points),
    over the bench's temperature window."""
    import csv
    sp = os.path.join(SIM, "temp_vbgr.csv")
    lp = os.path.join(HERE, "bgr_vs_temp.csv")
    if not (os.path.exists(sp) and os.path.exists(lp)):
        return
    ts, vs = rd(sp)
    with open(lp, newline="") as fh:
        rows = [r for r in csv.DictReader(l for l in fh if not l.startswith("#"))]
    tl = np.array([float(r["temp_c"]) for r in rows])
    vl = np.array([float(r["vbgr_v"]) for r in rows])
    o = np.argsort(tl)
    fig, ax = new_figure()
    m = (ts >= -1) & (ts <= 26)
    ax.plot(ts[m], vs[m] * 1e3, "-", **SIM_KW)
    ax.plot(tl[o], vl[o] * 1e3, **LAB_KW)
    ax.set_xlim(0, 25)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(lambda y, _: f"{y:.1f}")
    axis_labels(ax, "Temperature (°C)", r"$\mathbf{V_{BGR}}$ (mV)")
    title_block(ax, "Bandgap reference vs temperature: simulation vs lab",
                "lab = package surface temperature; sim = junction temperature")
    legend_box(ax, [SIM_H, LAB_H], ["Simulation", "Lab"], loc="center right")
    source(fig, "sim: temp_vbgr.csv; lab: bgr_vs_temp.csv")
    save_figure(fig, "overlay_bgr_temp", out_dir, show)


def startup_overlay(out_dir, show):
    """Simulated and measured startup on one axis, aligned where VOUT first rises through
    ALIGN_V (inside the scope's visible range, crossed once by both). The lab capture is
    clipped at the scope range ends (dashed lines); the simulated output is negative before
    startup because of the ideal current-source load."""
    import csv
    ALIGN_V = 1.1
    sp = os.path.join(SIM, "start_up.csv")
    lab = sorted(glob.glob(os.path.join(HERE, "startup_scope_*.csv")), key=os.path.getmtime)
    if not (os.path.exists(sp) and lab):
        return
    ts, vs = rd(sp)
    with open(lab[-1], newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and not r[0].startswith("#")][1:]
    tl = np.array([float(r[0]) for r in rows])
    vl = np.array([float(r[1]) for r in rows])

    def rise(t, v, start=0):
        k = next(i for i in range(max(1, start), len(v)) if v[i - 1] < ALIGN_V <= v[i])
        return t[k - 1] + (ALIGN_V - v[k - 1]) / (v[k] - v[k - 1]) * (t[k] - t[k - 1])

    ups = np.where((vs[1:] >= 0) & (vs[:-1] < 0))[0] + 1          # real startup edge, not
    xs = (ts - rise(ts, vs, int(ups[-1]))) * 1e3                      # the early bump
    xl = (tl - rise(tl, vl)) * 1e3
    lo, hi = vl.min(), vl.max()
    fig, ax = new_figure()
    for lvl in (lo, hi):
        ax.axhline(lvl, color=TEXT_2, lw=0.8, ls="--", zorder=2)
    ax.plot(xs, vs, "-", color=SIM_SERIES, lw=1.5, zorder=4)
    ax.plot(xl, vl, "-", color=SERIES, lw=1.1, zorder=3)
    ax.set_xlim(-15, 45)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=7, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(tick_format(1.0))
    axis_labels(ax, rf"Time from $\mathbf{{V_{{OUT}}}}$ rising through {ALIGN_V} V (ms)",
                r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO startup: simulation vs lab",
                f"aligned at the {ALIGN_V} V crossing; lab clipped at the dashed lines")
    legend_box(ax, [SIM_H, Line2D([], [], color=SERIES, lw=1.1),
                    Line2D([], [], color=TEXT_2, lw=0.8, ls="--")],
               ["Simulation", "Lab", "scope range limit"], loc="lower right")
    source(fig, "sim: start_up.csv; lab: " + os.path.basename(lab[-1]))
    save_figure(fig, "overlay_startup", out_dir, show)


def main():
    ap = argparse.ArgumentParser(description="Overlay lab results on the simulation.")
    ap.add_argument("--out", default=PLOTS_DIR)
    ap.add_argument("--show", action="store_true")
    add_style_args(ap)
    args = ap.parse_args()
    apply_style(args.show, ieee=args.ieee)
    load_regulation(args.out, args.show)
    line_regulation(args.out, args.show)
    psrr(args.out, args.show)
    line_transient(args.out, args.show)
    line_regulation_combined(args.out, args.show)
    psrr_combined(args.out, args.show)
    line_transient_combined(args.out, args.show)
    bgr_temp(args.out, args.show)
    startup_overlay(args.out, args.show)


if __name__ == "__main__":
    main()
