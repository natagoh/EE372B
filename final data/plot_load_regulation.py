#!/usr/bin/env python3
"""
Plot LDO load regulation: DC VOUT vs load current, with a straight-line fit.

    python plot_load_regulation.py                       # auto-pick the data (see below)
    python plot_load_regulation.py loadreg_run1.csv      # a dedicated load-reg CSV
    python plot_load_regulation.py psrr_20261127-171822.csv
    python plot_load_regulation.py --show

Writes plots/load_regulation.png and .pdf and prints the numbers as a table.

Data sources (auto-detected from the CSV columns)
-------------------------------------------------
  * Load-bank sweep from the Pico ('s' command / sweep() in main.py):
        code,r_load_ohm,v_out,v_bgr,v_ota,i_load_mA
    Default when a loadreg_*.csv exists in this folder. Rows with code 0
    (no load) are kept as the 0 mA point.
  * psrr_sweep.py CSV (with --pico-port): at each load the Pico logged DC
    VOUT at every frequency point; those readings are averaged per load.
    Used when no loadreg_*.csv exists. VIN was 1.8 V DC plus the PSRR ripple
    (ripple does not move the DC reading; the ADS1220 rejects it).

Load regulation is reported as the fitted slope dVOUT/dI_LOAD in mV/mA
(numerically the LDO's DC output resistance in ohms) and as the total VOUT
change over the swept range in mV and %.

Note: main.py's 'r' command prints VOUT with 3 decimals, so VOUT readings taken
through psrr_sweep.py have 1 mV resolution.
"""

import argparse
import csv
import glob
import math
import os
import statistics
from collections import defaultdict

from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from plot_style import (add_style_args, HERE, PLOTS_DIR, SERIES, TEXT_2, apply_style, axis_labels,
                        legend_box, new_figure, newest, ramp_for, save_figure, tick_format,
                        title_block)


