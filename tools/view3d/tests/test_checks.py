"""Step 9 (plan 10.2): every reason not to show the Track button, one case each, on made-up frames.

    python tests/test_checks.py         (a second)

The same checks run in the state program for the card and again in the command program before it starts anything;
tests/test_command.py runs them on the simulated robots.
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import checks  # noqa: E402
import links  # noqa: E402
from sky import Site  # noqa: E402

CFG = links.load_config()
SITE = Site.from_config(CFG)
T = 1796812200.0           # 9 December 2026, 21:30
fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def frame():
    """Navis and Sinistra pointing at Achernar's place at 21:30, Dextra in repair: everything fine."""
    alt, az = SITE.altaz(24.4285, -57.2368, T)
    rob = lambda name, tilt, sides, e, n, head: {  # noqa: E731
        "name": name, "status": "active", "pointing": {"alt_deg": alt, "az_deg": az}, "rc_age_s": 0.3, "loop_status": 1,
        "st_status": 0, "max_tilt_deg": tilt, "sides": sides, "side": "+", "side_from": "star image", "el_dir": -1,
        "heading_deg": head, "east_m": e, "north_m": n, "position_from": "led" if name != "Navis" else "origin",
        "power": "OK", "motor": "OK"}
    return {
        "t": T, "mode": "live", "allow_tracking": True, "order": ["Navis", "Sinistra", "Dextra"], "deputy": "Sinistra",
        "robots": {"Navis": rob("Navis", 35.0, ["+"], 0.0, 0.0, (az + 90) % 360),
                   "Sinistra": rob("Sinistra", 45.0, ["+", "-"], 1.355, -0.01, (az + 90) % 360),
                   "Dextra": {"name": "Dextra", "status": "repair"}},
        "reach": {"common_min_alt_deg": 55.0, "min_target_alt_deg": 45.0, "ready_turn_deg": 3.0, "leaving_minutes": 30.0},
        "panel": {"running": True, "estop_active": False}, "target": None, "align": {"Sinistra": {"on": False, "process": "STOP"}},
        "search": {"state": "IDLE"}, "baseline_m": 1.3,
        "ages": {"fsm_cm": 2.0, "fsm_st": 5.0, "range": 8.0, "power": 12.0, "motor": 12.0, "search": 0.5, "target": 1.0}}


def card(f, ra=24.4285, dec=-57.2368, name="Achernar", **k):
    return checks.card(f, SITE, CFG, {"ra": ra, "dec": dec, "name": name, "mag": 0.45}, T, **k)


def refused(c, words):
    bad = [x["text"] for x in c["checks"] if x["blocking"] and not x["ok"]]
    return not c["allowed"] and any(words in b for b in bad), bad


def star_at(alt, daz):
    """RA, Dec of the point alt, (Achernar's azimuth + daz) at T."""
    a, az = SITE.altaz(24.4285, -57.2368, T)
    return SITE.radec(alt, az + daz, T)


