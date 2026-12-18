#!/usr/bin/env python3
"""
From a chosen star to its light in the fibre, by itself, and back again after anything that gets in the way
(aggressive-optimisation branch, 2026-12-18). Runs on the control PC; the 3-D view starts it with "Track this star".

    python autopilot.py run --target RA,DEC --name NAME --go     do it. THE ROBOTS MOVE. Runs until stopped.
    python autopilot.py run --target RA,DEC --go --exit-at fibre end with exit code 0 once the star is in the fibre
    python autopilot.py run --target RA,DEC                      preview: what would be done, nothing is sent
    python autopilot.py stop                                     end everything, robots standing (all at once)

What is different from star_to_fibre.py (which still works, unchanged):

  - It is not a list of steps that ends at the first problem. It looks at everything 4 times a second and works on
    whatever is missing, from the bottom up: robots ready -> target -> both robots tracking -> the deputy's LEDs
    seen -> pupil aligned -> star found on the FI camera and held -> fine lock -> fibre. When something that was
    done breaks (a server restarted, tracking lost, the LEDs covered, the star lost), it is done again. It does
    not give up by itself; it waits, says why, and tries again. Except (2026-12-18, after a comparison with
    star_to_fibre.py in its simulator): what trying again would make worse waits for a person and is not tried
    again until that person has done something ("STOPPED, needs a person": the telescope turns away from the star
    because its elevation direction is wrong - again once RC.set_el_dir has changed it; the controller wants to
    turn more than --max-turn; the pupil alignment pushes the deputy away; a robot that keeps stopping itself on
    its accelerometers). And a robot that somebody stopped (the GUI's Stop, RC.stop, stop_STprocess: it stops
    tracking with no fault) ends the run, the other robot going on as it is: whoever stopped it wanted it to stop.
    Track in the 3-D view starts again.
  - The one step done by people: bringing the deputy to where Navis's coarse metrology camera sees both its LEDs.
    When the LEDs are not seen, it switches the LED flash on, says so ("move Sinistra ...") and waits for them,
    however long that takes. The LEDs count as seen as star_to_fibre.py counts them: both found at a possible
    distance (CM.getDistance, 0.4-4 m) and standing still (within 3 px) for 3 s. The coarse metrology server
    reports noise as a pair of "LEDs" that jumps from one frame to the next; the pupil alignment is not run on it,
    and is stopped when the LEDs are lost.
  - Moving a robot by hand does not interrupt it. The GUI's X, Y and Z buttons move a tracking robot and it goes
    on tracking (RC.track, gui/classes/RobotControlWidget.py). When somebody else drives a robot that does not
    track, or picks one up, it lets go of that robot at once ("hands off": no command to it, the pupil
    alignment and the search that would push it are stopped), waits until the robot has been still for
    --quiet seconds, and then carries on from where things are then (tracking again, aligning again, ...).
    A robot that stopped itself because it was lifted or tipped (its controller: "the accelerometer readings
    make no sense") is cleared (RC.start, RC.stop) once it stands still and within 15 deg of level, and turned to
    the star again.
  - The independent parts run at the same time: both robots slew together, the cameras are set up while the robots
    turn. Every server is asked through one I/O thread (zbus.py): a server that does not answer delays nobody else.
  - The state, the step it works on, what it waits for and what a person has to do are written to --status (JSON,
    twice a second) for the 3-D view, and to the log.

It sends the same commands as star_to_fibre.py and the GUI (state machine processes start_STprocess / start_CMalign,
the search server's FS.start / FS.fibre, the FI server's tip/tilt servo, camera set-up), nothing new. Stopping this
program does not stop the robots; "stop" does. "stop" is not an emergency stop: that is the switch of the motor power.
"""
import argparse
import asyncio
import collections
import json
import math
import os
import re
import signal
import statistics
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pyxis_night import altaz_now, load_setup, wrap180  # noqa: E402
from zbus import Bus  # noqa: E402

MIN_ALT_DEG = 45.0          # as the GUI's Set Target button and star_to_fibre.py
TRACK_OK_ARCSEC = 90.0      # on the sky, median over 8 s: tracking reached
TRACK_LOST_ARCSEC = 400.0   # median over 8 s above this for 15 s: tracking lost
TRACK_TIMEOUT_S = 420.0
ALIGN_OK_MM, ALIGN_USABLE_MM, ALIGN_TIMEOUT_S = 5.0, 10.0, 300.0   # fi_search pauses beyond 10 mm
FI_WINDOW = (420, 252, 500, 600)
SLOW_S = 70.0               # connect, stop, reconfigure: the camera servers answer only when it is done
TICK_S = 0.25
# the deputy's LEDs, judged as star_to_fibre.py judges them (2026-12-18). Seen: for LEDS_STEADY_S every new reading
# a pair at a possible distance (noise gives "LEDs" from 0.16 to 10 m, 9 Dec), none of the four coordinates moving
# more than LEDS_STILL_PX. Kept while every new reading is such a pair no further than LEDS_JUMP_PX from the one before
# (the pupil alignment moves them a few px a second; noise jumps anywhere)
LEDS_MM = (400.0, 4000.0)
LEDS_STEADY_S, LEDS_STILL_PX, LEDS_JUMP_PX = 3.0, 3.0, 40.0
LEVEL_MAX_DEG = 15.0        # the robot controller stops on readings beyond this (robotThread.cpp ReadingsPlausible)
FAULT_CLEARS_MAX, FAULT_CLEARS_S = 5, 600.0     # accelerometer stops cleared by this program: at most 5 in 10 minutes
ALIGN_AWAY_MM = 15.0        # the pupil alignment has made the error this much larger than its best: it pushes away
OPERATOR_STOP_S = 3.0       # not tracking this long, no fault, the state machine's process stopped: somebody's Stop

# what the stages are called on the page and in the log, in their order
STAGES = [("robots", "Robots ready", "机器人就绪"), ("target", "Target", "设目标"), ("track", "Tracking", "跟踪"),
          ("leds", "LEDs seen", "看到灯"), ("align", "Pupil aligned", "光瞳对准"), ("search", "Star on FI camera", "光纤相机找到星"),
          ("lock", "Fine lock", "细锁"), ("fibre", "In the fibre", "进光纤")]


def run_files(setup):
    """Lock, pid and stop-request files of the autopilot of this Pyxis (one per state machine address), in the temp folder."""
    key = re.sub(r"[^0-9A-Za-z]", "-", "%s_%s" % (setup["FSM"]["ip"], setup["FSM"]["port"]))
    base = os.path.join(tempfile.gettempdir(), "pyxis_autopilot_" + key)
    return base + ".lock", base + ".pid", base + ".stop"


class RunLock(object):
    """
    Held while 'autopilot.py run --go' runs: a second one for the same Pyxis is refused (two would fight over the
    robots), and 'stop' can tell whether one runs. The operating system lets go of it when the process ends, however
    it ends.
    """

    def __init__(self, path):
        self.path, self.f = path, None

    def take(self):
        f = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self.f = f
        return True

    def free(self):
        if self.f is not None:
            self.f.close()
            self.f = None


def read_pid(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def end_running(setup, say):
    """
    'stop' first ends an 'autopilot.py run' that is still going (it would start everything again): it asks it to end
    (a stop-request file it looks for 4 times a second), and if it has not ended within 4 s, ends its process.
    Returns True if none runs any more.
    """
    lock_path, pid_path, stop_path = run_files(setup)
    probe = RunLock(lock_path)
    if probe.take():
        probe.free()
        return True
    with open(stop_path, "w") as f:
        f.write("%.3f" % time.time())
    try:
        end = time.time() + 4.0
        while time.time() < end:
            if probe.take():
                probe.free()
                say("the running autopilot ended when asked", "在运行的自动驾驶按要求结束了")
                return True
            time.sleep(0.1)
        pid = read_pid(pid_path)
        say("the running autopilot (pid %s) did not end within 4 s: ending its process" % pid,
            "在运行的自动驾驶（pid %s）4 秒内没结束：直接结束它的进程" % pid)
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)   # on Windows: TerminateProcess
            except OSError:
                pass
        end = time.time() + 3.0
        while time.time() < end:
            if probe.take():
                probe.free()
                return True
            time.sleep(0.1)
        return False
    finally:
        try:
            os.remove(stop_path)
        except OSError:
            pass


class ActionFailed(Exception):
    """This attempt did not work; tried again after a pause (retry_s, or longer each time)."""

    def __init__(self, en, zh=None, retry_s=None):
        super().__init__(en)
        self.en, self.zh = en, zh or en
        self.retry_s = retry_s


class NeedsPerson(ActionFailed):
    """Cannot go on without somebody doing something; asked on the page, checked again after retry_s."""

    def __init__(self, en, zh, retry_s=20.0):
        super().__init__(en, zh, retry_s)


class Latched(NeedsPerson):
    """
    Trying again by itself would make it worse, or cannot work before a person has changed something: asked on the
    page and NOT tried again until until() is true (checked 4 times a second), or the run is started again (Track).
    """

    def __init__(self, en, zh, until=None):
        super().__init__(en, zh, float("inf"))
        self.until = until or (lambda: False)


def js(text):
    """A reply as a dictionary, {} if it is none."""
    if text is None:
        return {}
    try:
        v = json.loads(text)
    except ValueError:
        return {"_text": text}
    if isinstance(v, str):          # some servers send JSON inside JSON
        try:
            v2 = json.loads(v)
            return v2 if isinstance(v2, dict) else {"_text": v}
        except ValueError:
            return {"_text": v}
    return v if isinstance(v, dict) else {"_value": v}


def plain(text):
    return None if text is None else text.strip().strip('"')


class Obs(object):
    """The last good reply of one poll."""
    __slots__ = ("value", "t", "fails", "t_ask")

    def __init__(self):
        self.value, self.t, self.fails, self.t_ask = None, 0.0, 0, 0.0

    def age(self, now):
        return now - self.t if self.t else 1e9


class Hands(object):
    """Is somebody else moving this robot? (see Autopilot.watch_hands)"""

    def __init__(self):
        self.off = False            # hands off: this program leaves the robot alone
        self.since = 0.0
        self.why_en = self.why_zh = ""
        self.last_motion = 0.0
        self.motors = None
        self.tilt = None
        self.was_tracking = False
        self.ours_until = 0.0       # a change of state until then was caused by this program
        self.fault = ""             # the robot controller's fault text at the last look
        self.handled = 0            # how often somebody has taken it in hand (hands off) during this run
        self.stop_seen = None       # stopped tracking, no fault, not by this program: since when (somebody's Stop?)


class Node(object):
    __slots__ = ("key", "stage", "ok", "raw", "ok_since", "bad_since", "text_en", "text_zh", "task", "retry_at", "fails",
                 "first_ok", "blocked", "grace", "latch")

    def __init__(self, key, stage, grace):
        self.key, self.stage, self.grace = key, stage, grace
        self.ok = self.raw = False
        self.ok_since = self.bad_since = None
        self.text_en = self.text_zh = ""
        self.task = None
        self.retry_at = 0.0
        self.fails = 0
        self.first_ok = None
        self.blocked = None         # (en, zh) of a NeedsPerson
        self.latch = None           # until() of a Latched failure: not started again before it is true


