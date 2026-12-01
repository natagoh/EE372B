#!/usr/bin/env python3
"""
Plot the LDO line transient: a VIN step and the VOUT response, stacked on a shared
time axis.

    python plot_line_transient.py
    python plot_line_transient.py --vin line_tran_vin.csv --vout line_tran_vout.csv
    python plot_line_transient.py --no-align      # plot each capture on its own time base
    python plot_line_transient.py --show

Writes plots/line_transient.png and .pdf and prints the step / overshoot numbers.

Alignment
---------
line_tran_vin.csv and line_tran_vout.csv are SEPARATE scope captures (taken ~49 s
apart, 100 us/sample), so their time bases are unrelated. They are aligned by
shifting the VOUT capture so the 50 % point of its overshoot's leading edge sits
on the VIN 50 % rising crossing (t = 0); the plot is cropped to the time range
both captures cover. This is justified because the VIN pulse width (rise -> fall, 20.00 ms)
matches the VOUT spike -> dip spacing (20.10 ms) to one sample; the script
checks that and warns if they disagree by more than --align-tol. The LDO's own
response delay is below the 100 us sample spacing, so it is lost in the shift.

Numbers (terminal)
------------------
  VIN step        : high minus low level, 10-90 % rise and 90-10 % fall time
  VOUT overshoot  : peak above the pre-step VOUT baseline (rising edge)
  VOUT undershoot : dip below the during-pulse VOUT level (falling edge)
  DC shift        : VOUT during the pulse minus before it, and that / VIN step (mV/V)
Peaks are limited by the 100 us sampling: anything faster than that is not resolved.
"""

import argparse
import csv
import os
import glob
import statistics as st
from collections import OrderedDict

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from plot_style import (add_style_args, GRID, HERE, PLOTS_DIR, SERIES, TEXT_2, apply_style, axis_labels,
                        helvetica_bold, legend_box, ramp_for, save_figure, tick_format,
                        title_block)

CLIP_GREY = "#9c9c9c"
DEFAULT_MULTI = ["line_tran_multiload_20261129-173135.csv",   # 10 uF, ESR 0 ohm
                 "line_tran_multiload_snubber124.csv"]        # 100 nF || (10 uF + 124 ohm)


def read_capture(path):
    with open(path, newline="") as fh:
        rows = list(csv.reader(fh))[1:]
    t = [float(a) for a, _ in rows]
    v = [float(b) for _, b in rows]
    return t, v


def crossing(t, v, level, rising, after=None):
    """First time v crosses level (linearly interpolated), optionally after a time."""
    for i in range(1, len(v)):
        if after is not None and t[i] <= after:
            continue
        a, b = v[i - 1], v[i]
        if (rising and a < level <= b) or (not rising and a >= level > b):
            return t[i - 1] + (level - a) / (b - a) * (t[i] - t[i - 1])
    return None


