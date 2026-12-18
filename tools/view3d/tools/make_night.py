"""Makes a replay of the night of 9 December 2026 (20:30-21:56) from the logs in Data\\Night_2026-12-09, in the
format of the view's own recordings (raw.py), so that the view can be tested on the one real night there is.

    python tools/make_night.py DATA_FOLDER [OUT_FILE]
        DATA_FOLDER: the logs, Night_2026-12-09 (not in git); OUT_FILE: by default  recordings\\night_2026-12-09\\raw_night.jsonl.gz
    python view_state.py --replay recordings\\night_2026-12-09 --speed 10

The logs do not hold the robots' replies, so most replies are MADE from them (written in the 'about' record at the
start of the file, and below). Nothing here is a measurement the logs do not have:
  - RC.status: loop and tracking states from the state machine's status logs (nav_*_status_log.txt); the star tracker
    offsets and their age from the plate solvers' own logs (*_PS_log.txt, 'Offset to RC'); el_dir and gains from the
    times in CLAUDE.md (Mike set them by hand; Navis's times are inferred there); the motor board fault from
    Sinistra's journal (block-buffered: the times are 'not later than'). The STEP COUNTS ARE NOT THE REAL ONES: they
    are made from the pointing of each solved image (heading and tilt turned into steps), only while the robot is in
    ROBOT_TRACK (closed loop: following the target minus the last offset; blind slew: by the offsets at its start);
    outside tracking they stand still, as they would while people push the bases (21:34-21:38). Roll and pitch are not in the logs (null).
  - PS.status: state and description from the status logs. PS.solve_result: one per 'Offset to RC' line, the
    pointing being the target minus the offsets (the 9 December plate solver had no solve_result command).
  - TS: the target the plate solver logged. FSM: CM process from start_CMalign/stop_CMalign, ranges from the Range
    events, power and motor levels from the Battery and Motor-Current events. ST processes were STOP all night (Mike
    ran tracking by hand).
  - CM (Navis's camera for Sinistra): the LED positions logged in led_positions.txt, turned into getAlignmentError
    with the server's own formula (checked: equal to what the state machine sent at 21:46:49) and Sinistra's
    calibration in port_setup.toml; 'Saving 1 frames' while positions were being logged.
  - Dextra was not used: nothing about it is in the file. No panel (it did not exist yet).
"""
import bisect
import gzip
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW = os.path.dirname(HERE)
sys.path.insert(0, VIEW)
import geometry as g  # noqa: E402
import links  # noqa: E402
import sky  # noqa: E402

AEDT = timezone(timedelta(hours=11))
DAY = "2026-12-09"
T0 = datetime(2026, 12, 9, 20, 30, 0, tzinfo=AEDT).timestamp()
T1 = datetime(2026, 12, 9, 21, 56, 0, tzinfo=AEDT).timestamp()
ARCSEC = 180.0 / math.pi * 3600.0
GSS = {"ROBOT_IDLE": 1, "ROBOT_TRANSLATE": 2, "ROBOT_RESONANCE": 3, "ROBOT_TRACK": 4, "ROBOT_DISCONNECT": 5}
ST = {"ST_IDLE": 0, "ST_READY_TO_SLEW": 1, "ST_SLEW_BLIND": 2, "ST_SLEW_CLOSE": 3, "ST_CENTROIDING": 4, "ST_ERROR": 5}
CM_NUM = {"RESET": 0, "FINDING_LEDS": 1, "AQUIRING": 2, "TRACKING": 3, "STOP": 4}


