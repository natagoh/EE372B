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
import statistics as st

import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

from plot_style import (GRID, HERE, PLOTS_DIR, SERIES, TEXT_2, apply_style, axis_labels,
                        save_figure, tick_format, title_block)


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

    apply_style(args.show)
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


if __name__ == "__main__":
    main()