def analyse(tv, vi, to, vo):
    lo = st.median(vi[-len(vi) // 3:])                  # level after the pulse
    hi = st.median([x for x in vi if x > (lo + max(vi)) / 2])
    mid = (lo + hi) / 2
    rise = crossing(tv, vi, mid, True)
    fall = crossing(tv, vi, mid, False, after=rise)
    pct = lambda f: lo + f * (hi - lo)
    t_rise = crossing(tv, vi, pct(0.9), True) - crossing(tv, vi, pct(0.1), True)
    t_fall = (crossing(tv, vi, pct(0.1), False, after=rise)
              - crossing(tv, vi, pct(0.9), False, after=rise))
    i_max = max(range(len(vo)), key=lambda i: vo[i])
    i_min = min(range(len(vo)), key=lambda i: vo[i])
    t_pk, t_dip = to[i_max], to[i_min]
    seg = lambda a, b: [v for t, v in zip(to, vo) if a <= t < b]
    before = st.mean(seg(to[0], t_pk - 2e-3))
    during = st.mean(seg(t_pk + 4e-3, t_dip - 2e-3))
    after = st.mean(seg(t_dip + 4e-3, to[-1] + 1))
    # VOUT leading edge of the overshoot: half-way from baseline to peak
    base = st.median(vo[: max(1, i_max - 20)])
    t_edge = None
    for i in range(i_max, 0, -1):
        if vo[i - 1] < base + 0.5 * (vo[i_max] - base) <= vo[i]:
            lvl = base + 0.5 * (vo[i_max] - base)
            t_edge = to[i - 1] + (lvl - vo[i - 1]) / (vo[i] - vo[i - 1]) * (to[i] - to[i - 1])
            break
    return {"lo": lo, "hi": hi, "rise": rise, "fall": fall, "t_rise": t_rise, "t_edge": t_edge,
            "t_fall": t_fall, "t_pk": t_pk, "t_dip": t_dip, "v_pk": vo[i_max],
            "v_dip": vo[i_min], "before": before, "during": during, "after": after}


def read_multiload(path):
    """pico/capture_line_transient.py CSV -> OrderedDict code -> capture dict."""
    with open(path, newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and not r[0].startswith("#")]
    hdr, data = rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]
    caps = OrderedDict()
    for r in data:
        c = caps.setdefault(r["load_code"], {"code": int(r["load_code"]),
                                             "i_ma": float(r["i_load_mA"]),
                                             "vout_dc": float(r["vout_dc_v"]),
                                             "note": r.get("note", ""),
                                             "cout": r.get("cout_config", ""), "t": [], "vin": [],
                                             "vout": []})
        c["t"].append(float(r["time_s"]) * 1e3)          # ms; t = 0 is the scope trigger
        c["vin"].append(float(r["vin_v"]))
        c["vout"].append(float(r["vout_v"]))
    return caps


def range_limit(values_by_capture, low=True, min_frac=0.02):
    """A value that many samples sit exactly on at the bottom (or top) across captures
    = the channel's ADC range limit; None if there isn't one."""
    allv = [v for vs in values_by_capture for v in vs]
    lvl = min(allv) if low else max(allv)
    n = sum(1 for v in allv if v == lvl)
    return lvl if n >= min_frac * len(allv) else None


def plot_multiload(path, out_dir, show, include_all=False, cout_text=None, name=None):
    caps = read_multiload(path)
    used = [c for c in caps.values() if include_all or not c["note"]]
    skipped = [c for c in caps.values() if c not in used]
    if not used:
        print(f"{os.path.basename(path)}: no triggered captures to plot (use --all)")
        return
    vin_lim = range_limit([c["vin"] for c in caps.values()], low=True)
    vout_lim = range_limit([c["vout"] for c in caps.values()], low=True)

    fig, (ax1, ax2) = plt.subplots(2, 1, sharex=True, figsize=(7.5, 6.4), dpi=150,
                                   gridspec_kw={"height_ratios": [1, 1.6]})
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.97, top=0.885, bottom=0.12, hspace=0.1)
    colors = ramp_for(len(used))
    entries, names = [], []
    print(f"\n== {os.path.basename(path)}")
    print(f"{'I (mA)':>8} {'VIN hi':>8} {'VIN lo':>14} {'VOUT base':>10} {'overshoot':>10} "
          f"{'undershoot':>11}")
    for k, (c, col) in enumerate(zip(used, colors)):
        for ax in (ax1, ax2):
            ax.grid(True, which="major", color=GRID, lw=0.8)
            ax.set_axisbelow(True)
        z = 10 + len(used) - k            # light (low current) traces on top
        ax1.plot(c["t"], c["vin"], "-", color=col, lw=1.2, zorder=z)
        ax2.plot(c["t"], c["vout"], "-", color=col, lw=1.2, zorder=z)
        entries.append(Line2D([], [], color=col, lw=1.6))
        names.append(f"{c['i_ma']:.2f} mA load")
        hi = st.median(sorted(c["vin"])[-len(c["vin"]) // 5:])
        lo = min(c["vin"])
        lo_txt = (f"≤ {lo:.3f} (clip)" if vin_lim is not None and lo == vin_lim
                  else f"{lo:.3f}")
        base = st.mean([v for t, v in zip(c["t"], c["vout"]) if t < -1])
        print(f"{c['i_ma']:8.2f} {hi:8.3f} {lo_txt:>14} {base:10.4f} "
              f"{(max(c['vout']) - base) * 1e3:+9.0f} mV {(min(c['vout']) - base) * 1e3:+9.0f} mV")
    for c in skipped:
        print(f"   skipped {c['i_ma']:.2f} mA (code {c['code']}): {c['note'][:70]}")

    for ax, lim, label in ((ax1, vin_lim, "CH1 range limit"), (ax2, vout_lim, "CH2 range limit")):
        if lim is None:
            continue
        vis = [v for c in used for v in (c["vin"] if ax is ax1 else c["vout"])]
        if lim < min(vis) - 1e-9:
            continue                          # limit not reached by the plotted traces
        ax.axhline(lim, color=CLIP_GREY, lw=0.9, ls="--", zorder=2)
        import plot_style
        if plot_style.IEEE:                   # no room at column width; say it in the caption
            continue
        # left end, before the step: the only stretch where no trace sits just above it
        ax.annotate(f"{label} ({lim:.3f} V): lower level cut off", (used[0]["t"][0], lim),
                    xytext=(4, 2), textcoords="offset points", ha="left", va="bottom",
                    fontsize=7.5, color=TEXT_2)

    for ax, key in ((ax1, "vin"), (ax2, "vout")):
        v = [x for c in used for x in c[key]]
        span = max(v) - min(v)
        ax.set_ylim(min(v) - 0.08 * span, max(v) + 0.14 * span)
        ax.yaxis.set_major_formatter(tick_format(span))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
    t_all = [t for c in used for t in c["t"]]
    ax2.set_xlim(min(t_all), max(t_all))
    ax2.xaxis.set_major_locator(MaxNLocator(nbins=10))
    axis_labels(ax1, "", r"$\mathbf{V_{IN}}$ (V)")
    axis_labels(ax2, "Time from VIN rising edge (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    fig.align_ylabels((ax1, ax2))
    dt_us = (used[0]["t"][1] - used[0]["t"][0]) * 1e3
    sub = (cout_text + ", " if cout_text else "") + \
        f"CH1 VIN, CH2 VOUT, {dt_us:.0f} " + r"$\mathrm{\mu}$s/sample"
    title_block(ax1, "LDO line transient vs load current", sub)
    legend_box(ax2, entries, names, loc="lower left")   # quiet stretch before the step
    fig.text(0.01, 0.01, f"source: {os.path.basename(path)}", fontsize=7, color=TEXT_2)
    save_figure(fig, name or "line_transient_multiload", out_dir, show, tight=False)


def cout_tex(text):
    """'100nF (0 ohm ESR) || (10uF + 124 ohm ESR)' -> mathtext-friendly label."""
    t = text.replace("uF", r" $\mathrm{\mu}$F").replace("nF", " nF")
    return t.replace(" ohm", " Ω").replace("||", "‖")


def plot_compare(paths, labels, out_dir, show, name="line_transient_esr_compare"):
    """VOUT at each load present in every file, one panel per load, configs overlaid."""
    caps = [read_multiload(p) for p in paths]
    codes = [c for c in caps[0] if all(c in k and not k[c]["note"] for k in caps)]
    if not codes:
        print("no load common to all files - nothing to compare")
        return
    # categorical slots 1-2 (blue, orange): two configurations, not an ordered series
    colors = ["#257de0", "#f47230", "#00b894"][:len(paths)]
    fig, axes = plt.subplots(1, len(codes), sharey=True, figsize=(3.6 * len(codes) + 0.8, 4.6),
                             dpi=150, squeeze=False)
    axes = axes[0]
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.07, right=0.99, top=0.8, bottom=0.15, wspace=0.08)
    for ax, code in zip(axes, codes):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        for k, (cap, col) in enumerate(zip(caps, colors)):
            c = cap[code]
            ax.plot(c["t"], c["vout"], "-", color=col, lw=1.1, zorder=10 - k)
        ax.set_title(f"{caps[0][code]['i_ma']:.2f} mA load", loc="left", fontsize=10.5,
                     color="black", pad=4)
        ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
        axis_labels(ax, "Time from VIN rising edge (ms)", "")
    axis_labels(axes[0], "Time from VIN rising edge (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    allv = [v for cap in caps for c in codes for v in cap[c]["vout"]]
    span = max(allv) - min(allv)
    axes[0].set_ylim(min(allv) - 0.06 * span, max(allv) + 0.1 * span)
    axes[0].yaxis.set_major_formatter(tick_format(span))
    entries = [Line2D([], [], color=c, lw=1.6) for c in colors]
    legend_box(axes[0], entries, labels, loc="lower left")
    fig.text(0.5, 0.965, "Line transient: effect of the output RC snubber", ha="center",
             va="top", fontproperties=helvetica_bold(), fontsize=13, color="#191919")
    fig.text(0.5, 0.905, "same VIN step and loads, CH2 = VOUT, 100 " + r"$\mathrm{\mu}$s/sample",
             ha="center", va="top", fontsize=8.5, color=TEXT_2)
    fig.text(0.01, 0.01, "source: " + ", ".join(os.path.basename(p) for p in paths),
             fontsize=7, color=TEXT_2)
    save_figure(fig, name, out_dir, show, tight=False)


def main():
    ap = argparse.ArgumentParser(description="Plot the LDO line transient (VIN step, VOUT).")
    ap.add_argument("--vin", default=os.path.join(HERE, "line_tran_vin.csv"))
    ap.add_argument("--vout", default=os.path.join(HERE, "line_tran_vout.csv"))
    ap.add_argument("--no-align", action="store_true",
                    help="don't shift VOUT onto the VIN edge (each capture on its own time base)")
    ap.add_argument("--align-tol", type=float, default=0.5,
                    help="warn if VIN pulse width and VOUT spike-dip spacing differ by more (ms)")
    ap.add_argument("--out", default=PLOTS_DIR, help="output folder")
    ap.add_argument("--show", action="store_true", help="open a plot window too")
    ap.add_argument("--multi", help="multi-load capture CSV (default: newest "
                                    "line_tran_multiload_*.csv here, if any)")
    ap.add_argument("--cout", default="$C_{\\mathrm{OUT}}$ = 10 $\\mathrm{\\mu}$F (ESR 0 Ω)",
                    help="C_OUT text for the multi-load subtitle")
    ap.add_argument("--all", action="store_true",
                    help="multi-load: also plot captures that did not trigger")
    ap.add_argument("--compare", nargs="+",
                    help="multi-load CSVs to compare (default: the 0 ohm and snubber runs)")
    add_style_args(ap)
    args = ap.parse_args()

    tv, vi = read_capture(args.vin)
    to, vo = read_capture(args.vout)
    m = analyse(tv, vi, to, vo)

    width = (m["fall"] - m["rise"]) * 1e3
    spacing = (m["t_dip"] - m["t_pk"]) * 1e3
    if abs(width - spacing) > args.align_tol:
        print(f"WARNING: VIN pulse width {width:.2f} ms vs VOUT spike-dip spacing "
              f"{spacing:.2f} ms - the captures may not show the same event.")

    # time axis: ms, t = 0 at the VIN rising edge
    t0_vin = m["rise"]
    # align VOUT's leading-edge 50 % point with VIN's 50 % rising crossing
    t0_out = (m["t_edge"] if m["t_edge"] is not None else m["t_pk"]) if not args.no_align \
        else m["rise"]
    xi = [(t - t0_vin) * 1e3 for t in tv]
    xo = [(t - t0_out) * 1e3 for t in to]

    apply_style(args.show, ieee=args.ieee)
    fig, (ax1, ax2) = plt.subplots(2, 1, sharex=True, figsize=(7, 6.4), dpi=150,
                                   gridspec_kw={"height_ratios": [1, 1.6]})
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.97, top=0.885, bottom=0.135, hspace=0.1)
    for ax in (ax1, ax2):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)

    ax1.plot(xi, vi, "-", color=SERIES, lw=1.4, zorder=3)
    ax2.plot(xo, vo, "-", color=SERIES, lw=1.4, zorder=3)
    for ax, v in ((ax1, vi), (ax2, vo)):
        span = max(v) - min(v)
        ax.set_ylim(min(v) - 0.12 * span, max(v) + 0.16 * span)
        ax.yaxis.set_major_formatter(tick_format(span))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5))

    # selective direct labels: the step size, the overshoot and the undershoot
    step_mv = (m["hi"] - m["lo"]) * 1e3
    ax1.annotate(f"+{step_mv:.0f} mV step", ((m["fall"] - t0_vin) * 5e2, m["hi"]),
                 xytext=(0, 6), textcoords="offset points", ha="center", va="bottom",
                 fontsize=8.5, color="black")
    ov = (m["v_pk"] - m["before"]) * 1e3
    un = (m["v_dip"] - m["during"]) * 1e3
    ax2.annotate(f"+{ov:.0f} mV", ((m["t_pk"] - t0_out) * 1e3, m["v_pk"]), xytext=(8, -2),
                 textcoords="offset points", ha="left", va="top", fontsize=8.5, color="black")
    ax2.annotate(f"{un:.0f} mV", ((m["t_dip"] - t0_out) * 1e3, m["v_dip"]), xytext=(8, 2),
                 textcoords="offset points", ha="left", va="bottom", fontsize=8.5,
                 color="black")

    axis_labels(ax1, "", r"$\mathbf{V_{IN}}$ (V)")
    axis_labels(ax2, "Time (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    ax2.xaxis.set_major_locator(MaxNLocator(nbins=10))
    if not args.no_align:   # show only the time range both captures cover
        ax2.set_xlim(max(xi[0], xo[0]), min(xi[-1], xo[-1]))
    fig.align_ylabels((ax1, ax2))
    title_block(ax1, "LDO line transient",
                rf"$V_{{\mathrm{{IN}}}}$ step {m['lo']:.2f} V $\rightarrow$ {m['hi']:.2f} V, "
                f"{m['t_rise'] * 1e3:.1f} ms rise, scope at 100 $\\mathrm{{\\mu}}$s/sample")
    note = (f"VIN and VOUT are separate scope captures, aligned on the rising edge (50 % "
            f"points);\nVIN pulse {width:.2f} ms vs VOUT spike-to-dip {spacing:.2f} ms. "
            f"Shown: the time range both captures cover.") if not args.no_align else \
        "VIN and VOUT are separate scope captures, each on its own time base (--no-align)."
    fig.text(0.01, 0.028, note, fontsize=7, color=TEXT_2, va="bottom", linespacing=1.3)
    fig.text(0.01, 0.008, "source: " + ", ".join(os.path.basename(p) for p in (args.vin, args.vout)),
             fontsize=7, color=TEXT_2)
    save_figure(fig, "line_transient", args.out, args.show, tight=False)

    dc = (m["during"] - m["before"]) * 1e3
    print(f"\nVIN step   : {m['lo']:.4f} -> {m['hi']:.4f} V ({step_mv:.1f} mV), "
          f"10-90 rise {m['t_rise'] * 1e3:.2f} ms, 90-10 fall {m['t_fall'] * 1e3:.2f} ms, "
          f"pulse width {width:.2f} ms")
    print(f"VOUT       : before {m['before']:.4f} V, during {m['during']:.4f} V, "
          f"after {m['after']:.4f} V")
    print(f"overshoot  : +{ov:.0f} mV (rising VIN edge)")
    print(f"undershoot : {un:.0f} mV (falling VIN edge)")
    print(f"DC shift   : {dc:+.1f} mV for +{step_mv:.0f} mV VIN -> {dc / step_mv * 1e3:.1f} mV/V")
    print("(peaks are limited by the 100 us sample spacing)")

    # default: the two valid multi-load runs (0 ohm ESR, then the RC snubber). The other
    # line_tran_multiload_* files are a run aborted at VIN > 1.8 V (171855) and one with
    # no VIN step on CH1 (172647); plot those only by naming them with --multi.
    if args.multi:
        files = [args.multi]
    elif args.compare:
        files = args.compare
    else:
        files = [os.path.join(HERE, f) for f in DEFAULT_MULTI
                 if os.path.exists(os.path.join(HERE, f))]
    labels = []
    for f in files:
        stem = os.path.splitext(os.path.basename(f))[0].replace("line_tran_", "line_transient_")
        caps = read_multiload(f)
        recorded = next((c["cout"] for c in caps.values() if c["cout"]), "")
        cout = (r"$C_{\mathrm{OUT}}$ = " + cout_tex(recorded)) if recorded else args.cout
        labels.append(cout_tex(recorded) if recorded else
                      r"10 $\mathrm{\mu}$F (ESR 0 Ω)")
        plot_multiload(f, args.out, args.show, include_all=args.all, cout_text=cout, name=stem)
    if len(files) >= 2 and not args.multi:
        plot_compare(files, labels, args.out, args.show)


if __name__ == "__main__":
    main()
