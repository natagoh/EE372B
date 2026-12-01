#!/usr/bin/env python3
"""
Dropout sweep for the EE372 custom LDO: step VIN on the Agilent E3648A
and read VOUT / V_BGR / V_OTA from the Pico/ADS1220 logger at each step.

Yes — VOUT vs VIN is the dropout measurement. Sweep VIN and find the knee
where VOUT leaves regulation; dropout is VIN - VOUT at that knee. (Nov 9
already gave ~0.31 V; this sweep refines it with 0.1 V steps.)

Dwell: 10 ms per step is NOT long enough. The E3648A needs up to ~90 ms
to settle its own output after a step, and the LDO at light load takes
~200 ms for VOUT to settle after a VIN change (measured Nov 20 — the loop
is discharge-limited with no load). Default dwell is 0.5 s per step; 0.2 s
is the floor, and only with >= 5 mA of load.

Load: dropout depends on load current, so each curve is at a stated load.
The script sets the Pico load-bank code itself ('l<code>' command; needs
main.py with the stdin command loop, VSCodium disconnected):
  --load-code N        one load (default 0 = no load)
  --load-codes 1,2,4   several loads in one run: for each code, VIN goes back
                       to the top of the range, the load is switched and
                       allowed to settle (--load-settle), then VIN is swept.
                       All loads go into one CSV (load_code, r_load_ohm,
                       i_load_mA columns).
Readings come from re-sending 'l<code>' at each step (same load, fresh
4-sample average, VOUT/V_BGR/V_OTA to 6 decimals). Codes > 15 (31.6 ohm
branch, ~38-63 mA) are refused unless --allow-high.
Load currents per code (corrected branch values, VOUT ~1.2 V):
  1: 1.2 mA  2: 4.9  3: 6.1  4: 9.7  5: 10.9  6: 14.4  7: 15.6
  12: 19.1  13: 20.3  14: 23.6  15: 24.9   (8-11 repeat 4-7)

Two modes:
  auto   (default): talks to the Pico over USB-serial. Needs --pico-port
         (find it with `ls /dev/cu.usbmodem*`).
  manual (--manual): no Pico connection, single load only. At each step it
         pauses and you type the logger reading in yourself.

The supply side reuses control_supply_rs232.py: RS-232, pyvisa-py backend,
9600 baud, 8 data bits, no parity, 2 stop bits (E3648A fixed), "select"
command style (INSTRument:SELect OUTPut1). Output 1 is used; the output
is turned OFF at the end unless --leave-on is given.

Install: pip install pyvisa pyvisa-py pyserial

Examples:
  python dropout_sweep.py --pico-port /dev/cu.usbmodem101 --load-codes 1,2,4,6,12,14,15 --vin-start 1.0 --vin-stop 1.8 --step 0.01 --down
  python dropout_sweep.py --pico-port /dev/cu.usbmodem101 --load-code 1 --down
  python dropout_sweep.py --manual --load-code 0
  python dropout_sweep.py --port /dev/cu.usbserial-BG04DBY1 --pico-port /dev/cu.usbmodem11201 --vin-start 1.0 --vin-stop 1.8 --step 0.01 --dwell 0.5 --down
"""

import argparse
import csv
import re
import statistics
import sys
import time
from datetime import datetime

import pyvisa
import serial

from capture_load_regulation import MAX_SAFE_CODE, Pico, parse_codes


