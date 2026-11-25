#!/usr/bin/env python3
"""Load-current step test for the EE372B custom LDO, via the Pico load bank.

Induces a load step from ~1 mA to ~20 mA and logs the steady-state
voltages before and after each step. This script talks to the Pico ONLY
-- it never touches the bench supply, so set VIN yourself and leave it
on before running. (Fewer moving parts, fewer ways to go wrong.)

The Pico's ADS1220 (20 SPS) is far too slow to capture the transient
itself -- watch VOUT on the scope for the step response; this script
only flips the load, and the scope does the measuring.

Load codes (branch values inferred from the 2026-11-21 load sweep,
codes 0-15; NOT yet DMM-confirmed -- see
load_bank_mapping_check_2026-11-21.md):
  ~1 mA  = code 1  (1000 ohm, 1.2 mA at 1.2 V)
  ~20 mA = code 13 (bits 0,2,3 = 1000||125||125 = 58.8 ohm, 20.4 mA)
Use --code-lo / --code-hi to override if the DMM check changes the
mapping. The script uses 'l<code>' so the code -- and therefore the
physical load -- is explicit; it does not rely on the Pico's 'i'
command table.

Scope setup (Agilent 54624A): CH2 on VOUT, DC coupled, falling-edge
trigger (VOUT dips when the load steps up), 1 ms/div to start. The loop
settles in ~3 ms at 20 mA (output pole ~265 Hz) and ~60 ms at 1 mA
(pole ~13 Hz), so 1 ms/div shows the step and the first part of the
recovery; widen the timebase to see the full 1 mA recovery.

On exit (Ctrl-C or after --cycles) the load is returned to code 1
(1.2 mA, the minimum load that keeps the LDO regulating).

Examples:
  python load_step.py --pico-port /dev/cu.usbmodem11201
  python load_step.py --pico-port /dev/cu.usbmodem11201 --single
  python load_step.py --pico-port /dev/cu.usbmodem11201 --cycles 5 --dwell 0.5
"""
import argparse
import csv
import re
import sys
import time
from datetime import datetime

import serial

# Branch resistances inferred from the 2026-11-21 load sweep (codes 0-15).
# Bits 0-3 are (1000, 250, 125, 125) ohm; bit 4 is UNCONFIRMED -- the
# 31.6 below is carried over from the local Pico file and only matters
# for codes >= 16. Update all five from the DMM check when it is done.
BRANCH_R = (1000.0, 250.0, 125.0, 125.0, 31.6)

# Defaults: code 1 (~1.2 mA) and code 13 (~20.4 mA).
DEFAULT_CODE_LO = 1
DEFAULT_CODE_HI = 13

R_READ = re.compile(
    r"v_out:\s*([-\d.]+),\s*v_bgr:\s*([-\d.]+),\s*v_ota:\s*([-\d.]+)")


def load_ohms(code):
    g = sum(1 / BRANCH_R[i] for i in range(5) if (code >> i) & 1)
    return 1 / g if g else float("inf")


def load_current_ma(code, vout=1.2):
    r = load_ohms(code)
    return vout / r * 1e3 if code else 0.0


