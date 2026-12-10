"""Hardware test for the VertiGate registers.

The test drives the board with the Harp client from harp-serial and the
interface generated from device.yml. Every address, command bit, state name and
default value comes from the specification, so the test cannot drift away from
it. It needs the harp extra:

    uv sync --all-extras

Run from the repository root, with the Harp port of the board:

    uv run vertigate-test --port COM4

What it does, in order:
    1. Reads the registers Bonsai reads on connect (WhoAmI, versions, name) and
       prints them the way the Bonsai console does. WhoAmI and the device name
       must match device.yml. Then reads GateState.
    2. Sends a Control write with a bit the firmware does not know and expects
       an error reply.
    3. Raises the gate, sends Stop after 0.5 s, and expects the gate to stop.
    4. Sends Calibrate and waits for GateState to go Calibrating, then Down.
    5. Checks that a clamped write replies with the value that was applied.
    6. Checks that Control never reads back a command.
    7. Reads Position, RawPosition and ServoTelemetry, and counts the Position
       events streamed while the gate moves.

Every event the device sends is printed as it arrives.

Stop early with Ctrl-C. The script leaves the device in ACTIVE mode.
"""

import argparse
import sys
import time

from harp.device.client import DeviceError, TransportError
from harp.device.core import (
    AssemblyVersion,
    CoreVersionHigh,
    CoreVersionLow,
    DeviceName,
    FirmwareVersionHigh,
    FirmwareVersionLow,
    HardwareVersionHigh,
    HardwareVersionLow,
    OperationControl,
    OperationControlPayload,
    OperationMode,
    SerialNumber,
    WhoAmI,
)
from harp.protocol import HarpParseError
from harp.serial import open_device

from swc.aeon.device import vertigate
from swc.aeon.device.vertigate import (
    Control,
    ControlFlags,
    GateState,
    GateStatus,
    Position,
    RawPosition,
    ServoTelemetry,
    Speed,
    TargetPosition,
    Torque,
)

CAL_TIMEOUT_S = 12.0

# POS_SCALE in firmware/src/gate.py. The test recomputes Position from
# RawPosition, so a change on one side without the other shows up as a failure.
POS_SCALE = 48

# Torque at boot, from device.yml. The firmware limits a write to 0..127.
TRQ_DEFAULT = 35

# Failures the test reports as a FAIL instead of stopping on. DeviceError is
# only raised if the device is opened with raise_on_error, which this test does
# not, but catching it keeps the helpers safe either way.
DEVICE_FAILURES = (DeviceError, TransportError, TimeoutError, OSError)


class _ErrorReply:
    """Stand-in for an error reply the client cannot decode.

    The firmware answers a rejected write with the error flag set and an empty
    payload. Device.write decodes every reply against its register, even one
    that carries the error flag, so decoding an error reply raises instead of
    returning it. Until either side changes, a parse failure on a reply means
    the device rejected the write.
    """

    has_error = True


ERROR_REPLY = _ErrorReply()


def status_name(value):
    """Name of a GateState value, from the interface."""
    try:
        return GateStatus(value).name.title()
    except ValueError:
        return "?"


def check(ok, text):
    print(("  PASS  " if ok else "  FAIL  ") + text)
    return ok


def on_gate_state(msg):
    print(f"  event  GateState = {int(msg.payload)} ({status_name(msg.payload)})")


# Every event seen, by address, so a check can count them afterwards.
EVENTS = {}


def on_other_event(msg):
    EVENTS.setdefault(msg.address, []).append(msg)
    # Position and RawPosition arrive every 50 ms while the gate moves. Printing
    # them buries the checks, so they are counted instead.
    if msg.address in (GateState.address, Position.address, RawPosition.address):
        return
    print(f"  event  address {msg.address} payload {msg.payload_bytes.hex()}")


def scale_position(encoder, home):
    """Position from a RawPosition pair, the way the firmware computes it."""
    pos = (int(encoder) - int(home)) // POS_SCALE
    return 0 if pos < 0 else 255 if pos > 255 else pos


