#!/usr/bin/env python3
"""
PSRR sweep for the EE372 LDO: 33220A generator + RS-232 scope (VIN) +
HP 8591E spectrum analyzer (VOUT).

What PSRR is
------------
Put a small sine "ripple" on top of the DC input (1.8 V DC + 50 mV peak from
the 33220A) and see how much of it leaks through to VOUT:

    PSRR(f) [dB] = 20*log10( Vin_ripple(f) / Vout_ripple(f) )

Both amplitudes are measured at the LDO pins at the same frequency. VIN is
measured rather than assumed because the generator's 50 ohm output plus the
board's input capacitor shrink the real VIN ripple as f rises.

What measures what
------------------
  * Scope CH1 = VIN pin, AC coupled. A sine at the known frequency is
    least-squares fitted to the capture, which pulls the amplitude out of
    noise far below one LSB.
  * Pico ADS1220 (optional, --pico-port): DC VOUT, V_BGR, V_OTA at every
    point, plus the load bank for --loads sweeps.
  * HP 8591E = VOUT, through a DC block. Peak at f in a 5 kHz span, 300 Hz RBW
    (per the EE372B handout: smallest RBW = lowest noise floor).

Before sweeping (front panel, per the handout): let the analyzer warm up
30 min, then connect CAL OUT -> INPUT and run CAL FREQ & AMP, wait for
CAL: DONE, press CAL STORE. You should see -20 dBm at 300 MHz.

Frequency range: the 8591E only works from 9 kHz, and below ~20 kHz its 0 Hz
LO feedthrough masks small signals, so the default sweep is 20 kHz - 1 MHz.

Wiring
------
  33220A output  -> LDO VIN (instead of the bench supply)
  Scope CH1      -> VIN pin
  8591E RF input -> VOUT through a DC-blocking capacitor (>= 1 uF film or
                    ceramic, or a commercial DC block). NEVER put the DC into
                    the analyzer input.

  If the generator drives VIN directly, its 50 ohm source drops DC under load
  (~50 mV per mA). With a buffer between generator and VIN that drop goes
  away, but the buffer must be able to source the full load current.
  Check DC VIN at the pin with a DMM at the highest load.

Examples:
  python psrr_sweep.py --scope-port /dev/cu.usbserial-ABB83W3S
  python psrr_sweep.py --scope-port /dev/cu.usbserial-ABB83W3S --fstart 20e3 --fstop 100e3
"""

import argparse
import csv
import math
import re
import sys
import time
from datetime import datetime

import numpy as np
import pyvisa
import serial

from control_fgen_33220a import find_33220a
from read_scope import query_text, read_block, send
from read_spectrum_gpib import HPSA

SCALES = [s * 10.0 ** e for e in range(-3, 2) for s in (1, 2, 5)]  # 1 mV .. 50 V/div


# ---------------------------------------------------------------- scope CH1 = VIN

def scope_setup(ser, points):
    send(ser, ":CHANnel1:DISPlay ON")
    send(ser, ":CHANnel1:COUPling AC")
    send(ser, ":CHANnel1:OFFSet 0")
    send(ser, ":ACQuire:TYPE NORMal")
    send(ser, ":TRIGger:MODE EDGE")
    send(ser, ":TRIGger:EDGE:SOURce CHANnel1")
    send(ser, ":TRIGger:EDGE:LEVel 0")
    send(ser, ":TRIGger:SWEep AUTO")
    send(ser, ":WAVeform:SOURce CHANnel1")
    send(ser, ":WAVeform:FORMat BYTE")
    send(ser, f":WAVeform:POINts {points}")
    query_text(ser, "*OPC?")


def scope_read_raw(ser):
    pre = query_text(ser, ":WAVeform:PREamble?").split(",")
    if len(pre) < 10:
        raise RuntimeError(f"Bad scope preamble: {pre}")
    xinc, xorg, xref = float(pre[4]), float(pre[5]), float(pre[6])
    yinc, yorg, yref = float(pre[7]), float(pre[8]), float(pre[9])
    send(ser, ":WAVeform:DATA?")
    raw = np.frombuffer(read_block(ser), dtype=np.uint8).astype(float)
    t = (np.arange(len(raw)) - xref) * xinc + xorg
    v = (raw - yref) * yinc + yorg
    clipped = np.mean((raw <= 1) | (raw >= 254)) > 0.002
    return t, v, clipped


