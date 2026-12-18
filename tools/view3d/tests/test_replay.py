"""Step 6 (plan 11.3): the night of 9 December, replayed from the logs (tools/make_night.py) through the same model as
live, without the wall clock (a frame every 0.5 s of the night). About half a minute.

    python tests/test_replay.py

What the plan asks for, and what is checked here:
  21:17  Sinistra tracks (the plan says 'turns green'; see the note printed at the end: on this night it was about
         500" behind on the sky, so with the plan's own 100" limit it is yellow 'Tracking, behind')
  21:37  the alignment: the deputy's left/right error goes from about -104 mm to near 0 while it is on
  21:38  Navis turns (blind slew at 21:38:27) and Sinistra, on the ground, does not move (plan 5.6: 3 cm)
  21:46:54  Sinistra shows 'Lost' within 20 s
and on the way: the stages, the target, the moved-by-hand flag after 21:34-21:38, the time the robots were drawn
from stars / steps / LEDs.
"""
import json
import math
import os
import statistics
import subprocess
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW = os.path.dirname(HERE)
sys.path.insert(0, VIEW)
import links  # noqa: E402
from model import Model  # noqa: E402
from sources.replay import ReplaySource  # noqa: E402
from store import Store  # noqa: E402

AEDT = timezone(timedelta(hours=11))
NIGHT = os.path.join(VIEW, "recordings", "night_2026-12-09", "raw_night.jsonl.gz")
fails, notes = [], []


def at(hms):
    h, m, s = (int(x) for x in hms.split(":"))
    return datetime(2026, 12, 9, h, m, s, tzinfo=AEDT).timestamp()


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def run():
    if not os.path.exists(NIGHT):
        subprocess.check_call([sys.executable, os.path.join(VIEW, "tools", "make_night.py")])
    cfg = links.load_config()
    store = Store()
    src = ReplaySource(store, NIGHT)
    with open(os.path.join(VIEW, "web", "data", "stars.json"), encoding="utf-8") as f:
        stars = json.load(f)["stars"]
    model = Model(cfg, store, "replay", stars)
    frames = []
    t = src.t_first
    while t <= src.t_last:
        src.advance_to(t)
        f = model.frame(t)
        frames.append(f)
        t += 0.5
    return frames


def between(frames, a, b):
    return [f for f in frames if at(a) <= f["t"] < at(b)]