def connect(port):
    """Open the device, start printing events and put it in ACTIVE mode.

    Opened without the device module, so a wrong WhoAmI is reported as a failed
    check instead of raising. Passing vertigate to open_device would make the
    client check the identity itself.
    """
    dev = open_device(port=port, raise_on_error=False)
    dev.subscribe(GateState, on_gate_state)
    dev.subscribe_all(on_other_event)
    write(dev, OperationControl, OperationControlPayload(operation_mode=OperationMode.ACTIVE))
    return dev


def read(dev, register):
    """Decoded payload of a register, or None if the device did not answer."""
    try:
        reply = dev.read(register)
    except HarpParseError:
        return None  # an error reply, see _ErrorReply
    except DEVICE_FAILURES:
        return None
    return None if reply.has_error else reply.payload


def write(dev, register, value):
    """Reply to a write, or None if the device did not answer. An error reply is
    returned, not raised, so a check can expect one."""
    try:
        return dev.write(register, value)
    except HarpParseError:
        return ERROR_REPLY
    except DEVICE_FAILURES:
        return None


def accepted(reply):
    return reply is not None and not reply.has_error


def rejected(reply):
    return reply is not None and reply.has_error


def wait_status(dev, wanted, timeout):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if read(dev, GateState) == wanted:
            return True
        time.sleep(0.1)
    return False


def wait_stopped(dev, timeout):
    """Wait until the gate is no longer Moving."""
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if read(dev, GateState) != GateStatus.MOVING:
            return True
        time.sleep(0.1)
    return False


def print_identity(dev):
    """Read what Bonsai reads when the Device node connects, and print it the way
    the Bonsai console does. Returns WhoAmI and the device name."""
    who = read(dev, WhoAmI)
    hw = (read(dev, HardwareVersionHigh), read(dev, HardwareVersionLow))
    fw = (read(dev, FirmwareVersionHigh), read(dev, FirmwareVersionLow))
    core = (read(dev, CoreVersionHigh), read(dev, CoreVersionLow))
    asm = read(dev, AssemblyVersion)
    name = read(dev, DeviceName)
    serial_no = read(dev, SerialNumber)
    print(f"  Bonsai console line:  Serial Harp device. WhoAmI: {who} Hw: {hw[0]}.{hw[1]} "
          f"Fw: {fw[0]}.{fw[1]} DeviceName: {name}")
    print(f"  Device Setup dialog:  DeviceName={name} WhoAmI={who} HardwareVersion={hw[0]}.{hw[1]}")
    print(f"                        FirmwareVersion={fw[0]}.{fw[1]} CoreVersion={core[0]}.{core[1]} "
          f"AssemblyVersion={asm} SerialNumber={serial_no}")
    return who, name


# Targets around the top of the declared range. 240 and 248 are reachable and
# act as the control. See issue #31.
SCALE_TARGETS = (240, 248, 250, 251, 253, 255)


