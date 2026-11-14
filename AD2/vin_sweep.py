from ctypes import *
import time

# Load WaveForms SDK
dwf = cdll.dwf

hdwf = c_int()

# Open first connected device
dwf.FDwfDeviceOpen(c_int(-1), byref(hdwf))

if hdwf.value == 0:
    print("No device found")
    quit()

print("AD2 opened")

# Analog Discovery 2:
# channel 0 = V+
# node 0 = enable
# node 1 = voltage

# Enable V+
dwf.FDwfAnalogIOChannelNodeSet(
    hdwf,
    c_int(0),   # channel 0 = V+
    c_int(0),   # node 0 = enable
    c_double(1)
)

# Sweep VIN
vin_values = [1.70 + 0.02*i for i in range(11)]

for vin in vin_values:

    dwf.FDwfAnalogIOChannelNodeSet(
        hdwf,
        c_int(0),   # V+
        c_int(1),   # voltage
        c_double(vin)
    )

    # Apply settings
    dwf.FDwfAnalogIOConfigure(hdwf)

    print(f"VIN set to {vin:.2f} V")

    time.sleep(1.0)

# Turn V+ off when finished
dwf.FDwfAnalogIOChannelNodeSet(
    hdwf,
    c_int(0),
    c_int(0),
    c_double(0)
)

dwf.FDwfAnalogIOConfigure(hdwf)

dwf.FDwfDeviceClose(hdwf)

print("Sweep finished; supply off.")
