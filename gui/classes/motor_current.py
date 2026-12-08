"""Motor-rail current monitoring, shared by the state machine (fsm.py) and the GUI aux tabs.

Local fix 2026-12-08. On 2026-12-08 a wheel stepper driver on Dextra's motor board burned:
with the motor cable connected Dextra's motor rail drew 1.76 A at rest (Sinistra 0.85 A),
about 17 minutes later, 4 s after a small translation, the reading went to 4095 mA (the INA219
full scale) and the driver module charred. Nothing looked at the motor current.

What software can and cannot do (read from the firmware): the robot firmware only drives STEP/DIR,
so the drivers always hold current and their current limit is set by the Vref trimmer on each
driver carrier; the aux boards can measure but not switch the motor rail. So this monitor can
stop motion (RC.stop) and warn people, but it cannot reduce the holding current: when the current
is too high at rest, someone has to switch the motor power off.

Readings are the aux board's Motor_current in mA (DA.reqpower on the deputies, CA.status on Navis).
Levels:
  OK       median of the window <= high
  HIGH     median of the window > high          (e.g. Dextra's 1.76 A at rest)
  OVER     the last `over_count` readings in a row > over, or any reading at the sensor's full
           scale; stays OVER until the median is back below `high`
  OFF      median below off_mA: motor rail not powered or not connected (Dextra on 2026-12-08
           afternoon read -1 mA)
  UNKNOWN  fewer than 3 valid readings in the last max_age seconds
"""
import json
import statistics
import time

OK = "OK"
HIGH = "HIGH"
OVER = "OVER"
OFF = "OFF"
UNKNOWN = "UNKNOWN"

FULL_SCALE_MA = 4090.0   # INA219 reading saturates at 4095 mA on these boards
OFF_MA = 100.0
DEFAULTS = {             # used if port_setup.toml gives nothing; normal = measured 2026-12-08 at rest
    "normal": 850.0, "high": 1150.0, "over": 1500.0,
}


def parse_motor_current(reply):
    """Motor_current in mA from a DA.reqpower / CA.status reply (JSON string or dict), or None."""
    try:
        d = json.loads(reply) if isinstance(reply, (str, bytes)) else reply
        i = float(d["Motor_current"])
    except (ValueError, TypeError, KeyError):
        return None
    if i != i or i < -500.0 or i > 10000.0:  # NaN or nonsense
        return None
    return i


class MotorCurrentMonitor:
    def __init__(self, normal=DEFAULTS["normal"], high=DEFAULTS["high"], over=DEFAULTS["over"],
                 window=10, over_count=2, max_age=30.0, off_mA=OFF_MA):
        if not (normal <= high <= over):
            raise ValueError("need motor_current_normal <= motor_current_high <= motor_current_over "
                             "(got %s, %s, %s)" % (normal, high, over))
        self.normal = float(normal)
        self.high = float(high)
        self.over = float(over)
        self.window = int(window)
        self.over_count = int(over_count)
        self.max_age = float(max_age)
        self.off_mA = float(off_mA)
        self.readings = []      # (time, mA), newest last
        self.level = UNKNOWN
        self.previous_level = UNKNOWN
        self.changed = False
        self.peak = None        # highest reading in the window

    @classmethod
    def from_config(cls, cfg, **kwargs):
        cfg = cfg or {}
        return cls(normal=float(cfg.get("motor_current_normal", DEFAULTS["normal"])),
                   high=float(cfg.get("motor_current_high", DEFAULTS["high"])),
                   over=float(cfg.get("motor_current_over", DEFAULTS["over"])), **kwargs)

    @property
    def current(self):
        """Median reading (mA) over the window, or None."""
        if not self.readings:
            return None
        return statistics.median(i for _, i in self.readings[-self.window:])

    @property
    def last(self):
        return self.readings[-1][1] if self.readings else None

    @property
    def last_time(self):
        return self.readings[-1][0] if self.readings else None

    def add(self, reply, now=None):
        """Feed one reply (or None for a failed request). Returns the level."""
        now = time.time() if now is None else now
        i = parse_motor_current(reply) if reply is not None else None
        if i is not None:
            self.readings.append((now, i))
            del self.readings[:-max(self.window, self.over_count)]
        return self.update(now, new_reading=i is not None)

    def update(self, now=None, new_reading=False):
        now = time.time() if now is None else now
        self.readings = [(t, i) for (t, i) in self.readings if now - t <= self.max_age]
        old = self.level
        med = self.current
        recent = [i for _, i in self.readings[-self.over_count:]]
        self.peak = max((i for _, i in self.readings[-self.window:]), default=None)
        if new_reading and self.readings and (
                self.readings[-1][1] >= FULL_SCALE_MA or
                (len(recent) >= self.over_count and min(recent) > self.over)):
            new = OVER
        elif med is None or len(self.readings) < min(3, self.window):
            new = OVER if old == OVER and med is not None else UNKNOWN
        elif old == OVER and med > self.high:
            new = OVER          # latched until the median is back to normal
        elif med < self.off_mA:
            new = OFF
        elif med > self.high:
            new = HIGH
        else:
            new = OK
        self.changed = new != old
        if self.changed:
            self.previous_level = old
        self.level = new
        return new

    def summary(self, now=None):
        now = time.time() if now is None else now
        med = self.current
        return {
            "level": self.level,
            "median_mA": None if med is None else round(med),
            "last_mA": None if self.last is None else round(self.last),
            "peak_mA": None if self.peak is None else round(self.peak),
            "age_s": None if self.last_time is None else round(now - self.last_time, 1),
            "normal_mA": self.normal, "high_mA": self.high, "over_mA": self.over,
        }

    def describe(self):
        med = self.current
        if med is None:
            return "No motor current reading"
        if self.level == UNKNOWN:
            return "Checking the motor current: %.0f mA so far" % med
        if self.level == OK:
            return "Motor current OK: %.0f mA (normal at rest about %.0f mA)" % (med, self.normal)
        if self.level == OFF:
            return "Motor power off or not connected: %.0f mA" % med
        if self.level == HIGH:
            return ("Motor current HIGH: %.0f mA, above %.0f mA (normal at rest about %.0f mA). "
                    "A driver or motor may be overheating: check the motor board, switch the motor "
                    "power off if a driver is very hot." % (med, self.high, self.normal))
        return ("Motor current OVER LIMIT: last %.0f mA, limit %.0f mA. Motion stopped. "
                "Switch the motor power off and check the motor board." % (self.last or med, self.over))
