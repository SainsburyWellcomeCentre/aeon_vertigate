"""Creates every hardware object once, at import.

Pin numbers and bus speeds come from config.py.
"""

from machine import Pin, UART

import config as cfg
from gate import Gate

for _pin, _value in cfg.BOOT_PINS:
    Pin(_pin, Pin.OUT, value=_value)

status_led = Pin(cfg.PIN_STATUS_LED, Pin.OUT, value=0)

sync_uart = UART(0, baudrate=cfg.SYNC_BAUD, rx=Pin(cfg.PIN_SYNC_RX))
gate = Gate(UART(1, baudrate=cfg.SERVO_BAUD, tx=Pin(cfg.PIN_SERVO_TX), rx=Pin(cfg.PIN_SERVO_RX)))
