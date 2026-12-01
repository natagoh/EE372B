#!/usr/bin/env python3
"""
Capture an LDO load-step transient the same way as the existing load_step_<C>.csv
files: the Pico toggles the load code 1 (~1.2 mA) <-> code 13 (~20 mA) every
--dwell ms with its built-in load-step command ('p <cycles> <dwell_ms>';
'load_step ...' is shadowed by main.py's 'l<code>' branch), and the scope captures VOUT
(CH2) over a 500 ms window at 500 us/sample (1000 points), triggered on VOUT's
falling edge (load turning on).

    python capture_load_transient.py --scope-port /dev/cu.usbserial-ABB83W3S \\
        --label snubber124 --cout "100nF (0 ohm ESR) || (10uF + 124 ohm ESR)"

Output: ../final data/load_step_<label>.csv with columns time_s,ch1_volts,ch2_volts
(same as the earlier captures; the C_OUT setup goes in a leading '#' comment line),
which final data/plot_load_transient.py picks up.

Scope: CH2 = VOUT (DC coupled). Timebase is set to --window (default 0.5 s) and the
trigger to CH2 falling edge. The level is measured first (a free-running capture
while the Pico toggles the load): halfway between the light-load VOUT and the
bottom of the load-on dip, so it works whatever C_OUT does to the dip size. Vertical scale is left as you set it unless
--ch2-scale / --ch2-offset are given. Samples at the ADC range ends are counted
and reported: those peaks are clipped (lower bounds).
"""

import argparse
import csv
import glob
import os
import sys
import time
from datetime import datetime

import numpy as np
import serial

from capture_line_transient import read_channel
from read_scope import query_text, send

HERE = os.path.dirname(os.path.abspath(__file__))
FINAL_DATA = os.path.join(os.path.dirname(HERE), "final data")


