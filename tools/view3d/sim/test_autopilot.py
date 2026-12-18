"""
tools/night/autopilot.py on the simulated Pyxis (aggressive-optimisation branch, 2026-12-18):

    python -u test_autopilot.py [auto] [leds] [disturb] [faults] [stop]

auto     from nothing (cameras off, robots idle) to light in the fibre, by itself; the time it takes
leds     the deputy starts where Navis's coarse metrology camera cannot see its LEDs: the autopilot asks for it to be
         moved and waits; "somebody" drives it there with RC.translate, as the panel does (which ends its tracking);
         the autopilot keeps its hands off while it moves and carries on to the fibre by itself
disturb  with the star in the fibre: somebody stops the deputy and drives it away and back; somebody picks it up, turns it
         by half a degree and puts it down 60 mm further; the LEDs covered for 20 s. After each, back in the fibre by itself
faults   with the star in the fibre: servers that do not answer for a while (robot controller, search server, FI
         camera, coarse metrology, the state machine frozen for 8 s), the search server and the state machine killed
         and started again. After each, back in the fibre by itself
stop     autopilot.py stop: both robots standing, fine lock and LEDs off

Never talks to real robots: world.py refuses lab addresses (127.0.0.1 only).
"""
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
import time

import numpy as np

from world import World, REPO

PILOT = os.path.join(REPO, "tools", "night", "autopilot.py")
failures, timings = [], {}


def check(ok, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if ok else "FAIL", what), flush=True)
    if not ok:
        failures.append(what)