def main():
    c = card(frame())
    ok(c["allowed"], "everything fine: the button is shown (%s)" % [x["text"] for x in c["checks"] if not x["ok"]])
    ok(all(r["name"] != "Dextra" for r in c["turns"]), "Dextra (in repair) is not part of the checks")

    f = frame(); f["allow_tracking"] = False
    ok(refused(card(f), "Tracking from this window is off: switch it on in the Robots panel")[0], "tracking switch off (live)")
    f = frame(); f["mode"] = "test"; f["allow_tracking"] = False; f["switches"] = {"tracking": False, "jog": True, "said": True}
    ok(refused(card(f), "Tracking from this window is off: switch it on in the Robots panel")[0], "tracking switch off (test, said by its command program)")
    f = frame(); f["mode"] = "test"; f["allow_tracking"] = False; f["switches"] = {"tracking": True, "jog": True, "said": False}
    ok(refused(card(f), "TEST: no tracking")[0], "a test view without a command program")
    f = frame(); f["mode"] = "replay"; f["allow_tracking"] = False
    ok(refused(card(f), "REPLAY: no tracking")[0], "a replay")
    f = frame(); f["panel"] = {"running": False, "estop_active": False}
    ok(refused(card(f), "Panel not running")[0], "panel not running")
    f = frame(); f["panel"] = {"running": True, "estop_active": True}
    ok(refused(card(f), "Emergency stop pressed")[0], "emergency stop pressed")
    f = frame(); f["robots"]["Sinistra"]["rc_age_s"] = 2.5
    ok(refused(card(f), "No fresh reading from Sinistra")[0], "an old reading (2.5 s)")
    ra, dec = star_at(50.0, 0.0)
    ok(refused(card(frame(), ra, dec, "low"), "Out of reach")[0], "out of the common reach (50 deg; Navis tilts at most 35)")
    # less than 10 min: just above the limit, setting (west of the meridian, falling)
    for daz in (60, 70, 80, 90):
        ra, dec = star_at(55.3, daz)
        if 0 < SITE.minutes_above(ra, dec, T, 55.0) < 10:
            break
    r = refused(card(frame(), ra, dec, "setting"), "min left")
    ok(r[0], "less than 10 minutes left (%s)" % r[1])
    ra, dec = star_at(70.0, 50.0)
    r = refused(card(frame(), ra, dec, "far"), "turns 50")
    ok(r[0], "a turn of 50 deg (at most 45)")
    ra, dec = star_at(72.0, 20.0)
    c = card(frame(), ra, dec, "LEDs")
    # 2026-12-18: a reminder, no longer a refusal: star_to_fibre.py waits, tracking, until Sinistra has been put in place
    ok(c["allowed"] and any("off the camera axis" in x["text"] and "wait for you to move it" in x["text"] and not x["blocking"]
                            and not x["ok"] for x in c["checks"]),
       "Sinistra's LEDs would leave Navis's camera after a 20 deg turn: a yellow reminder, Track allowed (%s)" % (
           [x["text"] for x in c["checks"] if not x["ok"]][:2],))
    f = frame(); f["robots"]["Sinistra"]["position_from"] = "none"
    c = card(f, ra, dec, "LEDs")
    ok(not any("off the camera axis" in x["text"] for x in c["checks"]) and
       any("place unknown" in x["text"] and not x["blocking"] and not x["ok"] for x in c["checks"]),
       "Sinistra's place unknown: a yellow reminder")
    f = frame(); f["align"]["Sinistra"] = {"on": True}
    ok(refused(card(f), "alignment of Sinistra")[0], "alignment running")
    f = frame(); f["align"]["Sinistra"] = {"on": False, "range_moving": True}
    ok(refused(card(f), "moving Sinistra")[0], "moving to a distance")
    f = frame(); f["search"] = {"state": "HOLDING"}
    ok(refused(card(f), "spiral search")[0], "the search running")
    f = frame(); f["robots"]["Sinistra"]["power"] = "CRITICAL"
    ok(refused(card(f), "battery CRITICAL")[0], "battery critical")
    for lvl in ("HIGH", "OVER", "OFF"):
        f = frame(); f["robots"]["Navis"]["motor"] = lvl
        ok(refused(card(f), "motor power " + lvl)[0], "motor current %s" % lvl)
    f = frame(); f["robots"]["Sinistra"]["el_dir"] = 1
    ok(refused(card(f), "el_dir does not fit")[0], "Sinistra: lean side (from the star image) and el_dir disagree")
    f = frame(); f["robots"]["Navis"]["el_dir"] = 1; f["robots"]["Navis"]["side_from"] = "fixed"
    ok(refused(card(f), "Navis: el_dir does not fit")[0], "Navis (one side only): el_dir the wrong way")
    f = frame(); f["robots"]["Navis"]["el_dir"] = None
    ok(refused(card(f), "el_dir not reported")[0], "el_dir not reported")
    f = frame(); f["robots"]["Sinistra"]["side_from"] = "el_dir"
    c = card(f)
    ok(c["allowed"] and any("not seen in a star image" in x["text"] and not x["blocking"] and not x["ok"] for x in c["checks"]),
       "lean side not seen yet: a yellow reminder, not a green tick")
    # unknown is not fine (the review of 2026-12-18)
    for key, words, what in (("power", "battery unknown", "battery never read"), ("motor", "motor power unknown", "motor current never read")):
        f = frame()
        for n in ("Navis", "Sinistra"):
            f["robots"][n][key] = None
        ok(refused(card(f), words)[0], what)
    f = frame(); f["ages"]["power"] = 400.0
    ok(refused(card(f), "state machine does not answer")[0], "battery: the last reading 400 s old")
    f = frame(); f["robots"]["Sinistra"]["power"] = "LOW"
    c = card(f)
    ok(c["allowed"] and any("battery low" in x["text"] and not x["ok"] for x in c["checks"]), "battery LOW: allowed, with a yellow reminder")
    f = frame(); f["ages"]["range"] = None; f["ages"]["fsm_cm"] = None
    ok(refused(card(f), "Cannot tell whether these run")[0], "state machine never answered: cannot tell what runs")
    f = frame(); f["ages"]["search"] = 60.0
    ok(refused(card(f), "search program does not answer")[0], "search program silent for 60 s")
    f = frame()
    for n in ("Navis", "Sinistra"):
        f["robots"][n]["pointing"] = None
    c = card(f)
    ok(any("pointing unknown" in x["text"] and not x["ok"] for x in c["checks"]), "pointing unknown, not switching: a yellow reminder")
    ok(refused(card(frame(), command_busy=True), "Another tracking command")[0], "another command running")
    # the whole way within the tilt limits (checked every 1 deg of the way; with altitude and azimuth moving together
    # the way is never lower than its ends, so it is the start that can be out: Navis now tilted 36 deg, at most 35)
    f = frame()
    f["robots"]["Navis"]["pointing"] = {"alt_deg": 54.0, "az_deg": f["robots"]["Navis"]["pointing"]["az_deg"]}
    r = refused(card(f), "Navis would tilt 36")
    ok(r[0], "Navis tilted beyond its limit on the way (%s)" % r[1][:1])
    # switching from another star
    f = frame()
    for n in ("Navis", "Sinistra"):
        f["robots"][n]["loop_status"] = 4
    f["target"] = {"ra_deg": 30.0, "dec_deg": -50.0, "name": "Old star", "alt_deg": 60.0, "az_deg": 170.0}
    ra, dec = star_at(68.5, 1.5)
    c = card(f, ra, dec, "close")
    ok(c["allowed"] and c["switch"] and "This stops tracking Old star" in c["confirm"], "switching 1.5 deg: allowed, the confirmation names the old star")
    ra, dec = star_at(70.0, 8.0)
    ok(refused(card(f, ra, dec, "eight"), "formation turn")[0], "switching 8 deg: needs the formation turn, refused")
    for n in ("Navis", "Sinistra"):
        f["robots"][n]["pointing"] = None
    ra, dec = star_at(70.0, 30.0)
    ok(refused(card(f, ra, dec, "far"), "pointing of Navis and Sinistra unknown")[0], "switching with both pointings unknown: refused (not taken as 0 deg)")
    ok(CFG.get("allow_tracking") is False and CFG.get("allow_jog") is False,
       "allow_tracking and allow_jog are false in view3d_config.toml: both switches start off on the robots")
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
