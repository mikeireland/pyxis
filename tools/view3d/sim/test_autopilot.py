"""
tools/night/autopilot.py on the simulated Pyxis (aggressive-optimisation branch, 2026-12-18):

    python -u test_autopilot.py [auto] [leds] [noise] [disturb] [lift] [faults] [elevation] [calib] [stop]

auto      from nothing (cameras off, robots idle) to light in the fibre, by itself; the time it takes
leds      the deputy starts where Navis's coarse metrology camera cannot see its LEDs: the autopilot asks for it to be
          moved and waits; "somebody" drives it there with the GUI's Y button (RC.track while it tracks, as the GUI does
          since master's b331c43: it goes on tracking); no pupil alignment while it moves; on to the fibre by itself
noise     the deputy out of the camera's view, which reports noise as two "LEDs" jumping about (as the real server does):
          not taken for the LEDs, no pupil alignment, the deputy not pushed; put in view, on to the fibre by itself
disturb   with the star in the fibre: somebody presses Stop on Sinistra's Robot Control tab: the run ends (exit 4),
          Sinistra stays stopped, Navis goes on; Sinistra driven away and back, Track again: back in the fibre.
          Somebody picks Sinistra up gently, turns it by half a degree and puts it down 60 mm further; the LEDs
          covered for 20 s. After each, back in the fibre by itself
lift      with the star in the fibre: Sinistra lifted roughly (its controller stops: "the accelerometer readings make no
          sense") and put down 3 deg turned; then Navis lifted and put down 1 deg turned. The fault cleared by the
          autopilot, back in the fibre by itself
faults    with the star in the fibre: servers that do not answer for a while (robot controller, search server, FI
          camera, coarse metrology, the state machine frozen for 8 s), the search server and the state machine killed
          and started again. After each, back in the fibre by itself
elevation Sinistra's elevation direction is set the wrong way: the autopilot stops it within about a degree and waits
          (not tried again by itself); RC.set_el_dir: on to the fibre by itself
calib     the pupil alignment's sign is wrong (it pushes the deputy away): stopped within some 20 mm, not started again
          by itself; right again and the deputy moved by hand: on to the fibre by itself
stop      autopilot.py stop: both robots standing, fine lock and LEDs off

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
    """Somebody drives the robot sideways with the Robot Control tab's Y button, as the GUI does it since master's
    b331c43 (gui/classes/RobotControlWidget.py): RC.track while the robot tracks (it goes on tracking), RC.translate
    when it does not; then lets go (zero velocity)."""
    port = w.rc[name].port
    cmd = "RC.track" if w.rc[name].state == 4 else "RC.translate"
    end = time.time() + seconds
    while time.time() < end:
        w.ask(port, "%s 1,0,%g,0,0,0,0,0" % (cmd, vy))       # held down: repeated
        time.sleep(0.5)
    w.ask(port, "%s 1,0,0,0,0,0,0,0" % cmd)


def gui_stop(w, name):
    """The Stop button of the robot's Robot Control tab (stop_button_func)."""
    w.ask(w.rc[name].port, "RC.translate 1,0,0,0,0,0,0,0")


def align_running(w):
    r = w.ask(w.fsm_port, "fsm_status CM", 2000)
    return "'Sinistra': <" in str(r) and "STOP" not in str(r).split("'Sinistra': <")[1].split(">")[0]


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
        import threading
        t_move, aligning = time.time(), []
        th = threading.Thread(target=drive, args=(w, "Sinistra", -15.0, 25.0))
        th.start()
        while th.is_alive():
            aligning.append(align_running(w))
            time.sleep(0.5)
        check(w.rc["Sinistra"].state == 4, "Sinistra goes on tracking while it is driven (the GUI sends RC.track)")
        check(not any(aligning), "no pupil alignment while it is driven (the LEDs move)")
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


