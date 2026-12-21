"""The card of a star and the checks before "Track this star" (plan 6.3, 10.1, 10.2). Made in the state program from
its latest frame; view_command.py asks for them again when the button is pressed, and only trusts its own copy.
"""
import math

import geometry as g
from sky import wrap180


def star_state(frame, site, ra, dec, now, rows=None):
    """(state, details) of one star: ready / turn / unreachable, and whether it is leaving soon."""
    reach = frame["reach"]
    alt, az = site.altaz(ra, dec, now)
    common = reach["common_min_alt_deg"]
    left = g.minutes_left(site, ra, dec, now, common)
    left45 = g.minutes_left(site, ra, dec, now, reach["min_target_alt_deg"])
    turns = []
    for name in frame["order"]:
        r = frame["robots"][name]
        if r.get("status") != "active":
            continue
        p = r.get("pointing")
        if not p:
            turns.append({"name": name, "turn_deg": None, "tilt_change_deg": None, "text": "%s: pointing unknown" % name})
            continue
        turn = g.turn_to(az, p["az_deg"])
        tilt_now = 90.0 - p["alt_deg"]
        tilt_new = 90.0 - alt
        turns.append({"name": name, "turn_deg": turn, "tilt_from_deg": tilt_now, "tilt_to_deg": tilt_new,
                      "tilt_change_deg": tilt_new - tilt_now,
                      "text": "%s turns %+.0f°, then tilts %+.0f°" % (name, turn, tilt_new - tilt_now)})
    if alt < 0 or alt < common:
        state = "unreachable"
        why = "below the horizon" if alt < 0 else "lower than %.0f° (Navis tilts at most %.0f°; tracking needs %.0f°)" % (
            common, 90.0 - common, reach["min_target_alt_deg"])
    elif all(t["turn_deg"] is not None and abs(t["turn_deg"]) <= reach["ready_turn_deg"] for t in turns) and turns:
        state, why = "ready", "Ready"
    else:
        state, why = "turn", "; ".join(t["text"] for t in turns)
    leaving = state != "unreachable" and left is not None and left < reach["leaving_minutes"]
    return state, {"alt_deg": alt, "az_deg": az, "minutes_left": left, "minutes_left_45": left45, "turns": turns, "why": why,
                   "leaving": leaving}


