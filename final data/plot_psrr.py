#!/usr/bin/env python3
"""
Plot the LDO PSRR sweep (one curve per load current) from a psrr_sweep.py CSV.

    python plot_psrr.py                          # newest psrr_*.csv in this folder
    python plot_psrr.py psrr_20261127-171822.csv
    python plot_psrr.py --no-flag                # plot every point as measured
    python plot_psrr.py --show                   # also open a window

Writes plots/psrr.png and plots/psrr.pdf next to this script, and prints a
table of PSRR at a few spot frequencies (the table is the text view of the plot).

How points are drawn
--------------------
  line                   : connects every point of a load, in frequency order
  filled dot             : measured PSRR
  open triangle          : lower bound - true PSRR is >= the value shown, because
                           VOUT was at/near the background (noise floor, screen
                           bottom) or hit by bench interference (narrow spikes,
                           e.g. the ~75.8 kHz source and its harmonics).
                           Background can only ADD to the VOUT reading, so it can
                           only make PSRR read LOW.

A point is a lower bound when any of these hold:
  * psrr_sweep.py flagged it (note mentions noise floor / bottom of screen /
    baseline / lower bound), or
  * with >= 3 loads: at that frequency VOUT barely changes across loads
    (spread < BG_RATIO x the VIN-ripple spread) even though VIN ripple does -
    real ripple through the LDO grows with VIN, background does not.
A point is a spike when its PSRR sits > SPIKE_DB below the median of its
neighbours and the dip is at most SPIKE_WIDTH points wide (a real LDO
resonance is broader than 1-2 points at 50 points/decade).
Use --no-flag to turn both heuristics off.
"""

import argparse
import csv
import math
import statistics
from collections import defaultdict

from matplotlib.lines import Line2D
from matplotlib.ticker import EngFormatter

from plot_style import (add_style_args, PLOTS_DIR, TEXT_2, GRID, apply_style, axis_labels, legend_box,
                        new_figure, newest, ramp_for, save_figure, source_note,
                        title_block)

SPIKE_DB = 6.0      # dip depth vs neighbour median to call a spike
SPIKE_WIDTH = 2     # max dip width (points) to call a spike
BG_RATIO = 0.6      # VOUT spread < BG_RATIO * VIN spread -> background-limited
SPOT_FREQS = [10e3, 20e3, 50e3, 100e3, 200e3, 500e3, 1e6]
LOWER_BOUND_WORDS = ("lower bound", "noise floor", "bottom of screen", "baseline")


def fnum(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def load_csv(path):
    with open(path, newline="") as fh:
        lines = [r for r in csv.reader(fh) if r and not r[0].startswith("#")]
    header, data = lines[0], [dict(zip(lines[0], r)) for r in lines[1:]]
    has_corr = "psrr_corr_db" in header
    groups = defaultdict(list)
    for r in data:
        f = fnum(r.get("freq_hz"))
        if f is None:
            continue            # skipped-load marker rows
        psrr = fnum(r.get("psrr_corr_db")) if has_corr else None
        if psrr is None:
            psrr = fnum(r.get("psrr_db"))
        vin = fnum(r.get("vin_pk_v"))
        groups[fnum(r.get("load_i_ma"))].append({
            "f": f, "psrr": psrr,
            "vin_db": 20 * math.log10(vin) if vin else None,
            "vout_dbm": fnum(r.get("vout_dbm")),
            "note": (r.get("note") or "").lower(),
        })
    for pts in groups.values():
        pts.sort(key=lambda p: p["f"])
    return dict(sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))), has_corr


def classify(groups, use_flags):
    """Set p['kind'] to 'measured', 'lower', 'spike' or 'failed' on every point."""
    for pts in groups.values():
        for p in pts:
            if p["psrr"] is None or "failed" in p["note"]:
                p["kind"] = "failed"
            elif use_flags and any(w in p["note"] for w in LOWER_BOUND_WORDS):
                p["kind"] = "lower"
            else:
                p["kind"] = "measured"
    if not use_flags:
        return

    # cross-load check: VOUT not tracking VIN -> background-limited
    if len(groups) >= 3:
        byf = defaultdict(list)
        for pts in groups.values():
            for p in pts:
                if p["kind"] != "failed" and p["vin_db"] is not None:
                    byf[round(p["f"])].append(p)
        for ps in byf.values():
            if len(ps) < 3:
                continue
            vout_spread = max(p["vout_dbm"] for p in ps) - min(p["vout_dbm"] for p in ps)
            vin_spread = max(p["vin_db"] for p in ps) - min(p["vin_db"] for p in ps)
            if vin_spread > 3 and vout_spread < BG_RATIO * vin_spread:
                for p in ps:
                    if p["kind"] == "measured":
                        p["kind"] = "lower"

    # narrow-dip check, per load
    for pts in groups.values():
        vals = [p["psrr"] for p in pts]
        n = len(pts)
        for i, p in enumerate(pts):
            if p["kind"] == "failed":
                continue
            nb = [vals[j] for j in range(max(0, i - 4), min(n, i + 5))
                  if abs(j - i) > SPIKE_WIDTH - 1 and vals[j] is not None]
            if len(nb) < 3:
                continue
            ref = statistics.median(nb)
            if ref - p["psrr"] > SPIKE_DB:
                # width of the dip: consecutive points also well below ref
                w = 1
                for step in (-1, 1):
                    j = i + step
                    while 0 <= j < n and vals[j] is not None and ref - vals[j] > SPIKE_DB / 2:
                        w += 1
                        j += step
                if w <= SPIKE_WIDTH + 1:
                    p["kind"] = "spike"


