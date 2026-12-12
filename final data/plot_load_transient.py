#!/usr/bin/env python3
"""
Plot the LDO load transient captures (scope, ch2 = VOUT).

    python plot_load_transient.py
    python plot_load_transient.py --show

Writes
  plots/load_transient.png   load_trans_10uF.csv: one load release at 25 us/sample
  plots/load_step_cout.png   load_step_<C>.csv: one panel per C_OUT in a 3 x 2 grid, 500 us/sample
  plots/load_step_cout_overlay.png   the same captures superimposed on one graph
(each also as .pdf) and prints the levels / peaks.

What the captures contain (checked from the data)
-------------------------------------------------
  * ch2 is VOUT: ~1.189 V at heavy load and ~1.220 V at light load. That 31 mV gap
    matches a ~20 mA <-> ~1.2 mA step (Pico load codes 13 <-> 1) at the measured
    1.40 mV/mA load regulation. The load current itself was not recorded.
  * ch1 is not used: flat 6.2 V in load_step_*, and in load_trans_10uF it only
    flickers between 0 and -0.16 V (one scope LSB) with no relation to the step.
  * Flat TOPS (~1.769 V) are real: on load release VOUT is pinned just below VIN. A
    0.2 V/div capture (range 0.4-2.0 V, no samples at the range ends) peaks at the same
    1.769 V with the same plateau.
  * Flat BOTTOMS at exactly 0.350 V in load_step_1nF..11uF are probably scope clipping:
    the unclipped load_step_snubber124_wide.csv (0.25 V/div, 0.1-2.1 V) dips to a
    ROUNDED minimum of ~0.30 V, so the true load-on dips there are likely deeper.
    Both plots carry a footnote saying so.
  * load_step_* sample every 500 us: the 10-20 ms recoveries (and the ringing with
    10-11 uF) are resolved, the sub-ms edges are not. Load toggles every 100 ms.
"""

import argparse
import csv
import os
import re
import statistics as st

import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

from matplotlib.lines import Line2D

from plot_style import (add_style_args, GRID, HERE, PLOTS_DIR, SERIES, TEXT_2, apply_style, axis_labels,
                        helvetica_bold, legend_box, new_figure, ramp_for, save_figure,
                        title_block)

CLIP_GREY = "#9c9c9c"
COUT_FILES = ["load_step_1nF.csv", "load_step_100nF.csv", "load_step_1uF.csv",
              "load_step_10uF.csv", "load_step_11uF.csv",
              # 0.25 V/div capture; load_step_snubber124.csv was taken at a ~1.18-1.26 V
              # range and really clipped (83 samples at the ADC range ends)
              "load_step_snubber124_wide.csv"]
# load-release detail captures (25 us/sample) besides load_trans_10uF.csv:
# file -> (subtitle C_OUT label, output plot name)
CLIP_NOTE = ("Flat bottoms at 0.35 V (1 nF-11 " + r"$\mathrm{\mu}$" + "F captures) are probably scope clipping; "
             "the unclipped snubber capture dips to ~0.30 V.")
DETAIL_CAPTURES = {
    # 0.2 V/div capture (no clipping); load_trans_snubber124.csv is the earlier 0.1 V/div
    # capture whose overshoot clipped at 1.60 V
    "load_trans_snubber124_wide.csv":
        (r"$C_{\mathrm{OUT}}$ = 100 nF ‖ (10 $\mathrm{\mu}$F + 124 Ω)", "load_transient_snubber124"),
}
# captures not named load_step_<value>F.csv: file -> panel / legend label
EXTRA_LABELS = {
    "load_step_snubber124_wide.csv":
        r"$C_{\mathrm{OUT}}$ = 100 nF ‖ (10 $\mathrm{\mu}$F + 124 Ω)",
}


def read_vout(path):
    with open(path, newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and not r[0].startswith("#")][1:]
    t = [float(r[0]) * 1e3 for r in rows]          # ms
    v = [float(r[2]) for r in rows]                # ch2 = VOUT
    return t, v


def clip_levels(v, min_repeats=2):
    """Scope range limits, if known. Repeated extreme values are NOT evidence of clipping
    here (VOUT is physically pinned near VIN on load release), and the CSVs don't keep
    the raw ADC codes, so no clipping is inferred: returns (None, None).
    capture_load_transient.py reports real range-end samples when it captures."""
    return None, None
    hi, lo = max(v), min(v)
    return (hi if v.count(hi) >= min_repeats else None,
            lo if v.count(lo) >= min_repeats else None)


