"""Entry point: set up USB, create the Harp device, add the gate, run.

    config.py     pins, register addresses, device identity
    hardware.py   pins, UARTs and the gate, created once
    gate.py       gate motor driver and status
    vertigate.py  Harp registers and tasks
"""

import asyncio
import sys

import usb.device
from usb.device.cdc import CDCInterface

from microharp import CdcTransport, HarpDevice

import config as cfg
import hardware as hw
import vertigate


def main():
    # builtin_driver=True keeps the MicroPython REPL on its own USB serial port
    # next to the Harp port. mpremote and tracebacks stay available. Set it to
    # False for a release build with a single port.
    cdc = CDCInterface(baudrate=1_000_000, timeout=0, txbuf=2048, rxbuf=512)
    usb.device.get().init(cdc, builtin_driver=True)

    device = HarpDevice(
        transport=CdcTransport(cdc),
        sync_uart=hw.sync_uart,
        led_pin=hw.status_led,
        who_am_i=cfg.WHO_AM_I,
        fw_version=cfg.FW_VERSION,
        hw_version=cfg.HW_VERSION,
        harp_version=cfg.HARP_VERSION,
        device_name=cfg.DEVICE_NAME,
    )

    vertigate.attach(device)

    asyncio.run(device.run())


# Any exception is also written to error.log, because the USB console is
# not connected while the firmware re-initialises USB. Read it with:
#   mpremote connect COMx resume cat :error.log
try:
    main()
except BaseException as e:
    with open("error.log", "w") as f:
        sys.print_exception(e, f)
    raise