def main():
    frames = run()
    S = lambda f: f["robots"]["Sinistra"]   # noqa: E731
    N = lambda f: f["robots"]["Navis"]      # noqa: E731
    ok(frames[0]["made_from_logs"], "the frames say they are made from logs")
    ok(all(f["robots"]["Dextra"]["status"] == "repair" for f in frames), "Dextra drawn 'in repair' all night")
    tg = [f for f in frames if f["target"] and f["t"] > at("21:07:00")]
    ok(tg and all(abs(f["target"]["ra_deg"] - 24.4285) < 1e-3 for f in tg), "target Achernar after 21:06")
    f2130 = min(frames, key=lambda f: abs(f["t"] - at("21:30:00")))
    ok(abs(f2130["target"]["alt_deg"] - 68.08) < 0.02 and abs(f2130["target"]["az_deg"] - 180.38) < 0.02,
       "Achernar at 21:30: alt %.2f az %.2f" % (f2130["target"]["alt_deg"], f2130["target"]["az_deg"]))

    # 21:17: Sinistra tracks
    w = between(frames, "21:17:30", "21:32:30")
    codes = [S(f)["code"] for f in w]
    tracking = sum(c.startswith("track") for c in codes) / len(codes)
    ok(tracking > 0.95, "21:17-21:32 Sinistra tracking in %.0f %% of frames" % (100 * tracking))
    sky = [S(f)["off_sky_arcsec"] for f in w if S(f)["off_sky_arcsec"] is not None]
    green = sum(S(f)["line"] == "good" for f in w) / len(w)
    notes.append("21:17-21:32 Sinistra was %.0f\" behind on the sky (median); green (<= 100\") in %.0f %% of the "
                 "frames. The plan's acceptance line says 'green at 21:17', its own rule says green only within 100\": "
                 "kept the rule, so it is yellow 'Tracking, behind'." % (statistics.median(sky), 100 * green))
    ok(statistics.median(sky) > 300, "21:17-21:32 behind by %.0f\" on the sky (logs: about 500\")" % statistics.median(sky))
    ok(all(S(f)["pointing_from"] in ("star", "steps") for f in w), "Sinistra's pointing from stars (steps between images)")
    ok(sum(S(f)["pointing_from"] == "star" for f in w) / len(w) > 0.8, "mostly drawn from star images while tracking")
    ok(all(S(f)["side"] == "+" for f in w), "Sinistra leans to its left ('+'), as el_dir -1")

    # 21:34:38-21:38:10 the bases were moved by hand; after the next star fix the robot is flagged as moved
    w = between(frames, "21:38:11", "21:38:30")
    ok(any(S(f).get("moved") for f in w), "Sinistra flagged 'moved' after the bases were moved by hand")

    # 21:37: the alignment approach
    # (the state machine's process states are asked in turn, each every 3 s: allow 3 s at both ends)
    w = between(frames, "21:37:27", "21:38:06")
    ok(all(f["stage"] == "align" for f in w), "21:37:24-21:38:09 stage 'Alignment'")
    lr = [f["align"]["Sinistra"]["lr_mm"] for f in w if f["align"]["Sinistra"]["lr_mm"] is not None]
    ok(lr and lr[0] < -80 and abs(lr[-1]) < 3, "left/right error %.1f -> %.1f mm" % (lr[0], lr[-1]) if lr else "no left/right error")
    w = between(frames, "21:37:15", "21:37:20")
    ok(all(f["stage_text"].startswith("Moving Sinistra to 1350") for f in w), "21:37:12-20 'Moving Sinistra to 1350 mm'")

    # 21:38:27: Navis turns; Sinistra, on the ground, stays (plan 5.6: 3 cm)
    w = between(frames, "21:38:20", "21:38:45")
    pos = [(f["t"], S(f)["east_m"], S(f)["north_m"], S(f)["position_from"]) for f in w]
    # from the LEDs: 'led' while Navis's heading is from a star image, 'led_estimate' while it is carried by the counts
    # (during the turn): the distance measured, the direction estimated
    led = [p for p in pos if p[3] in ("led", "led_estimate")]
    ok(len(led) > 10, "Sinistra placed from the LEDs around Navis's turn (%d frames, %d of them with the direction estimated)" % (
        len(led), sum(p[3] == "led_estimate" for p in led)))
    before = [p for p in led if p[0] < at("21:38:27")]
    after = [p for p in led if p[0] >= at("21:38:31")]
    if before and after:
        mb = (statistics.median(p[1] for p in before), statistics.median(p[2] for p in before))
        ma = (statistics.median(p[1] for p in after), statistics.median(p[2] for p in after))
        moved = math.hypot(ma[0] - mb[0], ma[1] - mb[1])
        ok(moved < 0.03, "Sinistra on the ground before and after Navis's turn: moved %.1f cm (plan: under 3)" % (100 * moved))
        worst = max(math.hypot(p[1] - mb[0], p[2] - mb[1]) for p in led)
        notes.append("during Navis's turn Sinistra's drawn place strayed up to %.1f cm for a moment (the LED log lags the "
                     "turn by 1-2 s)" % (100 * worst))
    nh = [N(f)["heading_deg"] for f in w]
    turn = (nh[-1] - nh[0] + 180) % 360 - 180
    ok(abs(turn) > 1.0, "Navis turned %.2f deg (logs: about 1.7)" % turn)
    ok(any(N(f)["line"] == "slew" for f in between(frames, "21:38:26", "21:38:29")), "Navis drawn slewing at 21:38:27")

    # 21:44:57-21:46:54 tracking and alignment together
    w = between(frames, "21:45:45", "21:46:50")
    ok(all(S(f)["code"].startswith("track") for f in w), "21:45:45-21:46:50 Sinistra still tracking")
    ok(all(f["align"]["Sinistra"]["on"] for f in w), "and the alignment on at the same time")
    good = [f for f in w if f["align"]["Sinistra"]["level"] == "good"]
    notes.append("21:45:45-21:46:50 both tracking and the pupils aligned within 5 mm in %d of %d frames" % (len(good), len(w)))

    # 21:46:54: lost within 20 s
    lost = [f for f in frames if f["t"] >= at("21:46:54") and S(f)["code"] == "lost"]
    first = lost[0]["t"] - at("21:46:54") if lost else None
    ok(first is not None and first <= 20, "21:46:54 Sinistra 'Lost' after %s s" % (None if first is None else round(first, 1)))
    if lost:
        ok(S(lost[0])["line"] == "lost", "its line drawn broken (orange)")

    # what the robots were drawn from, all night
    for name in ("Navis", "Sinistra"):
        c = {}
        for f in frames:
            k = f["robots"][name]["pointing_from"]
            c[k] = c.get(k, 0) + 1
        notes.append("%s pointing drawn from: %s" % (name, ", ".join("%s %.0f %%" % (k, 100.0 * v / len(frames)) for k, v in sorted(c.items()))))
    stages = {}
    for f in frames:
        stages[f["stage"]] = stages.get(f["stage"], 0) + 1
    notes.append("stages over the night: " + ", ".join("%s %.0f min" % (k, v / 120.0) for k, v in stages.items()))

    print()
    for n in notes:
        print("NOTE  " + n)
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
