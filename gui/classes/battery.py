"""Deputy battery monitoring, shared by the GUI (DepAuxControlWidget) and the state machine (fsm.py).

Local fix 2026-12-08. Before this, the only check was in the GUI: one reading every 5 s compared
with voltage_limit = 10 V, which for the deputies' 12.8 V LiFePO4 batteries is about empty (the
battery's own protection may already have cut the power). Nothing else looked at the voltage.

The deputy aux server reports PC_voltage / Motor_voltage in mV, measured after the battery
switch-over diodes. On 2026-12-08 a multimeter on the battery terminals read 0.36-0.37 V more than
PC_voltage on both deputies (13.13 V vs 12.77 V, 13.12 V vs 12.75 V, at about 0.6 A).
All thresholds here are in terms of the aux-board reading (PC_voltage), like the GUI display;
battery_offset is only used to show an estimate of the voltage at the battery terminals.

Levels:
  OK        median reading >= voltage_warn
  LOW       voltage_critical <= median < voltage_warn   (swap the battery soon)
  CRITICAL  median < voltage_critical                    (stop and swap now)
  UNKNOWN   fewer than 3 valid readings (or window, if smaller) in the last max_age seconds
The median of the last `window` valid readings is used, so a short sag while motors start does
not trigger anything. Going back up a level needs `hysteresis` volts above the threshold.
"""
import json
import time
import statistics

OK = "OK"
LOW = "LOW"
CRITICAL = "CRITICAL"
UNKNOWN = "UNKNOWN"

# Defaults if port_setup.toml does not give them (see the DeputyAux entries there).
DEFAULT_WARN = 12.5      # V, aux-board reading (battery about 12.9 V)
DEFAULT_CRITICAL = 12.0  # V, aux-board reading (battery about 12.4 V)

# Readings outside this range are treated as "no reading" (e.g. 0 when the Teensy is not found).
PLAUSIBLE_MIN_V = 5.0
PLAUSIBLE_MAX_V = 20.0


def parse_power(reply):
    """PC voltage in volts from a DA.reqpower / DA.status reply (JSON string or dict), or None."""
    try:
        d = json.loads(reply) if isinstance(reply, (str, bytes)) else reply
        v = float(d["PC_voltage"]) / 1000.0
    except (ValueError, TypeError, KeyError):
        return None
    if not (PLAUSIBLE_MIN_V <= v <= PLAUSIBLE_MAX_V):
        return None
    return v


class BatteryMonitor:
    def __init__(self, warn=DEFAULT_WARN, critical=DEFAULT_CRITICAL, offset=0.0,
                 window=5, hysteresis=0.1, max_age=30.0):
        if critical > warn:
            raise ValueError("voltage_critical (%s) must not be above voltage_warn (%s)" % (critical, warn))
        self.warn = float(warn)
        self.critical = float(critical)
        self.offset = float(offset)
        self.window = int(window)
        self.hysteresis = float(hysteresis)
        self.max_age = float(max_age)
        self.readings = []      # (time, volts) of valid readings, newest last
        self.level = UNKNOWN
        self.changed = False    # did the last update() change the level?
        self.previous_level = UNKNOWN

    @classmethod
    def from_config(cls, cfg, **kwargs):
        """Thresholds from a DeputyAux entry of port_setup.toml. An old config with only
        voltage_limit uses it as the warning level."""
        warn = float(cfg.get("voltage_warn", cfg.get("voltage_limit", DEFAULT_WARN)))
        critical = float(cfg.get("voltage_critical", min(DEFAULT_CRITICAL, warn)))
        offset = float(cfg.get("battery_offset", 0.0))
        return cls(warn=warn, critical=critical, offset=offset, **kwargs)

    @property
    def voltage(self):
        """Median aux-board reading (V) over the window, or None."""
        if not self.readings:
            return None
        return statistics.median(v for _, v in self.readings[-self.window:])

    @property
    def battery_estimate(self):
        v = self.voltage
        return None if v is None else v + self.offset

    @property
    def last_time(self):
        return self.readings[-1][0] if self.readings else None

    def add(self, reply, now=None):
        """Feed one DA.reqpower / DA.status reply (or None for a failed request). Returns the level."""
        now = time.time() if now is None else now
        v = parse_power(reply) if reply is not None else None
        if v is not None:
            self.readings.append((now, v))
            del self.readings[:-self.window]
        return self.update(now)

    def update(self, now=None):
        """Re-evaluate the level (also call this when no reply came, so old readings expire)."""
        now = time.time() if now is None else now
        self.readings = [(t, v) for (t, v) in self.readings if now - t <= self.max_age]
        v = self.voltage
        old = self.level
        if v is None or len(self.readings) < min(3, self.window):
            # Not enough readings yet for a median that ignores a single spike: no level.
            new = UNKNOWN
        elif old == CRITICAL:
            new = CRITICAL if v < self.critical + self.hysteresis else (LOW if v < self.warn + self.hysteresis else OK)
        elif old == LOW:
            new = CRITICAL if v < self.critical else (LOW if v < self.warn + self.hysteresis else OK)
        else:
            new = CRITICAL if v < self.critical else (LOW if v < self.warn else OK)
        self.changed = new != old
        if self.changed:
            self.previous_level = old
        self.level = new
        return new

    def summary(self, now=None):
        now = time.time() if now is None else now
        v = self.voltage
        return {
            "level": self.level,
            "reading_V": None if v is None else round(v, 3),
            "battery_estimate_V": None if v is None else round(v + self.offset, 3),
            "age_s": None if self.last_time is None else round(now - self.last_time, 1),
            "voltage_warn": self.warn,
            "voltage_critical": self.critical,
            "battery_offset": self.offset,
        }

    def describe(self):
        """One line for the GUI / logs."""
        v = self.voltage
        if v is None:
            return "No battery reading"
        if self.level == UNKNOWN:
            return "Checking the battery: %.2f V so far" % v
        est = " (battery about %.2f V)" % (v + self.offset) if self.offset else ""
        if self.level == OK:
            return "Battery OK: %.2f V%s" % (v, est)
        if self.level == LOW:
            return "Battery LOW: %.2f V%s, below %.2f V. Swap the battery soon." % (v, est, self.warn)
        return "Battery CRITICAL: %.2f V%s, below %.2f V. Stop and swap the battery now." % (v, est, self.critical)