class Pilot(object):
    """autopilot.py run --go in the background, with its status file."""

    def __init__(self, w, *extra, exit_at=None, quiet=8.0):
        self.w = w
        self.status_path = os.path.join(w.dir, "autopilot_status.json")
        self.log = open(os.path.join(w.dir, "autopilot.txt"), "a", encoding="utf-8")
        ra, dec = w.star
        cmd = [sys.executable, "-u", PILOT, "run", "--target", "%.6f,%.6f" % (ra, dec), "--name", "Test star", "--go",
               "--status", self.status_path, "--quiet", str(quiet)] + list(extra)
        if exit_at:
            cmd += ["--exit-at", exit_at]
        self.t0 = time.time()
        self.p = subprocess.Popen(cmd, env=w.env(), stdout=self.log, stderr=subprocess.STDOUT)

    def status(self):
        try:
            with open(self.status_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def wait(self, condition, timeout, what=""):
        """Waits until condition(status) is true; returns seconds taken, or None."""
        t0, end = time.time(), time.time() + timeout
        while time.time() < end:
            if self.p.poll() is not None and not condition(self.status()):
                print("    autopilot ended (%s) while waiting for %s" % (self.p.returncode, what), flush=True)
                return None
            if condition(self.status()):
                return time.time() - t0
            time.sleep(0.25)
        return None

    def end(self):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()
        self.log.close()


def in_fibre(s):
    return bool(s.get("in_fibre"))


def light(w, seconds):
    v, end = [], time.time() + seconds
    while time.time() < end:
        v.append(w.in_fibre())
        time.sleep(0.05)
    return float(np.mean(v))


def check_light(w, seconds):
    """Where the FI target ended up (the programs decide that) and how much light goes in (that also depends on the
    simulated tip/tilt servo and its jitter, about 0.4 to 0.7 with the target on the fibre)."""
    off = float(np.hypot(*(np.array(w.fi.target[2]) - w.fibre)))
    part = light(w, seconds)
    check(off < 1.0, "the FI target is %.2f px from where the light goes in" % off)
    check(part > 0.25, "%.0f %% of the light goes in" % (100 * part))


def standing(w):
    a = {n: r.angles() for n, r in w.rc.items()}
    time.sleep(3)
    return all(not r.moving() and max(abs(p - q) for p, q in zip(a[n], r.angles())) < 5 for n, r in w.rc.items())


def stop(w):
    p = subprocess.run([sys.executable, "-u", PILOT, "stop"], env=w.env(), capture_output=True, text=True, encoding="utf-8", timeout=120)
    return p.returncode, p.stdout


def begin(**k):
    w = World(**k)
    print("\nfiles: %s" % w.dir, flush=True)
    w.start()
    w.sim_sky_on()
    return w


def first_fibre(w, pilot, timeout=900):
    took = pilot.wait(in_fibre, timeout, "the fibre")
    s = pilot.status()
    print("    stages reached after (s): %s" % s.get("time_to"), flush=True)
    return took


def auto():
    w = begin()
    pilot = Pilot(w, exit_at="fibre")
    try:
        code = pilot.p.wait(900)
        took = time.time() - pilot.t0
        s = pilot.status()
        timings["auto: start to light in the fibre (s)"] = round(took, 1)
        check(code == 0 and s.get("in_fibre"), "from nothing to the fibre by itself in %.0f s (master's star_to_fibre.py: 225 s)" % took)
        print("    stages reached after (s): %s" % s.get("time_to"), flush=True)
        print("    requests %s" % s.get("io"), flush=True)
        check_light(w, 15)
        code, out = stop(w)
        check(code == 0 and standing(w), "stop: both robots standing")
    finally:
        pilot.end()
        w.stop()


def drive(w, name, vy, seconds):
    """Somebody drives the robot sideways with the panel (RC.translate), then lets go (zero velocity)."""
    port = w.rc[name].port
    end = time.time() + seconds
    while time.time() < end:
        w.ask(port, "RC.translate 1,0,%g,0,0,0,0,0" % vy)       # the panel's joystick repeats it
        time.sleep(0.5)
    w.ask(port, "RC.translate 1,0,0,0,0,0,0,0")


def leds():
    w = begin()
    w.cm.offset[1] = -520.0          # 520 mm sideways: the camera does not see the LEDs (field +-300 mm)
    pilot = Pilot(w)
    try:
        asked = pilot.wait(lambda s: any(p["node"] == "leds" for p in s.get("prompts", [])), 300, "the request to move the deputy")
        check(asked is not None, "asks for the deputy to be moved (after %s s)" % (None if asked is None else round(time.time() - pilot.t0)))
        s = pilot.status()
        print("    prompt: %s" % [p["zh"] for p in s.get("prompts", [])], flush=True)
        check(pilot.p.poll() is None, "still running while it waits (does not give up)")
        time.sleep(5)
        # somebody drives Sinistra 15 mm/s sideways for 25 s (375 mm, towards where the LEDs are seen), then lets go
        t_move = time.time()
        drive(w, "Sinistra", -15.0, 25.0)
        s = pilot.status()
        check(s.get("hands", {}).get("Sinistra", {}).get("off"), "keeps its hands off Sinistra while it is driven")
        check(w.cm.leds_seen(), "the LEDs are now in the camera's field")
        took = pilot.wait(in_fibre, 600, "the fibre after the move")
        timings["leds: end of the manual move to light in the fibre (s)"] = None if took is None else round(time.time() - t_move - 25.0, 1)
        check(took is not None and pilot.p.poll() is None, "after the move: on to the fibre by itself (%s s after letting go)" % (
            None if took is None else round(time.time() - t_move - 25.0)))
        check_light(w, 15)
        print("    stages: %s" % pilot.status().get("time_to"), flush=True)
    finally:
        pilot.end()
        stop(w)
        w.stop()


def recover(pilot, w, what, timeout=420):
    """Waits until the star is back in the fibre; records the time."""
    t0 = time.time()
    left = pilot.wait(lambda s: not in_fibre(s), 20, "a reaction") is not None
    took = pilot.wait(in_fibre, timeout, "the fibre after: " + what)
    total = None if took is None else round(time.time() - t0, 1)
    timings["recovery: " + what] = total
    check(took is not None and pilot.p.poll() is None, "%s: back in the fibre after %s s%s" % (what, total, "" if left else " (it never left)"))
    return took is not None


def disturb():
    w = begin()
    pilot = Pilot(w)
    try:
        if first_fibre(w, pilot) is None:
            check(False, "first time in the fibre")
            return
        time.sleep(5)
        # 1. somebody stops Sinistra and drives it away and back
        w.ask(w.rc["Sinistra"].port, "RC.stop")
        time.sleep(1.0)
        drive(w, "Sinistra", 12.0, 6.0)
        time.sleep(2.0)
        drive(w, "Sinistra", -12.0, 6.0)
        check(pilot.status().get("hands", {}).get("Sinistra", {}).get("off"), "hands off while somebody drives Sinistra")
        recover(pilot, w, "Sinistra stopped and driven away and back by hand")
        time.sleep(5)
        # 2. somebody picks Sinistra up, turns it half a degree, puts it down 60 mm further
        w.rc["Sinistra"].carry(yaw_arcsec=1800.0, el_arcsec=-600.0, y_mm=60.0, seconds=4.0)
        recover(pilot, w, "Sinistra carried: turned 0.5 deg and put down 60 mm further")
        time.sleep(5)
        # 3. the LEDs covered for 20 s (a person walking through)
        keep = w.cm.field_mm
        w.cm.field_mm = (0.0, 0.0)
        time.sleep(20)
        w.cm.field_mm = keep
        t = pilot.wait(in_fibre, 240, "the fibre after the LEDs were covered")
        check(t is not None, "LEDs covered for 20 s: in the fibre again %s s after" % (None if t is None else round(t)))
        check(pilot.p.poll() is None, "the autopilot is still running")
    finally:
        pilot.end()
        stop(w)
        w.stop()


def faults():
    w = begin()
    pilot = Pilot(w)
    try:
        if first_fibre(w, pilot) is None:
            check(False, "first time in the fibre")
            return
        time.sleep(5)
        for name, srv, secs in (("Sinistra's robot controller", w.rc["Sinistra"], 3.0), ("the FI camera server", w.fi, 5.0),
                                ("the coarse metrology camera", w.cm, 5.0), ("Navis's robot controller", w.rc["Navis"], 3.0)):
            srv.silent(secs)
            time.sleep(secs + 2)
            ok = pilot.wait(in_fibre, 240, "the fibre") is not None
            check(ok, "%s silent for %.0f s: in the fibre again" % (name, secs))
        if hasattr(signal, "SIGSTOP"):
            pid = w.proc["fsm"].pid
            os.kill(pid, signal.SIGSTOP)
            time.sleep(8)
            os.kill(pid, signal.SIGCONT)
            ok = pilot.wait(in_fibre, 240, "the fibre") is not None
            check(ok, "the state machine frozen for 8 s: in the fibre again")
        w.kill("fs")
        time.sleep(1)
        w.spawn("fs")
        recover(pilot, w, "search server killed and started again")
        w.kill("fsm")
        time.sleep(1)
        w.spawn("fsm")
        recover(pilot, w, "state machine killed and started again", timeout=600)
        check(pilot.p.poll() is None, "the autopilot is still running")
    finally:
        pilot.end()
        stop(w)
        w.stop()


def stop_test():
    w = begin()
    pilot = Pilot(w)
    try:
        pilot.wait(lambda s: any(x["key"] == "align" and x["ok"] for x in s.get("stages", [])), 400, "aligned")
        pilot.end()
        t0 = time.time()
        code, out = stop(w)
        check(code == 0 and standing(w), "stop while aligning/searching: both robots standing (%.1f s)" % (time.time() - t0))
        check(w.fi.flag == 0 and not w.cm.flash, "fine lock and LEDs off")
    finally:
        pilot.end()
        w.stop()


if __name__ == "__main__":
    parts = {"auto": auto, "leds": leds, "disturb": disturb, "faults": faults, "stop": stop_test}
    for part in sys.argv[1:] or ["auto", "leds", "disturb", "faults", "stop"]:
        print("\n===== %s" % part, flush=True)
        parts[part]()
    print("\ntimings: %s" % json.dumps(timings, indent=1))
    print("\n%d failures%s" % (len(failures), ": " + "; ".join(failures) if failures else ""))
    os._exit(len(failures))
