"""
From a chosen star to its light in the fibre, on simulated robots: python -u test_chain.py [chain] [faults] [elevation]

chain      star_to_fibre.py run --go from nothing (cameras off, robots idle) to light in the fibre, then watch, then stop
faults     the same, and while the star is in the fibre: servers that do not answer for some seconds, plate solvers
           that are restarted, a target server that has forgotten the star, no solved images from Navis, the LEDs covered
elevation  the telescope leans the other way than the config says: the robot must not run away
calibration  the star tracker pixel measured while the star is in the fibre, saved, and used by the next search
operator   somebody stops a robot directly; a stop that is lost on the way; moving a deputy that is tracking
manual     (2026-12-18) the deputy starts where Navis's camera cannot see its LEDs: the run waits at the LED step while
           people move it, first with the GUI's buttons while it tracks, then by lifting and carrying it; it is set
           down turned, tracks again by itself, and the run goes on to the fibre. Then: a deputy stopped by somebody
           while the run waits ends the run, and is left standing
early      (2026-12-18) the deputy lifted while it turns to the star, before the run asks for it: the run waits until it
           stands again, turns it to the star again, and goes on (here to the end of the pupil alignment)
stopped    (2026-12-18) nothing moves a deputy that somebody has stopped: its pupil alignment used to translate it on and
           on (Stop pressed after the run, lifted, Stop pressed while a run waits for the alignment); the state machine
           now stops the alignment by itself, the run ends and says why, and the same command brings it back
recover    (2026-12-21) interrupted after the deputy is in place, the run tries again by itself instead of ending:
           Sinistra lifted while the fine lock holds the star; the star gone from the FI camera for 100 s (a cloud);
           Navis lifted during the pupil alignment, then with --recover 1 a second interruption ends the run; Sinistra
           stopped by somebody during the search still ends the run at once, and it is left standing
level      (2026-12-21) sloping ground, the telescope's altitude moving with the body's tilt: turning with --from stars
           (levelling while it turns, as on the night outside) does not stop it for a wrong elevation direction any
           more; the whole run levels first (legs lowered, no leg higher than before) and then turns; legs too short
           for the slope: the tilt it has becomes the target, no leg goes further, and it tracks all the same; an
           older robot_driver (no levelling target in RC.status). PYXIS_STAR_TO_FIBRE=path runs another version.
piezo      (2026-12-21) the piezo driver without power: the run stops before the fine lock and says so; with power
           the test passes
single     (2026-12-20) stop --robot NAME, the 3-D view's Stop of one robot: the deputy alone (its pupil alignment, move
           to a distance, tracking and LEDs; Navis goes on tracking), Navis alone (the deputy goes on tracking and
           aligning), both as before, and a robot that is not in this run (nothing sent at all)
"""
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

import numpy as np

import world
from world import World, REPO

TOOL = os.environ.get("PYXIS_STAR_TO_FIBRE") or os.path.join(REPO, "tools", "night", "star_to_fibre.py")   # another version
failures = []


def check(ok, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if ok else "FAIL", what), flush=True)
    if not ok:
        failures.append(what)


def tool(w, *a, timeout=1500, quiet=False):
    """Run star_to_fibre.py; returns (exit code, text)."""
    p = subprocess.Popen([sys.executable, "-u", TOOL] + [str(v) for v in a], env=w.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    out, end = [], time.time() + timeout
    for line in p.stdout:
        out.append(line)
        if not quiet:
            print("    " + line.rstrip(), flush=True)
        if time.time() > end:
            p.kill()
            out.append("TIMEOUT")
    return p.wait(), "".join(out)


def light(w, seconds):
    """Part of the light that gets into the fibre, averaged; and the part of the time with more than half of it."""
    v, end = [], time.time() + seconds
    while time.time() < end:
        v.append(w.in_fibre())
        time.sleep(0.05)
    return float(np.mean(v)), float(np.mean(np.array(v) > 0.5))


def mean_distance(w, seconds=4):
    p, end = [], time.time() + seconds
    while time.time() < end:
        p.append(w.fi.spot() - w.fibre)
        time.sleep(0.05)
    return float(np.hypot(*np.mean(p, 0)))


def to_fibre(w):
    ra, dec = w.star
    code, text = tool(w, "status")
    check(code == 0 and "[好]" not in text.split("robots")[0], "status works before anything is on")
    code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec))
    check(code == 0 and "预览" in text and w.ts.ra == 0 and not w.rc["Navis"].on, "preview sends nothing")
    t0 = time.time()
    code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go")
    print("took %.0f s" % (time.time() - t0))
    check(code == 0, "the whole chain runs through")
    d = mean_distance(w)
    check(d < 0.8, "the star is %.2f FI pixels from the real fibre (the target started %.1f off)" % (d, math.hypot(3.2, 2.1)))
    part, time_in = light(w, 20)
    check(part > 0.5, "%.0f %% of the light goes in; %.0f %% of the time more than half of it" % (100 * part, 100 * time_in))
    check((w.ask(w.fs_port, "FS.status") or {}).get("centre_from") == "the calibration in fi_search.toml", "FS.status says where the search started")
    check(w.sc.params["width"] == 100 and w.sc.params["exptime"] == 3000.0, "science camera put back as it was")
    return code == 0


def standing(w):
    a = {n: r.angles() for n, r in w.rc.items()}
    time.sleep(3)
    return all(not r.moving() and max(abs(p - q) for p, q in zip(a[n], r.angles())) < 5 for n, r in w.rc.items())


def begin(**k):
    w = World(**k)
    print("\nfiles: %s" % w.dir, flush=True)
    w.start()
    w.sim_sky_on()
    return w


def chain():
    w = begin()
    try:
        if not to_fibre(w):
            return
        tool(w, "watch", "--every", 3, "--seconds", 8)
        t0 = time.time()
        code, text = tool(w, "run", "--go")
        check(code == 0 and time.time() - t0 < 40, "the same command again finds everything done (%.0f s)" % (time.time() - t0))
        code, text = tool(w, "stop")
        check(code == 0 and standing(w), "stop: both robots standing")
        check(w.fi.flag == 0 and not w.cm.flash, "fine lock and LEDs off")
    finally:
        w.stop()


