#!/usr/bin/env python3
"""
Capture LDO line transients at several load currents: scope CH1 = VIN, CH2 = VOUT
(one acquisition per load, so VIN and VOUT are time-aligned), Pico sets the load.

    python capture_line_transient.py --scope-port /dev/cu.usbserial-ABB83W3S
    python capture_line_transient.py --scope-port /dev/cu.usbserial-ABB83W3S --codes 1,4,12,15
    python capture_line_transient.py --scope-port ... --fgen --vlow 1.6 --vhigh 1.7

Output: ../final data/line_tran_multiload_<timestamp>.csv (one row per sample:
load_code, r_load_ohm, i_load_mA, vout_dc_v, vbgr_dc_v, vota_dc_v, time_s, vin_v, vout_v),
written after each capture so an interruption keeps what was captured.

VIN step source
---------------
By default the script does NOT touch the step source - leave your generator (or
whatever makes the VIN step) running. With --fgen it programs the 33220A as a
square wave between --vlow and --vhigh at --period (high-Z load setting) and turns
the output OFF at the end. --vhigh is capped at 1.8 V (the LDO input limit).

Scope
-----
Trigger is set to CH1 (VIN) rising edge, NORMAL sweep (waits for a real edge). The
level is re-learnt at EVERY load (default: midway between the CH1 low/high levels
of a quick AUTO capture), because VIN sags with load through the step source's
impedance. The run stops if the VIN step goes above 1.8 V (--allow-vin-over to
override), and flags loads where the VIN low level is below that load's dropout
knee (from the newest multi-load dropout sweep in ../final data). Timebase and vertical scales are left as you set them on the
front panel unless --timebase / --ch1-scale / --ch2-scale are given. Each capture
is checked for clipping (samples at the ADC range ends) - if VOUT clips, the
overshoot is a lower bound; widen CH2's V/div and rerun.

Load codes (corrected branch values, VOUT ~1.2 V):
  1: 1.2 mA  2: 4.9  4: 9.7  6: 14.4  12: 19.1  14: 23.6  15: 24.9
Codes > 15 (31.6 ohm branch, ~38-63 mA) are refused unless --allow-high.
"""

import argparse
import csv
import glob
import math
import os
import sys
import time
from datetime import datetime

import numpy as np
import serial

from capture_load_regulation import MAX_SAFE_CODE, Pico, parse_codes
from read_scope import query_text, read_block, send

HERE = os.path.dirname(os.path.abspath(__file__))
FINAL_DATA = os.path.join(os.path.dirname(HERE), "final data")
VIN_MAX = 1.8


def read_channel(ser, ch, points):
    """(t, v, clipped) for one channel of the current acquisition."""
    send(ser, f":WAVeform:SOURce CHANnel{ch}")
    send(ser, ":WAVeform:FORMat BYTE")
    send(ser, f":WAVeform:POINts {points}")
    pre = query_text(ser, ":WAVeform:PREamble?").split(",")
    if len(pre) < 10:
        raise RuntimeError(f"Bad preamble for CH{ch}: {pre}")
    xinc, xorg, xref = float(pre[4]), float(pre[5]), float(pre[6])
    yinc, yorg, yref = float(pre[7]), float(pre[8]), float(pre[9])
    send(ser, ":WAVeform:DATA?")
    raw = np.frombuffer(read_block(ser), dtype=np.uint8).astype(float)
    t = (np.arange(len(raw)) - xref) * xinc + xorg
    v = (raw - yref) * yinc + yorg
    n_clip = int(np.sum((raw <= 0) | (raw >= 255)))
    return t, v, n_clip


def digitize(ser, points, timeout):
    """Single acquisition of CH1+CH2 with the current trigger setup."""
    old = ser.timeout
    ser.timeout = timeout
    try:
        send(ser, ":DIGitize CHANnel1,CHANnel2")
        if not query_text(ser, "*OPC?"):
            raise RuntimeError(f"scope did not trigger within {timeout:.0f} s - is the VIN "
                               "step running and the trigger level right?")
    finally:
        ser.timeout = old
    t1, vin, c1 = read_channel(ser, 1, points)
    t2, vout, c2 = read_channel(ser, 2, points)
    return t1, vin, vout, c1, c2


