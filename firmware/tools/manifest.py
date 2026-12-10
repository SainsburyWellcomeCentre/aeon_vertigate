# Frozen modules for the VertiGate firmware image. Paths are relative to this file.
#
# The image is the stock MicroPython SEEED_XIAO_RP2350 board with this manifest frozen in:
#   make -C ports/rp2 BOARD=SEEED_XIAO_RP2350 FROZEN_MANIFEST=<this file> MICROPY_HW_FLASH_STORAGE_BYTES=1048576

# The standard rp2 set: _boot.py, asyncio and the usual drivers.
include("$(PORT_DIR)/boards/manifest.py")

# USB CDC device support from micropython-lib. microharp's transport needs it.
require("usb-device-cdc")

# The Harp core and the servo driver, copied into lib/ from the release tags the workflow pins
# (MICROHARP_VERSION, DYNAMIXEL_VERSION), as their package.json maps them. CI does this in its
# "Install the firmware libraries" step.
package("microharp", base_path="../lib")
package("dynamixel", base_path="../lib")

# The application. A frozen main.py runs at boot.
module("main.py", base_path="../src")
module("config.py", base_path="../src")
module("hardware.py", base_path="../src")
module("gate.py", base_path="../src")
module("vertigate.py", base_path="../src")
