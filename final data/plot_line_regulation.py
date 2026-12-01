#!/usr/bin/env python3
"""
Plot LDO line regulation / dropout: VOUT (and V_BGR, V_OTA) vs VIN at fixed loads,
from pico/dropout_sweep.py CSVs (vin_set,vin_meas,i_supply_mA,v_out,v_bgr,v_ota,...).

    python plot_line_regulation.py                     # the default 1 mA + "20 mA" runs
    python plot_line_regulation.py a.csv b.csv         # any dropout_sweep CSVs
    python plot_line_regulation.py --show

Writes plots/line_regulation.png (VOUT vs VIN) and plots/line_regulation_all.png
(VOUT, V_BGR, V_OTA stacked), each also as .pdf, and prints line regulation and
dropout figures.

Load labels
-----------
The CSVs' load_code column is 0 in every row (it only records what was passed to
--load-code), so the load comes from LABELS below, worked out by matching each run's
VIN = 1.8 V point against the same-day load sweep (loadreg_cout_10uF.csv):
  * "..._1ma"  : VOUT 1.220 V, V_OTA 1.233 V  = code 1 (1000 ohm)  -> 1.22 mA
  * "..._20ma" : VOUT 1.206 V, V_OTA 0.874 V  = code 9 (111 ohm)   -> 10.86 mA
    (V_OTA matches code 9 to 0.1 mV; the file name says 20 mA, the load was not)
    Under the old load-bank mapping (bit 3 = 62.5 ohm) code 9 was believed to be
    20.5 mA; with the corrected mapping (bit 3 = 125 ohm) it is 10.86 mA. A real
    ~20 mA load (code 13) gives VOUT 1.193 V, 13 mV lower than this run.
VIN is the supply set-point (vin_meas was not recorded), not the voltage at the pin.

Metrics (terminal)
------------------
  line regulation : least-squares slope dVOUT/dVIN over VIN >= --reg-min (default 1.6 V)
  dropout         : first VIN (sweeping down) where VOUT falls --drop-pct (default 1 %)
                    below its VIN = 1.8 V value; dropout voltage = VIN - VOUT there
"""

import argparse
import csv
import os

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from plot_style import (add_style_args, GRID, HERE, MARKERS, PLOTS_DIR, TEXT_2, apply_style, axis_labels,
                        legend_box, new_figure, ramp_for, save_figure, tick_format,
                        title_block)

DEFAULT_FILES = ["dropout_sweep_20261121-163642_1ma.csv",
                 "dropout_sweep_20261121-163516_20ma.csv"]
# file -> (load in mA for ordering, legend label). See module docstring for the evidence.
LABELS = {
    "dropout_sweep_20261121-163642_1ma.csv": (1.22, "1.22 mA load"),
    "dropout_sweep_20261121-163516_20ma.csv": (10.86, "10.86 mA load"),
    "dropout_sweep_20ma.csv": (10.86, "10.86 mA load (earlier run)"),
}
QUANTITIES = [
    ("v_out", r"$\mathbf{V_{OUT}}$ (V)"),
    ("v_bgr", r"$\mathbf{V_{BGR}}$ (V)"),
    ("v_ota", r"$\mathbf{V_{OTA}}$ (V)"),
]
XLABEL = r"Input voltage $\mathbf{V_{IN}}$ (V)"


def load_multi(path):
    """Multi-load CSV (dropout_sweep.py --load-codes): one series per load_code,
    labelled with the measured load current at the top of the VIN sweep.
    Returns [(order_mA, label, pts)], or None for an old-format file."""
    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh)]
    if not rows or not rows[0].get("i_load_mA"):
        return None
    out = []
    for c in sorted({r["load_code"] for r in rows}, key=int):
        sub = [r for r in rows if r["load_code"] == c]
        top = max(sub, key=lambda r: float(r["vin_set"]))
        try:
            i_ma = float(top["i_load_mA"])
        except ValueError:
            i_ma = float("nan")
        label = "no load" if i_ma == 0 else f"{i_ma:.2f} mA load"
        out.append((i_ma, label, _points(sub)))
    return out


def load(path):
    with open(path, newline="") as fh:
        return _points([r for r in csv.DictReader(fh)])


def _points(rows):
    pts = []
    for r in rows:
        try:
            p = {"vin": float(r["vin_set"])}
            for k, _ in QUANTITIES:
                p[k] = float(r[k])
        except (KeyError, ValueError):
            continue
        pts.append(p)
    # one point per VIN set-point (the first row is sometimes a repeat of 1.8 V)
    seen, out = set(), []
    for p in pts:
        if p["vin"] not in seen:
            seen.add(p["vin"])
            out.append(p)
    return sorted(out, key=lambda p: p["vin"])


def series_info(path):
    name = os.path.basename(path)
    if name in LABELS:
        return LABELS[name]
    return float("inf"), os.path.splitext(name)[0]


def metrics(pts, reg_min, drop_pct):
    hi = [p for p in pts if p["vin"] >= reg_min - 1e-9]
    n = len(hi)
    mx = sum(p["vin"] for p in hi) / n
    my = sum(p["v_out"] for p in hi) / n
    slope = (sum((p["vin"] - mx) * (p["v_out"] - my) for p in hi)
             / sum((p["vin"] - mx) ** 2 for p in hi))
    v_ref = max(pts, key=lambda p: p["vin"])["v_out"]
    knee = None
    for p in sorted(pts, key=lambda p: -p["vin"]):        # sweep downward
        if p["v_out"] < v_ref * (1 - drop_pct / 100):
            knee = p
            break
    return slope, v_ref, knee