def plot(groups, has_corr, src, out_dir, show):
    fig, ax = new_figure()
    colors = ramp_for(len(groups))

    for (load, pts), c in zip(groups.items(), colors):
        label = f"{load:.2f} mA" if load is not None else "PSRR"
        # one continuous line through every point, then a marker per point:
        # filled dot = measured, open triangle = lower bound (background/interference)
        ok = [p for p in pts if p["kind"] != "failed"]
        ax.plot([p["f"] for p in ok], [p["psrr"] for p in ok], "-", color=c, lw=1.2,
                solid_joinstyle="round", zorder=3, label=label)
        m = [p for p in ok if p["kind"] == "measured"]
        ax.plot([p["f"] for p in m], [p["psrr"] for p in m], "o", ms=3,
                color=c, mec=c, zorder=4)
        lb = [p for p in ok if p["kind"] in ("lower", "spike")]
        ax.plot([p["f"] for p in lb], [p["psrr"] for p in lb], "v", ms=4,
                mfc="none", mec=c, mew=1.0, zorder=5)

    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(EngFormatter(unit="Hz", sep=""))
    ax.grid(True, which="minor", axis="x", color=GRID, lw=0.4)
    axis_labels(ax, "Frequency", "PSRR (dB)" + (", baseline-corrected" if has_corr else ""))
    # sweep density from the data itself: points per load over the decades covered
    pts0 = max(groups.values(), key=len)
    f_lo, f_hi = pts0[0]["f"], pts0[-1]["f"]
    ppd = (len(pts0) - 1) / math.log10(f_hi / f_lo) if f_hi > f_lo else float("nan")
    title_block(ax, "LDO PSRR vs frequency and load",
                f"100 mVpp ripple on 1.8V, {ppd:.0f} points per decade")

    # One framed legend inside the plot (bottom-right is empty in this data):
    # each load as a line+dot sample, then the lower-bound marker.
    handles, labels = ax.get_legend_handles_labels()
    entries = [Line2D([], [], color=h.get_color(), lw=1.2, marker="o", ms=3.5)
               for h in handles]
    names = [f"{lab} load" for lab in labels]
    entries.append(Line2D([], [], ls="none", marker="v", ms=5, mfc="none", mec=TEXT_2,
                          mew=1.0))
    names.append(r"lower bound ($V_{\mathrm{OUT}}$ near noise floor)")
    import plot_style
    if plot_style.IEEE:
        # column width: compact 2-column legend in the empty upper-left corner (lower right
        # would cover the 151 kHz notch); the lower-bound meaning goes in the caption
        names[-1] = "lower bound"
        legend_box(ax, entries, names, loc="upper left", fontsize=5, ncol=2,
                   handlelength=1.3, columnspacing=0.8, handletextpad=0.4, borderpad=0.3,
                   labelspacing=0.2)
    else:
        legend_box(ax, entries, names, loc="lower right")
    source_note(fig, src)
    save_figure(fig, "psrr", out_dir, show)


def table(groups):
    """Text view of the plot: PSRR at spot frequencies ('>=' marks lower bounds)."""
    mark = {"measured": "", "lower": ">=", "spike": ">=", "failed": ""}
    print("\nPSRR (dB) at spot frequencies   ('>=' = lower bound, '-' = no data)")
    print(f"{'load':>8} " + " ".join(f"{EngFormatter(unit='Hz', sep='')(f):>8}" for f in SPOT_FREQS))
    for load, pts in groups.items():
        cells = []
        for f in SPOT_FREQS:
            p = min(pts, key=lambda q: abs(math.log(q["f"] / f)))
            if abs(math.log(p["f"] / f)) > 0.05 or p["psrr"] is None:
                cells.append(f"{'-':>8}")
            else:
                cells.append(f"{mark[p['kind']] + format(p['psrr'], '.1f'):>8}")
        name = f"{load:.2f} mA" if load is not None else "-"
        print(f"{name:>8} " + " ".join(cells))
    counts = defaultdict(int)
    for pts in groups.values():
        for p in pts:
            counts[p["kind"]] += 1
    print("points: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


def main():
    ap = argparse.ArgumentParser(description="Plot PSRR vs frequency per load.")
    ap.add_argument("csv", nargs="?", help="psrr_sweep.py CSV (default: newest psrr_*.csv here)")
    ap.add_argument("--out", default=PLOTS_DIR, help="output folder")
    ap.add_argument("--no-flag", action="store_true",
                    help="plot every point as measured (no lower-bound / spike heuristics)")
    ap.add_argument("--show", action="store_true", help="open a plot window too")
    add_style_args(ap)
    args = ap.parse_args()

    src = args.csv or newest("psrr_*.csv")
    if not src:
        raise SystemExit("No psrr_*.csv found next to this script; pass one as an argument.")
    apply_style(args.show, ieee=args.ieee)

    groups, has_corr = load_csv(src)
    classify(groups, use_flags=not args.no_flag)
    plot(groups, has_corr, src, args.out, args.show)
    table(groups)


if __name__ == "__main__":
    main()
