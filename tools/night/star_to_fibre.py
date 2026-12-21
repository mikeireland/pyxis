#!/usr/bin/env python3
"""
From a chosen star to its light in the fibre, one step after the other (2026-12-17). Runs on the control PC.

    python star_to_fibre.py status                     read-only: which steps are done
    python star_to_fibre.py run --target Achernar      preview: what would be done, nothing is sent
    python star_to_fibre.py run --target Achernar --go do it. THE ROBOTS MOVE.
    python star_to_fibre.py run --target 24.4285,-57.2368 --name Achernar --go     by coordinates, keeping the name
    python star_to_fibre.py run --go --to search       stop after the step "search"
    python star_to_fibre.py run --go --from lock       begin at the step "lock"
    python star_to_fibre.py run ... --place-wait 45    wait up to 45 minutes for the deputy to be put in place (default 30)
    python star_to_fibre.py watch                      read-only: one line every few seconds
    python star_to_fibre.py calibration                read-only: was the star tracker pixel measured again?
    python star_to_fibre.py calibration --save         make the new pixel the default (--discard, --undo)
    python star_to_fibre.py stop                       end everything, robots standing
    python star_to_fibre.py stop --robot Sinistra      only the deputy: its pupil alignment, move to a distance,
                                                       tracking and LED flash; Navis goes on tracking (2026-12-20)
    python star_to_fibre.py stop --robot Navis         only Navis's tracking; the deputy goes on tracking and aligning

Steps:
    robots   the control loops run, the readings make sense, the motors have power
    target   --target NAME (SIMBAD) or RA,DEC in degrees; without it the target already set is used
    level    (2026-12-21) each robot levelled with its legs only, before it turns; never pushing a leg further than
             it can go (see below)
    stars    star tracker cameras on, one image solved on each robot: how far does it have to turn?
    track    the deputy first, then Navis: level, slew, closed loop
    align    LED flash; waits, the robots tracking, until people have put the deputy where the coarse metrology camera
             on Navis sees both its LEDs and it stands still (the one step done by hand); then pupil alignment (stays
             on: the baseline turns with the sky)
    camera   fibre injection (FI) camera set for a star
    search   spiral search until the star is on the FI camera, then held on the target pixel
    lock     tip/tilt piezos on; first (2026-12-21) each piezo pushed once: does the spot move? (--no-piezo-test)
    fibre    find the exact pixel of the fibre with the science camera

A step that is already done is skipped, so after a problem the same command can simply be given again. When a step
fails, the steps before it stay on (the robots go on tracking). Nothing here has any knowledge of its own: every loop
runs in the servers on the robots, so this program may be interrupted at any time. Interrupting it does NOT stop the
robots; "stop" does. "stop" is not an emergency stop: for that use the switch of the motor power.

Putting the deputy in place (2026-12-18): moving it by hand does not end the run. Moved with the GUI's X, Y, Z buttons
while it tracks, it goes on tracking (they send RC.track then). Lifted or tipped, its robot controller stops tracking by
itself (the accelerometer readings make no sense): once both LEDs have been seen standing still for 10 s, it is levelled
and turned to the star again, then the run goes on. Lifted earlier, while it still turns to the star, it is turned to
the star again once it has stood still for 10 s (roll and pitch). A robot that somebody stopped (Stop, no fault) is left
standing and the run ends: whoever stopped it wanted it to stop. --progress FILE writes the step and what the run waits
for (the 3-D view shows it).

A deputy that is not tracking is not pushed by its pupil alignment (2026-12-18): stopped or lifted during the alignment,
the run ends, and whenever a run ends with the deputy not tracking, its pupil alignment is stopped too. Each alignment
step would translate it (the robot controller does that with RC.receive_AlignmentError when it does not track). The
state machine does the same from 18 December on; this also covers one that is older.

Interrupted later, the run tries again by itself (2026-12-21, Shan): from the pupil alignment on (alignment, search,
fine lock, fibre), a robot lifted or tipped, the star lost (clouds, a bump), the search or the fine lock failing, do not
end the run. It stops the search and the fine lock, waits until a lifted robot stands again, and does the steps again
from the beginning: each step looks first at how things are now, so what is still right is skipped and what the
interruption undid is done again (tracking, the LEDs and the pupil alignment, the search, the lock). At most --recover
times (10) and for at most RECOVER_TOTAL_MIN minutes from the first interruption; then it ends as before. A robot that
somebody stopped (no fault) still ends the run at once, and nothing aligns a deputy before both robots track again.

Level first, then turn (2026-12-21, Shan, after the night outside): the robot controller levels whenever it tracks.
On sloping ground it levelled while it turned to the star, the tube rose by 2.7 deg, and the check for an elevation
direction the wrong way round stopped the robot although the direction was right; and where the legs could not level it,
it went on pushing them. Now the step "level" levels each robot first, with its legs only: the levelling target goes
back to the robot's configuration, and while it levels no leg may go higher than it was before or more than 30 mm lower;
when a leg gets within 1 mm of where it was, all three go down together (at most 8 mm in all), so that it has room. A leg that gets there, or
levelling that takes more than 5 minutes, makes the tilt the robot has now its levelling target (RC.update_offsets):
the legs stay, the robot works tilted. The same watch goes on while it turns to the star; a leg 1 mm beyond stops the
robot. The check for a wrong elevation direction leaves out what the tilt has changed since the turn started. A robot
lifted and set down again is levelled again before it turns. RC.status gives the levelling target from 21 December on
(robot_driver must be built again on the robots); with an older one the configuration file is used.

Baseline limits (2026-12-21, Shan: the robots stand on three small boards): the state machine keeps each deputy within
a distance from Navis (baseline_limits, set in the 3-D view). The deputy put down outside them, the run waits at the
LED step as if it were not in place yet, and says so; pushed outside later, the state machine stops its pupil alignment
(it goes on tracking) and the run tries again by itself, which waits the same way until it is back on its board.

While the star is held on the fibre, the search server measures which pixel of the deputy's star tracker belongs to it
and notes it down. "run" reports it at the end. It is the default for the next nights only after "calibration --save".
"""
import argparse
import json
import math
import os
import re
import sys
import time

from pyxis_night import Robot, altaz_now, ask, ask_json, load_setup, target_address, wrap180, HERE

STEPS = ["robots", "target", "level", "stars", "track", "align", "camera", "search", "lock", "fibre"]
CHINESE = {"robots": "机器人就绪", "target": "设目标星", "level": "先调平（只动腿）", "stars": "星敏感器解星图", "track": "两台跟踪这颗星",
           "align": "光瞳对准", "camera": "光纤相机设成看星", "search": "螺旋搜索，把星挪到目标像素", "lock": "压电细锁",
           "fibre": "找光纤的准确位置"}

MIN_ALT_DEG = 45.0          # as in the GUI's Set Target button
TRACK_OK_ARCSEC = 90.0      # on the sky, median over 8 s
TRACK_TIMEOUT_S = 420.0
ALIGN_OK_MM, ALIGN_USABLE_MM, ALIGN_TIMEOUT_S = 5.0, 10.0, 300.0   # fi_search pauses beyond 10 mm
FI_WINDOW = (420, 252, 500, 600)                                   # x, y, width, height: contains the whole field
SLOW_MS = 70000             # connect, stop, reconfigure: the camera servers answer only when it is done
# putting the deputy in place by hand (2026-12-18)
PLACE_WAIT_MIN = 30.0       # minutes: how long the run waits for it
LEDS_STEADY_S = 3.0         # both LEDs seen this long, standing still, before the pupil alignment starts
LEDS_STILL_PX = 3.0         # "standing still": every LED coordinate within this (9 Dec: 0.2-1.4 mm scatter = 0.1-0.3 px)
LEDS_MM = (400.0, 4000.0)   # the distance the pair gives must be possible: noise gives "LEDs" from 0.16 to 10 m (9 Dec)
SET_DOWN_S = 10.0           # a robot that stopped itself because it was lifted: tracks again after this long of the above
SET_DOWN_STILL_DEG = 1.0    # before the LED step: "set down" is roll and pitch possible (< 15 deg) and within this
LIFTS_MAX = 10              # lifted more often than this while turning to the star: the step fails (5 until 21 Dec)
SEARCH_SILENT_S = 60.0      # the search server not answering this long: the step fails
# interrupted from the pupil alignment on: the run tries again by itself (2026-12-21)
RECOVER_MAX = 10            # times (--recover)
RECOVER_TOTAL_MIN = 60.0    # minutes from the first interruption: no more tries after this
RECOVER_PAUSE_S = 5.0       # between the interruption and the next try
PIEZO_TEST_V = 40.0         # 2026-12-21: before the fine lock, each of Sinistra's tip/tilt piezos pushed by this ...
PIEZO_TEST_MIN_PX = 8.0     # ... must move the spot on the FI camera by this (about 24 px expected from [piezo] in
                            # fi_search.toml; 50 V gave < 2 px that night, with the piezo driver off)
# 2026-12-21 (Shan, the night outside): level first, then turn; never force the legs
LEVEL_OK_DEG = 0.25         # the step "level" is done: roll and pitch this close to what the levelling works towards
LEVEL_GOOD_DEG = 0.05       # levelling: goes on until this close, or within LEVEL_OK_DEG and the legs still
LEVEL_STILL_S = 4.0         # for this long
LEVEL_LOWER_MM = 8.0        # the three legs lowered together by at most this while levelling: room for the legs that go up
LEVEL_ROOM_MM = 1.0         # ... when a leg is this close to where it was (and every leg this far from its bottom)
LEVEL_DOWN_MAX_MM = 30.0    # no leg goes further down than this from where it was
LEVEL_DOWN_UNKNOWN_MM = 10.0  # ... or than this, when the readings do not look like "mm from bottom" (bottom unknown)
LEVEL_Z_MM_S = 1.0          # the three legs go down together at this rate (mm/s); 0.5 could not keep up with a rising leg
LEVEL_WATCH_MM = 5.0        # while it tracks (alignment, search, lock, fibre): legs this far beyond the limits of the
                            # step "level" make the tilt they have the target again (once per further 0.5 mm), no stop
LEVEL_NEAR_MM = 0.3         # a leg this close to where it may go: the tilt it has now becomes the target
LEVEL_OVER_MM = 1.0         # a leg this far beyond it: the robot is stopped
LEVEL_TIMEOUT_S = 300.0     # not level after this: the tilt it has now becomes the target
LEG_MM_PER_STEP = 39e-6     # RC.get_movement: z in mm; minus z is the GUI's "mm from bottom"
LEG_TOP_MM = 40.0           # the GUI's and the 3-D view's top for Z


class StepFailed(Exception):
    pass


class OldDriver(Exception):
    """freeze() with a robot_driver that does not report its levelling target: a StepFailed after the robot is stopped."""


class Interrupted(StepFailed):
    """2026-12-21: a step from the pupil alignment on was interrupted by something the run can recover from by itself
    (a robot lifted, the star lost, the search or the fine lock failing). cmd_run tries again (Night.recover)."""


class Lifted(StepFailed):
    """A robot stopped tracking by itself because its accelerometer readings made no sense: lifted or tipped."""

    def __init__(self, name, fault):
        super().__init__("%s 被抬起或倾斜了，自己停了跟踪（%s）" % (name, fault))
        self.name, self.fault = name, fault


class Leds(object):
    """The deputy's two LEDs as the coarse metrology camera on Navis sees them, over the last minute. Only a reading
    that differs from the one before is a new measurement: the server repeats its last one when the flash is off or
    nothing new was found (see _cm_leds_fresh in gui/fsm.py)."""

    def __init__(self, now=None):
        self.last, self.good = None, []
        self.t_bad = time.time() if now is None else now

    def add(self, t, pair, ok):
        """pair: (x1, y1, x2, y2) in pixels as CM.getLEDs gives it; ok: both found, at a possible distance."""
        if pair == self.last:
            return
        self.last = pair
        if ok:
            self.good = [g for g in self.good if t - g[0] < 60.0] + [(t, pair)]
        else:
            self.good, self.t_bad = [], t

    def seen(self, now):
        """Both LEDs in the last new measurement, and that not older than 3 s."""
        return bool(self.good) and now - self.good[-1][0] < 3.0

    def steady(self, now, seconds):
        """Seen in every new measurement for at least `seconds`, and none of the four coordinates moved more than
        LEDS_STILL_PX in that time: the deputy stands where the camera sees it."""
        if not self.seen(now) or now - self.t_bad < seconds or now - self.good[0][0] < seconds:
            return False
        recent = [p for t, p in self.good if now - t <= seconds]
        if len(recent) < max(4, int(0.6 * seconds)):
            return False
        return max(max(p[k] for p in recent) - min(p[k] for p in recent) for k in range(4)) < LEDS_STILL_PX


