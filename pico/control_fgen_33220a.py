#!/usr/bin/env python3
"""
Control an Agilent/Keysight 33220A function/arbitrary waveform generator over
USB (USBTMC) with PyVISA + NI-VISA. Same VISA setup as control_supply_gpib.py.

The 33220A shows up as USB0::0x0957::0x0407::<serial>::INSTR; if --addr is
not given, the script finds it automatically.

Examples:
  python control_fgen_33220a.py --list
  python control_fgen_33220a.py --status
  python control_fgen_33220a.py --func SIN --freq 1e3 --vpp 1 --offset 0 --on
  python control_fgen_33220a.py --func SQU --freq 10e3 --low 0 --high 3.3 --duty 25 --on
  python control_fgen_33220a.py --func PULS --freq 1e3 --low 0 --high 1.8 --width 10e-6 --on
  python control_fgen_33220a.py --func DC --offset 1.2 --load INF --on
  python control_fgen_33220a.py --off

Amplitude notes:
  --load sets what the generator ASSUMES is connected (default 50 ohm, the
  instrument's power-on setting). Into a high-impedance load (scope, LDO input,
  pico ADC) use --load INF, otherwise the real voltage is 2x what you asked for.
  Use either --vpp/--offset OR --high/--low, not both.
"""

import argparse
import sys
import time

import pyvisa

FUNCS = ["SIN", "SQU", "RAMP", "PULS", "NOIS", "DC", "USER"]


def find_33220a(rm):
    for r in rm.list_resources():
        if "0X0957::0X0407" in r.upper():   # Agilent vendor ID, 33220A product ID
            return r
    return None


def errors(inst):
    errs = []
    for _ in range(20):
        e = inst.query("SYSTem:ERRor?").strip()
        if e.startswith("+0") or e.startswith("0,"):
            break
        errs.append(e)
    return errs


def status(inst):
    q = lambda c: inst.query(c).strip()
    print("Function :", q("FUNCtion?"))
    print("Frequency:", q("FREQuency?"), "Hz")
    print("Amplitude:", q("VOLTage?"), q("VOLTage:UNIT?"))
    print("Offset   :", q("VOLTage:OFFSet?"), "V")
    print("High/Low :", q("VOLTage:HIGH?"), "/", q("VOLTage:LOW?"), "V")
    print("Load     :", q("OUTPut:LOAD?"), "ohm (9.9E37 = high-Z)")
    print("Output   :", "ON" if q("OUTPut?") == "1" else "OFF")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--list", action="store_true", help="list VISA resources and exit")
    p.add_argument("--addr", help="VISA address (default: auto-find the 33220A)")
    p.add_argument("--func", type=str.upper, choices=FUNCS, help="waveform shape")
    p.add_argument("--freq", type=float, help="frequency (Hz)")
    p.add_argument("--vpp", type=float, help="amplitude (Vpp)")
    p.add_argument("--offset", type=float, help="DC offset (V)")
    p.add_argument("--high", type=float, help="high level (V), use with --low")
    p.add_argument("--low", type=float, help="low level (V), use with --high")
    p.add_argument("--duty", type=float, help="square-wave duty cycle (%%)")
    p.add_argument("--symmetry", type=float, help="ramp symmetry (%%), 100 = rising sawtooth")
    p.add_argument("--width", type=float, help="pulse width (s)")
    p.add_argument("--edge", type=float, help="pulse edge time (s), 5e-9 min")
    p.add_argument("--load", help="output load: ohms (1-10000) or INF for high-Z")
    p.add_argument("--on", action="store_true", help="enable output after setting")
    p.add_argument("--off", action="store_true", help="disable output")
    p.add_argument("--reset", action="store_true", help="*RST to power-on defaults first")
    p.add_argument("--status", action="store_true", help="print current settings")
    args = p.parse_args()

    if (args.vpp is not None or args.offset is not None) and \
            (args.high is not None or args.low is not None) and args.func != "DC":
        sys.exit("Use either --vpp/--offset or --high/--low, not both.")

    try:
        rm = pyvisa.ResourceManager()
    except (ValueError, OSError) as e:
        sys.exit("Could not open a VISA backend (install NI-VISA, "
                 f"`pip install -U pyvisa`).\nUnderlying error: {e}")

    if args.list:
        print(rm.list_resources())
        return

    addr = args.addr or find_33220a(rm)
    if addr is None:
        sys.exit("No 33220A found. Check the USB cable / power, then run --list.\n"
                 f"Resources seen: {rm.list_resources()}")

    inst = rm.open_resource(addr)
    inst.timeout = 5000
    inst.write_termination = "\n"
    inst.read_termination = "\n"
    w = inst.write

    print("Instrument:", inst.query("*IDN?").strip())
    w("*CLS")

    if args.off:
        w("OUTPut OFF")
        print("Output OFF")
        print("Errors:", errors(inst) or "none")
        inst.close()
        return

    if args.reset:
        w("*RST")
        inst.query("*OPC?")

    # Load first: it changes how amplitude/offset values are interpreted
    if args.load is not None:
        w(f"OUTPut:LOAD {'INFinity' if args.load.upper().startswith('INF') else args.load}")

    if args.func:
        w(f"FUNCtion {args.func}")
    if args.freq is not None and args.func != "DC":
        w(f"FREQuency {args.freq}")

    if args.vpp is not None:
        w("VOLTage:UNIT VPP")
        w(f"VOLTage {args.vpp}")
    if args.offset is not None:
        w(f"VOLTage:OFFSet {args.offset}")
    if args.high is not None and args.low is not None:
        # Set in an order that never asks for high < low mid-way
        cur_low = float(inst.query("VOLTage:LOW?"))
        if args.high > cur_low:
            w(f"VOLTage:HIGH {args.high}")
            w(f"VOLTage:LOW {args.low}")
        else:
            w(f"VOLTage:LOW {args.low}")
            w(f"VOLTage:HIGH {args.high}")
    elif args.high is not None or args.low is not None:
        sys.exit("--high and --low must be given together.")

    if args.duty is not None:
        w(f"FUNCtion:SQUare:DCYCle {args.duty}")
    if args.symmetry is not None:
        w(f"FUNCtion:RAMP:SYMMetry {args.symmetry}")
    if args.width is not None:
        w(f"PULSe:WIDTh {args.width}")
    if args.edge is not None:
        w(f"PULSe:TRANsition {args.edge}")

    if args.on:
        w("OUTPut ON")
        time.sleep(0.1)

    if args.status or args.on or args.func:
        status(inst)

    errs = errors(inst)
    print("Errors:", errs or "none")
    if errs:
        print("(A setting outside the 33220A's limits is clipped or ignored — "
              "see the error text above.)")
    inst.close()


if __name__ == "__main__":
    try:
        main()
    except pyvisa.errors.VisaIOError as e:
        sys.exit(f"VISA error: {e}\nRun with --list to check the generator is visible.")
