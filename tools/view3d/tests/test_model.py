"""Step 3 (plan 11.3): the cases the 9 December night does not have, with made-up replies fed straight into the model.

    python tests/test_model.py          (a few seconds)

  - a deputy leaning to the other side (its right, tau < 0): side, tilt and heading from the star image; el_dir +1
    agrees; el_dir -1 gives the 'elevation would turn the wrong way' warning
  - step counts going back to 0 (the motor board restarted): warning, and the place carried on from the new counts
  - a base moved by hand: the next star image disagrees with the counts by more than 2 deg -> 'moved'
  - old data: offsets older than stale_s are not used as a star fix; a robot control reply older than 2 s is
    'no reply'
  - near the vertical the heading is not taken from the star (it says nothing there)
  - Dextra 'absent' in the config: not drawn, not asked, and nothing else changes
"""
import copy
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import geometry as g  # noqa: E402
import links  # noqa: E402
from model import Model  # noqa: E402
from sky import Site  # noqa: E402
from store import Store  # noqa: E402

fails = []
T0 = 1796812200.0          # 2026-12-09 21:30 AEDT
TARGET = (24.4285, -57.2368)


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def rc(steps=None, loop=1, st=0, offsets=(0.0, 0.0), age=-1.0, el_dir=-1):
    return json.dumps({"roll": 0.0, "pitch": 0.0, "delta_motors": steps or [0] * 7, "loop_status": loop, "st_status": st,
                       "loop_counter": int(T0 * 10) % 100000, "el_dir": el_dir, "offset_age_s": age,
                       "st_offsets": list(offsets), "gains": [0, 0, 0, 0], "fault": ""})


class Night:
    """A store, a model and helpers to put replies at a time."""

    def __init__(self, cfg=None):
        self.cfg = cfg or links.load_config()
        self.store = Store()
        self.model = Model(self.cfg, self.store, "replay", None)
        self.site = Site.from_config(self.cfg)
        self.counter = 0

    def put(self, t, src, cmd, reply):
        self.store.put(t, src, cmd, reply if isinstance(reply, str) else json.dumps(reply))

    def target(self, t):
        self.put(t, "TS", "TS.getCoordinates", {"RA": TARGET[0], "DEC": TARGET[1]})
        self.put(t, "TS", "TS.getTargetName", "Achernar")

    def rc(self, t, name, **k):
        self.counter += 450
        d = json.loads(rc(**k))
        d["loop_counter"] = self.counter
        self.put(t, name + ".RC", "RC.status", json.dumps(d))

    def solve(self, t, name, alt, az, side, n):
        lean_c = self.cfg["robot"][name]["lean_constant_deg"]
        q = self.site.zenith_angle_deg(alt, az, t)
        orient = (q + lean_c + (0.0 if side == "+" else 180.0)) % 360.0
        self.put(t, name + ".PS", "PS.solve_result", {"id": n, "running": False, "started": t, "result": {
            "solved": True, "alt_deg": alt, "az_deg": az, "orientation_deg": orient, "image_time": t, "simulated": False}})

    def ps(self, t, name, state=0):
        self.put(t, name + ".PS", "PS.status", {"state": state, "description": ""})

    def frame(self, t):
        return self.model.frame(t)


def test_other_side():
    N = Night()
    t = T0
    N.target(t)
    for name in ("Navis", "Sinistra"):
        N.ps(t, name)
    # Sinistra leans to its right: tau < 0, el_dir +1
    N.rc(t, "Navis", el_dir=-1)
    N.rc(t, "Sinistra", el_dir=1)
    N.solve(t, "Sinistra", 66.0, 200.0, "-", 1)
    f = N.frame(t + 0.2)
    s = f["robots"]["Sinistra"]
    ok(s["side"] == "-", "leaning to its right: side '-' from the star image (%s, %s)" % (s["side"], s["side_from"]))
    ok(s["tau_deg"] is not None and abs(s["tau_deg"] + 24.0) < 0.01, "tilt -24.0 deg (%s)" % s["tau_deg"])
    ok(s["heading_deg"] is not None and abs(s["heading_deg"] - 110.0) < 0.01, "heading 110 = azimuth 200 - 90 (%s)" % s["heading_deg"])
    ok(not any("wrong way" in w for w in f["warnings"]), "el_dir +1 agrees: no warning")
    N.rc(t + 0.5, "Sinistra", el_dir=-1)
    f = N.frame(t + 0.6)
    ok(any("Sinistra leans to its right, but el_dir says left" in w for w in f["warnings"]),
       "el_dir -1 on the right side: 'the elevation would turn the wrong way'")
    # the same on the usual side
    N2 = Night()
    N2.target(t)
    N2.ps(t, "Sinistra")
    N2.rc(t, "Navis")
    N2.rc(t, "Sinistra", el_dir=-1)
    N2.solve(t, "Sinistra", 66.0, 200.0, "+", 1)
    s = N2.frame(t + 0.2)["robots"]["Sinistra"]
    ok(s["side"] == "+" and abs(s["tau_deg"] - 24.0) < 0.01 and abs(s["heading_deg"] - 290.0) < 0.01,
       "usual side: '+', tilt +24, heading 290 (%s, %s, %s)" % (s["side"], s["tau_deg"], s["heading_deg"]))