def style_axes(ax, ys, key_label):
    span = (max(ys) - min(ys)) or 0.01
    ax.yaxis.set_major_formatter(tick_format(span))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
    ax.set_ylim(min(ys) - 0.06 * span, max(ys) + 0.08 * span)


def draw(ax, series, key, colors):
    ys = []
    for k, ((label, pts, _), c) in enumerate(zip(series, colors)):
        # plain filled dots for every load: colour alone identifies the load
        ax.plot([p["vin"] for p in pts], [p[key] for p in pts], "-o", lw=1.2, ms=3,
                color=c, mfc=c, mec=c, zorder=4 + k)
        ys += [p[key] for p in pts]
    return ys


def legend_entries(series, colors):
    entries, names = [], []
    for k, ((label, _, _), c) in enumerate(zip(series, colors)):
        entries.append(Line2D([], [], color=c, lw=1.2, marker="o", ms=4, mfc=c, mec=c))
        names.append(label)
    return entries, names


def plot_vout(series, out_dir, show):
    fig, ax = new_figure()
    colors = ramp_for(len(series))
    ys = draw(ax, series, "v_out", colors)
    style_axes(ax, ys, "v_out")
    ax.xaxis.set_major_locator(MaxNLocator(nbins=8))
    axis_labels(ax, XLABEL, QUANTITIES[0][1])
    title_block(ax, "LDO line regulation", "ADS1220 readings, VIN swept 1.8 V to 1.0 V")
    legend_box(ax, *legend_entries(series, colors), loc="lower right")
    fig.text(0.01, 0.01, "source: " + ", ".join(dict.fromkeys(os.path.basename(s) for *_, s in series)),
             fontsize=7, color=TEXT_2)
    save_figure(fig, "line_regulation", out_dir, show)


def plot_all(series, out_dir, show):
    fig, axes = plt.subplots(len(QUANTITIES), 1, sharex=True, figsize=(7, 8.6), dpi=150)
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.97, top=0.915, bottom=0.075, hspace=0.12)
    colors = ramp_for(len(series))
    for ax, (key, ylabel) in zip(axes, QUANTITIES):
        ax.grid(True, which="major", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        style_axes(ax, draw(ax, series, key, colors), key)
        axis_labels(ax, "", ylabel)
    axes[-1].xaxis.set_major_locator(MaxNLocator(nbins=8))
    axis_labels(axes[-1], XLABEL, QUANTITIES[-1][1])
    fig.align_ylabels(axes)
    title_block(axes[0], "LDO voltages vs input voltage",
                "ADS1220 readings, VIN swept 1.8 V to 1.0 V")
    legend_box(axes[0], *legend_entries(series, colors), loc="lower right")
    fig.text(0.01, 0.005, "source: " + ", ".join(dict.fromkeys(os.path.basename(s) for *_, s in series)),
             fontsize=7, color=TEXT_2)
    save_figure(fig, "line_regulation_all", out_dir, show, tight=False)


def main():
    ap = argparse.ArgumentParser(description="Plot LDO line regulation (VOUT vs VIN).")
    ap.add_argument("csv", nargs="*", help="dropout_sweep CSVs (default: the 1 mA and "
                                           "'20 mA' runs from 2026-11-21)")
    ap.add_argument("--out", default=PLOTS_DIR, help="output folder")
    ap.add_argument("--reg-min", type=float, default=1.6,
                    help="lowest VIN (V) included in the line-regulation slope")
    ap.add_argument("--drop-pct", type=float, default=1.0,
                    help="VOUT drop (%% of its 1.8 V value) that defines the dropout point")
    ap.add_argument("--show", action="store_true", help="open plot windows too")
    add_style_args(ap)
    args = ap.parse_args()

    if args.csv:
        srcs = args.csv
    else:   # newest multi-load dropout sweep if there is one, else the Nov 21 pair
        import glob
        multi = [f for f in sorted(glob.glob(os.path.join(HERE, "dropout_sweep_*.csv")),
                                   key=os.path.getmtime) if load_multi(f)]
        srcs = [multi[-1]] if multi else [os.path.join(HERE, f) for f in DEFAULT_FILES]
    for s in srcs:
        if not os.path.exists(s):
            raise SystemExit(f"{s} not found")
    apply_style(args.show, ieee=args.ieee)

    loaded = []
    for s in srcs:
        multi = load_multi(s)
        if multi:
            loaded += [(order, label, pts, s) for order, label, pts in multi]
        else:
            order, label = series_info(s)
            loaded.append((order, label, load(s), s))
    loaded.sort(key=lambda t: t[0])
    series = [(label, pts, s) for _, label, pts, s in loaded]

    plot_vout(series, args.out, args.show)
    plot_all(series, args.out, args.show)

    print()
    for label, pts, s in series:
        slope, v_ref, knee = metrics(pts, args.reg_min, args.drop_pct)
        print(f"== {label}  ({os.path.basename(s)}, {len(pts)} points, "
              f"VIN {pts[0]['vin']:.2f}-{pts[-1]['vin']:.2f} V)")
        print(f"   VOUT at VIN 1.8 V: {v_ref:.4f} V")
        print(f"   line regulation (VIN {args.reg_min:.2f}-1.80 V): {slope * 1e3:.1f} mV/V")
        if knee:
            print(f"   dropout ({args.drop_pct:g} % VOUT drop): VIN {knee['vin']:.2f} V, "
                  f"VOUT {knee['v_out']:.4f} V -> dropout voltage {knee['vin'] - knee['v_out']:.3f} V")
        else:
            print(f"   VOUT never fell {args.drop_pct:g} % below its 1.8 V value")


if __name__ == "__main__":
    main()