def sine_fit(t, v, f):
    """Least-squares fit of a*sin + b*cos + c at known f. Returns Vpk."""
    w = 2 * np.pi * f
    A = np.column_stack([np.sin(w * t), np.cos(w * t), np.ones_like(t)])
    (a, b, _), *_ = np.linalg.lstsq(A, v, rcond=None)
    return math.hypot(a, b)


def pick_scale(vpk, divs=6.0):
    """Smallest 1-2-5 V/div that fits 2*vpk in ~`divs` divisions."""
    need = 2 * vpk / divs
    for s in SCALES:
        if s >= need:
            return s
    return SCALES[-1]


def scope_measure_vin(ser, f, scale, cycles, max_tries=5):
    """Autorange CH1 and return (VIN ripple Vpk, V/div used)."""
    send(ser, f":TIMebase:RANGe {cycles / f:.6g}")
    vpk = 0.0
    for _ in range(max_tries):
        send(ser, f":CHANnel1:SCALe {scale:.6g}")
        send(ser, ":DIGitize CHANnel1")
        query_text(ser, "*OPC?")
        t, v, clipped = scope_read_raw(ser)
        vpk = sine_fit(t, v, f)
        if clipped:
            idx = SCALES.index(scale) if scale in SCALES else 0
            scale = SCALES[min(idx + 2, len(SCALES) - 1)]
            continue
        best = pick_scale(vpk)
        if best < scale / 2.1:   # signal under ~1.5 div: zoom in
            scale = best
            continue
        break
    return vpk, scale


# ---------------------------------------------------------------- analyzer = VOUT

def dbm_to_vpk(dbm, r=50.0):
    return math.sqrt(2 * r * 10 ** (dbm / 10) / 1000)


def sa_setup(sa, rbw):
    # Set everything explicitly so leftover front-panel state cannot leak in
    sa.w("INZ 50")           # 50 ohm input (dBm -> V conversion assumes this)
    sa.w("LG 10DB")          # log scale, 10 dB/div -> screen bottom = RL - 80 dB
    sa.w("VAVG OFF")
    sa.w("DET POS")
    sa.w("AT AUTO")          # 8591E keeps >= 10 dB in auto: protects the mixer
    sa.w("AUNITS DBM")
    sa.w(f"RB {rbw:g}HZ")       # 300 Hz per the handout: lower noise floor
    sa.w(f"VB {rbw / 3:g}HZ")   # video BW below RBW smooths the trace
    sa.w("SNGLS")


def sa_measure(sa, f, span, ref):
    """Peak within +/-1.5 kHz of f and the trace median (noise-floor estimate).
    Raises the reference level if the signal is near the top of the screen."""
    sa.w(f"CF {f:.6g}HZ")
    sa.w(f"SP {span:.6g}HZ")
    for _ in range(4):
        sa.w(f"RL {ref:g}DBM")
        sa.w("TS")
        sa.q("DONE?")
        amps = np.array(sa.trace("A"))
        freqs = np.linspace(f - span / 2, f + span / 2, len(amps))
        peak = float(amps[np.abs(freqs - f) <= 1.5e3].max())
        if peak < ref - 3 or ref >= 20:
            break
        ref += 10
    return peak, float(np.median(amps)), ref


# ---------------------------------------------------------------- main

# ---------------------------------------------------------------- Pico load bank

ROW_RE = re.compile(r"^(\d+),([0-9.]+|inf),(-?[0-9.]+),(-?[0-9.]+),(-?[0-9.]+),(-?[0-9.]+)$")
R_RE = re.compile(r"v_out:\s*(-?[0-9.]+),\s*v_bgr:\s*(-?[0-9.]+),\s*v_ota:\s*(-?[0-9.]+)")