def setup_scope(ser, args):
    """Timebase / scales (only if given) and CH1 rising-edge trigger."""
    if args.timebase:
        send(ser, f":TIMebase:RANGe {args.timebase:.6g}")
    if args.ch1_scale:
        send(ser, f":CHANnel1:SCALe {args.ch1_scale:.6g}")
    if args.ch2_scale:
        send(ser, f":CHANnel2:SCALe {args.ch2_scale:.6g}")
    for ch in (1, 2):
        send(ser, f":CHANnel{ch}:DISPlay ON")
    send(ser, ":TRIGger:MODE EDGE")
    send(ser, ":TRIGger:EDGE:SOURce CHANnel1")
    send(ser, ":TRIGger:EDGE:SLOPe POSitive")
    query_text(ser, "*OPC?")


def arm_trigger(ser, args):
    """Learn the VIN step levels at the CURRENT load (VIN sags with load through the
    source impedance, so a level learnt at one load can miss at the next), set the
    trigger halfway, switch to NORMAL sweep. Returns (lo, hi)."""
    send(ser, ":TRIGger:SWEep AUTO")
    _, vin, _, _, _ = digitize(ser, args.points, 15)
    lo, hi = float(np.percentile(vin, 5)), float(np.percentile(vin, 95))
    if hi - lo < 0.01:
        raise RuntimeError(f"CH1 (VIN) looks flat ({lo:.3f}-{hi:.3f} V): no step seen")
    level = args.trig_level if args.trig_level is not None else (lo + hi) / 2
    send(ser, f":TRIGger:EDGE:LEVel {level:.4f}")
    send(ser, ":TRIGger:SWEep NORMal")
    query_text(ser, "*OPC?")
    return lo, hi


def dropout_knees():
    """{load_code: VIN at the 1 % dropout knee} from the newest multi-load dropout sweep
    in ../final data, or {} if there is none."""
    files = sorted(glob.glob(os.path.join(FINAL_DATA, "dropout_sweep_*.csv")),
                   key=os.path.getmtime)
    for f in reversed(files):
        with open(f, newline="") as fh:
            rows = list(csv.DictReader(fh))
        if not rows or "i_load_mA" not in rows[0]:
            continue
        knees = {}
        for code in {r["load_code"] for r in rows}:
            sub = sorted((r for r in rows if r["load_code"] == code),
                         key=lambda r: -float(r["vin_set"]))
            v_ref = float(sub[0]["v_out"])
            knee = next((float(r["vin_set"]) for r in sub
                         if float(r["v_out"]) < 0.99 * v_ref), None)
            if knee is not None:
                knees[int(code)] = knee
        return knees
    return {}


