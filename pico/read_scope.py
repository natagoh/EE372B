
#!/usr/bin/env python3
"""
Read channels 1 AND 2 from an Agilent/Keysight oscilloscope over RS-232 (SCPI)
from a SINGLE acquisition, so the two traces are time-aligned.

Install:   pip install pyserial matplotlib
Run:       python read_scope_both.py --port /dev/cu.usbserial-ABB83W3S --baud 9600
"""

import argparse
import csv
import sys
import time

import serial


def send(ser, cmd):
    ser.write((cmd + "\n").encode("ascii"))


def query_text(ser, cmd):
    send(ser, cmd)
    return ser.readline().decode("ascii", errors="replace").strip()


def read_block(ser):
    """Read an IEEE 488.2 definite-length binary block: #<n><len><data>."""
    head = ser.read(1)
    if head != b"#":
        raise RuntimeError(f"Expected '#', got {head!r}. Check baud/cable/command.")
    n_digits = int(ser.read(1))
    length = int(ser.read(n_digits))
    data = b""
    while len(data) < length:
        chunk = ser.read(length - len(data))
        if not chunk:
            raise RuntimeError("Timed out while reading waveform data.")
        data += chunk
    ser.read(1)  # trailing newline
    return data


def fetch_channel(ser, ch, points):
    """Pull and scale one channel from the scope's current acquisition."""
    send(ser, f":WAVeform:SOURce CHANnel{ch}")
    send(ser, ":WAVeform:FORMat BYTE")
    send(ser, f":WAVeform:POINts {points}")

    pre = query_text(ser, ":WAVeform:PREamble?").split(",")
    if len(pre) < 10:
        sys.exit(f"Bad preamble for channel {ch}: {pre}")
    xinc, xorg, xref = float(pre[4]), float(pre[5]), float(pre[6])
    yinc, yorg, yref = float(pre[7]), float(pre[8]), float(pre[9])

    send(ser, ":WAVeform:DATA?")
    raw = read_block(ser)

    volts = [(b - yref) * yinc + yorg for b in raw]
    times = [(i - xref) * xinc + xorg for i in range(len(raw))]
    print(f"CH{ch}: {len(raw)} samples, xinc {xinc:g} s, yinc {yinc:g} V")
    return times, volts


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", required=True)
    p.add_argument("--baud", type=int, default=9600)
    p.add_argument("--points", type=int, default=1000)
    p.add_argument("--out", default="both_channels.csv")
    p.add_argument("--no-plot", action="store_true")
    p.add_argument("--rtscts", action="store_true", help="enable hardware handshake")
    args = p.parse_args()

    ser = serial.Serial(
        port=args.port,
        baudrate=args.baud,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=10,
        rtscts=args.rtscts,
    )
    time.sleep(0.2)
    ser.reset_input_buffer()

    print("Scope ID:", query_text(ser, "*IDN?") or "(no reply - check settings)")

    # One acquisition for both channels, then read each back
    send(ser, ":DIGitize CHANnel1,CHANnel2")
    send(ser, "*OPC?")
    ser.readline()

    t1, v1 = fetch_channel(ser, 1, args.points)
    t2, v2 = fetch_channel(ser, 2, args.points)
    ser.close()

    # Both come from the same acquisition, so use CH1's time base
    n = min(len(t1), len(t2))
    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_s", "ch1_volts", "ch2_volts"])
        for i in range(n):
            w.writerow([t1[i], v1[i], v2[i]])
    print(f"Saved {n} samples to {args.out}")

    if not args.no_plot:
        import matplotlib.pyplot as plt
        fig, (a1, a2) = plt.subplots(2, 1, sharex=True)
        a1.plot(t1[:n], v1[:n], color="tab:orange")
        a1.set_ylabel("CH1 (V)")
        a1.grid(True)
        a2.plot(t1[:n], v2[:n], color="tab:green")
        a2.set_ylabel("CH2 (V)")
        a2.set_xlabel("Time (s)")
        a2.grid(True)
        plt.tight_layout()
        plt.show()


if __name__ == "__main__":
    main()