class Pico:
    """Talks to main.py on the Pico: 'i<mA>' sets the load, 'r' reads DC volts."""

    def __init__(self, port):
        try:
            self.ser = serial.Serial(port, 115200, timeout=0.5)
        except serial.SerialException as e:
            sys.exit(f"Can't open Pico port {port}: {e}\n"
                     "If VSCodium/MicroPico is connected to the Pico, disconnect it.")
        time.sleep(0.2)
        self.ser.reset_input_buffer()

    def _lines(self, timeout):
        t0, buf = time.time(), b""
        while time.time() - t0 < timeout:
            buf += self.ser.read(4096)
            *lines, rest = buf.split(b"\n")
            for ln in lines:
                yield ln.decode("utf-8", "replace").strip()
            buf = rest

    def set_load(self, ma):
        self.ser.reset_input_buffer()
        self.ser.write(f"i{ma:g}\n".encode())
        for ln in self._lines(5):
            m = ROW_RE.match(ln)
            if m:
                return int(m.group(1)), float(m.group(2))
        sys.exit(f"Pico did not answer 'i{ma:g}'. Is main.py (with the stdin "
                 "command loop) running? Disconnect VSCodium and press reset.")

    def read(self):
        self.ser.reset_input_buffer()
        self.ser.write(b"r\n")
        for ln in self._lines(5):
            m = R_RE.search(ln)
            if m:
                return tuple(float(x) for x in m.groups())
        raise RuntimeError("Pico did not answer 'r'")

    def close(self):
        self.ser.close()


def regulating(v_out, v_bgr, v_ota, args):
    """Heuristic from the bench data: in regulation VOUT tracks V_BGR (1.148 vs
    1.152 V at 1 mA); in dropout VOUT sags below it and V_OTA rails low
    (0.88 vs 0.955 V, V_OTA 0.05 V at 20 mA)."""
    return (v_bgr - v_out) < args.reg_tol and v_ota > args.ota_min


nan = float("nan")


def recover(fg, sa, ser):
    """After a timeout: clear the GPIB/USB sessions and the scope's serial buffer."""
    for fn in (lambda: sa.inst.clear(), lambda: fg.clear(),
               lambda: ser.reset_input_buffer() if ser else None):
        try:
            fn()
        except Exception:
            pass
    time.sleep(1.0)


# ---------------------------------------------------------------- one PSRR sweep

def baseline_pass(fg, sa, freqs, args, label="", retries=2):
    """VOUT at every f with NO ripple: generator held at plain DC (same offset), so
    anything the analyzer sees at f is interference / pickup / analyzer noise,
    not ripple coming through the LDO. Returns {f: baseline dBm or nan}."""
    fg.write(f"APPLy:DC DEF,DEF,{args.offset}")
    time.sleep(1.0)
    print(f"\n--- Baseline (generator at {args.offset} V DC, no ripple) {label}")
    out, ref = {}, args.sa_ref
    for i, f in enumerate(freqs):
        b = nan
        for attempt in range(retries + 1):
            try:
                b, _, ref = sa_measure(sa, f, args.sa_span, ref)
                break
            except (pyvisa.errors.VisaIOError, ValueError) as e:
                print(f"{f:10.4g}  baseline attempt {attempt + 1} failed: {type(e).__name__}: {e}")
                recover(fg, sa, None)
        out[f] = b
        print(f"   {f:10.4g} Hz  baseline {b:8.2f} dBm" + ("  (bottom of screen)" if b <= ref - 79 else ""),
              end="\n" if (i % 4 == 3 or i == len(freqs) - 1) else "")
    # back to the ripple sine for the main pass
    fg.write(f"APPLy:SINusoid {freqs[0]:.6g},{args.vpp},{args.offset}")
    time.sleep(1.0)
    return out


