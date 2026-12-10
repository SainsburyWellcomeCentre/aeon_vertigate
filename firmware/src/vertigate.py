"""VertiGate behaviour on top of a HarpDevice.

attach(device) adds the application registers and tasks:

    Control            Stop / Calibrate commands
    TargetPosition     0 lowers, 255 raises, anything else moves there
    GateState          event on every gate status change
    Speed, Torque      servo limits
    CalibrationOffset  added to the fully-raised position
    Position           streamed with RawPosition while the gate moves or homes
    ServoTelemetry     streamed every TELEMETRY_PERIOD_MS

Events are only sent in Active mode. The gate homes once at start-up.
"""

import asyncio
import struct

from micropython import const
from microharp import EVENT, PT_S8, PT_S16, PT_S32, PT_U8, READ_ONLY, READ_WRITE
from microharp.registers import OP_OP_MODE_ACTIVE, OP_OP_MODE_MASK, R_OPERATION_CONTROL

import config as cfg
from gate import CALIBRATING, MOVING, scale_position
from hardware import gate

ERR_BAD_VALUE = const(1)
ERR_SERVO = const(2)


def attach(device):
    op_reg = device.bank.get(R_OPERATION_CONTROL)

    def active():
        """Harp events are only allowed in Active mode."""
        return op_reg is not None and (op_reg.storage[0] & OP_OP_MODE_MASK) == OP_OP_MODE_ACTIVE

    _add_control(device)
    _add_target_position(device)
    _add_settings(device)
    _add_status_events(device, active)
    _add_position_stream(device, active)
    _add_telemetry_stream(device, active)

    @device.task
    async def _home_at_boot():
        # Started once the device runs, so USB comes up first.
        gate.calibrate()


def _add_control(device):
    device.add_u8(cfg.ADDR_CONTROL, access=READ_WRITE, name="Control")

    @device.on_write(address=cfg.ADDR_CONTROL, payload_type=PT_U8, name="Control")
    async def _control(reg, payload):
        cmd = payload[0]
        if cmd & ~(cfg.CTRL_STOP | cfg.CTRL_CALIBRATE):
            return ERR_BAD_VALUE
        if cmd & cfg.CTRL_STOP:
            gate.stop()
        if cmd & cfg.CTRL_CALIBRATE:
            gate.calibrate()


def _add_target_position(device):
    device.add_u8(cfg.ADDR_TARGET_POSITION, access=READ_WRITE, name="TargetPosition")

    @device.on_write(address=cfg.ADDR_TARGET_POSITION, payload_type=PT_U8, name="TargetPosition")
    async def _target_position(reg, payload):
        pos = payload[0]
        reg.storage[0] = pos
        if pos == 0:
            gate.lower_down()
        elif pos == 255:
            gate.raise_up()
        else:
            gate.move(pos)


def _add_settings(device):
    # Each register holds the value the gate applies, not the one the host
    # asked for, so a clamped write reads back as what was used.
    speed_reg = device.add_u8(cfg.ADDR_SPEED, access=READ_WRITE, name="Speed")
    torque_reg = device.add_u8(cfg.ADDR_TORQUE, access=READ_WRITE, name="Torque")
    offset_reg = device.add_register(cfg.ADDR_CALIBRATION_OFFSET, PT_S8,
                                     access=READ_WRITE, name="CalibrationOffset")
    speed_reg.storage[0] = gate.speed
    torque_reg.storage[0] = gate.torque
    struct.pack_into("<b", offset_reg.storage, 0, gate.offset)

    @device.on_write(address=cfg.ADDR_SPEED, payload_type=PT_U8, name="Speed")
    async def _speed(reg, payload):
        try:
            gate.speed = payload[0]
        except Exception:
            return ERR_SERVO
        reg.storage[0] = gate.speed

    @device.on_write(address=cfg.ADDR_TORQUE, payload_type=PT_U8, name="Torque")
    async def _torque(reg, payload):
        try:
            gate.torque = payload[0]
        except Exception:
            return ERR_SERVO
        reg.storage[0] = gate.torque

    @device.on_write(address=cfg.ADDR_CALIBRATION_OFFSET, payload_type=PT_S8, name="CalibrationOffset")
    async def _calibration_offset(reg, payload):
        gate.offset = struct.unpack_from("<b", payload)[0]
        struct.pack_into("<b", reg.storage, 0, gate.offset)


def _add_status_events(device, active):
    reg = device.add_u8(cfg.ADDR_GATE_STATE, access=READ_ONLY | EVENT, name="GateState")

    @device.task
    async def _status_task():
        payload = bytearray(1)
        while True:
            await gate.isr.wait()
            # Clear before sending, so a change made during an emit is kept.
            gate.isr.clear()
            while gate.pending:
                status = gate.pending.pop(0)
                reg.storage[0] = status
                if active():
                    payload[0] = status
                    await device.emit(cfg.ADDR_GATE_STATE, payload, PT_U8)


def _add_position_stream(device, active):
    device.add_u8(cfg.ADDR_POSITION, access=READ_ONLY | EVENT, name="Position")
    device.add_register(cfg.ADDR_RAW_POSITION, PT_S32, n_elements=2,
                        access=READ_ONLY | EVENT, name="RawPosition")

    # Reads ask the servo now, so they are live whether or not the gate moves.
    @device.on_read(address=cfg.ADDR_POSITION, payload_type=PT_U8, name="Position")
    async def _position(reg):
        try:
            reg.storage[0] = gate.position
        except Exception:
            return ERR_SERVO

    @device.on_read(address=cfg.ADDR_RAW_POSITION, payload_type=PT_S32, name="RawPosition")
    async def _raw_position(reg):
        try:
            struct.pack_into("<2i", reg.storage, 0, *gate.raw_position)
        except Exception:
            return ERR_SERVO

    @device.task
    async def _position_task():
        payload = bytearray(1)
        raw = bytearray(8)
        while True:
            await asyncio.sleep_ms(cfg.POSITION_PERIOD_MS)
            if not active() or gate.status not in (MOVING, CALIBRATING):
                continue
            try:
                # One servo read for both, so they describe the same instant.
                encoder, home = gate.raw_position
            except Exception:
                continue  # No servo. The gate already reports ERROR.
            payload[0] = scale_position(encoder, home)
            struct.pack_into("<2i", raw, 0, encoder, home)
            await device.emit(cfg.ADDR_POSITION, payload, PT_U8)
            await device.emit(cfg.ADDR_RAW_POSITION, raw, PT_S32)


def _add_telemetry_stream(device, active):
    device.add_register(cfg.ADDR_SERVO_TELEMETRY, PT_S16, n_elements=4,
                        access=READ_ONLY | EVENT, name="ServoTelemetry")

    @device.on_read(address=cfg.ADDR_SERVO_TELEMETRY, payload_type=PT_S16, name="ServoTelemetry")
    async def _servo_telemetry(reg):
        try:
            struct.pack_into("<4h", reg.storage, 0, *gate.telemetry)
        except Exception:
            return ERR_SERVO

    @device.task
    async def _telemetry_task():
        payload = bytearray(8)
        while True:
            await asyncio.sleep_ms(cfg.TELEMETRY_PERIOD_MS)
            if not active():
                continue
            try:
                struct.pack_into("<4h", payload, 0, *gate.telemetry)
            except Exception:
                continue  # No servo. The gate already reports ERROR.
            await device.emit(cfg.ADDR_SERVO_TELEMETRY, payload, PT_S16)