def faults():
    w = begin()
    try:
        ra, dec = w.star
        code, _ = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", quiet=True)
        check(code == 0, "chain done")
        if code:
            return

        def after(what, wait, need=0.4):
            time.sleep(wait)
            parts = []                  # up to 40 s to come back: the light also dips by itself, see "without faults"
            while not parts or (parts[-1] <= need and len(parts) < 4):
                parts.append(light(w, 10)[0])
            part = parts[-1]
            states = {n: w.rc[n].st for n in w.rc}
            fs = w.ask(w.fs_port, "FS.status") or {}
            check(part > need and states == {"Navis": 3, "Sinistra": 3} and fs.get("state") == "HOLDING",
                  "%s: %s %% of the light goes in (10 s each); states %s, %s %s" % (
                      what, "/".join("%.0f" % (100 * p) for p in parts), states, fs.get("state"), fs.get("note")))
        base = [100 * light(w, 10)[0] for _ in range(18)]
        print("%s  without faults, 18 x 10 s: %s %%" % (time.strftime("%H:%M:%S"), " ".join("%.0f" % b for b in base)), flush=True)
        for name, s in (("Sinistra's robot controller", w.rc["Sinistra"]), ("the target server", w.ts), ("Navis's star tracker", w.fst), ("the coarse metrology camera", w.cm)):
            s.silent(3.0)
            after("%s silent for 3 s" % name, 8)
        w.ts.ra = w.ts.dec = 0.0        # it has been restarted
        time.sleep(15)
        check(w.rc["Sinistra"].st == 3 and w.rc["Navis"].st == 3, "target server restarted (0, 0): the robots go on tracking")
        w.ts.ra, w.ts.dec = ra, dec
        after("target set again", 5)
        for name in ("Navis", "Sinistra"):
            w.kill("ps_" + name)
            time.sleep(2)
            w.spawn("ps_" + name)
            while w.ask(w.ps_port[name], "PS.status", 1000) is None:
                time.sleep(0.2)
            # the simulated sky must go on from where the robot points: only possible from here, not in reality needed
            resume(w, name)
            after("plate solver of %s restarted" % name, 45)
        w.cm.offset[1] += 25.0         # somebody pushes: the light does not get in any more until the alignment has caught up
        after("pupil 25 mm off", 60)
        w.cm.flash = False
        after("LED flash off for 10 s (nothing new from the LEDs)", 10)
        w.cm.flash = True
        tool(w, "watch", "--every", 3, "--seconds", 5)
        code, _ = tool(w, "stop")
        check(code == 0 and standing(w), "stop: both robots standing")
    finally:
        w.stop()


def resume(w, name):
    """Switch the simulated sky of a restarted plate solver on so that the pointing is what it was."""
    import json
    p = os.path.join(w.dir, "plate_solver", "sim_sky", "sim_sky_2026-10-08.json")
    with open(p) as f:
        s = json.load(f)
    sky = w._true_sky()
    if name == "Sinistra":
        now = sky.pointing()
        keep = dict(s["base"])
        s["base"]["ra"], s["base"]["dec"] = now["ra"], now["dec"]
    else:
        keep = dict(s["base"])
        o = w.rc["Navis"]
        # Navis was on the star, its present offset away
        import sim_sky
        alt, az = sim_sky.altaz(w.ts.ra, w.ts.dec, time.time())
        s["base"]["ra"], s["base"]["dec"] = sim_sky.radec(alt - o.alt / 3600.0, az - o.az / 3600.0, time.time())
    with open(p, "w") as f:
        json.dump(s, f)
    r = w.ask(w.ps_port[name], "PS.sim_sky 1,60", 5000)
    assert r and r["ok"], r
    s["base"] = keep
    with open(p, "w") as f:
        json.dump(s, f)


def elevation():
    w = begin()
    try:
        ra, dec = w.star
        s = w.rc["Sinistra"]
        s.el_dir = 1        # the config says +1, the goniometer does the opposite, and the (simulated) plate solver sees that
        w.kill("ps_Sinistra")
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
        e0 = s.angles()[1]
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go")
        turned = abs(s.angles()[1] - e0) * world.EL_STEP / 3600.0
        check(code == 1 and "set_el_dir" in text and standing(w), "stops and says why; the telescope moved %.2f degrees the wrong way" % turned)
        check(turned < 4.0, "not far")
    finally:
        w.stop()


def operator():
    w = begin()
    try:
        ra, dec = w.star
        process = lambda: str(w.ask(w.fsm_port, "fsm_status ST")).split("'Sinistra': <StarTrackerState.")[1].split(":")[0]
        code, _ = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "track", quiet=True)
        check(code == 0 and process() == "SLEW_CLOSE", "tracking")
        r = w.ask(w.fsm_port, "goto_range Sinistra 1300", 6000)
        check("Not started" in str(r), "state machine refuses to drive a tracking deputy: %s" % r)
        w.ask(w.rc["Sinistra"].port, "RC.stop")
        time.sleep(8)
        check(process() == "STOP" and not w.rc["Sinistra"].moving() and w.rc["Sinistra"].state == 2, "somebody else's RC.stop: the process says STOP (%s) and the robot is left alone" % process())
        check(w.rc["Navis"].st == 3 and w.rc["Navis"].state == 4, "Navis goes on tracking")
        code, _ = tool(w, "run", "--go", "--to", "track", quiet=True)
        check(code == 0, "the same command brings it back")
        w.rc["Sinistra"].silent(5.0)
        t0 = time.time()
        w.ask(w.fsm_port, "stop_STprocess Sinistra", 8000)
        while (w.rc["Sinistra"].state == 4 or w.rc["Sinistra"].moving()) and time.time() - t0 < 30:
            time.sleep(0.1)
        check(time.time() - t0 < 12, "a stop the robot did not answer is repeated: standing after %.1f s" % (time.time() - t0))
        s = w.rc["Sinistra"].port       # tracking started by hand, as on 9 December: the state machine's process says STOP
        time.sleep(3)                   # a stop without an answer wins until it has been confirmed
        w.ask(s, "RC.track 0,0,0,0,0,0,0,0")
        time.sleep(1)
        r = w.ask(w.fsm_port, "goto_range Sinistra 1300", 6000)
        check("ROBOT_TRACK" in str(r) and w.rc["Sinistra"].state == 4, "refused also when tracking was started by hand: %s" % r)
        w.ask(w.fsm_port, "stop_STprocess Sinistra", 8000)
        w.ask(s, "RC.track 0,0,0,0,0,0,0,0")
        time.sleep(4)
        check(w.rc["Sinistra"].state == 4, "started by hand right after an answered stop: goes on")
        code, _ = tool(w, "stop")
        check(code == 0 and standing(w), "stop: both robots standing")
    finally:
        w.stop()