def ts(text):
    """'2026-12-09 21:17:30' or '2026-12-09T21:17:30' (Canberra time) -> unix time."""
    return datetime.strptime(text[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S").replace(tzinfo=AEDT).timestamp()


def at(t_hm):
    h, m, s = (int(x) for x in t_hm.split(":"))
    return datetime(2026, 12, 9, h, m, s, tzinfo=AEDT).timestamp()


class Steps:
    """A value that changes at given times (the last one before t)."""

    def __init__(self, first=None):
        self.t, self.v = [], []
        self.first = first

    def add(self, t, v):
        self.t.append(t)
        self.v.append(v)

    def get(self, t):
        i = bisect.bisect_right(self.t, t) - 1
        return self.first if i < 0 else self.v[i]


# ------------------------------------------------------------------ reading the logs
def status_log(path):
    """{('RC','GSS'): Steps, ('RC','ST'): Steps, ('PS','Main'): Steps of (state, text)} for 9 December."""
    out = {("RC", "GSS"): Steps(), ("RC", "ST"): Steps(), ("PS", "Main"): Steps(("IDLE", ""))}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.startswith(DAY):
                continue
            p = line.rstrip("\n").split(", ")
            if len(p) < 5:
                continue
            key = (p[2], p[3])
            if key in out:
                t = ts(p[0])
                if key == ("PS", "Main"):
                    out[key].add(t, (p[4], ", ".join(p[5:-1]) if len(p) > 6 else (p[5] if len(p) > 5 else "")))
                else:
                    out[key].add(t, p[4])
    return out


def ps_log(path):
    """[(t, dAZ rad, dALT rad, orientation rad)], and the target as Steps of (ra, dec)."""
    offs, target = [], Steps()
    last_tgt = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.startswith(DAY):
                continue
            p = line.rstrip("\n").split(", ")
            if len(p) >= 7 and p[3] == "Offset to RC":
                offs.append((ts(p[0]), float(p[4]), float(p[5]), float(p[6])))
            elif len(p) >= 5 and p[3] == "TS response":
                try:
                    d = json.loads(", ".join(p[4:]))
                    tgt = (float(d["RA"]), float(d["DEC"]))
                except (ValueError, KeyError):
                    continue
                if tgt != last_tgt:
                    target.add(ts(p[0]), tgt)
                    last_tgt = tgt
    return offs, target


def led_log(path):
    out = []
    rx = re.compile(r"LED1: ([-\d.]+),([-\d.]+),LED2: ([-\d.]+),([-\d.]+),Timestamp: (.+)")
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = rx.match(line.strip())
            if m and m.group(5).startswith(DAY):
                out.append((ts(m.group(5)), (float(m.group(1)), float(m.group(2))), (float(m.group(3)), float(m.group(4)))))
    return out


def fsm_events(path):
    ev = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith(DAY):
                p = line.rstrip("\n").split(", ", 3)
                if len(p) == 4:
                    ev.append((ts(p[0]), p[2], p[3]))
    return ev


# ------------------------------------------------------------------ making the replies
def make(data, out_path):
    cfg = links.load_config()
    setup = links.Setup(cfg, require_local=False)
    site = sky.Site(cfg["site"]["latitude_deg"], cfg["site"]["longitude_deg"])
    gcfg = cfg["geometry"]
    recs = []

    def rec(t, src, cmd, reply):
        if T0 <= t <= T1:
            recs.append({"t": round(t, 3), "src": src, "cmd": cmd,
                         "reply": reply if isinstance(reply, str) or reply is None else json.dumps(reply), "rtt": None})

    about = __doc__.split("\n\n", 1)[1]
    recs.append({"t": T0, "src": "meta", "cmd": "about", "reply": "Made by tools/make_night.py from the logs of 9 December 2026. " + about, "rtt": None})

    stat = {"Navis": status_log(os.path.join(data, "nav_Navis_status_log.txt")),
            "Sinistra": status_log(os.path.join(data, "nav_Sinistra_status_log.txt"))}
    pslog = {"Navis": ps_log(os.path.join(data, "Navis_PS_log.txt")),
             "Sinistra": ps_log(os.path.join(data, "Sinistra_PS_log.txt"))}
    target = pslog["Sinistra"][1]
    # the GUI set Achernar at 21:06:10 (the laptop's GUI command log, CLAUDE.md); the plate solvers only asked from 21:07
    k = bisect.bisect_right(target.t, at("21:06:10"))
    target.t.insert(k, at("21:06:10"))
    target.v.insert(k, (24.4285, -57.2368))
    # el_dir and gains, set by hand (CLAUDE.md, 9 December: Sinistra el_dir before 21:10:18, gains 21:16:34;
    # Navis el_dir about 21:26 and gains about 21:30:10 (inferred); after the bases were moved both were
    # started again at 21:38:10; the state machine's RC.stop at 21:46:54 cleared Sinistra's gains)
    el_dir = {"Navis": Steps(1), "Sinistra": Steps(1)}
    el_dir["Sinistra"].add(at("21:10:18"), -1)
    el_dir["Navis"].add(at("21:26:00"), -1)
    gains0, gains1 = [0.0, 0.0, 0.0, 0.0], [-0.02, 0.02, 0.0, 0.0]
    gains = {"Navis": Steps(gains0), "Sinistra": Steps(gains0)}
    for n, on in (("Sinistra", "21:16:34"), ("Navis", "21:30:10")):
        gains[n].add(at(on), gains1)
        gains[n].add(at("21:34:38"), gains0)
        gains[n].add(at("21:38:19" if n == "Sinistra" else "21:38:28"), gains1)
    gains["Sinistra"].add(at("21:46:54"), gains0)
    gains["Navis"].add(at("21:54:24"), gains0)
    fault = {"Navis": Steps(""), "Sinistra": Steps("")}
    fault["Sinistra"].add(at("21:10:24"), "motor board not found (Sinistra's journal; the time is 'not later than')")
    fault["Sinistra"].add(at("21:14:57"), "")

    # ---------------------------------------------------------- per robot: pointing from each solved image
    for name in ("Navis", "Sinistra"):
        rcfg = cfg["robot"][name]
        lean_c = rcfg.get("lean_constant_deg")
        offs = [o for o in pslog[name][0] if T0 - 60 <= o[0] <= T1]
        gss, stst, psm = stat[name][("RC", "GSS")], stat[name][("RC", "ST")], stat[name][("PS", "Main")]
        # the pointing of every solved image
        fixes = []
        for t, daz, dalt, orient in offs:
            ra, dec = target.get(t) or (24.4285, -57.2368)
            talt, taz = site.altaz(ra, dec, t)
            alt, az = talt - math.degrees(dalt), (taz - math.degrees(daz)) % 360.0
            q = site.zenith_angle_deg(alt, az, t)
            side = g.lean_side(math.degrees(orient), q, float(lean_c), float(gcfg.get("lean_tolerance_deg", 20.0))) if lean_c is not None else "+"
            side = side if side in rcfg.get("sides", ["+", "-"]) else "+"
            fixes.append({"t": t, "alt": alt, "az": az, "orient": math.degrees(orient) % 360.0,
                          "daz": daz * ARCSEC, "dalt": dalt * ARCSEC, "side": side,
                          "heading": g.heading_from_pointing(az, side), "tau": g.tau_from_alt(alt, side)})
        # unwrap the heading
        for i in range(1, len(fixes)):
            d = (fixes[i]["heading"] - fixes[i - 1]["heading"] + 180.0) % 360.0 - 180.0
            fixes[i]["heading"] = fixes[i - 1]["heading"] + d
        fix_t = [f["t"] for f in fixes]
        yaw = float(gcfg.get("yaw_arcsec_per_step", 0.068755))
        tau_step = float(rcfg.get("tau_per_step_arcsec", 0.090))
        # PS.solve_result, one per solved image
        for k, f in enumerate(fixes):
            rec(f["t"], name + ".PS", "PS.solve_result", {
                "id": k + 1, "running": False, "started": f["t"],
                "result": {"solved": True, "alt_deg": f["alt"], "az_deg": f["az"], "orientation_deg": f["orient"],
                           "image_time": f["t"], "simulated": False,
                           "note": "made from the plate solver's 'Offset to RC' log line (replay of 9 December)"}})
        # RC.status every 0.5 s. The step counts (in degrees here) move only when the motors would have moved them:
        #  - in the closed loop (ROBOT_TRACK, ST_SLEW_CLOSE) the robot keeps the star at the last offset, so the
        #    counts follow (target now - last offset);
        #  - in a blind slew they move by the offsets at the start of the slew, spread over the slew;
        #  - otherwise they stand still (pushing a base by hand does not change them: 21:34-21:38).
        steps_h, steps_tau = None, None
        prev_p = None
        slew = None                               # (t0, t1, d_heading, d_tau, done_fraction)
        cleared_at = None                         # the end of the last blind slew: offsets read 0 until a newer image
        counter = 0
        gss_t = list(stst.t)
        t = T0
        while t <= T1:
            gs, st = gss.get(t), stst.get(t)
            loop = GSS.get(gs, 1) if gs else 1
            stn = ST.get(st, 0) if st else 0
            i = bisect.bisect_right(fix_t, t) - 1
            p_now = None
            if i >= 0:
                f0 = fixes[i]
                c = target.get(t) or (24.4285, -57.2368)
                talt, taz = site.altaz(c[0], c[1], t)
                alt, az = talt - f0["dalt"] / 3600.0, (taz - f0["daz"] / 3600.0) % 360.0
                p_now = (g.heading_from_pointing(az, f0["side"]), g.tau_from_alt(alt, f0["side"]))
                if steps_h is None:
                    steps_h, steps_tau = f0["heading"], f0["tau"]
            if loop == 4 and stn == 2 and steps_h is not None:
                if slew is None:
                    j = bisect.bisect_right(gss_t, t)
                    t_end = gss_t[j] if j < len(gss_t) else t + 1.0
                    f0 = fixes[i] if i >= 0 else None
                    dh = f0["daz"] / 3600.0 if f0 else 0.0
                    dt = (-1.0 if (f0 and f0["side"] == "+") else 1.0) * (f0["dalt"] / 3600.0 if f0 else 0.0)
                    slew = [t, max(t_end, t + 0.5), dh, dt, 0.0]
                k = min(1.0, (t - slew[0] + 0.5) / (slew[1] - slew[0]))
                steps_h += slew[2] * (k - slew[4])
                steps_tau += slew[3] * (k - slew[4])
                slew[4] = k
            else:
                if slew is not None:
                    if slew[4] < 1.0 and steps_h is not None:
                        steps_h += slew[2] * (1.0 - slew[4])
                        steps_tau += slew[3] * (1.0 - slew[4])
                    cleared_at = t
                slew = None
                if loop == 4 and stn == 3 and p_now is not None and prev_p is not None and steps_h is not None:
                    steps_h += (p_now[0] - prev_p[0] + 180.0) % 360.0 - 180.0
                    steps_tau += p_now[1] - prev_p[1]
            prev_p = p_now
            if loop != 5:
                counter += 450
            wheels = 0 if steps_h is None else int(round(steps_h * 3600.0 / yaw / 3.0))
            gonio = 0 if steps_tau is None else int(round(steps_tau * 3600.0 / tau_step))
            last = fixes[i] if i >= 0 else None
            age = (t - last["t"]) if last else -1.0
            offsets = [last["daz"], last["dalt"]] if last else [0.0, 0.0]
            if cleared_at is not None and last is not None and last["t"] <= cleared_at:
                offsets = [0.0, 0.0]                 # cleared at the end of the blind slew (robot_driver, 8 December)
            rc = {"roll": None, "pitch": None, "delta_motors": [wheels, wheels, wheels, 0, 0, 0, gonio],
                  "loop_status": loop, "gss_state": gs or "ROBOT_IDLE", "loop_counter": counter,
                  "st_status": stn, "st_state": st or "ST_IDLE", "gonio_limits": -1,
                  "link": "ok" if not fault[name].get(t) else "lost", "fault": fault[name].get(t),
                  "el_dir": el_dir[name].get(t), "el_dir_set": el_dir[name].get(t) == -1,
                  "el_dir_from": "command" if el_dir[name].get(t) == -1 else "default",
                  "offset_age_s": round(age, 2), "gains": gains[name].get(t),
                  "st_offsets": offsets,
                  "replay_note": "made from the logs; step counts made from the solved pointing"}
            rec(t, name + ".RC", "RC.status", rc)
            if abs((t * 2) % 2) < 1e-6:           # every second
                state, text = psm.get(t)
                rec(t + 0.1, name + ".PS", "PS.status", {"state": 1 if state == "RUNNING" else 0, "state_name": state,
                                                        "description": text})
            t += 0.5

    # ---------------------------------------------------------- the target
    t = T0
    while t <= T1:
        c = target.get(t)
        if c:
            rec(t + 0.2, "TS", "TS.getCoordinates", {"RA": c[0], "DEC": c[1]})
            rec(t + 0.25, "TS", "TS.getTargetName", "* alf Eri" if abs(c[0] - 24.4285) < 1e-3 else "star 4")
        t += 2.0

    # ---------------------------------------------------------- the state machine
    ev = fsm_events(os.path.join(data, "nav_FSM_level_events_log.txt"))
    cm_on = Steps(False)
    rng = Steps({"state": "IDLE"})
    power = {"Sinistra": Steps("UNKNOWN")}
    motor = {"Navis": Steps("UNKNOWN"), "Sinistra": Steps("UNKNOWN")}
    for t, tag, text in ev:
        if tag == "Cmd-Rec" and "start_CMalign Sinistra" in text:
            cm_on.add(t, True)
        elif tag == "Cmd-Rec" and "stop_CMalign Sinistra" in text:
            cm_on.add(t, False)
        elif tag == "Range":
            m = re.match(r"Sinistra: move to (\d+) mm started", text)
            if m:
                rng.add(t, {"state": "MOVING", "message": text, "target_mm": float(m.group(1)), "t0": t})
            m = re.match(r"Sinistra: move to (\d+) mm DONE: at ([\d.]+) mm \(target \d+ mm, started at (\d+) mm\)", text)
            if m:
                rng.add(t, {"state": "DONE", "message": text, "target_mm": float(m.group(1)), "d_mm": float(m.group(2)),
                            "error_mm": round(float(m.group(2)) - float(m.group(1)), 2), "start_mm": float(m.group(3))})
        elif tag in ("Battery", "Motor-Current"):
            m = re.match(r"(\w+): (\w+) -> (\w+)", text)
            if m:
                (power if tag == "Battery" else motor).setdefault(m.group(1), Steps("UNKNOWN")).add(t, m.group(3))
    # the levels before the first event of the window: the last one before it
    # LEDs
    leds = led_log(os.path.join(data, "led_positions.txt"))
    led_t = [x[0] for x in leds]
    cal = setup.cm["Sinistra"]
    size = tuple(gcfg.get("cm_image", [1440, 1080]))
    ppr = float(gcfg.get("pix_per_rad", 2202.898))
    scale = 1.023                              # range_scale in servers/coarse_metrology/config/SinistraCoarseMet.toml

    def align_reply(p1, p2):
        a1, a2 = g.led_angles(p1, p2, size, ppr)
        if a1[0] > a2[0]:                      # the server calls the LED with the smaller x 'LED 1'
            a1, a2 = a2, a1
        d_raw = g.led_distance_mm(a1, a2)
        if d_raw is None or min(p1 + p2) < 0:
            return None                        # no pair of LEDs in this frame
        ud, lr = g.alignment_error(a1, a2, d_raw, cal["beta"], cal["gamma"], cal["x0"], cal["alpha_c"])
        return {"alpha_1": {"x": a1[0], "y": a1[1]}, "alpha_2": {"x": a2[0], "y": a2[1]},
                "dlt_p": {"x": ud, "y": lr}, "d_raw_mm": d_raw, "d_mm": d_raw * scale}

    t = T0
    k = 0
    while t <= T1:
        i = bisect.bisect_right(led_t, t) - 1
        saving = i >= 0 and t - led_t[i] < 3.0
        if k % 2 == 0:
            rec(t + 0.3, "CM.Sinistra", "CM.status", "Camera Running! Saving %d frames per file" % (1 if saving else 0))
        r_now = align_reply(leds[i][1], leds[i][2]) if saving else None
        if r_now:
            rec(t + 0.35, "CM.Sinistra", "CM.getAlignmentError", r_now)
        # the state machine
        on = cm_on.get(t)
        cmstate = "STOP"
        if on:
            cmstate = "AQUIRING"
            if r_now and max(abs(r_now["dlt_p"]["x"]), abs(r_now["dlt_p"]["y"])) <= 5.0:
                cmstate = "TRACKING"
        which = k % 3
        if which == 0:
            rec(t + 0.4, "FSM", "fsm_status CM", "{'Dextra': <CoarseMetState.STOP: 4>, 'Sinistra': <CoarseMetState.%s: %d>}" % (cmstate, CM_NUM[cmstate]))
        elif which == 1:
            rec(t + 0.4, "FSM", "fsm_status ST", "{'Navis': <StarTrackerState.STOP: 7>, 'Dextra': <StarTrackerState.STOP: 7>, 'Sinistra': <StarTrackerState.STOP: 7>}")
        else:
            r = dict(rng.get(t))
            if r.get("state") == "MOVING":
                r["running_s"] = round(t - r.pop("t0"), 1)
            rec(t + 0.4, "FSM", "range_status", {"Sinistra": r, "Dextra": {"state": "IDLE"}})
        if k % 10 == 0:
            rec(t + 0.45, "FSM", "power_status", {n: {"level": s.get(t)} for n, s in power.items()})
            rec(t + 0.46, "FSM", "motor_status", {n: {"level": s.get(t)} for n, s in motor.items()})
        t += 1.0
        k += 1

    recs.sort(key=lambda r: r["t"])
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with gzip.open(out_path, "wt", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(recs)


def main():
    if len(sys.argv) < 2:
        sys.exit("give the folder with the logs of the night (Night_2026-12-09)")
    data = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(VIEW, "recordings", "night_2026-12-09", "raw_night.jsonl.gz")
    n = make(data, out)
    print("%d records -> %s" % (n, out))


if __name__ == "__main__":
    main()