class Supply:
    def __init__(self, inst, style):
        self.inst = inst
        self.style = style

    def w(self, cmd):
        self.inst.write(cmd)

    def q(self, cmd):
        return self.inst.query(cmd).strip()

    def set_output(self, ch, volts, amps):
        """Set current limit first, then voltage."""
        if self.style == "select":
            self.w(f"INSTrument:SELect OUTPut{ch}")
            self.w(f"CURRent {amps}")
            self.w(f"VOLTage {volts}")
        else:
            self.w(f"CURRent {amps},(@{ch})")
            self.w(f"VOLTage {volts},(@{ch})")

    def output(self, on, ch=None):
        state = "ON" if on else "OFF"
        if self.style == "select" or ch is None:
            self.w(f"OUTPut {state}")
        else:
            self.w(f"OUTPut {state},(@{ch})")

    def measure(self, ch):
        if self.style == "select":
            self.w(f"INSTrument:SELect OUTPut{ch}")
            v = self.q("MEASure:VOLTage?")
            i = self.q("MEASure:CURRent?")
        else:
            v = self.q(f"MEASure:VOLTage? (@{ch})")
            i = self.q(f"MEASure:CURRent? (@{ch})")
        return float(v), float(i)

    def errors(self):
        errs = []
        for _ in range(10):
            e = self.q("SYSTem:ERRor?")
            if e.startswith("+0") or e.startswith("0,"):
                break
            errs.append(e)
        return errs


def manual_read(vin):
    """Ask the user to type the logger reading for this step."""
    try:
        s = input(
            f"  VIN={vin:.2f} V — send 'r' to the Pico logger, then type "
            "v_out [v_bgr v_ota] (Enter to skip): "
        ).strip()
    except EOFError:
        return None
    if not s:
        return None
    parts = s.replace(",", " ").split()
    try:
        vals = [float(x) for x in parts[:3]]
    except ValueError:
        print("  could not parse that, skipping step")
        return None
    while len(vals) < 3:
        vals.append(float("nan"))
    return tuple(vals)


def vin_steps(start, stop, step, down):
    n = round(abs(stop - start) / step)
    direction = 1 if stop >= start else -1
    vals = [round(start + direction * k * step, 3) for k in range(n + 1)]
    if down and vals[0] < vals[-1]:
        vals.reverse()
    if not down and vals[0] > vals[-1]:
        vals.reverse()
    return vals


