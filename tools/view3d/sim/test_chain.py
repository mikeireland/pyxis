"""
From a chosen star to its light in the fibre, on simulated robots: python -u test_chain.py [chain] [faults] [elevation]

chain      star_to_fibre.py run --go from nothing (cameras off, robots idle) to light in the fibre, then watch, then stop
faults     the same, and while the star is in the fibre: servers that do not answer for some seconds, plate solvers
           that are restarted, a target server that has forgotten the star, no solved images from Navis, the LEDs covered
elevation  the telescope leans the other way than the config says: the robot must not run away
calibration  the star tracker pixel measured while the star is in the fibre, saved, and used by the next search
operator   somebody stops a robot directly; a stop that is lost on the way; moving a deputy that is tracking
"""
import math
import os
import subprocess
import sys
import time

import numpy as np

import world
from world import World, REPO

TOOL = os.path.join(REPO, "tools", "night", "star_to_fibre.py")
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
        check("的室内标定" in text, "the default is still the one of 2025")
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
        code, text = tool(w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go")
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


if __name__ == "__main__":
    for part in sys.argv[1:] or ["chain", "faults", "elevation", "operator", "far"]:
        print("\n===== %s" % part, flush=True)
        globals()[part]()
    print("\n%d failures%s" % (len(failures), ": " + "; ".join(failures) if failures else ""))
    os._exit(len(failures))
