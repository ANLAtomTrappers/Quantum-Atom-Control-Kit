"""Shared hardware and file-format settings for the Sequence Controller.

Change hardware values here together with the matching HDL, memory IP, and pin
constraints.
"""

# Channel and memory configuration.
NDIGITAL = 32
NDAC = 12
NSEGMENT = 6
TIMEW = 28
MARKERW = 4
TTL_ADDRW = 9
DAC_ADDRW = 10
DAC_CODEW = 16
DAC_TABLEW = 32
RAMP_STEPS_W = 28

# Timing configuration; values are in system-clock cycles unless noted.
CLOCK_HZ = 200_000_000
CLOCK_PERIOD_NS = 1_000_000_000 // CLOCK_HZ
RAMP_UPDATE_HZ = 1_000_000
RAMP_STEP_CYCLES = CLOCK_HZ // RAMP_UPDATE_HZ
TTL_STARTUP_DELAY_CYCLES = 144
MIN_INTERVAL_CYCLES = RAMP_STEP_CYCLES
MAX_HOLD_CYCLES = CLOCK_HZ
RAMP_SETTLE_CYCLES = 1024

# Board-level output range after amplification
V_REF = 10.0
ANALOG_DISPLAY_DECIMALS = 12
ANALOG_TABLE_DECIMALS = 6

# Canonical JSON output uses neutral naming.
SEQUENCE_FORMAT = "sequence-controller"
SEQUENCE_VERSION = 2
LEGACY_SEQUENCE_FORMATS = ("yb-sequence",)

# Derived constants have a single source shared by the GUI and compiler.
SEGW = max(1, (NSEGMENT - 1).bit_length())
DAC_LSB_VOLTS = 2 * V_REF / (1 << DAC_CODEW)
MIN_ANALOG_VOLTS = -V_REF
MAX_ANALOG_VOLTS = V_REF - DAC_LSB_VOLTS
RAMP_STEPS_MAX = (1 << RAMP_STEPS_W) - 1
