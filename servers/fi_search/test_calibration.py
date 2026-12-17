"""Tests calibration.py without any server: python test_calibration.py"""
import json
import os
import random
import tempfile
import time

from calibration import Calibration

CENTRE = {"pixel": [757.7, 555.9], "slope": [0.767, 0.896]}
failures = []


def check(ok, what):
    print("%s  %s" % ("PASS" if ok else "FAIL", what))
    if not ok:
        failures.append(what)


def hold(c, run, seconds, tilt=20.0, t0=None, true=(790.0, 590.0), noise=0.3, every=4.0, climb=0.0, **k):
    """The star is held for a while. true: the pixel at a tilt of 20 degrees."""
    t0 = time.time() if t0 is None else t0
    for n in range(int(seconds / every) + 1):
        a = tilt + climb * n * every
        p = [true[i] + CENTRE["slope"][i] * (a - 20.0) + random.gauss(0, noise) for i in (0, 1)]
        c.sample(run, t0 + n * every, p, a, k.get("el_dir", -1), k.get("in_fibre", False), k.get("simulated", False),
                 navis_off_arcsec=12.0, fi_target=[633.0, 632.0])
    return t0 + seconds


def new(folder=None, **cfg):
    folder = folder or tempfile.mkdtemp(prefix="pyxis_calib_")
    return Calibration(folder, CENTRE, cfg, log=lambda text: None), folder


random.seed(1)
c, folder = new()
p, where = c.centre(20.0, -1)
check(abs(p[0] - (757.7 + 0.767 * 20)) < 1e-9 and "fi_search.toml" in where, "nothing saved: the calibration of 2025")
t = hold(c, "a", 24)
check(c.status(20.0)["proposed"] is None, "24 s are not enough")
t = hold(c, "a", 60, t0=t + 4, climb=0.004)
s = c.status(20.0)
q = s["proposed"]
check(q is not None and abs(q["pixel"][0] - (790 + 0.767 * (q["tilt"] - 20))) < 0.5 and abs(q["pixel"][1] - (590 + 0.896 * (q["tilt"] - 20))) < 0.5,
      "a minute: proposed %s, %.1f px from the default" % (q and q["pixel"], q["shift_px"]))
check(c.centre(20.0, -1)[1] == where and s["default"]["from"] == where, "... and the default has not changed")
check(new(folder)[0].status()["proposed"]["run"] == "a", "the proposal survives a restart")
r = c.save()
p, where = c.centre(20.0, -1)
check(r["ok"] and abs(p[0] - 790) < 0.6 and abs(p[1] - 590) < 0.6 and "saved on" in where, "saved: searches start at (%.1f, %.1f)" % tuple(p))
p = c.centre(35.0, -1)[0]
check(abs(p[0] - (790 + 0.767 * 15)) < 0.6, "carried over to another altitude with the slope")
check(abs(new(folder)[0].centre(20.0, -1)[0][0] - 790) < 0.6, "the saved one survives a restart")
check("fi_search.toml" in c.centre(20.0, 1)[1], "the telescope leans to the other side: not used")
check(c.status()["proposed"] is None and not c.save()["ok"], "nothing left to save")
t = hold(c, "a", 90, t0=t + 4)
check(c.status()["proposed"] is None, "the same hold is not proposed again after it was saved")
t = hold(c, "a", 60, t0=t + 4, in_fibre=True)
check(c.status()["proposed"]["in_fibre"], "... but again when the light goes into the fibre")
t = hold(c, "b", 60, t0=t + 100, true=(700.0, 500.0))
check(c.status()["proposed"]["run"] == "a", "a weaker one of the same night does not replace it")
hold(c, "c", 60, t0=t + 13 * 3600)
check(c.status()["proposed"]["run"] == "c", "... one of the next night does")
c.discard()
hold(c, "c", 60, t0=t + 13 * 3600 + 64)
check(c.status()["proposed"] is None, "thrown away: not proposed again")
check(c.undo()["ok"] and "fi_search.toml" in c.centre(20.0, -1)[1] and not c.undo()["ok"], "undo: back to the calibration of 2025")

c, _ = new()
hold(c, "n", 120, noise=6.0)
check(c.status()["proposed"] is None and "not steady" in c.note, "not steady: nothing proposed (%s)" % c.note)
t = hold(c, "n", 24)
hold(c, "n", 24, t0=t + 30)
check(c.status()["proposed"] is None, "two short holds with a gap do not add up")
hold(c, "s", 60, simulated=True)
check(c.status()["proposed"]["simulated"] and not c.save()["ok"] and "fi_search.toml" in c.centre(20.0)[1], "simulated sky: cannot be saved")
t = hold(c, "r", 60)
hold(c, "s2", 60, t0=t + 60, simulated=True)
check(c.status()["proposed"]["run"] == "r", "the simulated sky does not replace a real one")
c, folder = new()
with open(os.path.join(folder, "calibration.json"), "w") as f:
    f.write('{"proposed": null, "history": [{"t": 1}]')
c, _ = new(folder)
hold(c, "x", 60)
check(c.save()["ok"] and any(".bad-" in f for f in os.listdir(folder)), "a damaged file is kept and does not stop anything")
with open(os.path.join(folder, "calibration.json")) as f:
    check(len(json.load(f)["history"]) == 1, "the file is valid")
c.path = os.path.join(folder, "nowhere", "calibration.json")
hold(c, "y", 60)
check(not c.save()["ok"] and len(c.data["history"]) == 1, "file cannot be written: says so, nothing changes")
print("%d failures" % len(failures))
raise SystemExit(len(failures))
