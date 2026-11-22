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

Load: dropout depends on load current, so a curve is only meaningful at a
stated load. This script does NOT set the Pico's load-bank code — set the
load you want on the Pico first (code 0 = no load is the cleanest first
curve), pass it as --load-code so it is recorded in the CSV, and repeat
the sweep at another load if you want dropout vs load.

Two modes:
  auto   (default): talks to the Pico over USB-serial, sends 'r', parses
         the "v_out: ..., v_bgr: ..., v_ota: ..." line. Needs --pico-port
         (find it with `ls /dev/cu.usbserial*` — a different port from
         the supply's adapter and the scope's).
  manual (--manual): no Pico connection. At each step it pauses and you
         type the logger reading in yourself.

The supply side reuses control_supply_rs232.py: RS-232, pyvisa-py backend,
9600 baud, 8 data bits, no parity, 2 stop bits (E3648A fixed), "select"
command style (INSTRument:SELect OUTPut1). Output 1 is used; the output
is turned OFF at the end unless --leave-on is given.

Install: pip install pyvisa pyvisa-py pyserial

Examples:
  python dropout_sweep.py --pico-port /dev/cu.usbserial-YYYY --load-code 0
  python dropout_sweep.py --pico-port /dev/cu.usbserial-YYYY --load-code 1 --down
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


READ_RE = re.compile(
    r"v_out:\s*([0-9.]+).*?v_bgr:\s*([0-9.]+).*?v_ota:\s*([0-9.]+)"
)

# sets the pico at load code 9 (20mA output load)
def pico_write(ser):
    ser.reset_input_buffer()
    ser.write(b"i1\r\n")

def pico_read(ser, timeout=3.0):
    """Send 'r' to the Pico logger and parse its single-read line.

    Returns (v_out, v_bgr, v_ota) or None on timeout / no match.
    """
    ser.reset_input_buffer()
    ser.write(b"r\r\n")
    deadline = time.time() + timeout
    buf = b""
    while time.time() < deadline:
        chunk = ser.read(256)
        if chunk:
            buf += chunk
            m = READ_RE.search(buf.decode(errors="ignore"))
            if m:
                return tuple(float(x) for x in m.groups())
        else:
            time.sleep(0.05)
    return None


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
                   help="Pico load-bank code in effect (recorded only; this script does not set it)")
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
    ser = None
    if not args.manual:
        try:
            ser = serial.Serial(args.pico_port, args.pico_baud, timeout=0.2)
        except serial.SerialException as e:
            sys.exit(f"Could not open Pico port {args.pico_port}: {e}\n"
                     "Find it with `ls /dev/cu.usbserial*`, or use --manual.")
        print(f"Pico logger on {args.pico_port} at {args.pico_baud} baud")

    steps = vin_steps(args.vin_start, args.vin_stop, args.step, args.down)
    print(f"Sweeping VIN {steps[0]:.2f} -> {steps[-1]:.2f} V in {args.step:.2f} V "
          f"steps, dwell {args.dwell} s, load code {args.load_code} "
          f"(recorded only — set it on the Pico first)")
    print("vin_set,vin_meas,i_mA,v_out,v_bgr,v_ota,dropout_V")

    rows = []
    fieldnames = ["vin_set", "vin_meas", "i_supply_mA", "v_out", "v_bgr",
                  "v_ota", "dropout_V", "load_code"]
    try:
        with open(out_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            sup.set_output(1, steps[0], args.i1)
            sup.output(True)
            print("Output ON")

            # set pico output load
            pico_write(ser)
            print("Pico load SET")
            v_out, v_bgr, v_ota = pico_read(ser)
            print(f"{v_out:.4f},{v_bgr:.4f},{v_ota:.4f}")

            for vin in steps:
                sup.set_output(1, vin, args.i1)
                time.sleep(args.dwell)
                if args.manual:
                    reading = manual_read(vin)
                else:
                    reading = pico_read(ser)
                    if reading is None:
                        print(f"  no Pico reading at VIN={vin} "
                              "(check port/baud, or use --manual)")
                if reading is None:
                    v_out = v_bgr = v_ota = float("nan")
                else:
                    v_out, v_bgr, v_ota = reading
                row = {
                    "vin_set": vin,
                    "v_out": round(v_out, 6),
                    "v_bgr": round(v_bgr, 6),
                    "v_ota": round(v_ota, 6),
                    "dropout_V": round(vin - v_out, 4)
                    if v_out == v_out else float("nan"),
                    "load_code": args.load_code,
                }
                rows.append(row)
                w.writerow(row)
                f.flush()
                print(f"{vin:.2f},"
                      f"{v_out:.4f},{v_bgr:.4f},{v_ota:.4f},"
                      f"{row['dropout_V']:.4f}")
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
        if ser is not None:
            ser.close()

    print(f"\nSaved {len(rows)} rows to {out_path}")
    res = dropout_analysis(rows)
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