class Autopilot(object):
    def __init__(self, setup, args):
        self.setup, self.args = setup, args
        self.deputy = args.deputy
        self.robots = [self.deputy, "Navis"]
        self.go = bool(getattr(args, "go", False))
        self.bus = Bus(name="autopilot-io")
        self.t0 = time.time()
        self.target = None
        self.log_file = None
        if self.go or args.command == "stop":
            folder = os.path.join(HERE, "logs")
            os.makedirs(folder, exist_ok=True)
            self.log_file = os.path.join(folder, time.strftime("autopilot_%Y%m%d.log"))
        navis = setup["Navis"]
        self.ep = {"fsm": "%s:%d" % (setup["FSM"]["ip"], setup["FSM"]["port"]),
                   "ts": "%s:%d" % (navis["ip"], navis["TargetControl"]["port"]),
                   "cm": "%s:%d" % (navis["ip"], navis["%sCoarseMet" % self.deputy]["port"]),
                   "fi": "%s:%d" % (navis["ip"], navis["FiberInjection"]["port"]),
                   "sc": "%s:%d" % (navis["ip"], navis["ScienceCamera"]["port"]),
                   "fs": "%s:%d" % (navis["ip"], int(navis["FiberInjection"].get("search_port")
                                                     or navis["FiberInjection"]["settings"].get("search_port", 4140)))}
        self.cam_prefix = {}
        for r in self.robots:
            e = setup[r]
            self.ep["rc:" + r] = "%s:%d" % (e["ip"], e["RobotControl"]["port"])
            self.ep["ps:" + r] = "%s:%d" % (e["ip"], e["PlateSolver"]["port"])
            self.ep["st:" + r] = "%s:%d" % (e["ip"], e["StarTracker"]["port"])
            self.cam_prefix[r] = e["StarTracker"].get("prefix") or ("FST" if r == "Navis" else "CST")
        c = navis["%sCoarseMet" % self.deputy]["settings"]
        self.cm_align_cmd = "CM.getAlignmentError %s, %s, %s, %s" % (
            c["beta"], c["gamma"], json.dumps({"x": c["x0"][0], "y": c["x0"][1]}), json.dumps({"x": c["alpha_c"][0], "y": c["alpha_c"][1]}))
        self.flag = 1 if self.deputy == "Dextra" else 2
        self.obs = collections.defaultdict(Obs)
        self.hands = {r: Hands() for r in self.robots}
        self.loop_seen = {r: (None, 0.0) for r in self.robots}        # RC loop counter, when it last changed
        self.err_hist = {r: collections.deque(maxlen=200) for r in self.robots}   # (t, arcsec) fresh offsets
        self.leds_hist = collections.deque(maxlen=200)                  # (t, pair) of good new LED readings, in a row
        self.leds_last, self.leds_bad_t = None, time.time()             # the last new reading; when the last bad one came
        self.fault_clears = {r: collections.deque(maxlen=20) for r in self.robots}   # when accelerometer stops were cleared
        self.ended = None           # (code, en, zh) once the run has ended by itself (somebody's Stop)
        self.leds_found = 0         # how often the LEDs have been found (seen standing still) during this run
        self.align_off_t = 0.0      # when the pupil alignment was last stopped because the LEDs were not seen
        self.align_hist = collections.deque(maxlen=200)                 # (t, v, h) of new alignment readings
        self.solved = {}            # robot -> (t, d_az, d_alt) of the last pre-slew solve
        self.events = collections.deque(maxlen=80)
        self.prompts = {}           # node key -> (en, zh)
        self.action_text = {}       # node key -> (en, zh, since): what is being done now
        self.in_fibre_since = None
        self.time_to = {}           # stage -> seconds from start to the first time it was reached
        self.quit = False
        self.last_error = ""
        self.nodes = collections.OrderedDict()
        for key, stage, grace in (
                ("robots:%s" % self.deputy, "robots", 3.0), ("robots:Navis", "robots", 3.0), ("target", "target", 5.0),
                ("cams:%s" % self.deputy, "track", 10.0), ("cams:Navis", "track", 10.0),
                ("track:%s" % self.deputy, "track", 6.0), ("track:Navis", "track", 6.0),
                ("cm_cam", "leds", 10.0), ("leds", "leds", 10.0), ("align", "align", 15.0),
                ("fi_cam", "search", 10.0), ("sc_cam", "fibre", 30.0),
                ("search", "search", 15.0), ("lock", "lock", 8.0), ("fibre", "fibre", 30.0)):
            self.nodes[key] = Node(key, stage, grace)
        d = self.deputy
        self.needs = {"robots:%s" % d: [], "robots:Navis": [], "target": [],
                      "cams:%s" % d: ["robots:%s" % d], "cams:Navis": ["robots:Navis"],
                      "track:%s" % d: ["robots:%s" % d, "target", "cams:%s" % d],
                      "track:Navis": ["robots:Navis", "target", "cams:Navis"],
                      "cm_cam": [], "leds": ["cm_cam", "robots:%s" % d],
                      "align": ["leds", "track:%s" % d], "fi_cam": [], "sc_cam": [],
                      "search": ["track:%s" % d, "track:Navis", "align", "fi_cam"],
                      "lock": ["search"], "fibre": ["lock", "sc_cam"]}
        # which robot a node may command (hands off: not started, and stopped if running)
        self.moves = {"robots:%s" % d: d, "robots:Navis": "Navis", "track:%s" % d: d, "track:Navis": "Navis",
                      "align": d, "search": d, "lock": d, "fibre": d}

    # ================================================================== talking
    def event(self, en, zh=None):
        t = time.time()
        self.events.append({"t": t, "en": en, "zh": zh or en})
        line = time.strftime("%H:%M:%S  ", time.localtime(t)) + (zh or en)
        print(line, flush=True)
        if self.log_file:
            try:
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    async def ask(self, key, command, timeout_s=3.0):
        return await self.bus.aask(self.ep[key], command, timeout_s)

    async def ask_js(self, key, command, timeout_s=3.0):
        return js(await self.ask(key, command, timeout_s))

    async def fsm(self, command, timeout_s=6.0, tries=3):
        for _ in range(tries):
            r = await self.ask("fsm", command, timeout_s)
            if r is not None:
                return r
        raise ActionFailed("the state machine does not answer (%s): is fsm.py running on Navis?" % command.split()[0],
                           "状态机不回话（%s）：Navis 上的 fsm.py 在跑吗？" % command.split()[0])

    async def fsm_start(self, command):
        r = plain(await self.fsm(command))
        if r not in ("null", "None", ""):
            raise ActionFailed("the state machine refused %s: %s" % (command, r), "状态机拒绝了 %s：%s" % (command, r))

    def doing(self, node, en, zh):
        old = self.action_text.get(node)
        if not old or old[1] != zh:
            self.action_text[node] = (en, zh, time.time())
            self.event(en, zh)

    # ================================================================== looking (4 times a second, all at once)
    def polls(self, now):
        """(key, endpoint key, command, period s, timeout s) of what is asked now."""
        d = self.deputy
        out = []
        for r in self.robots:
            out.append(("rc:" + r, "rc:" + r, "RC.status", 0.25, 1.0))
            out.append(("ps:" + r, "ps:" + r, "PS.status", 1.0, 1.5))
            out.append(("st:" + r, "st:" + r, "%s.status" % self.cam_prefix[r], 2.0, 2.0))
        out += [("fsm:ST", "fsm", "fsm_status ST", 1.0, 2.0), ("fsm:CM", "fsm", "fsm_status CM", 1.0, 2.0),
                ("fsm:motor", "fsm", "motor_status", 3.0, 2.0), ("fsm:power", "fsm", "power_status", 3.0, 2.0),
                ("ts", "ts", "TS.getCoordinates", 2.0, 1.5), ("cm:status", "cm", "CM.status", 2.0, 2.0),
                ("fi:tt", "fi", "FI.tiptilt_status", 0.5, 1.5), ("fi:status", "fi", "FI.status", 2.0, 2.0),
                ("fi:params", "fi", "FI.getparams", 4.0, 2.0), ("fs", "fs", "FS.status", 0.5, 1.5),
                ("sc:status", "sc", "SC.status", 4.0, 2.0),
                ("fi:target", "fi", "FI.get_target_position %d" % self.flag, 2.0, 1.5)]
        if "Running" in str(self.obs["cm:status"].value):
            out.append(("cm:leds", "cm", "CM.getLEDs", 0.5, 1.5))
            out.append(("cm:dist", "cm", "CM.getDistance", 0.5, 1.5))
            out.append(("cm:align", "cm", self.cm_align_cmd, 0.5, 1.5))
        return [p for p in out if now - self.obs[p[0]].t_ask >= p[3] - 0.01]

    async def look_once(self):
        now = time.time()
        due = self.polls(now)
        for key, _, _, _, _ in due:
            self.obs[key].t_ask = now
        replies = await asyncio.gather(*[self.ask(ep, cmd, timeout) for _, ep, cmd, _, timeout in due])
        now = time.time()
        for (key, _, cmd, _, _), text in zip(due, replies):
            o = self.obs[key]
            if text is None:
                o.fails += 1
                continue
            v = text if key.startswith("fsm:S") or key.startswith("fsm:C") or key == "sc:status" else js(text)
            if isinstance(v, dict) and ("error" in v and len(v) <= 2):
                o.fails += 1
                continue
            o.value, o.t, o.fails = v, now, 0
        self.digest(now)

    def digest(self, now):
        """Keep the histories the checks need."""
        for r in self.robots:
            s = self.rc(r, now)
            if not s:
                continue
            c = s.get("loop_counter")
            if c is not None and c != self.loop_seen[r][0]:
                self.loop_seen[r] = (c, now)
            age = s.get("offset_age_s", -1)
            if 0 <= age < 2 and s.get("gss_state") == "ROBOT_TRACK":
                e = self.error_arcsec(s)
                h = self.err_hist[r]
                if e is not None and (not h or abs(h[-1][1] - e) > 1e-6 or now - h[-1][0] > 1.0):
                    h.append((now, e))
        leds = self.obs["cm:leds"]
        if leds.t == now and isinstance(leds.value, dict):
            vals = [leds.value.get(k) for k in ("LED1_x", "LED1_y", "LED2_x", "LED2_y")]
            pair = tuple(round(float(v), 4) for v in vals) if all(isinstance(v, (int, float)) for v in vals) else None
            if pair is not None and pair != self.leds_last:     # the server repeats its last reading: new ones only
                self.leds_last = pair
                dist = self.fresh("cm:dist", 2.0, now) or {}
                try:
                    mm = float(dist["d_mm"]) if dist.get("valid") else None
                except (KeyError, TypeError, ValueError):
                    mm = None
                if min(pair) > 0 and mm is not None and LEDS_MM[0] <= mm <= LEDS_MM[1]:
                    self.leds_hist.append((now, pair))
                else:                   # not found (-1), or noise at an impossible distance: start again
                    self.leds_hist.clear()
                    self.leds_bad_t = now
        a = self.obs["cm:align"]
        if a.t == now and isinstance(a.value, dict):
            try:
                v, h = float(a.value["dlt_p"]["x"]), float(a.value["dlt_p"]["y"])
                sig = json.dumps([a.value.get("alpha_1"), a.value.get("alpha_2")], sort_keys=True)
                if not (v == -1 and h == -1) and (not self.align_hist or self.align_hist[-1][3] != sig):
                    self.align_hist.append((now, v, h, sig))
            except (KeyError, TypeError, ValueError):
                pass

    # ------------------------------------------------------------------ small readers
    def rc(self, r, now=None, fresh_s=3.0):
        o = self.obs["rc:" + r]
        return o.value if o.value and o.age(now or time.time()) < fresh_s else None

    def fresh(self, key, seconds, now=None):
        o = self.obs[key]
        return o.value if o.value is not None and o.age(now or time.time()) < seconds else None

    def process(self, kind, robot):
        text = self.fresh("fsm:" + kind, 6.0)
        if not text:
            return "?"
        m = re.search(r"'%s': <\w+\.(\w+)" % robot, text)
        return m.group(1) if m else "?"

    def error_arcsec(self, s):
        o = s.get("st_offsets") or [0, 0]
        if not 0 <= s.get("offset_age_s", -1) < 10:
            return None
        alt = altaz_now(self.target[0], self.target[1])[0] if self.target else 60.0
        return math.hypot(o[0] * math.cos(math.radians(alt)), o[1])

    def median_error(self, r, now, window=8.0, n=6):
        v = sorted(e for t, e in self.err_hist[r] if now - t < window)
        return v[len(v) // 2] if len(v) >= n else None

    def tracking(self, r, now):
        s = self.rc(r, now) or {}
        return s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status") == 3

    def alignment(self, now, fresh_s=5.0):
        if self.align_hist and now - self.align_hist[-1][0] < fresh_s:
            return self.align_hist[-1][1], self.align_hist[-1][2]
        return None

    # ================================================================== the checks (raw: no grace)
    def check(self, key, now):
        """(ok, en, zh)"""
        d = self.deputy
        if key.startswith("robots:"):
            r = key[7:]
            s = self.rc(r, now)
            if not s:
                return False, "%s: the robot controller does not answer" % r, "%s 的机器人控制不回话" % r
            if now - self.loop_seen[r][1] > 3.0:
                return False, "%s: its control loop is not running" % r, "%s 的控制循环没在转" % r
            if s.get("link", "ok") != "ok" or s.get("fault"):
                return False, "%s: %s" % (r, s.get("fault") or s.get("link")), "%s：%s" % (r, s.get("fault") or s.get("link"))
            if s.get("gss_state") == "ROBOT_IDLE":
                return False, "%s is idle (not talking to its motor board)" % r, "%s 在空闲状态，没和电机板说话" % r
            if s.get("roll") is None or s.get("pitch") is None or max(abs(s["roll"]), abs(s["pitch"])) > 18000:
                return False, "%s: tilt readings are wrong" % r, "%s 的倾角读数不对" % r
            if not s.get("el_dir_set"):
                return False, "%s: elevation direction not set" % r, "%s 的俯仰方向没设" % r
            m = (self.fresh("fsm:motor", 15.0, now) or {}).get(r, {}) if isinstance(self.fresh("fsm:motor", 15.0, now), dict) else {}
            p = (self.fresh("fsm:power", 15.0, now) or {}).get(r, {}) if isinstance(self.fresh("fsm:power", 15.0, now), dict) else {}
            if m.get("level") not in (None, "OK", "UNKNOWN"):
                return False, "%s: motor power %s" % (r, m.get("level")), "%s 的电机电源：%s" % (r, m.get("level"))
            if p.get("level") == "CRITICAL":
                return False, "%s: battery critical" % r, "%s 的电池太低" % r
            return True, "%s ready" % r, "%s 就绪" % r
        if key == "target":
            c = self.fresh("ts", 10.0, now) or {}
            try:
                have = float(c["RA"]), float(c["DEC"])
            except (KeyError, TypeError, ValueError):
                return False, "the target server does not answer", "Target 服务器不回话"
            want = self.target
            if abs(wrap180(have[0] - want[0])) > 0.01 or abs(have[1] - want[1]) > 0.01:
                return False, "target not set yet", "目标还没设"
            alt, az = altaz_now(want[0], want[1])
            return True, "%s: altitude %.1f°, azimuth %.1f°" % (want[2], alt, az), "%s：高度 %.1f°，方位 %.1f°" % (want[2], alt, az)
        if key.startswith("cams:"):
            r = key[5:]
            if self.tracking(r, now):
                return True, "%s tracks" % r, "%s 在跟踪" % r
            st = self.fresh("st:" + r, 10.0, now) or {}
            state = st.get("camstate", "")
            if "Saving 1 frames" in state:
                return True, "%s's star tracker saves every image" % r, "%s 的星敏感器每帧存盘" % r
            return False, "%s's star tracker: %s" % (r, state or "no answer"), "%s 的星敏感器：%s" % (r, state or "不回话")
        if key.startswith("track:"):
            r = key[6:]
            s = self.rc(r, now) or {}
            ps = self.fresh("ps:" + r, 5.0, now) or {}
            if not self.tracking(r, now):
                return False, "%s not tracking (%s / %s)" % (r, s.get("gss_state"), s.get("st_state")), \
                    "%s 没在跟踪（%s / %s）" % (r, s.get("gss_state"), s.get("st_state"))
            if ps.get("state") not in (1, None):
                return False, "%s: plate solver not running" % r, "%s 的 plate solver 没在跑" % r
            e = self.median_error(r, now)
            node = self.nodes[key]
            limit = TRACK_LOST_ARCSEC if node.ok else TRACK_OK_ARCSEC
            if e is None:
                if node.ok:         # no fresh measurements for a while: keep it while the loop coasts (gap riding)
                    return True, "%s tracks (no new star image)" % r, "%s 在跟踪（最近没有新星图）" % r
                return False, "%s: waiting for solved images" % r, "%s：等解出的星图" % r
            if e > limit:
                return False, "%s %.0f\" from the star" % (r, e), "%s 离星 %.0f\"" % (r, e)
            return True, "%s tracks, %.0f\" from the star" % (r, e), "%s 在跟踪，离星 %.0f\"" % (r, e)
        if key == "cm_cam":
            state = (self.fresh("cm:status", 10.0, now) or {}).get("camstate", "")
            if "Saving 1 frames" in state:
                return True, "coarse metrology camera in 1-frame mode", "粗测量相机一帧一存"
            return False, "coarse metrology camera: %s" % (state or "no answer"), "粗测量相机：%s" % (state or "不回话")
        if key == "leds":
            good = [(t, p) for t, p in self.leds_hist if now - t < 60.0]
            if not good or now - good[-1][0] > 3.0:
                return False, "the LEDs of %s are not seen" % d, "没看到 %s 的两颗灯" % d
            if self.nodes["leds"].ok:
                if len(good) >= 2 and max(abs(a - b) for a, b in zip(good[-1][1], good[-2][1])) > LEDS_JUMP_PX:
                    return False, "the LEDs of %s jumped: noise, not the LEDs" % d, "%s 的两颗灯跳了：是噪声，不是灯" % d
                return True, "both LEDs of %s seen" % d, "看到 %s 的两颗灯" % d
            recent = [p for t, p in good if now - t <= LEDS_STEADY_S]
            if now - self.leds_bad_t < LEDS_STEADY_S or now - good[0][0] < LEDS_STEADY_S or len(recent) < 4 or \
                    max(max(p[k] for p in recent) - min(p[k] for p in recent) for k in range(4)) >= LEDS_STILL_PX:
                return False, "the LEDs of %s: not yet seen standing still for %.0f s" % (d, LEDS_STEADY_S), \
                    "%s 的两颗灯：还没有稳定地看到 %.0f 秒" % (d, LEDS_STEADY_S)
            return True, "both LEDs of %s seen, standing still" % d, "看到 %s 的两颗灯，站稳了" % d
        if key == "align":
            p = self.process("CM", d)
            a = self.alignment(now)
            if p in ("STOP", "?"):
                return False, "pupil alignment not running", "光瞳对准没开"
            if a is None:
                return False, "no new alignment measurement", "没有新的对准测量"
            # reached at 5 mm, or below 10 mm when it has stopped getting better (8 s within 1 mm); then kept while
            # below 10 mm. The search pauses while the alignment still moves the deputy fast (its tracking is off by
            # more than 300" then): starting it at the first reading below 10 mm cost 10-20 s of pauses in the sim.
            far = max(abs(a[0]), abs(a[1]))
            last = [h for h in self.align_hist if now - h[0] < 8.0]
            settled = len(last) >= 4 and last[-1][0] - last[0][0] > 6.0 and \
                max(max(abs(h[1]), abs(h[2])) for h in last) - min(max(abs(h[1]), abs(h[2])) for h in last) < 1.0
            ok = far < ALIGN_USABLE_MM and (self.nodes["align"].ok or far < ALIGN_OK_MM or settled)
            return ok, "pupil up/down %+.1f mm, sideways %+.1f mm" % a, "光瞳 上下 %+.1f mm，左右 %+.1f mm" % a
        if key == "fi_cam":
            t = self.fresh("fi:tt", 5.0, now)
            if t is None:
                return False, "FI camera server does not answer", "光纤相机服务器不回话"
            if t.get("flag"):
                return True, "fine lock is on", "细锁开着"
            state = (self.fresh("fi:status", 10.0, now) or {}).get("camstate", "")
            p = self.fresh("fi:params", 15.0, now) or {}
            want = (self.args.exposure * 1000.0, self.args.gain) + FI_WINDOW
            have = (p.get("exptime", 0), p.get("gain", 0), p.get("offsetX"), p.get("offsetY"), p.get("width"), p.get("height"))
            if "Running" in state and abs(have[0] - want[0]) < 0.05 * want[0] and abs(have[1] - want[1]) < 0.5 and have[2:] == want[2:]:
                return True, "FI camera running, %g ms" % self.args.exposure, "光纤相机在拍，%g ms" % self.args.exposure
            return False, "FI camera not set for a star", "光纤相机还没设成看星"
        if key == "sc_cam":
            state = self.fresh("sc:status", 15.0, now) or ""
            if state and "Not Connected" not in state:
                return True, "science camera connected", "科学相机连着"
            return False, "science camera not connected", "科学相机没连"
        if key == "search":
            s = self.fresh("fs", 5.0, now) or {}
            if not s:
                return False, "search server does not answer", "搜索程序不回话"
            if s.get("state") == "HOLDING":
                return True, "star held on the FI target", "星在光纤相机目标像素上（粗锁）"
            return False, "search: %s" % s.get("state"), "搜索：%s" % s.get("state")
        if key == "lock":
            t = self.fresh("fi:tt", 5.0, now) or {}
            dd = t.get(d, {}) if isinstance(t.get(d), dict) else {}
            if not dd.get("on"):
                return False, "fine lock off", "细锁没开"
            if ((self.fresh("fs", 5.0, now) or {}).get("fibre") or {}).get("running"):
                # the scan moves the target, so the lock comes and goes; the scan waits for it itself (WAITING)
                return True, "fine lock on; the scan for the fibre watches it", "细锁开着；找光纤的程序自己盯着它"
            if not dd.get("locked"):
                return False, "fine lock on, not locked (%.0f%% seen)" % (100 * dd.get("found", 0)), \
                    "细锁开着，还没锁住（%.0f%% 时间看到星）" % (100 * dd.get("found", 0))
            return True, "fine lock: %.1f px rms" % dd.get("rms_px", 0), "细锁锁住，%.1f 像素" % dd.get("rms_px", 0)
        if key == "fibre":
            f = (self.fresh("fs", 5.0, now) or {}).get("fibre") or {}
            tp = self.fresh("fi:target", 10.0, now) or {}
            if f.get("state") == "IN_FIBRE" and not f.get("running"):
                t = f["result"]["target"]
                if tp and math.hypot(tp.get("x", 0) - t[0], tp.get("y", 0) - t[1]) < 0.5:
                    return True, "fibre found: target (%.1f, %.1f)" % tuple(t), "找到光纤：目标像素 (%.1f, %.1f)" % tuple(t)
            if f.get("running"):
                return False, "looking for the fibre: %s" % f.get("state"), "正在找光纤：%s" % f.get("state")
            return False, "fibre not found yet", "还没找光纤"
        return False, key, key

    def evaluate(self, now):
        for key, n in self.nodes.items():
            try:
                raw, en, zh = self.check(key, now)
            except Exception as e:      # one odd reply must not stop the others being looked at
                raw, en, zh = False, "cannot judge: %r" % e, "判断不了：%r" % e
            n.raw, n.text_en, n.text_zh = raw, en, zh
            if raw:
                n.bad_since = None
                if not n.ok:
                    if key == "lock":           # steady for 4 s
                        n.ok_since = n.ok_since or now
                        if now - n.ok_since < 4.0:
                            continue
                    n.ok, n.ok_since = True, n.ok_since or now
                    n.blocked, n.latch = None, None      # done (by somebody else, too): nothing waits for a person any more
                    self.prompts.pop(key, None)
                    if n.first_ok is None:
                        n.first_ok = now
                    if key == "leds":
                        self.leds_found += 1
                    self.event("[%s] done: %s" % (key, en), "[%s] 好了：%s" % (key, zh))
            else:
                if key == "lock" and not n.ok:
                    n.ok_since = None
                if n.ok:
                    n.bad_since = n.bad_since or now
                    if now - n.bad_since > n.grace or self.dropped(key, now):
                        n.ok, n.ok_since = False, None
                        self.event("[%s] lost: %s" % (key, en), "[%s] 丢了：%s" % (key, zh))
                        if key == "leds":
                            asyncio.ensure_future(self.align_off_without_leds())
        # the pupil alignment pushes the deputy on whatever the coarse metrology server reports, noise included: it runs
        # only while the LEDs are seen now (not only within the grace of the leds step)
        if self.go and not self.nodes["leds"].raw and now - self.align_off_t > 2.0 and \
                self.process("CM", self.deputy) not in ("STOP", "?"):
            self.align_off_t = now
            asyncio.ensure_future(self.align_off_without_leds())
        for stage, _, _ in STAGES:
            if stage not in self.time_to and all(n.ok for n in self.nodes.values() if n.stage == stage):
                self.time_to[stage] = round(now - self.t0, 1)
        if all(n.ok for n in self.nodes.values()):
            if self.in_fibre_since is None:
                self.in_fibre_since = now
                self.event("THE STAR IS IN THE FIBRE (%.0f s after the start)" % (now - self.t0),
                           "星光进光纤了（开始后 %.0f 秒）" % (now - self.t0))
        elif self.in_fibre_since is not None:
            self.in_fibre_since = None
            self.event("no longer everything in place: working on it", "不再全部到位：正在恢复")

    def dropped(self, key, now):
        """Lost at once, without grace: the robot is no longer tracking at all, or is in somebody else's hands; the
        pupil alignment is no longer running."""
        if key.startswith("track:"):
            r = key[6:]
            s = self.rc(r, now) or {}
            return self.hands[r].off or (s and s.get("gss_state") != "ROBOT_TRACK" and self.process("ST", r) == "STOP")
        if key == "align":
            return self.process("CM", self.deputy) == "STOP"
        return False

    def fsm_stopped(self, r, now):
        """The state machine stopped this robot itself (battery CRITICAL, motor current OVER)."""
        def level(key):
            v = self.fresh(key, 15.0, now)
            return (v.get(r) or {}).get("level") if isinstance(v, dict) else None
        return level("fsm:power") == "CRITICAL" or level("fsm:motor") == "OVER"

    async def align_off_without_leds(self):
        """The pupil alignment on Navis would push the deputy on noise: stopped while the LEDs are not seen. The deputy
        goes on tracking (stop_CMalign only zeroes the alignment velocities of a tracking robot)."""
        d = self.deputy
        if not self.go or self.process("CM", d) in ("STOP", "?") or self.nodes["leds"].raw:
            return
        self.event("the LEDs of %s are not seen now (%s): pupil alignment stopped, so that it does not push %s on noise" % (
            d, self.nodes["leds"].text_en, d), "现在看不到 %s 的两颗灯（%s）：先停光瞳对准，免得它照着噪声推 %s" % (
            d, self.nodes["leds"].text_zh, d))
        self.hands[d].ours_until = time.time() + 3.0
        try:
            await self.fsm("stop_CMalign %s" % d)
            self.obs["fsm:CM"].t_ask = 0.0
        except ActionFailed as e:
            self.event(e.en, e.zh)

    def handled_since(self, r, then=None):
        """For Latched: true once somebody has moved robot r by hand (hands off, then still for --quiet s) after now."""
        h, n0 = self.hands[r], self.hands[r].handled

        def done():
            if h.handled > n0 and not h.off:
                if then is not None:
                    then()
                return True
            return False
        return done

    # ================================================================== hands off
    def watch_hands(self, now):
        """
        Somebody else moves, stops or picks up a robot: leave it alone until it has been still for --quiet s.
        A robot that stopped tracking with no fault, not by this program, and whose state machine process has stopped
        too (the GUI's Stop, RC.stop, stop_STprocess) for OPERATOR_STOP_S: whoever stopped it wanted it to stop, so
        the run ends (self.ended; the state machine's own stops, battery CRITICAL or motor current OVER, and its
        restarts, SOFT_RESET, are not that).
        """
        for r in self.robots:
            h, s = self.hands[r], self.rc(r, now)
            if not s:
                continue
            motors = s.get("delta_motors")
            tilt = (s.get("roll"), s.get("pitch"))
            tracking = s.get("gss_state") == "ROBOT_TRACK"
            closed = tracking and s.get("st_status") == 3
            fault = s.get("fault") or ""
            link_ok = s.get("link", "ok") == "ok"
            moved = h.motors is not None and motors is not None and len(motors) == len(h.motors) and \
                max(abs(a - b) for a, b in zip(motors, h.motors)) > 15
            tilted = h.tilt is not None and None not in tilt and None not in h.tilt and \
                max(abs(tilt[0] - h.tilt[0]), abs(tilt[1] - h.tilt[1])) > 300
            ours = now < h.ours_until
            fsm_busy = self.process("ST", r) not in ("STOP", "?") and not closed      # levelling, slewing: the state machine's
            why, person = None, True
            if "accelerometer" in fault and "accelerometer" not in h.fault:
                # lifted or tipped: the controller stopped by itself (robotThread.cpp AbortTracking), whatever it was doing
                why = ("%s has been lifted or tipped: it stopped by itself (%s)" % (r, fault), "%s 被抬起或倾斜了，自己停了（%s）" % (r, fault))
            elif moved and not tracking and not ours and not fsm_busy:
                why = ("%s is being driven by somebody else" % r, "有人在开动 %s" % r)
            elif tilted and closed and not ours:
                why = ("%s has been picked up or pushed (its tilt changed)" % r, "%s 被搬动或推动了（倾角变了）" % r)
            elif h.was_tracking and not tracking and not ours and self.go:
                person = False
                if fault or not link_ok:
                    why = ("%s stopped tracking by itself: %s" % (r, fault or s.get("link")), "%s 自己停了跟踪：%s" % (r, fault or s.get("link")))
                else:
                    h.stop_seen = now
                    why = ("%s stopped tracking, not by this program (did somebody stop it?)" % r, "%s 停了跟踪，不是本程序让它停的（有人按了 Stop？）" % r)
            if h.stop_seen is not None:
                self.operator_stop(r, s, now)
            if moved or tilted:
                h.last_motion = now
            h.motors, h.tilt, h.was_tracking, h.fault = motors, tilt, tracking, fault
            if why and not h.off:
                h.off, h.since, h.why_en, h.why_zh = True, now, why[0], why[1]
                h.last_motion = now
                h.handled += person
                self.event("HANDS OFF %s: %s. Nothing is sent to it until it has been still for %.0f s" % (r, why[0], self.args.quiet),
                           "不碰 %s：%s。它静止 %.0f 秒以后才继续" % (r, why[1], self.args.quiet))
                asyncio.ensure_future(self.let_go(r, tilted and closed))
            elif h.off and now - h.last_motion >= self.args.quiet:
                h.off = False
                self.event("%s has been still for %.0f s: carrying on" % (r, self.args.quiet), "%s 已经静止 %.0f 秒：接着做" % (r, self.args.quiet))

    def operator_stop(self, r, s, now):
        """Robot r stopped tracking with no fault, not by this program (h.stop_seen): somebody's Stop?"""
        h = self.hands[r]
        st = self.process("ST", r)
        idle = s.get("gss_state") == "ROBOT_IDLE" or now - self.loop_seen[r][1] > 3.0     # its controller started again
        if s.get("gss_state") == "ROBOT_TRACK" or s.get("fault") or s.get("link", "ok") != "ok" or idle or \
                self.fsm_stopped(r, now) or st in ("SOFT_RESET", "HARD_RESET") or now - h.stop_seen > 30.0:
            h.stop_seen = None
        elif now - h.stop_seen >= OPERATOR_STOP_S and st == "STOP" and self.ended is None:
            self.ended = (4, "%s was stopped by somebody (Stop on its Robot Control tab, RC.stop or stop_STprocess)" % r,
                          "%s 被人停下了（Robot Control 页的 Stop、RC.stop 或 stop_STprocess）" % r)

    async def let_go(self, r, stop_tracking):
        """Stop what would push the robot somebody else is handling."""
        for key, n in self.nodes.items():
            if self.moves.get(key) == r and n.task is not None and not n.task.done():
                n.task.cancel()
        if not self.go:
            return
        self.hands[r].ours_until = time.time() + 3.0
        try:
            if r == self.deputy:
                fs = self.fresh("fs", 10.0) or {}
                if fs.get("running") or fs.get("state") in ("HOLDING", "SEARCHING", "VERIFYING", "CENTRING", "PAUSED", "MOVING"):
                    await self.ask("fs", "FS.stop", 5.0)
                if self.process("CM", r) not in ("STOP", "?"):
                    await self.fsm("stop_CMalign %s" % r)
            if stop_tracking:
                self.hands[r].ours_until = time.time() + 3.0       # this stop is ours, not somebody's (operator_stop)
                await self.fsm("stop_STprocess %s" % r)
        except ActionFailed as e:
            self.event(e.en, e.zh)

    def hands_off(self, key):
        r = self.moves.get(key)
        return r is not None and self.hands[r].off

    # ================================================================== the actions
    async def act(self, key):
        if key.startswith("robots:"):
            return await self.act_robot(key[7:])
        if key.startswith("cams:"):
            return await self.act_cams(key[5:])
        if key.startswith("track:"):
            return await self.act_track(key[6:])
        return await getattr(self, "act_" + key)()

    async def until(self, key, timeout_s, every_s=0.25):
        """Wait until the node is ok (raw, this moment)."""
        end = time.time() + timeout_s
        while time.time() < end:
            if self.nodes[key].raw:
                return True
            await asyncio.sleep(every_s)
        return self.nodes[key].raw

    async def act_robot(self, r):
        s = self.rc(r)
        if not s:
            raise ActionFailed("%s: the robot controller does not answer" % r, "%s 的机器人控制不回话" % r)
        if not s.get("el_dir_set"):
            raise NeedsPerson("%s: the elevation direction is not set. Run pyxis_night.py probe %s first" % (r, r),
                              "%s 的俯仰方向没设：先运行 pyxis_night.py probe %s" % (r, r), 30.0)
        loop_on = time.time() - self.loop_seen[r][1] <= 3.0
        if "accelerometer" in (s.get("fault") or "") and s.get("link", "ok") == "ok" and loop_on:
            await self.clear_lifted(r, s)
        elif not loop_on or s.get("gss_state") == "ROBOT_IDLE":
            self.doing("robots:" + r, "%s: starting its control loop (RC.start, then zero velocity)" % r,
                       "%s：启动控制循环（RC.start，再发零速度 RC.stop）" % r)
            self.hands[r].ours_until = time.time() + 5.0
            await self.ask("rc:" + r, "RC.start")
            await asyncio.sleep(1.0)
            await self.ask("rc:" + r, "RC.stop")
        if not await self.until("robots:" + r, 10.0):
            n = self.nodes["robots:" + r]
            if "motor" in n.text_en or "battery" in n.text_en or "tilt" in n.text_en or ": " in n.text_en and "fault" in n.text_en:
                raise NeedsPerson(n.text_en, n.text_zh, 15.0)
            raise ActionFailed(n.text_en, n.text_zh)

    async def clear_lifted(self, r, s):
        """
        The robot was lifted or tipped: its controller stopped by itself and says so ("the accelerometer readings make
        no sense") until RC.start or RC.track (robotControllerServerFuncs.cpp). Here it has stood still for --quiet s
        (hands off, watch_hands). Cleared if it stands within LEVEL_MAX_DEG of level; then it is levelled and turned to
        the star again as at the start. At most FAULT_CLEARS_MAX times in FAULT_CLEARS_S: more often, and nobody
        touched it, its accelerometers are to be looked at.
        """
        try:
            tilt = max(abs(float(s["roll"])), abs(float(s["pitch"]))) / 3600.0
        except (KeyError, TypeError, ValueError):
            tilt = 99.0
        if tilt >= LEVEL_MAX_DEG:
            raise NeedsPerson("%s leans %.0f° (at most %.0f°): put it down on its feet, level" % (r, tilt, LEVEL_MAX_DEG),
                              "%s 倾斜 %.0f°（最多 %.0f°）：把它放平、站稳" % (r, tilt, LEVEL_MAX_DEG), 10.0)
        now, clears = time.time(), self.fault_clears[r]
        while clears and now - clears[0] > FAULT_CLEARS_S:
            clears.popleft()
        if len(clears) >= FAULT_CLEARS_MAX:
            raise Latched("%s has stopped itself on its accelerometers %d times in %.0f minutes. If nobody lifted it, look at "
                          "its accelerometers (RC.status roll, pitch). Not cleared again by this program before somebody has moved it by hand "
                          "(or send RC.start yourself)" % (
                              r, len(clears) + 1, FAULT_CLEARS_S / 60),
                          "%s 在 %.0f 分钟里已经第 %d 次因为加速度计读数不对自己停下。如果没人抬过它，就检查它的加速度计（RC.status 的 roll、pitch）。"
                          "有人用手挪过它以后，本程序才会再清（也可以自己发 RC.start）" % (r, FAULT_CLEARS_S / 60, len(clears) + 1),
                          until=self.handled_since(r, then=clears.clear))
        clears.append(now)
        self.doing("robots:" + r, "%s stopped itself when it was lifted or tipped; it has stood still for %.0f s, %.1f° from level: "
                   "clearing that (RC.start, then zero velocity), then it turns to the star again" % (r, self.args.quiet, tilt),
                   "%s 被抬起或倾斜时自己停了；现在已经静止 %.0f 秒，离水平 %.1f°：清掉这个故障（RC.start，再发零速度 RC.stop），然后重新转向星" % (
                       r, self.args.quiet, tilt))
        self.hands[r].ours_until = time.time() + 5.0
        await self.ask("rc:" + r, "RC.start")
        await asyncio.sleep(1.0)
        await self.ask("rc:" + r, "RC.stop")

    async def act_target(self):
        ra, dec, name = self.target
        alt, az = altaz_now(ra, dec)
        if alt < MIN_ALT_DEG and not any(self.tracking(r, time.time()) for r in self.robots):
            raise NeedsPerson("%s is only %.1f° high (at least %.0f°): wait, or choose another star" % (name, alt, MIN_ALT_DEG),
                              "%s 现在高度只有 %.1f°（至少要 %.0f°）：等它升高，或换一颗星" % (name, alt, MIN_ALT_DEG), 30.0)
        self.doing("target", "setting the target: %s (RA %.4f, Dec %.4f)" % (name, ra, dec),
                   "设目标：%s（RA %.4f，Dec %.4f）" % (name, ra, dec))
        await self.ask("ts", "TS.setCoordinates %.6f,%.6f" % (ra, dec))
        await self.ask("ts", 'TS.setTargetName "%s"' % name.replace('"', ""))
        self.obs["ts"].t_ask = 0.0
        if not await self.until("target", 6.0):
            raise ActionFailed("the target server did not take the target", "Target 服务器没收下目标")

    async def act_cams(self, r):
        p = self.cam_prefix[r]
        state = (await self.ask_js("st:" + r, "%s.status" % p)).get("camstate", "")
        if not state:
            raise ActionFailed("%s's star tracker server does not answer" % r, "%s 的星敏感器服务器不回话" % r)
        if "Not Connected" in state:
            self.doing("cams:" + r, "%s: connecting the star tracker" % r, "%s：连接星敏感器" % r)
            reply = await self.ask("st:" + r, "%s.connect" % p, SLOW_S)
            state = (await self.ask_js("st:" + r, "%s.status" % p)).get("camstate", "")
            if "Not Connected" in state or not state:
                raise ActionFailed("%s's star tracker does not connect: %s" % (r, reply), "%s 的星敏感器连不上：%s" % (r, reply))
        if "Saving 1 frames" in state:
            return
        if r == "Navis":
            reply = plain(await self.ask("st:" + r, "%s.switchPlateSolve" % p, SLOW_S)) or ""
            if "Switched" not in reply:
                raise ActionFailed("Navis's star tracker did not switch to plate solving: %s" % reply, "Navis 的星敏感器没有切到解星图模式：%s" % reply)
        else:
            if "Running" in state:
                await self.ask("st:" + r, "%s.stop" % p, SLOW_S)
            reply = plain(await self.ask("st:" + r, "%s.start 1,0" % p, SLOW_S)) or ""
            if "Starting" not in reply:
                raise ActionFailed("%s's star tracker did not start: %s" % (r, reply), "%s 的星敏感器没有开拍：%s" % (r, reply))
        self.obs["st:" + r].t_ask = 0.0
        await self.until("cams:" + r, 5.0)

    async def solve(self, r):
        why = "no answer"
        for _ in range(3):
            a = await self.ask_js("ps:" + r, "PS.solve_now 12,5", 5.0)
            if "id" not in a:
                raise ActionFailed("%s's plate solver does not answer, or is too old" % r, "%s 的 plate solver 不回话，或版本太旧" % r)
            end = time.time() + 30
            while time.time() < end:
                await asyncio.sleep(0.25)
                b = await self.ask_js("ps:" + r, "PS.solve_result", 3.0)
                if not b.get("running", True):
                    res = b.get("result") or {}
                    if res.get("solved"):
                        return res
                    why = res.get("reason", "no result")
                    break
            await asyncio.sleep(1.0)
        raise ActionFailed("%s cannot solve its images: %s. Look at the lens cap, clouds, dew, focus" % (r, why),
                           "%s 解不出星图：%s。看镜头盖、云、露水、对焦" % (r, why))

    async def act_track(self, r):
        key = "track:" + r
        now = time.time()
        if not self.tracking(r, now) or self.process("ST", r) == "STOP" and (self.rc(r) or {}).get("gss_state") != "ROBOT_TRACK":
            last = self.solved.get(r)
            if last is None or now - last[0] > 120.0:
                self.doing(key, "%s: one star image solved, to see how far it has to turn" % r, "%s：解一张星图，看要转多少" % r)
                s = await self.solve(r)
                alt, az = altaz_now(self.target[0], self.target[1])
                last = self.solved[r] = (time.time(), wrap180(az - s["az_deg"]), alt - s["alt_deg"])
                self.event("%s points at altitude %.1f°, azimuth %.1f°: to turn azimuth %+.1f°, altitude %+.1f°" % (r, s["alt_deg"], s["az_deg"], last[1], last[2]),
                           "%s 现在指向高度 %.1f°、方位 %.1f°；要转：方位 %+.1f°，高度 %+.1f°" % (r, s["alt_deg"], s["az_deg"], last[1], last[2]))
            if max(abs(last[1]), abs(last[2])) > self.args.max_turn:
                self.solved.pop(r, None)
                raise NeedsPerson("%s would have to turn more than %.0f° (azimuth %+.0f°, altitude %+.0f°): turn it roughly towards the star by hand" % (
                    r, self.args.max_turn, last[1], last[2]),
                    "%s 要转的角度超过 %.0f°（方位 %+.0f°，高度 %+.0f°）：先用手把它大致转向这颗星" % (r, self.args.max_turn, last[1], last[2]), 15.0)
            self.doing(key, "%s: finding the star (level, slew, closed loop)" % r, "%s：开始找星（调平、盲转、闭环跟踪）" % r)
            self.hands[r].ours_until = time.time() + 8.0
            self.err_hist[r].clear()
            self.solved.pop(r, None)        # the next attempt looks again where it points: it may have turned since
            await self.fsm_start("start_STprocess %s" % r)
        t0, first_alt, state, t_closed = time.time(), None, "", None
        while True:
            await asyncio.sleep(0.5)
            now = time.time()
            s = self.rc(r, now) or {}
            if s.get("st_state") and s["st_state"] != state:
                state = s["st_state"]
                o = s.get("st_offsets", [0, 0])
                self.doing(key, "%s: %s (%+.0f\" azimuth, %+.0f\" altitude)" % (r, state, o[0], o[1]),
                           "%s：%s（离目标 方位 %+.0f\"，高度 %+.0f\"）" % (r, state, o[0], o[1]))
                if state == "ST_SLEW_BLIND":
                    first_alt = abs(o[1])
                    # the controller's own idea of the turn, whatever this program's solve said (an elevation direction
                    # or a solve that is wrong): a blind turn this large is not started again by itself
                    if max(abs(o[0]), abs(o[1])) / 3600.0 > self.args.max_turn:
                        self.hands[r].ours_until = time.time() + 5.0
                        await self.fsm("stop_STprocess %s" % r)
                        raise Latched("%s's controller wants to turn %+.0f° in azimuth, %+.0f° in altitude (at most %.0f°): stopped. "
                                      "Turn it roughly towards the star by hand; it tries again once it has stood still for %.0f s after that" % (
                                          r, o[0] / 3600.0, o[1] / 3600.0, self.args.max_turn, self.args.quiet),
                                      "%s 的控制器要转方位 %+.0f°、高度 %+.0f°（最多 %.0f°）：已停下。用手把它大致转向这颗星；"
                                      "转好、静止 %.0f 秒后它自己再试" % (r, o[0] / 3600.0, o[1] / 3600.0, self.args.max_turn, self.args.quiet),
                                      until=self.handled_since(r))
                t_closed = now if state == "ST_SLEW_CLOSE" else None
            if self.nodes[key].raw:
                self.solved.pop(r, None)
                return
            if now - t0 > 6 and self.process("ST", r) == "STOP" and s.get("gss_state") != "ROBOT_TRACK":
                raise ActionFailed("%s: the star finding stopped by itself (%s)" % (r, s.get("fault") or "see the state machine's event log"),
                                   "%s 的找星流程自己停了（%s）" % (r, s.get("fault") or "看状态机的事件日志"))
            if 0 <= s.get("offset_age_s", -1) < 2 and t_closed and now - t_closed > 2:
                alt = abs(s["st_offsets"][1])
                first_alt = alt if first_alt is None else first_alt
                if alt > first_alt + 900 and alt > 1.3 * first_alt:
                    self.hands[r].ours_until = time.time() + 5.0
                    await self.fsm("stop_STprocess %s" % r)
                    el0 = int(s.get("el_dir", 1))
                    # trying again with the same direction turns it further the wrong way each time (44.5° in 6
                    # minutes in the simulator): only once the elevation direction has been changed
                    raise Latched("%s turns away from the star in altitude (%.0f\" -> %.0f\"): the telescope leans the other way. "
                                  "Stopped. Send RC.set_el_dir %d; it carries on by itself after that" % (r, first_alt, alt, -el0),
                                  "%s 的高度偏差越转越大（%.0f\" 变成 %.0f\"），已停下：镜筒多半倒向了另一侧。发 RC.set_el_dir %d，之后它自己接着做" % (
                                      r, first_alt, alt, -el0),
                                  until=lambda: int((self.rc(r) or {}).get("el_dir", el0)) != el0)
            if now - t0 > TRACK_TIMEOUT_S:
                self.hands[r].ours_until = time.time() + 5.0
                await self.fsm("stop_STprocess %s" % r)
                raise ActionFailed("%s: not tracking after %.0f minutes (%s)" % (r, TRACK_TIMEOUT_S / 60, state),
                                   "%s %.0f 分钟还没跟上（%s）" % (r, TRACK_TIMEOUT_S / 60, state))

    async def act_cm_cam(self):
        state = (await self.ask_js("cm", "CM.status")).get("camstate", "")
        if not state:
            raise ActionFailed("the coarse metrology camera server does not answer", "粗测量相机服务器不回话")
        if "Not Connected" in state:
            self.doing("cm_cam", "connecting the coarse metrology camera", "连接粗测量相机")
            reply = await self.ask("cm", "CM.connect", SLOW_S)
            state = (await self.ask_js("cm", "CM.status")).get("camstate", "")
            if "Not Connected" in state or not state:
                raise ActionFailed("the coarse metrology camera does not connect: %s" % reply, "粗测量相机连不上：%s" % reply)
        if "Saving 1 frames" not in state:
            if "Running" in state:
                await self.ask("cm", "CM.stop", SLOW_S)
            reply = plain(await self.ask("cm", "CM.start 1,0", SLOW_S)) or ""
            if "Starting" not in reply:
                raise ActionFailed("the coarse metrology camera did not start: %s" % reply, "粗测量相机没有开拍：%s" % reply)
        self.obs["cm:status"].t_ask = 0.0
        await self.until("cm_cam", 5.0)

    async def act_leds(self):
        d = self.deputy
        await self.align_off_without_leds()        # left on from before (another run, by hand): not on noise
        self.doing("leds", "LED flash on; looking for the two LEDs of %s" % d, "开 LED 闪灯，找 %s 的两颗灯" % d)
        await self.ask("cm", "CM.enableLEDs 1")
        t0, asked = time.time(), False
        while not self.nodes["leds"].raw:
            await asyncio.sleep(0.5)
            if not asked and time.time() - t0 > 6.0:
                asked = True
                self.prompts["leds"] = (
                    "Move %s to where Navis's coarse metrology camera sees both its LEDs (LEDs facing Navis, nothing in between). "
                    "Drive it or carry it: this program waits, and carries on by itself once they are seen." % d,
                    "请把 %s 挪到 Navis 的粗测量相机能同时看到它两颗灯的地方（灯朝着 Navis，中间没有东西挡着）。"
                    "开过去或搬过去都行：程序在等，看到灯以后自己接着做。" % d)
                self.event("waiting for a person: " + self.prompts["leds"][0], "等人：" + self.prompts["leds"][1])
            if int(time.time() - t0) % 30 == 0:
                await self.ask("cm", "CM.enableLEDs 1")       # the flash may have been switched off by somebody
        self.prompts.pop("leds", None)

    async def act_align(self):
        d = self.deputy
        if self.process("CM", d) in ("STOP", "?"):
            while not self.nodes["leds"].raw:      # only on the LEDs seen now (see align_off_without_leds)
                self.doing("align", "the pupil alignment waits until the LEDs of %s are seen again" % d, "光瞳对准等着重新看到 %s 的两颗灯" % d)
                await asyncio.sleep(0.5)
            self.doing("align", "starting the pupil alignment (%s moves sideways and up/down, at most 3 mm/s; it stays on)" % d,
                       "开始光瞳对准（%s 会左右、上下慢慢挪，每秒最多 3 mm；之后一直开着）" % d)
            await self.fsm_start("start_CMalign %s" % d)
            self.obs["fsm:CM"].t_ask = 0.0
        t0, said, best = time.time(), 0.0, None
        while True:
            await asyncio.sleep(0.5)
            now = time.time()
            if self.nodes["align"].raw:
                return
            a = self.alignment(now)
            if a and now - said > 8:
                said = now
                self.doing("align", "pupil: up/down %+.1f mm, sideways %+.1f mm" % a, "光瞳：上下 %+.1f mm，左右 %+.1f mm" % a)
            if a and self.process("CM", d) not in ("STOP", "?"):
                # it should bring the error down; if it makes it larger, its calibration is wrong (the sign of beta or
                # gamma, the LEDs mixed up): stopped, and not started again by itself
                far = max(abs(a[0]), abs(a[1]))
                best = far if best is None else min(best, far)
                if now - t0 > 5.0 and far > best + ALIGN_AWAY_MM:
                    self.hands[d].ours_until = time.time() + 3.0
                    await self.fsm("stop_CMalign %s" % d)
                    found, handled = self.leds_found, self.handled_since(d)
                    raise Latched("the pupil alignment pushes %s away (%.0f mm off now, it was %.0f mm): stopped. Look at the "
                                  "calibration of %sCoarseMet in the setup (beta, gamma, x0, alpha_c) and at which LED is which. "
                                  "It tries again after %s has been moved by hand, or its LEDs have been lost and found again" % (
                                      d, far, best, d, d),
                                  "光瞳对准把 %s 推远了（现在偏 %.0f mm，原来 %.0f mm）：已停下。检查设置里 %sCoarseMet 的标定"
                                  "（beta、gamma、x0、alpha_c）和两颗灯有没有认反。有人用手挪过 %s，或者灯丢了又重新看到以后，它再试" % (
                                      d, far, best, d, d),
                                  until=lambda: handled() or self.leds_found > found)
            hist = [h for h in self.align_hist if now - h[0] < 25]
            if len(hist) > 10 and hist[-1][0] - hist[0][0] > 20 and max(h[1] for h in hist) - min(h[1] for h in hist) < 0.5 \
                    and a and abs(a[1]) < ALIGN_OK_MM and abs(a[0]) >= ALIGN_USABLE_MM:
                raise NeedsPerson("up/down stays at %+.1f mm: %s's legs are probably at their end. Raise Navis a little" % (a[0], d),
                                  "上下偏差停在 %+.1f mm 不动了：%s 的腿多半到头了。把 Navis 升高一些" % (a[0], d), 30.0)
            if self.process("CM", d) == "STOP" and now - t0 > 5:
                if not self.nodes["leds"].raw:     # stopped by this program (align_off_without_leds): again once seen
                    raise ActionFailed("pupil alignment stopped: the LEDs of %s are not seen now" % d,
                                       "光瞳对准停了：现在看不到 %s 的两颗灯" % d, retry_s=1.0)
                raise ActionFailed("the pupil alignment stopped by itself", "光瞳对准自己停了")
            if now - t0 > ALIGN_TIMEOUT_S:
                raise ActionFailed("pupil alignment not converged in %.0f minutes" % (ALIGN_TIMEOUT_S / 60), "光瞳对准 %.0f 分钟没收敛" % (ALIGN_TIMEOUT_S / 60))

    async def act_fi_cam(self):
        state = (await self.ask_js("fi", "FI.status")).get("camstate", "")
        if not state:
            raise ActionFailed("the FI camera server does not answer", "光纤相机服务器不回话")
        if "Not Connected" in state:
            self.doing("fi_cam", "connecting the FI camera", "连接光纤相机")
            reply = await self.ask("fi", "FI.connect", SLOW_S)
            state = (await self.ask_js("fi", "FI.status")).get("camstate", "")
            if "Not Connected" in state or not state:
                raise ActionFailed("the FI camera does not connect: %s" % reply, "光纤相机连不上：%s" % reply)
        self.doing("fi_cam", "setting the FI camera for a star: %g ms, gain %g" % (self.args.exposure, self.args.gain),
                   "把光纤相机设成看星：%g ms，增益 %g" % (self.args.exposure, self.args.gain))
        if "Running" in state:
            await self.ask("fi", "FI.stop", SLOW_S)
        p = await self.ask_js("fi", "FI.getparams")
        p = {k: v for k, v in p.items() if not k.startswith("_")}
        p.update(exptime=self.args.exposure * 1000.0, gain=self.args.gain, offsetX=FI_WINDOW[0], offsetY=FI_WINDOW[1],
                 width=FI_WINDOW[2], height=FI_WINDOW[3])
        reply = plain(await self.ask("fi", "FI.reconfigure_all " + json.dumps(p), SLOW_S))
        reply2 = plain(await self.ask("fi", "FI.start 0,0", SLOW_S)) or ""
        if reply != "Camera Reconfigured" or "Starting" not in reply2:
            raise ActionFailed("the FI camera was not set: %s / %s" % (reply, reply2), "光纤相机没有设好：%s / %s" % (reply, reply2))
        for k in ("fi:status", "fi:params"):
            self.obs[k].t_ask = 0.0
        await self.until("fi_cam", 6.0)

    async def act_sc_cam(self):
        state = plain(await self.ask("sc", "SC.status")) or ""
        if not state:
            raise ActionFailed("the science camera server does not answer", "科学相机服务器不回话")
        if "Not Connected" in state:
            self.doing("sc_cam", "connecting the science camera", "连接科学相机")
            await self.ask("sc", "SC.connect", SLOW_S)
            self.obs["sc:status"].t_ask = 0.0
        if not await self.until("sc_cam", 8.0):
            raise ActionFailed("the science camera does not connect", "科学相机连不上")

    async def act_search(self):
        rings = [int(v) for v in str(self.args.rings).split(",")]
        s = await self.ask_js("fs", "FS.status")
        if not s:
            raise ActionFailed("the search server does not answer (fi_search.py on Navis)", "搜索程序不回话（Navis 上的 fi_search.py）")
        if s.get("state") != "HOLDING":
            await self.lock_off_for_search()
        attempts = [None] + rings if s.get("running") else rings
        for n in attempts:
            if n is not None:
                r = await self.ask_js("fs", "FS.start %d" % n, 10.0)
                if not r.get("ok"):
                    raise ActionFailed("the search did not start: %s" % r.get("message", "no answer"), "搜索没有开始：%s" % r.get("message", "不回话"))
                self.doing("search", "spiral search, %d rings (%d points): %s turns in small steps" % (n, (2 * n + 1) ** 2, self.deputy),
                           "螺旋搜索，%d 圈（%d 个点）：%s 一小步一小步地转" % (n, (2 * n + 1) ** 2, self.deputy))
                self.obs["fs"].t_ask = 0.0
                await asyncio.sleep(1.0)
            said = ""
            while True:
                await asyncio.sleep(0.5)
                s = self.fresh("fs", 5.0) or {}
                state = s.get("state", "")
                if state != said and state:
                    said = state
                    self.doing("search", "search: %s, point %s of %s  %s" % (state, s.get("point"), s.get("points"), s.get("note", "")),
                               "搜索：%s，第 %s / %s 点  %s" % (state, s.get("point"), s.get("points"), s.get("note", "")))
                if state == "HOLDING":
                    return
                if state == "NOT_FOUND":
                    break
                if state in ("FAILED", "STOPPED", "IDLE", "FOUND") and not s.get("running"):
                    raise ActionFailed("the search ended: %s %s" % (state, s.get("note", "")), "搜索结束了：%s %s" % (state, s.get("note", "")))
        raise NeedsPerson("not found with %d rings. Hold a sheet of paper in front of the collecting lens: does %s's light get there?" % (rings[-1], self.deputy),
                          "%d 圈都没找到。在收光镜头前放一张白纸，看 %s 的光有没有照进来" % (rings[-1], self.deputy), 120.0)

    async def lock_off_for_search(self):
        """
        The search moves the robot in small steps and checks that the spot follows; a fine lock left on from before
        (the robot was carried, the search server restarted) holds the spot still against it, and its small camera
        window hides most of the field. So it goes off first; the lock step puts it on again after the search.
        """
        t = await self.ask_js("fi", "FI.tiptilt_status")
        if not t.get("flag"):
            return
        reply = plain(await self.ask("fi", "FI.enable_tiptiltservo 0", SLOW_S)) or "no answer"
        self.doing("search", "fine lock off before searching: %s" % reply, "搜索前先关细锁：%s" % reply)
        if "off" not in reply and "already" not in reply:
            raise ActionFailed("the fine lock did not go off before the search: %s" % reply, "搜索前细锁关不掉：%s" % reply)
        for k in ("fi:tt", "fi:status", "fi:params"):
            self.obs[k].t_ask = 0.0
        await asyncio.sleep(1.0)
        await self.until("fi_cam", 8.0)

    async def act_lock(self):
        t = await self.ask_js("fi", "FI.tiptilt_status")
        dd = t.get(self.deputy, {}) if isinstance(t.get(self.deputy), dict) else {}
        if not dd.get("on"):
            reply = plain(await self.ask("fi", "FI.enable_tiptiltservo %d" % self.flag, SLOW_S)) or "no answer"
            self.doing("lock", "fine lock on: %s" % reply, "开细锁：%s" % reply)
            if "servo on" not in reply and "already" not in reply:
                raise ActionFailed("the fine lock did not come on: %s" % reply, "细锁没有开起来：%s" % reply)
            self.obs["fi:tt"].t_ask = 0.0
        end = time.time() + 90
        while time.time() < end:
            await asyncio.sleep(0.5)
            if self.nodes["lock"].ok:
                return
        n = self.nodes["lock"]
        raise ActionFailed("the fine lock did not hold the star steadily for 90 s: %s" % n.text_en, "细锁 90 秒没有稳定锁住：%s" % n.text_zh)

    async def act_fibre(self):
        for radius in (6, 10):
            f = (await self.ask_js("fs", "FS.status")).get("fibre") or {}
            if not f.get("running"):
                r = await self.ask_js("fs", "FS.fibre %d,0,%g" % (radius, self.args.science_exposure), 10.0)
                if not r.get("ok"):
                    raise ActionFailed("looking for the fibre did not start: %s" % r.get("message", "no answer"),
                                       "找光纤没有开始：%s" % r.get("message", "不回话"))
            self.doing("fibre", "moving the target pixel within ±%d px, looking for light on the science camera" % radius,
                       "把目标像素在 ±%d 像素里一点一点挪，看科学相机上有没有光" % radius)
            self.obs["fs"].t_ask = 0.0
            await asyncio.sleep(1.0)
            said = ""
            while True:
                await asyncio.sleep(0.5)
                f = (self.fresh("fs", 5.0) or {}).get("fibre") or {}
                if f and f.get("state") != said:
                    said = f.get("state")
                    self.doing("fibre", "fibre: %s  %s" % (said, f.get("note", "")), "找光纤：%s  %s" % (said, f.get("note", "")))
                if f and not f.get("running") and f.get("state") not in ("SCANNING", "CHECKING", "WAITING"):
                    break
            if f.get("state") == "IN_FIBRE":
                r = f["result"]
                self.event("light in the fibre: target FI pixel (%.1f, %.1f), %.1f px from the old one; on/off %.0f x the noise" % (
                    r["target"][0], r["target"][1], r["moved_px"], r["onoff_snr"]),
                    "星光进光纤了：光纤在光纤相机上的准确位置 (%.1f, %.1f)，比原来的目标偏 %.1f 像素；亮、灭对比是噪声的 %.0f 倍" % (
                    r["target"][0], r["target"][1], r["moved_px"], r["onoff_snr"]))
                self.obs["fi:target"].t_ask = 0.0
                await self.until("fibre", 6.0)
                return
            if f.get("state") != "NO_LIGHT":
                raise ActionFailed("looking for the fibre ended: %s %s" % (f.get("state"), f.get("note", "")),
                                   "找光纤结束了：%s %s" % (f.get("state"), f.get("note", "")))
        raise NeedsPerson("no light on the science camera within ±10 px of the target: star too faint (longer --science-exposure)? "
                          "fibre not connected? spectrum outside the window ([fibre] window in fi_search.toml)?",
                          "目标周围 ±10 像素里，科学相机上都看不到光：星太暗（加长 --science-exposure）？光纤没接到合束器？"
                          "光谱不在读出的窗口里（fi_search.toml 的 [fibre] window）？", 120.0)

    # ================================================================== the supervisor
    async def run_node(self, key):
        n = self.nodes[key]
        try:
            await self.act(key)
            n.fails = 0
        except asyncio.CancelledError:
            raise
        except Latched as e:
            n.fails += 1
            n.blocked = (e.en, e.zh)
            self.prompts[key] = (e.en, e.zh)
            n.retry_at, n.latch = float("inf"), e.until
            self.event("[%s] STOPPED, needs a person (not tried again by itself): %s" % (key, e.en),
                       "[%s] 停下了，要人处理（不会自己再试）：%s" % (key, e.zh))
        except NeedsPerson as e:
            n.fails += 1
            n.blocked = (e.en, e.zh)
            self.prompts[key] = (e.en, e.zh)
            n.retry_at = time.time() + e.retry_s
            self.event("[%s] needs a person: %s" % (key, e.en), "[%s] 要人处理：%s" % (key, e.zh))
        except ActionFailed as e:
            n.fails += 1
            n.retry_at = time.time() + (e.retry_s if e.retry_s is not None else min(60.0, 2.0 * 2 ** min(n.fails, 5)))
            self.event("[%s] did not work (%d): %s; again in %.0f s" % (key, n.fails, e.en, n.retry_at - time.time()),
                       "[%s] 没成（第 %d 次）：%s；%.0f 秒后再来" % (key, n.fails, e.zh, n.retry_at - time.time()))
        except Exception as e:      # a bug must not end the whole thing
            n.fails += 1
            n.retry_at = time.time() + min(60.0, 2.0 * 2 ** min(n.fails, 5))
            self.event("[%s] error: %r" % (key, e), "[%s] 出错：%r" % (key, e))
        finally:
            self.action_text.pop(key, None)

    def steer(self, now):
        """Start what is missing and may be started; stop waiting for what can no longer happen."""
        for key, n in self.nodes.items():
            running = n.task is not None and not n.task.done()
            ready = all(self.nodes[k].ok for k in self.needs[key])
            if running and (not ready or self.hands_off(key)):
                n.task.cancel()
                continue
            if n.latch is not None and not running:
                try:
                    cleared = bool(n.latch())
                except Exception:
                    cleared = False
                if not cleared:
                    continue
                n.latch, n.retry_at, n.blocked = None, 0.0, None
                self.prompts.pop(key, None)
                self.event("[%s] what it waited for has been done: trying again" % key, "[%s] 要人处理的已经处理了：再试" % key)
            if n.ok or running or not ready or self.hands_off(key) or now < n.retry_at:
                continue
            if not self.go:
                continue
            n.task = asyncio.ensure_future(self.run_node(key))

    def stop_asked(self):
        """'autopilot.py stop' wants this run to end (see end_running)."""
        path = getattr(self, "stop_path", None)
        try:
            return bool(path) and os.path.exists(path)
        except OSError:
            return False

    async def supervise(self):
        while not self.quit:
            t = time.monotonic()
            if self.stop_asked():
                self.event("ending: 'autopilot.py stop' asked for it", "结束：autopilot.py stop 要求结束")
                self.write_status()
                return 0
            try:
                await self.look_once()
                now = time.time()
                self.evaluate(now)
                self.watch_hands(now)
                if self.ended is not None:
                    return await self.end_by_itself()
                self.steer(now)
                if self.args.exit_at and all(n.ok for n in self.nodes.values() if self.stage_index(n.stage) <= self.stage_index(self.args.exit_at)):
                    self.event("reached '%s': ending as asked (--exit-at)" % self.args.exit_at, "到了“%s”：按 --exit-at 结束" % self.args.exit_at)
                    self.write_status()
                    return 0
            except Exception as e:
                import traceback
                where = traceback.format_exc().strip().splitlines()[-3:]
                if repr(e) != self.last_error:          # each new error once in the log, with where it happened
                    self.last_error = repr(e)
                    self.event("supervisor error: %r at %s" % (e, " / ".join(w.strip() for w in where)), "监控出错：%r，在 %s" % (e, " / ".join(w.strip() for w in where)))
            await asyncio.sleep(max(0.01, TICK_S - (time.monotonic() - t)))
        return 0

    async def end_by_itself(self):
        """Somebody stopped a robot (watch_hands, operator_stop): nothing that would push it goes on, nothing is
        started again, the other robot goes on as it is; the run ends (exit code 4)."""
        code, en, zh = self.ended
        for n in self.nodes.values():
            if n.task is not None and not n.task.done():
                n.task.cancel()
        for r in self.robots:                      # the search and the pupil alignment push the deputy: stopped
            await self.let_go(r, stop_tracking=False)
        for h in self.hands.values():
            h.off = False
        en += ". Whoever stopped it wanted it to stop: this run has ended, the other robot goes on as it is. Track starts again."
        zh += "。停它的人想让它停：这次自动驾驶到此结束，另一台照旧。要接着做，再按 Track。"
        self.ended = (code, en, zh)
        self.prompts.clear()
        self.prompts["ended"] = (en, zh)
        self.event("ENDED: " + en, "结束：" + zh)
        self.write_status()
        return code

    @staticmethod
    def stage_index(stage):
        return [s for s, _, _ in STAGES].index(stage)

    # ================================================================== what the page shows
    def status(self):
        now = time.time()
        stages = []
        first_missing = None
        for stage, en, zh in STAGES:
            ns = [n for n in self.nodes.values() if n.stage == stage]
            ok = all(n.ok for n in ns)
            bad = [n for n in ns if not n.ok]
            if not ok and first_missing is None:
                first_missing = stage
            stages.append({"key": stage, "en": en, "zh": zh, "ok": ok, "first_ok_s": self.time_to.get(stage),
                           "blocked": any(n.blocked for n in bad), "busy": any(n.task is not None and not n.task.done() for n in bad),
                           "text_en": "; ".join(n.text_en for n in (bad or ns)), "text_zh": "；".join(n.text_zh for n in (bad or ns))})
        prompts = [{"node": k, "en": v[0], "zh": v[1]} for k, v in self.prompts.items()]
        hands = {r: {"off": h.off, "since": h.since if h.off else None, "why_en": h.why_en if h.off else "", "why_zh": h.why_zh if h.off else "",
                     "still_s": round(now - h.last_motion, 1) if h.off else None, "quiet_s": self.args.quiet} for r, h in self.hands.items()}
        for r, h in self.hands.items():
            if h.off:
                prompts.insert(0, {"node": "hands:" + r,
                                   "en": "%s is in somebody else's hands: %s. Nothing is sent to it; it carries on %.0f s after the robot has stopped moving (still for %.0f s now)." % (
                                       r, h.why_en, self.args.quiet, now - h.last_motion),
                                   "zh": "%s 在人工操作中：%s。程序不给它发任何命令；它静止 %.0f 秒后自动接着做（已经静止 %.0f 秒）。" % (
                                       r, h.why_zh, self.args.quiet, now - h.last_motion)})
        doing = [{"node": k, "en": v[0], "zh": v[1], "since": v[2]} for k, v in self.action_text.items()]
        return {"version": 1, "t": now, "pid": os.getpid(), "started": self.t0, "go": self.go,
                "target": {"ra": self.target[0], "dec": self.target[1], "name": self.target[2]} if self.target else None,
                "deputy": self.deputy, "stage": first_missing or "done", "stages": stages, "prompts": prompts, "doing": doing,
                "hands": hands, "in_fibre": self.in_fibre_since is not None, "in_fibre_since": self.in_fibre_since,
                "ended": {"code": self.ended[0], "en": self.ended[1], "zh": self.ended[2]} if self.ended else None,
                "time_to": self.time_to, "events": list(self.events)[-30:],
                "io": self.bus.stats.as_dict(), "cpu_s": round(time.process_time(), 2)}

    def write_status(self):
        path = self.args.status
        if not path:
            return
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.status(), f, ensure_ascii=False)
            os.replace(path + ".tmp", path)
        except OSError:
            pass

    async def status_writer(self):
        while not self.quit:
            self.write_status()
            await asyncio.sleep(0.5)

    # ================================================================== run, preview, stop
    async def run(self):
        self.event("autopilot for %s (RA %.4f, Dec %.4f), deputy %s%s" % (
            self.target[2], self.target[0], self.target[1], self.deputy, "" if self.go else " - PREVIEW, nothing is sent"),
            "自动驾驶：%s（RA %.4f，Dec %.4f），副镜 %s%s" % (self.target[2], self.target[0], self.target[1], self.deputy,
                                                     "" if self.go else "——预览，什么都不发"))
        writer = asyncio.ensure_future(self.status_writer())
        try:
            if not self.go:
                await self.look_once()
                await asyncio.sleep(0.6)
                await self.look_once()
                self.evaluate(time.time())
                for key, n in self.nodes.items():
                    print("[%s] %-14s %s" % ("好" if n.ok else "没", key, n.text_zh), flush=True)
                print("这是预览，什么都没动。加 --go 才会做（机器人会动，要有人在旁边，能马上断电机电源）。", flush=True)
                return 0
            return await self.supervise()
        finally:
            writer.cancel()
            self.write_status()

    async def stop_all(self):
        """The last step first, so that nothing pushes a robot that has just been stopped. Both robots at once."""
        d = self.deputy
        self.event("stopping: search and holding, fine lock, pupil alignment, tracking of both", "停下：搜索和粗锁、细锁、光瞳对准、两台的跟踪")
        r = await self.ask("fs", "FS.stop", 5.0)
        self.event("search: %s" % r, "搜索：%s" % r)
        t = await self.ask_js("fi", "FI.tiptilt_status")
        if t.get("flag"):
            self.event("fine lock: %s" % await self.ask("fi", "FI.enable_tiptiltservo 0", SLOW_S), "细锁：%s" % await self.ask("fi", "FI.tiptilt_status"))
        bad = []
        for command in ["stop_CMalign %s" % d, "stop_range %s" % d] + ["stop_STprocess %s" % n for n in self.robots]:
            try:
                await self.fsm(command)
            except ActionFailed as e:
                bad.append(e.zh)

        async def standing(name):
            a = await self.ask_js("rc:" + name, "RC.status")
            await asyncio.sleep(1.0)
            b = await self.ask_js("rc:" + name, "RC.status")
            if "delta_motors" not in a or "delta_motors" not in b:
                return False
            moved = max(abs(p - q) for p, q in zip(a["delta_motors"], b["delta_motors"]))
            return b.get("gss_state") != "ROBOT_TRACK" and moved < 20

        async def one(name):
            for attempt in range(3):
                if await standing(name):
                    self.event("%s stands" % name, "%s 停住了" % name)
                    return
                await self.ask("rc:" + name, "RC.stop")
                await self.ask("rc:" + name, "RC.set_st 0")
            bad.append("%s 没有确认停下，去断电机电源" % name)
        await asyncio.gather(*[one(n) for n in self.robots])
        await self.ask("cm", "CM.enableLEDs 0")
        for text in bad:
            self.event("!" + text, "！" + text)
        return 1 if bad else 0


