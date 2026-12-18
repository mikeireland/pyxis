"""
Master's star_to_fibre.py against this branch's autopilot.py on the same simulated Pyxis (world.py of this checkout),
with one disturbance each (aggressive-optimisation branch, 2026-12-18):

    python compare_faults.py branch|master none|drive|stop|fsm|carry|lift [--master PATH]

branch  this checkout's programs (state machine, search server, plate solvers) and tools/night/autopilot.py
master  the programs of a master checkout (PATH, default /tmp/master) and its tools/night/star_to_fibre.py
none    nothing happens: the time from all off to light in the fibre
drive   when the spiral search starts: somebody moves Sinistra 6 s sideways and 6 s back with the GUI's Y button
        (RC.track while it tracks, as the GUI does since master's b331c43: it goes on tracking)
stop    when the spiral search starts: somebody presses Stop on Sinistra's Robot Control tab (RC.translate 1,0,...).
        Both programs end; the line says how (exit code) and whether Sinistra stayed stopped
fsm     when the spiral search starts: the state machine is killed and started again
carry   20 s after the light is in the fibre: somebody picks Sinistra up, turns it 0.5 deg and puts it down 60 mm further
lift    20 s after the light is in the fibre: Sinistra lifted roughly for 6 s (its controller stops: the accelerometer
        readings make no sense) and put down 3 deg turned

Whether the light is in the fibre is the simulated truth (world.in_fibre), the same for both programs. A time to the
fibre is when the light went in and was still in 20 s later (first_back_s: when it was first in for 5 s, if that was
earlier: the scan for the fibre passing over it, or the star back for a while before a new search). Prints one
JSON line at the end. Never talks to real robots: world.py refuses lab addresses (127.0.0.1 only).
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
who, what = sys.argv[1], sys.argv[2]
master = sys.argv[sys.argv.index("--master") + 1] if "--master" in sys.argv else "/tmp/master"
if who == "master":
    os.environ["PYXIS_REPO"] = master          # world.py takes the programs from there
from world import World, REPO  # noqa: E402

LIMIT_S = 600.0


class Done(Exception):
    pass


def tool_cmd(w):
    ra, dec = w.star
    if who == "master":
        return [sys.executable, "-u", os.path.join(REPO, "tools", "night", "star_to_fibre.py"), "run",
                "--target", "%.6f,%.6f" % (ra, dec), "--name", "Test star", "--go"]
    return [sys.executable, "-u", os.path.join(REPO, "tools", "night", "autopilot.py"), "run",
            "--target", "%.6f,%.6f" % (ra, dec), "--name", "Test star", "--go", "--status", os.path.join(w.dir, "autopilot_status.json")]


def light(w, seconds=1.0):
    v, end = [], time.time() + seconds
    while time.time() < end:
        v.append(w.in_fibre())
        time.sleep(0.05)
    return sum(v) / len(v)


def wait_fibre(w, until):
    """The time the light went in and then stayed in for 5 s (one second with light is not enough: the scan for the
    fibre passes over it), or None."""
    since = None
    while time.time() < until:
        if light(w) > 0.15:
            since = since or time.time() - 1.0
            if time.time() - since >= 5.0:
                return since
        else:
            since = None
    return None


def back_for_good(w, until):
    """(first, good): when the light first went in for 5 s, and when it went in and was still in 20 s later, or None.
    They differ when the light comes and goes: the scan for the fibre can pass over it for 5 s, and after a lift the
    autopilot's tracking brings the star back before its new search moves it out again."""
    first = good = wait_fibre(w, until)
    while good is not None and light(w, 20.0) < 0.15:
        good = wait_fibre(w, until)
    return first, good


def searching(w):
    r = w.ask(w.fs_port, "FS.status", 1000)
    return isinstance(r, dict) and r.get("state") == "SEARCHING"


def drive(w, vy, seconds):
    cmd = "RC.track" if w.rc["Sinistra"].state == 4 else "RC.translate"
    end = time.time() + seconds
    while time.time() < end:
        w.ask(w.rc["Sinistra"].port, "%s 1,0,%g,0,0,0,0,0" % (cmd, vy))
        time.sleep(0.5)
    w.ask(w.rc["Sinistra"].port, "%s 1,0,0,0,0,0,0,0" % cmd)


def main():
    w = World()
    out = {"who": who, "what": what, "dir": w.dir}
    log = open(os.path.join(w.dir, "tool.txt"), "w", encoding="utf-8")
    p = None
    try:
        w.start()
        w.sim_sky_on()
        t0 = time.time()
        p = subprocess.Popen(tool_cmd(w), env=w.env(), stdout=log, stderr=subprocess.STDOUT)
        if what in ("drive", "stop", "fsm"):
            while time.time() - t0 < LIMIT_S and not searching(w) and p.poll() is None:
                time.sleep(0.5)
            if not searching(w):
                out["note"] = "the search never started"
            else:
                out["disturbed_at_s"] = round(time.time() - t0, 1)
                if what == "drive":
                    drive(w, 12.0, 6.0)
                    time.sleep(2.0)
                    drive(w, -12.0, 6.0)
                elif what == "stop":
                    w.ask(w.rc["Sinistra"].port, "RC.translate 1,0,0,0,0,0,0,0")
                    t1 = time.time()
                    while time.time() - t1 < 60 and p.poll() is None:
                        time.sleep(0.5)
                    out["ended_after_s"] = round(time.time() - t1, 1) if p.poll() is not None else None
                    time.sleep(20.0)
                    out["sinistra_stays_stopped"] = w.rc["Sinistra"].state != 4 and not w.rc["Sinistra"].moving()
                    out["navis_tracks"] = w.rc["Navis"].state == 4
                    out["tool_exit"] = p.poll()
                    raise Done()
                else:
                    w.kill("fsm")
                    time.sleep(1.0)
                    w.spawn("fsm")
                t1 = time.time()
                first, got = back_for_good(w, t0 + LIMIT_S)
                if first is not None:
                    out["first_back_s"] = round(first - t1, 1)
                out["fibre_after_disturbance_s"] = None if got is None else round(got - t1, 1)
                out["fibre_at_s"] = None if got is None else round(got - t0, 1)
        else:
            first, got = back_for_good(w, t0 + LIMIT_S)
            out["fibre_at_s"] = None if got is None else round(got - t0, 1)
            if what in ("carry", "lift") and got is not None:
                time.sleep(20.0)
                out["light_before_carry"] = round(light(w, 5.0), 2)
                if what == "carry":
                    w.rc["Sinistra"].carry(yaw_arcsec=1800.0, el_arcsec=-600.0, y_mm=60.0, seconds=4.0)
                else:
                    w.rc["Sinistra"].lift(6.0, turn_deg=3.0)
                t1 = time.time()
                time.sleep(5.0)
                out["light_just_after_carry"] = round(light(w, 2.0), 2)
                first, back = back_for_good(w, t1 + 400.0)
                if first is not None:
                    out["first_back_s"] = round(first - t1, 1)
                out["fibre_after_disturbance_s"] = None if back is None else round(back - t1, 1)
        if out.get("fibre_at_s") is not None or out.get("fibre_after_disturbance_s") is not None:
            out["light_at_end"] = round(light(w, 10.0), 2)
        out["tool_exit"] = p.poll()
    except Done:
        pass
    finally:
        if p is not None and p.poll() is None:
            stop = tool_cmd(w)[:3] + ["stop"]
            subprocess.run(stop, env=w.env(), stdout=log, stderr=subprocess.STDOUT, timeout=120)
            if p.poll() is None:
                p.kill()
        log.close()
        w.stop()
    print(json.dumps(out), flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