class Pico:
    """Minimal serial driver for the ldo_testbench.py command loop."""

    def __init__(self, port):
        self.ser = serial.Serial(port, 115200, timeout=2.0)
        time.sleep(0.5)
        self.ser.reset_input_buffer()

    def _read_lines(self, seconds=2.0):
        """Collect lines for up to `seconds`; return (lines, parsed_read)."""
        lines, read = [], None
        end = time.time() + seconds
        while time.time() < end:
            raw = self.ser.readline()
            if not raw:
                continue
            try:
                line = raw.decode(errors="replace").strip()
            except Exception:
                continue
            if not line:
                continue
            lines.append(line)
            m = R_READ.search(line)
            if m:
                read = tuple(float(x) for x in m.groups())
        return lines, read

    def set_load(self, code):
        """Send 'l<code>'; wait for the Pico's confirmation + reading row."""
        self.ser.reset_input_buffer()
        self.ser.write(("l%d\n" % code).encode())
        lines, read = self._read_lines(seconds=2.0)
        confirmed = any("load code %d" % code in ln for ln in lines)
        if not confirmed:
            raise RuntimeError(
                "Pico did not confirm load code %d (got: %s). Is the "
                "updated ldo_testbench.py running on the Pico?"
                % (code, "; ".join(lines) or "no reply"))
        return read

    def read(self):
        """Send 'r' and return (v_out, v_bgr, v_ota)."""
        self.ser.reset_input_buffer()
        self.ser.write(b"r\n")
        _, read = self._read_lines(seconds=2.0)
        if read is None:
            raise RuntimeError("Pico did not answer the 'r' command")
        return read

    def close(self):
        self.ser.close()


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pico-port", default="/dev/cu.usbmodem11201",
                   help="Pico USB serial port")
    p.add_argument("--code-lo", type=int, default=DEFAULT_CODE_LO,
                   help="low-load code (default 1, ~1.2 mA)")
    p.add_argument("--code-hi", type=int, default=DEFAULT_CODE_HI,
                   help="high-load code (default 13, ~20.4 mA)")
    p.add_argument("--dwell", type=float, default=1.0,
                   help="seconds to hold each level between steps")
    p.add_argument("--cycles", type=int, default=0,
                   help="full lo->hi->lo cycles then stop (0 = until Ctrl-C)")
    p.add_argument("--single", action="store_true",
                   help="one step lo->hi, then hold at hi and exit")
    p.add_argument("--csv", default=None,
                   help="CSV log path (default: load_step_YYYYMMDD_HHMMSS.csv)")
    args = p.parse_args()

    for name, code in (("lo", args.code_lo), ("hi", args.code_hi)):
        if not 0 <= code <= 31:
            sys.exit("load code %s (%d) out of range 0-31" % (name, code))

    csv_path = args.csv or ("load_step_%s.csv"
                            % datetime.now().strftime("%Y%m%d_%H%M%S"))
    rows = []
    t0 = time.time()

    def log_row(code, read):
        v_out, v_bgr, v_ota = read
        rows.append({
            "t_s": round(time.time() - t0, 3),
            "code": code,
            "r_load_ohm": round(load_ohms(code), 3)
                           if code else float("inf"),
            "v_out": round(v_out, 6),
            "v_bgr": round(v_bgr, 6),
            "v_ota": round(v_ota, 6),
            "i_load_mA": round(load_current_ma(code, v_out), 3),
        })
        r = rows[-1]
        print("[%7.2fs] code %2d  R=%7.1f ohm  I~%5.1f mA  "
              "VOUT=%.4f  V_BGR=%.4f  V_OTA=%.4f"
              % (r["t_s"], code, r["r_load_ohm"], r["i_load_mA"],
                 v_out, v_bgr, v_ota))

    pico = Pico(args.pico_port)
    try:
        print("Pico only -- the supply is untouched. Make sure VIN is on.")
        print("Low load:  code %d (~%.1f mA at 1.2 V)"
              % (args.code_lo, load_current_ma(args.code_lo)))
        print("High load: code %d (~%.1f mA at 1.2 V)"
              % (args.code_hi, load_current_ma(args.code_hi)))
        print("Watch VOUT on the scope (falling-edge trigger, 1 ms/div).")
        print("Ctrl-C to stop; the load returns to code %d." % args.code_lo)

        # Baseline at the low load.
        read = pico.set_load(args.code_lo)
        if read:
            log_row(args.code_lo, read)
        time.sleep(args.dwell)

        cycle = 0
        while True:
            # Step up.
            read = pico.set_load(args.code_hi)
            if read:
                log_row(args.code_hi, read)
            if args.single:
                print("Single step done; holding at code %d." % args.code_hi)
                break
            time.sleep(args.dwell)
            # Step back down.
            read = pico.set_load(args.code_lo)
            if read:
                log_row(args.code_lo, read)
            time.sleep(args.dwell)
            cycle += 1
            if args.cycles and cycle >= args.cycles:
                print("Completed %d cycle(s)." % cycle)
                break
    except KeyboardInterrupt:
        print("\nStopped by user.")
    finally:
        # Leave the LDO at the minimum regulating load.
        try:
            pico.set_load(args.code_lo)
            print("Load returned to code %d (~%.1f mA)."
                  % (args.code_lo, load_current_ma(args.code_lo)))
        except Exception as e:
            print("Could not return the load to code %d: %s"
                  % (args.code_lo, e))
        pico.close()

    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["t_s", "code", "r_load_ohm",
                                          "v_out", "v_bgr", "v_ota",
                                          "i_load_mA"])
        w.writeheader()
        w.writerows(rows)
    print("Logged %d rows to %s" % (len(rows), csv_path))


if __name__ == "__main__":
    main()