def noise():
    w = begin()
    w.cm.offset[1] = -520.0          # out of the camera's field (+-300 mm)
    w.cm.noise = True                # the server reports noise as two "LEDs", at random places in every picture
    pilot = Pilot(w)
    try:
        ok = pilot.wait(lambda s: any(x["key"] == "track" and x["ok"] for x in s.get("stages", [])), 400, "both tracking")
        check(ok is not None, "both robots track")
        y0, z0, t1, aligning, worst = w.rc["Sinistra"].y_mm, w.rc["Sinistra"].z_mm, time.time(), 0, 0.0
        while time.time() - t1 < 90:
            aligning += align_running(w)
            worst = max(worst, math.hypot(w.rc["Sinistra"].y_mm - y0, w.rc["Sinistra"].z_mm - z0))
            time.sleep(1.0)
        s = pilot.status()
        leds_ok = [x["ok"] for x in s.get("stages", []) if x["key"] == "leds"]
        check(leds_ok == [False], "90 s of noise: not taken for the LEDs (%s)" % [x["text_zh"] for x in s.get("stages", []) if x["key"] == "leds"])
        check(aligning == 0 and worst < 1.0, "no pupil alignment on the noise (%d s), Sinistra not pushed (%.1f mm)" % (aligning, worst))
        check(any(p["node"] == "leds" for p in s.get("prompts", [])), "asks for the deputy to be moved")
        w.cm.offset[1] = -40.0       # people put it in view
        t_put = time.time()
        took = pilot.wait(in_fibre, 600, "the fibre after the deputy was put in view")
        timings["noise: deputy put in view to light in the fibre (s)"] = None if took is None else round(time.time() - t_put, 1)
        check(took is not None and pilot.p.poll() is None, "put in view: on to the fibre by itself (%s s)" % (None if took is None else round(took)))
        check_light(w, 10)
    finally:
        pilot.end()
        stop(w)
        w.stop()


def lift():
    w = begin()
    pilot = Pilot(w)
    try:
        if first_fibre(w, pilot) is None:
            check(False, "first time in the fibre")
            return
        time.sleep(5)
        for name, turn in (("Sinistra", 3.0), ("Navis", 1.0)):
            r = w.rc[name]
            r.lift(6.0, turn_deg=turn)
            time.sleep(1.0)
            check("accelerometer" in r.fault and r.state != 4, "%s lifted: its controller stopped by itself (%s)" % (name, r.fault[:45]))
            t0 = time.time()
            while time.time() - t0 < 120 and r.fault:
                time.sleep(0.5)
            check(not r.fault, "%s set down: the fault cleared %.0f s after it was put down" % (name, time.time() - t0 - 5.0))
            recover(pilot, w, "%s lifted, put down %.0f deg turned" % (name, turn), timeout=600)
            time.sleep(5)
        check(pilot.p.poll() is None, "the autopilot is still running")
    finally:
        pilot.end()
        stop(w)
        w.stop()


def elevation():
    w = begin()
    S = w.rc["Sinistra"]
    S.el_dir = 1                     # its configuration says +1; the goniometer really turns the other way (el_true -1)
    w.kill("ps_Sinistra")            # the plate solver's simulated sky follows the truth, not the configuration
    f = os.path.join(w.dir, "plate_solver", "sim_sky.py")
    with open(f, encoding="utf-8") as h:
        text = h.read()
    assert text.count('int(status.get("el_dir", 1))') == 1
    with open(f, "w", encoding="utf-8") as h:
        h.write(text.replace('int(status.get("el_dir", 1))', "-1"))
    w.spawn("ps_Sinistra")
    while w.ask(w.ps_port["Sinistra"], "PS.status", 1000) is None:
        time.sleep(0.2)
    w.sim_sky_on_one("Sinistra")
    pilot = Pilot(w)
    try:
        e0, t1, worst, slews, last = S.angles()[1], time.time(), 0.0, 0, None
        while time.time() - t1 < 150 and pilot.p.poll() is None:
            worst = max(worst, abs(S.angles()[1] - e0) * 0.090 / 3600.0)
            slews += S.st == 2 and last != 2
            last = S.st
            time.sleep(0.2)
        s = pilot.status()
        asks = [p["zh"] for p in s.get("prompts", []) if "set_el_dir" in p["en"]]
        print("    prompt: %s" % asks, flush=True)
        check(asks and worst < 2.0 and slews == 1 and not S.moving(),
              "wrong elevation direction: stopped after %.2f deg, %d blind slew, waits for a person" % (worst, slews))
        w.ask(S.port, "RC.set_el_dir -1")
        t2 = time.time()
        took = pilot.wait(in_fibre, 600, "the fibre after RC.set_el_dir")
        timings["elevation: RC.set_el_dir to light in the fibre (s)"] = None if took is None else round(time.time() - t2, 1)
        check(took is not None, "RC.set_el_dir -1: carries on by itself, in the fibre %s s after" % (None if took is None else round(took)))
    finally:
        pilot.end()
        stop(w)
        w.stop()


