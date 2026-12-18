"""The model's answers where it does not know (the review of 2026-12-18, item 6), on made-up readings.

    python tests/test_model_edges.py      (a few seconds)

  5  Navis's heading only typed in, the LEDs measured: Sinistra's place is an estimate (distance measured, direction
     not), drawn see-through
  6  a base carried once (moved), then measured again by the LEDs, then the LEDs off: carried by the counts again,
     not 'carried? waiting for the LEDs' forever; the moved flag clears after a while
  7  the Target server silent for 10 min: a warning, the target marked stale
  9  a 50 s old solved image of a robot that has turned 20 deg since: drawn where the counts say (an estimate), not
     where the image was
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import links  # noqa: E402
import test_checks as tc  # noqa: E402
from model import Model  # noqa: E402
from store import Store  # noqa: E402

fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


cfg = links.load_config()
T = tc.T
HAND = os.path.join(tempfile.mkdtemp(), "hand.json")
Z = [0.0] * 7


def mk():
    s = Store()
    m = Model(cfg, s, "live", stars=[])
    m.hand_path = HAND
    return s, m


def rc(s, t, n, steps, loop=1, st=0, off=(0, 0), age=-1, el=-1):
    s.put(t, n + ".RC", "RC.status", json.dumps({"loop_status": loop, "st_status": st, "delta_motors": steps, "st_offsets": list(off),
                                                "offset_age_s": age, "el_dir": el, "loop_counter": 1}))


def leds(s, t, y1, y2, d=1300.0):
    s.put(t, "CM.Sinistra", "CM.status", json.dumps({"camstate": "Camera Running! Saving 1 frames per file"}))
    s.put(t, "CM.Sinistra", "CM.getAlignmentError", json.dumps({"alpha_1": {"x": 0.0, "y": y1}, "alpha_2": {"x": 0.0692, "y": y2},
                                                                 "dlt_p": {"x": 1.0, "y": 1.0}, "d_mm": d, "d_raw_mm": d}))


def main():
    json.dump({"Navis": {"heading_deg": 270.0}}, open(HAND, "w"))
    s, m = mk()
    for i in range(4):
        t = T + i
        rc(s, t, "Navis", Z)
        rc(s, t, "Sinistra", Z)
        leds(s, t, 0.001 * i, 0.001 * i)
        f = m.frame(t + 0.1)
    r = f["robots"]
    ok(r["Navis"]["heading_from"] == "hand" and r["Sinistra"]["position_from"] == "led_estimate",
       "5: Navis's heading typed in: Sinistra's place is %s (%s)" % (r["Sinistra"]["position_from"], r["Sinistra"].get("position_note")))
    json.dump({}, open(HAND, "w"))

    s, m = mk()
    s.put(T, "TS", "TS.getCoordinates", json.dumps({"RA": 24.4285, "DEC": -57.2368}))

    def both(t, steps, age=0.5):
        for n in ("Navis", "Sinistra"):
            rc(s, t, n, steps, 4, 3, (0, 0), age)
    for i in range(4):
        both(T + i, Z)
        leds(s, T + i, 0.001 * i, 0.001 * i)
        f = m.frame(T + i + .1)
    st = [10 * 3600 / 0.068755 / 3] * 3 + [0] * 4
    for i in range(4, 6):
        both(T + i, st)
        f = m.frame(T + i + .1)
    ok(f["robots"]["Sinistra"]["moved"], "6: steps 10 deg off the star: moved")
    for i in range(6, 12):
        both(T + i, st)
        leds(s, T + i, 0.001 * i, 0.001 * i)
        f = m.frame(T + i + .1)
    for i in range(12, 700):
        both(T + i, st)
        s.put(T + i, "TS", "TS.getCoordinates", json.dumps({"RA": 24.4285, "DEC": -57.2368}))
        if i % 50 == 0 or i < 20:
            f = m.frame(T + i + .1)
    sr = f["robots"]["Sinistra"]
    ok(sr["position_from"] == "steps" and "carried?" not in (sr.get("position_note") or ""),
       "6: measured again after the move, then LEDs off: carried by the counts (%s %r)" % (sr["position_from"], sr.get("position_note")))
    ok(not sr["moved"], "6: the moved flag clears after a while")
    t = T + 1300
    both(t, st)
    f = m.frame(t)
    ok(f["target"]["stale"] and any("Target server not answering" in w for w in f["warnings"]), "7: Target server silent 10 min: warned, marked stale")

    s, m = mk()
    st2 = [20 * 3600 / 0.068755 / 3] * 3 + [0] * 4
    for n in ("Navis", "Sinistra"):
        rc(s, T, n, Z)
    m.frame(T)
    for n in ("Navis", "Sinistra"):
        rc(s, T + 50, n, st2)
        s.put(T + 50, n + ".PS", "PS.solve_result", json.dumps({"running": False, "result": {"solved": True, "alt_deg": 60.0, "az_deg": 180.0,
                                                                                               "image_time": T, "orientation_deg": None}}))
    f = m.frame(T + 50.2)
    p = f["robots"]["Navis"]
    ok(abs(p["pointing"]["az_deg"] - 200.0) < 0.5 and p["pointing_from"] == "steps",
       "9: 50 s old image, turned 20 deg since: shown at azimuth %.1f from %s (true 200, an estimate)" % (p["pointing"]["az_deg"], p["pointing_from"]))
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
