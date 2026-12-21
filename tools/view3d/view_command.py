"""The command program of the 3-D view (plan 10): the only part of the view that can make robots move. It knows three
actions, nothing else:

    POST /track    {"token", "ra", "dec", "name"}  start  tools/night/star_to_fibre.py run --target RA,DEC --name NAME
                                                          --go --progress FILE   (the whole chain, 2026-12-18: it
                                                   levels, slews and tracks; waits, tracking, until people have put
                                                   the deputy where Navis's camera sees its LEDs; aligns, searches,
                                                   locks, and finds the fibre)
    POST /stop     {"token"[, "robot"]}            end that program and run  star_to_fibre.py stop  (a normal stop,
                                                   not the emergency stop); with "robot" (2026-12-20: Navis or the
                                                   deputy)  star_to_fibre.py stop --robot NAME: only that robot (the
                                                   run is ended all the same, and the search and fine lock stop)
    POST /jog      {"token", "id", "robot",        2026-12-20: move the deputy along X, Y or Z while the button is held
                    "axis", "dir", "speed"}        (the Robots panel). The first request with an id starts, the same
                                                   id again keeps it going (every 0.2 s from the page)
    POST /jog_stop {"token"[, "id"]}               let go: zero velocity (without id: whatever jog is on)
    POST /status   {"token"}                       what it is doing; the last lines of its log; its progress file
                                                   (which step, and what it waits for); the jog; the two switches
    POST /switch   {"token", "name", "on"          2026-12-21: the two safety switches, "tracking" (the Track button)
                    [, "confirmed"]}               and "jog" (the X/Y/Z jog), switched in the window (Robots panel).
                                                   On needs "confirmed": true (the page asks first); off never waits.
    POST /limits   {"token", "robot",              2026-12-21: the baseline limits of a deputy (its board): the state
                    "min_m", "max_m"}              machine's set_baseline_limits. The jog keeps to them: it stops where
                                                   the deputy leaves them, and outside them only goes back.

Track and Stop send no robot command themselves: star_to_fibre.py does. The jog is the one thing this program sends to
a robot itself, straight to its robot control, and only what links.JOG_COMMANDS allows: RC.status, RC.get_movement,
RC.stop, and a translation along X, Y or Z of at most 5 mm/s with RC.track (a robot in the closed loop goes on
tracking, as the GUI's buttons since 2026-12-18) or RC.translate (one that does not track); the GUI's commands to let
go. The jog switch must be on (see below); it is not asked for Stop, and Stop never waits for anything but itself. The
robot controller has no time-out of its own: a velocity stays until the next command. So this program lets go for the
page: no keep-alive for hold_timeout_s (1 s), or held for max_hold_s (20 s), or an emergency stop, Stop or Track, or
this program closing (the launcher asks it to before it closes the window): zero velocity. Before it sends the zero it
reads RC.status: a robot that is no longer in the state the jog began in (somebody stopped it, it was lifted, the
state machine took it over) gets nothing, so that a stopped robot is never set tracking again. A jog is refused while
the robot levels or turns to its star, does not track nor translate, does not answer, while its pupil alignment or a
move to a set distance runs (they set its velocities on every step), while the panel is not running or its emergency
stop is pressed, while Track or Stop is under way, and upwards from z_top_mm (40 mm, as the GUI).

Before starting a run, the state program's checks are made again (GET /api/check of view_state.py) and must all
pass; the tracking switch must be on, also at the last look just before starting. One action at a time:
a second Track while one is being prepared or runs is refused; Stop pressed while a Track is being prepared (for
instance while the old star is being stopped) means it is not started; if the old star's stop cannot confirm that the
robots stand, nothing new is started. Just before starting, with the action still held, the emergency stop is read
again: pressed since the request came in (even if already finished) means not started. star_to_fibre.py runs under
track_guard.py, outside the launcher's job (closing the window does not end a run halfway); the guard reads the panel
itself and ends it on an emergency stop; this program, started again, finds the guard by logs/view_command_run.json (a
simulated Pyxis: a file of its own, links.run_file). Every 0.2 s this program also reads the panel's status file
itself: an emergency stop ends the run and the jog at once (that alone does not stop the robots: the panel's emergency
stop does). Requests must carry the token given at start (environment PYXIS_VIEW_TOKEN, also in the page) and come
from the page's own origin; only 127.0.0.1. Every request, check and result goes into logs/view_command_<date>.log;
the run's output into logs/track_<time>.txt.

The two safety switches (2026-12-21, Shan: no more editing the config to switch them): this program holds them, in
memory only. Every start of this program begins from allow_tracking and allow_jog of the config (false: off; --fake:
on, as before), so closing and opening the view switches them off again. The page switches them with POST /switch,
on only after its own confirmation dialog; off at once. Off for the jog lets go of a jog going on (zero velocity);
off for tracking refuses every new Track, and one being prepared is not started, but a run already going on is not
ended (Stop does that). They are also sent to the state program (POST /api/switches, every second and at once on a
change) so that the card shows the same: it takes them from a command program of its own mode only.

    python view_command.py                    the robots (refuses Track and the jog until they are switched on in the
                                              window; Stop always)
    python view_command.py --fake PORT_SETUP  the simulated robots of the tests (PYXIS_NIGHT_OVERRIDE must point every
                                              server at 127.0.0.1; never in a replay)
"""
import argparse
import atexit
import collections
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import links  # noqa: E402
import procs  # noqa: E402

ESTOP_ACTIVE = ("stopping", "holding", "failed")
# the two safety switches (2026-12-21): what is said while one is off
TRACKING_OFF = "Tracking from this window is off: switch it on in the Robots panel"
JOG_OFF = "Jog from this window is off: switch it on in the Robots panel"
SWITCHES = ("tracking", "jog")


def progress_path(log_path):
    """The progress file star_to_fibre.py writes for a run (--progress), beside the run's log."""
    return os.path.splitext(log_path)[0] + "_progress.json"