def fnum(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def read_rows(path):
    with open(path, newline="") as fh:
        lines = [r for r in csv.reader(fh) if r and not r[0].startswith("#")]
    header = [h.strip() for h in lines[0]]
    return header, [dict(zip(header, r)) for r in lines[1:]]


def load_points(path, regulating_only=False):
    """Return (kind, points) with points = [{i_ma, vout, n, vbgr}] sorted by current."""
    header, rows = read_rows(path)

    if "vout_dc_pt_v" in header or "vout_dc_v" in header:        # psrr_sweep.py CSV
        groups = defaultdict(lambda: {"v": [], "b": [], "o": [], "i": None})
        for r in rows:
            i = fnum(r.get("load_i_ma"))
            if i is None:
                continue
            g = groups[round(i, 4)]
            g["i"] = i
            v = fnum(r.get("vout_dc_pt_v")) or fnum(r.get("vout_dc_v"))
            b = fnum(r.get("vbgr_dc_pt_v")) or fnum(r.get("vbgr_dc_v"))
            o = fnum(r.get("vota_dc_pt_v")) or fnum(r.get("vota_dc_v"))
            if o is not None:
                g["o"].append(o)
            if v is not None:
                g["v"].append(v)
            if b is not None:
                g["b"].append(b)
        pts = [{"i_ma": g["i"], "vout": statistics.mean(g["v"]), "n": len(g["v"]),
                "vbgr": statistics.mean(g["b"]) if g["b"] else None,
                "vota": statistics.mean(g["o"]) if g["o"] else None, "reg": True}
               for g in groups.values() if g["v"]]
        return "psrr", sorted(pts, key=lambda p: p["i_ma"])

    if "v_out" in header and ("i_load_mA" in header or "r_load_ohm" in header):  # Pico sweep
        pts = []
        for r in rows:
            v = fnum(r.get("v_out"))
            i = fnum(r.get("i_load_mA"))
            if i is None:
                rl = fnum(r.get("r_load_ohm"))
                i = v / rl * 1e3 if (v is not None and rl) else 0.0
            if v is None:
                continue
            # regulating=False rows (no-load float-up, dropout) are plotted but never fitted;
            # regulating_only=True drops them from the plot as well
            reg = str(r.get("regulating", "True")).strip().lower() != "false"
            if regulating_only and not reg:
                continue
            pts.append({"i_ma": i, "vout": v, "n": 1, "vbgr": fnum(r.get("v_bgr")),
                        "vota": fnum(r.get("v_ota")), "reg": reg})
        return "loadbank", sorted(pts, key=lambda p: p["i_ma"])

    raise SystemExit(f"{path}: don't recognise these columns: {header}")


def linear_fit(xs, ys):
    """Least-squares y = a + b*x. Returns (a, b, r2)."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    ss_res = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    return a, b, (1 - ss_res / ss_tot) if ss_tot else 1.0


MARKERS = ["o", "s", "^", "D", "v"]


def series_label(path):
    """'C_OUT = 10 µF' from the file's header comment or name, else the file name."""
    import re
    text = os.path.basename(path)
    with open(path) as fh:
        head = fh.readline()
    m = re.search(r"Cout\s*=\s*([\d.]+)\s*([pnuµm]?F)", head) or \
        re.search(r"cout_([\d.]+)([pnuµm]?F)", text)
    if not m:
        return None, os.path.splitext(text)[0]
    val, unit = m.group(1), m.group(2).replace("u", "µ")
    scale = {"pF": 1e-12, "nF": 1e-9, "µF": 1e-6, "mF": 1e-3, "F": 1.0}[unit]
    unit_tex = unit.replace("µ", r"$\mathrm{\mu}$")    # upright µ (plain µ renders italic)
    return float(val) * scale, rf"$C_{{\mathrm{{OUT}}}}$ = {val} {unit_tex}"


# One figure per quantity, all in the same style. Never two quantities on one axis:
# V_BGR moves < 1 mV while V_OTA swings > 1 V, so a shared axis would flatten V_BGR.
QUANTITIES = [
    # key,   file name,                  title,                                y label
    ("vout", "load_regulation",          "LDO load regulation",               r"$\mathbf{V_{OUT}}$ (V)"),
    ("vbgr", "load_regulation_vbgr",     "Bandgap reference vs load current", r"$\mathbf{V_{BGR}}$ (V)"),
    ("vota", "load_regulation_vota",     "OTA output vs load current",        r"$\mathbf{V_{OTA}}$ (V)"),
]


_tick_format = tick_format   # shared helper in plot_style


def plot_quantity(series, kind, key, name, title, ylabel, out_dir, show):
    """Every point as measured, joined in order of load current; no fit lines."""
    fig, ax = new_figure()
    colors = ramp_for(len(series)) if len(series) > 1 else [SERIES]
    entries, names, all_y = [], [], []
    for k, ((label, pts, src), c) in enumerate(zip(series, colors)):
        pp = [p for p in pts if p.get(key) is not None]
        if not pp:
            continue
        all_y += [p[key] for p in pp]
        mk = MARKERS[k % len(MARKERS)]
        filled = len(series) == 1 or k == 0
        # points joined in order of load current (pts are sorted by I_LOAD)
        ax.plot([p["i_ma"] for p in pp], [p[key] for p in pp], "-" + mk,
                lw=1.2, ms=6 if len(series) == 1 else 5.5, color=c,
                mfc=c if filled else "none", mec=c, mew=1.2, zorder=4 + k)
        entries.append(Line2D([], [], color=c, lw=1.2, marker=mk, ms=5.5,
                              mfc=c if filled else "none", mec=c, mew=1.2))
        names.append(label if len(series) > 1 else "measured")
    if not all_y:
        print(f"(no {key} data - skipping {name})")
        return

    axis_labels(ax, r"Load current $\mathbf{I_{LOAD}}$ (mA)", ylabel)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    span = max(all_y) - min(all_y)
    ax.yaxis.set_major_formatter(_tick_format(span))
    x_max = max(p["i_ma"] for _, pts, _ in series for p in pts)
    ax.set_xlim(-0.02 * x_max, 1.03 * x_max)   # room so the 0 mA (no-load) markers aren't clipped
    pad = 0.06 * (span or 0.01)
    ax.set_ylim(min(all_y) - pad, max(all_y) + pad)

    src_txt = "ADS1220 readings, mean per load" if kind == "psrr" else "ADS1220 readings"
    title_block(ax, title, rf"$V_{{\mathrm{{IN}}}}$ = 1.8V, {src_txt}")
    legend_box(ax, entries, names, loc="best")
    srcs = [os.path.basename(s) for _, _, s in series]
    fig.text(0.01, 0.01, "source: " + ", ".join(srcs), fontsize=7, color=TEXT_2)
    save_figure(fig, name, out_dir, show)


def plot_all(series, kind, out_dir, show):
    """V_OUT, V_BGR and V_OTA as three stacked panels sharing the load-current axis.
    Each panel has its own y-scale (V_BGR moves < 1 mV, V_OTA > 1 V). Same encoding
    as the single plots: colour + marker = C_OUT run; one legend, in the top panel."""
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(len(QUANTITIES), 1, sharex=True, figsize=(7, 8.6), dpi=150)
    fig.subplots_adjust(left=0.13, right=0.97, top=0.915, bottom=0.075, hspace=0.12)
    fig.patch.set_facecolor("white")
    colors = ramp_for(len(series)) if len(series) > 1 else [SERIES]
    x_max = max(p["i_ma"] for _, pts, _ in series for p in pts)
    bold = None
    for ax, (key, _, _, ylabel) in zip(axes, QUANTITIES):
        ax.grid(True, which="major", color="#e6e6e6", lw=0.8)
        ax.set_axisbelow(True)
        all_y = []
        for k, ((label, pts, _), c) in enumerate(zip(series, colors)):
            pp = [p for p in pts if p.get(key) is not None]
            all_y += [p[key] for p in pp]
            mk = MARKERS[k % len(MARKERS)]
            filled = len(series) == 1 or k == 0
            ax.plot([p["i_ma"] for p in pp], [p[key] for p in pp], "-" + mk, lw=1.2,
                    ms=5, color=c, mfc=c if filled else "none", mec=c, mew=1.1,
                    zorder=4 + k)
        span = (max(all_y) - min(all_y)) if all_y else 1
        ax.yaxis.set_major_formatter(_tick_format(span))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
        ax.set_ylim(min(all_y) - 0.08 * span, max(all_y) + 0.08 * span)
        axis_labels(ax, "", ylabel)
    axes[-1].xaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    axes[-1].set_xlim(-0.02 * x_max, 1.03 * x_max)
    axis_labels(axes[-1], r"Load current $\mathbf{I_{LOAD}}$ (mA)",
                QUANTITIES[-1][3])
    fig.align_ylabels(axes)

    src_txt = "ADS1220 readings, mean per load" if kind == "psrr" else "ADS1220 readings"
    title_block(axes[0], "LDO voltages vs load current",
                rf"$V_{{\mathrm{{IN}}}}$ = 1.8V, {src_txt}")
    entries, names = [], []
    for k, ((label, _, _), c) in enumerate(zip(series, colors)):
        mk = MARKERS[k % len(MARKERS)]
        filled = len(series) == 1 or k == 0
        entries.append(Line2D([], [], color=c, lw=1.2, marker=mk, ms=5,
                              mfc=c if filled else "none", mec=c, mew=1.1))
        names.append(label if len(series) > 1 else "measured")
    legend_box(axes[0], entries, names, loc="upper right")
    srcs = [os.path.basename(s) for _, _, s in series]
    fig.text(0.01, 0.005, "source: " + ", ".join(srcs), fontsize=7, color=TEXT_2)
    save_figure(fig, "load_regulation_all", out_dir, show, tight=False)


def plot(series, kind, out_dir, show):
    """Draw the V_OUT, V_BGR and V_OTA figures, plus all three on one graph. Returns [(label, a, b, r2, reg_pts)]
    for the terminal table (fit to regulating points only; not drawn)."""
    fits = []
    for label, pts, _ in series:
        reg = [p for p in pts if p["reg"]]
        a, b, r2 = linear_fit([p["i_ma"] for p in reg], [p["vout"] for p in reg])
        fits.append((label, a, b, r2, reg))
    for key, name, title, ylabel in QUANTITIES:
        plot_quantity(series, kind, key, name, title, ylabel, out_dir, show)
    plot_all(series, kind, out_dir, show)
    return fits


def table(label, pts, a, b, r2):
    v0 = pts[0]["vout"]
    plain = (label.replace("$C_{\\mathrm{OUT}}$", "C_OUT")
             .replace("$\\mathrm{\\mu}$", "u"))
    print(f"\n== {plain}")
    print(f"{'I_LOAD (mA)':>11} {'VOUT (V)':>9} {'dVOUT (mV)':>10} {'fit (V)':>9} "
          f"{'resid (mV)':>10} {'V_BGR (V)':>9} {'n':>4}")
    for p in pts:
        fit = a + b * p["i_ma"]
        vb = f"{p['vbgr']:9.4f}" if p["vbgr"] is not None else f"{'-':>9}"
        print(f"{p['i_ma']:11.3f} {p['vout']:9.4f} {1e3 * (p['vout'] - v0):10.1f} {fit:9.4f} "
              f"{1e3 * (p['vout'] - fit):10.2f} {vb} {p['n']:4d}")
    dv = pts[-1]["vout"] - v0
    di = pts[-1]["i_ma"] - pts[0]["i_ma"]
    print(f"Load regulation (fit slope): {b * 1e3:.3f} mV/mA  (R_OUT ~ {abs(b) * 1e3:.3f} ohm), "
          f"R^2 = {r2:.4f}")
    print(f"Total change {pts[0]['i_ma']:.2f} -> {pts[-1]['i_ma']:.2f} mA: "
          f"{dv * 1e3:.1f} mV ({100 * dv / v0:.2f} % of {v0:.3f} V), "
          f"{100 * dv / v0 / di:.3f} %/mA")


def main():
    ap = argparse.ArgumentParser(description="Plot LDO load regulation (VOUT vs I_LOAD).")
    ap.add_argument("csv", nargs="*",
                    help="one or more loadreg_*.csv (Pico sweep) or a psrr_*.csv; default: every "
                         "loadreg_*.csv in this folder, else the newest psrr_*.csv")
    ap.add_argument("--out", default=PLOTS_DIR, help="output folder")
    ap.add_argument("--show", action="store_true", help="open a plot window too")
    ap.add_argument("--regulating-only", action="store_true",
                    help="leave out rows marked regulating=False (no load, dropout) entirely, "
                         "zooming in on the regulating range")
    add_style_args(ap)
    args = ap.parse_args()

    srcs = args.csv or sorted(glob.glob(os.path.join(HERE, "loadreg_*.csv")))
    if not srcs:
        p = newest("psrr_*.csv")
        srcs = [p] if p else []
    if not srcs:
        raise SystemExit("No loadreg_*.csv or psrr_*.csv found; pass a CSV.")
    apply_style(args.show, ieee=args.ieee)

    loaded = []
    kinds = set()
    for src in srcs:
        kind, pts = load_points(src, regulating_only=args.regulating_only)
        if sum(p["reg"] for p in pts) < 2:
            raise SystemExit(f"{src}: need at least 2 regulating load points.")
        cap, label = series_label(src)
        loaded.append((cap if cap is not None else float("inf"), label, pts, src))
        kinds.add(kind)
        print(f"Using {os.path.basename(src)} ({kind}, {len(pts)} load points)")
    # order series by capacitance, small -> large (light -> dark)
    loaded.sort(key=lambda t: t[0])
    series = [(label, pts, src) for _, label, pts, src in loaded]
    fits = plot(series, kinds.pop() if len(kinds) == 1 else "loadbank", args.out, args.show)
    for label, a, b, r2, pts in fits:
        table(label, pts, a, b, r2)


if __name__ == "__main__":
    main()
