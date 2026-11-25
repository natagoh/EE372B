#!/usr/bin/env python3
"""
Read a trace from an HP/Agilent spectrum analyzer over GPIB (PyVISA + NI-VISA)
and save it as CSV (frequency_hz, amplitude) plus an optional plot.

Same VISA setup as control_supply_gpib.py (NI-VISA installed, plain
`pip install -U pyvisa matplotlib`, no pyvisa-py).

Two command languages are supported:
  hpsa : classic HP spectrum-analyzer language (8560E/EC series, 8590 series,
         8562/8563, and ESA in HP-language mode). Uses ID?, FA?, FB?, TRA? ...
  scpi : SCPI analyzers (Agilent ESA E44xx, PSA E44xx, etc.).
  auto : (default) try ID? first, fall back to *IDN?.

Examples:
  python read_spectrum_gpib.py --list
  python read_spectrum_gpib.py                      # auto-finds HP85xx (else GPIB0::8), reads trace A
  python read_spectrum_gpib.py --single --peak      # take a fresh sweep, report peak
  python read_spectrum_gpib.py --trace B --out spur.csv --no-plot
  python read_spectrum_gpib.py --addr GPIB0::18::INSTR --lang scpi
"""

import argparse
import csv
import sys

import pyvisa


class HPSA:
    """Classic HP spectrum analyzer language (8560/8590 family)."""

    lang = "hpsa"

    def __init__(self, inst):
        self.inst = inst

    def q(self, cmd):
        return self.inst.query(cmd + ";").strip()

    def w(self, cmd):
        self.inst.write(cmd + ";")

    def ident(self):
        return self.q("ID?")

    def single_sweep(self):
        # Single-sweep mode, trigger one sweep, wait for it to finish
        self.w("SNGLS")
        self.w("TS")
        self.q("DONE?")

    def continuous(self):
        self.w("CONTS")

    def settings(self):
        return {
            "start_hz": float(self.q("FA?")),
            "stop_hz": float(self.q("FB?")),
            "rbw_hz": float(self.q("RB?")),
            "vbw_hz": float(self.q("VB?")),
            "ref_level": float(self.q("RL?")),
            "sweep_time_s": float(self.q("ST?")),
            "units": self.q("AUNITS?"),
        }

    def trace(self, which):
        self.w("TDF P")  # ASCII decimal, values in the current amplitude units
        raw = self.q(f"TR{which}?")
        return [float(x) for x in raw.replace("\n", ",").split(",") if x.strip()]

    def peak(self):
        self.w("MKPK HI")
        return float(self.q("MKF?")), float(self.q("MKA?"))


class SCPI:
    """SCPI spectrum analyzers (ESA / PSA)."""

    lang = "scpi"

    def __init__(self, inst):
        self.inst = inst

    def q(self, cmd):
        return self.inst.query(cmd).strip()

    def w(self, cmd):
        self.inst.write(cmd)

    def ident(self):
        return self.q("*IDN?")

    def single_sweep(self):
        self.w(":INITiate:CONTinuous OFF")
        self.w(":INITiate:IMMediate")
        self.q("*OPC?")

    def continuous(self):
        self.w(":INITiate:CONTinuous ON")

    def settings(self):
        return {
            "start_hz": float(self.q(":FREQuency:STARt?")),
            "stop_hz": float(self.q(":FREQuency:STOP?")),
            "rbw_hz": float(self.q(":BANDwidth:RESolution?")),
            "vbw_hz": float(self.q(":BANDwidth:VIDeo?")),
            "ref_level": float(self.q(":DISPlay:WINDow:TRACe:Y:RLEVel?")),
            "sweep_time_s": float(self.q(":SWEep:TIME?")),
            "units": self.q(":UNIT:POWer?"),
        }

    def trace(self, which):
        n = {"A": 1, "B": 2, "C": 3}[which]
        self.w(":FORMat:DATA ASCii")
        raw = self.q(f":TRACe:DATA? TRACE{n}")
        return [float(x) for x in raw.split(",") if x.strip()]

    def peak(self):
        self.w(":CALCulate:MARKer1:STATe ON")
        self.w(":CALCulate:MARKer1:MAXimum")
        return (float(self.q(":CALCulate:MARKer1:X?")),
                float(self.q(":CALCulate:MARKer1:Y?")))