def calibration():
    """The star is not where the calibration of 2025 says (as in far); afterwards the next search starts in the right place."""
    w = begin(hidden=(95.0, 20.0))
    try:
        ra, dec = w.star
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "search", "--rings", "8")
        first = w.ask(w.fs_port, "FS.status")
        check(code == 0 and "新标定像素" in text and "还没有用科学相机确认" in text, "found (point %s); the new pixel is reported" % first["point"])
        check("fi_search.toml 里的标定" in text, "the default is still the one in fi_search.toml")
        code, text = tool(w, "run", "--go")
        c = w.ask(w.fs_port, "FS.calibration")
        true = w.true_pixel()
        new = c["proposed"]
        d = math.hypot(*(np.array(new["pixel"]) - true))
        check(code == 0 and "科学相机确认过" in text and new["in_fibre"] and new["simulated"], "measured again after FS.fibre")
        check(d < 1.0, "pixel %s, really (%.1f, %.1f): %.2f px = %.0f arcsec off; spread %.1f px, %d s" % (new["pixel"], true[0], true[1], d, 14.2 * d, new["spread_px"], new["seconds"]))
        check(abs(c["default"]["pixel"][0] - true[0]) > 5, "default not changed: %s" % c["default"])
        code, text = tool(w, "calibration", "--save")
        check(code == 0 and "存好了" in text, "saved")
        tool(w, "stop", quiet=True)
        w.kill("fs")                    # the next night: the servers have been restarted, last_found.json is too old
        w.spawn("fs")
        while w.ask(w.fs_port, "FS.status", 1000) is None:
            time.sleep(0.2)
        check("saved on" in w.ask(w.fs_port, "FS.forget")["message"], "after a restart the saved one is the default")
        code, text = tool(w, "run", "--go", "--to", "search", "--rings", "4")
        r = w.ask(w.fs_port, "FS.status")
        check(code == 0 and "saved on" in r["centre_from"] and r["point"] <= 2, "the next search starts there: found at point %s (first time: %s)" % (r["point"], first["point"]))
        code, text = tool(w, "calibration", "--discard")
        check(code == 0 and w.ask(w.fs_port, "FS.calibration")["proposed"] is None, "discard")
        code, text = tool(w, "calibration", "--undo")
        check(code == 0 and "fi_search.toml" in w.ask(w.fs_port, "FS.calibration")["default"]["from"], "undo")
        code, text = tool(w, "calibration", "--save")
        check(code == 1 and "没有成功" in text, "nothing to save: says so")
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def far():
    """The star is not where the calibration says: found with 8 rings, not with 4. And no light from the fibre at all."""
    w = begin(hidden=(95.0, 20.0))
    try:
        ra, dec = w.star
        w.sc.light = 0.0
        # --recover 0: no light at all is an interruption since 8c31ecc (clouds pass), which would try again 10 times
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--recover", "0")
        check("8 圈" in text and "找到了" in text, "found with the larger spiral")
        check(code == 1 and "都看不到光" in text and w.fi.target[2] == [633.0, 632.0] and w.sc.params["width"] == 100, "no light: says so, target and science camera put back")
        w.sc.light = 350.0
        code, text = tool(w, "run", "--go")
        check(code == 0 and "已经好了：星在光纤相机上" in text, "light switched on: the same command goes on from there")
        tool(w, "stop", quiet=True)
        w.sc.light = 0.0
        tool(w, "run", "--go", "--to", "search", quiet=True)
        r = w.ask(w.fs_port, "FS.status")
        check(r["state"] == "HOLDING" and r["points"] <= 81 and "where the star was found" in r.get("centre_from", ""), "next search starts where the star was last found (%s, point %s)" % (r.get("centre_from"), r.get("point")))
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def read_progress(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def wait_for(what, timeout):
    end = time.time() + timeout
    while time.time() < end:
        r = what()
        if r:
            return r
        time.sleep(0.2)
    return what()


def manual():
    w = begin()
    try:
        ra, dec = w.star
        s, nav = w.rc["Sinistra"], w.rc["Navis"]
        w.cm.offset[1] = -900.0                     # far to the side: the camera on Navis cannot see the LEDs
        progress = os.path.join(w.dir, "progress.json")
        result = []
        run = threading.Thread(target=lambda: result.append(tool(
            w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--name", "Test star", "--go", "--progress", progress, "--place-wait", 12)))
        t0 = time.time()
        run.start()
        p = wait_for(lambda: read_progress(progress).get("wait") == "place" and read_progress(progress), 400)
        check(p and p.get("step") == "align" and not result, "the run waits at the LED step instead of failing (%.0f s)" % (time.time() - t0))
        check(s.state == 4 and s.st == 3 and nav.state == 4 and nav.st == 3, "both track while it waits")
        time.sleep(15)
        p = read_progress(progress)
        check(not result and p.get("wait") == "place" and not (p.get("place") or {}).get("leds_seen"), "15 s later: still waiting, no LEDs")

        # 1. moved with the GUI's Y buttons while it tracks: RobotControlWidget now sends RC.track with the velocity
        h0 = w.cm.sideways()[1]
        tracked, end = True, time.time() + 12
        w.ask(s.port, "RC.track 1,0,15,0,0,0,0,0")
        while time.time() < end:
            tracked = tracked and s.state == 4 and s.st == 3
            time.sleep(0.1)
        w.ask(s.port, "RC.track 1,0,0,0,0,0,0,0")
        h1 = w.cm.sideways()[1]
        check(tracked and s.state == 4 and s.st == 3 and abs(h1 - h0) > 50,
              "moved %.0f mm sideways with the Y button: it tracked all the time" % (h1 - h0))
        check(not result and read_progress(progress).get("wait") == "place", "the run goes on waiting")

        # 2. lifted, carried in front of the camera, and set down 6 degrees turned
        s.lift(6.0, turn_deg=6.0)
        w.cm.offset[1] += -40.0 - w.cm.sideways()[1]       # 40 mm off the line: in the camera's view
        wait_for(lambda: s.fault and w.ask(w.fsm_port, "fsm_status ST"), 10)
        check(bool(s.fault) and s.state == 2, "lifted: Sinistra stops tracking by itself (%s)" % s.fault[:40])
        p = wait_for(lambda: read_progress(progress).get("wait") == "retrack" and read_progress(progress), 60)
        check(p and p.get("robot") == "Sinistra" and not result, "set down: the run starts tracking it again (not ended)")
        wait_for(lambda: result, 900)
        run.join(5)
        code, text = result[0] if result else (None, "")
        check(code == 0, "the whole chain runs through (exit %s, %.0f s)" % (code, time.time() - t0))
        check("被抬起或倾斜了" in text and "重新开始跟踪" in text, "it says that Sinistra was lifted and tracks again")
        d = mean_distance(w)
        check(d < 0.8, "the star is %.2f FI pixels from the real fibre" % d)
        part, _ = light(w, 10)
        check(part > 0.5, "%.0f %% of the light goes in" % (100 * part))
        p = read_progress(progress)
        check(p.get("done") and p.get("step") == "fibre" and not p.get("failed"), "progress file: done")

        # 3. stopped by somebody while a run waits for the LEDs: the run ends, the robot is left standing
        code, _ = tool(w, "stop", quiet=True)
        check(code == 0 and standing(w), "stop: both standing")
        w.cm.offset[1] = -900.0
        result.clear()
        run = threading.Thread(target=lambda: result.append(tool(w, "run", "--go", "--progress", progress, "--place-wait", 12, quiet=True)))
        run.start()
        p = wait_for(lambda: read_progress(progress).get("wait") == "place" and not result and read_progress(progress), 400)
        check(bool(p), "tracking again, waiting for the LEDs")
        w.ask(s.port, "RC.stop")                    # the GUI's Stop button
        wait_for(lambda: result, 30)
        code, text = result[0] if result else (None, "")
        check(code == 1 and "是有人让它停的" in text, "Sinistra stopped by somebody: the run ends and says why")
        time.sleep(3)
        check(s.state == 2 and not s.moving() and nav.state == 4, "Sinistra is left standing; Navis goes on tracking")
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def early():
    w = begin()
    try:
        ra, dec = w.star
        s = w.rc["Sinistra"]
        progress = os.path.join(w.dir, "progress.json")
        result = []
        run = threading.Thread(target=lambda: result.append(tool(
            w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "align", "--progress", progress)))
        t0 = time.time()
        run.start()
        turning = wait_for(lambda: s.state == 4 and s.st >= 1, 300)
        check(bool(turning), "Sinistra starts turning to the star (%.0f s)" % (time.time() - t0))
        time.sleep(2)
        s.lift(8.0, turn_deg=3.0)
        t1 = time.time()
        p = wait_for(lambda: read_progress(progress).get("wait") == "set_down" and read_progress(progress), 30)
        check(bool(p) and p.get("robot") == "Sinistra" and p.get("step") == "track" and not result,
              "lifted while it turns: the run waits for it to be set down instead of ending")
        p = wait_for(lambda: read_progress(progress).get("wait") == "retrack" and read_progress(progress), 60)
        check(bool(p) and time.time() - t1 > 8 + SET_DOWN_S - 1,
              "set down and still for 10 s: it is turned to the star again (%.0f s after the lift)" % (time.time() - t1))
        wait_for(lambda: result, 600)
        run.join(5)
        code, text = result[0] if result else (None, "")
        check(code == 0 and "被抬起或倾斜了" in text and "放下了" in text,
              "the run goes on through the pupil alignment (exit %s, %.0f s)" % (code, time.time() - t0))
        check(s.state == 4 and s.st == 3 and not read_progress(progress).get("wait"), "Sinistra tracks; the run asks for nothing")
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def fsm_process(w, kind, robot="Sinistra"):
    """State of a process of the state machine ("ST" or "CM"): "STOP", "SLEW_CLOSE", "TRACKING", ... or "?"."""
    try:
        return str(w.ask(w.fsm_port, "fsm_status %s" % kind, 3000)).split("'%s': <" % robot)[1].split(">")[0].split(".")[1].split(":")[0]
    except IndexError:
        return "?"


def stopped():
    w = begin()
    try:
        ra, dec = w.star
        s, nav = w.rc["Sinistra"], w.rc["Navis"]
        progress = os.path.join(w.dir, "progress.json")

        def pushes(since):
            """Alignment steps sent to Sinistra after `since` that would move it (not zero)."""
            return [m for t, m in list(s.seen) if t > since and m.startswith("RC.receive_AlignmentError")
                    and any(abs(float(v)) > 1e-9 for v in m.split(None, 1)[1].split(","))]

        def gui_stop():
            """What the Stop button on Sinistra's Robot Control tab sends to the robot (stop_button_func, then the Level
            button's command). From 2026-12-18 the GUI also stops the alignment through the state machine (test_jog.py):
            left out here, so that this is what the state machine does by itself, as with a panel or an older GUI."""
            w.ask(s.port, "RC.translate 1,0,0,0,0,0,0,0")
            w.ask(s.port, "RC.translate 0,0,0,0,0,0,0,0")

        code, _ = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--progress", progress, quiet=True)
        check(code == 0 and fsm_process(w, "CM") == "TRACKING", "chain done; the pupil alignment stays on (exit %s)" % code)
        if code:
            return

        # 1. stopped after the run, the alignment on
        time.sleep(5)
        y0, z0, t1 = s.y_mm, s.z_mm, time.time()
        gui_stop()
        off = wait_for(lambda: fsm_process(w, "CM") == "STOP", 15)
        check(bool(off), "Stop: the state machine stops its pupil alignment (%.1f s)" % (time.time() - t1))
        time.sleep(max(0.0, t1 + 8 - time.time()))
        y8, z8 = s.y_mm, s.z_mm
        time.sleep(max(0.0, t1 + 30 - time.time()))
        moved, later = math.hypot(s.y_mm - y0, s.z_mm - z0), math.hypot(s.y_mm - y8, s.z_mm - z8)
        late = pushes(t1 + 1.5)
        check(moved < 2.0 and later < 0.05 and not late and not s.moving(),
              "Sinistra moved %.2f mm in all, %.3f mm after the first 8 s; %d alignment steps that would move it after "
              "1.5 s (there used to be some 6 a second, and 4 mm a minute)" % (moved, later, len(late)))
        check(s.state == 2 and not s.moving() and nav.state == 4 and nav.st == 3, "Sinistra is left standing; Navis goes on tracking")

        # 2. the same command brings it back
        t0 = time.time()
        code, _ = tool(w, "run", "--go", "--progress", progress, quiet=True)
        check(code == 0 and fsm_process(w, "CM") == "TRACKING", "the same command brings it back to the fibre (exit %s, %.0f s)" % (code, time.time() - t0))
        part, _ = light(w, 10)
        check(part > 0.5, "%.0f %% of the light goes in" % (100 * part))

        # 3. lifted, the alignment on: nothing drives it in the air
        t1 = time.time()
        s.lift(6.0, turn_deg=2.0)
        off = wait_for(lambda: fsm_process(w, "CM") == "STOP", 15)
        check(bool(off) and bool(s.fault), "lifted: it stops tracking by itself, and its pupil alignment is stopped (%.1f s)" % (time.time() - t1))
        late = pushes(t1 + 1.5)
        check(not late and not s.moving(), "no alignment step that would move it after 1.5 s (%d)" % len(late))

        # 4. set down; run again, and stopped while the run waits for the pupil alignment
        time.sleep(max(0.0, t1 + 8 - time.time()))
        w.cm.offset[1] += 30.0             # 30 mm to the side: the alignment has some way to go
        result = []
        run = threading.Thread(target=lambda: result.append(tool(w, "run", "--go", "--to", "align", "--progress", progress, quiet=True)))
        run.start()
        p = wait_for(lambda: read_progress(progress).get("wait") == "align" and read_progress(progress), 600)
        check(bool(p) and not result and s.state == 4, "tracking again; the pupil alignment has started")
        time.sleep(3)
        y0, z0, t1 = s.y_mm, s.z_mm, time.time()
        gui_stop()
        wait_for(lambda: result, 30)
        took = time.time() - t1
        code, text = result[0] if result else (None, "")
        check("清掉被抬起时留下的故障" in text, "the run first clears the fault the lift left (as the GUI's Start does)")
        check(code == 1 and "是有人让它停的" in text and took < 10, "the run ends and says why (exit %s, %.1f s)" % (code, took))
        time.sleep(3)
        moved = math.hypot(s.y_mm - y0, s.z_mm - z0)
        late = pushes(t1 + 1.5)
        check(moved < 2.0 and not late and not s.moving() and fsm_process(w, "CM") == "STOP" and s.state == 2,
              "Sinistra moved %.2f mm after the Stop; %d alignment steps that would move it after 1.5 s; alignment %s"
              % (moved, len(late), fsm_process(w, "CM")))
        check(nav.state == 4 and nav.st == 3, "Navis goes on tracking")
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def single():
    w = begin()
    try:
        ra, dec = w.star
        s, nav = w.rc["Sinistra"], w.rc["Navis"]

        def still(robot, seconds):
            """How far the robot moved in `seconds` (mm sideways and up, and step counts of its turn and goniometer)."""
            y0, z0, a0 = robot.y_mm, robot.z_mm, robot.angles()
            time.sleep(seconds)
            return max(abs(robot.y_mm - y0), abs(robot.z_mm - z0)), max(abs(p - q) for p, q in zip(a0, robot.angles()))

        def searching():
            return bool((w.ask(w.fs_port, "FS.status") or {}).get("running"))

        # 1. the deputy alone, while the search holds the star and the pupil alignment is on
        code, _ = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "search", quiet=True)
        check(code == 0 and fsm_process(w, "CM") == "TRACKING" and searching() and w.cm.flash,
              "ready: search holding, pupil alignment and LEDs on (exit %s)" % code)
        if code:
            return
        code, text = tool(w, "stop", "--robot", "Sinistra")
        check(code == 0 and "只停 Sinistra" in text, "stop --robot Sinistra: exit %s" % code)
        check(s.state == 2 and s.st == 0 and not any(s.vel[k] for k in ("x", "y", "z", "yaw", "el")),
              "Sinistra: ROBOT_TRANSLATE, ST_IDLE, zero velocity (%s, %s)" % (s.state, s.st))
        check(fsm_process(w, "CM") == "STOP" and fsm_process(w, "ST") == "STOP",
              "its pupil alignment and its star tracker process are stopped (CM %s, ST %s)" % (fsm_process(w, "CM"), fsm_process(w, "ST")))
        check(not w.cm.flash and not searching(), "LEDs off; the search stopped")
        check(nav.state == 4 and nav.st == 3 and fsm_process(w, "ST", "Navis") == "SLEW_CLOSE",
              "Navis goes on tracking (%s, %s, %s)" % (nav.state, nav.st, fsm_process(w, "ST", "Navis")))
        mm, steps = still(s, 20)
        check(mm < 0.05 and steps < 5 and not s.moving(), "20 s later Sinistra has not moved (%.3f mm, %.0f steps)" % (mm, steps))
        code, text = tool(w, "stop", "--robot", "Sinistra")
        check(code == 0 and "！" not in text and s.state == 2 and nav.state == 4, "the same again: exit %s, nothing goes wrong" % code)

        # 2. Navis alone: the deputy goes on tracking, aligning, its LEDs flashing
        code, _ = tool(w, "run", "--go", "--to", "search", quiet=True)
        check(code == 0 and s.state == 4 and s.st == 3 and fsm_process(w, "CM") == "TRACKING", "the same run brings Sinistra back (exit %s)" % code)
        code, text = tool(w, "stop", "--robot", "Navis")
        check(code == 0 and "只停 Navis" in text, "stop --robot Navis: exit %s" % code)
        check(nav.state == 2 and nav.st == 0 and fsm_process(w, "ST", "Navis") == "STOP", "Navis stands (%s, %s)" % (nav.state, nav.st))
        mm, steps = still(nav, 5)
        check(steps < 5 and not nav.moving(), "and does not turn (%.0f steps in 5 s)" % steps)
        check(s.state == 4 and s.st == 3 and fsm_process(w, "ST") == "SLEW_CLOSE", "Sinistra goes on tracking (%s, %s)" % (s.state, s.st))
        check(fsm_process(w, "CM") == "TRACKING" and w.cm.flash, "its pupil alignment and LEDs stay on (CM %s)" % fsm_process(w, "CM"))
        check(not searching(), "the search stopped")

        # 3. both, as before
        code, text = tool(w, "stop")
        check(code == 0 and standing(w) and s.state == 2 and nav.state == 2, "stop: both standing (exit %s)" % code)
        check(fsm_process(w, "CM") == "STOP" and not w.cm.flash, "pupil alignment and LEDs off")

        # 4. a robot that is not in this run: nothing at all is sent. Every address points at one server that notes
        # every request; the same with plain "stop" shows that it would see them.
        class Recorder(world.Server):
            def handle(self, m):
                return {"error": "_Map_base::at"}
        rec = Recorder()
        o = json.loads(w.env()["PYXIS_NIGHT_OVERRIDE"])
        for name, entry in o.items():
            if "port" in entry:
                entry["port"] = rec.port
            for v in entry.values():
                if isinstance(v, dict):
                    v["port"] = rec.port
                    if "search_port" in v:
                        v["search_port"] = rec.port
        env = dict(w.env(), PYXIS_NIGHT_OVERRIDE=json.dumps(o))

        def run(*a):
            p = subprocess.run([sys.executable, "-u", TOOL] + list(a), env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)
            return p.returncode, p.stdout + p.stderr
        code, text = run("stop", "--robot", "Dextra")
        time.sleep(1)
        check(code == 2 and "什么都没发" in text and not rec.seen, "stop --robot Dextra: exit %s, %d requests sent (%s)" % (code, len(rec.seen), text.strip()[:80]))
        code, text = run("stop")
        check(len(rec.seen) > 3, "the same server sees a plain stop's requests (%d)" % len(rec.seen))
        rec.quit = True
    finally:
        w.stop()


def recover():
    w = begin()
    try:
        ra, dec = w.star
        s, nav = w.rc["Sinistra"], w.rc["Navis"]
        progress = os.path.join(w.dir, "progress.json")
        result = []

        def start(*extra):
            result.clear()
            if os.path.exists(progress):
                os.remove(progress)         # not the last run's
            run = threading.Thread(target=lambda: result.append(tool(
                w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--progress", progress, *extra, quiet=True)))
            run.start()
            return run

        def at(steps, timeout=900):
            return wait_for(lambda: (read_progress(progress).get("step") in steps and not read_progress(progress).get("wait")
                                     and read_progress(progress)) or result, timeout)

        def pushes(robot, since, until):
            """Alignment steps sent to Sinistra in [since, until] that would move it (not zero)."""
            return [m for t, m in list(s.seen) if since < t < until and m.startswith("RC.receive_AlignmentError")
                    and any(abs(float(v)) > 1e-9 for v in m.split(None, 1)[1].split(","))]

        def finished(what, t0, tries, timeout=1500):
            wait_for(lambda: result, timeout)
            code, text = result[0] if result else (None, "TIMEOUT")
            check(code == 0 and ("这次运行中途被打断了 %d 次，都自己恢复了" % tries) in text,
                  "%s: the run goes on to the fibre (exit %s, %.0f s, %d tries)" % (what, code, time.time() - t0, text.count("自动恢复，第")))
            part, _ = light(w, 10)
            check(part > 0.5, "%.0f %% of the light goes in" % (100 * part))
            p = read_progress(progress)
            check(p.get("done") and not p.get("failed"), "progress file: done, not failed")
            return text

        # 1. Sinistra lifted while the fine lock holds the star
        t0 = time.time()
        start()
        p = at(("lock", "fibre"))
        check(bool(p) and not result, "the run reaches the fine lock (%.0f s)" % (time.time() - t0))
        if result:
            return
        s.lift(6.0, turn_deg=2.0)
        t1 = time.time()
        p = wait_for(lambda: read_progress(progress).get("wait") in ("recover", "set_down") and read_progress(progress), 60)
        check(bool(p) and not result, "lifted: the run does not end, it tries again (%s)" % (p or {}).get("wait"))
        off = wait_for(lambda: fsm_process(w, "CM") == "STOP", 15)
        check(bool(off), "the pupil alignment is stopped (%.1f s)" % (time.time() - t1))
        back = wait_for(lambda: s.state == 4 and s.st >= 1, 300)
        late = pushes(s, t1 + 1.5, time.time())
        check(bool(back) and not late, "Sinistra tracks again (%.0f s after the lift); %d alignment steps that would move it "
              "before that" % (time.time() - t1, len(late)))
        text = finished("lifted during the lock", t0, 1)
        check("被抬起或倾斜了" in text and "先停下搜索和细锁" in text, "it says why, and that it stops the search and the lock first")

        # 2. a cloud: the star gone from the FI camera for 100 s while the fine lock is starting
        w.ask(w.fs_port, "FS.stop")
        w.ask(w.fi.port, "FI.enable_tiptiltservo 0")
        t0 = time.time()
        start()
        p = at(("lock",))
        check(bool(p) and not result, "search again, now the fine lock (%.0f s)" % (time.time() - t0))
        w.fi.hide = True
        t_hide = time.time()
        p = wait_for(lambda: read_progress(progress).get("wait") == "recover" and read_progress(progress), 200)
        check(bool(p) and not result and (p.get("recover") or {}).get("n") == 1,
              "no star on the FI camera: the run does not end, it tries again (%s)" % (p or {}).get("recover"))
        time.sleep(max(0.0, t_hide + 100 - time.time()))
        w.fi.hide = False
        wait_for(lambda: result, 1500)
        code, text = result[0] if result else (None, "TIMEOUT")
        tries = text.count("自动恢复，第")
        check(code == 0 and tries >= 1 and ("中途被打断了 %d 次，都自己恢复了" % tries) in text,
              "a cloud for 100 s: the run goes on to the fibre (exit %s, %.0f s, %d tries)" % (code, time.time() - t0, tries))
        part, _ = light(w, 10)
        check(part > 0.5, "%.0f %% of the light goes in" % (100 * part))

        # 3. Navis lifted during the pupil alignment; with --recover 1, Sinistra lifted in the search then ends the run
        code, _ = tool(w, "stop", quiet=True)
        check(code == 0 and standing(w), "stop: both standing")
        w.cm.offset[1] += 30.0             # 30 mm to the side: the alignment has some way to go
        t0 = time.time()
        start("--recover", 1)
        p = wait_for(lambda: (read_progress(progress).get("wait") == "align" and read_progress(progress)) or result, 900)
        check(bool(p) and not result, "the pupil alignment has started (%.0f s)" % (time.time() - t0))
        nav.lift(6.0)
        t1 = time.time()
        off = wait_for(lambda: fsm_process(w, "CM") == "STOP", 15)
        check(bool(off) and not result, "Navis lifted: Sinistra's pupil alignment is stopped, the run goes on (%.1f s)" % (time.time() - t1))
        p = at(("search",), 900)
        check(bool(p) and not result and nav.state == 4 and fsm_process(w, "CM") == "TRACKING",
              "Navis tracks again, Sinistra aligned again, now the search (%.0f s)" % (time.time() - t1))
        s.lift(6.0)
        wait_for(lambda: result, 120)
        code, text = result[0] if result else (None, "TIMEOUT")
        check(code == 1 and "已经自动恢复了 1 次（上限 1）" in text, "the second interruption ends the run (exit %s)" % code)
        check(read_progress(progress).get("failed"), "progress file: failed")
        tool(w, "stop", quiet=True)

        # 4. Sinistra stopped by somebody during the search: the run ends, no try again, it is left standing
        time.sleep(8)
        t0 = time.time()
        start()
        p = at(("search",), 900)
        check(bool(p) and not result, "the search runs (%.0f s)" % (time.time() - t0))
        w.ask(s.port, "RC.translate 1,0,0,0,0,0,0,0")      # the Stop button on Sinistra's Robot Control tab
        w.ask(s.port, "RC.translate 0,0,0,0,0,0,0,0")
        t1 = time.time()
        wait_for(lambda: result, 60)
        code, text = result[0] if result else (None, "TIMEOUT")
        check(code == 1 and "有人让它停的" in text and "自动恢复，第" not in text,
              "stopped by somebody: the run ends at once and does not try again (exit %s, %.1f s)" % (code, time.time() - t1))
        time.sleep(5)
        late = pushes(s, t1 + 3.0, time.time())
        check(s.state == 2 and not s.moving() and not late and nav.state == 4,
              "Sinistra is left standing (%d alignment steps that would move it); Navis tracks" % len(late))
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


SET_DOWN_S = 10.0       # as in star_to_fibre.py


def piezo():
    """2026-12-21: the piezo driver without power (the night outside): the run stops before the fine lock and says so;
    the search goes on holding the star; with power, the test passes and the lock comes on. The spot wanders less
    than usual here (jitter 3), so that wandering is not taken for a piezo that moves."""
    w = begin(jitter=3.0)
    try:
        ra, dec = w.star
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "search", quiet=True)
        check(code == 0, "the run reaches the search (exit %s)" % code)
        w.fi.dead = True
        code, text = tool(w, "run", "--go", "--from", "lock", "--to", "lock")
        fs = w.ask(w.fs_port, "FS.status") or {}
        check(code == 1 and "压电没通电或没反应" in text and w.fi.flag == 0,
              "no power on the piezos: the run stops before the fine lock and says so (exit %s)" % code)
        time.sleep(4)
        fs = w.ask(w.fs_port, "FS.status") or {}
        check(fs.get("state") == "HOLDING" and list(w.fi.volts) == [44.0, 44.0],
              "the search holds the star again, the piezos back where they were (%s, %s)" % (fs.get("state"), list(w.fi.volts)))
        w.fi.dead = False
        code, text = tool(w, "run", "--go", "--from", "lock", "--to", "lock")
        check(code == 0 and "压电小测试通过" in text and w.fi.flag == 2, "with power: the test passes and the fine lock locks (exit %s)" % code)
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def sloping(w, sinistra=(3000.0, -8000.0), navis=(-9000.0, 4000.0), height=20.0, targets=(0.0, 0.0)):
    """2026-12-21: both robots on sloping ground (arcsec), legs at `height` mm, the telescope's altitude moving with the
    body's pitch (as on the night outside: levelling raised the tube by 2.7 deg). Levelling target 0, or that of the
    configuration file for a robot whose RC.status does not give it (the program then reads the file)."""
    for name, g in (("Sinistra", sinistra), ("Navis", navis)):
        r = w.rc[name]
        r.set_height(height)
        r.ground, r.targets, r.tilt_alt = list(g), list(targets) if name == "Sinistra" else [0.0, 0.0], 1.0
        if not r.report_targets:
            with open(os.path.join(REPO, "servers", "robot_controller", "config", name + "RobotControl.toml"), encoding="utf-8") as f:
                text = f.read()
            r.targets = [float(re.search(r"(?m)^%s_target\s*=\s*(\S+)" % k, text).group(1)) for k in ("roll", "pitch")]
        r.leg_max = r.legs()
    return {n: r.legs() for n, r in w.rc.items()}


def level_error_deg(r):
    t = r.tilt()
    return math.hypot(t[0] - r.targets[0], t[1] - r.targets[1]) / 3600.0


def level():
    level_turn()
    if os.environ.get("PYXIS_STAR_TO_FIBRE"):
        return              # an older version: only the first part
    level_run()
    level_short()
    level_bottom()


def level_turn():
    # 1. as on the night: the robots turn to the star without the step "level" (--from stars): they level while they
    # turn, the altitude error grows by the tilt, and that must not be taken for a wrong elevation direction
    w = begin()
    try:
        ra, dec = w.star
        tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "target", quiet=True)
        # Sinistra stands so that the star's altitude error is about 0 before it levels (the star is 0.6 deg lower
        # than where it points, and so is its tube); levelling to a pitch of 8000" then moves the tube by 2.8 deg
        sloping(w, sinistra=(3000.0, -2160.0), targets=(0.0, 8000.0))
        e0 = {n: level_error_deg(r) for n, r in w.rc.items()}
        code, text = tool(w, "run", "--go", "--from", "stars", "--to", "track")
        check(code == 0 and "set_el_dir" not in text,
              "turning while it levels (%.1f / %.1f deg): no false alarm for the elevation direction, both track (exit %s)" % (
                  e0["Sinistra"], e0["Navis"], code))
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def level_run():
    # 2. the whole run: level first, then turn
    w = begin()
    try:
        ra, dec = w.star
        w.rc["Navis"].report_targets = False        # an older robot_driver on Navis
        h0 = sloping(w)
        progress = os.path.join(w.dir, "progress.json")
        seen, result = set(), []
        run = threading.Thread(target=lambda: result.append(tool(
            w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "track", "--progress", progress)))
        run.start()
        while run.is_alive():
            p = read_progress(progress)
            if p.get("wait") == "level":
                seen.add(p.get("robot"))
            time.sleep(0.3)
        code, text = result[0] if result else (None, "")
        lines = text.splitlines()
        first = lambda what: next((i for i, x in enumerate(lines) if what in x), 10 ** 6)
        check(code == 0 and "set_el_dir" not in text, "the whole run on the slope: exit %s" % code)
        check(seen == {"Sinistra", "Navis"}, "the 3-D view is told which robot levels (%s)" % sorted(seen))
        check(first("三条腿一起往下降") < first("[星敏感器解星图]") and first("Sinistra 调平了") < first("[星敏感器解星图]")
              and first("Navis 调平了") < first("[星敏感器解星图]"),
              "both are lowered and levelled before the star images are taken")
        over = {n: max(m - h for m, h in zip(r.leg_max, h0[n])) for n, r in w.rc.items()}
        check(all(v < 0.5 for v in over.values()), "no leg higher than before (most: %s mm)" % ", ".join(
            "%s %+.2f" % kv for kv in over.items()))
        err = {n: level_error_deg(r) for n, r in w.rc.items()}
        check(all(v < 0.25 for v in err.values()), "both level while they track (%s deg)" % ", ".join(
            "%s %.2f" % kv for kv in err.items()))
        check("旧版" in text, "Navis's older robot_driver: said, and the configuration file used")
        code, text = tool(w, "run", "--go", "--to", "track", quiet=True)
        check(code == 0 and "[先调平（只动腿）] 已经好了" in text, "the same command again: the step is done")
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def level_short():
    # 3. legs too short for the slope (4.4 deg): the tilt it has becomes the target; no leg goes further; it tracks
    w = begin()
    try:
        ra, dec = w.star
        h0 = sloping(w, sinistra=(0.0, 16000.0))      # 4.4 deg (the step "robots" refuses more than 5)
        s = w.rc["Sinistra"]
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "track")
        over = [m - h for m, h in zip(s.leg_max, h0["Sinistra"])]
        low = [h - x for h, x in zip(h0["Sinistra"], s.legs())]
        check(code == 0 and "Sinistra：腿到头了" in text and "不硬伸腿" in text and "set_el_dir" not in text,
              "legs too short: the tilt it has becomes the target, and it tracks (exit %s)" % code)
        check(max(over) < 0.5 and max(low) < 30.5, "no leg higher than before (%+.2f mm) or 30 mm lower (%.1f mm)" % (max(over), max(low)))
        check(math.hypot(*s.target_offsets) > 180 and s.state == 4 and s.st == 3,
              "Sinistra tracks with its target moved by %.1f deg" % (math.hypot(*s.target_offsets) / 3600.0))
        tool(w, "stop", quiet=True)
        # the next run, the robot standing where it was: level as it is (the tilt that was set), nothing moves
        legs1 = s.legs()
        code, text = tool(w, "run", "--go", "--to", "level", quiet=True)
        check(code == 0 and "[先调平（只动腿）] 已经好了" in text and max(abs(a - b) for a, b in zip(s.legs(), legs1)) < 0.1,
              "a new run where it stood: the step is done, the legs stay (exit %s)" % code)
        # put somewhere else (lifted, set down turned): the target goes back to the configuration, the legs are lowered
        # only by what it can need, and do not walk down further each time
        s.lift(3.0, turn_deg=40.0)
        time.sleep(4.0)
        code, text = tool(w, "run", "--go", "--to", "level", quiet=True)
        check(code == 0 and "调平目标回到配置里的值" in text and "不硬伸腿" in text,
              "set down elsewhere: the target back to the configuration, then the tilt it has again (exit %s)" % code)
        mean = lambda h: sum(h) / 3.0     # one leg may go far down when it levels; all three together at most 8 mm
        check(mean(s.legs()) > mean(legs1) - 9.0,      # 8 mm and what one poll (0.5 s at 1 mm/s) may add
               "the legs did not walk down by more than one lowering (mean %.1f -> %.1f mm)" % (
            mean(legs1), mean(s.legs())))
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


def level_bottom():
    # 4. legs read 0 (the robot controller was just started: it counts from 0, the GUI calls that the bottom): no room
    # to go down, so no levelling. A robot_driver that reports its target: the tilt it has becomes the target, said
    # why; an older one: the robot is stopped (it cannot tell what an earlier run set), told to build robot_driver
    w = begin()
    try:
        ra, dec = w.star
        n = w.rc["Navis"]
        n.report_targets = False
        sloping(w, height=0.0)
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--to", "level")
        check(code == 1 and "重新编译 robot_driver" in text and n.state != 4 and max(abs(x) for x in n.legs()) < 1.0,
              "legs at 0, older robot_driver: stopped, told to build robot_driver, legs stay (exit %s, Navis state %s, legs %s)" % (
                  code, n.state, ["%.2f" % x for x in n.legs()]))
        n.report_targets = True
        code, text = tool(w, "run", "--go", "--to", "level")
        legs = [x for r in w.rc.values() for x in r.legs()]
        check(code == 0 and "没有往下的余量" in text and "不硬伸腿" in text and max(abs(x) for x in legs) < 1.0
              and all(r.state != 4 for r in w.rc.values()),
              "legs at 0: the tilt it has becomes the target, said why; legs stay, robots stopped (exit %s, legs %s)" % (
                  code, ["%.2f" % x for x in legs]))
    finally:
        w.stop()


if __name__ == "__main__":
    for part in sys.argv[1:] or ["chain", "faults", "elevation", "operator", "far", "manual", "early", "stopped", "single", "recover", "level", "piezo"]:
        print("\n===== %s" % part, flush=True)
        globals()[part]()
    print("\n%d failures%s" % (len(failures), ": " + "; ".join(failures) if failures else ""))
    os._exit(len(failures))