def main():
    ap = argparse.ArgumentParser(description="LDO line transient at several loads (CH1 VIN, CH2 VOUT).")
    ap.add_argument("--scope-port", required=True, help="scope RS-232 port")
    ap.add_argument("--scope-baud", type=int, default=9600)
    ap.add_argument("--pico-port", help="Pico port (default: first /dev/cu.usbmodem*)")
    ap.add_argument("--codes", default="1,2,4,6,12,14,15", help="load codes (default 1,2,4,6,12,14,15)")
    ap.add_argument("--settle", type=float, default=1.0, help="wait after a load change (s)")
    ap.add_argument("--points", type=int, default=2000, help="samples per channel")
    ap.add_argument("--trig-level", type=float, help="CH1 trigger level (V); default auto")
    ap.add_argument("--timebase", type=float, help="full-screen time range (s), e.g. 0.05")
    ap.add_argument("--ch1-scale", type=float, help="CH1 V/div")
    ap.add_argument("--ch2-scale", type=float, help="CH2 V/div")
    ap.add_argument("--trig-timeout", type=float, default=20, help="wait for a trigger (s)")
    ap.add_argument("--fgen", action="store_true", help="drive the VIN step with the 33220A")
    ap.add_argument("--vlow", type=float, default=1.6, help="--fgen low level (V)")
    ap.add_argument("--vhigh", type=float, default=1.7, help="--fgen high level (V), <= 1.8")
    ap.add_argument("--period", type=float, default=0.04, help="--fgen square period (s)")
    ap.add_argument("--allow-vin-over", action="store_true",
                    help=f"capture even if the measured VIN step goes above {VIN_MAX} V")
    ap.add_argument("--allow-high", action="store_true",
                    help=f"allow codes > {MAX_SAFE_CODE} (~38-63 mA)")
    ap.add_argument("--cout", default="",
                    help="output-capacitor setup, recorded in the CSV header and a cout_config "
                         "column, e.g. '100nF || (10uF + 124 ohm ESR)'")
    ap.add_argument("--out", help="CSV path (default ../final data/line_tran_multiload_<ts>.csv)")
    args = ap.parse_args()

    codes = parse_codes(args.codes)
    if any(not 0 <= c <= 31 for c in codes):
        sys.exit("Codes must be 0-31.")
    if any(c > MAX_SAFE_CODE for c in codes) and not args.allow_high:
        sys.exit(f"Codes > {MAX_SAFE_CODE} draw ~38-63 mA; add --allow-high if you're sure.")
    if args.fgen and not (0 < args.vlow < args.vhigh <= VIN_MAX):
        sys.exit(f"--fgen needs 0 < --vlow < --vhigh <= {VIN_MAX} V.")

    pico_port = args.pico_port or next(iter(sorted(glob.glob("/dev/cu.usbmodem*"))), None)
    if not pico_port:
        sys.exit("No /dev/cu.usbmodem* port - is the Pico plugged in?")
    out = args.out or os.path.join(FINAL_DATA, f"line_tran_multiload_{datetime.now():%Y%m%d-%H%M%S}.csv")

    pico = Pico(pico_port)
    pico.load_row(codes[0])                   # check it answers before anything else
    print("Pico     :", pico_port)

    try:
        ser = serial.Serial(args.scope_port, args.scope_baud, timeout=15)
    except serial.SerialException as e:
        sys.exit(f"Can't open scope port {args.scope_port}: {e}")
    time.sleep(0.2)
    ser.reset_input_buffer()
    idn = ""
    for attempt in range(3):
        idn = query_text(ser, "*IDN?")
        if idn:
            break
        # A capture left waiting for a trigger (e.g. an aborted run) blocks the scope's
        # command parser; an RS-232 break acts as a device clear on these scopes.
        print("  (scope not answering - sending a break to clear it, retrying)")
        ser.send_break(duration=0.5)
        time.sleep(1.0)
        ser.reset_input_buffer()
    if not idn:
        sys.exit("Scope did not answer *IDN? after 3 tries - check the port/baud, or press "
                 "Run/Stop on the scope and try again.")
    print("Scope    :", idn)

    fg = None
    if args.fgen:
        import pyvisa
        from control_fgen_33220a import find_33220a
        rm = pyvisa.ResourceManager()
        addr = find_33220a(rm)
        if addr is None:
            sys.exit(f"33220A not found. Resources: {rm.list_resources()}")
        fg = rm.open_resource(addr)
        fg.timeout = 5000
        fg.write_termination = fg.read_termination = "\n"
        fg.write("*CLS")
        fg.write("OUTPut:LOAD INFinity")
        fg.write("FUNCtion SQUare")
        fg.write(f"FREQuency {1 / args.period:.6g}")
        fg.write(f"VOLTage:LOW {args.vlow}")
        fg.write(f"VOLTage:HIGH {args.vhigh}")
        fg.write("OUTPut ON")
        print(f"Generator: square {args.vlow} <-> {args.vhigh} V, period {args.period * 1e3:g} ms")
        time.sleep(1.0)

    fields = ["load_code", "r_load_ohm", "i_load_mA", "vout_dc_v", "vbgr_dc_v", "vota_dc_v",
              "time_s", "vin_v", "vout_v", "note", "cout_config"]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    fh = open(out, "w", newline="")
    w = csv.writer(fh)
    w.writerow([f"# Line transient, {datetime.now().isoformat(timespec='seconds')}, scope CH1 = VIN, "
                f"CH2 = VOUT, same acquisition; C_OUT {args.cout or 'not recorded'}; step source "
                + (f"33220A square {args.vlow}-{args.vhigh} V" if fg else "external (not set by script)")])
    w.writerow(fields)
    fh.flush()

    n_done = 0
    try:
        setup_scope(ser, args)
        knees = dropout_knees()
        print(f"\n{'code':>4} {'I (mA)':>8} {'VOUT dc':>9} {'VIN lo/hi (V)':>15} "
              f"{'VOUT min/max (V)':>17}  notes")
        for code in codes:
            pico.load_row(code)
            time.sleep(args.settle)
            _, r_ohm, v_out, v_bgr, v_ota, _ = pico.load_row(code)   # settled DC reading
            i_ma = 0.0 if math.isinf(r_ohm) else v_out / r_ohm * 1e3
            notes = []
            try:
                lo, hi = arm_trigger(ser, args)          # re-learnt at this load
                triggered = True
            except RuntimeError as e:                    # no step seen: capture anyway
                notes.append(f"no VIN step seen ({e}); free-running capture")
                send(ser, ":TRIGger:SWEep AUTO")
                triggered = False
                lo = hi = None
            if hi is not None and hi > VIN_MAX + 0.005 and not args.allow_vin_over:
                raise RuntimeError(
                    f"VIN step reaches {hi:.3f} V at code {code} - above the {VIN_MAX} V LDO "
                    f"limit. Lower the step source's high level (or --allow-vin-over).")
            try:
                t, vin, vout, c1, c2 = digitize(ser, args.points,
                                                args.trig_timeout if triggered else 15)
            except RuntimeError as e:                    # armed but never triggered
                notes.append(f"no trigger within {args.trig_timeout:.0f} s; free-running capture")
                ser.send_break(duration=0.5)             # clear the pending DIGitize
                time.sleep(1.0)
                ser.reset_input_buffer()
                send(ser, ":TRIGger:SWEep AUTO")
                t, vin, vout, c1, c2 = digitize(ser, args.points, 15)
            if lo is None:
                lo, hi = float(np.percentile(vin, 5)), float(np.percentile(vin, 95))
            # VIN over the limit can also show up in the capture itself
            if float(np.max(vin)) > VIN_MAX + 0.02 and not args.allow_vin_over:
                raise RuntimeError(f"VIN reached {np.max(vin):.3f} V at code {code} - above "
                                   f"the {VIN_MAX} V LDO limit.")
            note_txt = "; ".join(notes)
            for k, (tt, a, b) in enumerate(zip(t, vin, vout)):
                w.writerow([code, r_ohm, f"{i_ma:.4f}", f"{v_out:.6f}", f"{v_bgr:.6f}",
                            f"{v_ota:.6f}", f"{tt:.9g}", f"{a:.6f}", f"{b:.6f}",
                            note_txt if k == 0 else "", args.cout])
            fh.flush()
            n_done += 1
            clip = list(notes)
            if code in knees and lo < knees[code]:
                clip.append(f"VIN low {lo:.3f} V is below this load's dropout knee "
                            f"({knees[code]:.2f} V): LDO in dropout")
            if c1:
                clip.append(f"CH1 {c1} samples")
            if c2:
                clip.append(f"CH2 {c2} samples (VOUT peaks are lower bounds)")
            print(f"{code:4d} {i_ma:8.2f} {v_out:9.4f} "
                  f"{np.percentile(vin, 5):7.3f}/{np.percentile(vin, 95):.3f} "
                  f"{vout.min():8.3f}/{vout.max():.3f}  {'; '.join(clip)}")
    except KeyboardInterrupt:
        print("\nStopped early - captures so far are saved.")
    except Exception as e:
        print(f"\nAborted by {type(e).__name__}: {e}\nCaptures so far are saved.")
    finally:
        try:
            send(ser, ":TRIGger:SWEep AUTO")      # leave the scope free-running
            ser.close()
        except Exception:
            pass
        try:
            pico.load_row(1)
            print("Pico load back to code 1 (~1.2 mA)")
        except Exception as e:
            print(f"Could not reset Pico load: {e}")
        pico.close()
        if fg is not None:
            try:
                fg.write("OUTPut OFF")
                print("Generator output OFF")
            except Exception as e:
                print(f"Could not turn generator off: {e}")
        fh.close()
    print(f"\nSaved {n_done} capture(s) to {out}")


if __name__ == "__main__":
    main()