def jog_settings(cfg):
    """The [jog] section of the config, made safe: never Navis, only active robots, only speeds above 0 and at most
    links.HARD_MAX_MM_S written with one decimal (as the allow-list takes them), and time-outs within reason."""
    j = cfg.get("jog") or {}
    act = links.active(cfg)
    robots = [r for r in j.get("robots", ["Sinistra"]) if r != "Navis" and r in act]

    def one_decimal(v):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return v if 0.0 < v <= links.HARD_MAX_MM_S and re.fullmatch(r"\d\.\d", str(v)) else None
    speeds = sorted({v for v in (one_decimal(x) for x in j.get("speeds_mm_s", [1.0, 3.0, 5.0])) if v is not None})
    default = one_decimal(j.get("default_mm_s", 3.0))
    if default not in speeds:
        default = 3.0 if 3.0 in speeds else (speeds[0] if speeds else None)
    z_max = one_decimal(j.get("z_max_mm_s", 3.0)) or (speeds[0] if speeds else 1.0)

    def within(key, value, low, high):
        try:
            return min(high, max(low, float(j.get(key, value))))
        except (TypeError, ValueError):
            return value
    return {"robots": robots, "speeds": speeds, "default": default, "z_max": z_max,
            "z_top": within("z_top_mm", 40.0, 0.0, 40.0),          # never higher than the GUI's 40 mm
            "hold_timeout": within("hold_timeout_s", 1.0, 0.5, 2.0),
            "max_hold": within("max_hold_s", 20.0, 1.0, 60.0)}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


FENCE_SLACK_MM = 3.0     # 2026-12-21: a jog that starts outside the baseline limits may go this much further out,
FENCE_CREEP_MM = 10.0    # and all of them together this much beyond the least it has been outside since it went out
FENCE_NOISE_MM = 1.5     # beyond that: only better, within the scatter of the distance