def check_scale(dev, _results):
    """Drive the gate to each target near the top and report where it settles.

    `move()` computes `POS_SCALE * target + home_pos` and limits the goal to
    `home_pos + LENGTH`. POS_SCALE is 48 and LENGTH is 12000, so 48 * 250 is
    exactly LENGTH and every target above 250 gives the same goal. This section
    measures that on the device instead of arguing about it.
    """
    out = []
    settled = {}
    print("   target   encoder      home     delta   steps   Position")
    for target in SCALE_TARGETS:
        # Start from the bottom each time, so one target cannot leave the gate
        # where the next one would not have to move.
        write(dev, TargetPosition, 0)
        wait_status(dev, GateStatus.DOWN, CAL_TIMEOUT_S)
        time.sleep(0.4)
        write(dev, TargetPosition, target)
        if not wait_stopped(dev, CAL_TIMEOUT_S):
            out.append(check(False, f"target {target} stopped within the timeout"))
            continue
        time.sleep(0.8)
        raw = read(dev, RawPosition)
        pos = read(dev, Position)
        if raw is None or pos is None:
            out.append(check(False, f"target {target} answered a RawPosition read"))
            continue
        delta = int(raw.encoder) - int(raw.home)
        settled[target] = delta
        print(f"     {target:3d}  {int(raw.encoder):>9d} {int(raw.home):>9d} "
              f"{delta:>9d}  {delta / POS_SCALE:>6.1f}   {int(pos):>3d}")

    # A reachable target must land on its own count, within one step of play.
    for target in (240, 248, 250):
        if target in settled:
            out.append(check(abs(settled[target] - POS_SCALE * target) <= POS_SCALE,
                             f"target {target} settled on {settled.get(target)}, "
                             f"expected about {POS_SCALE * target}"))
    # Everything above the ceiling lands in the same place. While issue #31 is
    # open this is the documented behaviour, so the check records it.
    above = [settled[t] for t in (251, 253, 255) if t in settled]
    if len(above) == 3:
        out.append(check(len(set(above)) == 1,
                         f"targets 251, 253 and 255 all settle on {above[0]}, "
                         f"which is issue #31" if len(set(above)) == 1
                         else f"targets 251, 253 and 255 settled on {above}"))
    write(dev, TargetPosition, 0)
    wait_status(dev, GateStatus.DOWN, CAL_TIMEOUT_S)
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", default="COM21" if sys.platform == "win32" else "/dev/ttyACM0")
    p.add_argument("--scale", action="store_true",
                   help="also measure the top of the TargetPosition range, see issue #31. "
                        "Adds about two minutes of gate movement")
    args = p.parse_args()

    results = []
    dev = connect(args.port)
    try:
        print("1. Identity and state, as Bonsai sees it on connect")
        who, name = print_identity(dev)
        results.append(check(who == vertigate.WHO_AM_I,
                             f"WhoAmI = {who}, device.yml says {vertigate.WHO_AM_I}"))
        results.append(check(name == vertigate.DEVICE_NAME,
                             f"DeviceName = {name!r}, device.yml says {vertigate.DEVICE_NAME!r}"))
        state = read(dev, GateState)
        results.append(check(state is not None, f"GateState = {state} ({status_name(state)})"))
        if state == GateStatus.CALIBRATING:
            print("  gate is still homing from boot, waiting")
            results.append(check(wait_status(dev, GateStatus.DOWN, CAL_TIMEOUT_S), "boot homing reached Down"))
            state = read(dev, GateState)
        servo = state != GateStatus.ERROR
        if not servo:
            print("  no servo answering: expecting Error instead of Idle and Down")
        after_stop = GateStatus.IDLE if servo else GateStatus.ERROR
        after_home = GateStatus.DOWN if servo else GateStatus.ERROR

        print("2. Unknown Control bits are rejected")
        # Only Stop and Calibrate are defined. 0x01 was EnableMotor before the
        # motor latch was removed, so an old host would still send it.
        reply = write(dev, Control, 0x01)
        results.append(check(rejected(reply), "Control write of 0x01 gives an error reply"))

        print("3. Stop halts a movement")
        # Drive towards the far end, so there is always a movement to stop. A
        # gate that is already at the target never moves, and Stop would then
        # leave it reporting Up or Down instead of Idle.
        target = 0 if state == GateStatus.UP else 255
        print(f"  gate is {status_name(state)}, moving to {target}")
        write(dev, TargetPosition, target)
        time.sleep(0.5)
        results.append(check(accepted(write(dev, Control, ControlFlags.STOP)), "Stop write accepted"))
        time.sleep(0.3)
        state = read(dev, GateState)
        results.append(check(state == after_stop,
                             f"GateState after Stop = {state} ({status_name(state)}), "
                             f"expected {status_name(after_stop)}"))

        print("4. Calibrate homes the gate")
        results.append(check(accepted(write(dev, Control, ControlFlags.CALIBRATE)), "Calibrate write accepted"))
        time.sleep(0.2)
        state = read(dev, GateState)
        # Without a servo the setup fails at once, so Calibrating is too short to see.
        during = (GateStatus.CALIBRATING,) if servo else (GateStatus.CALIBRATING, GateStatus.ERROR)
        results.append(check(state in during,
                             f"GateState during homing = {state} ({status_name(state)}), "
                             f"expected {' or '.join(status_name(d) for d in during)}"))
        results.append(check(wait_status(dev, after_home, CAL_TIMEOUT_S),
                             f"homing reached {status_name(after_home)} within the timeout"))

        # Homing puts the safe default speed and torque on the servo. It must put
        # the configured values back, or a calibration silently resets them.
        if servo:
            write(dev, Speed, 200)
            write(dev, Torque, 40)
            write(dev, Control, ControlFlags.CALIBRATE)
            wait_status(dev, after_home, CAL_TIMEOUT_S)
            time.sleep(0.3)
            kept = (read(dev, Speed), read(dev, Torque))
            results.append(check(kept == (200, 40),
                                 f"Calibrate kept Speed and Torque, read {kept}, expected (200, 40)"))
        else:
            print("  no servo: skipping the Calibrate settings check")

        print("5. A write reply reports the value that was applied")
        # Torque is declared maxValue 127 and the firmware limits a write to it.
        # The reply and a later read must both say 127, not 200.
        reply = write(dev, Torque, 200)
        results.append(check(accepted(reply) and int(reply.payload) == 127,
                             f"Torque write of 200 replies "
                             f"{int(reply.payload) if accepted(reply) else reply}, expected 127"))
        back = read(dev, Torque)
        results.append(check(back == 127, f"Torque reads back {back}, expected 127"))
        write(dev, Torque, TRQ_DEFAULT)

        print("6. Control does not read back a command")
        write(dev, Control, ControlFlags.STOP)
        state_bits = read(dev, Control)
        # Stop and Calibrate are commands. A read must never report them.
        results.append(check(state_bits is not None
                             and not (state_bits & (ControlFlags.STOP | ControlFlags.CALIBRATE)),
                             f"Control = {state_bits!r}, does not report Stop or Calibrate"))

        print("7. Position, RawPosition and ServoTelemetry")
        pos = read(dev, Position)
        raw = read(dev, RawPosition)
        if servo:
            results.append(check(pos is not None and 0 <= pos <= 255,
                                 f"Position read = {pos}"))
            results.append(check(raw is not None,
                                 f"RawPosition read = "
                                 f"{(int(raw.encoder), int(raw.home)) if raw else None}"))
            if pos is not None and raw is not None:
                # The firmware computes both from one servo read. They must agree.
                expected = scale_position(raw.encoder, raw.home)
                results.append(check(abs(int(pos) - expected) <= 1,
                                     f"Position {pos} matches RawPosition scaled, {expected}"))
            tel = read(dev, ServoTelemetry)
            results.append(check(tel is not None, "ServoTelemetry read answered"))
            if tel is not None:
                print(f"  voltage {int(tel.voltage) / 10:.1f} V  "
                      f"temperature {int(tel.temperature)} C  "
                      f"current {int(tel.current)} mA  "
                      f"fault 0x{int(tel.hardware_error):02x}")
                results.append(check(int(tel.voltage) > 0,
                                     f"ServoTelemetry voltage = {int(tel.voltage) / 10:.1f} V"))
                results.append(check(int(tel.hardware_error) == 0,
                                     f"ServoTelemetry hardware error = "
                                     f"0x{int(tel.hardware_error):02x}, expected 0"))

            print("   streaming while the gate moves")
            EVENTS.pop(Position.address, None)
            EVENTS.pop(RawPosition.address, None)
            # The firmware streams Position and RawPosition whenever the gate
            # is Moving or Calibrating, with no enable bit.
            write(dev, TargetPosition, 0 if read(dev, GateState) == GateStatus.UP else 255)
            time.sleep(1.0)
            write(dev, Control, ControlFlags.STOP)
            n_pos = len(EVENTS.get(Position.address, []))
            n_raw = len(EVENTS.get(RawPosition.address, []))
            # 50 ms period, so a second of movement is about 20 of each.
            results.append(check(n_pos >= 5, f"Position events while moving = {n_pos}"))
            results.append(check(n_pos > 0 and n_raw == n_pos,
                                 f"RawPosition events = {n_raw}, one per Position event"))
        else:
            print("  no servo: skipping the Position and ServoTelemetry checks")

        if args.scale and servo:
            print("8. The top of the TargetPosition range")
            print("   this moves the gate to each target and back, about two minutes")
            results.extend(check_scale(dev, results))
        elif args.scale:
            print("8. The top of the TargetPosition range: skipped, no servo")
    finally:
        dev.close()

    print()
    print(f"{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
