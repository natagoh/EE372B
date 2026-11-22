#!/usr/bin/env python3
"""
Control a dual-output DC power supply over GPIB with PyVISA + NI-VISA.

Same commands and flags as control_supply_rs232.py — only the transport
changed back to GPIB. On macOS the GPIB backend is NI-VISA; the
linux-gpib / gpib-ctypes / pyvisa-py route does not work (pyvisa-py cannot
find libgpib on macOS), so do NOT use pyvisa-py for this script.

Setup (once):
  1. Install NI-VISA for macOS from ni.com (runtime is enough).
     If your adapter is Keysight (e.g. 82357B), install Keysight IO
     Libraries Suite instead — the script is the same.
  2. pip install -U pyvisa           # plain pyvisa, NOT pyvisa-py.
     You need PyVISA 1.14.1 or newer (1.16.x is current). PyVISA 1.14.0
     is broken for GPIB: it looks for a separate "pyvisa-ni" package
     that was never published, so `pip install pyvisa_ni` finds nothing.
     Upgrading PyVISA fixes it — the IVI (NI-VISA) backend is built
     into current PyVISA, no extra package needed.
     pip uninstall pyvisa-py gpib-ctypes   # so nothing grabs the wrong backend
  3. On the supply front panel: I/O config -> interface GPIB, note the
     GPIB address (default 5 here; change with --addr if yours differs).
  4. Check it is visible:
       pyvisa-info                     # should list the IVI backend and library
       python control_supply_gpib.py --list

Examples:
  python control_supply_gpib.py --list
  python control_supply_gpib.py --v1 1.8 --i1 0.2 --on --measure
  python control_supply_gpib.py --v1 1.8 --i1 0.2 --v2 5 --i2 0.1 --on --measure
  python control_supply_gpib.py --off
  python control_supply_gpib.py --addr GPIB0::7::INSTR --v1 1.8 --i1 0.2 --on

Command styles (use --style to match your supply's programming guide):
  select  : INSTrument:SELect OUTPut1, then VOLTage/CURRent   (HP/Agilent E3646A, E3649A, E3620A-type)
  channel : VOLTage 5,(@1)                                    (Keysight E36300 series and newer)

IMPORTANT: for 'select' style supplies, OUTPut ON/OFF switches BOTH outputs together.
"""

import argparse
import sys
import time

import pyvisa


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


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--list", action="store_true", help="list VISA resources and exit")
    p.add_argument("--addr", default="GPIB0::6::INSTR",
                   help="VISA address of the supply (check the front-panel GPIB address)")
    p.add_argument("--style", choices=["select", "channel"], default="select")
    p.add_argument("--v1", type=float, help="output 1 voltage (V)")
    p.add_argument("--i1", type=float, default=0.1, help="output 1 current limit (A)")
    p.add_argument("--v2", type=float, help="output 2 voltage (V)")
    p.add_argument("--i2", type=float, default=0.1, help="output 2 current limit (A)")
    p.add_argument("--on", action="store_true", help="enable outputs after setting")
    p.add_argument("--off", action="store_true", help="disable outputs")
    p.add_argument("--measure", action="store_true", help="read back V and I")
    args = p.parse_args()

    # Plain ResourceManager() auto-selects the IVI (NI-VISA) backend when
    # an IVI library is installed, and falls back to pyvisa-py otherwise.
    # Do NOT pass "@ni": current PyVISA names the backend "ivi", and
    # "@ni" fails. (PyVISA 1.14.0 is the one version where the IVI
    # backend was split into a never-published "pyvisa-ni" package;
    # upgrading PyVISA is the fix, not installing pyvisa_ni.)
    try:
        rm = pyvisa.ResourceManager()
    except (ValueError, OSError) as e:
        sys.exit(
            "Could not open a VISA backend.\n"
            "Install NI-VISA for macOS from ni.com (or Keysight IO Libraries\n"
            "for a Keysight adapter), then `pip install -U pyvisa` (1.14.1+,\n"
            "not 1.14.0) — plain pyvisa, not pyvisa-py.\n"
            f"Underlying error: {e}"
        )
    try:
        print("Backend:", rm.visalib)
    except Exception:
        pass

    if args.list:
        print(rm.list_resources())
        return

    inst = rm.open_resource(args.addr)
    inst.timeout = 5000
    inst.write_termination = "\n"
    inst.read_termination = "\n"
    sup = Supply(inst, args.style)

    print("Instrument:", sup.q("*IDN?"))

    if args.off:
        sup.output(False)
        print("Outputs OFF")
        print("Errors:", sup.errors() or "none")
        return

    # Program values with outputs in their current state, limits first
    if args.v1 is not None:
        sup.set_output(1, args.v1, args.i1)
        print(f"Output 1 set: {args.v1} V, limit {args.i1} A")
    if args.v2 is not None:
        sup.set_output(2, args.v2, args.i2)
        print(f"Output 2 set: {args.v2} V, limit {args.i2} A")

    if args.on:
        sup.output(True)
        print("Outputs ON")
        time.sleep(0.5)  # let outputs settle

    if args.measure:
        for ch in (1, 2):
            v, i = sup.measure(ch)
            print(f"Output {ch}: {v:.4f} V, {i:.4f} A")

    errs = sup.errors()
    print("Errors:", errs or "none")
    inst.close()


if __name__ == "__main__":
    try:
        main()
    except pyvisa.errors.VisaIOError as e:
        sys.exit(
            f"VISA error: {e}\n"
            "Run with --list to see available resources. If the supply is not\n"
            "listed, check the adapter is plugged in, NI-VISA is installed,\n"
            "and the supply's front-panel GPIB address matches --addr."
        )