def test_steps_reset_and_moved():
    N = Night()
    t = T0
    N.target(t)
    N.ps(t, "Sinistra")
    N.rc(t, "Navis")
    steps = [100000, 100000, 100000, 0, 0, 0, 900000]
    N.rc(t, "Sinistra", steps=steps)
    N.solve(t, "Sinistra", 66.0, 200.0, "+", 1)
    f = N.frame(t + 0.1)
    h0 = f["robots"]["Sinistra"]["heading_deg"]
    # turned by the motors: +3 deg of wheel steps (sum of three wheels x 0.068755")
    d = int(round(3.0 * 3600 / 0.068755 / 3))
    s2 = [steps[0] + d, steps[1] + d, steps[2] + d] + steps[3:]
    N.rc(t + 1, "Sinistra", steps=s2)
    f = N.frame(t + 1.1)
    r = f["robots"]["Sinistra"]
    ok(abs(((r["heading_deg"] - h0 + 180) % 360 - 180) - 3.0) < 0.01 and r["heading_from"] == "steps",
       "carried by the steps: +3.00 deg (%.2f, from %s)" % ((r["heading_deg"] - h0 + 180) % 360 - 180, r["heading_from"]))
    # the board restarts: all counts 0
    N.rc(t + 2, "Sinistra", steps=[0] * 7)
    f = N.frame(t + 2.1)
    r = f["robots"]["Sinistra"]
    ok(any("step counts went back to 0" in w for w in f["warnings"]), "counts back to 0: warning")
    ok(abs(((r["heading_deg"] - h0 + 180) % 360 - 180) - 3.0) < 0.01, "and the heading stays where it was (%.2f)" % ((r["heading_deg"] - h0 + 180) % 360 - 180))
    # moved by hand: the next image is 6 deg away from where the counts say
    N.rc(t + 3, "Sinistra", steps=[0] * 7)
    N.solve(t + 3, "Sinistra", 66.0, 209.0, "+", 2)
    f = N.frame(t + 3.1)
    r = f["robots"]["Sinistra"]
    ok(r["moved"], "a star image 6 deg away from the counts: 'moved'")
    ok(abs(r["heading_deg"] - 299.0) < 0.01 and r["heading_from"] == "star", "and drawn where the star says (%.2f)" % r["heading_deg"])