class Night(object):
    def __init__(self, setup, args):
        self.setup, self.args = setup, args
        self.deputy = args.deputy
        self.robots = {n: Robot(n, setup) for n in (self.deputy, "Navis")}
        navis = setup["Navis"]
        self.ip = navis["ip"]
        self.ports = {"CM": navis["%sCoarseMet" % self.deputy]["port"], "FI": navis["FiberInjection"]["port"],
                      "SC": navis["ScienceCamera"]["port"],
                      "CA": navis["ChiefAux"]["port"],
                      "FS": int(navis["FiberInjection"].get("search_port") or navis["FiberInjection"]["settings"].get("search_port", 4140))}
        self.log_file = None
        if getattr(args, "go", False) or args.command == "stop":
            folder = os.path.join(HERE, "logs")
            os.makedirs(folder, exist_ok=True)
            self.log_file = os.path.join(folder, time.strftime("star_to_fibre_%Y%m%d.log"))
        # 2026-12-18: for the 3-D view, which step and what the run waits for (run --go --progress FILE)
        self.progress_file = getattr(args, "progress", None) if getattr(args, "go", False) else None
        self.leg_limits, self.level_offsets, self.homes, self.old_driver = {}, {}, {}, set()
        self.watch = {}             # name: leg limits while it tracks (see watch_legs)    # 2026-12-21: see level_one
        self.progress = {"steps": STEPS, "step": None, "wait": None, "done": False, "failed": None, "started": time.time(),
                         "deputy": self.deputy}
        self._limits, self.trip_known = None, None      # 2026-12-21: see limits()

    # -------------------------------------------------------------- talking
    def say(self, text):
        line = time.strftime("%H:%M:%S  ") + text
        print(line, flush=True)
        if self.log_file:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def note(self, **items):
        """Writes the progress file (--progress) with these items changed. A file that cannot be written does not
        stop the run: it is only for the 3-D view."""
        if not self.progress_file:
            return
        self.progress.update(items, t=time.time(), pid=os.getpid())
        try:
            tmp = self.progress_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.progress, f)
            os.replace(tmp, self.progress_file)
        except OSError:
            pass                # Windows: the view may be reading it at this moment; the next one gets through

    def ask(self, prefix, command, timeout_ms=4000):
        r = ask(self.ip, self.ports[prefix], "%s.%s" % (prefix, command), timeout_ms)
        return None if r is None else r.strip().strip('"')

    def ask_json(self, prefix, command, timeout_ms=4000):
        """The reply as a dictionary, {} if there is none."""
        r = ask_json(self.ip, self.ports[prefix], "%s.%s" % (prefix, command), timeout_ms)
        return r if isinstance(r, dict) and "_text" not in r else {}

    def fsm(self, command, timeout_ms=6000):
        for _ in range(3):      # it is busy for some seconds when a server does not answer
            r = ask(self.setup["FSM"]["ip"], self.setup["FSM"]["port"], command, timeout_ms)
            if r is not None:
                return r
        raise StepFailed("状态机不回话（命令 %s）。看 Navis 上 fsm.py 在不在跑" % command.split()[0])

    def fsm_start(self, command):
        r = self.fsm(command).strip().strip('"')
        if r not in ("null", "None", ""):
            raise StepFailed("状态机拒绝了 %s：%s" % (command, r))

    def process(self, kind, robot):
        """State of a process of the state machine: "STOP", "SLEW_CLOSE", "TRACKING", ..."""
        m = re.search(r"'%s': <\w+\.(\w+)" % robot, self.fsm("fsm_status %s" % kind))
        return m.group(1) if m else "?"

    @staticmethod
    def wait(condition, timeout_s, every_s=0.5):
        end = time.time() + timeout_s
        while True:
            r = condition()
            if r:
                return r
            if time.time() > end:
                return r
            time.sleep(every_s)

    # -------------------------------------------------------------- 1 robots
    def loop_runs(self, robot):
        a = robot.rc_status()
        if not a or "loop_counter" not in a:
            return None, False
        time.sleep(0.3)
        b = robot.rc_status() or a
        return b, b.get("loop_counter") != a["loop_counter"]

    def robots_done(self):
        for name, r in self.robots.items():
            s, runs = self.loop_runs(r)
            if not s:
                return False, "%s 的机器人控制不回话" % name
            if not runs:
                return False, "%s 的控制循环没开" % name
            if s.get("link", "ok") != "ok" or s.get("fault"):
                return False, "%s：%s" % (name, s.get("fault") or s.get("link"))
            if s.get("gss_state") == "ROBOT_IDLE":
                return False, "%s 在空闲状态，没和电机板说话" % name
            if s.get("roll") is None or s.get("pitch") is None or max(abs(s["roll"]), abs(s["pitch"])) > 18000:
                return False, "%s 的倾角读数不对（横滚 %s，俯仰 %s）" % (name, s.get("roll"), s.get("pitch"))
            if not s.get("el_dir_set"):
                return False, "%s 的俯仰方向没设（先运行 pyxis_night.py probe %s）" % (name, name)
        try:
            m = json.loads(self.fsm("motor_status"))
            p = json.loads(self.fsm("power_status"))
        except ValueError:
            return False, "状态机没给出电机电流"
        for name in self.robots:
            if m.get(name, {}).get("level") not in ("OK", "UNKNOWN"):
                return False, "%s 的电机电源：%s" % (name, m.get(name, {}).get("level"))
            if p.get(name, {}).get("level") == "CRITICAL":
                return False, "%s 的电池太低，先换电池" % name
        return True, "两台的控制循环都在转，读数正常"

    def robots_do(self):
        for name, r in self.robots.items():
            s, runs = self.loop_runs(r)
            if not s:
                raise StepFailed("%s 的机器人控制不回话" % name)
            # 2026-12-18: also the fault a lift leaves (it ends a run since that day, see still_tracking): RC.start clears
            # it, as the GUI's Start button does; nothing moves. Still lifted or tipped, the tilt check below says so.
            lifted = "accelerometer" in (s.get("fault") or "") and s.get("gss_state") != "ROBOT_TRACK"
            if not runs or s.get("gss_state") == "ROBOT_IDLE" or lifted:
                self.say("%s：%s（RC.start，再发零速度 RC.stop）" % (name, "清掉被抬起时留下的故障" if lifted and runs else "启动控制循环"))
                r.rc("RC.start")
                time.sleep(1.5)
                r.rc("RC.stop")
        self.wait(lambda: self.robots_done()[0], 10)

    # -------------------------------------------------------------- 2 target
    def target(self):
        ip, port = target_address(self.setup)
        c = ask_json(ip, port, "TS.getCoordinates") or {}
        try:
            return float(c["RA"]), float(c["DEC"])
        except (KeyError, TypeError, ValueError):
            return None

    def wanted(self):
        """(ra, dec, name) asked for with --target, or None."""
        text = self.args.target
        if not text:
            return None
        if getattr(self, "_wanted", None):
            return self._wanted
        m = re.fullmatch(r"\s*([-+\d.]+)\s*,\s*([-+\d.]+)\s*", text)
        if m:
            # 2026-12-17: --name keeps the star's name in the target server when it is given by coordinates
            name = (getattr(self.args, "name", None) or "").strip() or "RA %s Dec %s" % m.groups()
            self._wanted = float(m.group(1)) % 360.0, float(m.group(2)), name
            return self._wanted
        sys.path.insert(0, os.path.join(HERE, "..", "..", "gui", "classes"))
        import simbad_mirror
        try:
            table, server = simbad_mirror.run(lambda simbad: simbad.query_object(text))
        except RuntimeError as error:
            raise StepFailed("查不到星名（%s）。可以直接给坐标：--target RA度,Dec度" % error)
        if table is None or len(table) == 0:
            raise StepFailed("SIMBAD 里没有“%s”" % text)
        low = {c.lower(): c for c in table.colnames}
        ra, dec = table[low["ra"]][0], table[low["dec"]][0]
        if not isinstance(ra, (int, float)) and " " in str(ra):     # older astroquery: "01 37 42.8"
            from astropy.coordinates import SkyCoord
            p = SkyCoord(str(ra), str(dec), unit=("hourangle", "deg"))
            ra, dec = p.ra.deg, p.dec.deg
        self._wanted = float(ra), float(dec), text
        return self._wanted

    def target_done(self):
        have, want = self.target(), self.wanted()
        if have is None:
            return False, "Target 服务器不回话"
        if want is not None and (abs(wrap180(have[0] - want[0])) > 0.01 or abs(have[1] - want[1]) > 0.01):
            return False, "要把目标设成 %s（RA %.4f，Dec %.4f）" % (want[2], want[0], want[1])
        if have == (0.0, 0.0):
            return False, "还没有目标：用 --target 给一颗星"
        alt, az = altaz_now(*have)
        if alt < MIN_ALT_DEG:
            return False, "目标现在高度只有 %.1f°（至少要 %.0f°）" % (alt, MIN_ALT_DEG)
        return True, "目标 RA %.4f  Dec %.4f，高度 %.1f°，方位 %.1f°" % (have[0], have[1], alt, az)

    def target_do(self):
        want = self.wanted()
        if want is None:
            return
        alt, az = altaz_now(want[0], want[1])
        if alt < MIN_ALT_DEG:
            raise StepFailed("%s 现在高度只有 %.1f°（至少要 %.0f°），换一颗星或等一等" % (want[2], alt, MIN_ALT_DEG))
        tracking = [n for n, r in self.robots.items() if (r.rc_status() or {}).get("gss_state") == "ROBOT_TRACK"]
        if tracking:
            raise StepFailed("%s 正在跟踪另一颗星。先运行 stop，再换目标" % "、".join(tracking))
        ip, port = target_address(self.setup)
        ask(ip, port, "TS.setCoordinates %.6f,%.6f" % (want[0], want[1]))
        ask(ip, port, 'TS.setTargetName "%s"' % want[2].replace('"', ""))

    # -------------------------------------------------------------- 2b level
    # 2026-12-21 (Shan, the night outside): the robot controller levels all the time it tracks, so the state machine's
    # start_STprocess levelled while it turned. On sloping ground that raised the tube by 2.7 deg during the turn, the
    # height error grew, and the check for a wrong elevation direction stopped Sinistra although nothing was wrong. And
    # with too little leg left it went on pushing the legs. Now: level first, with the legs only, before the star images
    # are taken; lower all three legs by LEVEL_LOWER_MM first, so that the ones that go up have room; never let a leg go
    # higher than it was before or further down than LEVEL_DOWN_MAX_MM; when a leg gets there, or levelling takes longer
    # than LEVEL_TIMEOUT_S, the tilt the robot has now becomes its levelling target (RC.update_offsets), so the legs stay.
    @staticmethod
    def legs(s):
        """Height of each leg, mm (from the step counts of RC.status, as the GUI's "mm from bottom"), or None."""
        try:
            return [-float(v) * LEG_MM_PER_STEP for v in s["delta_motors"][3:6]]
        except (KeyError, TypeError, ValueError, IndexError):
            return None

    @staticmethod
    def tilt(s):
        """(roll, pitch) the accelerometers give, arcsec, or None if they make no sense (lifted, < 15 deg as the robot asks)."""
        try:
            r, p = float(s["roll"]), float(s["pitch"])
        except (KeyError, TypeError, ValueError):
            return None
        return (r, p) if max(abs(r), abs(p)) < 15 * 3600.0 else None

    def home_target(self, name):
        """(roll, pitch) target in the robot's configuration file (servers/robot_controller/config), arcsec, or None."""
        if name not in self.homes:
            found = None
            try:
                with open(os.path.join(HERE, "..", "..", "servers", "robot_controller", "config", "%sRobotControl.toml" % name), encoding="utf-8") as f:
                    text = f.read()
                v = [re.search(r"^\s*%s\s*=\s*([-+\d.eE]+)" % k, text, re.M) for k in ("roll_target", "pitch_target")]
                found = (float(v[0].group(1)), float(v[1].group(1))) if all(v) else None
            except (OSError, ValueError):
                pass
            self.homes[name] = found
        return self.homes[name]

    def level_target(self, name, s):
        """(roll, pitch) the robot's levelling works towards, arcsec. RC.status gives it from 21 December on, and what
        RC.update_offsets has added to it; an older robot_driver does not: then the configuration file plus what this
        run has changed."""
        if "roll_target" in s and "pitch_target" in s:
            return float(s["roll_target"]), float(s["pitch_target"])
        if name not in self.old_driver:
            self.old_driver.add(name)
            self.say("注意：%s 的机器人控制程序是旧版，不报调平目标；按配置文件算。之前的运行改过目标的话，这里看不到（重新编译 robot_driver 后就有）" % name)
        home, off = self.home_target(name) or (0.0, 0.0), self.level_offsets.get(name, (0.0, 0.0))
        return home[0] + off[0], home[1] + off[1]

    def level_error(self, name, s):
        """Degrees from the levelling target, or None (no sensible reading)."""
        t = self.tilt(s)
        if t is None:
            return None
        g = self.level_target(name, s)
        return math.hypot(t[0] - g[0], t[1] - g[1]) / 3600.0

    def set_leg_limits(self, name, h, spare=0.0):
        """Where each leg may go from now on, h being the heights before the legs were lowered: not higher than that
        (plus spare), not more than LEVEL_DOWN_MAX_MM lower. The heights are the GUI's "mm from bottom": step counts
        since the robot controller started, the legs at the bottom then (the GUI and the 3-D view count so, with the
        top at 40 mm). While they look like that (all within -2 and LEG_TOP_MM + 5 mm), also not below 0 and not above
        LEG_TOP_MM: a robot started with its legs up then rather levels less than it pushes a leg."""
        plausible = all(-2.0 <= x <= LEG_TOP_MM + 5.0 for x in h)
        self.leg_limits[name] = [(max(x - LEVEL_DOWN_MAX_MM, min(0.0, x)) if plausible else x - LEVEL_DOWN_UNKNOWN_MM,
                                  min(x + spare, max(LEG_TOP_MM, x))) for x in h]

    def leg_check(self, name, s):
        """"over" (a leg further than LEVEL_OVER_MM beyond where it may go), "near" (within LEVEL_NEAR_MM) or ""."""
        h, lim = self.legs(s), self.leg_limits.get(name)
        if not h or not lim:
            return ""
        if any(x > hi + LEVEL_OVER_MM or x < lo - LEVEL_OVER_MM for x, (lo, hi) in zip(h, lim)):
            return "over"
        if any(x > hi - LEVEL_NEAR_MM or x < lo + LEVEL_NEAR_MM for x, (lo, hi) in zip(h, lim)):
            return "near"
        return ""

    def at_bottom(self, name, s):
        """A leg near 0 "mm from bottom" with 0 as its lower limit: no room to go down (e.g. the robot controller was
        just started, which counts the legs from 0)."""
        h, lim = self.legs(s) or [], self.leg_limits.get(name) or []
        return any(lo == 0.0 and x < lo + LEVEL_NEAR_MM + 0.2 for x, (lo, hi) in zip(h, lim))

    def legs_text(self, name, s):
        h, lim = self.legs(s) or [], self.leg_limits.get(name) or []
        return "，".join("%.1f mm（%.1f 到 %.1f）" % (x, lo, hi) for x, (lo, hi) in zip(h, lim))

    def freeze(self, name, s, why):
        """The tilt the robot has now becomes its levelling target: the legs stay where they are. Not with a robot_driver
        older than 21 December: it does not report its target, so what an earlier run of this tool set (or the GUI) is
        not known here, and "now minus the configured target" could push the target beyond the tilt: the legs would go
        on to their ends. Then OldDriver (the caller stops the robot)."""
        t, g = self.tilt(s), self.level_target(name, s)
        if t is None:
            return
        if "roll_target" not in s or "pitch_target" not in s:
            raise OldDriver("%s：%s。它的机器人控制程序是旧版，不报调平目标，这里不能安全地把现在的倾斜设为目标，所以停下了。"
                            "在 %s 上重新编译 robot_driver 后再运行同一条命令；或者先在 GUI 里手动调平，再运行" % (name, why, name))
        d = (t[0] - g[0], t[1] - g[1])
        self.robots[name].rc("RC.update_offsets 0,0,%.1f,%.1f" % d)
        o = self.level_offsets.get(name, (0.0, 0.0))
        self.level_offsets[name] = (o[0] + d[0], o[1] + d[1])
        self.say("%s：%s。不硬伸腿：把现在的倾斜（横滚 %.2f°，俯仰 %.2f°，离原目标 %.2f°）设为调平目标" % (
            name, why, t[0] / 3600.0, t[1] / 3600.0, math.hypot(*d) / 3600.0))

    def level_done(self):
        parts = []
        for name, r in self.robots.items():
            s = r.rc_status() or {}
            if s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status", 0) != 0:
                parts.append("%s 在转向或跟踪" % name)     # the state machine's levelling goes on: not ours to change
                continue
            e = self.level_error(name, s)
            if e is None:
                return False, "%s 的倾角读数不对（横滚 %s，俯仰 %s）" % (name, s.get("roll"), s.get("pitch"))
            if e > LEVEL_OK_DEG:
                return False, "%s 离调平目标还差 %.2f°：先调平（只动腿），再转向" % (name, e)
            if name not in self.leg_limits and self.legs(s) and s.get("gss_state") != "ROBOT_TRACK":
                self.set_leg_limits(name, self.legs(s), 2 * LEVEL_NEAR_MM)   # level already: while it turns, no leg higher
            parts.append("%s 差 %.2f°" % (name, e))
        return True, "都是平的：" + "，".join(parts)

    def level_do(self):
        for name, r in self.robots.items():
            s = r.rc_status() or {}
            if s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status", 0) != 0:
                continue
            e = self.level_error(name, s)
            if e is not None and e <= LEVEL_OK_DEG and s.get("gss_state") != "ROBOT_TRACK":
                continue
            for lifts in range(LIFTS_MAX + 1):
                try:
                    self.level_one(name)
                    break
                except Lifted as lifted:
                    if lifts == LIFTS_MAX:
                        raise StepFailed("%s 在调平的时候第 %d 次自己停了（%s）。如果没人碰它，就是加速度计有问题" % (
                            name, lifts + 1, lifted.fault))
                    self.wait_set_down(name, lifted.fault)
        self.note(wait=None, robot=None)

    def level_one(self, name):
        """Levels one robot with its legs only (RC.track with nothing but zeros, star tracker idle), the way described
        above. Ends with RC.stop: the robot stands, level or with the tilt it had when the legs could not go further."""
        r = self.robots[name]
        s = r.rc_status() or {}
        h0 = self.legs(s)
        if h0 is None or self.tilt(s) is None:
            raise StepFailed("%s 的倾角或腿的读数不对（横滚 %s，俯仰 %s），不能调平" % (name, s.get("roll"), s.get("pitch")))
        try:
            # what the last run set as the target was for where the robot stood then: back to the configured one
            if "roll_offset" in s and "pitch_offset" in s:
                d = (-float(s["roll_offset"]), -float(s["pitch_offset"]))     # RC.status from 21 December on
            else:
                o = self.level_offsets.get(name, (0.0, 0.0))
                d = (-o[0], -o[1])
            if max(abs(d[0]), abs(d[1])) > 1.0:
                r.rc("RC.update_offsets 0,0,%.1f,%.1f" % d)
                o = self.level_offsets.get(name, (0.0, 0.0))
                self.level_offsets[name] = (o[0] + d[0], o[1] + d[1])
                self.say("%s：调平目标回到配置里的值（横滚 %+.0f\"，俯仰 %+.0f\"）" % (name, d[0], d[1]))
                time.sleep(0.3)
                s = r.rc_status() or s
            e = self.level_error(name, s)
            if e is None:
                raise StepFailed("%s 的倾角读数不对（横滚 %s，俯仰 %s），不能调平" % (name, s.get("roll"), s.get("pitch")))
            if e <= LEVEL_GOOD_DEG:
                self.set_leg_limits(name, h0, 2 * LEVEL_NEAR_MM)
                self.say("%s 本来就是平的（差 %.2f°）" % (name, e))
                if s.get("gss_state") == "ROBOT_TRACK":
                    self.stop_hard(r)       # not left levelling on its own with nobody watching its legs
                return
            self.note(wait="level", robot=name)
            # 2026-12-21: no leg higher than it was; when one gets close to that, all three go down together (at most
            # LEVEL_LOWER_MM: that night it was 8 mm), so that it has room to go up. Lowered only when one needs it:
            # a leg that goes down needs room too, and the legs must not walk down each time it is levelled again
            self.set_leg_limits(name, h0)
            self.say("%s：调平（只动腿），差 %.2f°。腿不会比开始时高；有腿快到时，三条腿一起降，最多 %.0f mm" % (
                name, e, LEVEL_LOWER_MM))
            r.rc("RC.set_st 0")
            level, z, m0 = "RC.track 1,0,0,%.1f,0,0,0,0", 0, sum(h0) / 3.0    # as the GUI's Level button, z in mm/s
            r.rc(level % z)
            t0, why, seen, told, missed = time.time(), None, [], False, 0
            while True:
                time.sleep(0.5)
                s = r.rc_status() or {}
                if not s:
                    # no answer: the legs must not go on down meanwhile (the controller has no timeout for that)
                    missed += 1
                    if z:
                        r.rc(level % 0)
                        z = 0
                    if missed < 3:
                        continue
                    raise StepFailed("%s 调平的时候不回话了（连着 %d 次），已让它停下" % (name, missed))
                missed = 0
                if "accelerometer" in (s.get("fault") or ""):
                    raise Lifted(name, s.get("fault"))
                if s.get("gss_state") != "ROBOT_TRACK":
                    raise StepFailed("%s 调平的时候停下了（%s）。有人按了停的话，就是想让它停" % (name, s.get("fault") or s.get("gss_state")))
                e, h, now = self.level_error(name, s), self.legs(s), time.time()
                # done: close enough, or close and the legs no longer move (too small a rate moves no motor)
                seen = [x for x in seen if now - x[0] <= LEVEL_STILL_S] + ([(now, h)] if h else [])
                still = bool(seen) and now - seen[0][0] >= LEVEL_STILL_S - 0.6 and all(
                    max(x[1][k] for x in seen) - min(x[1][k] for x in seen) < 0.05 for k in range(3))
                if e is not None and (e <= LEVEL_GOOD_DEG or (e <= LEVEL_OK_DEG and still)):
                    self.say("%s 调平了（差 %.2f°，用了 %.0f 秒，三条腿一起降了 %.1f mm）" % (name, e, now - t0, m0 - sum(h or h0) / 3.0))
                    break
                legs, lim = self.leg_check(name, s), self.leg_limits[name]
                if legs == "over":
                    raise StepFailed("%s 的腿超出了允许的范围（%s），已停下" % (name, self.legs_text(name, s)))
                if h:
                    up = min(hi - x for x, (lo, hi) in zip(h, lim))
                    down = min(x - lo for x, (lo, hi) in zip(h, lim))
                    lowered = m0 - sum(h) / 3.0
                    # from 1 mm of room on, down until 2.5 mm (or 8 mm in all, or a leg near its bottom)
                    want = -LEVEL_Z_MM_S if up < (2.5 * LEVEL_ROOM_MM if z else LEVEL_ROOM_MM) and lowered < LEVEL_LOWER_MM and down > LEVEL_ROOM_MM else 0
                    if want != z:
                        r.rc(level % want)
                        z = want
                        if z and not told:
                            told = True
                            self.say("%s：有腿快到开始时的高度了，三条腿一起往下降（最多 %.0f mm）" % (name, LEVEL_LOWER_MM))
                # lowering may not keep up with a leg that goes up: no more than LEVEL_NEAR_MM higher than it was
                if legs == "near" and (not z or (h and min(hi - x for x, (lo, hi) in zip(h, lim)) < -LEVEL_NEAR_MM)):
                    why = "腿到头了（%s）" % self.legs_text(name, s)
                    if self.at_bottom(name, s):
                        why += "。腿的读数在底部，没有往下的余量，所以没调平；想调平，先在 GUI 里把三条腿一起升 10–15 mm 再运行"
                elif time.time() - t0 > LEVEL_TIMEOUT_S:
                    why = "%.0f 秒还没调平（还差 %s°）" % (LEVEL_TIMEOUT_S, "%.2f" % e if e is not None else "?")
                if why:
                    if z:
                        r.rc(level % 0)
                    self.freeze(name, s, why)
                    self.legs_stay(name)
                    break
        except OldDriver as old:
            self.stop_hard(r)
            raise StepFailed(str(old))
        except BaseException:
            self.stop_hard(r)       # never leave it levelling on its own: nothing would watch its legs
            raise
        self.stop_hard(r)

    def stop_hard(self, r, tries=10):
        """RC.stop, again until it is answered (about 30 s at most): a robot left levelling, or with its legs going
        down, would go on by itself."""
        for k in range(tries):
            if r.rc("RC.stop") is not None:
                return True
            time.sleep(2.0)
        self.say("注意：%s 不回 RC.stop（试了 %d 次）。它可能还在动腿：用急停或 GUI 停它" % (r.name, tries))
        return False

    def legs_stay(self, name, seconds=3.0, timeout_s=12.0):
        """After freeze(): the legs should stop. A leg beyond where it may go: StepFailed (the caller stops the robot)."""
        r, seen, t0 = self.robots[name], [], time.time()
        while time.time() - t0 < timeout_s:
            time.sleep(0.5)
            s = r.rc_status() or {}
            if self.leg_check(name, s) == "over":
                raise StepFailed("%s 设了新目标以后腿还在走，超出了允许的范围（%s），已停下" % (name, self.legs_text(name, s)))
            h, now = self.legs(s), time.time()
            if not h:
                continue
            seen = [x for x in seen if now - x[0] <= seconds] + [(now, h)]
            if now - seen[0][0] >= seconds - 0.6 and all(max(x[1][k] for x in seen) - min(x[1][k] for x in seen) < 0.1 for k in range(3)):
                return True
        self.say("注意：%s 设了新目标以后腿还没完全停（%s）" % (name, self.legs_text(name, r.rc_status() or {})))
        return False

    # -------------------------------------------------------------- 3 stars
    def tracking(self, name):
        s = self.robots[name].rc_status() or {}
        return s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status") == 3, s

    def stars_done(self):
        if all(self.tracking(n)[0] for n in self.robots):
            return True, "两台已经在跟踪"
        return False, "要让两台的星敏感器每帧存盘，各解一张星图"

    def camera_saving(self, name):
        r = self.robots[name]
        state = (r.cam_json("status") or {}).get("camstate", "")
        if not state:
            raise StepFailed("%s 的星敏感器服务器不回话" % name)
        if "Not Connected" in state:
            self.say("%s：连接星敏感器" % name)
            reply = r.cam("connect", SLOW_MS)
            state = (r.cam_json("status") or {}).get("camstate", "")
            if "Not Connected" in state or not state:
                raise StepFailed("%s 的星敏感器连不上：%s" % (name, reply))
        exptime = (r.cam_json("getparams") or {}).get("exptime", 0)
        if "Saving 1 frames" in state and exptime >= 100000:
            return
        if name == "Navis":
            reply = r.cam("switchPlateSolve", SLOW_MS) or ""
            if "Switched" not in reply:
                raise StepFailed("Navis 的星敏感器没有切到解星图模式：%s" % reply)
        else:
            if "Running" in state:
                r.cam("stop", SLOW_MS)
            reply = r.cam("start 1,0", SLOW_MS) or ""
            if "Starting" not in reply:
                raise StepFailed("%s 的星敏感器没有开拍：%s" % (name, reply))
            if exptime < 100000:
                self.say("注意：%s 的星敏感器曝光只有 %.0f ms，解星图一般用 250 ms" % (name, exptime / 1000.0))

    def solve(self, name):
        r, why = self.robots[name], "不回话"
        for _ in range(3):
            a = ask_json(r.ip, r.port("PlateSolver"), "PS.solve_now 12,5") or {}
            if "id" not in a:
                raise StepFailed("%s 的 plate solver 不回话，或版本太旧" % name)

            def result():
                b = ask_json(r.ip, r.port("PlateSolver"), "PS.solve_result") or {}
                return b.get("result") if not b.get("running", True) else None
            res = self.wait(result, 30) or {}
            if res.get("solved"):
                return res
            why = res.get("reason", "没有结果")
            time.sleep(1)
        raise StepFailed("%s 解不出星图：%s。看镜头盖、云、露水、对焦" % (name, why))

    def look(self, name):
        """Star tracker saving, one image solved: how far does it have to turn? Refuses more than --max-turn."""
        t = self.target()
        if t is None:
            raise StepFailed("Target 服务器不回话")
        self.camera_saving(name)
        s = self.solve(name)
        alt, az = altaz_now(*t)
        d_az, d_alt = wrap180(az - s["az_deg"]), alt - s["alt_deg"]
        self.say("%s 现在指向高度 %.1f°、方位 %.1f°；到目标要转：方位 %+.1f°，高度 %+.1f°" % (name, s["alt_deg"], s["az_deg"], d_az, d_alt))
        if max(abs(d_az), abs(d_alt)) > self.args.max_turn:
            raise StepFailed("%s 要转的角度超过 %.0f°。先用手把它摆得近一些；线缆够长的话，也可以加 --max-turn %d" % (
                name, self.args.max_turn, math.ceil(max(abs(d_az), abs(d_alt)) / 5.0) * 5))

    def stars_do(self):
        for name in self.robots:
            if self.tracking(name)[0]:
                continue
            self.look(name)
        self.solved = True

    # -------------------------------------------------------------- 4 track
    def error_arcsec(self, s):
        """How far the star is from the reference pixel, on the sky; None if there is no fresh measurement."""
        o, t = s.get("st_offsets") or [0, 0], self.target()
        if not t or not 0 <= s.get("offset_age_s", -1) < 10:
            return None
        return math.hypot(o[0] * math.cos(math.radians(altaz_now(*t)[0])), o[1])

    def track_done(self):
        parts = []
        for name in self.robots:
            ok, s = self.tracking(name)
            ps = self.robots[name].ps_status() or {}
            if not ok or ps.get("state") != 1:
                return False, "%s 还没在跟踪（%s / %s）" % (name, s.get("gss_state"), s.get("st_state"))
            e = self.error_arcsec(s)
            if e is not None and e > 400:
                return False, "%s 离星还有 %.0f\"" % (name, e)
            parts.append("%s %s" % (name, "离星 %.0f\"" % e if e is not None else "最近没解出星图"))
        return True, "都在跟踪：" + "，".join(parts)

    def track_do(self):
        for name in self.robots:
            ok, s = self.tracking(name)
            e = self.error_arcsec(s) if ok else None
            if ok and e is not None and e < TRACK_OK_ARCSEC:
                continue
            if not ok and not getattr(self, "solved", False):
                self.stars_do()     # with --from track: nobody has looked yet how far it has to turn
            self.track_one(name, start=not ok)

    def track_one(self, name, start):
        """Level, slew and close the loop on one robot. 2026-12-18: lifted or tipped meanwhile (people moving it before
        the run asks for it), the robot stops by itself; the run then waits until it stands again, solves a star image
        and starts it again, instead of ending."""
        for lifts in range(LIFTS_MAX + 1):
            try:
                if lifts:
                    self.level_one(name)    # 2026-12-21: level first, then turn (it may stand somewhere else now)
                    self.look(name)
                self.track_once(name, start)
            except Lifted as lifted:
                if lifts == LIFTS_MAX:
                    raise StepFailed("%s 在转向星的时候第 %d 次自己停了（%s）。如果没人碰它，就是加速度计有问题" % (
                        name, lifts + 1, lifted.fault))
                self.wait_set_down(name, lifted.fault)
                start = True
                continue
            if lifts:
                self.note(wait=None, robot=None)
            # 2026-12-21: from now on the pupil alignment and the jog move the legs on purpose, and the levelling goes
            # on while the sky turns (on a slope the legs creep, about 2 mm an hour at 3 deg): watched loosely, see
            # watch_legs
            lim = self.leg_limits.pop(name, None)
            if lim:
                self.watch[name] = [[lo - LEVEL_WATCH_MM, hi + LEVEL_WATCH_MM] for lo, hi in lim]
            return

    def wait_set_down(self, name, fault):
        """Waits until a robot that stopped itself because it was lifted or tipped stands again: roll and pitch possible
        (under 15 deg, as robotThread.cpp asks) and within SET_DOWN_STILL_DEG for SET_DOWN_S. The LEDs cannot tell it
        here: the deputy may still be far from where Navis's camera sees them. At most --place-wait minutes."""
        self.say("%s 被抬起或倾斜了，自己停了跟踪（%s）。放下、站稳 %.0f 秒后，会重新调平、转向星" % (name, fault, SET_DOWN_S))
        self.note(wait="set_down", robot=name)
        t0, seen = time.time(), []
        while time.time() - t0 < 60.0 * self.args.place_wait:
            time.sleep(0.5)
            now, s = time.time(), self.robots[name].rc_status() or {}
            try:
                rp = (float(s["roll"]) / 3600.0, float(s["pitch"]) / 3600.0)        # RC.status gives arcsec
                ok = s.get("link", "ok") == "ok" and max(abs(rp[0]), abs(rp[1])) < 15.0
            except (KeyError, TypeError, ValueError):
                ok = False
            if not ok:
                seen = []
                continue
            seen = [x for x in seen if now - x[0] <= SET_DOWN_S] + [(now, rp)]
            if any(max(x[1][k] for x in seen) - min(x[1][k] for x in seen) > SET_DOWN_STILL_DEG for k in (0, 1)):
                seen = seen[-1:]
                continue
            if now - seen[0][0] >= SET_DOWN_S - 0.5:
                self.note(wait="retrack", robot=name)
                self.say("%s 放下了（%.0f 秒没动）：重新开始跟踪，它会先调平、再转向星。手离开它" % (name, SET_DOWN_S))
                return
        raise StepFailed("等了 %.0f 分钟，%s 还没有放稳（加速度计的读数一直在变，或不可能）。放稳以后再运行同一条命令" % (
            self.args.place_wait, name))

    def track_once(self, name, start):
        r = self.robots[name]
        if start:
            self.say("%s：开始找星流程（会调平、盲转，再进闭环跟踪）" % name)
            self.fsm_start("start_STprocess %s" % name)
        t0, state, first_alt, good, t_closed = time.time(), "", None, [], None
        tilts, held = [], self.legs(r.rc_status() or {})
        while True:
            time.sleep(0.5)
            s = r.rc_status() or {}
            # 2026-12-21: it levels while it turns (on a slope the tilt changes as it turns): the tilts seen since it
            # started, and its legs, which may not go beyond where the step "level" let them
            t = self.tilt(s)
            if t is not None:
                tilts.append(t)
            legs = self.leg_check(name, s) if s.get("gss_state") == "ROBOT_TRACK" else ""
            if legs == "over":
                self.fsm("stop_STprocess %s" % name)
                r.rc("RC.stop")
                raise StepFailed("%s 转向时腿超出了允许的范围（%s），已停下，不硬伸腿。地面太斜的话换个平一点的地方" % (
                    name, self.legs_text(name, s)))
            h = self.legs(s)
            if legs == "near" and h and (not held or max(abs(a - b) for a, b in zip(h, held)) > 0.1):
                try:
                    self.freeze(name, s, "转向时腿到头了（%s）" % self.legs_text(name, s))
                except OldDriver as old:
                    self.fsm("stop_STprocess %s" % name)
                    self.stop_hard(r)
                    raise StepFailed(str(old))
                held = h                # again only once they have moved since
            if s.get("st_state") and s["st_state"] != state:
                state = s["st_state"]
                o = s.get("st_offsets", [0, 0])
                self.say("%s：%s（离目标 方位 %+.0f\"，高度 %+.0f\"）" % (name, state, o[0], o[1]))
                if state == "ST_SLEW_BLIND":
                    first_alt = abs(o[1])
                t_closed = time.time() if state == "ST_SLEW_CLOSE" else None
            if time.time() - t0 > 5 and self.process("ST", name) == "STOP":
                if "accelerometer" in (s.get("fault") or ""):
                    raise Lifted(name, s.get("fault"))
                raise StepFailed("%s 的找星流程自己停了：%s" % (name, s.get("fault") or "看状态机的事件日志"))
            fresh = 0 <= s.get("offset_age_s", -1) < 2 and t_closed and time.time() - t_closed > 2
            if fresh:
                alt = abs(s["st_offsets"][1])
                if first_alt is None:
                    first_alt = alt
                # with the elevation direction the wrong way round it turns away from the star. 2026-12-21: less what
                # the tilt has changed since it started (levelling while it turns moves the tube too: 2.7 deg that night)
                d = max((math.hypot(t[0] - a[0], t[1] - a[1]) for a in tilts), default=0.0) if t is not None else 0.0
                if alt > first_alt + 900 + d and alt > 1.3 * first_alt + d:
                    self.fsm("stop_STprocess %s" % name)
                    raise StepFailed("%s 的高度偏差越转越大（%.0f\" 变成 %.0f\"，调平带来的变化最多 %.0f\"），已停下。镜头多半倒向了另一侧：发 RC.set_el_dir %d 再来" % (
                        name, first_alt, alt, d, -int(s.get("el_dir", 1))))
                good = [(t, e) for t, e in good if time.time() - t < 8] + [(time.time(), self.error_arcsec(s))]
                values = sorted(e for _, e in good if e is not None)
                if len(values) >= 8 and values[len(values) // 2] < TRACK_OK_ARCSEC:
                    self.say("%s：跟上了，离星 %.0f\"" % (name, values[len(values) // 2]))
                    return
            if time.time() - t0 > TRACK_TIMEOUT_S:
                ps = r.ps_status() or {}
                raise StepFailed("%s %.0f 分钟还没跟上（%s；plate solver：%s）" % (name, TRACK_TIMEOUT_S / 60, state, ps.get("description")))

    # -------------------------------------------------------------- 5 align
    def alignment(self):
        """(up/down mm, sideways mm, measurement) or None: no answer, or both LEDs not found. 2026-12-18: the server
        then answers angles 0, 0, -1, -1 mm and a distance of -1 (image::compute_alignment_error, getDistance), which
        counted as "aligned within 5 mm" when it came between two real measurements."""
        c = self.setup["Navis"]["%sCoarseMet" % self.deputy]["settings"]
        r = self.ask_json("CM", "getAlignmentError %s, %s, %s, %s" % (c["beta"], c["gamma"], json.dumps({"x": c["x0"][0], "y": c["x0"][1]}),
                                                                     json.dumps({"x": c["alpha_c"][0], "y": c["alpha_c"][1]})))
        try:
            a1, a2, dp = r["alpha_1"], r["alpha_2"], (float(r["dlt_p"]["x"]), float(r["dlt_p"]["y"]))
            lost = dp == (-1.0, -1.0) and all(float(a[k]) == 0.0 for a in (a1, a2) for k in ("x", "y"))
            if lost or ("d_mm" in r and float(r["d_mm"]) <= 0):
                return None
            return dp[0], dp[1], (a1, a2)
        except (KeyError, TypeError, ValueError):
            return None

    def align_done(self):
        if self.process("CM", self.deputy) == "STOP":
            return False, "光瞳对准没开"
        a = self.alignment()
        time.sleep(1.5)
        b = self.alignment()
        if a is None or b is None:
            return False, "粗测量相机不回话，或没有同时看到两颗灯"
        if a[2] == b[2]:
            return False, "灯的位置不更新"
        ok = max(abs(b[0]), abs(b[1])) < ALIGN_USABLE_MM
        return ok, "上下 %+.1f mm，左右 %+.1f mm" % b[:2]

    def metrology_camera(self):
        """The coarse metrology camera on Navis connected and taking one frame per file: only then is the LED flash
        measured right (9 Dec)."""
        state = self.ask_json("CM", "status").get("camstate", "")
        if not state:
            raise StepFailed("粗测量相机服务器不回话")
        if "Not Connected" in state:
            self.say("连接粗测量相机")
            reply = self.ask("CM", "connect", SLOW_MS)
            state = self.ask_json("CM", "status").get("camstate", "")
            if "Not Connected" in state or not state:
                raise StepFailed("粗测量相机连不上：%s" % reply)
        if "Saving 1 frames" not in state:
            # the LED flash is only measured right with one frame per file
            if "Running" in state:
                self.ask("CM", "stop", SLOW_MS)
            reply = self.ask("CM", "start 1,0", SLOW_MS) or ""
            if "Starting" not in reply:
                raise StepFailed("粗测量相机没有开拍：%s" % reply)

    def read_leds(self, leds):
        """One look at the deputy's LEDs, added to leds (a Leds). Returns the distance in mm they give, or None."""
        d = self.ask_json("CM", "getLEDs")
        try:
            pair = tuple(float(d[k]) for k in ("LED1_x", "LED1_y", "LED2_x", "LED2_y"))
        except (KeyError, TypeError, ValueError):
            return None
        r = self.ask_json("CM", "getDistance")
        try:
            mm = float(r["d_mm"]) if r.get("valid") else None
        except (KeyError, TypeError, ValueError):
            mm = None
        leds.add(time.time(), pair, min(pair) > 0 and mm is not None and LEDS_MM[0] <= mm <= LEDS_MM[1])
        return mm

    def robot_state(self, name):
        """How a robot is while the deputy is being put in place:
        tracking  closed loop on the star (ROBOT_TRACK, SLEW_CLOSE or CENTROIDING)
        turning   ROBOT_TRACK, levelling or slewing: on its way to the closed loop
        lifted    stopped tracking by itself because its accelerometer readings made no sense: lifted or tipped
        fault     stopped by itself for another reason (RC.status "fault" says which)
        stopped   not tracking, no fault: somebody stopped it
        silent    its robot controller does not answer, or has lost its motor board for the moment"""
        s = self.robots[name].rc_status()
        if not s:
            return "silent", {}
        if s.get("link", "ok") != "ok":
            return "silent", s
        st = s.get("st_status") or 0
        if s.get("gss_state") == "ROBOT_TRACK" and st >= 1:
            return ("tracking" if st >= 3 else "turning"), s
        fault = s.get("fault") or ""
        if "accelerometer" in fault:
            return "lifted", s
        return ("fault" if fault else "stopped"), s

    def limits(self, max_age_s=5.0):
        """2026-12-21: the deputy's baseline limits as the state machine has them: {"min_mm", "max_mm", "trip", ...}, or
        None (a state machine from before 21 December, or no answer: then nothing is checked here). The first answer
        notes the last stop the state machine reported (trip), so that only a later one counts (limit_tripped)."""
        now = time.time()
        if self._limits is not None and now - self._limits[0] < max_age_s:
            return self._limits[1]
        r = ask(self.setup["FSM"]["ip"], self.setup["FSM"]["port"], "baseline_limits", 4000)
        try:
            d = json.loads(r)[self.deputy]
            d = d if isinstance(d, dict) and "min_mm" in d and "max_mm" in d else None
        except (TypeError, ValueError, KeyError):
            d = None
        if d is not None and self.trip_known is None:
            self.trip_known = (d.get("trip") or {}).get("t", 0)
        self._limits = (now, d)
        return d

    def outside(self, mm):
        """How the distance mm (or None) stands to the baseline limits: None (inside, or not known), else the text."""
        lim = self.limits()
        if lim is None or lim.get("from") == "default" or mm is None or lim["min_mm"] <= mm <= lim["max_mm"]:
            return None             # not set (Shan has not given the boards yet): only the state machine's 0.5-2.5 m
        return "%s 离 Navis %.2f m，超出基线限位 %.2f–%.2f m（它的板子），%s" % (
            self.deputy, mm / 1000.0, lim["min_mm"] / 1000.0, lim["max_mm"] / 1000.0,
            "太近了" if mm < lim["min_mm"] else "太远了")

    def limit_tripped(self):
        """2026-12-21: the state machine has stopped the deputy's pupil alignment since this run began, because the deputy
        was outside its baseline limits: Interrupted (the run tries again, and waits at the LED step until it is back)."""
        lim = self.limits(2.5)
        trip = (lim or {}).get("trip")
        if not trip or trip.get("what") != "pupil alignment" or trip.get("t") == self.trip_known:
            return
        self.trip_known = trip.get("t")
        raise Interrupted("%s 离 Navis %.2f m，超出了基线限位 %.2f–%.2f m（它的板子）：状态机停了它的光瞳对准（它还在跟踪）。"
                          "把它挪回板子上（限位以内），程序就接着做" % (self.deputy, trip["d_mm"] / 1000.0, trip["min_mm"] / 1000.0,
                                                    trip["max_mm"] / 1000.0))

    def still_tracking(self, off):
        """2026-12-18: during the pupil alignment (2026-12-21: and the search, the fine lock and the fibre) both robots
        must go on tracking. Each alignment step sends the deputy
        RC.receive_AlignmentError, and its robot controller translates a deputy that does not track: the alignment
        would push a robot that somebody has just stopped, or that is being lifted. So the run ends, and the deputy's
        alignment is stopped (see stop_alignment_of_stopped_deputy). off: since when each robot has not been tracking
        (kept by the caller). A moment between two states (3 s) is let pass, as in place(). Lifted: Interrupted, the run
        tries again by itself (2026-12-21); stopped by somebody, or another fault: the run ends. The deputy's alignment
        stopped by its baseline limits: Interrupted too (2026-12-21)."""
        self.limit_tripped()
        now = time.time()
        for name in self.robots:
            st, s = self.robot_state(name)
            if st == "tracking":
                self.watch_legs(name, s)
            if st in ("tracking", "turning", "silent"):
                off.pop(name, None)
                continue
            if now - off.setdefault(name, now) < 3.0:
                continue
            if name == self.deputy:
                self.stop_alignment_of_stopped_deputy()
            if st == "stopped":
                raise StepFailed("%s 不跟踪了，也没有报错：是有人让它停的（Stop 按钮、stop_STprocess 或 RC.stop）。"
                                 "停它的人想让它停，所以这里不自己重新开始。要接着做，重新运行同一条命令" % name)
            if st == "lifted":
                raise Interrupted("%s 被抬起或倾斜了，自己停了跟踪（%s）" % (name, s.get("fault")))
            raise StepFailed("%s 自己停了：%s" % (name, s.get("fault")))

    def watch_legs(self, name, s):
        """2026-12-21 (review of the change by Fable 5.2): while it tracks, a leg LEVEL_WATCH_MM beyond the limits of
        the step "level": the tilt it has now becomes its levelling target (the legs stop there), and the limits move
        on by 0.5 mm, so this happens again only if the leg goes on. Nothing is stopped: the alignment moves the legs
        too, on purpose. With an old robot_driver only a line is said."""
        lim, h = self.watch.get(name), self.legs(s)
        if not lim or not h:
            return
        out = [k for k, (x, (lo, hi)) in enumerate(zip(h, lim)) if x > hi or x < lo]
        if not out:
            return
        text = "，".join("%.1f mm" % x for x in h)
        for k in out:
            if h[k] > lim[k][1]:
                lim[k][1] = h[k] + 0.5
            else:
                lim[k][0] = h[k] - 0.5
        try:
            self.freeze(name, s, "跟踪时腿走出了调平时的范围 %.0f mm 以上（%s）" % (LEVEL_WATCH_MM, text))
        except OldDriver:
            self.say("注意：%s 跟踪时腿走出了调平时的范围 %.0f mm 以上（%s）。它的控制程序是旧版，这里不改它的调平目标；"
                     "看一下它的腿" % (name, LEVEL_WATCH_MM, text))

    def stop_alignment_of_stopped_deputy(self):
        """2026-12-18: stop the pupil alignment of a deputy that does not track. Each alignment step would translate it
        (robot controller, RC.receive_AlignmentError), and whoever or whatever stopped it did not want it to move. A
        state machine from 18 December on does this by itself; this is for one that is older. Nothing when the deputy's
        robot controller or the state machine does not answer: then it is not known. One try each, not fsm()'s three,
        so that a run that ends because the state machine is silent does not wait another 18 s here."""
        s = self.robots[self.deputy].rc_status() or {}
        if not s.get("gss_state") or s["gss_state"] == "ROBOT_TRACK":
            return
        where = (self.setup["FSM"]["ip"], self.setup["FSM"]["port"])
        r = ask(where[0], where[1], "fsm_status CM", 4000)
        m = re.search(r"'%s': <\w+\.(\w+)" % self.deputy, r or "")
        if r is None or (m and m.group(1) == "STOP"):
            return
        why = s["gss_state"] + ("，%s" % s["fault"] if s.get("fault") else "")
        if ask(where[0], where[1], "stop_CMalign %s" % self.deputy, 6000) is None:
            self.say("！%s 不在跟踪（%s），它的光瞳对准还开着，但状态机不回话，停不了：在主界面 %s 的 Coarse Met 页按 "
                     "Stop Align，不然对准会推它" % (self.deputy, why, self.deputy))
            return
        self.say("%s 不在跟踪（%s），把它的光瞳对准也停了：不然对准的每一步都会平移这台停着的机器人" % (self.deputy, why))

    def recover(self, error, step, n, since):
        """2026-12-21 (Shan): a step from the pupil alignment on was interrupted (Interrupted). True: do the steps again
        (each looks first at how things are now); False: the run ends, as before. n: tries so far; since: when the first
        interruption came. The search and the fine lock are stopped: they start again from the beginning once both
        robots track and the deputy is aligned again. Nothing is started here: a robot that somebody has stopped ends
        the run, and a lifted one is only waited for (the steps start it again)."""
        if n >= self.args.recover:
            self.say("已经自动恢复了 %d 次（上限 %d），这次不再自己重来" % (n, self.args.recover))
            return False
        if since is not None and time.time() - since > 60.0 * RECOVER_TOTAL_MIN:
            self.say("从第一次被打断起已经过了 %.0f 分钟（上限 %.0f 分钟），这次不再自己重来" % ((time.time() - since) / 60.0, RECOVER_TOTAL_MIN))
            return False
        lifted = []
        for name in self.robots:
            st, s = self.robot_state(name)
            end = time.time() + 3.0         # a moment between two states, as in still_tracking
            while st in ("stopped", "fault") and time.time() < end:
                time.sleep(0.5)
                st, s = self.robot_state(name)
            if st == "stopped":
                self.say("%s 不跟踪了，也没有报错：是有人让它停的。停它的人想让它停，所以不自己重来" % name)
                return False
            if st == "fault":
                self.say("%s 自己停了：%s。这不是被抬起，不自己重来" % (name, s.get("fault")))
                return False
            if st == "lifted":
                lifted.append((name, s.get("fault")))
        self.say("[%s] 被打断了：%s。自动恢复，第 %d 次（最多 %d 次）" % (CHINESE[step], error, n + 1, self.args.recover))
        self.note(wait="recover", robot=None, place=None, recover={"n": n + 1, "max": self.args.recover, "step": step, "why": str(error)})
        self.stop_alignment_of_stopped_deputy()
        if self.process("CM", self.deputy) != "STOP":
            # also while the deputy tracks: Navis may have been lifted (its camera measures the LEDs), or the deputy
            # bumped. The alignment step starts it again once both track and the LEDs stand still (place)
            self.say("停下 %s 的光瞳对准，等两台都重新跟上、灯稳定以后再开" % self.deputy)
            self.fsm("stop_CMalign %s" % self.deputy)
        if STEPS.index(step) >= STEPS.index("search"):
            self.say("先停下搜索和细锁，等两台重新跟上、对准以后再从头开始：搜索 %s" % self.ask("FS", "stop"))
            if self.lock_state()[1].get("flag"):
                self.say("细锁：%s" % self.ask("FI", "enable_tiptiltservo 0", SLOW_MS))
        for name, fault in lifted:
            self.wait_set_down(name, fault)
        time.sleep(RECOVER_PAUSE_S)
        self.say("重新从头检查每一步：还好的跳过，被打断弄坏的重新做")
        return True

    def place(self):
        """Waits until the coarse metrology camera on Navis sees both LEDs of the deputy and the deputy stands still:
        people put it there by hand, near its place in the 3-D view (the dashed square). The one step that is not
        automatic (Shan, 2026-12-18). Meanwhile both robots go on tracking, and moving the deputy does not end the run:
        a robot lifted or tipped stops tracking by itself and is levelled and turned to the star again once the LEDs
        have stood still for SET_DOWN_S (Navis first: its turn moves the camera). A robot stopped by somebody (no
        fault) ends the run: whoever stopped it wanted it to stop. Returns when both track and the LEDs have stood
        still for LEDS_STEADY_S."""
        t0 = time.time()
        limit = 60.0 * self.args.place_wait
        leds, off, told, t_said, t_note, mm = Leds(t0), {}, set(), t0, 0.0, None
        told_far, lim = None, self.limits()
        self.say("等人把 %s 摆到 Navis 的粗测量相机能看到它两颗灯的地方（三维视图里虚线框那里），灯朝着 Navis，放稳。"
                 "两台一直在跟踪；摆好了程序自己接着做。最多等 %.0f 分钟" % (self.deputy, self.args.place_wait))
        while True:
            now = time.time()
            got = self.read_leds(leds)
            mm = got if got is not None else mm
            states = {}
            for name in self.robots:
                st, s = self.robot_state(name)
                states[name] = st
                if st in ("tracking", "turning", "silent"):
                    off.pop(name, None)
                    continue
                since = off.setdefault(name, now)
                if now - since < 3.0:
                    continue            # a moment between two states
                if st == "stopped":
                    raise StepFailed("%s 不跟踪了，也没有报错：是有人让它停的（Stop 按钮、stop_STprocess 或 RC.stop）。"
                                     "停它的人想让它停，所以这里不自己重新开始。要接着做，重新运行同一条命令" % name)
                if st == "fault":
                    raise StepFailed("%s 自己停了：%s" % (name, s.get("fault")))
                if name not in told:
                    told.add(name)
                    self.say("%s 被抬起或倾斜了，自己停了跟踪（%s）。放好以后，两颗灯稳定 %.0f 秒，就重新调平、转向星" % (
                        name, s.get("fault"), SET_DOWN_S))
            lifted = [n for n in self.robots if states[n] == "lifted" and n in off and now - off[n] >= 3.0]
            if lifted and leds.steady(now, SET_DOWN_S):
                name = "Navis" if "Navis" in lifted else lifted[0]
                self.note(wait="retrack", robot=name)
                self.say("%s 放好了（两颗灯 %.0f 秒没动）：重新开始跟踪，它会先调平、再转向星。手离开它" % (name, SET_DOWN_S))
                try:
                    self.level_one(name)    # 2026-12-21: level first, then turn
                except Lifted:
                    self.note(wait="place", robot=None)
                    leds = Leds()
                    continue                # lifted again while it levels: wait for it as before
                self.look(name)
                self.track_one(name, start=True)
                told.discard(name)
                off.pop(name, None)
                leds = Leds()           # Navis's turn moves the camera: look again
                self.note(wait="place", robot=None)
                continue
            far = self.outside(mm) if leds.steady(now, LEDS_STEADY_S) else None   # 2026-12-21: off its board
            if far and far != told_far and not lifted:
                told_far = far
                self.say("！" + far + "。等人把它挪回限位以内（三维视图里两条红弧之间），程序不推它")
            if not far and not lifted and all(v == "tracking" for v in states.values()) and leds.steady(now, LEDS_STEADY_S):
                self.say("Navis 的粗测量相机看到 %s 的两颗灯了，放稳了（距离 %s）。摆放这一步好了" % (
                    self.deputy, "%.2f m" % (mm / 1000.0) if mm else "?"))
                self.note(wait=None, place=None)
                return
            if now - t_note > 1.0:
                t_note = now
                self.note(wait="place", robot=None, place={
                    "since": t0, "limit_min": self.args.place_wait, "leds_seen": leds.seen(now),
                    "still": leds.steady(now, LEDS_STEADY_S), "d_mm": mm if leds.seen(now) else None,
                    "lifted": [n for n in self.robots if states[n] == "lifted"],
                    "not_tracking": [n for n in self.robots if states[n] != "tracking"],
                    "limits_mm": [lim["min_mm"], lim["max_mm"]] if lim and lim.get("from") != "default" else None,
                    "outside": bool(far)})
            if now - t_said > 20.0:
                t_said = now
                if leds.seen(now) and far:
                    where = far + "：等人把它挪回限位以内"
                elif leds.seen(now):
                    where = "看到两颗灯了（距离 %s），%s" % ("%.2f m" % (mm / 1000.0) if mm else "?",
                                                    "等它站稳" if not leds.steady(now, LEDS_STEADY_S) else "等跟踪")
                else:
                    where = "粗测量相机还没有同时看到两颗灯"
                self.say("还在等 %s 摆好（已经 %.0f 分钟）：%s；%s" % (self.deputy, (now - t0) / 60.0, where, "，".join(
                    "%s %s" % (n, {"tracking": "跟踪", "turning": "在转向星", "lifted": "等放好后重新跟踪",
                                   "silent": "不回话", "stopped": "停了", "fault": "停了"}[states[n]]) for n in self.robots)))
            if now - t0 > limit and far:
                raise StepFailed("等了 %.0f 分钟，%s。两台还在跟踪。把它挪回限位以内（或在三维视图里改限位），再运行同一条命令" % (
                    self.args.place_wait, far))
            if now - t0 > limit:
                raise StepFailed("等了 %.0f 分钟，Navis 的粗测量相机还是没有稳定地看到 %s 的两颗灯。两台还在跟踪。把它摆到虚线框那里、"
                                 "灯朝着 Navis，再运行同一条命令（--place-wait 可以等得更久）" % (self.args.place_wait, self.deputy))
            time.sleep(0.3)

    def align_do(self):
        self.limits(0.0)        # 2026-12-21: a stop by the baseline limits from before this run does not count
        self.metrology_camera()
        self.ask("CM", "enableLEDs 1")
        if self.process("CM", self.deputy) != "STOP":
            a = self.alignment()
            time.sleep(1.5)
            b = self.alignment()
            if a is None or b is None or a[2] == b[2]:
                # 2026-12-18: on, but nothing new from the LEDs: the deputy is not where the camera sees it. The
                # alignment holds it still meanwhile; stopped here (the deputy goes on tracking) so that it does not
                # start pushing while people are still putting it in place
                self.say("光瞳对准开着，但看不到 %s 的灯：先停下对准（它继续跟踪），等它摆好" % self.deputy)
                self.fsm("stop_CMalign %s" % self.deputy)
        if self.process("CM", self.deputy) == "STOP":
            self.place()
            self.say("开始光瞳对准（%s 会左右、上下慢慢挪，每秒最多 3 mm；之后一直开着）" % self.deputy)
            self.fsm_start("start_CMalign %s" % self.deputy)
        self.note(wait="align")  # for the 3D view: in place, now the pupil alignment
        t0, good, history, last_said, seen, off = time.time(), 0, [], 0.0, None, {}
        while True:
            time.sleep(1.0)
            self.still_tracking(off)    # 2026-12-18
            a = self.alignment()
            if a is None:
                continue
            if a[2] != seen:
                seen = a[2]
                good = good + 1 if max(abs(a[0]), abs(a[1])) < ALIGN_OK_MM else 0
                history = [h for h in history if time.time() - h[0] < 25] + [(time.time(), a[0], a[1])]
            if good >= 3:
                self.say("光瞳对准了：上下 %+.1f mm，左右 %+.1f mm" % a[:2])
                return
            if time.time() - last_said > 8:
                last_said = time.time()
                self.say("光瞳：上下 %+.1f mm，左右 %+.1f mm" % a[:2])
            still = len(history) > 10 and history[-1][0] - history[0][0] > 20 and max(h[1] for h in history) - min(h[1] for h in history) < 0.5
            if still and abs(a[1]) < ALIGN_OK_MM:
                if abs(a[0]) < ALIGN_USABLE_MM:
                    self.say("注意：上下偏差停在 %+.1f mm 不动了，%s 的腿可能降到底了。还能用，继续" % (a[0], self.deputy))
                    return
                raise StepFailed("上下偏差停在 %+.1f mm 不动了：%s 的腿多半到头了。把 Navis 升高一些再来" % (a[0], self.deputy))
            if time.time() - t0 > ALIGN_TIMEOUT_S:
                raise Interrupted("光瞳对准 %.0f 分钟没收敛（上下 %+.1f mm，左右 %+.1f mm）" % ((ALIGN_TIMEOUT_S / 60,) + a[:2]))

    # -------------------------------------------------------------- 6 camera
    def camera_done(self):
        t = self.ask_json("FI", "tiptilt_status")
        if not t:
            return False, "光纤相机服务器不回话，或版本太旧"
        if t.get("flag"):
            return True, "细锁已经开着，相机设置不动"
        state = self.ask_json("FI", "status").get("camstate", "")
        p = self.ask_json("FI", "getparams")
        want = (self.args.exposure * 1000.0, self.args.gain) + FI_WINDOW
        have = (p.get("exptime", 0), p.get("gain", 0), p.get("offsetX"), p.get("offsetY"), p.get("width"), p.get("height"))
        if "Running" in state and abs(have[0] - want[0]) < 0.05 * want[0] and abs(have[1] - want[1]) < 0.5 and have[2:] == want[2:]:
            return True, "在拍，%g ms，增益 %g" % (self.args.exposure, self.args.gain)
        return False, "要设成 %g ms、增益 %g（现在 %g ms、增益 %g，%s）" % (self.args.exposure, self.args.gain, have[0] / 1000.0, have[1], state or "没连接")

    def camera_do(self):
        state = self.ask_json("FI", "status").get("camstate", "")
        if "Not Connected" in state:
            self.say("连接光纤相机")
            reply = self.ask("FI", "connect", SLOW_MS)
            state = self.ask_json("FI", "status").get("camstate", "")
            if "Not Connected" in state or not state:
                raise StepFailed("光纤相机连不上：%s" % reply)
        if "Running" in state:
            self.ask("FI", "stop", SLOW_MS)
        p = self.ask_json("FI", "getparams")
        p.update(exptime=self.args.exposure * 1000.0, gain=self.args.gain, offsetX=FI_WINDOW[0], offsetY=FI_WINDOW[1], width=FI_WINDOW[2], height=FI_WINDOW[3])
        reply = self.ask("FI", "reconfigure_all " + json.dumps(p), SLOW_MS)
        reply2 = self.ask("FI", "start 0,0", SLOW_MS)
        if reply != "Camera Reconfigured" or "Starting" not in (reply2 or ""):
            raise StepFailed("光纤相机没有设好：%s / %s" % (reply, reply2))
        time.sleep(1.5)

    # -------------------------------------------------------------- 7 search
    def search_done(self):
        s = self.ask_json("FS", "status")
        if not s:
            return False, "搜索程序不回话（Navis 上的 fi_search.py）"
        if s.get("state") == "HOLDING":
            return True, "星在光纤相机上，粗锁保持着"
        return False, "还没找到星（%s）" % s.get("state")

    def search_do(self):
        rings = [int(v) for v in str(self.args.rings).split(",")]
        s = self.ask_json("FS", "status")
        attempts = rings if not s.get("running") else [None] + rings
        off = {}
        for n in attempts:
            if n is not None:
                self.still_tracking(off)
                r = self.ask_json("FS", "start %d" % n, 10000)
                if not r.get("ok"):
                    raise Interrupted("搜索没有开始：%s" % r.get("message", "不回话"))
                self.say("螺旋搜索，%d 圈（%d 个点）：%s 一小步一小步地转" % (n, (2 * n + 1) ** 2, self.deputy))
            said, t_said, t_heard = "", 0.0, time.time()
            while True:
                time.sleep(1.0)
                self.still_tracking(off)    # 2026-12-21: lifted meanwhile, or stopped by somebody
                s = self.ask_json("FS", "status")
                state = s.get("state", "")
                if s:
                    t_heard = time.time()
                elif time.time() - t_heard > SEARCH_SILENT_S:
                    raise StepFailed("搜索程序 %.0f 秒不回话（Navis 上的 fi_search.py）" % SEARCH_SILENT_S)
                if state != said or time.time() - t_said > 15:
                    said, t_said = state, time.time()
                    if s:
                        self.say("搜索：%s，第 %s / %s 点  %s" % (state, s.get("point"), s.get("points"), s.get("note", "")))
                if state == "HOLDING":
                    self.say("找到了，并挪到了目标像素。星敏感器上的参考像素现在是 %s" % (s.get("result") or {}).get("ref_pix"))
                    return
                # 2026-12-18: a state is only the end while the search thread no longer runs. Just after FS.start the
                # new search still says IDLE (the piezos are being centred first), and FOUND lasts only until the
                # hold begins: both used to end the step as if the search had stopped
                if not s or s.get("running"):
                    continue
                if state == "NOT_FOUND":
                    break
                # 2026-12-21: stopped by somebody (FS.stop) ends the run; failed (the star lost, a robot not tracking,
                # waited too long for the plate solver): the run tries again
                raise (StepFailed if state == "STOPPED" else Interrupted)("搜索结束了：%s %s" % (state, s.get("note", "")))
        raise Interrupted("%d 圈都没找到（云？）。一直这样的话，在收光镜头前放一张白纸，看 %s 的光有没有照进来" % (rings[-1], self.deputy))

    # -------------------------------------------------------------- 8 lock
    def lock_state(self):
        t = self.ask_json("FI", "tiptilt_status")
        return t.get(self.deputy, {}), t

    def lock_done(self):
        d, t = self.lock_state()
        if not t:
            return False, "光纤相机服务器不回话，或版本太旧"
        if not d.get("on"):
            return False, "细锁没开"
        v = d.get("volts", [0, 0])
        return bool(d.get("locked")), "星在画面里 %.0f%% 的时间，离目标 %.1f 像素，压电 %.0f、%.0f V%s" % (
            100 * d.get("found", 0), d.get("rms_px", 0), v[0], v[1], ("，" + t["chief_aux_error"]) if t.get("chief_aux_error") else "")

    def fi_spot(self, n=3, timeout_s=8.0):
        """Median (x, y) of the star on the FI camera (full-sensor pixels) over the next n images in which it is
        found, or None. With servers/fi_search/star_detect.py, as the search sees it."""
        if getattr(self, "detect", None) is None:
            sys.path.insert(0, os.path.join(HERE, "..", "..", "servers", "fi_search"))
            import star_detect      # needs opencv and numpy (the control PC has them for the 3-D view)
            self.detect = star_detect.detect
        p = self.ask_json("FI", "getparams") or {}
        try:
            offset, exposure = (int(p["offsetX"]), int(p["offsetY"])), float(p.get("exptime", 1e5)) / 1e6
        except (KeyError, TypeError, ValueError):
            return None
        import cv2
        import numpy as np
        got, last, end = [], None, time.time() + timeout_s
        while len(got) < n and time.time() < end:
            r = ask(self.ip, self.ports["FI"], "FI.getlatestimage 1,0", 4000)     # as it comes: JSON in a JSON string
            try:
                d = json.loads(r)
                while isinstance(d, str):
                    d = json.loads(d)
                raw = bytes(bytearray(d["Image"]["data"]))
            except (TypeError, ValueError, KeyError):
                time.sleep(0.2)
                continue
            if raw == last:
                time.sleep(max(0.05, exposure / 2))
                continue
            last = raw
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
            if img is None:
                continue
            f = self.detect(img, offset)
            if f.get("found"):
                got.append((f["x"], f["y"]))
        if len(got) < n:
            return None
        return tuple(sorted(v[k] for v in got)[len(got) // 2] for k in (0, 1))

    def piezo_test(self):
        """2026-12-21 (Shan, after the night outside, where the fine lock failed because the tip/tilt piezo driver in
        Navis's black box had no power: about 50 V moved the spot by less than 2 px, and nothing noticed): before the
        fine lock is switched on, push Sinistra's X and Y piezo by PIEZO_TEST_V each, one after the other, and see
        whether the spot on the FI camera moves (about 24 px expected, [piezo] px_per_V in fi_search.toml). The search,
        which holds the star meanwhile, is paused for it, so that it does not turn the robot after a spot that the
        piezos were meant to move. Not moving: StepFailed (somebody has to switch the piezo driver on)."""
        r = self.ask_json("CA", "getTipTilt") or {}
        try:
            v0 = (float(r["Sinistra_X_V"]), float(r["Sinistra_Y_V"]))
        except (KeyError, TypeError, ValueError):
            raise StepFailed("ChiefAux（Navis 上的压电服务器）不回话，测不了压电，也开不了细锁")
        paused = self.ask_json("FS", "pause 1").get("ok")     # not ok: nothing runs, nothing turns the robot
        if paused and not self.wait(lambda: self.ask_json("FS", "status").get("state") == "PAUSED", 6.0):
            # the search would turn the robot after a spot that the piezos move: rather no test
            self.ask_json("FS", "resume")
            self.say("注意：搜索 6 秒没暂停，这次不做压电小测试（细锁照开）")
            return
        moved = []
        try:
            for k, (axis, flag) in enumerate((("X", 2), ("Y", 3))):
                # before, pushed, back: the spot also wanders by itself (seeing, the robot), so pushed is compared
                # with the middle of before and back
                at = self.fi_spot(5)
                if at is None:
                    raise Interrupted("光纤相机上看不到星（%s 压电测试前），测不了压电" % axis)
                v = v0[k] + (PIEZO_TEST_V if v0[k] + PIEZO_TEST_V < 99.0 else -PIEZO_TEST_V)
                self.ask("CA", "moveTipTiltPiezo %d,%.1f" % (flag, v))
                time.sleep(0.5)
                there = self.fi_spot(5)
                self.ask("CA", "moveTipTiltPiezo %d,%.1f" % (flag, v0[k]))
                time.sleep(0.5)
                back = self.fi_spot(5)
                if there is None or back is None:
                    raise Interrupted("压电 %s 推了 %.0f V 以后，光纤相机上看不到星了" % (axis, v - v0[k]))
                mid = ((at[0] + back[0]) / 2.0, (at[1] + back[1]) / 2.0)
                moved.append((axis, math.hypot(there[0] - mid[0], there[1] - mid[1]), v - v0[k]))
        finally:
            self.ask("CA", "moveTipTiltPiezo 2,%.1f" % v0[0])
            self.ask("CA", "moveTipTiltPiezo 3,%.1f" % v0[1])
            if paused:
                self.ask_json("FS", "resume")
        text = "，".join("%s 推 %+.0f V 光斑动了 %.1f 像素" % (a, dv, px) for a, px, dv in moved)
        if any(px < PIEZO_TEST_MIN_PX for _, px, _ in moved):
            raise StepFailed("压电没通电或没反应：%s（正常约 %.0f 像素，至少要 %.0f）。先查 Navis 黑盒子里压电驱动的电源，再运行同一条命令" % (
                text, PIEZO_TEST_V * 0.6, PIEZO_TEST_MIN_PX))
        self.say("压电小测试通过：%s" % text)

    def lock_do(self):
        flag = 1 if self.deputy == "Dextra" else 2
        d, t = self.lock_state()
        if not d.get("on") and self.deputy == "Sinistra" and getattr(self.args, "piezo_test", True):
            self.piezo_test()
        if not d.get("on"):
            reply = self.ask("FI", "enable_tiptiltservo %d" % flag, SLOW_MS) or "不回话"
            self.say("开细锁：%s" % reply)
            if "servo on" not in reply and "already" not in reply:
                raise Interrupted("细锁没有开起来：%s" % reply)
        since, off = [None], {}

        def steady():
            self.still_tracking(off)    # 2026-12-21
            if not self.lock_done()[0]:
                since[0] = None
                return False
            since[0] = since[0] or time.time()
            return time.time() - since[0] > 4
        if not self.wait(steady, 90):
            d, _ = self.lock_state()
            raise Interrupted("细锁 90 秒没有稳定锁住：%s（%s）" % (self.lock_done()[1], d.get("why", "")))

    # -------------------------------------------------------------- 9 fibre
    def fibre_done(self):
        f = self.ask_json("FS", "status").get("fibre") or {}
        if f.get("state") == "IN_FIBRE" and not f.get("running"):
            t, now = f["result"]["target"], self.ask_json("FI", "get_target_position %d" % (1 if self.deputy == "Dextra" else 2))
            if now and math.hypot(now.get("x", 0) - t[0], now.get("y", 0) - t[1]) < 0.5:
                return True, "星在光纤里，目标像素 (%.1f, %.1f)" % tuple(t)
        return False, "还没用科学相机找过光纤的位置"

    def fibre_do(self):
        state = self.ask("SC", "status") or ""
        if not state:
            raise StepFailed("科学相机服务器不回话")
        if "Not Connected" in state:
            self.say("连接科学相机")
            reply = self.ask("SC", "connect", SLOW_MS)
            if "Waiting" not in (self.ask("SC", "status") or ""):
                raise StepFailed("科学相机连不上：%s" % reply)
        off = {}
        for radius in (6, 10):
            f = self.ask_json("FS", "status").get("fibre") or {}
            if not f.get("running"):
                r = self.ask_json("FS", "fibre %d,0,%g" % (radius, self.args.science_exposure), 10000)
                if not r.get("ok"):
                    raise Interrupted("找光纤没有开始：%s" % r.get("message", "不回话"))
            self.say("把目标像素在 ±%d 像素里一点一点挪，看科学相机上有没有光" % radius)
            said, t_said = "", 0.0
            while True:
                time.sleep(1.0)
                self.still_tracking(off)    # 2026-12-21
                f = self.ask_json("FS", "status").get("fibre") or {}
                if f and (f.get("state") != said or time.time() - t_said > 20):
                    said, t_said = f.get("state"), time.time()
                    self.say("找光纤：%s  %s" % (said, f.get("note", "")))
                if f and not f.get("running"):
                    break
            if f.get("state") == "IN_FIBRE":
                r = f["result"]
                self.say("星光进光纤了。光纤的准确位置是光纤相机上的 (%.1f, %.1f)，比原来的目标偏 %.1f 像素；亮、灭对比是噪声的 %.0f 倍" % (
                    r["target"][0], r["target"][1], r["moved_px"], r["onoff_snr"]))
                if r.get("spectrum"):
                    p = r["spectrum"]
                    self.say("光谱在科学相机（全幅坐标）：第一条的左上角 x=%d, y=%d，6 条里认出 %d 条" % (p["x"], p["y"], p["lines"]))
                self.say("这个目标像素只在内存里。要长期用，就把它写进 NavisFiberInjection.toml 的 %s target_x、target_y" % self.deputy)
                return
            if f.get("state") != "NO_LIGHT":
                raise (StepFailed if f.get("state") == "STOPPED" else Interrupted)("找光纤结束了：%s %s" % (f.get("state"), f.get("note", "")))
        raise Interrupted("目标周围 ±10 像素里，科学相机上都看不到光。可能的原因：星太暗（加长 --science-exposure）；光纤没接到合束器；"
                         "光谱不在读出的窗口里（fi_search.toml 的 [fibre] window）")

    # -------------------------------------------------------------- the star tracker pixel, measured again
    def calibration_text(self, c):
        """Lines about the calibration in FS.status / FS.calibration."""
        new, now = c.get("proposed"), c.get("default")
        if not new:
            return ["星敏感器的标定像素：没有新的。%s" % (
                "现在用的默认值是 (%.1f, %.1f)（高度 %.0f° 时），来自%s" % (tuple(now["pixel"]) + (now["altitude_deg"], self.calibration_from(now["from"]))) if now else "")]
        out = ["星敏感器的新标定像素：(%.1f, %.1f)，高度 %.0f° 时，%s 测的，%d 秒里最多偏离 %.1f 像素，%s" % (
            tuple(new["pixel"]) + (new["altitude_deg"], new["when"], new["seconds"], new["spread_px"],
                                   "科学相机确认过光进了光纤" if new["in_fibre"] else "星在光纤相机的目标像素上，还没有用科学相机确认"))]
        out.append("现在的默认值是 (%.1f, %.1f)，来自%s，差 %.1f 像素，也就是 %.1f 角分" % (
            tuple(new["default"]) + (self.calibration_from(new["default_from"]), new["shift_px"], new["shift_arcmin"])))
        if new["simulated"]:
            out.append("这是在模拟天空里测的，不算数，存不了")
        else:
            out.append("已经记下来，但还没存成默认值。先问 Shan：要存就运行 star_to_fibre.py calibration --save，不要就 --discard")
        return out

    @staticmethod
    def calibration_from(text):
        m = re.search(r"saved on (.+)", text)
        return " %s 存的标定" % m.group(1) if m else " fi_search.toml 里的标定（2026-12-21 Achernar 实测）"

    def calibration_report(self, wait_s):
        """At the end of "run": wait until the pixel has been measured in this hold, then tell."""
        s = self.ask_json("FS", "status")
        if s.get("state") != "HOLDING" or "calibration" not in s:
            return
        run, fibre = s.get("file", "").replace(".csv", ""), (s.get("fibre") or {}).get("state") == "IN_FIBRE"

        def there():
            c = self.ask_json("FS", "calibration")
            new = c.get("proposed")
            return c if new and new["run"] == run and (new["in_fibre"] or not fibre) else None
        c = there()
        if not c and wait_s:
            self.say("再等一会儿，等星稳定，记下它在星敏感器上的像素")
            c = self.wait(there, wait_s, 2.0)
        c = c or self.ask_json("FS", "calibration")
        for text in self.calibration_text(c):
            self.say(text)

    # -------------------------------------------------------------- everything
    def line(self):
        out = []
        for name in self.robots:
            s = self.robots[name].rc_status() or {}
            e = self.error_arcsec(s) if s else None
            good = s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status") == 3
            out.append("%s %s%s" % (name, "跟踪" if good else "没在跟踪（%s）" % s.get("st_state"), " %.0f\"" % e if e is not None else ""))
            if s.get("fault"):
                out.append("！" + s["fault"])
        a = self.alignment()
        out.append("光瞳 %+.1f/%+.1f mm" % a[:2] if a else "光瞳 ?")
        f = self.ask_json("FS", "status")
        h = f.get("hold") or {}
        out.append("粗锁 %s%s" % (f.get("state", "?"), " %s px" % h["error_px"] if h.get("error_px") else ""))
        out.append("细锁 " + self.lock_done()[1])
        return " | ".join(out)


def cmd_status(night):
    print("%-8s %-6s %s" % ("步骤", "", ""))
    for step in STEPS:
        try:
            ok, text = getattr(night, step + "_done")()
        except StepFailed as error:
            ok, text = False, str(error)
        print("[%s] %-7s %s：%s" % ("好" if ok else "没", step, CHINESE[step], text), flush=True)
    return 0


def cmd_run(night, args):
    first, last = STEPS.index(args.first), STEPS.index(args.to)
    if last < first:
        print("--to 在 --from 前面")
        return 2
    if not args.go:
        print("这是预览，什么都没动。加 --go 才会做（机器人会动，要有人在旁边，能马上断电机电源）。\n")
    tries, since = 0, None
    while True:
        step = STEPS[first]
        try:
            for step in STEPS[first:last + 1]:
                night.note(step=step, wait=None, robot=None, place=None)
                ok, text = getattr(night, step + "_done")()
                if ok:
                    night.say("[%s] 已经好了：%s" % (CHINESE[step], text))
                    continue
                night.say("[%s] %s" % (CHINESE[step], text))
                if not args.go:
                    continue
                getattr(night, step + "_do")()
                if step == "stars":
                    continue
                ok, text = getattr(night, step + "_done")()
                if not ok:
                    # 2026-12-21: the alignment, search, lock or fibre not right just after it was done: interrupted
                    # too (e.g. the lock lost again at once)
                    raise (Interrupted if step in ("align", "search", "lock", "fibre") else StepFailed)(text)
                night.say("[%s] 好了：%s" % (CHINESE[step], text))
            break
        except StepFailed as error:
            if args.go and isinstance(error, Interrupted):
                # 2026-12-21: interrupted from the pupil alignment on: try again by itself, at most --recover times
                try:
                    again = night.recover(error, step, tries, since)
                except StepFailed as other:         # e.g. a lifted robot not set down within --place-wait
                    error, again = other, False
                except KeyboardInterrupt:
                    again = None
                if again:
                    tries, since = tries + 1, since or time.time()
                    continue
                if again is None:
                    night.say("被打断。机器人不会因此停下；要停下，运行 star_to_fibre.py stop")
                    night.note(failed="被中断了（Ctrl+C）", wait=None)
                    return 130
            night.say("[%s] 停在这一步：%s" % (CHINESE[step], error))
            night.note(failed=str(error), wait=None)
            if args.go:
                night.stop_alignment_of_stopped_deputy() # 2026-12-18: e.g. Stop pressed during the search
            on = [n for n, r in night.robots.items() if (r.rc_status() or {}).get("gss_state") == "ROBOT_TRACK"]
            if args.go and on:
                night.say("%s 还在跟踪。处理好以后重新运行同一条命令；要全部停下，运行 star_to_fibre.py stop" % "、".join(on))
            return 1
        except KeyboardInterrupt:
            night.say("被打断。机器人不会因此停下；要停下，运行 star_to_fibre.py stop")
            night.note(failed="被中断了（Ctrl+C）", wait=None)
            return 130
    if tries:
        night.say("这次运行中途被打断了 %d 次，都自己恢复了" % tries)
    night.note(step=STEPS[last], wait=None, done=True)
    if args.go and last >= STEPS.index("search"):
        night.calibration_report(90)
    return 0


def cmd_calibration(night, args):
    command = "calibration" + ("_save" if args.save else "_discard" if args.discard else "_undo" if args.undo else "")
    r = night.ask_json("FS", command)
    if not r or "default" not in r.get("calibration", r) and "proposed" not in r.get("calibration", r):
        print("搜索程序不回话，或版本太旧（Navis 上的 fi_search.py）")
        return 1
    if command != "calibration":
        done = {"_save": "存好了，以后的搜索从这个像素开始", "_discard": "新的不要了，默认值没变", "_undo": "退回到上一个默认值"}[command[11:]]
        night.say(done if r.get("ok") else "没有成功：%s" % r.get("message"))
    for text in night.calibration_text(r.get("calibration", r)):
        night.say(text)
    return 0 if r.get("ok", True) else 1


def cmd_watch(night, args):
    end = time.time() + args.seconds if args.seconds else None
    try:
        while end is None or time.time() < end:
            try:
                night.say(night.line())
            except StepFailed as error:
                night.say(str(error))
            time.sleep(args.every)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_stop(night, only=None):
    """The last step first, so that nothing pushes a robot that has just been stopped.

    only (stop --robot NAME, 2026-12-20, for the 3-D view's Stop of one robot): the deputy, or Navis. The search and
    the fine lock are stopped either way (the run cannot go on with one robot standing, and the search only works
    while both track). Only the deputy: also its pupil alignment and any move to a set distance (each of their steps
    would move it again), its tracking, and the LED flash; Navis goes on tracking. Only Navis: its tracking; the deputy
    goes on tracking, and its pupil alignment and LEDs are left as they are."""
    names = [n for n in night.robots if only in (None, n)]
    deputy = only in (None, night.deputy)
    if only is None:
        night.say("停下：搜索和粗锁、细锁、光瞳对准、两台的跟踪")
    elif deputy:
        night.say("只停 %s：搜索和粗锁、细锁、它的光瞳对准和走距离、它的跟踪、LED 闪灯；Navis 不动，接着跟踪" % only)
    else:
        night.say("只停 Navis：搜索和粗锁、细锁、Navis 的跟踪；%s 不动，接着跟踪，它的光瞳对准和 LED 照旧" % night.deputy)
    night.say("搜索：%s" % night.ask("FS", "stop"))
    if night.lock_state()[1].get("flag"):
        night.say("细锁：%s" % night.ask("FI", "enable_tiptiltservo 0", SLOW_MS))
    bad = []
    commands = ["stop_CMalign %s" % night.deputy, "stop_range %s" % night.deputy] if deputy else []
    for command in commands + ["stop_STprocess %s" % n for n in names]:
        try:
            night.fsm(command)
        except StepFailed as error:
            bad.append(str(error))
    for name in names:
        r = night.robots[name]
        # the state machine has sent RC.stop; look whether the robot stands, and stop it directly if not
        def standing():
            a = r.rc_status() or {}
            time.sleep(1.0)
            b = r.rc_status() or {}
            if not a or not b:
                return False
            moved = max(abs(p - q) for p, q in zip(a["delta_motors"], b["delta_motors"]))
            return b.get("gss_state") != "ROBOT_TRACK" and moved < 20
        if not night.wait(standing, 4):
            r.rc("RC.stop")
            r.rc("RC.set_st 0")
            if not night.wait(standing, 8):
                bad.append("%s 没有确认停下，去断电机电源" % name)
                continue
        night.say("%s 停住了" % name)
    if deputy:
        night.ask("CM", "enableLEDs 0")
    for text in bad:
        night.say("！" + text)
    return 1 if bad else 0


def main(argv=None):
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="From a chosen star to its light in the fibre")
    parser.add_argument("--deputy", default="Sinistra", choices=["Sinistra", "Dextra"])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="read-only: which steps are done")
    p = sub.add_parser("run", help="do the steps (preview without --go)")
    p.add_argument("--target", help="star name (SIMBAD), or RA,DEC in degrees")
    p.add_argument("--name", help="with --target RA,DEC: the star's name, kept in the target server (default: 'RA ... Dec ...')")
    p.add_argument("--go", action="store_true", help="really do it: the robots move")
    p.add_argument("--from", dest="first", default=STEPS[0], choices=STEPS)
    p.add_argument("--to", default=STEPS[-1], choices=STEPS)
    p.add_argument("--max-turn", type=float, default=45.0, help="refuse to turn a robot further than this (degrees)")
    p.add_argument("--rings", default="4,8,13", help="spiral search: rings, tried one after the other")
    p.add_argument("--exposure", type=float, default=20.0, help="FI camera, ms")
    p.add_argument("--gain", type=float, default=24.0, help="FI camera")
    p.add_argument("--science-exposure", type=float, default=0.0, help="science camera while looking for the fibre, ms (0: fi_search.toml)")
    p.add_argument("--place-wait", type=float, default=PLACE_WAIT_MIN,
                   help="minutes to wait for the deputy to be put where Navis's coarse metrology camera sees its LEDs")
    p.add_argument("--progress", help="write the step and what the run waits for into this JSON file (for the 3-D view)")
    p.add_argument("--recover", type=int, default=RECOVER_MAX,
                   help="interrupted from the pupil alignment on (lifted, star lost, search or lock failing): try again "
                        "by itself at most so many times (0: end the run as before)")
    p.add_argument("--no-piezo-test", dest="piezo_test", action="store_false",
                   help="do not push the tip/tilt piezos once before the fine lock to see that they move the spot")
    p = sub.add_parser("watch", help="read-only: one line every few seconds")
    p.add_argument("--every", type=float, default=5.0)
    p.add_argument("--seconds", type=float, default=0.0, help="stop after this long (0: until interrupted)")
    p = sub.add_parser("stop", help="end everything, robots standing")
    p.add_argument("--robot", choices=["Navis", "Sinistra", "Dextra"],
                   help="stop only this robot: Navis, or the deputy (--deputy); the search and the fine lock stop too")
    p = sub.add_parser("calibration", help="the star tracker pixel measured on the sky (without option: only show it)")
    p = p.add_mutually_exclusive_group()
    p.add_argument("--save", action="store_true", help="make the new pixel the default for the next searches")
    p.add_argument("--discard", action="store_true", help="throw the new pixel away")
    p.add_argument("--undo", action="store_true", help="back to the default before the last one saved")
    args = parser.parse_args(argv)
    for name, value in (("target", None), ("name", None), ("exposure", 20.0), ("gain", 24.0), ("rings", "4,8,13"),
                        ("place_wait", PLACE_WAIT_MIN), ("progress", None), ("max_turn", 45.0), ("robot", None),
                        ("recover", RECOVER_MAX), ("piezo_test", True)):
        if not hasattr(args, name):
            setattr(args, name, value)
    if args.robot and args.robot not in ("Navis", args.deputy):
        # before anything is sent: a robot of this run, or nothing
        print("--robot %s：这次的副镜是 %s，只能单独停 Navis 或 %s。什么都没发。" % (args.robot, args.deputy, args.deputy), flush=True)
        return 2
    night = Night(load_setup(), args)
    if args.command == "status":
        return cmd_status(night)
    if args.command == "run":
        return cmd_run(night, args)
    if args.command == "watch":
        return cmd_watch(night, args)
    if args.command == "calibration":
        return cmd_calibration(night, args)
    return cmd_stop(night, args.robot)


if __name__ == "__main__":
    sys.exit(main())