def main():
    ap = argparse.ArgumentParser(description="Capture an LDO load-step transient (CH2 = VOUT).")
    ap.add_argument("--scope-port", required=True)
    ap.add_argument("--scope-baud", type=int, default=9600)
    ap.add_argument("--pico-port", help="Pico port (default: first /dev/cu.usbmodem*)")
    ap.add_argument("--label", required=True,
                    help="file label: output is load_step_<label>.csv, e.g. snubber124")
    ap.add_argument("--cout", default="", help="C_OUT setup, written into the CSV header")
    ap.add_argument("--dwell", type=int, default=100, help="ms at each load level (default 100)")
    ap.add_argument("--cycles", type=int, default=10, help="load toggle cycles (default 10)")
    ap.add_argument("--window", type=float, default=0.5, help="scope time window (s)")
    ap.add_argument("--edge", choices=("fall", "rise"), default="fall",
                    help="trigger on VOUT falling (load turning on, default) or rising "
                         "(load released)")
    ap.add_argument("--delay", type=float, default=0.0,
                    help="timebase delay (s): positive moves the trigger left of centre, "
                         "e.g. 0.019 with a 0.05 s window puts the step at ~-6 ms")
    ap.add_argument("--points", type=int, default=1000)
    ap.add_argument("--trig-level", type=float,
                    help="CH2 falling-edge trigger (V); default: measured - halfway between the "
                         "light-load VOUT and the bottom of the load-on dip")
    ap.add_argument("--vout-ch", type=int, choices=(1, 2), default=2,
                    help="scope channel the VOUT probe is on (default 2)")
    ap.add_argument("--ch2-scale", type=float, help="VOUT channel V/div")
    ap.add_argument("--ch2-offset", type=float, help="VOUT channel offset (V, centre of screen)")
    ap.add_argument("--out", help="CSV path (default ../final data/load_step_<label>.csv)")
    args = ap.parse_args()

    out = args.out or os.path.join(FINAL_DATA, f"load_step_{args.label}.csv")
    if os.path.exists(out):
        sys.exit(f"{out} already exists - pick another --label (not overwriting).")
    pico_port = args.pico_port or next(iter(sorted(glob.glob("/dev/cu.usbmodem*"))), None)
    if not pico_port:
        sys.exit("No /dev/cu.usbmodem* port - is the Pico plugged in?")

    pico = serial.Serial(pico_port, 115200, timeout=0.5)
    time.sleep(0.2)
    pico.reset_input_buffer()
    pico.write(b"l1\n")                       # start at the light load, and check it answers
    t0, buf = time.time(), b""
    while time.time() - t0 < 5 and b"\n1," not in buf and not buf.startswith(b"1,"):
        buf += pico.read(4096)
    if b"1," not in buf:
        sys.exit(f"Pico did not answer 'l1' (got {buf[-120:]!r}). Is main.py running?")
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

    send(ser, f":TIMebase:RANGe {args.window:.6g}")
    send(ser, f":TIMebase:DELay {args.delay:.6g}")
    vc = args.vout_ch
    send(ser, f":CHANnel{vc}:DISPlay ON")
    send(ser, f":CHANnel{vc}:COUPling DC")
    if args.ch2_scale:
        send(ser, f":CHANnel{vc}:SCALe {args.ch2_scale:.6g}")
    if args.ch2_offset is not None:
        send(ser, f":CHANnel{vc}:OFFSet {args.ch2_offset:.6g}")
    send(ser, ":TRIGger:MODE EDGE")
    send(ser, f":TRIGger:EDGE:SOURce CHANnel{vc}")
    send(ser, ":TRIGger:EDGE:SLOPe " + ("NEGative" if args.edge == "fall" else "POSitive"))

    level = args.trig_level
    if level is None:
        # free-running capture while the Pico toggles: measure the dip, trigger halfway
        send(ser, ":TRIGger:SWEep AUTO")
        query_text(ser, "*OPC?")
        pico.reset_input_buffer()
        pico.write(f"p 4 {args.dwell}\n".encode())
        time.sleep(0.25)
        send(ser, ":DIGitize CHANnel1,CHANnel2")
        query_text(ser, "*OPC?")
        _, vprobe, _ = read_channel(ser, vc, args.points)
        time.sleep(8 * args.dwell / 1000 + 0.5)    # let the probe toggling finish
        top = float(np.percentile(vprobe, 90))
        bottom = float(vprobe.min())
        if top < 0.3:
            sys.exit(f"CH{vc} reads ~{top:.2f} V - that is not VOUT (~1.2 V). Put the VOUT "
                     f"probe on CH{vc}, or pass --vout-ch {3 - vc}.")
        if top - bottom < 0.015:
            sys.exit(f"VOUT only spans {bottom:.3f}-{top:.3f} V while the load should be "
                     "toggling (a ~20 mA step moves it >= 30 mV): the load is not switching. "
                     "Check main.py answers 'p 4 100' and the load bank is connected.")
        level = top - 0.5 * (top - bottom)
        print(f"VOUT light load ~{top:.3f} V, dip to {bottom:.3f} V -> trigger at {level:.3f} V")
    send(ser, f":TRIGger:EDGE:LEVel {level:.4f}")
    send(ser, ":TRIGger:SWEep NORMal")
    query_text(ser, "*OPC?")
    pico.write(b"l1\n")
    time.sleep(0.5)                            # light load settled before arming

    toggle_s = 2 * args.cycles * args.dwell / 1000
    print(f"Arming scope ({args.window * 1e3:.0f} ms window, CH{vc} "
          f"{'falling' if args.edge == 'fall' else 'rising'} edge at "
          f"{level:.3f} V), then toggling the load {args.cycles} x {args.dwell} ms ...")
    ok = False
    try:
        # SINGLE + polling (not a blocking :DIGitize): if no trigger comes, the scope is
        # stopped and put back to AUTO, so it never stays wedged waiting for one
        query_text(ser, ":TER?")                      # clear the trigger-event register
        send(ser, ":SINGle")
        time.sleep(0.3)
        pico.reset_input_buffer()
        pico.write(f"p {args.cycles} {args.dwell}\n".encode())
        deadline = time.time() + toggle_s + 5
        done = False
        while time.time() < deadline:
            time.sleep(0.3)
            if query_text(ser, ":TER?").strip().lstrip("+") == "1":
                done = True
                break
        if done:
            time.sleep(args.window + 0.3)             # post-trigger part of the record
        else:
            send(ser, ":STOP")
            send(ser, ":TRIGger:SWEep AUTO")
            send(ser, ":RUN")
        if not done:
            raise RuntimeError(f"scope did not trigger at {level:.3f} V (scope set back to "
                               "AUTO / running)")
        other = 3 - vc
        t2, v2, n_clip = read_channel(ser, vc, args.points)      # VOUT
        _, v1, _ = read_channel(ser, other, args.points)         # the other channel
        ok = True
    except Exception as e:
        print(f"Capture failed: {type(e).__name__}: {e}")
        ser.send_break(duration=0.5)
    finally:
        time.sleep(max(0.0, toggle_s - 1))       # let the Pico finish its toggling
        pico.write(b"l1\n")
        time.sleep(0.3)
        pico.close()
        try:
            send(ser, ":TRIGger:SWEep AUTO")
            ser.close()
        except Exception:
            pass
        print("Pico load back to code 1 (~1.2 mA)")
    if not ok:
        sys.exit(1)

    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        fh.write(f"# Load step {datetime.now().isoformat(timespec='seconds')}: Pico load_step "
                 f"code 1 <-> 13 every {args.dwell} ms; ch2_volts = VOUT (scope CH{vc}); C_OUT "
                 f"{args.cout or 'not recorded'}\n")
        w.writerow(["time_s", "ch1_volts", "ch2_volts"])
        for a, b, c in zip(t2, v1, v2):
            w.writerow([f"{a:.9g}", f"{b:.6f}", f"{c:.6f}"])
    lvl = np.sort(v2)
    print(f"\nSaved {len(t2)} samples to {out}")
    print(f"VOUT {v2.min():.3f} .. {v2.max():.3f} V, median {np.median(v2):.4f} V; "
          f"samples at the CH2 range ends: {n_clip}"
          + (" (peaks clipped - widen CH2's V/div to see them)" if n_clip else ""))


if __name__ == "__main__":
    main()
