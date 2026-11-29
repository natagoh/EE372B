#!/usr/bin/env python3
"""
Build LDO_results.pptx from the PNGs in plots/ (run the plot_*.py scripts first).
The .pptx imports directly into Google Slides (Drive > upload, or File > Import slides).

    pip install python-pptx      # once (or use any venv that has it)
    python build_slides.py

Numbers on the slides are the ones printed by the plot scripts for the data in this
folder; update NUMBERS-style text below if the data changes.
"""

import os

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
PLOTS = os.path.join(HERE, "plots")
OUT = os.path.join(HERE, "LDO_results.pptx")

FONT = "Arial"
NAVY = RGBColor(0x0E, 0x3D, 0x7E)      # darkest step of the plots' blue ramp
NAVY_2 = RGBColor(0x17, 0x57, 0xAC)    # card fill on the dark slides
BLUE = RGBColor(0x23, 0x70, 0xCD)      # the plots' series colour
ICE = RGBColor(0xCA, 0xDC, 0xFC)
INK = RGBColor(0x19, 0x19, 0x19)
GREY = RGBColor(0x66, 0x66, 0x66)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

W, H = 13.333, 7.5
M = 0.5                                  # outer margin (in)


import re

UNIT_RE = re.compile(r"(\d|%) (mA|mV/mA|mV/V|mV|V|Ω|dB|ms|kHz|MHz|µF|nF|µs|%)(?=\W|$)")
# V_OUT / VOUT style names -> base letter + subscript run
SUB_RE = re.compile(r"\b([VRCI])_?(OUT|BGR|OTA|IN|LOAD)\b")


def _pieces(t):
    """Split text into (text, is_subscript) pieces and glue numbers to their units."""
    t = UNIT_RE.sub(lambda m: f"{m.group(1)}\u00a0{m.group(2)}", t)
    out, pos = [], 0
    for m in SUB_RE.finditer(t):
        out.append((t[pos:m.start()] + m.group(1), False))
        out.append((m.group(2), True))
        pos = m.end()
    out.append((t[pos:], False))
    return [p for p in out if p[0]]