def dropout_analysis(rows):
    """Find the knee: lowest VIN where VOUT is still in regulation.

    Nominal VOUT = median of the 3 highest-VIN readings (regulated end).
    Knee = first VIN, scanning down, where VOUT falls >1% below nominal.
    """
    good = [r for r in rows if r["v_out"] == r["v_out"]]  # drop NaNs
    if len(good) < 3:
        return None
    top = sorted(good, key=lambda r: r["vin_set"], reverse=True)[:3]
    nominal = statistics.median(r["v_out"] for r in top)
    for r in sorted(good, key=lambda r: r["vin_set"], reverse=True):
        if r["v_out"] < nominal - 0.012:
            return {
                "nominal": nominal,
                "knee_vin": r["vin_set"],
                "knee_vout": r["v_out"],
                "dropout": r["vin_set"] - r["v_out"],
            }
    return {"nominal": nominal, "knee_vin": None, "knee_vout": None, "dropout": None}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", default="/dev/cu.usbserial-BG04DBY1",
                   help="serial port for the E3648A RS-232 adapter")
    p.add_argument("--baud", type=int, default=9600)
    p.add_argument("--style", choices=["select", "channel"], default="select")
    p.add_argument("--i1", type=float, default=0.2,
                   help="output 1 current limit (A); 0.2 A stays clear of the ~45 mA clamp")
    p.add_argument("--vin-start", type=float, default=1.0)
    p.add_argument("--vin-stop", type=float, default=1.8)
    p.add_argument("--step", type=float, default=0.1)
    p.add_argument("--down", action="store_true",
                   help="sweep high to low (the textbook dropout direction)")
    p.add_argument("--dwell", type=float, default=0.5,
                   help="seconds to wait at each VIN before reading (default 0.5; 0.2 minimum)")
    p.add_argument("--pico-port", default=None,
                   help="USB-serial port for the Pico logger (required unless --manual)")
    p.add_argument("--pico-baud", type=int, default=9600,
                   help="baud rate of the Pico logger serial port")
    p.add_argument("--manual", action="store_true",
                   help="no Pico connection; type each logger reading in by hand")
    p.add_argument("--load-code", type=int, default=0,
                   help="single load-bank code (used when --load-codes is not given); "
                        "set on the Pico unless --manual")
    p.add_argument("--load-codes", default=None,
                   help="sweep VIN at each of these load codes, e.g. '1,2,4,6,12,14,15' "
                        "(1.2, 4.9, 9.7, 14.4, 19.1, 23.6, 24.9 mA). One CSV, load_code column. "
                        "Readings via the Pico 'l<code>' command (VOUT to 6 decimals).")
    p.add_argument("--load-settle", type=float, default=1.0,
                   help="wait after switching the load code, at the top VIN (s)")
    p.add_argument("--allow-high", action="store_true",
                   help=f"allow load codes > {MAX_SAFE_CODE} (31.6 ohm branch, ~38-63 mA)")
    p.add_argument("--out", default=None,
                   help="CSV output path (default dropout_sweep_YYYYMMDD-HHMMSS.csv)")
    p.add_argument("--leave-on", action="store_true",
                   help="leave the supply output on at the end (default: turn it off)")
    args = p.parse_args()

    if args.dwell < 0.2:
        print("WARNING: dwell under 0.2 s is too short — the supply needs "
              "~90 ms to settle and the LDO ~200 ms at light load. "
              "Using 0.2 s.")
        args.dwell = 0.2

    codes = parse_codes(args.load_codes) if args.load_codes else [args.load_code]
    if any(not 0 <= c <= 31 for c in codes):
        sys.exit("Load codes must be 0-31.")
    if any(c > MAX_SAFE_CODE for c in codes) and not args.allow_high:
        sys.exit(f"Codes > {MAX_SAFE_CODE} use the 31.6 ohm branch (~38-63 mA), beyond what this "
                 "LDO has been tested at. Add --allow-high if you're sure.")
    if args.manual and len(codes) > 1:
        sys.exit("--load-codes needs the Pico connection (not --manual).")

    if not args.manual and not args.pico_port:
        sys.exit("Give --pico-port for the Pico logger, or --manual to type "
                 "the readings in by hand.")

    out_path = args.out or (
        f"dropout_sweep_{datetime.now():%Y%m%d-%H%M%S}.csv"
    )

    # --- supply (RS-232, pyvisa-py backend) ---
    try:
        rm = pyvisa.ResourceManager("@py")
    except (ValueError, OSError) as e:
        sys.exit(f"Could not open the pyvisa-py backend: {e}\n"
                 "Run: pip install pyvisa-py pyserial")
    inst = rm.open_resource(f"ASRL{args.port}::INSTR")
    inst.timeout = 5000
    inst.write_termination = "\n"
    inst.read_termination = "\n"
    inst.baud_rate = args.baud
    inst.data_bits = 8
    inst.parity = pyvisa.constants.Parity.none
    inst.stop_bits = pyvisa.constants.StopBits.two  # E3648A: 2 stop bits, fixed
    inst.flow_control = pyvisa.constants.ControlFlow.none
    sup = Supply(inst, args.style)
    sup.w("SYSTem:REMote")
    time.sleep(0.2)
    print("Supply:", sup.q("*IDN?"))

    # --- Pico logger (plain serial, auto mode only) ---
    pico = None
    if not args.manual:
        pico = Pico(args.pico_port)        # exits with a hint if the port is busy
        print(f"Pico logger on {args.pico_port}")

    steps = vin_steps(args.vin_start, args.vin_stop, args.step, args.down)
    v_top = max(steps)
    print(f"Sweeping VIN {steps[0]:.2f} -> {steps[-1]:.2f} V in {args.step:.2f} V "
          f"steps, dwell {args.dwell} s, load codes {codes}")

    rows = []
    fieldnames = ["vin_set", "vin_meas", "i_supply_mA", "v_out", "v_bgr",
                  "v_ota", "dropout_V", "load_code", "r_load_ohm", "i_load_mA"]
    try:
        with open(out_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            if pico is not None:
                # make sure the Pico answers before powering anything (load -> first code)
                pico.load_row(codes[0])
                print(f"Pico answering (load code {codes[0]})")
            sup.set_output(1, v_top, args.i1)
            sup.output(True)
            print("Output ON")

            for code in codes:
                # switch the load at the top of the VIN range, then let it settle
                sup.set_output(1, v_top, args.i1)
                time.sleep(args.dwell)
                r_ohm = None
                if pico is not None:
                    _, r_ohm, *_ = pico.load_row(code)
                    time.sleep(args.load_settle)
                print(f"\n== load code {code}"
                      + (f" ({r_ohm:g} ohm)" if r_ohm else " (set by hand, --manual)"))
                print("vin_set,v_out,v_bgr,v_ota,i_load_mA,dropout_V")

                for vin in steps:
                    sup.set_output(1, vin, args.i1)
                    time.sleep(args.dwell)
                    i_ma = float("nan")
                    if args.manual:
                        reading = manual_read(vin)
                    else:
                        try:
                            # re-sending the same code doesn't change the load; it returns a
                            # fresh 4-sample-average reading with VOUT to 6 decimals
                            _, r_ohm, v_out, v_bgr, v_ota, _ = pico.load_row(code)
                            reading = (v_out, v_bgr, v_ota)
                        except RuntimeError as e:
                            print(f"  no Pico reading at VIN={vin}: {e}")
                            reading = None
                    if reading is None:
                        v_out = v_bgr = v_ota = float("nan")
                    else:
                        v_out, v_bgr, v_ota = reading
                        if r_ohm and r_ohm != float("inf"):
                            i_ma = v_out / r_ohm * 1e3
                        elif r_ohm == float("inf"):
                            i_ma = 0.0
                    row = {
                        "vin_set": vin,
                        "v_out": round(v_out, 6),
                        "v_bgr": round(v_bgr, 6),
                        "v_ota": round(v_ota, 6),
                        "dropout_V": round(vin - v_out, 4)
                        if v_out == v_out else float("nan"),
                        "load_code": code,
                        "r_load_ohm": r_ohm if r_ohm is not None else "",
                        "i_load_mA": round(i_ma, 4) if i_ma == i_ma else "",
                    }
                    rows.append(row)
                    w.writerow(row)
                    f.flush()
                    print(f"{vin:.2f},{v_out:.6f},{v_bgr:.6f},{v_ota:.6f},"
                          f"{i_ma:.3f},{row['dropout_V']:.4f}")
                sup.set_output(1, v_top, args.i1)   # back to the top before the next code
    except KeyboardInterrupt:
        print("\nInterrupted — turning output off.")
    finally:
        if not args.leave_on:
            try:
                sup.output(False)
                print("Output OFF")
            except Exception:
                pass
        try:
            print("Errors:", sup.errors() or "none")
        except Exception:
            pass
        inst.close()
        if pico is not None:
            try:
                pico.load_row(1)
                print("Pico load back to code 1 (~1.2 mA)")
            except Exception as e:
                print(f"Could not reset Pico load: {e}")
            pico.close()

    print(f"\nSaved {len(rows)} rows to {out_path}")
    for code in codes:
        sub = [r for r in rows if r["load_code"] == code]
        if not sub:
            continue
        print(f"code {code}: ", end="")
        report(dropout_analysis(sub))


def report(res):
    if res is None:
        print("Not enough good readings to find the knee.")
    elif res["knee_vin"] is None:
        print(f"VOUT stayed in regulation (nominal {res['nominal']:.4f} V) "
              "across the whole sweep — the knee is below 1.0 V VIN.")
    else:
        print(f"Nominal VOUT {res['nominal']:.4f} V; knee at VIN "
              f"{res['knee_vin']:.2f} V (VOUT {res['knee_vout']:.4f} V); "
              f"dropout = {res['dropout']:.3f} V.")


if __name__ == "__main__":
    main()
