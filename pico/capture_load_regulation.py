#!/usr/bin/env python3
"""
Capture an LDO load-regulation sweep: step the Pico load bank through its codes
at a fixed DC VIN and log VOUT / V_BGR / V_OTA from the ADS1220 at each code.

    python capture_load_regulation.py                     # codes 0-15, VIN = 1.8 V DC
    python capture_load_regulation.py --codes 0-7 --repeats 5
    python capture_load_regulation.py --no-fgen           # VIN from a bench supply instead

Output: ../final data/loadreg_<timestamp>.csv (written row by row), which
final data/plot_load_regulation.py picks up automatically.

How it works
------------
  1. 33220A -> plain DC at --vin (default 1.8 V, high-Z load setting, no ripple),
     unless --no-fgen.
  2. For each code: send 'l<code>' to switch the load, wait --settle, then send
     'l<code>' again --repeats times. The repeats don't change the load; each one
     returns a fresh settled reading (main.py's read_row: 4-sample average per
     channel, VOUT to 6 decimals). The first, unsettled reading is discarded.
  3. At the end: load back to code 1 (~1.2 mA, main.py's standalone default) and
     generator output OFF (unless --leave-on).

Needs main.py on the Pico with the stdin command loop (the one psrr_sweep.py
--loads uses). Disconnect VSCodium/MicroPico from the Pico first.

Safety: codes >= 16 switch in the 31.6 ohm branch (unconfirmed value), i.e.
~38-63 mA - well beyond the ~20 mA this LDO/buffer has been tested at. They are
refused unless --allow-high is given.
"""

import argparse
import csv
import glob
import math
import os
import statistics
import sys
import time
from datetime import datetime

import serial

from psrr_sweep import ROW_RE

HERE = os.path.dirname(os.path.abspath(__file__))
FINAL_DATA = os.path.join(os.path.dirname(HERE), "final data")
MAX_SAFE_CODE = 15


def parse_codes(text):
    codes = []
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            a, b = (int(x) for x in part.split("-"))
            codes.extend(range(a, b + 1))
        elif part:
            codes.append(int(part))
    return codes


class Pico:
    def __init__(self, port):
        try:
            self.ser = serial.Serial(port, 115200, timeout=0.5)
        except serial.SerialException as e:
            sys.exit(f"Can't open Pico port {port}: {e}\n"
                     "If VSCodium/MicroPico is connected to the Pico, disconnect it.")
        time.sleep(0.2)
        self.ser.reset_input_buffer()

    def load_row(self, code, timeout=5.0, retries=3):
        """Send l<code>, return (code, r_ohm, v_out, v_bgr, v_ota, i_ma) from read_row.
        Retries a command that gets no row back (e.g. the Pico was still booting); if it
        never answers, the error shows what the Pico did send."""
        seen = []
        for attempt in range(retries):
            self.ser.reset_input_buffer()
            self.ser.write(f"l{code}\n".encode())
            t0, buf = time.time(), b""
            while time.time() - t0 < timeout:
                buf += self.ser.read(4096)
                *lines, buf = buf.split(b"\n")
                for ln in lines:
                    text = ln.decode("utf-8", "replace").strip()
                    if text:
                        seen.append(text)
                    m = ROW_RE.match(text)
                    if m:
                        return (int(m.group(1)), float(m.group(2)), float(m.group(3)),
                                float(m.group(4)), float(m.group(5)), float(m.group(6)))
            if attempt < retries - 1:
                print(f"  (no reply to 'l{code}', retrying)")
                time.sleep(1.0)
        got = " | ".join(seen[-4:]) if seen else "nothing"
        raise RuntimeError(f"Pico did not answer 'l{code}' after {retries} tries (it sent: "
                           f"{got}). Is main.py running (disconnect VSCodium, press reset)?")

    def close(self):
        self.ser.close()


def open_fgen(addr):
    import pyvisa
    from control_fgen_33220a import find_33220a
    rm = pyvisa.ResourceManager()
    addr = addr or find_33220a(rm)
    if addr is None:
        sys.exit(f"33220A not found. Resources: {rm.list_resources()}\n"
                 "Use --no-fgen if VIN comes from a bench supply.")
    fg = rm.open_resource(addr)
    fg.timeout = 5000
    fg.write_termination = fg.read_termination = "\n"
    print("Generator:", fg.query("*IDN?").strip())
    return fg