def detect(inst, lang):
    """Pick the command set. Old HP analyzers ignore *IDN?, so try ID? first."""
    if lang in ("hpsa", "auto"):
        sa = HPSA(inst)
        try:
            idn = sa.ident()
            if idn:
                return sa, idn
        except pyvisa.errors.VisaIOError:
            if lang == "hpsa":
                raise
            inst.clear()  # flush the failed query before trying SCPI
    sa = SCPI(inst)
    return sa, sa.ident()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--list", action="store_true", help="list VISA resources and exit")
    p.add_argument("--addr", default=None,
                   help="VISA address. Default: auto-pick an HP85xx USB/GPIB resource, "
                        "else GPIB0::8::INSTR")
    p.add_argument("--lang", choices=["auto", "hpsa", "scpi"], default="auto")
    p.add_argument("--trace", choices=["A", "B", "C"], default="A")
    p.add_argument("--single", action="store_true",
                   help="take a fresh single sweep before reading (then back to continuous)")
    p.add_argument("--peak", action="store_true", help="report the peak via marker")
    p.add_argument("--out", default="spectrum.csv")
    p.add_argument("--timeout", type=float, default=30.0,
                   help="VISA timeout in seconds (raise for slow sweeps / narrow RBW)")
    p.add_argument("--no-plot", action="store_true")
    args = p.parse_args()

    try:
        rm = pyvisa.ResourceManager()
    except (ValueError, OSError) as e:
        sys.exit(
            "Could not open a VISA backend. Install NI-VISA (or Keysight IO\n"
            "Libraries), then `pip install -U pyvisa` (not pyvisa-py).\n"
            f"Underlying error: {e}"
        )

    if args.list:
        print(rm.list_resources())
        return

    if args.addr is None:
        # USB-GPIB converters that enumerate as USBTMC (e.g. the HP8591E shows
        # up as USB0::0x03EB::0x2065::HP8591E::INSTR) name the resource after
        # the instrument, so look for an HP85xx first.
        resources = rm.list_resources()
        match = [r for r in resources if "HP85" in r.upper()]
        args.addr = match[0] if match else "GPIB0::8::INSTR"
    print("Opening:", args.addr)

    inst = rm.open_resource(args.addr)
    inst.timeout = int(args.timeout * 1000)
    inst.write_termination = "\n"
    inst.read_termination = "\n"
    inst.clear()

    sa, idn = detect(inst, args.lang)
    print(f"Instrument ({sa.lang}): {idn}")

    if args.single:
        print("Taking single sweep...")
        sa.single_sweep()

    s = sa.settings()
    amps = sa.trace(args.trace)
    n = len(amps)
    if n < 2:
        sys.exit(f"Got {n} trace points — check the trace is active / not blank.")
    step = (s["stop_hz"] - s["start_hz"]) / (n - 1)
    freqs = [s["start_hz"] + i * step for i in range(n)]

    print(f"Span {s['start_hz']/1e6:.6g} – {s['stop_hz']/1e6:.6g} MHz, {n} points")
    print(f"RBW {s['rbw_hz']:g} Hz, VBW {s['vbw_hz']:g} Hz, "
          f"ref {s['ref_level']:g} {s['units']}, sweep {s['sweep_time_s']:g} s")

    if args.peak:
        pf, pa = sa.peak()
        print(f"Peak: {pf/1e6:.6f} MHz, {pa:.2f} {s['units']}")

    if args.single:
        sa.continuous()
    inst.close()

    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow([f"# {idn}"])
        for k, v in s.items():
            w.writerow([f"# {k}", v])
        w.writerow(["frequency_hz", f"amplitude_{s['units'].lower()}"])
        w.writerows(zip(freqs, amps))
    print(f"Saved {n} points to {args.out}")

    if not args.no_plot:
        import matplotlib.pyplot as plt
        plt.plot([f / 1e6 for f in freqs], amps)
        plt.xlabel("Frequency (MHz)")
        plt.ylabel(f"Amplitude ({s['units']})")
        plt.title(f"Trace {args.trace} — RBW {s['rbw_hz']:g} Hz")
        plt.grid(True)
        plt.tight_layout()
        plt.show()


if __name__ == "__main__":
    try:
        main()
    except pyvisa.errors.VisaIOError as e:
        sys.exit(
            f"VISA error: {e}\n"
            "Run with --list to see what's on the bus. If the analyzer is missing,\n"
            "check its HP-IB address matches --addr. If it times out mid-read,\n"
            "raise --timeout or try --lang hpsa / --lang scpi explicitly."
        )