def parse_target(text, name):
    m = re.fullmatch(r"\s*([-+\d.]+)\s*,\s*([-+\d.]+)\s*", text or "")
    if m:
        return float(m.group(1)) % 360.0, float(m.group(2)), (name or "").strip() or "RA %s Dec %s" % m.groups()
    sys.path.insert(0, os.path.join(HERE, "..", "..", "gui", "classes"))
    import simbad_mirror
    table, _ = simbad_mirror.run(lambda simbad: simbad.query_object(text))
    if table is None or len(table) == 0:
        raise SystemExit("SIMBAD has no '%s'" % text)
    low = {c.lower(): c for c in table.colnames}
    ra, dec = table[low["ra"]][0], table[low["dec"]][0]
    if not isinstance(ra, (int, float)) and " " in str(ra):
        from astropy.coordinates import SkyCoord
        p = SkyCoord(str(ra), str(dec), unit=("hourangle", "deg"))
        ra, dec = p.ra.deg, p.dec.deg
    return float(ra), float(dec), name or text


def main(argv=None):
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="From a chosen star to its light in the fibre, by itself")
    p.add_argument("--deputy", default="Sinistra", choices=["Sinistra", "Dextra"])
    sub = p.add_subparsers(dest="command", required=True)
    q = sub.add_parser("run")
    q.add_argument("--target", required=True, help="RA,DEC in degrees, or a star name (SIMBAD)")
    q.add_argument("--name", help="the star's name, kept in the target server")
    q.add_argument("--go", action="store_true", help="really do it: the robots move")
    q.add_argument("--exit-at", choices=[s for s, _, _ in STAGES], help="end (exit code 0) once this stage is reached")
    q.add_argument("--status", help="write the state here (JSON) twice a second")
    q.add_argument("--quiet", type=float, default=8.0, help="a robot moved by hand: carry on after it has been still this long (s)")
    q.add_argument("--max-turn", type=float, default=45.0)
    q.add_argument("--rings", default="4,8,13")
    q.add_argument("--exposure", type=float, default=20.0, help="FI camera, ms")
    q.add_argument("--gain", type=float, default=24.0)
    q.add_argument("--science-exposure", type=float, default=0.0)
    sub.add_parser("stop")
    args = p.parse_args(argv)
    for k, v in (("exit_at", None), ("status", None), ("quiet", 8.0), ("max_turn", 45.0), ("rings", "4,8,13"),
                 ("exposure", 20.0), ("gain", 24.0), ("science_exposure", 0.0), ("go", False)):
        if not hasattr(args, k):
            setattr(args, k, v)
    setup = load_setup()
    ap = Autopilot(setup, args)
    if os.name == "nt":
        signal.signal(signal.SIGBREAK, lambda *_: os._exit(130)) if hasattr(signal, "SIGBREAK") else None
    lock = None
    try:
        if args.command == "stop":
            if not end_running(setup, ap.event):
                ap.event("!the running autopilot could not be ended: the robots are stopped anyway, but it may start them again",
                         "！在运行的自动驾驶结束不了：照样停机器人，但它可能又把它们开起来")
            return asyncio.run(ap.stop_all())
        ap.target = parse_target(args.target, args.name)
        if args.go:
            lock_path, pid_path, ap.stop_path = run_files(setup)
            lock = RunLock(lock_path)
            if not lock.take():
                lock = None
                ap.event("another autopilot already runs for this Pyxis (pid %s): nothing done. 'autopilot.py stop' ends it." % read_pid(pid_path),
                         "这台 Pyxis 已经有一个自动驾驶在跑（pid %s）：什么都没做。要结束它：autopilot.py stop" % read_pid(pid_path))
                return 3
            with open(pid_path, "w") as f:
                f.write(str(os.getpid()))
            try:
                os.remove(ap.stop_path)     # left over from a stop that could not tidy up
            except OSError:
                pass
        return asyncio.run(ap.run())
    except KeyboardInterrupt:
        ap.event("interrupted: the robots are not stopped by this; use 'autopilot.py stop'", "被打断。机器人不会因此停下；要停下，运行 autopilot.py stop")
        return 130
    finally:
        ap.bus.close()
        if lock is not None:
            lock.free()


if __name__ == "__main__":
    sys.exit(main())