class Jog(object):
    """The X, Y, Z jog of the Robots panel (2026-12-20), the one thing this program sends to a robot itself.

    One thread (the worker) owns the connections to the robot controls and does everything that talks to a robot:
    the checks and the command at the start, the watch while it is held, the zero at the end. The requests from the page
    are put in its queue and answered when it is done (start, end) or at once (keep-alive). A jog is ended (end())
    by the page letting go (/jog_stop), no keep-alive for hold_timeout_s, max_hold_s, the robot's state changing, the
    top for Z upwards, an emergency stop, Stop, Track, or this program closing."""

    def __init__(self, cmd):
        self.cmd = cmd
        self.set = jog_settings(cmd.cfg)
        self.lk = threading.Lock()           # guards live, last, ended
        self.q = queue.Queue()
        self.live = None                     # the jog going on: {"id", "robot", "axis", "dir", "speed", "v", "how", ...}
        self.last = None                     # how the last one ended: {"t", "robot", "why", "note"}
        self.ended = collections.OrderedDict()   # id -> why it ended (or was let go before it began): the last 200
        self.links = {}                      # robot -> links.Link: the worker's only
        self.addr, self.cfg_why = {}, None       # cfg_why: why no jog whatever the switch says
        try:
            setup = links.Setup(cmd.cfg, port_setup=cmd.args.fake, require_local=bool(cmd.args.fake))
            self.addr = {r: setup.addr[r + ".RC"] for r in self.set["robots"] if r + ".RC" in setup.addr}
        except Exception as ex:
            cmd.log("jog: the robots' addresses cannot be read (%r)" % ex)
            self.cfg_why = "No jog: the addresses of the robots cannot be read"
        if not self.cfg_why and (not self.addr or not self.set["speeds"]):
            self.cfg_why = "No jog: no robot or no speed for it in the config"
        self.state_url = "%s/api/frame" % cmd.origin
        self.fence = {}                      # 2026-12-21: robot -> {"best": mm, "way": (axis, dir)} while it is outside
                                             # its baseline limits: the least it has been outside, the way that took it out
        threading.Thread(target=self._worker, daemon=True, name="jog").start()

    # ------------------------------------------------------------------ for the page and the other actions
    @property
    def why_off(self):
        """Why the jog cannot be used now, or None: the switch first (2026-12-21: switched in the window), then the
        config."""
        if not self.cmd.switch_on("jog"):
            return JOG_OFF
        return self.cfg_why

    def allowed(self):
        return self.why_off is None

    def status(self):
        with self.lk:
            live = None if self.live is None else {k: self.live[k] for k in ("id", "robot", "axis", "dir", "speed", "how", "since")}
            last = dict(self.last) if self.last else None
        return {"allowed": self.allowed(), "why_off": self.why_off, "robots": list(self.addr), "speeds": self.set["speeds"],
                "default": self.set["default"], "z_max": self.set["z_max"], "z_top": self.set["z_top"], "live": live, "last": last}

    def bad(self, b):
        """None if the parameters of a /jog are good, else why not (for the log)."""
        if b.get("robot") not in self.set["robots"]:
            return "robot %r" % b.get("robot")
        if b.get("axis") not in ("x", "y", "z"):
            return "axis %r" % b.get("axis")
        if b.get("dir") not in (1, -1):
            return "dir %r" % b.get("dir")
        if _num(b.get("speed")) not in self.set["speeds"] or isinstance(b.get("speed"), bool):
            return "speed %r" % b.get("speed")
        if not isinstance(b.get("id"), str) or not 8 <= len(b["id"]) <= 64:
            return "id"
        return None

    def press(self, b):
        """POST /jog: the first request with an id starts, the next ones keep it going."""
        jid = b["id"]
        with self.lk:
            if self.live is not None and self.live["id"] == jid:
                self.live["t_keep"] = time.monotonic()
                return {"ok": True, "message": "Moving", "how": self.live["how"]}
            if jid in self.ended:
                return {"ok": False, "message": self.ended[jid]}
        if self.why_off:                       # before any request to a robot
            return {"ok": False, "message": self.why_off}
        return self._ask("start", dict(b, speed=_num(b["speed"])), 3.0)

    def release(self, jid=None, why="Released", wait=3.0):
        """POST /jog_stop, and Stop, Track, the emergency stop, closing: end the jog with this id (none: any) and wait
        until the zero has been sent (at most `wait` s). An id that has not begun is noted: it never begins."""
        with self.lk:
            if jid is not None:
                if jid not in self.ended:
                    self.ended[jid] = why
                    while len(self.ended) > 200:
                        self.ended.popitem(last=False)
                if self.live is None or self.live["id"] != jid:
                    return {"ok": True, "message": why}
            elif self.live is None:
                return {"ok": True, "message": why}
        return self._ask("end", {"id": jid, "why": why}, wait)

    def end(self, why, wait=2.0):
        return self.release(None, why, wait)

    def _ask(self, kind, what, wait):
        item = {"kind": kind, "what": what, "done": threading.Event(), "answer": None, "gave_up": False}
        self.q.put(item)
        if not item["done"].wait(wait):
            item["gave_up"] = True
            if kind == "start":
                return {"ok": False, "message": "%s's robot control does not answer" % what["robot"]}
            return {"ok": False, "message": "not confirmed yet"}
        return item["answer"]

    # ------------------------------------------------------------------ the worker
    def _link(self, robot):
        if robot not in self.links:
            self.links[robot] = links.Link(self.addr[robot], links.JOG_COMMANDS)
        return self.links[robot]

    def _send(self, robot, command, timeout=1.0):
        """The reply as text, or None; every command that moves or stops goes into the log."""
        try:
            r = self._link(robot).ask(command, timeout=timeout)
        except links.NotAllowed:
            self.cmd.log("jog: %s refused by the allow-list (not sent): %s" % (robot, command))
            return None
        if not command.startswith(("RC.status", "RC.get_movement")):
            self.cmd.log("jog: sent %s to %s: %s" % (command, robot, "no reply" if r is None else r.strip()[:60]))
        return r

    def _rc(self, robot, timeout=1.0):
        return links.as_json(self._send(robot, "RC.status", timeout))

    @staticmethod
    def _state(st):
        return (st.get("loop_status"), st.get("st_status")) if st else None

    def _height(self, robot):
        m = links.as_json(self._send(robot, "RC.get_movement"))
        z = _num((m or {}).get("z"))
        return None if z is None else round(-z, 1)      # "mm from bottom", to 0.1 mm as the GUI shows and compares it

    def _frame(self, timeout=1.0):
        """align and range_moving from the state program's frame; None if it does not answer (then not refused)."""
        try:
            return json.loads(urllib.request.urlopen(self.state_url, timeout=timeout).read())
        except Exception:
            return None

    @staticmethod
    def _beyond(f, robot):
        """2026-12-21: (mm outside the baseline limits, distance mm, (min, max)) from the state program's frame; None
        when not known (no frame, no limits from the state machine, or the LEDs not updating: then nothing is held back).
        The limits are the state machine's (gui/fsm.py set_baseline_limits): the deputy's board."""
        b = ((f or {}).get("baseline") or {}).get(robot)
        d = ((f or {}).get("align") or {}).get(robot, {}).get("d_mm")
        if not b or d is None:
            return None
        lo, hi = b["min_mm"], b["max_mm"]
        return max(0.0, lo - d, d - hi), d, (lo, hi)

    @staticmethod
    def _beyond_text(robot, d, lim):
        return "%s is %.2f m from Navis: %s its baseline limits (%.2f-%.2f m, its board)" % (
            robot, d / 1000.0, "closer than" if d < lim[0] else "further than", lim[0] / 1000.0, lim[1] / 1000.0)

    def _worker(self):
        t_watch = 0.0
        while True:
            try:
                item = self.q.get(timeout=0.05)
            except queue.Empty:
                item = None
            if item is not None:
                try:
                    if item["kind"] == "start":
                        item["answer"] = self._start(item)
                    else:
                        item["answer"] = self._end(item["what"]["id"], item["what"]["why"])
                except Exception as ex:                  # never leave a jog on because of a bug here
                    self.cmd.log("jog: %s failed: %r" % (item["kind"], ex))
                    item["answer"] = {"ok": False, "message": "refused"}
                    if self.live is not None:
                        self._end(None, "refused")
                item["done"].set()
            if self.live is not None and time.monotonic() - t_watch >= 0.5:
                t_watch = time.monotonic()
                try:
                    self._watch()
                except Exception as ex:
                    self.cmd.log("jog: watch failed: %r" % ex)
                    self._end(None, "refused")
            elif self.live is not None:
                self._watch_times()

    def _refuse(self, b, why):
        self.cmd.log("jog %s %s%s refused: %s" % (b["robot"], "+" if b["dir"] > 0 else "-", b["axis"].upper(), why))
        return {"ok": False, "message": why}

    def _start(self, item):
        b = item["what"]
        r = b["robot"]
        # in the order of the plan (5.3); the first that fails is the answer, and nothing is sent
        with self.lk:
            if b["id"] in self.ended:
                return self._refuse(b, self.ended[b["id"]])
            if self.live is not None:
                return self._refuse(b, "Another jog is still on")
        if self.why_off:                          # switched off since the request came in
            return self._refuse(b, self.why_off)
        if self.cmd.busy_calls or self.cmd.preparing is not None:
            return self._refuse(b, "Another command from this window is still running")
        _, active, fresh = self.cmd._estop()
        if active or not fresh:
            return self._refuse(b, "Emergency stop pressed" if active else "The panel is not running")
        st = self._rc(r)
        if not st:
            return self._refuse(b, "%s's robot control does not answer" % r)
        loop, sts = self._state(st)
        if st.get("link", "ok") != "ok":
            return self._refuse(b, "%s: the link to its motor board is not ok" % r)
        if loop == 4 and sts == 3:
            how = "track"
        elif loop == 2:
            how = "translate"
        elif loop == 4 and sts in (1, 2):
            return self._refuse(b, "%s is levelling or turning to its star: wait until it tracks" % r)
        elif loop == 4:
            return self._refuse(b, "%s is in ROBOT_TRACK but not in the closed loop" % r)
        elif loop == 1:
            return self._refuse(b, "%s's control loop is idle: Track starts it" % r)
        else:
            return self._refuse(b, "%s is in %s: it cannot be jogged now" % (r, st.get("gss_state") or "state %s" % loop))
        f = self._frame()
        if f is not None:
            a = (f.get("align") or {}).get(r) or {}
            if a.get("on"):
                return self._refuse(b, "Pupil alignment is moving %s" % r)
            if a.get("range_moving"):
                return self._refuse(b, "%s is being moved to a distance" % r)
        # 2026-12-21: outside its baseline limits, only a jog the other way than the one that took it there
        out0 = 0.0
        beyond = self._beyond(f, r)
        if beyond is not None and beyond[0] <= 0:
            self.fence.pop(r, None)
        elif beyond is not None:
            fence = self.fence.setdefault(r, {"best": beyond[0], "way": None})
            fence["best"] = min(fence["best"], beyond[0])
            out0 = beyond[0]
            if fence["way"] == (b["axis"], b["dir"]):
                return self._refuse(b, self._beyond_text(r, beyond[1], beyond[2]) + ": jog it the other way")
        if b["axis"] == "z" and b["dir"] > 0:
            h = self._height(r)
            if h is None:
                return self._refuse(b, "%s does not say how high it is" % r)
            if h >= self.set["z_top"]:
                return self._refuse(b, "%s is at the top (%.0f mm)" % (r, self.set["z_top"]))
        speed = min(b["speed"], self.set["z_max"]) if b["axis"] == "z" else b["speed"]
        v = b["dir"] * speed
        fields = ["1", "0", "0", "0", "0", "0", "0", "0"]
        fields["xyz".index(b["axis"]) + 1] = str(float(v))
        command = "RC.%s %s" % (how, ",".join(fields))
        with self.lk:                         # let go, or given up, while it was being checked: it never begins
            if b["id"] in self.ended or item["gave_up"]:
                return self._refuse(b, self.ended.get(b["id"], "Released"))
            now = time.monotonic()
            self.live = {"id": b["id"], "robot": r, "axis": b["axis"], "dir": b["dir"], "speed": speed, "v": v, "how": how,
                         "since": time.time(), "t0": now, "t_keep": now, "state": (loop, sts), "missed": 0, "out0": out0}
        self.cmd.log("jog %s %s%s at %.1f mm/s (%s) for the page" % (r, "+" if v > 0 else "-", b["axis"].upper(), speed, how))
        if self._send(r, command) is None:
            # not known whether it got there: let go at once, as after a release
            self._end(None, "%s's robot control did not answer the jog command" % r)
            return {"ok": False, "message": "%s's robot control did not answer the jog command" % r}
        return {"ok": True, "message": "Moving", "how": how}

    def _watch_times(self):
        live = self.live
        now = time.monotonic()
        if not self.cmd.switch_on("jog"):        # switched off while it began (set_switch ends one already going on)
            self._end(None, "Jog switched off")
        elif now - live["t_keep"] > self.set["hold_timeout"]:
            self._end(None, "no keep-alive from the page for %g s" % self.set["hold_timeout"])
        elif now - live["t0"] > self.set["max_hold"]:
            self._end(None, "held for %g s: press again" % self.set["max_hold"])

    def _watch(self):
        """Every 0.5 s while a jog goes on: the times, the robot's state, and the height when Z goes up."""
        self._watch_times()
        live = self.live
        if live is None:
            return
        r = live["robot"]
        st = self._rc(r, timeout=0.4)
        if not st:
            live["missed"] += 1
            if live["missed"] >= 2:
                self._end(None, "%s's robot control does not answer" % r)
            return
        live["missed"] = 0
        if self._state(st) != live["state"]:
            gone = "%s stopped tracking" % r if live["how"] == "track" else "%s's state changed" % r
            self._end(None, gone, st)
            return
        if live["axis"] == "z" and live["v"] > 0:
            h = self._height(r)
            if h is None:
                self._end(None, "%s does not say how high it is" % r)
            elif h >= self.set["z_top"]:
                self._end(None, "%s is at the top (%.0f mm)" % (r, self.set["z_top"]))
                return
        # 2026-12-21: the baseline limits. Started inside, it stops where it goes out. Started outside, where it goes
        # FENCE_SLACK_MM further out than it was, and never more than FENCE_CREEP_MM (+ slack) beyond the least it has
        # been outside since it went out, so that jogging one way and another does not walk it off step by step; beyond
        # that already, it may only get better (FENCE_NOISE_MM: the scatter of the distance). The way that took it out
        # (axis and sign) is refused until it is back inside.
        beyond = self._beyond(self._frame(0.3), r)
        if beyond is not None and beyond[0] <= 0:
            self.fence.pop(r, None)
        elif beyond is not None:
            fence = self.fence.setdefault(r, {"best": beyond[0], "way": None})
            fence["best"] = min(fence["best"], beyond[0])
            o = live["out0"]
            limit = 0.0 if o <= 0 else min(o + FENCE_SLACK_MM, max(fence["best"] + FENCE_CREEP_MM + FENCE_SLACK_MM, o + FENCE_NOISE_MM))
            if beyond[0] > limit:
                fence["way"] = (live["axis"], live["dir"])
                self._end(None, self._beyond_text(r, beyond[1], beyond[2]))

    def _end(self, jid, why, st=None):
        """Let go: read RC.status (up to 3 tries in about 1 s), then send the zero that fits the way the jog began, but
        only while the robot is still in the state it began in; else nothing (somebody or something else has its
        velocities now). No answer at all: the zero all the same, and say that it could not be confirmed."""
        with self.lk:
            live = self.live
            if live is None or (jid is not None and live["id"] != jid):
                return {"ok": True, "message": why}
        r, how = live["robot"], live["how"]
        sent, note = [], ""
        if st is None:
            for _ in range(3):
                st = self._rc(r, timeout=0.33)
                if st:
                    break
        now = self._state(st) if st else None
        if now is not None and now != live["state"]:
            pass                              # somebody or something else has its velocities now: nothing
        elif how == "track":
            self._send(r, "RC.track 1,0,0,0,0,0,0,0")
            sent.append("RC.track 1,0,0,0,0,0,0,0")
            after = self._state(self._rc(r))
            if after is not None and after[0] == 4 and after[1] == 0:
                # a stop came in between the status and the zero (or the status did not answer): tracking without
                # the closed loop is nobody's wish; stop it again
                self._send(r, "RC.stop")
                sent.append("RC.stop")
        else:
            for c in ("RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"):
                self._send(r, c)
                sent.append(c)
        if now is None:
            note = "Could not confirm that %s stopped: look at it" % r
        with self.lk:
            self.live = None
            self.ended[live["id"]] = why
            while len(self.ended) > 200:
                self.ended.popitem(last=False)
            self.last = {"t": time.time(), "robot": r, "why": why, "note": note, "sent": sent}
        self.cmd.log("jog %s ended after %.1f s: %s; sent %s%s" % (r, time.monotonic() - live["t0"], why,
                                                                   ", ".join(sent) or "nothing", ("; " + note) if note else ""))
        return {"ok": True, "message": why}

    def close(self):
        """This program is closing: let go of a jog that goes on. If the worker cannot do it within 2 s, it is done
        from here with a new connection."""
        if self.live is None:
            return
        self.end("the command program is closing", 2.0)
        live = self.live
        if live is None:
            return
        try:                                  # as _end, with a connection of this thread's own
            link = links.Link(self.addr[live["robot"]], links.JOG_COMMANDS)
            now = self._state(links.as_json(link.ask("RC.status", timeout=1.0)))
            zero = []
            if now is None or now == live["state"]:
                zero = ["RC.track 1,0,0,0,0,0,0,0"] if live["how"] == "track" else ["RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"]
            for c in zero:
                link.ask(c, timeout=1.0)
            link.close()
            self.cmd.log("jog %s: closing, the worker did not answer: sent %s" % (live["robot"], ", ".join(zero) or "nothing"))
        except Exception as ex:
            self.cmd.log("jog: closing, could not send the zero: %r" % ex)