def main():
    ap = argparse.ArgumentParser(description="Capture LDO load regulation via the Pico load bank.")
    ap.add_argument("--pico-port", help="Pico serial port (default: first /dev/cu.usbmodem*)")
    ap.add_argument("--codes", default=f"0-{MAX_SAFE_CODE}",
                    help="load codes, e.g. '0-15' or '0,1,2,4,12,13' (default 0-15)")
    ap.add_argument("--repeats", type=int, default=3, help="settled readings per code (averaged)")
    ap.add_argument("--settle", type=float, default=0.5, help="wait after switching a code (s)")
    ap.add_argument("--vin", type=float, default=1.8, help="generator DC level (V)")
    ap.add_argument("--fgen-addr", help="33220A VISA address (default: auto-find)")
    ap.add_argument("--no-fgen", action="store_true",
                    help="don't touch the generator (VIN from a bench supply)")
    ap.add_argument("--leave-on", action="store_true", help="leave the generator output on at the end")
    ap.add_argument("--allow-high", action="store_true",
                    help=f"allow codes > {MAX_SAFE_CODE} (31.6 ohm branch, ~38-63 mA)")
    ap.add_argument("--out", help="CSV path (default: ../final data/loadreg_<timestamp>.csv)")
    args = ap.parse_args()
    if args.vin > 1.8:
        sys.exit(f"--vin {args.vin} V refused: the LDO input must not exceed 1.8 V.")

    codes = parse_codes(args.codes)
    if any(not 0 <= c <= 31 for c in codes):
        sys.exit("Codes must be 0-31.")
    if any(c > MAX_SAFE_CODE for c in codes) and not args.allow_high:
        sys.exit(f"Codes > {MAX_SAFE_CODE} use the 31.6 ohm branch (~38-63 mA), beyond what this "
                 "LDO has been tested at. Add --allow-high if you're sure.")
    if args.repeats < 1:
        sys.exit("--repeats must be >= 1")

    port = args.pico_port or next(iter(sorted(glob.glob("/dev/cu.usbmodem*"))), None)
    if not port:
        sys.exit("No /dev/cu.usbmodem* port found - is the Pico plugged in?")
    out = args.out or os.path.join(
        FINAL_DATA, f"loadreg_{datetime.now():%Y%m%d-%H%M%S}.csv")
    os.makedirs(os.path.dirname(out), exist_ok=True)

    pico = Pico(port)
    print("Pico     :", port)
    fg = None
    if not args.no_fgen:
        fg = open_fgen(args.fgen_addr)
        fg.write("*CLS")
        fg.write("OUTPut:LOAD INFinity")
        fg.write(f"APPLy:DC DEF,DEF,{args.vin}")    # plain DC, no ripple
        fg.write("OUTPut ON")
        print(f"VIN      : generator at {args.vin} V DC (no ripple)")
        time.sleep(1.0)
    else:
        print("VIN      : not controlled (--no-fgen) - check it is at your intended DC level")

    fh = open(out, "w", newline="")
    w = csv.writer(fh)
    w.writerow([f"# Load regulation {datetime.now().isoformat(timespec='seconds')}, "
                f"VIN {'%g V DC from 33220A' % args.vin if fg else 'external (--no-fgen)'}, "
                f"{args.repeats} settled reading(s)/code, settle {args.settle} s"])
    w.writerow(["code", "r_load_ohm", "v_out", "v_bgr", "v_ota", "i_load_mA",
                "n", "v_out_std_mV", "note"])
    fh.flush()

    print(f"\n{'code':>4} {'R (ohm)':>9} {'VOUT (V)':>10} {'V_BGR (V)':>10} {'V_OTA (V)':>10} "
          f"{'I (mA)':>8} {'std mV':>7}")
    n_rows = 0
    try:
        for code in codes:
            pico.load_row(code)                       # switch; reading taken before settling
            time.sleep(args.settle)
            reads = [pico.load_row(code) for _ in range(args.repeats)]
            r_ohm = reads[0][1]
            v_out = statistics.mean(r[2] for r in reads)
            v_bgr = statistics.mean(r[3] for r in reads)
            v_ota = statistics.mean(r[4] for r in reads)
            i_ma = v_out / r_ohm * 1e3 if math.isfinite(r_ohm) else 0.0
            std = 1e3 * statistics.pstdev(r[2] for r in reads) if len(reads) > 1 else 0.0
            note = "V_OTA near 0 V - LDO may be out of regulation" if v_ota < 0.2 else ""
            w.writerow([code, r_ohm, f"{v_out:.6f}", f"{v_bgr:.6f}", f"{v_ota:.6f}",
                        f"{i_ma:.4f}", len(reads), f"{std:.3f}", note])
            fh.flush()
            n_rows += 1
            print(f"{code:4d} {r_ohm:9.2f} {v_out:10.6f} {v_bgr:10.6f} {v_ota:10.6f} "
                  f"{i_ma:8.3f} {std:7.3f}  {note}")
    except KeyboardInterrupt:
        print("\nStopped early - rows so far are saved.")
    except Exception as e:
        print(f"\nAborted by {type(e).__name__}: {e}\nRows so far are saved.")
    finally:
        try:
            pico.load_row(1)
            print("Pico load back to code 1 (~1.2 mA)")
        except Exception as e:
            print(f"Could not reset Pico load: {e}")
        pico.close()
        if fg is not None and not args.leave_on:
            try:
                fg.write("OUTPut OFF")
                print("Generator output OFF")
            except Exception as e:
                print(f"Could not turn generator off: {e}")
        fh.close()

    print(f"\nSaved {n_rows} rows to {out}")
    print('Plot it:  cd "../final data" && python plot_load_regulation.py')


if __name__ == "__main__":
    main()