def test_stale_and_vertical():
    N = Night()
    t = T0
    N.target(t)
    N.ps(t, "Sinistra", 1)
    N.rc(t, "Navis")
    # tracking, offsets 0.5 s old: drawn from the star
    N.rc(t, "Sinistra", steps=[10, 10, 10, 0, 0, 0, 100], loop=4, st=3, offsets=(600.0, 100.0), age=0.5)
    f = N.frame(t + 0.1)
    ok(f["robots"]["Sinistra"]["pointing_from"] == "star", "fresh offsets while tracking: from the star")
    alt, az = N.site.altaz(TARGET[0], TARGET[1], t + 0.1)
    p = f["robots"]["Sinistra"]["pointing"]
    ok(abs(p["az_deg"] - (az - 600 / 3600)) < 0.01 and abs(p["alt_deg"] - (alt - 100 / 3600)) < 0.01, "pointing = target - offsets")
    # offsets 5 s old (Sinistra's stale_s is 3): not a new fix any more
    N.rc(t + 1, "Sinistra", steps=[10, 10, 10, 0, 0, 0, 100], loop=4, st=3, offsets=(600.0, 100.0), age=5.0)
    f = N.frame(t + 1.1)
    ok(f["robots"]["Sinistra"]["pointing_from"] == "steps", "offsets 5 s old: carried by the steps (%s)" % f["robots"]["Sinistra"]["pointing_from"])
    # no robot control reply for 2.5 s
    f = N.frame(t + 3.6)
    ok(f["robots"]["Sinistra"]["reply"] == "no reply", "reply 2.5 s old: 'no reply' (%s)" % f["robots"]["Sinistra"]["reply"])
    ok(f["robots"]["Navis"]["reply"] == "no reply", "(Navis too, it was not asked again either)")
    # near the vertical: the heading does not come from the star
    N2 = Night()
    N2.target(t)
    N2.ps(t, "Sinistra")
    N2.rc(t, "Navis")
    N2.rc(t, "Sinistra", steps=[0] * 7)
    N2.solve(t, "Sinistra", 66.0, 200.0, "+", 1)
    h0 = N2.frame(t + 0.1)["robots"]["Sinistra"]["heading_deg"]
    N2.rc(t + 1, "Sinistra", steps=[0] * 7)
    N2.solve(t + 1, "Sinistra", 88.5, 120.0, "+", 2)
    r = N2.frame(t + 1.1)["robots"]["Sinistra"]
    ok(abs(r["tau_deg"] - 1.5) < 0.01 and abs(r["heading_deg"] - h0) < 0.01 and r["heading_from"] == "steps",
       "1.5 deg from the vertical: tilt from the star, heading kept from the steps (%.2f, %s)" % (r["heading_deg"], r["heading_from"]))


def test_place_over_reset():
    from model import Place
    cfg = links.load_config()
    P = Place("Sinistra", cfg["geometry"])
    leds = {"fresh": True, "value": {"a1": (-0.01, 0.0), "a2": (0.05, 0.0), "d_mm": 1300.0}}
    navis = {"heading_deg": 270.0}
    pose = {"heading_deg": 276.0, "moved": False}
    s0 = [500000, 500000, 500000, 0, 0, 0, 0]
    a = P.update(leds, navis, pose, s0, None, None)
    stale = {"fresh": False, "value": None}
    # 4 mm sideways (+y): wheels -2/+1/+1 x 13494/4 per mm (8 December: +4 mm = -13494, +6747, +6747)
    s1 = [s0[0] - 13494, s0[1] + 6747, s0[2] + 6747, 0, 0, 0, 0]
    b = P.update(stale, navis, pose, s1, None, None)
    moved = math.hypot(b["east_m"] - a["east_m"], b["north_m"] - a["north_m"])
    ok(b["position_from"] == "steps" and abs(moved - 0.0043) < 0.0005, "carried 4 mm sideways by the wheels: %.1f mm (x1.07)" % (1000 * moved))
    c = P.update(stale, navis, pose, [0] * 7, None, None)
    ok(abs(c["east_m"] - b["east_m"]) < 1e-6 and abs(c["north_m"] - b["north_m"]) < 1e-6, "the board restarts: the place stays")
    s2 = [-13494, 6747, 6747, 0, 0, 0, 0]
    d = P.update(stale, navis, pose, s2, None, None)
    moved = math.hypot(d["east_m"] - c["east_m"], d["north_m"] - c["north_m"])
    ok(abs(moved - 0.0043) < 0.0005, "and moves on from there with the new counts: %.1f mm" % (1000 * moved))


def test_dextra_absent():
    cfg = copy.deepcopy(links.load_config())
    cfg["robots"]["Dextra"] = "absent"
    N = Night(cfg)
    t = T0
    N.target(t)
    N.rc(t, "Navis")
    N.rc(t, "Sinistra")
    f = N.frame(t + 0.1)
    ok("Dextra" not in f["robots"] and "Dextra" not in f["order"], "Dextra absent: not in the frame")
    ok(set(f["order"]) == {"Navis", "Sinistra"} and f["deputy"] == "Sinistra", "Navis and Sinistra as usual")
    ok("Dextra" not in f["ideal"], "no place drawn for Dextra")


if __name__ == "__main__":
    test_other_side()
    test_steps_reset_and_moved()
    test_stale_and_vertical()
    test_place_over_reset()
    test_dextra_absent()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    sys.exit(1 if fails else 0)