def card(frame, site, cfg, star, now, command_busy=None):
    """Everything the page shows for one star, and whether the Track button may be shown."""
    ra, dec = float(star["ra"]), float(star["dec"])
    state, d = star_state(frame, site, ra, dec, now)
    lim = cfg.get("limits", {})
    checks = []

    def add(ok, text, blocking=True):
        checks.append({"ok": bool(ok), "blocking": blocking, "text": text})

    ages = frame.get("ages") or {}

    def fresh(key, limit_key, default):
        """An answer from that source, not older than the limit (None: never answered)."""
        a = ages.get(key)
        return a is not None and a <= float(lim.get(limit_key, default))

    active = [n for n in frame["order"] if frame["robots"][n].get("status") == "active"]
    deputies = [n for n in active if n != "Navis"]
    tgt = frame.get("target")
    panel = frame["panel"]

    # 2026-12-21: the tracking switch is in the window (the Robots panel), no longer in the config
    sw = frame.get("switches") or {}
    switched_off = frame["mode"] == "live" or (frame["mode"] == "test" and sw.get("said") and not sw.get("tracking"))
    add(frame.get("allow_tracking"), "Tracking from this window is on" if frame.get("allow_tracking") else
        ("Tracking from this window is off: switch it on in the Robots panel" if switched_off else "%s: no tracking from here" % frame["mode"].upper()))
    add(panel["running"] and not panel["estop_active"], "Panel running, emergency stop not pressed" if panel["running"] and not panel["estop_active"]
        else ("Emergency stop pressed" if panel["estop_active"] else "Panel not running: the emergency stop is not at hand"))
    stale = [n for n in active if frame["robots"][n].get("rc_age_s") is None or frame["robots"][n]["rc_age_s"] > 2.0]
    add(not stale, "Fresh readings from %s" % " and ".join(active) if not stale else "No fresh reading from %s" % ", ".join(stale))

    m = d["minutes_left"]
    if state == "unreachable":
        add(False, "Out of reach: %s" % d["why"])
    else:
        enough = m is None or m >= float(lim.get("min_track_minutes", 10.0))
        add(enough, "Can be tracked for %s" % ("hours" if m is None else "%.0f min" % m) if enough else
            "Only %.0f min left above %.0f°" % (m, frame["reach"]["common_min_alt_deg"]))

    max_turn = float(lim.get("max_turn_deg", 45.0))
    for t in d["turns"]:
        if t["turn_deg"] is None:
            add(False, "%s: pointing unknown; star_to_fibre.py looks first and refuses more than %.0f°" % (t["name"], max_turn), blocking=False)
        else:
            add(abs(t["turn_deg"]) <= max_turn, "%s turns %.0f° (at most %.0f°)" % (t["name"], abs(t["turn_deg"]), max_turn))

    tracking = [n for n in active if frame["robots"][n].get("loop_status") == 4]
    if tgt is not None and tgt.get("stale"):
        add(False, "Target server not answering: cannot tell which star the robots track now")
    switch = None
    same = tgt is not None and abs(wrap180(tgt["ra_deg"] - ra)) < 0.01 and abs(tgt["dec_deg"] - dec) < 0.01
    if tracking and not same:
        name = (tgt or {}).get("name") or "the present star"
        switch = {"from": name}
        unknown = [t["name"] for t in d["turns"] if t["turn_deg"] is None]
        biggest = max([abs(t["turn_deg"]) for t in d["turns"] if t["turn_deg"] is not None] or [0.0])
        small = biggest <= float(lim.get("ready_turn_deg", 3.0))
        if unknown:                       # an unknown turn is not a small one
            add(False, "Switching from %s: pointing of %s unknown, so the turn cannot be told (up to 3° allowed)" % (name, " and ".join(unknown)))
        else:
            add(small, "Switching from %s: turn %.1f° (up to 3° allowed)" % (name, biggest) if small else
                "Switching from %s needs %.0f°: more than 3° needs the formation turn, not built yet. Stop, move %s to the new box, then track" % (
                    name, biggest, " and ".join(deputies) or "the deputies"))
    elif tracking and same:
        add(True, "Already the target", blocking=False)
    else:
        busy, silent = [], []
        if not fresh("fsm_cm", "fsm_stale_s", 30.0) and frame["panel"].get("align_on") is None:
            silent.append("alignment (the state machine does not answer)")
        if not fresh("range", "fsm_stale_s", 30.0):
            silent.append("move to a distance (the state machine does not answer)")
        if not fresh("search", "search_stale_s", 10.0) or frame["search"].get("state") is None:
            silent.append("the spiral search (the search program does not answer)")
        for n in deputies:
            if (frame["align"].get(n) or {}).get("process") is None and frame["panel"].get("align_on") is None:
                silent.append("alignment of %s (its state unknown)" % n)
        for n in deputies:
            a = frame["align"].get(n) or {}
            if a.get("on"):
                busy.append("alignment of %s" % n)
            if a.get("range_moving"):
                busy.append("moving %s to a distance" % n)
        if frame["search"].get("state") in ("SEARCHING", "PAUSED", "VERIFYING", "CENTRING", "FOUND", "HOLDING"):
            busy.append("the spiral search")
        if busy:
            add(False, "Running now: %s" % ", ".join(busy))
        elif silent:
            add(False, "Cannot tell whether these run: %s" % "; ".join(silent))
        else:
            add(True, "Nothing else running")

    # batteries (the deputies; Navis's is not monitored) and motor power (all): a level read recently and fine;
    # no reading, or an old one, is not fine
    bad_power, low = [], []
    power_ok = fresh("power", "power_stale_s", 90.0)
    motor_ok = fresh("motor", "power_stale_s", 90.0)
    for n in active:
        r = frame["robots"][n]
        if n != "Navis":
            lv = r.get("power") if power_ok else None
            if lv == "CRITICAL":
                bad_power.append("%s battery CRITICAL" % n)
            elif lv == "LOW":
                low.append("%s battery low" % n)
            elif lv != "OK":
                bad_power.append("%s battery unknown (%s)" % (n, "no recent reading" if power_ok else "the state machine does not answer"))
        mv = r.get("motor") if motor_ok else None
        if mv in ("HIGH", "OVER", "OFF"):
            bad_power.append("%s motor power %s" % (n, mv))
        elif mv != "OK":
            bad_power.append("%s motor power unknown (%s)" % (n, "no recent reading" if motor_ok else "the state machine does not answer"))
    add(not bad_power, "Batteries and motor power read and fine" if not bad_power else "; ".join(bad_power))
    if low and not bad_power:
        add(False, "; ".join(low) + ": change the battery soon", blocking=False)

    # plan 10.2: the elevation turns the wrong way when el_dir does not fit the side the tube leans to. Checked for
    # every robot where both are known (a one-sided robot such as Navis: its only side; a two-sided one: the side its
    # star image showed); el_dir not reported is not fine; a two-sided robot whose side no image showed yet: a reminder
    wrong, no_dir, unseen = [], [], []
    for n in active:
        r = frame["robots"][n]
        if r.get("el_dir") is None:
            no_dir.append(n)
            continue
        if r.get("side_from") in ("star image", "fixed"):
            if g.side_from_el_dir(r["el_dir"]) != r.get("side"):
                wrong.append(n)
        else:
            unseen.append(n)
    if wrong:
        add(False, "%s: el_dir does not fit the side the tube leans to: the elevation would turn the wrong way" % ", ".join(wrong))
    if no_dir:
        add(False, "%s: el_dir not reported (robot control)" % ", ".join(no_dir))
    if not wrong and not no_dir:
        add(True, "el_dir fits the side each tube leans to" + (" (%s: side from el_dir, no star image yet)" % ", ".join(unseen) if unseen else ""),
            blocking=False)
    if unseen:
        add(False, "%s: lean side not seen in a star image yet; star_to_fibre.py stops if the tilt goes the wrong way" % ", ".join(unseen),
            blocking=False)

    # the whole way within each robot's tilt limit (both axes turn at once; checked every 1 deg)
    over = []
    for t in d["turns"]:
        r = frame["robots"][t["name"]]
        if t["turn_deg"] is None:
            continue
        p = r["pointing"]
        for alt, _ in g.path_points((p["alt_deg"], p["az_deg"]), (d["alt_deg"], d["az_deg"]), 1.0):
            if 90.0 - alt > r["max_tilt_deg"] + 1e-6:
                over.append("%s would tilt %.0f° (at most %.0f°)" % (t["name"], 90.0 - alt, r["max_tilt_deg"]))
                break
    add(not over, "Every robot stays within its tilt limit all the way" if not over else "; ".join(over))

    # after Navis turns, the deputy's LEDs should be in the coarse metrology camera's view. 2026-12-18: no longer
    # blocking (Shan: the deputy is put in place by hand, the rest is automatic): star_to_fibre.py tracks, then waits,
    # the robots tracking, until people have put the deputy where the camera sees both its LEDs
    nav = next((t for t in d["turns"] if t["name"] == "Navis"), None)
    for n in deputies:
        r = frame["robots"][n]
        navis = frame["robots"].get("Navis", {})
        if nav is None or nav["turn_deg"] is None or navis.get("heading_deg") is None or r.get("position_from") in (None, "none"):
            add(False, "%s: place unknown, cannot tell whether its LEDs stay in view" % n, blocking=False)
            continue
        cm_axis = (navis["heading_deg"] - 90.0 + float(cfg.get("geometry", {}).get("cm_axis_minus_navis_pointing_deg", -89.1)) + nav["turn_deg"]) % 360.0
        bearing = math.degrees(math.atan2(r["east_m"], r["north_m"])) % 360.0
        off = abs(wrap180(bearing - cm_axis))
        lim_off = float(lim.get("lights_max_off_axis_deg", 10.0))
        add(off <= lim_off, "%s stays %.0f° from the camera axis after Navis turns" % (n, off) if off <= lim_off else
            "%s would be %.0f° off the camera axis after Navis turns (at most %.0f°): the run will wait for you to move it into its box" % (
                n, off, lim_off), blocking=False)

    if command_busy:
        add(False, "Another tracking command is running")

    allowed = all(c["ok"] for c in checks if c["blocking"])
    move = None
    if tgt and deputies:
        move = g.baseline_move_m(frame["baseline_m"], wrap180(d["az_deg"] - tgt["az_deg"]))
    confirm = "Track %s." % star.get("name", "this star")
    if switch:
        confirm = ("This stops tracking %s. Alignment, search and injection start again from the beginning. Then track %s." %
                   (switch["from"], star.get("name", "this star")))
    return {"star": {"name": star.get("name"), "ra": ra, "dec": dec, "mag": star.get("mag")}, "state": state, "leaving": d["leaving"],
            "alt_deg": d["alt_deg"], "az_deg": d["az_deg"], "minutes_left": d["minutes_left"], "turns": d["turns"], "why": d["why"],
            "deputy_move_m": move, "checks": checks, "allowed": allowed and state != "unreachable", "switch": switch, "confirm": confirm,
            "t": now}