def correct_for_baseline(s_dbm, b_dbm):
    """Margin S-B and the background-corrected VOUT level.
    > 10 dB : background negligible (< 0.5 dB) -> use S
    3-10 dB : subtract background power        -> corrected
    < 3 dB  : reading is mostly background      -> S is only an upper bound on VOUT"""
    if b_dbm is None or math.isnan(b_dbm):
        return nan, s_dbm, ""
    margin = s_dbm - b_dbm
    if margin > 10:
        return margin, s_dbm, ""
    if margin >= 3:
        corr = 10 * math.log10(10 ** (s_dbm / 10) - 10 ** (b_dbm / 10))
        return margin, corr, f"baseline-corrected ({margin:.1f} dB above background)"
    return margin, s_dbm, (f"within {margin:.1f} dB of no-ripple baseline "
                           "(interference/noise; PSRR is a lower bound)")


def sweep(fg, sa, ser, freqs, args, label="", pico=None, emit=None, retries=2, baseline=None):
    scale = pick_scale(args.vpp / 2)
    ref = args.sa_ref
    rows = []
    dc_hdr = f" {'VOUT dc':>8} {'V_BGR':>8} {'V_OTA':>8}" if pico else ""
    bl_hdr = f" {'base dBm':>9} {'margin':>7} {'PSRRcor':>8}" if baseline else ""
    print(f"{'f (Hz)':>10} {'Vin pk':>10} {'Vout pk':>11} {'Vout dBm':>9} {'PSRR dB':>8}"
          f"{bl_hdr}{dc_hdr}  {label}")
    for f in freqs:
        for attempt in range(retries + 1):
            stage = "generator"
            try:
                fg.write(f"FREQuency {f:.6g}")
                time.sleep(args.settle)
                stage = "scope"
                vin, scale = scope_measure_vin(ser, f, scale, args.cycles)
                stage = "analyzer"
                dbm, floor, ref = sa_measure(sa, f, args.sa_span, ref)
                stage = "pico"
                # DC operating point from the Pico's ADS1220 (DC only - can't see the ripple)
                dc = pico.read() if pico else ("", "", "")
                err = None
                break
            except (pyvisa.errors.VisaIOError, serial.SerialException, RuntimeError,
                    ValueError) as e:
                err = e
                print(f"{f:10.4g}  attempt {attempt + 1} failed at {stage}: {type(e).__name__}: {e}")
                recover(fg, sa, ser)
        b_dbm = baseline.get(f, nan) if baseline else nan
        if err is not None:
            row = [f, nan, nan, nan, nan, nan, scale,
                   f"FAILED after {retries + 1} tries at {stage}: {type(err).__name__}", "", "", "",
                   b_dbm, nan, nan, nan]
            rows.append(row)
            if emit:
                emit(row)
            continue

        vout = dbm_to_vpk(dbm)
        psrr = 20 * math.log10(vin / vout)
        margin, corr_dbm, bnote = correct_for_baseline(dbm, b_dbm)
        psrr_corr = 20 * math.log10(vin / dbm_to_vpk(corr_dbm))
        if dbm <= ref - 79:
            note = "VOUT at bottom of screen (PSRR is a lower bound; lower --sa-ref)"
        elif baseline:
            note = bnote          # baseline replaces the trace-median noise-floor guess
        elif dbm < floor + 6:
            note = "VOUT near noise floor (PSRR is a lower bound)"
        else:
            note = ""
        dc_txt = (f" {dc[0]:8.4f} {dc[1]:8.4f} {dc[2]:8.4f}" if pico else "")
        bl_txt = (f" {b_dbm:9.2f} {margin:7.1f} {psrr_corr:8.1f}" if baseline else "")
        row = [f, vin, vout, dbm, floor, psrr, scale, note, *dc,
               b_dbm, margin, corr_dbm, psrr_corr]
        rows.append(row)
        if emit:
            emit(row)   # written + flushed now, so a crash later can't lose it
        print(f"{f:10.4g} {vin*1e3:8.3f}mV {vout*1e3:9.4f}mV {dbm:9.2f} {psrr:8.1f}"
              f"{bl_txt}{dc_txt}  {note}")
    return rows


# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description="PSRR sweep: 33220A + scope CH1 (VIN) + HP 8591E (VOUT)"
                                            " [+ Pico load bank]")
    p.add_argument("--scope-port", required=True, help="scope RS-232 port")
    p.add_argument("--scope-baud", type=int, default=9600)
    p.add_argument("--points", type=int, default=1000, help="scope points")
    p.add_argument("--cycles", type=float, default=10, help="sine cycles per scope capture")
    p.add_argument("--fgen-addr", help="33220A VISA address (default: auto-find)")
    p.add_argument("--sa-addr", help="8591E VISA address (default: auto-find HP85xx)")
    p.add_argument("--sa-span", type=float, default=5e3, help="analyzer span per point (Hz)")
    p.add_argument("--rbw", type=float, default=300, help="analyzer resolution bandwidth (Hz)")
    p.add_argument("--sa-ref", type=float, default=-40,
                   help="starting reference level (dBm); screen bottom is 80 dB below")
    p.add_argument("--fstart", type=float, default=20e3)
    p.add_argument("--fstop", type=float, default=1e6)
    p.add_argument("--ppd", type=int, default=10, help="points per decade (log spacing)")
    p.add_argument("--offset", type=float, default=1.8, help="DC level (V)")
    p.add_argument("--vpp", type=float, default=0.1, help="ripple, Vpp (0.1 = +/-50 mV)")
    p.add_argument("--settle", type=float, default=0.2, help="settle after freq change (s)")
    # Load sweep (needs the Pico running main.py with the stdin command loop)
    p.add_argument("--pico-port", help="Pico USB serial port, e.g. /dev/cu.usbmodem101")
    p.add_argument("--loads", help="comma-separated load currents in mA, e.g. 1,2,5,10,20 "
                                   "(needs --pico-port)")
    p.add_argument("--load-settle", type=float, default=1.0, help="wait after a load change (s)")
    p.add_argument("--baseline", choices=["per-load", "none"], default="per-load",
                   help="per-load: before each load, measure VOUT at every f with the\n"
                        "generator at plain DC (no ripple) to spot interference (default)")
    p.add_argument("--keep-dropout", action="store_true",
                   help="sweep loads even when the LDO is not regulating (default: skip)")
    p.add_argument("--reg-tol", type=float, default=0.03,
                   help="max V_BGR - VOUT (V) to count as regulating")
    p.add_argument("--ota-min", type=float, default=0.2,
                   help="min V_OTA (V) to count as regulating")
    p.add_argument("--leave-on", action="store_true", help="leave generator output on at the end")
    p.add_argument("--out", help="CSV path (default: psrr_<timestamp>.csv)")
    p.add_argument("--no-plot", action="store_true")
    args = p.parse_args()

    if args.fstart < 9e3:
        sys.exit("VOUT is measured by the HP 8591E, which only works from 9 kHz.\n"
                 "Use --fstart >= 9e3 (20e3 recommended).")
    loads = [None]
    if args.loads:
        if not args.pico_port:
            sys.exit("--loads needs --pico-port (ls /dev/cu.usbmodem*).")
        loads = [float(x) for x in args.loads.split(",") if x.strip()]

    ndec = math.log10(args.fstop / args.fstart)
    freqs = np.logspace(math.log10(args.fstart), math.log10(args.fstop),
                        int(round(ndec * args.ppd)) + 1)
    out = args.out or f"psrr_{datetime.now():%Y%m%d-%H%M%S}.csv"

    pico = Pico(args.pico_port) if args.pico_port else None
    if pico:
        print("Pico     :", "v_out %.4f, v_bgr %.4f, v_ota %.4f V" % pico.read())

    rm = pyvisa.ResourceManager()
    fg_addr = args.fgen_addr or find_33220a(rm)
    if fg_addr is None:
        sys.exit(f"33220A not found. Resources: {rm.list_resources()}")
    sa_addr = args.sa_addr or next((r for r in rm.list_resources() if "HP85" in r.upper()), None)
    if sa_addr is None:
        sys.exit("Spectrum analyzer not found (no HP85xx resource).\n"
                 f"Resources seen: {rm.list_resources()}\n"
                 "Plug in the analyzer's USB-GPIB adapter and check the analyzer is on.")

    fg = rm.open_resource(fg_addr)
    fg.timeout = 5000
    fg.write_termination = fg.read_termination = "\n"
    print("Generator:", fg.query("*IDN?").strip())

    sa_inst = rm.open_resource(sa_addr)
    sa_inst.timeout = 30000
    sa_inst.write_termination = sa_inst.read_termination = "\n"
    sa_inst.clear()
    sa = HPSA(sa_inst)
    print("Analyzer :", sa.ident())
    sa_setup(sa, args.rbw)
    sa.w(f"RL {args.sa_ref:g}DBM")
    print(f"Analyzer RBW {sa.q('RB?')} Hz, VBW {sa.q('VB?')} Hz, "
          f"atten {sa.q('AT?')} dB, ref {args.sa_ref:g} dBm "
          f"(screen bottom {args.sa_ref - 80:g} dBm)")

    try:
        ser = serial.Serial(args.scope_port, args.scope_baud, timeout=15)
    except serial.SerialException:
        from serial.tools.list_ports import comports
        ports = [p.device for p in comports() if "usbserial" in p.device or "usbmodem" in p.device]
        sys.exit(f"Can't open scope port {args.scope_port}.\n"
                 f"USB serial ports present: {ports or 'none - is the scope adapter plugged in?'}")
    time.sleep(0.2)
    ser.reset_input_buffer()
    idn = query_text(ser, "*IDN?")
    print("Scope    :", idn or "(no reply - check port/baud)")
    if not idn:
        ser.close()
        sys.exit("Scope did not answer *IDN?. Check --scope-baud matches the scope's "
                 "RS-232 setting and the cable/handshake.")
    scope_setup(ser, args.points)

    # Generator: high-Z load setting so the offset is the open-circuit DC level
    fg.write("*CLS")
    fg.write("OUTPut:LOAD INFinity")
    fg.write(f"APPLy:SINusoid {freqs[0]:.6g},{args.vpp},{args.offset}")
    fg.write("OUTPut ON")
    print(f"Ripple {args.vpp*1e3:.0f} mVpp on {args.offset} V DC, "
          f"{len(freqs)} points {args.fstart:g} Hz - {args.fstop:g} Hz"
          + (f", loads {loads} mA" if args.loads else "") + "\n")
    time.sleep(1.0)

    # CSV is written point by point (and flushed) so nothing is lost on a crash
    keys = ["target_ma", "code", "r_ohm", "i_ma", "v_out", "v_bgr", "v_ota", "regulating"]
    fh = open(out, "w", newline="")
    w = csv.writer(fh)
    w.writerow([f"# PSRR sweep {datetime.now().isoformat(timespec='seconds')}, "
                f"{args.vpp} Vpp on {args.offset} V, VIN: scope CH1, "
                f"VOUT: HP 8591E RBW {args.rbw:g} Hz"])
    w.writerow(["load_target_ma", "load_code", "load_r_ohm", "load_i_ma", "vout_dc_v",
                "vbgr_dc_v", "vota_dc_v", "regulating",
                "freq_hz", "vin_pk_v", "vout_pk_v", "vout_dbm", "sa_floor_dbm",
                "psrr_db", "ch1_v_per_div", "note",
                "vout_dc_pt_v", "vbgr_dc_pt_v", "vota_dc_pt_v",
                "baseline_dbm", "margin_db", "vout_corr_dbm", "psrr_corr_db"])
    fh.flush()
    n_rows = [0]

    def emitter(info):
        lead = [info[k] for k in keys]
        def emit(row):
            w.writerow(lead + row)
            fh.flush()
            n_rows[0] += 1
        return emit

    print(f"Writing to {out} as it goes")

    # results: list of (load_info dict, rows)
    results = []
    try:
        for ma in loads:
            info = {"target_ma": "", "code": "", "r_ohm": "", "i_ma": "",
                    "v_out": "", "v_bgr": "", "v_ota": "", "regulating": ""}
            label = ""
            if pico:
                if ma is not None:
                    code, r_ohm = pico.set_load(ma)
                    time.sleep(args.load_settle)
                else:
                    code, r_ohm = "", float("inf")
                v_out, v_bgr, v_ota = pico.read()
                i_ma = v_out / r_ohm * 1e3 if r_ohm != float("inf") else 0.0
                reg = regulating(v_out, v_bgr, v_ota, args)
                info = {"target_ma": "" if ma is None else ma, "code": code, "r_ohm": r_ohm,
                        "i_ma": i_ma, "v_out": v_out, "v_bgr": v_bgr, "v_ota": v_ota,
                        "regulating": reg}
                label = f"load {i_ma:.2f} mA"
                print(f"\n=== Load target {ma} mA: code {code}, {r_ohm:g} ohm -> "
                      f"{i_ma:.2f} mA, VOUT {v_out:.4f} V, V_BGR {v_bgr:.4f} V, "
                      f"V_OTA {v_ota:.4f} V -> {'REGULATING' if reg else 'NOT REGULATING'}")
                if not reg and not args.keep_dropout:
                    print("    Skipping: LDO is not regulating - VIN at the pin is probably too "
                          "low (VIN buffer\n    current-limited or sagging under load?). "
                          "Check DC VIN at the pin; use --keep-dropout to sweep anyway.")
                    w.writerow([info[k] for k in keys] + [""] * 7
                               + ["skipped: not regulating"] + [""] * 7)
                    fh.flush()
                    results.append((info, []))
                    continue
            rows = []
            results.append((info, rows))
            base = (baseline_pass(fg, sa, freqs, args, label)
                    if args.baseline == "per-load" else None)
            rows.extend(sweep(fg, sa, ser, freqs, args, label, pico, emitter(info),
                              baseline=base))
    except KeyboardInterrupt:
        print("\nStopped early - data so far is already saved.")
    except Exception as e:
        print(f"\nSweep aborted by {type(e).__name__}: {e}\nData so far is already saved.")
    finally:
        # each cleanup step on its own, so one failure can't skip the others
        steps = [("generator off", lambda: None if args.leave_on else fg.write("OUTPut OFF")),
                 ("analyzer continuous", sa.continuous),
                 ("scope port close", ser.close)]
        if pico:
            if args.loads:
                steps.append(("Pico load -> 1 mA", lambda: pico.set_load(1)))
            steps.append(("Pico port close", pico.close))
        for name, fn in steps:
            try:
                fn()
            except BaseException as e:
                print(f"Cleanup: {name} failed ({type(e).__name__}: {e})")
        if pico and args.loads:
            print("Pico load set back to 1 mA")
        fh.close()
    print(f"\nSaved {n_rows[0]} points to {out}")

    swept = [(info, rows) for info, rows in results if rows]
    if swept and not args.no_plot:
        import matplotlib.pyplot as plt
        for info, rows in swept:
            lbl = f"{info['i_ma']:.2f} mA" if info["i_ma"] != "" else "PSRR"
            ps = [r[14] if args.baseline == "per-load" else r[5] for r in rows]
            line, = plt.semilogx([r[0] for r in rows], ps, "o-",
                                 ms=3, label=lbl)
            lb = [r for r in rows if "lower bound" in r[7]]
            if lb:
                k = 14 if args.baseline == "per-load" else 5
                plt.semilogx([r[0] for r in lb], [r[k] for r in lb], "v", ms=5,
                             color=line.get_color(), mfc="none")
        plt.plot([], [], "kv", mfc="none", label="lower bound (VOUT ~ background)")
        plt.legend()
        plt.xlabel("Frequency (Hz)")
        plt.ylabel("PSRR (dB)" + (", baseline-corrected" if args.baseline == "per-load" else ""))
        plt.title(f"LDO PSRR, {args.vpp*1e3:.0f} mVpp ripple on {args.offset} V")
        plt.grid(True, which="both")
        plt.tight_layout()
        plt.savefig(out.replace(".csv", ".png"), dpi=150)
        plt.show()


if __name__ == "__main__":
    try:
        main()
    except pyvisa.errors.VisaIOError as e:
        sys.exit(f"VISA error: {e}")