def draw_clips(ax, top, bot, x_text):
    for lvl, va, dy in ((top, "bottom", 2), (bot, "top", -2)):
        if lvl is None:
            continue
        ax.axhline(lvl, color=CLIP_GREY, lw=0.9, ls="--", zorder=2)
        ax.annotate(f"scope range limit ({lvl:.2f} V): trace clipped", (x_text, lvl),
                    xytext=(0, dy), textcoords="offset points", ha="right", va=va,
                    fontsize=7.5, color=TEXT_2)


def plot_detail(path, out_dir, show, cout_label=None, name="load_transient", annotate=True,
                half=False):
    """One load-release capture. annotate=False leaves out the in-plot text (levels, peak,
    undershoot) - the report version, where the caption carries the numbers."""
    t, v = read_vout(path)
    top, bot = clip_levels(v)
    i0 = next(i for i in range(1, len(v)) if v[i] - v[i - 1] > 0.05)   # step instant
    t0 = t[i0 - 1]
    x = [tt - t0 for tt in t]
    before = st.mean(v[: max(1, i0 - 5)])
    after = st.mean([vv for tt, vv in zip(x, v) if tt > x[-1] - 10])
    i_min = min(range(i0, len(v)), key=lambda i: v[i])
    clip_t = [xx for xx, vv in zip(x, v) if top is not None and vv >= top - 1e-6]

    fig, ax = new_figure()
    ax.plot(x, v, "-", color=SERIES, lw=1.4, zorder=3)
    draw_clips(ax, top, None, x[-1])
    i_pk = max(range(i0, len(v)), key=lambda i: v[i])
    import plot_style
    if annotate:
        _annotate_detail(ax, x, v, i0, i_pk, i_min, before, after, plot_style.IEEE)
    span = max(v) - min(v)
    ax.set_ylim(min(v) - 0.08 * span, max(v) + 0.1 * span)
    ax.set_xlim(x[0], x[-1])
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5 if half else 10))
    if half:
        ax.yaxis.set_major_locator(MaxNLocator(nbins=4))
    axis_labels(ax, "Time from load step (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    dt_us = (t[1] - t[0]) * 1e3
    title_block(ax, "LDO load transient",
                (cout_label or r"$C_{\mathrm{OUT}}$ = 10 $\mathrm{\mu}$F")
                + r", load released (~20 mA $\rightarrow$ ~1.2 mA), scope at "
                + f"{dt_us:.0f} " + r"$\mathrm{\mu}$s/sample")
    fig.text(0.01, 0.01, f"source: {os.path.basename(path)}", fontsize=7, color=TEXT_2)
    # half=True: IEEE version sized for half a column (side-by-side panels), full-size text
    save_figure(fig, name, out_dir, show, ieee_width=1.72 if half else None)

    print(f"\n== {os.path.basename(path)}")
    print(f"   VOUT before {before:.4f} V (heavy load), after {after:.4f} V (light load), "
          f"DC step {(after - before) * 1e3:+.1f} mV")
    print(f"   overshoot +{(v[i_pk] - before) * 1e3:.0f} mV: peak {v[i_pk]:.4f} V at "
          f"t = {x[i_pk]:.2f} ms")
    print(f"   undershoot to {v[i_min]:.4f} V at t = {x[i_min]:.2f} ms")


def _annotate_detail(ax, x, v, i0, i_pk, i_min, before, after, ieee):
    """Text labels on a load-release plot: the two DC levels, the undershoot, the peak."""
    ax.annotate(f"{before:.3f} V (heavy load)", (x[0], before), xytext=(4, -6),
                textcoords="offset points", ha="left", va="top", fontsize=8.5)
    ax.annotate(f"{after:.3f} V (light load)", (x[-1], after), xytext=(0, -8),
                textcoords="offset points", ha="right", va="top", fontsize=8.5)
    ax.annotate(f"{v[i_min]:.2f} V", (x[i_min], v[i_min]), xytext=(8, 0),
                textcoords="offset points", ha="left", va="center", fontsize=8.5)
    sep = "\n" if ieee else " "     # two lines at IEEE column width
    ax.annotate(f"+{(v[i_pk] - before) * 1e3:.0f} mV{sep}(peak {v[i_pk]:.2f} V)",
                (x[i_pk], v[i_pk]), textcoords="data", ha="left", va="center", fontsize=8.5,
                # under the plateau, right after the edge: empty in every capture
                xytext=(x[i0] + 0.6, before + 0.72 * (v[i_pk] - before)))


def cout_label(name):
    if name in EXTRA_LABELS:
        return EXTRA_LABELS[name]
    m = re.search(r"_([\d.]+)([pnum]?F)\.csv$", name)
    val, unit = m.group(1), m.group(2).replace("u", r"$\mathrm{\mu}$")
    return rf"$C_{{\mathrm{{OUT}}}}$ = {val} {unit}"


def plot_cout(paths, out_dir, show, ncols=3):
    """One panel per C_OUT in a grid (3 columns): shared axes, each capture shifted so its
    first load-on edge is at t = 0 and cropped to the window all captures cover. The
    spare cell (if any) is left blank."""
    data = []
    for p in paths:
        t, v = read_vout(p)
        e = first_load_on(t, v)
        data.append((p, [tt - e for tt in t], v, e))
    lo_x = max(x[0] for _, x, _, _ in data)
    hi_x = min(x[-1] for _, x, _, _ in data)
    nrows = -(-len(data) // ncols)
    fig, axes = plt.subplots(nrows, ncols, sharex=True, sharey=True,
                             figsize=(11, 3.0 * nrows + 1.0), dpi=150, squeeze=False)
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.075, right=0.985, top=0.85, bottom=0.11, wspace=0.08,
                        hspace=0.22)
    all_v = [vv for _, _, v, _ in data for vv in v]
    span = max(all_v) - min(all_v)
    flat = [ax for row in axes for ax in row]
    print()
    for ax, (p, x, v, _) in zip(flat, data):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        keep = [(xx, vv) for xx, vv in zip(x, v) if lo_x <= xx <= hi_x]
        ax.plot([a for a, _ in keep], [b for _, b in keep], "-", color=SERIES, lw=1.0,
                zorder=3)
        top, bot = clip_levels(v)
        for lvl in (top, bot):
            if lvl is not None:
                ax.axhline(lvl, color=CLIP_GREY, lw=0.8, ls="--", zorder=2)
        # panel label above the plot area, so it never covers data
        ax.set_title(cout_label(os.path.basename(p)), loc="left", fontsize=10.5,
                     color="black", pad=4)
        hi = st.median([vv for vv in v if vv > 1.21])
        lo_ = st.median([vv for vv in v if 1.17 < vv < 1.205])
        print(f"   {os.path.basename(p):22s} light {hi:.4f} V, heavy {lo_:.4f} V, "
              f"step {(hi - lo_) * 1e3:.1f} mV; VOUT range {min(v):.3f}-{max(v):.3f} V")
    for ax in flat[len(data):]:          # spare grid cell: leave blank
        ax.axis("off")
    ax0 = flat[0]
    ax0.set_xlim(lo_x, hi_x)
    ax0.set_ylim(min(all_v) - 0.06 * span, max(all_v) + 0.06 * span)
    ax0.xaxis.set_major_locator(MaxNLocator(nbins=5))
    ax0.yaxis.set_major_locator(MaxNLocator(nbins=4))
    ax0.yaxis.set_major_formatter(lambda y, _: f"{y:.1f}")
    # axis titles: V_OUT on the left column, time under the bottom of each column
    for r in range(nrows):
        axis_labels(axes[r][0], "", r"$\mathbf{V_{OUT}}$ (V)")
    for c in range(ncols):
        col = [axes[r][c] for r in range(nrows) if r * ncols + c < len(data)]
        if col:
            col[-1].tick_params(labelbottom=True)
            axis_labels(col[-1], "Time from first load step (ms)",
                        col[-1].get_ylabel())
    # figure-level title/subtitle (panel titles sit on each axes)
    fig.text(0.5, 0.965, "LDO load steps vs output capacitance", ha="center", va="top",
             fontproperties=helvetica_bold(), fontsize=13, color="#191919")
    fig.text(0.5, 0.925, r"load toggling ~1.2 mA $\leftrightarrow$ ~20 mA every 100 ms, "
             r"scope at 500 $\mathrm{\mu}$s/sample", ha="center", va="top", fontsize=8.5,
             color=TEXT_2)
    fig.text(0.01, 0.034, CLIP_NOTE, fontsize=7, color=TEXT_2)
    fig.text(0.01, 0.012, "source: " + ", ".join(os.path.basename(p) for p in paths),
             fontsize=7, color=TEXT_2)
    save_figure(fig, "load_step_cout", out_dir, show, tight=False)


def first_load_on(t, v):
    """Time of the first load-application edge: the first falling crossing of the midpoint
    between the light-load and heavy-load VOUT levels (90th / 10th percentiles). Scales
    with the capture, so it works for 1 V dips and for ~30 mV steps alike. Assumes the
    capture starts at light load (true for every load_step_* file)."""
    s = sorted(v)
    hi, lo = s[int(0.9 * (len(s) - 1))], s[int(0.1 * (len(s) - 1))]
    mid = (hi + lo) / 2
    dt = t[1] - t[0]
    hold = max(3, int(round(1.5 / dt)))   # must stay below mid >= 1.5 ms (t in ms): not noise
    for i in range(1, len(v) - hold):
        if v[i - 1] >= mid > v[i] and all(x < mid for x in v[i:i + hold]):
            return t[i - 1]
    raise SystemExit("no load-on edge found")


def plot_cout_overlay(paths, out_dir, show):
    """All C_OUT captures superimposed. The captures were triggered separately, so each
    is shifted to put its first load-on edge at t = 0, then cropped to the common window."""
    data = []
    for p in paths:
        t, v = read_vout(p)
        e = first_load_on(t, v)
        data.append((p, [tt - e for tt in t], v, e))
    lo_x = max(x[0] for _, x, _, _ in data)
    hi_x = min(x[-1] for _, x, _, _ in data)

    fig, ax = new_figure(figsize=(7.5, 4.8))
    colors = ramp_for(len(data))
    entries, names, all_v = [], [], []
    for k, ((p, x, v, _), c) in enumerate(zip(data, colors)):
        keep = [(xx, vv) for xx, vv in zip(x, v) if lo_x <= xx <= hi_x]
        all_v += [vv for _, vv in keep]
        # light (small C) lines drawn on top so they are not hidden under the dark ones
        ax.plot([a for a, _ in keep], [b for _, b in keep], "-", color=c, lw=1.1,
                zorder=10 + len(data) - k)
        entries.append(Line2D([], [], color=c, lw=1.6))
        names.append(cout_label(os.path.basename(p)))
    tops = [clip_levels(v)[0] for _, _, v, _ in data]
    bots = [clip_levels(v)[1] for _, _, v, _ in data]
    for lvl in {round(l, 4) for l in tops + bots if l is not None}:
        ax.axhline(lvl, color=CLIP_GREY, lw=0.9, ls="--", zorder=2)
    span = max(all_v) - min(all_v)
    ax.set_ylim(min(all_v) - 0.05 * span, max(all_v) + 0.08 * span)
    ax.set_xlim(lo_x, hi_x)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=10))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 5, 10]))
    ax.yaxis.set_major_formatter(lambda y, _: f"{y:.1f}")
    axis_labels(ax, "Time from first load step (ms)", r"$\mathbf{V_{OUT}}$ (V)")
    title_block(ax, "LDO load steps vs output capacitance",
                r"load toggling ~1.2 mA $\leftrightarrow$ ~20 mA every 100 ms, "
                r"scope at 500 $\mathrm{\mu}$s/sample")
    # legend in the quiet stretch after the first load-on recovery (~30-90 ms)
    x_anchor = (30 - lo_x) / (hi_x - lo_x)
    legend_box(ax, entries, names, loc="lower left", bbox_to_anchor=(x_anchor, 0.03))
    shifts = ", ".join(f"{e:+.1f}" for *_, e in data)
    fig.text(0.01, 0.058, "Separate captures, each shifted so its first load-on edge is at "
             f"t = 0 (shifts {shifts} ms).", fontsize=7, color=TEXT_2)
    fig.text(0.01, 0.035, CLIP_NOTE, fontsize=7, color=TEXT_2)
    fig.text(0.01, 0.01, "source: " + ", ".join(os.path.basename(p) for p in paths),
             fontsize=7, color=TEXT_2)
    fig.tight_layout(rect=(0, 0.075, 1, 1))
    save_figure(fig, "load_step_cout_overlay", out_dir, show, tight=False)


