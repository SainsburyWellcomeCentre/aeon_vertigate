from dynamixel import Dynamixel, DynamixelModel
from dynamixel.table import ControlTableItem
from micropython import const
from asyncio import Event
import asyncio


TRQ_LIM = const(127)
VEL_LIM = const(255)
VEL_OFFSET = const(60)  # Profile Velocity = speed + VEL_OFFSET

TRQ_DEFAULT = const(35)
VEL_DEFAULT = const(255)

OFFSET_MIN = const(-128)
OFFSET_MAX = const(127)

LENGTH = const(12000)  # full travel, in encoder counts
# Encoder counts per TargetPosition step. move() and position use the same
# scale, so a commanded value and a measured one can be compared.
POS_SCALE = const(48)

IDLE = const(0x00)
UP = const(0x01)
DOWN = const(0x02)
MOVING = const(0x03)
CALIBRATING = const(0x04)
ERROR = const(0xFF)

TOLERANCE = const(20)
POLL_MS = const(50)

# Homing: the gate is at the end stop when the position changes by less
# than CAL_STEP for CAL_STABLE_COUNT samples in a row.
CAL_STEP = const(10)
CAL_STABLE_COUNT = const(10)
CAL_SAMPLE_MS = const(10)
CAL_SETTLE_MS = const(200)
CAL_TIMEOUT_MS = const(10_000)
CAL_HOME_OFFSET = const(400)  # so the platform is fully lowered

SERVO_ID = const(1)


def scale_position(encoder, home):
    """Turn a pair of encoder counts into a TargetPosition step, 0 to 255."""
    pos = (encoder - home) // POS_SCALE
    return max(0, min(pos, 255))


