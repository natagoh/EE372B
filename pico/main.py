# EE372B LDO testbench: sweep the binary-weighted load and read the ADS1220
from machine import Pin, SPI
import sys, time, select

# Pin map from ee372b-ldo-testbench.kicad_pcb
PIN_CS, PIN_SCK, PIN_MOSI, PIN_MISO, PIN_DRDY = 1, 2, 3, 4, 6
GATE_PINS = (16, 17, 18, 19, 20)            # VG0..VG4 -> Q1..Q5
# Branch resistances, inferred from the 2026-11-21 load sweep (codes 0-15):
# the four branches are (1000, 250, 125, 125) ohm -- bits 0-2 match the
# old values, but bit 3 (R19) is ~125 ohm, NOT 62.5. Bit 4 (31.6) is
# UNCONFIRMED, carried over from the earlier file; the DMM check will
# settle it. See load_bank_mapping_check_2026-11-21.md.
BRANCH_R  = (1000.0, 250.0, 125.0, 125.0, 31.6) # R11, R13, R16||R18, R19, R20

VREF = 2.048  # ADS1220 internal reference


class ADS1220:
    RESET, START, RDATA = 0x06, 0x08, 0x10
    # MUX codes: AINx (+) vs AIN3 (-), AIN3 = LDO ground
    MUX = {0: 0x2, 1: 0x4, 2: 0x5}

    def __init__(self):
        self.spi = SPI(0, baudrate=1_000_000, polarity=0, phase=1,  # SPI mode 1
                       sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI), miso=Pin(PIN_MISO))
        self.cs = Pin(PIN_CS, Pin.OUT, value=1)
        self.drdy = Pin(PIN_DRDY, Pin.IN, Pin.PULL_UP)

        self._cmd(self.RESET)
        time.sleep_ms(1)
        # reg0: MUX=AIN0-AIN3, gain 1, PGA bypassed
        # reg1: 20 SPS, normal mode, single-shot
        # reg2: internal ref, 50+60 Hz rejection
        # reg3: DRDY only on dedicated pin
        self.regs = bytes([0x21, 0x00, 0x10, 0x00])
        self._xfer(bytes([0x43]) + self.regs)            # WREG addr 0, 4 regs
        readback = self._xfer(b'\x23', 4)                # RREG addr 0, 4 regs
        print("readbackl", readback)
        if readback != self.regs:
            raise OSError("ADS1220 readback mismatch: %s" % readback.hex())

    def _xfer(self, out, nread=0):
        self.cs(0)
        self.spi.write(out)
        data = self.spi.read(nread) if nread else None
        self.cs(1)
        return data

    def _cmd(self, c):
        self._xfer(bytes([c]))

    def read_volts(self, ch, timeout_ms=200):
        self._xfer(bytes([0x40, (self.MUX[ch] << 4) | 0x01]))  # WREG reg0
        self._cmd(self.START)                                  # single-shot conversion
        t0 = time.ticks_ms()
        while self.drdy.value():
            if time.ticks_diff(time.ticks_ms(), t0) > timeout_ms:
                raise OSError("ADS1220 DRDY timeout")
        b = self._xfer(bytes([self.RDATA]), 3)
        code = (b[0] << 16) | (b[1] << 8) | b[2]
        if code & 0x800000:
            code -= 1 << 24
        return code * VREF / (1 << 23)

    def read_avg(self, ch, n=4):
        return sum(self.read_volts(ch) for _ in range(n)) / n


gates = [Pin(p, Pin.OUT, value=0) for p in GATE_PINS]

def set_load(code):
    for i, g in enumerate(gates):
        g.value((code >> i) & 1)
    
def load_ohms(code):
    g = sum(1 / BRANCH_R[i] for i in range(5) if (code >> i) & 1)
    return 1 / g if g else float("inf")

def best_code_for_current(target_ma, v_nom=1.2):
    """Load code whose current at v_nom V is closest to target_ma."""
    best, best_err = 0, abs(target_ma)
    for code in range(32):
        r = load_ohms(code)
        i = v_nom / r * 1e3 if code else 0.0
        if abs(i - target_ma) < best_err:
            best, best_err = code, abs(i - target_ma)
    return best

def read_row(adc, code, n_avg=4):
    """One reading row for the given load code, same format as sweep()."""
    v_out = adc.read_avg(0, n_avg)
    v_bgr = adc.read_avg(1, n_avg)
    v_ota = adc.read_avg(2, n_avg)
    r = load_ohms(code)
    i_ma = v_out / r * 1e3 if code else 0.0
    print("%d,%.3f,%.6f,%.6f,%.6f,%.3f" % (code, r, v_out, v_bgr, v_ota, i_ma))

