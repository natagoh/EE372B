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


# simulation plots use a red ramp so they never get confused with (blue) lab data
SIM_RAMP = ["#f4a3a3", "#e8625f", "#d63a35", "#b3241f", "#7f1512"]
SIM_SERIES = "#d63a35"


def ramp_for(n, ramp=None):
    """n colours from RAMP (or another ramp), spread over its full range, light -> dark."""
    RAMP_ = ramp or RAMP
    if n == 1:
        return [SIM_SERIES if ramp is SIM_RAMP else SERIES]
    if n <= len(RAMP_):
        return [RAMP_[round(i * (len(RAMP_) - 1) / (n - 1))] for i in range(n)]
    # more series than ramp stops: interpolate, so no two series share a colour
    # (neighbours get close in colour - pair them with distinct markers)
    rgb = [tuple(int(h[k:k + 2], 16) for k in (1, 3, 5)) for h in RAMP_]
    out = []
    for i in range(n):
        pos = i * (len(rgb) - 1) / (n - 1)
        j = min(int(pos), len(rgb) - 2)
        f = pos - j
        c = [round(a + (b - a) * f) for a, b in zip(rgb[j], rgb[j + 1])]
        out.append("#%02x%02x%02x" % tuple(c))
    return out


_BOLD = None
IEEE = False            # set by apply_style(ieee=True): SciencePlots 'science' + 'ieee'
_DECOR = []             # title/subtitle artists, dropped in IEEE mode (captions carry them)


def add_style_args(ap):
    """Add --ieee to a script's argparse (IEEE/SciencePlots version -> plots/ieee/)."""
    ap.add_argument("--ieee", action="store_true",
                    help="IEEE style (SciencePlots science+ieee): column-width figure, serif "
                         "fonts, no title; written to plots/ieee/")


def helvetica_bold():
    """FontProperties for Helvetica Bold.

    matplotlib only indexes the first face of /System/Library/Fonts/Helvetica.ttc
    (Regular), so Bold (face 1) is extracted to a temp folder at run time and
    registered. Nothing is copied into this project. Falls back to the default
    bold if fontTools or the system font is missing."""
    global _BOLD
    if IEEE:
        return FontProperties(family="serif")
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


def apply_style(show=False, ieee=False):
    """Set the shared rcParams. Call before creating any figure.
    ieee=True: SciencePlots 'science' + 'ieee' (+ 'no-latex': labels use unicode such as
    µ, Ω and ‖ that a LaTeX build would reject), Times-like serif text and math."""
    global IEEE
    if not show:
        matplotlib.use("Agg")
    if ieee:
        import scienceplots  # noqa: F401  (registers the styles)
        IEEE = True
        plt.style.use(["science", "ieee", "no-latex"])
        plt.rcParams.update({"font.family": "serif",
                             "font.serif": ["Times New Roman", "Times", "STIXGeneral"],
                             "mathtext.fontset": "stix", "axes.unicode_minus": False})
        return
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
    if IEEE:   # $\mathbf{V_{OUT}}$ -> $V_{\mathrm{OUT}}$ (italic symbol, upright subscript)
        import re
        fix = lambda s: re.sub(r"\\mathbf\{(\w)_\{(\w+)\}\}", r"\1_{\\mathrm{\2}}", s)
        ax.set_xlabel(fix(xlabel))
        ax.set_ylabel(fix(ylabel))
        return
    bold = helvetica_bold()
    ax.set_xlabel(xlabel, fontproperties=bold, fontsize=10.5)
    ax.set_ylabel(ylabel, fontproperties=bold, fontsize=10.5)


def title_block(ax, title, subtitle=None):
    """Bold centred title with an optional grey centred subtitle under it."""
    if IEEE:            # IEEE figures carry title/subtitle in the caption
        return
    ax.set_title(title, loc="center", fontproperties=helvetica_bold(), fontsize=13,
                 color=TEXT, pad=18 if subtitle else 8)
    if subtitle:
        _DECOR.append(ax.text(0.5, 1.02, subtitle, ha="center", transform=ax.transAxes,
                              fontsize=8.5, color=TEXT_2))