class Gate(Dynamixel):

    def __init__(self, uart):
        super().__init__(uart, model=DynamixelModel.XM430_W210, id=SERVO_ID)
        self._ismoving = False
        self._isup = False
        self._isdown = False
        self._iscalibrating = False
        self._iserror = False
        # The values the host set. Kept here, because current_limit is in
        # EEPROM and a read straight after a write can return the old value.
        self._speed = VEL_DEFAULT
        self._torque = TRQ_DEFAULT
        self._offset = 0
        # Bumped whenever a move is started or stopped. A cancelled task
        # sees a newer value and leaves the shared state alone.
        self._gen = 0
        self._task = None
        self._reported = None
        self.home_pos = 0
        self.target_pos = 0
        # Status values not yet sent to the host, oldest first.
        self.pending = []
        self.isr = Event()

        # The servo may be absent or unpowered. The device must still start,
        # so a failure here only sets the ERROR state. Calibrate retries.
        try:
            self._setup_servo()
            self.home_pos = self.present_position - LENGTH
            self.target_pos = self.home_pos
        except Exception:
            self._iserror = True
        self._report()

    def _setup_servo(self):
        """Apply the operating mode and the safe default limits.

        Raises if the servo does not answer.
        """
        self.torque_enabled = False
        self.operating_mode = 5  # current-based position control
        self.profile_velocity = VEL_DEFAULT + VEL_OFFSET
        self.current_limit = TRQ_DEFAULT

    @property
    def status(self) -> int:
        if self._iserror:
            return ERROR
        if self._iscalibrating:
            return CALIBRATING
        if self._ismoving:
            return MOVING
        if self._isup:
            return UP
        if self._isdown:
            return DOWN
        return IDLE

    @property
    def torque(self):
        return self._torque

    @torque.setter
    def torque(self, val):
        val = max(0, min(val, TRQ_LIM))
        # Current Limit is in EEPROM, which needs torque off.
        temp = self.torque_enabled
        self.torque_enabled = False
        self.current_limit = val
        self.torque_enabled = temp
        self._torque = val

    @property
    def speed(self):
        return self._speed

    @speed.setter
    def speed(self, vel):
        vel = max(0, min(vel, VEL_LIM))
        # Profile Velocity is in RAM, so it can be written with torque on.
        self.profile_velocity = vel + VEL_OFFSET
        self._speed = vel

    @property
    def offset(self):
        return self._offset

    @offset.setter
    def offset(self, val):
        self._offset = max(OFFSET_MIN, min(val, OFFSET_MAX))

    @property
    def max_pos(self):
        return self.home_pos + LENGTH + self._offset

    @property
    def position(self) -> int:
        """Where the gate is now, on the TargetPosition scale of 0 to 255.

        Raises if the servo does not answer.
        """
        return scale_position(self.present_position, self.home_pos)

    @property
    def raw_position(self):
        """The servo count and the recorded home, both in encoder counts.

        Raises if the servo does not answer.
        """
        return (self.present_position, self.home_pos)

    @property
    def telemetry(self):
        """Voltage in 0.1 V, temperature in C, current in mA, and the servo
        hardware error status. Raises if the servo does not answer.
        """
        return (
            self._read_value(ControlTableItem.PRESENT_INPUT_VOLTAGE),
            self._read_value(ControlTableItem.PRESENT_TEMPERATURE),
            self.present_current,
            self._read_value(ControlTableItem.HARDWARE_ERROR_STATUS),
        )

    def lower_down(self):
        if self.status != DOWN:
            self.move(0)

    def raise_up(self):
        if self.status != UP:
            self.move(255)

    def move(self, pos):
        """Move to a TargetPosition step. Replaces any move in progress."""
        pos = POS_SCALE * pos + self.home_pos
        self.target_pos = max(self.home_pos, min(pos, self.max_pos))
        self._start(self._run(), False)

    def calibrate(self):
        """Drive the gate to the lower end stop and record it as home."""
        self._iserror = False
        self._start(self._calibrate(), True)

    def stop(self):
        """Hold the gate where it is and end the current move."""
        if self._task is None or self._task.done():
            return
        self._cancel()
        self._gen += 1
        try:
            self.goal_extend_position = self.present_position
        except Exception:
            self._iserror = True
        self._ismoving = False
        self._iscalibrating = False
        self._report()

    def _cancel(self):
        t = self._task
        self._task = None
        if t is not None and not t.done():
            t.cancel()

    def _start(self, coro, calibrating):
        self._cancel()
        self._gen += 1
        self._isup = False
        self._isdown = False
        # Set before the task runs, so the status changes at once.
        self._ismoving = not calibrating
        self._iscalibrating = calibrating
        self._report()
        self._task = asyncio.create_task(coro)

    async def _run(self):
        gen = self._gen
        try:
            self.torque_enabled = True
            self.goal_extend_position = self.target_pos
            if self.target_pos > self.present_position:
                while self.present_position < self.target_pos - TOLERANCE:
                    await asyncio.sleep_ms(POLL_MS)
            else:
                while self.present_position > self.target_pos + TOLERANCE:
                    await asyncio.sleep_ms(POLL_MS)

            if self.target_pos == self.home_pos:
                await asyncio.sleep_ms(100)
                self.torque_enabled = False
                await asyncio.sleep_ms(500)
                self._isdown = True
            elif self.target_pos == self.max_pos:
                self._isup = True
        except Exception:
            # A servo comms error. A CancelledError passes through.
            self._iserror = True
        finally:
            if gen == self._gen:
                self._ismoving = False
                self._report()

    async def _calibrate(self):
        # Homing drives the gate into the end stop, so it runs with the safe
        # defaults from _setup_servo. The host values are put back after.
        gen = self._gen
        try:
            self._setup_servo()
            self.home_pos = self.present_position - LENGTH
            await asyncio.wait_for_ms(self._find_home(), CAL_TIMEOUT_MS)
            self.home_pos = self.present_position + CAL_HOME_OFFSET
            self.target_pos = self.home_pos
            self.speed = self._speed
            self.torque = self._torque
            self.torque_enabled = False
            self._isdown = True
        except Exception:
            # asyncio.TimeoutError, or a servo comms error. A CancelledError
            # is a BaseException and passes through.
            self._iserror = True
            try:
                self.torque_enabled = False
            except Exception:
                pass
        finally:
            if gen == self._gen:
                self._iscalibrating = False
                self._report()

    async def _find_home(self):
        self.torque_enabled = True
        self.goal_extend_position = self.home_pos
        last_pos = self.present_position
        await asyncio.sleep_ms(CAL_SETTLE_MS)
        stable = 0
        while stable <= CAL_STABLE_COUNT:
            pos = self.present_position
            if abs(last_pos - pos) < CAL_STEP:
                stable += 1
            last_pos = pos
            await asyncio.sleep_ms(CAL_SAMPLE_MS)

    def _report(self):
        """Queue the status for the host if it changed."""
        s = self.status
        if s != self._reported:
            self._reported = s
            self.pending.append(s)
            self.isr.set()
