#!/usr/bin/env python3
"""
Capture LDO / bandgap startup: VIN steps 0 -> --vhigh (default 1.8 V) and the scope
records VIN, VOUT (and V_BGR if probed) through the power-up, at several Pico load codes.

    python capture_startup.py --scope-port /dev/cu.usbserial-ABB83W3S --pico-port /dev/cu.usbmodem11101
    python capture_startup.py ... --codes 1,4,12 --bgr-ch 3 --cout "100nF || (10uF + 124 ohm)"

Outputs (../final data/):
  startup_<label>.csv          every sample: load_code, r_load_ohm, i_load_mA, time_s,
                               vin_v, vout_v, vbgr_v, note, cout_config
  startup_<label>_summary.csv  per load: VIN rise, VOUT / V_BGR 10-90 % rise and time to
                               90 % / settle within 1 %, overshoot
Plot with final data/plot_startup.py.

Setup
-----
  * VIN: connect the 33220A output DIRECTLY to the LDO VIN, not through the BUF634A -
    the buffer's V- is GND, so it cannot pull its output to 0 V. At light load the
    generator's 50 ohm drops little (1.2 mA x 50 ohm = 60 mV); --vhigh is the
    open-circuit level and is capped at 1.8 V.
  * The script programs a 0 -> --vhigh square wave (default period 1 s: 500 ms on,
    500 ms off, so every power-up starts from a fully discharged output).
  * Scope: --vin-ch (1), --vout-ch (2), --bgr-ch (0 = not probed; 3 or 4 if you probe
    the bandgap node). Trigger: VIN rising at half of --vhigh. Window --window
    (0.4 s) with the trigger 10 % from the left. Set each channel's V/div so 0-1.9 V
    fits (e.g. 0.25 V/div, offset 0.9 V); --*-scale / --*-offset set them for you.
    Samples at the ADC range ends are counted and reported (clipped).
  * The scope is armed with :SINGle and polled with :TER?, never a blocking
    :DIGitize, so a missed trigger cannot leave it wedged.

Startup times are referenced to t = 0, VIN crossing 50 % of its final value:
  t90     first time the signal reaches 90 % of its final value
  t_1pct  settling time: after this the signal stays within +/-1 % of final
  final = median of the last 20 % of the window (VIN is still high there).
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

from capture_line_transient import read_channel
from capture_load_regulation import MAX_SAFE_CODE, Pico, parse_codes
from read_scope import query_text, send

HERE = os.path.dirname(os.path.abspath(__file__))
FINAL_DATA = os.path.join(os.path.dirname(HERE), "final data")
VIN_MAX = 1.8


def crossing(t, v, level, start=0):
    """First time (interpolated) v rises through level, at or after index start."""
    for i in range(max(1, start), len(v)):
        if v[i - 1] < level <= v[i]:
            return t[i - 1] + (level - v[i - 1]) / (v[i] - v[i - 1]) * (t[i] - t[i - 1])
    return math.nan


def startup_metrics(t, v, t0):
    """10-90 % rise, t90 and 1 % settling (relative to t0), overshoot, final value."""
    n = len(v)
    final = float(np.median(v[int(0.8 * n):]))
    start = float(np.median(v[: max(1, int(0.05 * n))]))
    i0 = int(np.searchsorted(t, t0))
    t10 = crossing(t, v, start + 0.1 * (final - start), i0)
    t90 = crossing(t, v, start + 0.9 * (final - start), i0)
    outside = np.where(np.abs(v - final) > 0.01 * abs(final))[0]
    outside = outside[outside >= i0]
    t_set = t[min(outside[-1] + 1, n - 1)] if len(outside) else t[i0]
    return {"final": final, "start": start, "t10_90": t90 - t10, "t90": t90 - t0,
            "t_1pct": t_set - t0, "overshoot": float(v[i0:].max()) - final}


def main():
    ap = argparse.ArgumentParser(description="Capture LDO / BGR startup (VIN 0 -> 1.8 V).")
    ap.add_argument("--scope-port", required=True)
    ap.add_argument("--scope-baud", type=int, default=9600)
    ap.add_argument("--pico-port", help="Pico port (default: first /dev/cu.usbmodem*)")
    ap.add_argument("--codes", default="1,2,4", help="load codes (default 1,2,4)")
    ap.add_argument("--vhigh", type=float, default=1.8, help="VIN high level (V), <= 1.8")
    ap.add_argument("--period", type=float, default=1.0, help="square-wave period (s)")
    ap.add_argument("--window", type=float, default=0.4, help="scope window (s)")
    ap.add_argument("--points", type=int, default=2000)
    ap.add_argument("--vin-ch", type=int, default=1)
    ap.add_argument("--vout-ch", type=int, default=2)
    ap.add_argument("--bgr-ch", type=int, default=0, help="channel on V_BGR (0 = none)")
    for nm in ("vin", "vout", "bgr"):
        ap.add_argument(f"--{nm}-scale", type=float, help=f"{nm.upper()} channel V/div")
        ap.add_argument(f"--{nm}-offset", type=float, help=f"{nm.upper()} channel offset (V)")
    ap.add_argument("--settle", type=float, default=1.5,
                    help="wait after a load change, so several power cycles pass (s)")
    ap.add_argument("--cout", default="", help="output-capacitor setup, recorded in the CSV")
    ap.add_argument("--label", help="output name: startup_<label>.csv (default timestamp)")
    ap.add_argument("--leave-on", action="store_true",
                    help="leave the generator running at the end (default: output OFF)")
    ap.add_argument("--allow-high", action="store_true",
                    help=f"allow load codes > {MAX_SAFE_CODE} (~38-63 mA)")
    args = ap.parse_args()

    if not 0 < args.vhigh <= VIN_MAX:
        sys.exit(f"--vhigh must be in (0, {VIN_MAX}] V")
    codes = parse_codes(args.codes)
    if any(c > MAX_SAFE_CODE for c in codes) and not args.allow_high:
        sys.exit(f"Codes > {MAX_SAFE_CODE} draw ~38-63 mA; add --allow-high if you're sure.")
    chans = {"vin": args.vin_ch, "vout": args.vout_ch, "bgr": args.bgr_ch}
    used = [c for c in chans.values() if c]
    if len(set(used)) != len(used) or any(not 1 <= c <= 4 for c in used):
        sys.exit(f"channels must be distinct, 1-4: {chans}")

    label = args.label or datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(FINAL_DATA, f"startup_{label}.csv")
    out_sum = os.path.join(FINAL_DATA, f"startup_{label}_summary.csv")
    if os.path.exists(out):
        sys.exit(f"{out} exists - pick another --label (not overwriting).")

    pico_port = args.pico_port or next(iter(sorted(glob.glob("/dev/cu.usbmodem*"))), None)
    if not pico_port:
        sys.exit("No /dev/cu.usbmodem* port - is the Pico plugged in?")
    pico = Pico(pico_port)
    pico.load_row(codes[0])
    print("Pico     :", pico_port)

    ser = serial.Serial(args.scope_port, args.scope_baud, timeout=15)
    time.sleep(0.2)
    ser.reset_input_buffer()
    idn = ""
    for _ in range(3):
        idn = query_text(ser, "*IDN?")
        if idn:
            break
        ser.send_break(duration=0.5)
        time.sleep(1.0)
        ser.reset_input_buffer()
    if not idn:
        sys.exit("Scope did not answer *IDN? - check the port, or press Run/Stop and retry.")
    print("Scope    :", idn)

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
    fg.write("VOLTage:LOW 0")
    fg.write(f"VOLTage:HIGH {args.vhigh}")
    fg.write("OUTPut ON")
    print(f"Generator: square 0 <-> {args.vhigh} V, period {args.period * 1e3:g} ms")

    # scope setup
    send(ser, f":TIMebase:RANGe {args.window:.6g}")
    send(ser, f":TIMebase:DELay {0.4 * args.window:.6g}")     # trigger 10 % from the left
    for nm, ch in chans.items():
        if not ch:
            continue
        send(ser, f":CHANnel{ch}:DISPlay ON")
        send(ser, f":CHANnel{ch}:COUPling DC")
        sc, off = getattr(args, f"{nm}_scale"), getattr(args, f"{nm}_offset")
        if sc:
            send(ser, f":CHANnel{ch}:SCALe {sc:.6g}")
        if off is not None:
            send(ser, f":CHANnel{ch}:OFFSet {off:.6g}")
    send(ser, ":TRIGger:MODE EDGE")
    send(ser, f":TRIGger:EDGE:SOURce CHANnel{args.vin_ch}")
    send(ser, ":TRIGger:EDGE:SLOPe POSitive")
    send(ser, f":TRIGger:EDGE:LEVel {args.vhigh / 2:.4f}")
    send(ser, ":TRIGger:SWEep NORMal")
    query_text(ser, "*OPC?")

    fh = open(out, "w", newline="")
    w = csv.writer(fh)
    fh.write(f"# LDO startup {datetime.now().isoformat(timespec='seconds')}: VIN square 0 -> "
             f"{args.vhigh} V from 33220A (direct), CH{args.vin_ch}=VIN CH{args.vout_ch}=VOUT"
             + (f" CH{args.bgr_ch}=V_BGR" if args.bgr_ch else "") +
             f"; C_OUT {args.cout or 'not recorded'}\n")
    w.writerow(["load_code", "r_load_ohm", "i_load_mA", "time_s", "vin_v", "vout_v", "vbgr_v",
                "note", "cout_config"])
    fh.flush()
    summary = []

    print(f"\n{'code':>4} {'I (mA)':>7} {'VIN fin':>8} {'VOUT fin':>9} {'VOUT t90':>9} "
          f"{'t_1%':>8} {'ovs':>7} {'BGR t90':>8} {'t_1%':>8}  notes")
    try:
        for code in codes:
            _, r_ohm, *_ = pico.load_row(code)
            time.sleep(args.settle)
            # single acquisition, polled (never blocks the scope)
            query_text(ser, ":TER?")
            send(ser, ":SINGle")
            deadline = time.time() + 2 * args.period + 3
            trig = False
            while time.time() < deadline:
                time.sleep(0.2)
                if query_text(ser, ":TER?").strip().lstrip("+") == "1":
                    trig = True
                    break
            if not trig:
                send(ser, ":STOP")
                print(f"{code:4d}  no trigger - is VIN rising through {args.vhigh / 2:.2f} V "
                      f"on CH{args.vin_ch}? skipped")
                continue
            time.sleep(args.window + 0.3)
            data, clip = {}, {}
            for nm, ch in chans.items():
                if ch:
                    t, v, c = read_channel(ser, ch, args.points)
                    data[nm], clip[nm] = v, c
            if np.max(data["vin"]) > VIN_MAX + 0.03:
                raise RuntimeError(f"VIN reached {np.max(data['vin']):.3f} V - above {VIN_MAX} V")
            vin_final = float(np.median(data["vin"][int(0.8 * len(t)):]))
            t0 = crossing(t, data["vin"], 0.5 * vin_final)
            mo = startup_metrics(t, data["vout"], t0)
            mb = startup_metrics(t, data["bgr"], t0) if "bgr" in data else None
            mi = startup_metrics(t, data["vin"], t0)
            i_ma = 0.0 if math.isinf(r_ohm) else mo["final"] / r_ohm * 1e3
            notes = [f"{nm.upper()} clipped ({n} samples)" for nm, n in clip.items() if n]
            for k in range(len(t)):
                w.writerow([code, r_ohm, f"{i_ma:.4f}", f"{t[k]:.9g}", f"{data['vin'][k]:.6f}",
                            f"{data['vout'][k]:.6f}",
                            f"{data['bgr'][k]:.6f}" if "bgr" in data else "",
                            "; ".join(notes) if k == 0 else "", args.cout])
            fh.flush()
            row = {"load_code": code, "i_load_mA": round(i_ma, 3), "vin_final_v": vin_final,
                   "vin_t10_90_ms": mi["t10_90"] * 1e3,
                   "vout_final_v": mo["final"], "vout_t10_90_ms": mo["t10_90"] * 1e3,
                   "vout_t90_ms": mo["t90"] * 1e3, "vout_t1pct_ms": mo["t_1pct"] * 1e3,
                   "vout_overshoot_mv": mo["overshoot"] * 1e3, "note": "; ".join(notes)}
            if mb:
                row.update({"vbgr_final_v": mb["final"], "vbgr_t90_ms": mb["t90"] * 1e3,
                            "vbgr_t1pct_ms": mb["t_1pct"] * 1e3})
            summary.append(row)
            bgr_txt = (f"{mb['t90'] * 1e3:7.2f}ms {mb['t_1pct'] * 1e3:6.2f}ms" if mb
                       else f"{'-':>8} {'-':>8}")
            print(f"{code:4d} {i_ma:7.2f} {vin_final:8.3f} {mo['final']:9.4f} "
                  f"{mo['t90'] * 1e3:7.2f}ms {mo['t_1pct'] * 1e3:6.2f}ms "
                  f"{mo['overshoot'] * 1e3:+5.0f}mV {bgr_txt}  {'; '.join(notes)}")
    except KeyboardInterrupt:
        print("\nStopped early - captures so far are saved.")
    except Exception as e:
        print(f"\nAborted by {type(e).__name__}: {e}\nCaptures so far are saved.")
    finally:
        fh.close()
        try:
            send(ser, ":TRIGger:SWEep AUTO")
            send(ser, ":RUN")
            ser.close()
        except Exception:
            pass
        if not args.leave_on:
            try:
                fg.write("OUTPut OFF")
                print("Generator output OFF")
            except Exception as e:
                print(f"Could not turn the generator off: {e}")
        try:
            pico.load_row(1)
        except Exception:
            pass
        pico.close()

    if summary:
        keys = list(dict.fromkeys(k for r in summary for k in r))
        with open(out_sum, "w", newline="") as f2:
            dw = csv.DictWriter(f2, fieldnames=keys)
            dw.writeheader()
            dw.writerows(summary)
        print(f"\nSaved {len(summary)} capture(s) to {out}\nSummary: {out_sum}")
    else:
        print("\nNo captures saved.")


if __name__ == "__main__":
    main()
