#!/usr/bin/env python3
"""
Control a dual-output DC power supply over RS-232 with PyVISA.

No GPIB driver needed: pyvisa-py talks to the USB-serial adapter directly
(pyserial). The SCPI commands are identical to the GPIB version — only the
transport changed.

Install:   pip install pyvisa pyvisa-py pyserial

Find your port:
  python control_supply_rs232.py --list   # shows ASRL/dev/cu.usbserial-XXXX::INSTR
  ls /dev/cu.usbserial*                    # macOS (same ports)

Setup on the supply (do this once, front panel — E3648A User's Guide ch. 3):
  I/O Config key -> turn knob to RS-232 -> I/O Config -> baud 9600
  (factory) -> I/O Config -> parity None / 8 data bits (factory) ->
  I/O Config -> SAVED. Only one interface at a time (GPIB is factory
  default); the choice is stored in non-volatile memory.
  Serial params are fixed on the supply: 9600 baud, 8 data bits, no
  parity, 1 start bit, 2 stop bits — the script matches all of these.
  Cable: the supply and the computer are both DTE, so you need a
  null-modem (crossover) cable, not straight-through (Agilent 34398A).

Examples:
  python control_supply_rs232.py --list
  python control_supply_rs232.py --port /dev/cu.usbserial-BG04DBY1 --v1 1 --i1 0.1 --on
  python control_supply_rs232.py --port /dev/cu.usbserial-BG04DBY1 --v1 1 --i1 0.1 --v2 3 --i2 0.05 --on --measure
  python control_supply_rs232.py --port /dev/cu.usbserial-BG04DBY1 --off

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
    p.add_argument("--port", default="/dev/cu.usbserial-XXXX",
                   help="serial port for the RS-232 adapter (see `ls /dev/cu.usbserial*`)")
    p.add_argument("--addr", default=None,
                   help="full VISA address; overrides --port (e.g. GPIB0::5::INSTR)")
    p.add_argument("--baud", type=int, default=9600,
                   help="RS-232 baud rate (must match the supply's I/O config)")
    p.add_argument("--style", choices=["select", "channel"], default="select")
    p.add_argument("--v1", type=float, help="output 1 voltage (V)")
    p.add_argument("--i1", type=float, default=0.1, help="output 1 current limit (A)")
    p.add_argument("--v2", type=float, help="output 2 voltage (V)")
    p.add_argument("--i2", type=float, default=0.1, help="output 2 current limit (A)")
    p.add_argument("--on", action="store_true", help="enable outputs after setting")
    p.add_argument("--off", action="store_true", help="disable outputs")
    p.add_argument("--measure", action="store_true", help="read back V and I")
    args = p.parse_args()

    # Force the pyvisa-py backend ("@py"). With NI-VISA installed, a plain
    # ResourceManager() picks the IVI backend, which numbers serial ports
    # ASRL1/2/3 and cannot open pyvisa-py's path-based ASRL names.
    # RS-232 on macOS needs pyvisa-py + pyserial.
    try:
        rm = pyvisa.ResourceManager("@py")
    except (ValueError, OSError) as e:
        sys.exit(
            "Could not open the pyvisa-py backend.\n"
            "Run: pip install pyvisa-py pyserial\n"
            f"Underlying error: {e}"
        )
    if args.list:
        print(rm.list_resources())
        return

    addr = args.addr or f"ASRL{args.port}::INSTR"
    inst = rm.open_resource(addr)
    inst.timeout = 5000
    inst.write_termination = "\n"
    inst.read_termination = "\n"
    if addr.startswith("ASRL"):
        inst.baud_rate = args.baud
        inst.data_bits = 8
        inst.parity = pyvisa.constants.Parity.none
        inst.stop_bits = pyvisa.constants.StopBits.two  # E3648A: 2 stop bits, fixed
        inst.flow_control = pyvisa.constants.ControlFlow.none
    sup = Supply(inst, args.style)

    # Manual's RS-232 troubleshooting: put the supply in remote mode first.
    sup.w("SYSTem:REMote")
    time.sleep(0.2)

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
        sys.exit(f"VISA error: {e}\nRun with --list to see available resources.")