def calib():
    w = begin()
    w.cm.flip = True                 # the alignment error comes with the wrong sign: the alignment pushes the deputy away
    pilot = Pilot(w)
    S = w.rc["Sinistra"]
    try:
        got = pilot.wait(lambda s: any("推远" in p["zh"] for p in s.get("prompts", [])), 400, "the alignment stopped")
        y0 = (S.y_mm, S.z_mm)
        time.sleep(10)
        s = pilot.status()
        check(got is not None and not align_running(w), "a pupil alignment that pushes away is stopped: %s" % [p["zh"] for p in s.get("prompts", [])][:1])
        check(math.hypot(S.y_mm - y0[0], S.z_mm - y0[1]) < 1.0, "and not started again by itself (10 s)")
        print("    pushed: sideways %.1f mm, up/down %.1f mm from where it started" % (S.y_mm, S.z_mm), flush=True)
        w.cm.flip = False            # the calibration put right
        S.carry(y_mm=-S.y_mm, seconds=3.0)       # somebody puts the deputy back by hand
        t2 = time.time()
        took = pilot.wait(in_fibre, 600, "the fibre after the deputy was moved back")
        check(took is not None, "moved back by hand: on to the fibre by itself (%s s)" % (None if took is None else round(time.time() - t2)))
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
        # 1. somebody presses Stop on Sinistra's Robot Control tab: whoever stopped it wanted it to stop
        gui_stop(w, "Sinistra")
        try:
            code = pilot.p.wait(30)
        except subprocess.TimeoutExpired:
            code = None
        ended = pilot.status().get("ended") or {}
        check(code == 4 and ended.get("code") == 4, "somebody's Stop: the run ends (exit %s): %s" % (code, ended.get("zh")))
        time.sleep(15)
        check(w.rc["Sinistra"].state != 4 and w.rc["Navis"].state == 4 and not w.rc["Sinistra"].moving(),
              "Sinistra stays stopped, Navis goes on tracking")
        check(not align_running(w) and (w.ask(w.fs_port, "FS.status", 1000) or {}).get("state") not in ("SEARCHING", "HOLDING"),
              "nothing pushes Sinistra any more (pupil alignment, search)")
        # driven away and back, then Track again
        drive(w, "Sinistra", 12.0, 6.0)
        time.sleep(2.0)
        drive(w, "Sinistra", -12.0, 6.0)
        pilot.end()
        pilot = Pilot(w)
        recover(pilot, w, "Sinistra stopped and driven away and back by hand, then Track again")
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
    parts = {"auto": auto, "leds": leds, "noise": noise, "disturb": disturb, "lift": lift, "faults": faults,
             "elevation": elevation, "calib": calib, "stop": stop_test}
    for part in sys.argv[1:] or list(parts):
        print("\n===== %s" % part, flush=True)
        parts[part]()
    print("\ntimings: %s" % json.dumps(timings, indent=1))
    print("\n%d failures%s" % (len(failures), ": " + "; ".join(failures) if failures else ""))
    os._exit(len(failures))
