"""VertiGate settings: pins, bus speeds, Harp registers and device identity.

Change values here. The other files read them from this module.
"""

from micropython import const

# ---- Pins -----------------------------------------------------------------
PIN_STATUS_LED = const(7)  # Harp status LED, driven by microharp
PIN_SYNC_RX = const(1)  # Harp clock sync input
PIN_SERVO_TX = const(8)
PIN_SERVO_RX = const(9)
# Outputs driven to a fixed level at boot, (pin, value).
BOOT_PINS = ((11, 1), (12, 0), (13, 1))

# ---- Buses ----------------------------------------------------------------
SYNC_BAUD = const(100_000)
SERVO_BAUD = const(1_000_000)

# ---- Harp application registers -------------------------------------------
ADDR_CONTROL = const(0x20)  # U8, command bits below
ADDR_TARGET_POSITION = const(0x21)  # U8, 0 = down, 255 = up
ADDR_GATE_STATE = const(0x22)  # U8, gate status (see gate.py)
ADDR_SPEED = const(0x23)  # U8
ADDR_TORQUE = const(0x24)  # U8, 0 to 127
ADDR_CALIBRATION_OFFSET = const(0x25)  # S8, added to the fully-raised position
ADDR_POSITION = const(0x27)  # U8, streamed every POSITION_PERIOD_MS while moving
ADDR_SERVO_TELEMETRY = const(0x28)  # S16 x 4, streamed every TELEMETRY_PERIOD_MS
ADDR_RAW_POSITION = const(0x29)  # S32 x 2, sent with every Position event

# Control register bits. Each write is a command, not a setting.
CTRL_STOP = const(0x04)
CTRL_CALIBRATE = const(0x08)

POSITION_PERIOD_MS = const(50)
TELEMETRY_PERIOD_MS = const(1000)

# ---- Harp device identity -------------------------------------------------
WHO_AM_I = const(3002)
FW_VERSION = (0, 1)
HW_VERSION = (0, 1)
HARP_VERSION = (1, 13)
DEVICE_NAME = b"VertiGate"