def legend_box(ax, handles, labels, loc="lower right", **kw):
    """One framed legend box inside the plot (square corners, black edge).
    Extra keyword args (e.g. bbox_to_anchor) go to ax.legend."""
    if IEEE:
        opts = dict(frameon=True, fancybox=False, framealpha=1.0, fontsize=6,
                    handlelength=1.8, borderpad=0.35, labelspacing=0.25)
        opts.update(kw)              # callers may override, e.g. fontsize=5, ncol=2
        leg = ax.legend(handles, labels, loc=loc, **opts)
        leg.get_frame().set_edgecolor("black")
        leg.get_frame().set_linewidth(0.4)
        return leg
    leg = ax.legend(handles, labels, loc=loc, frameon=True, fancybox=False,
                    fontsize=8, handlelength=2.6, borderpad=0.6, labelspacing=0.45,
                    framealpha=1.0, **kw)
    leg.get_frame().set_edgecolor("black")
    leg.get_frame().set_linewidth(0.6)
    return leg


def source_note(fig, src):
    fig.text(0.01, 0.01, f"source: {os.path.basename(src)}", fontsize=7, color=TEXT_2)


def _to_ieee(fig, width=None):
    """Convert a finished figure to IEEE column format in place: resize to single-column
    (3.5 in) or, for wide multi-panel figures, double-column (7.16 in) width keeping the
    aspect ratio; drop figure-level text (titles, notes, source lines) and subtitles;
    no grid; scale text and line widths to the smaller size."""
    import matplotlib.text as mtext
    from matplotlib.lines import Line2D
    w, h = fig.get_size_inches()
    target = width or (7.16 if w > 8 else 3.5)
    k = target / w
    for t in list(fig.texts) + [d for d in _DECOR if d.figure is fig]:
        t.remove()
    for ax in fig.axes:
        ax.grid(False, which="both")
        if ax.get_title(loc="center"):
            ax.set_title("", loc="center")
    for t in fig.findobj(mtext.Text):
        t.set_fontsize(max(6.0, min(t.get_fontsize() * 0.85, 8.0)))
    for ln in fig.findobj(Line2D):
        ln.set_linewidth(max(0.5, ln.get_linewidth() * max(k, 0.55)))
        if ln.get_markersize():
            ln.set_markersize(max(1.2, ln.get_markersize() * max(k, 0.55) * 0.75))
    fig.set_size_inches(target, h * k)
    fig.tight_layout()


def save_figure(fig, name, out_dir=PLOTS_DIR, show=False, tight=True, ieee_width=None):
    """Save PNG + PDF. tight=False keeps margins the caller set (multi-panel figures).
    In IEEE mode the figure is converted (_to_ieee) and saved under <out_dir>/ieee/."""
    if IEEE:
        _to_ieee(fig, ieee_width)     # ieee_width: e.g. 1.72 in for half-column panels
        out_dir = os.path.join(out_dir, "ieee")
        dpi = 600
    else:
        if tight:
            fig.tight_layout()
        dpi = 200
    os.makedirs(out_dir, exist_ok=True)
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(out_dir, f"{name}.{ext}"), dpi=dpi, facecolor="white")
    print(f"Saved {os.path.join(out_dir, name + '.png')} and .pdf")
    if show:
        plt.show()


def tick_format(span):
    """Tick formatter with enough decimals to tell ticks apart for this y-span."""
    d = 2 if span > 0.1 else 3 if span > 0.01 else 4 if span > 0.001 else 5
    return lambda v, _: f"{v:.{d}f}"


MARKERS = ["o", "s", "^", "D", "v", "P", "X", "h"]


def newest(pattern):
    """Newest file in this folder matching pattern (e.g. 'psrr_*.csv'), or None."""
    cands = sorted(glob.glob(os.path.join(HERE, pattern)), key=os.path.getmtime)
    return cands[-1] if cands else None