def text(slide, x, y, w, h, runs, size=14, color=INK, bold=False, align=PP_ALIGN.LEFT,
         anchor=MSO_ANCHOR.TOP, spacing_after=0):
    """Text box. runs: str, or list of paragraphs; each paragraph a str or
    list of (text, {size, color, bold, italic}) runs."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, side, 0)
    paras = runs if isinstance(runs, list) else [runs]
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(spacing_after)
        for t, opt in ([(para, {})] if isinstance(para, str) else para):
            for piece, sub in _pieces(t):
                r = p.add_run()
                r.text = piece
                f = r.font
                f.name = FONT
                f.size = Pt(opt.get("size", size))
                f.bold = opt.get("bold", bold)
                f.italic = opt.get("italic", False)
                f.color.rgb = opt.get("color", color)
                if sub:
                    f._element.set("baseline", "-25000")   # subscript
    return tb


def background(slide, rgb):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = rgb


def picture(slide, name, x, y, max_w, max_h, align="left"):
    """Insert plots/<name>.png scaled to fit max_w x max_h (in), keeping aspect."""
    path = os.path.join(PLOTS, f"{name}.png")
    iw, ih = Image.open(path).size
    s = min(max_w / iw, max_h / ih)
    w, h = iw * s, ih * s
    if align == "center":
        x += (max_w - w) / 2
    pic = slide.shapes.add_picture(path, Inches(x), Inches(y), Inches(w), Inches(h))
    return pic, w, h


def header(slide, section, title):
    text(slide, M, 0.42, W - 2 * M, 0.3, section.upper(), size=12, color=BLUE, bold=True)
    text(slide, M, 0.72, W - 2 * M, 0.7, title, size=30, color=INK, bold=True)


def stat(slide, x, y, w, value, label, value_size=34):
    text(slide, x, y, w, 0.6, value, size=value_size, color=NAVY, bold=True)
    text(slide, x, y + 0.62, w, 0.7, label, size=13, color=GREY)


def note_box(slide, x, y, w, h, paragraphs):
    text(slide, x, y, w, h, paragraphs, size=14, color=INK, spacing_after=6)


def content_slide(prs, section, title, image, stats, takeaway, notes, landscape=True):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    header(s, section, title)
    top = 1.55
    if landscape:
        _, pw, _ = picture(s, image, M, top, 8.3, H - top - 0.4)
    else:
        _, pw, _ = picture(s, image, M, top - 0.1, 7.0, H - top - 0.25)
    cx = M + pw + 0.45
    cw = W - M - cx
    y = top + 0.05
    for value, label in stats:
        stat(s, cx, y, cw, value, label)
        y += 1.45
    note_box(s, cx, y + 0.05, cw, H - y - 0.5, takeaway)
    s.notes_slide.notes_text_frame.text = notes
    return s


def build():
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)

    # 1 title -------------------------------------------------------------------------
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, NAVY)
    text(s, 0.9, 2.45, 11.5, 1.0, "EE372B LDO characterization", size=44, color=WHITE, bold=True)
    text(s, 0.9, 3.55, 11.5, 0.6,
         "Load and line regulation, load and line transients, PSRR", size=20, color=ICE)
    text(s, 0.9, 4.25, 11.5, 0.5, "Bench measurements · November 2026", size=14, color=ICE)
    s.notes_slide.notes_text_frame.text = (
        "Custom LDO on the EE372B testbench. Load set by the Pico load bank, readings from the "
        "on-board ADS1220, transients from the Agilent 54624A scope, PSRR with the 33220A + "
        "HP 8591E spectrum analyzer.")

    # 2 summary ----------------------------------------------------------------------
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, NAVY)
    text(s, M, 0.5, W - 2 * M, 0.7, "Results at a glance", size=34, color=WHITE, bold=True)
    cards = [
        ("1.40 mV/mA", "Load regulation", "R_OUT ≈ 1.40 Ω, −33 mV from 1.2 to 24.9 mA"),
        ("38 mV/V", "Line regulation", "VIN 1.6–1.8 V; set by the bandgap reference"),
        ("0.32 V", "Dropout", "1 % VOUT drop at VIN ≈ 1.52 V; bandgap headroom limited"),
        ("+129 / −150 mV", "Line transient", "for a 97 mV, 0.7 ms VIN step"),
        ("≥ +580 mV", "Load transient (10 µF)", "release ~20 → 1.2 mA; rings, settles in ~30 ms"),
        ("24–35 dB", "PSRR at 10 kHz", "falls with load; ≥ 45–60 dB lower bound above 300 kHz"),
    ]
    cw, ch, gx, gy = 3.9, 2.35, 0.27, 0.3
    x0, y0 = M + 0.03, 1.55
    for i, (big, label, detail) in enumerate(cards):
        x = x0 + (i % 3) * (cw + gx)
        y = y0 + (i // 3) * (ch + gy)
        box = s.shapes.add_shape(1, Inches(x), Inches(y), Inches(cw), Inches(ch))
        box.fill.solid()
        box.fill.fore_color.rgb = NAVY_2
        box.line.fill.background()
        box.shadow.inherit = False
        text(s, x + 0.3, y + 0.28, cw - 0.6, 0.7, big, size=30, color=WHITE, bold=True)
        text(s, x + 0.3, y + 1.0, cw - 0.6, 0.4, label, size=16, color=WHITE, bold=True)
        text(s, x + 0.3, y + 1.42, cw - 0.6, 0.8, detail, size=13, color=ICE)
    s.notes_slide.notes_text_frame.text = (
        "All numbers come from the plot scripts in final data/. Transient peaks are lower bounds "
        "where the scope's vertical range clipped them. PSRR above ~300 kHz is noise-floor limited "
        "(lower bound).")

    # 3-6 load regulation --------------------------------------------------------------
    content_slide(
        prs, "Load regulation", "VOUT droops 1.40 mV per mA of load", "load_regulation",
        [("1.40 mV/mA", "slope over the regulating range (R_OUT ≈ 1.40 Ω)"),
         ("−33 mV", "1.22 → 24.9 mA (−2.7 %), identical for all three C_OUT")],
        ["Regulates from 1.2 to 25 mA (load codes 1–15).",
         "Above ~35 mA the LDO hits dropout / current limit and VOUT collapses.",
         "At no load VOUT floats up to 1.41 V: nothing sinks the pass device's leakage."],
        "VIN = 1.8 V. Pico load bank codes 0-31, ADS1220 readings, C_OUT = 1 nF, 100 nF, 10 uF "
        "(Nov 21). Load currents use the corrected branch values (bit 3 = 125 ohm); codes 8-11 "
        "repeat 4-7 and 24-31 repeat 16-23.")

    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    header(s, "Load regulation", "The OTA drives harder with load; the reference stays put")
    pw = (W - 2 * M - 0.4) / 2
    _, _, ph = picture(s, "load_regulation_vbgr", M, 1.6, pw, 4.3)
    picture(s, "load_regulation_vota", M + pw + 0.4, 1.6, pw, 4.3)
    cap_y = 1.6 + ph + 0.2
    text(s, M, cap_y, pw, 1.1,
         [[("V_BGR: ", {"bold": True}), ("changes by only ~0.17 mV across the whole sweep "
           "(0.014 %), near the ADC's noise.", {})]], size=14)
    text(s, M + pw + 0.4, cap_y, pw, 1.1,
         [[("V_OTA: ", {"bold": True}), ("falls 1.23 → 0.52 V from 1.2 to 25 mA, then pins "
           "near 0 V above 35 mA, where VOUT collapses.", {})]], size=14)
    s.notes_slide.notes_text_frame.text = (
        "V_BGR y-axis is stretched to 5 decimals; the zig-zag above 35 mA is codes with nearly "
        "the same current. V_OTA near VIN at no load = pass device off.")

    content_slide(
        prs, "Load regulation", "All three voltages against load", "load_regulation_all",
        [("~35 mA", "load where V_OTA runs out of drive and VOUT collapses"),
         ("0.17 mV", "total V_BGR variation over 0–39 mA")],
        ["Stacked on one load axis: VOUT tracks the reference until the OTA output reaches "
         "0 V, then the LDO can no longer supply the load.",
         "C_OUT has no effect on any DC level."],
        "Same data as the previous two slides, panels share the load-current axis, each with "
        "its own y-scale.", landscape=False)

    # 7-8 line regulation --------------------------------------------------------------
    content_slide(
        prs, "Line regulation", "38 mV/V line regulation, 0.32 V dropout", "line_regulation",
        [("38 mV/V", "dVOUT/dVIN over VIN 1.6–1.8 V (both loads)"),
         ("0.32–0.33 V", "dropout at 1 % VOUT drop (VIN ≈ 1.52 V)")],
        ["Swept VIN 1.8 → 1.0 V at 1.22 mA and 10.86 mA.",
         "The '20 mA' runs were really 10.86 mA (code 9 under the corrected load mapping)."],
        "dropout_sweep CSVs, Nov 21. VIN is the supply set-point (not measured at the pin). "
        "The 10.86 mA load was identified by matching V_OTA to code 9 of the same-day load "
        "sweep to 0.1 mV.")

    content_slide(
        prs, "Line regulation", "The bandgap sets both line regulation and dropout",
        "line_regulation_all",
        [("38.5 mV/V", "V_BGR's own sensitivity to VIN (1.6–1.8 V)"),
         ("constant", "VOUT − V_BGR: −2.8 mV at 1.22 mA, −16.7 mV at 10.86 mA")],
        ["The loop keeps VOUT locked to the reference all the way down.",
         "Below ~1.5 V the reference itself sags and VOUT follows, while V_OTA still "
         "has drive left: the limit is bandgap headroom, not the pass device."],
        "VOUT - V_BGR is the same at VIN = 1.8 V and 1.4 V for each load.", landscape=False)

    # 9-11 load transient -------------------------------------------------------------
    content_slide(
        prs, "Load transient", "Load release: ≥ +580 mV overshoot, ~30 ms to settle",
        "load_transient",
        [("≥ +580 mV", "overshoot (clipped by the scope at 1.77 V)"),
         ("0.98 V", "undershoot 17 ms after the step, then ringing")],
        ["C_OUT = 10 µF, load ~20 → 1.2 mA, 25 µs/sample.",
         "VOUT sits near VIN for ~8 ms before the loop pulls it back: a slow loop."],
        "load_trans_10uF.csv, ch2 = VOUT (ch1 unconnected). Load currents inferred from the "
        "VOUT levels (1.189 V / 1.220 V). Peaks above 1.77 V were clipped by the scope's "
        "vertical range.")

    content_slide(
        prs, "Load transient", "More output capacitance rings after load release",
        "load_step_cout_overlay",
        [("< 0.35 V", "dip when load turns on, the same for every C_OUT"),
         ("10–11 µF", "ring after release; 1 nF–1 µF settle cleanly")],
        ["Load toggled ~1.2 ↔ ~20 mA every 100 ms.",
         "Ringing with large C_OUT suggests reduced phase margin."],
        "load_step_<C>.csv, 500 us/sample, five separate captures aligned on their first "
        "load-on edge. Both extremes are clipped by the scope range (0.35 V / 1.77 V).")

    content_slide(
        prs, "Load transient", "Load steps for each output capacitance", "load_step_cout",
        [("±31 mV", "DC step between load levels, every C_OUT"),
         ("15–30 ms", "recovery after each edge")],
        ["Same captures as the overlay, one panel per C_OUT on a shared scale.",
         "Only 10 µF and 11 µF ring after the load is released."],
        "Light load 1.219 V, heavy load 1.188 V in all five runs. Each capture shifted so its "
        "first load-on edge is at t = 0.")

    # 12 line transient ---------------------------------------------------------------
    content_slide(
        prs, "Line transient", "A 97 mV VIN step gives +129 / −150 mV at VOUT",
        "line_transient",
        [("+129 / −150 mV", "VOUT overshoot / undershoot on the rising / falling VIN edge"),
         ("39 mV/V", "settled VOUT shift during the pulse, matching line regulation")],
        ["VIN 1.57 → 1.67 V, 0.7 ms rise; recovery ~3–4 ms.",
         "The overshoot exceeds the input step: the fast edge couples through before the "
         "loop responds."],
        "line_tran_vin / line_tran_vout are separate captures, aligned on the rising edge "
        "(VIN pulse 20.02 ms vs VOUT spike-to-dip 20.10 ms). 100 us/sample. Load current not "
        "recorded.", landscape=False)

    # 13 PSRR -------------------------------------------------------------------------
    content_slide(
        prs, "PSRR", "PSRR rises with frequency and falls with load", "psrr",
        [("24–35 dB", "at 10 kHz (19 mA → 1.2 mA)"),
         ("≥ 45–60 dB", "above 300 kHz (lower bound, VOUT at noise floor)")],
        ["~20 dB/decade rise from 10 to 70 kHz: output-capacitor filtering, loop "
         "bandwidth below 10 kHz.",
         "Triangles: lower bounds (noise floor or bench interference at ~76 kHz harmonics)."],
        "100 mVpp ripple on 1.8 V, 50 points/decade, VIN ripple on scope CH1, VOUT on the "
        "HP 8591E (300 Hz RBW). Spot values (dB) 10k/50k/100k: 1.22 mA 35.2/47.9/>=46.0, "
        "19.04 mA 24.5/37.1/43.4.")

    prs.save(OUT)
    print(f"Saved {OUT} ({len(prs.slides)} slides)")


if __name__ == "__main__":
    build()