def main():
    ap = argparse.ArgumentParser(description="Plot LDO load transient captures.")
    ap.add_argument("--detail", default=os.path.join(HERE, "load_trans_10uF.csv"),
                    help="high-resolution capture (default load_trans_10uF.csv)")
    ap.add_argument("--out", default=PLOTS_DIR, help="output folder")
    ap.add_argument("--show", action="store_true", help="open plot windows too")
    add_style_args(ap)
    args = ap.parse_args()
    apply_style(args.show, ieee=args.ieee)

    plot_detail(args.detail, args.out, args.show)
    plot_detail(args.detail, args.out, args.show, name="load_transient_plain", annotate=False,
                half=True)
    # same plot for each other load-release detail capture (+ a plain, unannotated copy)
    for fname, (label, name) in DETAIL_CAPTURES.items():
        p = os.path.join(HERE, fname)
        if os.path.exists(p):
            plot_detail(p, args.out, args.show, cout_label=label, name=name)
            plot_detail(p, args.out, args.show, cout_label=label, name=name + "_plain",
                        annotate=False, half=True)
    paths = [os.path.join(HERE, f) for f in COUT_FILES if os.path.exists(os.path.join(HERE, f))]
    if paths:
        plot_cout(paths, args.out, args.show)
        plot_cout_overlay(paths, args.out, args.show)


if __name__ == "__main__":
    main()
