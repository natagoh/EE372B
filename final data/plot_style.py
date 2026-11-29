"""
Shared plotting style for the EE372B LDO "final data" plots.

    from plot_style import (apply_style, title_block, legend_box, save_figure,
                            source_note, ramp_for, newest, SERIES, TEXT, TEXT_2)

Style: Helvetica everywhere (Bold for titles and axis labels), black axes and
ticks, light grid, bold centred title with a grey centred subtitle, one framed
legend box inside the plot, white background, PNG + PDF output.
"""

import glob
import os
import tempfile

import matplotlib
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.font_manager import FontProperties

HERE = os.path.dirname(os.path.abspath(__file__))
PLOTS_DIR = os.path.join(HERE, "plots")

TEXT = "#191919"       # titles, legend text
TEXT_2 = "#666666"     # subtitle, source note
GRID = "#e6e6e6"

# Ordinal one-hue ramp (light -> dark) for ordered series such as load current.
# Checked on white: lightness strictly decreasing, adjacent OKLab dE >= 8.3 (x100),
# lightest step 2.06:1 contrast (ordinal floor 2:1).
RAMP = ["#84b9f3", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
SERIES = "#2370cd"     # colour for a single-series plot (middle of the ramp)
FIT = "#666666"        # reference / fit lines


def ramp_for(n):
    """n colours from RAMP, spread over its full range, in order (light -> dark)."""
    if n == 1:
        return [SERIES]
    return [RAMP[round(i * (len(RAMP) - 1) / (n - 1))] for i in range(n)]


_BOLD = None


def helvetica_bold():
    """FontProperties for Helvetica Bold.

    matplotlib only indexes the first face of /System/Library/Fonts/Helvetica.ttc
    (Regular), so Bold (face 1) is extracted to a temp folder at run time and
    registered. Nothing is copied into this project. Falls back to the default
    bold if fontTools or the system font is missing."""
    global _BOLD
    if _BOLD is not None:
        return _BOLD
    ttc = "/System/Library/Fonts/Helvetica.ttc"
    out = os.path.join(tempfile.gettempdir(), "ee372b_plot_fonts", "Helvetica-Bold.ttf")
    try:
        if not os.path.exists(out):
            from fontTools.ttLib import TTCollection
            os.makedirs(os.path.dirname(out), exist_ok=True)
            TTCollection(ttc).fonts[1].save(out)
        font_manager.fontManager.addfont(out)
        _BOLD = FontProperties(fname=out)
    except Exception as e:
        print(f"(Helvetica Bold unavailable: {e}; using default bold)")
        _BOLD = FontProperties(family="Helvetica", weight="bold")
    return _BOLD


def apply_style(show=False):
    """Set the shared rcParams. Call before creating any figure."""
    if not show:
        matplotlib.use("Agg")
    helvetica_bold()   # registers the Bold face so mathtext bold can find it too
    plt.rcParams.update({
        "font.family": "Helvetica", "font.size": 10,
        # math text ($V_{\mathrm{OUT}}$) in Helvetica too, so it matches the labels
        "mathtext.fontset": "custom", "mathtext.rm": "Helvetica",
        "mathtext.it": "Helvetica:italic", "mathtext.bf": "Helvetica:bold",
        # axes, ticks and tick numbers in black
        "axes.edgecolor": "black", "axes.labelcolor": "black", "axes.linewidth": 0.9,
        "xtick.color": "black", "ytick.color": "black",
        "xtick.labelcolor": "black", "ytick.labelcolor": "black",
        "text.color": TEXT,
        "axes.spines.top": False, "axes.spines.right": False,
    })


def new_figure(figsize=(7, 4.8)):
    fig, ax = plt.subplots(figsize=figsize, dpi=150)
    fig.patch.set_facecolor("white")
    ax.grid(True, which="major", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    return fig, ax


def axis_labels(ax, xlabel, ylabel):
    """Bold Helvetica axis titles (mathtext like $V_{\\mathrm{OUT}}$ allowed)."""
    bold = helvetica_bold()
    ax.set_xlabel(xlabel, fontproperties=bold, fontsize=10.5)
    ax.set_ylabel(ylabel, fontproperties=bold, fontsize=10.5)


def title_block(ax, title, subtitle=None):
    """Bold centred title with an optional grey centred subtitle under it."""
    ax.set_title(title, loc="center", fontproperties=helvetica_bold(), fontsize=13,
                 color=TEXT, pad=18 if subtitle else 8)
    if subtitle:
        ax.text(0.5, 1.02, subtitle, ha="center", transform=ax.transAxes,
                fontsize=8.5, color=TEXT_2)


def legend_box(ax, handles, labels, loc="lower right", **kw):
    """One framed legend box inside the plot (square corners, black edge).
    Extra keyword args (e.g. bbox_to_anchor) go to ax.legend."""
    leg = ax.legend(handles, labels, loc=loc, frameon=True, fancybox=False,
                    fontsize=8, handlelength=2.6, borderpad=0.6, labelspacing=0.45,
                    framealpha=1.0, **kw)
    leg.get_frame().set_edgecolor("black")
    leg.get_frame().set_linewidth(0.6)
    return leg


def source_note(fig, src):
    fig.text(0.01, 0.01, f"source: {os.path.basename(src)}", fontsize=7, color=TEXT_2)


def save_figure(fig, name, out_dir=PLOTS_DIR, show=False, tight=True):
    """Save PNG + PDF. tight=False keeps margins the caller set (multi-panel figures)."""
    if tight:
        fig.tight_layout()
    os.makedirs(out_dir, exist_ok=True)
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(out_dir, f"{name}.{ext}"), dpi=200, facecolor="white")
    print(f"Saved {os.path.join(out_dir, name + '.png')} and .pdf")
    if show:
        plt.show()


def tick_format(span):
    """Tick formatter with enough decimals to tell ticks apart for this y-span."""
    d = 2 if span > 0.1 else 3 if span > 0.01 else 4 if span > 0.001 else 5
    return lambda v, _: f"{v:.{d}f}"


MARKERS = ["o", "s", "^", "D", "v"]


def newest(pattern):
    """Newest file in this folder matching pattern (e.g. 'psrr_*.csv'), or None."""
    cands = sorted(glob.glob(os.path.join(HERE, pattern)), key=os.path.getmtime)
    return cands[-1] if cands else None