class Command:
    def __init__(self, args):
        self.args = args
        self.cfg = links.load_config(args.config)
        self.token = os.environ.get("PYXIS_VIEW_TOKEN", "")
        if len(self.token) < 16:
            raise SystemExit("PYXIS_VIEW_TOKEN is missing or too short: start the view with start_view.py")
        ports = self.cfg.get("ports", {})
        self.state_port = int(args.state_port or ports.get("state", 8770))
        self.origin = "http://127.0.0.1:%d" % self.state_port
        self.fake = bool(args.fake)
        if self.fake:
            o = json.loads(os.environ.get("PYXIS_NIGHT_OVERRIDE") or "{}")
            ips = {v.get("ip") for v in o.values() if isinstance(v, dict) and "ip" in v}
            if not o or ips != {"127.0.0.1"}:
                raise SystemExit("--fake: PYXIS_NIGHT_OVERRIDE must point every server at 127.0.0.1")
        self.repo = self.cfg["pyxis_repo"]
        self.tool = os.path.join(self.repo, "tools", "night", "star_to_fibre.py")
        if self.fake and os.environ.get("PYXIS_VIEW_TOOL"):            # tests only: a stand-in for star_to_fibre.py
            self.tool = os.environ["PYXIS_VIEW_TOOL"]
        self.python = self.cfg.get("python") or sys.executable
        if not os.path.exists(self.python):
            self.python = sys.executable
        self.panel_path = os.environ.get("PYXIS_VIEW_PANEL_STATUS") or self.cfg.get("panel_status")
        self.logs = os.path.join(HERE, "logs")
        os.makedirs(self.logs, exist_ok=True)
        self.lock = threading.Lock()         # guards self.child and self.run
        self.action = threading.Lock()       # one action at a time: a track being prepared, or a stop
        self.cancel = threading.Event()      # set by Stop and by an emergency stop: a track being prepared is not started
        self.preparing = None                # what a track being prepared is doing now
        self.child = None                    # the track_guard.py of the run (Popen, or procs.Running when found again)
        self.run = None                      # {"star", "started", "log", "exit", "why"}
        self.state_path = os.path.join(self.logs, links.run_file(args.fake))
        self.busy_calls = 0                  # Track and Stop under way (2026-12-20): no jog begins meanwhile
        # the two safety switches (2026-12-21): from the config at every start (false: off), then only from the window
        self.sw_lock = threading.Lock()
        self.switches = {"tracking": self.fake or bool(self.cfg.get("allow_tracking", False)),
                         "jog": self.fake or bool(self.cfg.get("allow_jog", False))}
        self.sw_changed = threading.Event()
        self.jog = Jog(self)
        self.last_pressed = self._estop()[0]
        self._find_earlier_run()
        threading.Thread(target=self._watch_estop, daemon=True, name="estop watch").start()
        threading.Thread(target=self._tell_state, daemon=True, name="switches to the state program").start()

    # ------------------------------------------------------------------ baseline limits (2026-12-21)
    def set_limits(self, robot, lo, hi):
        """The baseline limits of a deputy (mm from Navis, coarse metrology), set in the state machine
        (set_baseline_limits): (ok, message, the limits it then has or None)."""
        try:
            setup = links.Setup(self.cfg, port_setup=self.args.fake, require_local=bool(self.args.fake))
            link = links.Link(setup.addr["FSM"], links.LIMIT_COMMANDS)
        except Exception as ex:
            self.log("limits: the state machine's address cannot be read (%r)" % ex)
            return False, "The state machine's address cannot be read", None
        try:
            command = "set_baseline_limits %s %.1f %.1f" % (robot, lo, hi)
            r = link.ask(command, timeout=4.0)
            self.log("limits: sent %s: %s" % (command, "no reply" if r is None else r.strip()[:120]))
            if r is None:
                return False, "The state machine does not answer", None
            if r.strip().strip('"') not in ("None", "null", ""):
                return False, r.strip().strip('"'), None
            now = links.as_json(link.ask("baseline_limits", timeout=4.0)) or {}
            return True, "Set", now.get(robot)
        finally:
            link.close()

    # ------------------------------------------------------------------ the two safety switches (2026-12-21)
    def switch_on(self, name):
        with self.sw_lock:
            return bool(self.switches.get(name))

    def get_switches(self):
        with self.sw_lock:
            return dict(self.switches)

    def set_switch(self, name, on):
        """Switched in the window. Off for the jog lets go of a jog going on before it answers."""
        with self.sw_lock:
            was = self.switches[name]
            self.switches[name] = on
        self.log("switch %s %s in the window%s" % (name, "ON" if on else "OFF", "" if was != on else " (it already was)"))
        self.sw_changed.set()
        if name == "jog" and not on and self.jog.live is not None:
            self.jog.end("Jog switched off")
        return self.get_switches()

    def _tell_state(self):
        """The switches to the state program, every second and at once on a change, so that its card agrees. It takes
        them only from a command program of its own mode (live or test) and forgets them after a few seconds without."""
        url = "%s/api/switches" % self.origin
        while True:
            self.sw_changed.clear()
            body = dict(self.get_switches(), token=self.token, mode="test" if self.fake else "live")
            try:
                req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=1.0).read()
            except Exception:
                pass                              # the state program not there (yet): the next second
            self.sw_changed.wait(1.0)

    # ------------------------------------------------------------------ the log
    def log(self, text):
        line = "%s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
        print(line, flush=True)
        with open(os.path.join(self.logs, "view_command_%s.log" % time.strftime("%Y-%m-%d")), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    # ------------------------------------------------------------------ a run started before this program (re)started
    def _read_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _find_earlier_run(self):
        """The guard of a run an earlier start of this program began is found by its pid and creation time (the state
        file the guard writes), so that Stop, status and the emergency stop reach it again."""
        st = self._read_state()
        if not st or st.get("exit") is not None or st.get("ended") or not st.get("guard_pid"):
            return
        try:
            child = procs.Running(st["guard_pid"], st.get("guard_created") or 0)
        except (ProcessLookupError, OSError, TypeError):
            return
        if child.poll() is not None:
            return
        self.child = child
        self.run = {"star": st.get("star"), "started": st.get("started"), "log": st.get("log"), "exit": None, "why": ""}
        self.log("found the tracking run started before this program started (guard pid %d)" % child.pid)
        threading.Thread(target=self._wait, args=(child,), daemon=True).start()

    # ------------------------------------------------------------------ the emergency stop, read directly
    def _estop(self):
        """(when the last emergency stop was pressed, as the panel writes it, or None; is it at work; panel file fresh)"""
        try:
            text, mtime = links.read_shared(self.panel_path)
            d = json.loads(text) if text.strip() else {}
        except Exception:
            return None, False, False
        e = d.get("estop")
        fresh = time.time() - mtime < 3.0
        if not e:
            return None, False, fresh
        return str(e.get("pressed")), str(e.get("result", "")) in ESTOP_ACTIVE, fresh

    def _watch_estop(self):
        while True:
            pressed, active, _ = self._estop()
            if active or (pressed is not None and pressed != self.last_pressed):
                self.cancel.set()                 # a track being prepared is not started
                if self.jog.live is not None:
                    self.jog.end("emergency stop")
                with self.lock:
                    child = self.child
                if child is not None and child.poll() is None:
                    child.kill()                  # the guard; star_to_fibre.py ends with it (its job)
                    self.log("EMERGENCY STOP seen in the panel's status file: ended the tracking run (guard pid %d)" % child.pid)
                    if self.run:
                        self.run["why"] = "ended by the emergency stop"
            if pressed is not None:
                self.last_pressed = pressed
            time.sleep(0.2)

    # ------------------------------------------------------------------ the two actions
    def checks(self, ra, dec, name):
        url = "%s/api/check?%s" % (self.origin, urllib.parse.urlencode({"ra": ra, "dec": dec, "name": name}))
        return json.loads(urllib.request.urlopen(url, timeout=5).read())

    def busy(self):
        with self.lock:
            # a run counts as running until its end is recorded (exit and why), not only until its process is gone:
            # otherwise a status asked in between says 'not running' with no exit
            return self.preparing is not None or (self.child is not None and (
                self.child.poll() is None or (self.run is not None and not self.run.get("done"))))

    def _env(self):
        return dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

    def _calls(self, n):
        with self.lock:
            self.busy_calls += n

    def track(self, ra, dec, name):
        self._calls(1)
        try:
            self.jog.end("Track pressed")         # 2026-12-20: a jog going on is let go first
            return self._track(ra, dec, name)
        finally:
            self._calls(-1)

    def _track(self, ra, dec, name):
        if not self.switch_on("tracking"):
            return False, TRACKING_OFF
        if not self.action.acquire(blocking=False):
            return False, "Another command from this window is still running"
        try:
            with self.lock:
                if self.child is not None and self.child.poll() is None:
                    return False, "Another command from this window is still running"
                self.preparing = {"star": {"ra": ra, "dec": dec, "name": name}, "phase": "checking"}
            self.cancel.clear()
            pressed0, active, fresh = self._estop()      # the last press as the request came in
            if active or not fresh:
                return False, "Emergency stop pressed" if active else "The panel is not running"
            try:
                c = self.checks(ra, dec, name)
            except Exception as ex:
                return False, "The state program does not answer the checks (%s)" % ex
            want = "test" if self.fake else "live"
            if c.get("mode") != want:
                return False, "The state program runs in %s mode, not %s" % (c.get("mode"), want)
            bad = [k["text"] for k in c.get("checks", []) if k.get("blocking") and not k.get("ok")]
            self.log("track %s (RA %.5f, Dec %.5f): checks %s" % (name, ra, dec, "all pass" if c.get("allowed") and not bad else "; ".join(bad) or "not allowed"))
            if not c.get("allowed") or bad:
                return False, "Not allowed: " + ("; ".join(bad) or c.get("why", ""))
            path = os.path.join(self.logs, "track_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
            with open(path, "w", encoding="utf-8") as out:
                if c.get("switch"):
                    # star_to_fibre.py will not change the target while the robots track another star: stop that first;
                    # if that cannot be confirmed, nothing new is started
                    self.preparing["phase"] = "stopping the old star"
                    out.write("== star_to_fibre.py stop (switching from another star) ==\n")
                    out.flush()
                    r = subprocess.run([self.python, "-u", self.tool, "stop"], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=self._env(),
                                       timeout=120, creationflags=procs.NO_WINDOW)
                    self.log("switching stars: star_to_fibre.py stop ended with %s" % r.returncode)
                    if r.returncode != 0:
                        return False, "The old star's stop could not confirm that the robots stand: nothing new started"
            # the last look, with this action still held: Stop or an emergency stop since the request came in
            pressed1, active1, fresh1 = self._estop()
            t_look = time.time()
            while not fresh1 and not active1 and pressed1 == pressed0 and not self.cancel.is_set() and time.time() - t_look < 3.0:
                # the panel's file a little late (a busy computer): give it up to 3 s more before refusing
                time.sleep(0.2)
                pressed1, active1, fresh1 = self._estop()
            if not self.switch_on("tracking"):     # 2026-12-21: switched off while it was being prepared
                self.log("track %s not started: tracking was switched off while it was being prepared" % name)
                return False, "Not started: tracking was switched off while it was being prepared"
            if self.cancel.is_set() or active1 or not fresh1 or pressed1 != pressed0:
                why = ("stopped from the window" if not (active1 or pressed1 != pressed0) else "emergency stop pressed") \
                    if fresh1 else "the panel stopped running"
                self.log("track %s not started: %s while it was being prepared" % (name, why))
                return False, "Not started: %s while it was being prepared" % why
            # 2026-12-18: the whole chain, from the star to its light in the fibre (Shan): no "--to track" any more
            cmd = [self.python, "-u", self.tool, "run", "--target", "%.6f,%.6f" % (ra, dec), "--name", name, "--go",
                   "--progress", progress_path(path)]
            with open(path, "a", encoding="utf-8") as out:
                out.write("== %s ==\n" % " ".join(cmd))
            star = {"ra": ra, "dec": dec, "name": name}
            guard = [self.python, "-u", os.path.join(HERE, "track_guard.py"), "--panel", self.panel_path,
                     "--estop-seen", json.dumps(pressed0), "--state", self.state_path, "--out", path, "--star", json.dumps(star), "--"] + cmd
            if os.path.exists(self.state_path):
                os.remove(self.state_path)
            with self.lock:
                # outside the launcher's job: closing the window does not end the run halfway
                self.child = procs.popen(guard, breakaway=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self._env(),
                                         cwd=HERE)
                self.run = {"star": star, "started": time.time(), "log": path, "exit": None, "why": ""}
            # the state file at once (the guard fills it in a moment later): a restart of this program finds the run
            try:
                fd = os.open(self.state_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"guard_pid": self.child.pid, "guard_created": procs.created(self.child.pid), "star": star,
                               "log": path, "started": self.run["started"], "exit": None, "why": ""}, f)
            except OSError:
                pass                              # the guard was quicker: its own state file is there
            self.log("started star_to_fibre.py under its guard (pid %d), output in %s" % (self.child.pid, path))
            threading.Thread(target=self._wait, args=(self.child,), daemon=True).start()
            return True, "Started"
        finally:
            with self.lock:
                self.preparing = None
            self.action.release()

    def _wait(self, child):
        child.wait()
        st = self._read_state() or {}
        with self.lock:
            if self.run is not None and self.child is child:
                self.run["exit"] = st.get("exit") if st.get("guard_pid") == child.pid else child.returncode
                if st.get("why") and not self.run["why"]:
                    self.run["why"] = st["why"]
                self.run["done"] = True
        self.log("tracking run (guard pid %d) ended: exit %s %s" % (child.pid, (self.run or {}).get("exit"), st.get("why", "")))

    def stop_robots(self):
        """Who Stop may be given for alone (2026-12-20): Navis and the deputy, if active."""
        return [n for n in links.active(self.cfg) if n in ("Navis", self.cfg.get("deputy", "Sinistra"))]

    def stop(self, robot=None):
        """Stop, or (2026-12-20) the Stop of one robot: star_to_fibre.py stop --robot NAME. Either way the run started
        from this window is ended first (it cannot go on without that robot, and whoever pressed it wanted it to stop),
        and a jog going on is let go before anything else."""
        self._calls(1)
        try:
            return self._stop(robot)
        finally:
            self._calls(-1)

    def _stop(self, robot):
        why = "stopped from the window" if robot is None else "%s stopped from the window" % robot
        self.jog.end("Stop pressed")
        self.cancel.set()                         # a track being prepared now is not started
        with self.lock:
            child = self.child
        if child is not None and child.poll() is None:
            child.kill()
            self.log("stop%s: ended the tracking run (guard pid %d)" % (" " + robot if robot else "", child.pid))
            if self.run is not None:
                self.run["why"] = why
        got = self.action.acquire(timeout=150)    # after a track being prepared has given up
        with self.lock:                           # one started in the very moment Stop came in: ended too
            child = self.child
        if child is not None and child.poll() is None:
            child.kill()
            self.log("stop: ended the tracking run (guard pid %d), started while Stop came in" % child.pid)
            if self.run is not None:
                self.run["why"] = why
        code = None
        try:
            path = (self.run or {}).get("log") or os.path.join(self.logs, "track_stop_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
            what = ["stop"] + (["--robot", robot] if robot else [])
            with open(path, "a", encoding="utf-8") as out:
                out.write("\n== star_to_fibre.py %s (Stop button) ==\n" % " ".join(what))
                out.flush()
                try:
                    code = subprocess.run([self.python, "-u", self.tool] + what, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                          env=self._env(), timeout=120, creationflags=procs.NO_WINDOW).returncode
                except subprocess.TimeoutExpired:
                    code = "timed out"
        finally:
            if got:
                self.action.release()
        self.log("stop%s: star_to_fibre.py %s ended with %s" % (" " + robot if robot else "", " ".join(what), code))
        if code == 0:
            return True, "Stopped" if robot is None else "Stopped %s" % robot
        return False, "star_to_fibre.py stop could not confirm every robot stands: look"

    def status(self):
        with self.lock:
            run = dict(self.run) if self.run else None
            prep = dict(self.preparing) if self.preparing else None
        last, progress = [], None
        if run and run.get("log") and os.path.exists(run["log"]):
            with open(run["log"], encoding="utf-8", errors="replace") as f:
                last = f.read().splitlines()[-6:]
            try:
                text, _ = links.read_shared(progress_path(run["log"]))
                progress = json.loads(text) if text.strip() else None
            except Exception:
                progress = None         # not there yet, or being written: the next status has it
        return {"running": self.busy(), "preparing": prep and prep["phase"], "star": (prep or run or {}).get("star"),
                "started": run and run["started"], "exit": run and run["exit"], "why": run and run["why"], "last": last,
                "progress": progress,
                "mode": "test" if self.fake else "live", "allow_tracking": self.switch_on("tracking"), "switches": self.get_switches(),
                "stop_robots": self.stop_robots(), "jog": self.jog.status()}


def make_app(cmd):
    def reply(d, status=200):
        r = web.json_response(d, status=status)
        r.headers["Access-Control-Allow-Origin"] = cmd.origin
        r.headers["Cache-Control"] = "no-store"
        return r

    async def guard(request):
        if request.remote not in ("127.0.0.1", "::1"):
            raise web.HTTPForbidden()
        if request.headers.get("Origin") != cmd.origin:
            cmd.log("refused a request from origin %r" % request.headers.get("Origin"))
            return None, reply({"ok": False, "message": "wrong origin"}, 403)
        try:
            body = json.loads(await request.text())
        except ValueError:
            return None, reply({"ok": False, "message": "bad request"}, 400)
        if body.get("token") != cmd.token:
            cmd.log("refused a request with a wrong token")
            return None, reply({"ok": False, "message": "wrong token"}, 403)
        return body, None

    async def track(request):
        body, bad = await guard(request)
        if bad:
            return bad
        try:
            ra, dec = float(body["ra"]), float(body["dec"])
            name = str(body.get("name") or "")[:60]
        except (KeyError, TypeError, ValueError):
            return reply({"ok": False, "message": "bad star"}, 400)
        import asyncio
        ok, msg = await asyncio.get_running_loop().run_in_executor(None, cmd.track, ra, dec, name)
        if not ok:
            cmd.log("track refused: " + msg)
        return reply({"ok": ok, "message": msg})

    async def stop(request):
        body, bad = await guard(request)
        if bad:
            return bad
        robot = body.get("robot")
        if robot is not None and robot not in cmd.stop_robots():
            cmd.log("stop refused: bad robot %r" % (robot,))
            return reply({"ok": False, "message": "bad robot"}, 400)
        cmd.log("stop%s pressed in the window" % (" " + robot if robot else ""))
        import asyncio
        ok, msg = await asyncio.get_running_loop().run_in_executor(None, cmd.stop, robot)
        return reply({"ok": ok, "message": msg})

    async def jog(request):
        body, bad = await guard(request)
        if bad:
            return bad
        if not cmd.jog.allowed():                 # first, before anything that could reach a robot
            cmd.log("jog refused: " + cmd.jog.why_off)
            return reply({"ok": False, "message": cmd.jog.why_off})
        why = cmd.jog.bad(body)
        if why:
            cmd.log("jog refused: bad %s" % why)
            return reply({"ok": False, "message": "bad jog"}, 400)
        import asyncio
        return reply(await asyncio.get_running_loop().run_in_executor(None, cmd.jog.press, body))

    async def jog_stop(request):
        body, bad = await guard(request)
        if bad:
            return bad
        jid = body.get("id")
        if jid is not None and not isinstance(jid, str):
            return reply({"ok": False, "message": "bad jog"}, 400)
        import asyncio
        return reply(await asyncio.get_running_loop().run_in_executor(None, cmd.jog.release, jid))

    async def status(request):
        body, bad = await guard(request)
        if bad:
            return bad
        return reply(cmd.status())

    async def switch(request):
        """2026-12-21: a safety switch, from the window. On only with "confirmed": true (the page's dialog)."""
        body, bad = await guard(request)
        if bad:
            return bad
        name, on = body.get("name"), body.get("on")
        if name not in SWITCHES or not isinstance(on, bool):
            cmd.log("switch refused: bad request %r %r" % (name, on))
            return reply({"ok": False, "message": "bad switch"}, 400)
        if on and body.get("confirmed") is not True:
            cmd.log("switch %s on refused: not confirmed" % name)
            return reply({"ok": False, "message": "Not confirmed", "switches": cmd.get_switches()})
        import asyncio
        sw = await asyncio.get_running_loop().run_in_executor(None, cmd.set_switch, name, on)
        return reply({"ok": True, "message": ("Switched on" if on else "Switched off"), "switches": sw})

    async def limits(request):
        """2026-12-21: the baseline limits of a deputy, from the window (min_m, max_m: metres from Navis)."""
        body, bad = await guard(request)
        if bad:
            return bad
        robot = body.get("robot")
        try:
            lo, hi = float(body["min_m"]) * 1000.0, float(body["max_m"]) * 1000.0
        except (KeyError, TypeError, ValueError):
            lo = hi = None
        if robot not in ("Sinistra", "Dextra") or lo is None or not (500.0 <= lo < hi <= 2500.0):
            cmd.log("limits refused: bad request %r" % ({k: body.get(k) for k in ("robot", "min_m", "max_m")},))
            return reply({"ok": False, "message": "Limits: 0.5 to 2.5 m, the smaller first"}, 400)
        import asyncio
        ok, msg, now = await asyncio.get_running_loop().run_in_executor(None, cmd.set_limits, robot, lo, hi)
        return reply({"ok": ok, "message": msg, "limits": now})

    a = web.Application()
    a.router.add_post("/limits", limits)
    a.router.add_post("/track", track)
    a.router.add_post("/stop", stop)
    a.router.add_post("/jog", jog)
    a.router.add_post("/jog_stop", jog_stop)
    a.router.add_post("/status", status)
    a.router.add_post("/switch", switch)
    return a


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--config")
    p.add_argument("--fake", metavar="PORT_SETUP")
    p.add_argument("--port", type=int)
    p.add_argument("--state-port", type=int)
    args = p.parse_args(argv)
    cmd = Command(args)
    port = args.port or int(cmd.cfg.get("ports", {}).get("command", 8772))
    cmd.log("command program started (%s), http://127.0.0.1:%d; tracking switch %s; jog %s" % (
        "SIMULATED robots" if cmd.fake else "the robots", port, "on" if cmd.switch_on("tracking") else "off",
        "on" if cmd.jog.allowed() else "off: " + cmd.jog.why_off))
    # 2026-12-20: closing, a jog going on is let go (zero velocity). SIGINT and SIGTERM end web.run_app (aiohttp's own
    # handlers), then the finally below; atexit for any other way out; Ctrl+Break on Windows (SIGBREAK) directly.
    # Killed outright (Windows: terminate(), the task manager) nothing runs here: start_view.py asks /jog_stop first.
    atexit.register(cmd.jog.close)
    if hasattr(signal, "SIGBREAK"):
        def on_break(*_):
            cmd.jog.close()
            raise SystemExit(0)
        signal.signal(signal.SIGBREAK, on_break)
    try:
        web.run_app(make_app(cmd), host="127.0.0.1", port=port, print=None, access_log=None)
    finally:
        cmd.jog.close()


if __name__ == "__main__":
    main()