def step_load(code_lo=1, code_hi=13, cycles=10, dwell_ms=500):
    """Toggle the load between code_lo and code_hi for `cycles` round
    trips (code_lo -> code_hi -> code_lo), printing a short line at each
    step. Ends at code_lo. Default is code 1 (~1.2 mA) <-> code 13
    (~20.4 mA). No ADC reads inside the loop -- the Pico logger is too
    slow to capture the transient, so watch VOUT on the scope; the
    dwell only sets how long each level is held. Use 'r' before/after
    for the DC endpoints."""
    def _ma(code):
        r = load_ohms(code)
        return 1200.0 / r if code else 0.0
    print("step: code %d (~%.1f mA) <-> code %d (~%.1f mA), %d cycles, %d ms dwell"
          % (code_lo, _ma(code_lo), code_hi, _ma(code_hi), cycles, dwell_ms))
    set_load(code_lo)
    time.sleep_ms(dwell_ms)
    try:
        for _ in range(cycles):
            set_load(code_hi)
            print("hi: code %d" % code_hi)
            time.sleep_ms(dwell_ms)
            set_load(code_lo)
            print("lo: code %d" % code_lo)
            time.sleep_ms(dwell_ms)
    finally:
        set_load(code_lo)   # always end at the low (regulating) load
    print("done")

def sweep(adc, settle_ms=20, n_avg=4):
    print("code,r_load_ohm,v_out,v_bgr,v_ota,i_load_mA")
    try:
        for code in range(32):
            set_load(code)
            time.sleep_ms(settle_ms)
            v_out = adc.read_avg(0, n_avg)
            v_bgr = adc.read_avg(1, n_avg)
            v_ota = adc.read_avg(2, n_avg)
            r = load_ohms(code)
            i_ma = v_out / r * 1e3 if code else 0.0
            print("%d,%.3f,%.6f,%.6f,%.6f,%.3f" % (code, r, v_out, v_bgr, v_ota, i_ma))
    finally:
        set_load(0)   # never leave the load on
    print("done")


# settle_ms = 20
# code=1
# set_load(code)
# r = load_ohms(code)
# print(f"{r} ohms")

# Retry: right after a hard reset / power-up the ADS1220 can read back all
# zeros (seen 2026-11-27 after `mpremote reset`); a short wait fixes it.
for _attempt in range(20):
    try:
        adc = ADS1220()
        break
    except OSError as e:
        print("ADS1220 init failed (%s), retrying" % e)
        time.sleep_ms(250)
else:
    raise OSError("ADS1220 not responding after 20 tries - load left OFF")
print("ready: 's' sweep, 'r' read, 'l<code>' set code, 'i<mA>' set current, 'load_step' load step, 't' code 9 test")
# Standalone: apply BOOT_CMD once at power-up (1 mA load), then wait for
# commands from the laptop (e.g. "i5\n" from psrr_sweep.py --loads).
BOOT_CMD = "i1"
_poll = select.poll()
_poll.register(sys.stdin, select.POLLIN)
pending = BOOT_CMD
while True:
    if pending is not None:
        cmd, pending = pending, None
    else:
        if not _poll.poll(100):
            continue
        cmd = sys.stdin.readline().strip()
        if not cmd:
            continue
    if cmd == "s":
        sweep(adc)
    elif cmd == "r":
        v_out = adc.read_volts(0)
        v_bgr = adc.read_volts(1)
        v_ota = adc.read_volts(2)
        print("v_out: %.3f, v_bgr: %.6f, v_ota: %.6f" % (v_out, v_bgr, v_ota))
    elif cmd == 't':
        code=9
        set_load(code)
        n_avg=4
        v_out = adc.read_avg(0, n_avg)
        v_bgr = adc.read_avg(1, n_avg)
        v_ota = adc.read_avg(2, n_avg)
        r = load_ohms(code)
        i_ma = v_out / r * 1e3 if code else 0.0
        print("%d,%.3f,%.6f,%.6f,%.6f,%.3f" % (code, r, v_out, v_bgr, v_ota, i_ma))
    elif cmd.startswith("l"):
        try:
            code = int(cmd[1:])
        except ValueError:
            print("bad load command, use l<code> e.g. l9")
            continue
        if not 0 <= code <= 31:
            print("code out of range (0-31)")
            continue
        set_load(code)
        r = load_ohms(code)
        print("load code %d, R=%.1f ohm, %.1f mA at 1.2 V" % (code, r, 1200.0 / r if code else 0.0))
        read_row(adc, code)
    elif cmd.startswith("i"):
        try:
            target = float(cmd[1:])
        except ValueError:
            print("bad current, use i<mA> e.g. i20")
            continue
        if target < 0:
            print("current must be >= 0")
            continue
        code = best_code_for_current(target)
        set_load(code)
        r = load_ohms(code)
        actual = 1200.0 / r if code else 0.0
        print("load code %d, R=%.1f ohm, %.1f mA at 1.2 V (target %.1f mA)" % (code, r, actual, target))
        read_row(adc, code)
    elif cmd == "load_step" or cmd.startswith("load_step ") or cmd == "p" or cmd.startswith("p "):
        # load_step [cycles] [dwell_ms] -- toggle code 1 (~1.2 mA) <-> code 13 (~20.4 mA)
        # 'p' is a shorthand for the same command.
        parts = cmd.split()
        cycles, dwell_ms = 10, 500
        try:
            if len(parts) > 1:
                cycles = int(parts[1])
            if len(parts) > 2:
                dwell_ms = int(parts[2])
        except ValueError:
            print("bad step command, use load_step [cycles] [dwell_ms] e.g. load_step 10 500")
            continue
        if cycles < 1:
            print("cycles must be >= 1")
            continue
        if dwell_ms < 10:
            print("dwell must be >= 10 ms")
            continue
        step_load(1, 13, cycles, dwell_ms)
