"""From the servers' replies (store.py) to one frame of the view (plan 4.3, 5, 6, 7, 8). Every judgement is made
here, not in the page: stage, colours, solid or see-through, the checks before tracking a star. No network here,
so replays and tests go through exactly this code.

All times are the source's clock (`now`): the wall clock live, the recorded clock in a replay.
"""
import json
import math
import os
import re
import time
from collections import deque

import geometry as g
from links import active, as_json, as_text, parse_fsm_states, roster
from panel_rules import RobotJudge, SEARCH_TEXT
from sky import Site, wrap180

HERE = os.path.dirname(os.path.abspath(__file__))
SOLID = ("star", "led", "origin")           # drawn solid; sim a little lighter; steps, hand, none see-through
SEARCH_STATES = ("SEARCHING", "PAUSED", "VERIFYING", "CENTRING", "FOUND", "HOLDING")
ST_ARCSEC = 14.2                            # deputy star tracker, arcsec per pixel (search_core.ST_ARCSEC)
FI_ARCSEC = 0.67                            # FI camera, on the sky
ESTOP_HOLD_S = 120.0                        # a finished emergency stop still counts as "pressed" this long
SWITCHES_STALE_S = 5.0                      # the command program sends its switches every second (2026-12-21)


def _num(v, default=None):
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def load_stars(path=None):
    path = path or os.path.join(HERE, "web", "data", "stars.json")
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d.get("stars", [])
    except (OSError, ValueError):
        return []


def fi_field(cfg):
    """Sinistra's light reaches this part of the FI sensor (fi_search.toml [..] field, measured 8 December)."""
    try:
        import tomllib
        with open(os.path.join(cfg.get("pyxis_repo", ""), "servers", "fi_search", "fi_search.toml"), "rb") as f:
            c = tomllib.load(f)
        for v in c.values():
            if isinstance(v, dict) and "field" in v:
                return [float(x) for x in v["field"]]
        if "field" in c:
            return [float(x) for x in c["field"]]
    except (OSError, ValueError, KeyError):
        pass
    return [584.0, 837.0, 520.0, 737.0]


def square_spiral(rings):
    """Copied from pyxis servers/fi_search/search_core.py (2026-12-16): [(0,0), (1,0), (1,1), (0,1), (-1,1), ...]."""
    pts = [(0, 0)]
    x = y = 0
    dx, dy, run = 1, 0, 1
    total = (2 * int(rings) + 1) ** 2
    while len(pts) < total:
        for _ in range(2):
            for _ in range(run):
                x, y = x + dx, y + dy
                pts.append((x, y))
                if len(pts) == total:
                    return pts
            dx, dy = -dy, dx
        run += 1
    return pts


# =================================================================== one robot's pose
class Pose:
    """Heading, tilt and pointing of one robot (plan 5.2, 5.3). A fix comes from a star (tracking offsets or a solved
    image) or the simulated sky; between fixes the step counts carry it on."""

    def __init__(self, name, rcfg, gcfg):
        self.name = name
        self.sides = list(rcfg.get("sides", ["+", "-"]))
        self.lean_c = rcfg.get("lean_constant_deg")
        self.tau_step = float(rcfg.get("tau_per_step_arcsec", 0.090))
        self.max_tilt = float(rcfg.get("max_tilt_deg", 45.0))
        self.stale_s = float(rcfg.get("stale_s", 3.0))
        self.yaw_step = float(gcfg.get("yaw_arcsec_per_step", 0.068755))
        self.vert_lim = float(gcfg.get("vertical_heading_limit_deg", 3.0))
        self.moved_lim = float(gcfg.get("moved_heading_deg", 2.0))
        self.lean_tol = float(gcfg.get("lean_tolerance_deg", 20.0))
        self.fix = None             # {t, steps, heading, tau, from}
        self.side_seen = None       # (side, t) from a solved image
        self.solve_used = None
        self.last_steps = None
        self.moved = False          # a new star fix disagreed with the step counts: carried (shown for moved_show_s)
        self.moved_at = None
        self.moved_n = 0            # how many times: the place of a deputy starts again from the next LED fix after one
        self.moved_show = float(gcfg.get("moved_show_s", 120.0))
        self.hist = []              # (t, steps) of the last 2 minutes: the counts when an image was taken
        self.steps_reset = False
        self.out = {}

    def _side(self, rc, site):
        el_side = g.side_from_el_dir(rc.get("el_dir")) if rc else None
        if self.sides == ["+"]:
            side, src = "+", "fixed"
        elif self.side_seen:
            side, src = self.side_seen[0], "star image"
        elif el_side:
            side, src = el_side, "el_dir"
        else:
            side, src = "+", "assumed"
        mismatch = bool(self.side_seen and el_side and self.side_seen[0] != el_side)
        return side, src, mismatch, el_side

    def update(self, now, rc, rc_age, solve, sim, target_altaz, hand, site):
        steps = rc.get("delta_motors") if rc else None
        if steps is not None and len(steps) >= 7:
            steps = [float(v) for v in steps[:7]]
            if self.last_steps is not None and all(v == 0 for v in steps) and any(v != 0 for v in self.last_steps):
                # the motor board restarted: its counts start again at 0
                self.steps_reset = True
                if self.fix is not None:
                    # carry the pose to the last counts before the restart, then count again from 0
                    h, tau = self._carry([float(v) for v in self.last_steps])
                    self.fix = dict(self.fix, heading=h, tau=tau, steps=steps, estimated=True)
            self.last_steps = steps
            self.hist.append((now, steps))
            while self.hist and now - self.hist[0][0] > 120.0:
                self.hist.pop(0)
        else:
            steps = self.last_steps

        # which side the tube leans to, from the last solved image (orientation minus the zenith's angle)
        if solve and solve.get("solved") and self.lean_c is not None and solve.get("orientation_deg") is not None:
            t_img = _num(solve.get("image_time"), now)
            q = site.zenith_angle_deg(solve["alt_deg"], solve["az_deg"], t_img)
            s = g.lean_side(_num(solve["orientation_deg"]), q, float(self.lean_c), self.lean_tol)
            if s in self.sides:
                self.side_seen = (s, t_img)
        side, side_from, mismatch, el_side = self._side(rc, site)

        new, src, img_steps = None, None, None
        tracking = bool(rc) and rc.get("loop_status") == 4 and rc.get("st_status") == 3
        age = _num(rc.get("offset_age_s"), -1.0) if rc else -1.0
        if tracking and target_altaz and 0 <= age < self.stale_s and rc_age is not None and rc_age < 2.5:
            new, src = g.pointing_from_offsets(target_altaz[0], target_altaz[1], rc.get("st_offsets") or [0, 0]), "star"
        elif sim and sim.get("on") and sim.get("pointing"):
            p = sim["pointing"]
            new, src = (_num(p.get("alt")), _num(p.get("az"))), "sim"
        elif solve and solve.get("solved") and not solve.get("simulated") and solve.get("image_time") != self.solve_used:
            self.solve_used = solve.get("image_time")
            if now - _num(solve.get("image_time"), 0.0) < 60.0:
                new, src = (_num(solve.get("alt_deg")), _num(solve.get("az_deg"))), "star"
                img_steps = self.steps_at(_num(solve.get("image_time"), now))
        # an image is where the robot pointed when it was taken: the fix is tied to the counts of that moment, and
        # the robot is carried from there to now by the counts (the review of 2026-12-18: a 50 s old image of a robot
        # that has turned 20 deg since was drawn as measured); where the counts moved since, it is an estimate
        fix_steps = steps
        if src == "star" and not tracking and new is not None and steps is not None:
            fix_steps = img_steps if img_steps is not None else steps

        if new is not None and None not in new and steps is not None:
            tau = g.tau_from_alt(new[0], side)
            heading = g.heading_from_pointing(new[1], side)
            heading_src = src
            if self.fix is not None:
                guess = self._carry(fix_steps)[0]
                if abs(tau) < self.vert_lim:
                    heading, heading_src = guess, "steps"     # near the vertical the azimuth says nothing
                elif src == "star" and self.fix["from"] == "star" and abs(wrap180(heading - guess)) > self.moved_lim:
                    self.moved_at, self.moved_n = now, self.moved_n + 1
            elif abs(tau) < self.vert_lim:
                heading_src = "none"
            self.fix = {"t": now, "steps": fix_steps, "heading": heading, "tau": tau, "from": src, "heading_from": heading_src}
            self.steps_reset = False
            if fix_steps is steps or fix_steps == steps:
                out = {"heading_deg": heading, "heading_from": heading_src, "tau_deg": tau, "pointing": new, "pointing_from": src}
            else:                                         # the counts moved since the image: carried, an estimate
                h2, tau2 = self._carry(steps)
                same = abs(wrap180(h2 - heading)) < 0.05 and abs(tau2 - tau) < 0.05
                out = {"heading_deg": h2, "heading_from": heading_src if same else ("none" if heading_src == "none" else "steps"),
                       "tau_deg": tau2, "pointing": new if same else g.tube_pointing(h2, tau2), "pointing_from": src if same else "steps"}
        elif self.fix is not None and steps is not None:
            heading, tau = self._carry(steps)
            alt, az = g.tube_pointing(heading, tau)
            out = {"heading_deg": heading, "heading_from": "none" if self.fix["heading_from"] == "none" else "steps",
                   "tau_deg": tau, "pointing": (alt, az), "pointing_from": "steps"}
        elif hand and _num(hand.get("heading_deg")) is not None:
            heading = _num(hand.get("heading_deg")) % 360.0
            tau = _num(hand.get("tilt_deg"), 0.0)
            out = {"heading_deg": heading, "heading_from": "hand", "tau_deg": tau,
                   "pointing": g.tube_pointing(heading, tau), "pointing_from": "hand"}
        else:
            out = {"heading_deg": None, "heading_from": "none", "tau_deg": None, "pointing": None, "pointing_from": "none"}
        self.moved = self.moved_at is not None and now - self.moved_at < self.moved_show
        out.update(side=side, side_from=side_from, side_mismatch=mismatch, el_side=el_side, moved=self.moved,
                   moved_n=self.moved_n, steps_reset=self.steps_reset, tracking=tracking)
        self.out = out
        return out

    def steps_at(self, t):
        """The counts at time t (the last ones reported before it), from the last 2 minutes; None if older."""
        best = None
        for ts, st in self.hist:
            if ts <= t + 0.25:
                best = st
            else:
                break
        return best

    def _carry(self, steps):
        f = self.fix
        heading = f["heading"] + self.yaw_step * (g.wheel_sum(steps) - g.wheel_sum(f["steps"])) / 3600.0
        tau = f["tau"] + self.tau_step * (steps[6] - f["steps"][6]) / 3600.0
        return heading % 360.0, tau


# =================================================================== the LEDs a deputy shows to Navis
class Leds:
    """New LED measurements only (plan 4.2): the camera saves one frame per file AND the positions changed within
    the last 3 s; the first reading is only a baseline; a jump of the separation by more than 20 % is thrown away."""

    def __init__(self, stale_s=3.0, jump=0.2):
        self.stale_s, self.jump = stale_s, jump
        self.sig, self.sig_at, self.t_used = None, None, None
        self.sep = None
        self.value = None
        self.dropped = 0

    def update(self, now, cm_state, reply_t, reply, d_extra=None):
        saving = "Saving 1 frames" in (cm_state or "")
        if reply is not None and reply_t != self.t_used:
            self.t_used = reply_t
            try:
                a1 = (float(reply["alpha_1"]["x"]), float(reply["alpha_1"]["y"]))
                a2 = (float(reply["alpha_2"]["x"]), float(reply["alpha_2"]["y"]))
                sig = a1 + a2
                sep = math.hypot(a1[0] - a2[0], a1[1] - a2[1])
            except (KeyError, TypeError, ValueError):
                sig = None
            if sig is not None and sig != self.sig and sep > 0:
                if self.sep is not None and abs(sep / self.sep - 1.0) > self.jump:
                    self.dropped += 1           # a wrong LED (Sinistra turned 4.4 deg on 8 December: +494 mm)
                    if self.dropped >= 3:       # three in a row: it is real (moved), take it as a new baseline
                        self.sep, self.sig, self.sig_at, self.dropped = sep, sig, None, 0
                else:
                    first = self.sig is None
                    self.sig, self.sep, self.dropped = sig, sep, 0
                    self.sig_at = None if first else reply_t
                    d_raw = _num(reply.get("d_raw_mm")) or g.led_distance_mm(a1, a2)
                    d_mm = _num(reply.get("d_mm")) or (d_extra if d_extra else d_raw)
                    dl = reply.get("dlt_p") or {}
                    self.value = {"a1": a1, "a2": a2, "d_mm": d_mm, "d_raw_mm": d_raw,
                                  "ud_mm": _num(dl.get("x")), "lr_mm": _num(dl.get("y")), "t": reply_t}
        fresh = saving and self.sig_at is not None and now - self.sig_at <= self.stale_s
        return {"fresh": bool(fresh), "saving": saving, "value": self.value,
                "age_s": None if self.sig_at is None else now - self.sig_at}


# =================================================================== where a deputy stands
class Place:
    def __init__(self, name, gcfg):
        self.name = name
        self.gcfg = gcfg
        self.fix = None             # {east, north, steps}
        self.moved = False
        self.last = None
        self.last_steps = None

    def _carried(self, steps, heading):
        gc = self.gcfg
        d = [steps[i] - self.fix["steps"][i] for i in range(3)]
        x, y = g.body_move_mm(d, float(gc.get("wheel_mm_per_step", 0.000295)))
        k = float(gc.get("odometer_factor", 1.07)) / 1000.0
        de, dn = g.body_to_world(x * k, y * k, heading)
        return self.fix["east"] + de, self.fix["north"] + dn

    def update(self, leds, navis_pose, pose, steps, hand, default_xy):
        out = self._update(leds, navis_pose, pose, steps, hand, default_xy)
        if steps is not None:
            self.last_steps = list(steps)
        return out

    def _update(self, leds, navis_pose, pose, steps, hand, default_xy):
        gc = self.gcfg
        out = {"east_m": None, "north_m": None, "position_from": "none", "bearing_deg": None, "d_mm": None}
        navis_az = None
        if navis_pose.get("heading_deg") is not None:
            navis_az = (navis_pose["heading_deg"] - 90.0) % 360.0        # Navis leans to its left only
        if leds["fresh"] and leds["value"] and navis_az is not None:
            v = leds["value"]
            cm_axis = navis_az + float(gc.get("cm_axis_minus_navis_pointing_deg", -89.1))
            mid_y = (v["a1"][1] + v["a2"][1]) / 2.0
            bearing = (cm_axis - math.degrees(mid_y)) % 360.0
            e, n = g.deputy_place(bearing, v["d_mm"], float(gc.get("led_behind_axis_m", 0.055)), float(gc.get("camera_from_navis_axis_m", 0.0)))
            self.fix = {"east": e, "north": n, "steps": steps, "moved_n": pose.get("moved_n", 0)}
            self.moved = False
            # the distance is measured; the direction is measured only when Navis's own heading is (a star image or
            # the simulated sky); typed in by hand or carried by the counts, the place is an estimate (the review)
            measured = navis_pose.get("heading_from") in ("star", "sim")
            out.update(east_m=e, north_m=n, position_from="led" if measured else "led_estimate", bearing_deg=bearing, d_mm=v["d_mm"],
                       note="" if measured else "distance measured; direction from Navis's %s heading" % (
                           {"hand": "typed-in", "steps": "carried"}.get(navis_pose.get("heading_from"), "estimated")))
        elif self.fix is not None and self.fix.get("moved_n", 0) == pose.get("moved_n", 0) and steps is not None \
                and self.fix["steps"] is not None and pose.get("heading_deg") is not None:
            if all(v == 0 for v in steps[:3]) and any(v != 0 for v in self.fix["steps"][:3]) and self.last_steps is not None:
                # the motor board restarted: carry to its last counts, then count again from 0
                e0, n0 = self._carried(self.last_steps, pose["heading_deg"])
                self.fix = {"east": e0, "north": n0, "steps": list(steps), "moved_n": self.fix.get("moved_n", 0)}
            e, n = self._carried(steps, pose["heading_deg"])
            out.update(east_m=e, north_m=n, position_from="steps")
        elif hand and _num(hand.get("east_m")) is not None:
            out.update(east_m=_num(hand["east_m"]), north_m=_num(hand.get("north_m"), 0.0), position_from="hand")
        elif self.fix is not None:
            moved = self.fix.get("moved_n", 0) != pose.get("moved_n", 0)
            out.update(east_m=self.fix["east"], north_m=self.fix["north"], position_from="none",
                       note="carried? waiting for the LEDs" if moved else "")
        elif default_xy is not None:
            out.update(east_m=default_xy[0], north_m=default_xy[1], position_from="none")
        if out["east_m"] is not None and navis_az is not None:
            out["bearing_deg"] = out["bearing_deg"] or math.degrees(math.atan2(out["east_m"], out["north_m"])) % 360.0
        return out


# =================================================================== the model
class Model:
    def __init__(self, cfg, store, mode="live", stars=None):
        self.cfg, self.store, self.mode = cfg, store, mode
        self.test_tracking = False
        # the two safety switches (2026-12-21) as the command program of this mode last said (view_state.py
        # /api/switches), and when (time.monotonic()); without it for SWITCHES_STALE_S: the config's (off) again
        self.switches_said, self.switches_t = None, None
        self.site = Site.from_config(cfg)
        self.roster = [(n, s) for n, s in roster(cfg) if s != "absent"]
        self.active = active(cfg)
        self.deputy = cfg.get("deputy", "Sinistra")
        self.panel_deputy = cfg.get("panel_deputy", "Sinistra")        # the deputy the panel's alignment card is about
        self.deputies = [n for n in self.active if n != "Navis"]
        self.gcfg = cfg.get("geometry", {})
        self.lim = cfg.get("limits", {})
        rc_cfg = cfg.get("robot", {})
        tcfg = cfg.get("tracking", {})
        self.rcfg = {n: rc_cfg.get(n, {}) for n, _ in roster(cfg)}
        self.judges = {n: RobotJudge(n, tcfg.get("good_arcsec", 100.0), float(self.rcfg[n].get("stale_s", 3.0)),
                                     tcfg.get("lost_stale_s", 120.0)) for n in self.active}
        self.poses = {n: Pose(n, self.rcfg[n], self.gcfg) for n in self.active}
        self.places = {n: Place(n, self.gcfg) for n in self.deputies}
        acfg = cfg.get("align", {})
        self.leds = {n: Leds(acfg.get("stale_s", 3.0), acfg.get("jump", 0.2)) for n in self.deputies}
        self.good_mm = float(acfg.get("good_mm", 5.0))
        self.baseline_m = float((cfg.get("_saved") or {}).get("baseline_m", cfg.get("baseline_m", 1.3)))
        self.hand_path = os.path.join(HERE, "hand.json")
        self.hand, self.hand_mtime = {}, None
        self.stars = stars if stars is not None else load_stars()
        self.field = fi_field(cfg)
        self.events = deque(maxlen=30)
        self.prev = {}
        self.slew_from = {}
        self.search_hist = {"key": None, "cmd": [], "star": [], "found": None}
        self.det_seen = (None, None)        # (detection t, local time it changed)
        self.frame_no = 0
        self.last = None

    # ------------------------------------------------------------------ reading the store
    def _json(self, src, cmd):
        t, r = self.store.answer(src, cmd)
        return t, as_json(r)

    def _hand(self):
        try:
            m = os.path.getmtime(self.hand_path)
        except OSError:
            self.hand, self.hand_mtime = {}, None
            return self.hand
        if m != self.hand_mtime:
            self.hand_mtime = m
            try:
                with open(self.hand_path, encoding="utf-8") as f:
                    d = json.load(f)
                self.hand = {k: v for k, v in d.items() if isinstance(v, dict)}
            except (OSError, ValueError):
                self.hand = {}
        return self.hand

    def target(self, now):
        t, c = self._json("TS", "TS.getCoordinates")
        if not c:
            return None
        ra, dec = _num(c.get("RA")), _num(c.get("DEC"))
        if ra is None or dec is None or (ra == 0.0 and dec == 0.0):
            return None
        _, name = self.store.answer("TS", "TS.getTargetName")
        name = " ".join(str(as_text(name) or "").split()).lstrip("* ").strip('"')
        if not name or name.startswith("RA "):
            name = self.star_name(ra, dec) or name
        alt, az = self.site.altaz(ra, dec, now)
        return {"ra_deg": ra, "dec_deg": dec, "name": name, "alt_deg": alt, "az_deg": az,
                "az_rate_arcsec_s": self.site.az_rate(ra, dec, now), "age_s": now - t}

    def star_name(self, ra, dec, tol=0.01):
        """Name of a star of our list within 0.01 deg (plan 10.5)."""
        best = None
        for s in self.stars:
            if abs(s["dec"] - dec) < tol and abs(wrap180(s["ra"] - ra)) * math.cos(math.radians(dec)) < tol:
                best = s
                break
        return best["name"] if best else None

    def panel(self, now):
        """Emergency stop and whether the panel runs at all (plan 7.8)."""
        t, r = self._json("panel", "status.json")
        out = {"running": False, "estop": None, "estop_active": False, "text": "Panel not running"}
        if r is None or t is None:
            return out
        mtime = _num(r.get("mtime"), 0.0)
        st = r.get("status") or {}
        age = now - mtime if self.mode != "replay" else now - t
        if age > 3.0 or not st:
            return out
        out.update(running=True, text="")
        al = st.get("align") or {}
        # the panel asks the state machine about the alignment every 2 s; this window only every 9 s (it must not slow
        # down the emergency stop: tests/stress.py), so while the panel runs its answer is the fresher one
        out["align_on"] = al.get("on") if isinstance(al.get("on"), bool) else None
        e = st.get("estop")
        if e:
            res = str(e.get("result", ""))
            when = None
            m = re.match(r"(\d+):(\d+):(\d+)", str(e.get("pressed", "")))
            if m:
                lt = list(time.localtime(mtime))
                lt[3], lt[4], lt[5] = int(m.group(1)), int(m.group(2)), int(m.group(3))
                when = time.mktime(tuple(lt))
                if when > mtime + 60:
                    when -= 86400
            recent = when is not None and mtime - when < ESTOP_HOLD_S
            out["estop"] = {"pressed": e.get("pressed"), "result": res, "robots": e.get("robots") or {}}
            out["estop_active"] = res in ("stopping", "holding", "failed") or recent
            out["text"] = "EMERGENCY STOP %s: %s" % (e.get("pressed", ""), res)
        return out

    # ------------------------------------------------------------------ the frame
    def frame(self, now):
        self.frame_no += 1
        hand = self._hand()
        warnings = []
        tgt = self.target(now)
        tgt_altaz = (tgt["alt_deg"], tgt["az_deg"]) if tgt else None
        panel = self.panel(now)
        _, cm_fsm = self.store.answer("FSM", "fsm_status CM")
        _, st_fsm = self.store.answer("FSM", "fsm_status ST")
        cm_proc, st_proc = parse_fsm_states(cm_fsm) or {}, parse_fsm_states(st_fsm) or {}
        _, rng = self._json("FSM", "range_status")
        _, power = self._json("FSM", "power_status")
        _, motor = self._json("FSM", "motor_status")
        fs_t, fs = self._json("FS", "FS.status")
        fs_fresh = fs if (fs is not None and fs_t is not None and now - fs_t < 6.0) else None

        robots = {}
        sims = []
        for name in self.active:
            rc_t, rc = self._json(name + ".RC", "RC.status")
            rc_age = None if rc_t is None else now - rc_t
            asked = self.store.asked_at(name + ".RC", "RC.status")
            if rc is not None and rc_age is not None and rc_age > 2.0:
                rc_ok = False
            else:
                rc_ok = rc is not None
            ps_t, ps = self._json(name + ".PS", "PS.status")
            _, sr = self._json(name + ".PS", "PS.solve_result")
            solve = (sr or {}).get("result") if sr else None
            _, sim = self._json(name + ".PS", "PS.sim_status")
            if ps and ps.get("sim_sky"):
                sims.append(name)
            else:
                sim = None
            pose = self.poses[name].update(now, rc, rc_age, solve, sim, tgt_altaz, hand.get(name), self.site)
            judge = self.judges[name].update(now, rc, rc_age, ps if (ps_t is not None and now - ps_t < 5) else None,
                                             (tgt["alt_deg"], tgt["az_rate_arcsec_s"]) if tgt else None,
                                             we_stopped=panel["estop_active"])
            line = None
            code = judge["code"]
            if code == "track_good":
                line = "good"
            elif code.startswith("track"):
                line = "warn"
            elif code == "lost":
                line = "lost"
            elif code == "slew":
                line = "slew"
            slew = None
            if rc and rc.get("loop_status") == 4 and rc.get("st_status") == 2:
                if name not in self.slew_from:
                    o = rc.get("st_offsets") or [0, 0]
                    self.slew_from[name] = (o[0] / 3600.0, o[1] / 3600.0)
                left = None
                if tgt and pose["pointing"]:
                    left = wrap180(tgt["az_deg"] - pose["pointing"][1])
                slew = {"turn_deg": self.slew_from[name][0], "tilt_deg": self.slew_from[name][1], "left_deg": left}
            else:
                self.slew_from.pop(name, None)
            reply = "ok" if rc_ok else ("never" if rc_t is None else "no reply")
            if asked is not None and rc_t is not None and asked - rc_t > 2.0:
                reply = "no reply"
            if pose["side_mismatch"]:
                warnings.append("%s leans to its %s, but el_dir says %s: the elevation would turn the wrong way" % (
                    name, "left" if pose["side"] == "+" else "right", "left" if pose["el_side"] == "+" else "right"))
            if pose["steps_reset"]:
                warnings.append("%s: step counts went back to 0 (motor board restarted); its place is an estimate" % name)
            robots[name] = {
                "name": name, "status": "active", "color": self.rcfg[name].get("color", "#cccccc"),
                "reply": reply, "rc_age_s": rc_age,
                "heading_deg": pose["heading_deg"], "heading_from": pose["heading_from"],
                "tau_deg": pose["tau_deg"], "side": pose["side"], "side_from": pose["side_from"],
                "pointing": None if not pose["pointing"] else {"alt_deg": pose["pointing"][0], "az_deg": pose["pointing"][1]},
                "pointing_from": pose["pointing_from"], "moved": pose["moved"],
                "label": judge["label"], "sub": judge["sub"], "level": judge["level"], "code": code,
                "line": line, "off_sky_arcsec": judge["sky"], "slew": slew, "lost_for_s": judge["lost_for"],
                "max_tilt_deg": float(self.rcfg[name].get("max_tilt_deg", 45.0)), "sides": self.poses[name].sides,
                "el_dir": rc.get("el_dir") if rc else None, "fault": (rc or {}).get("fault") or "",
                "loop_status": (rc or {}).get("loop_status"), "st_status": (rc or {}).get("st_status"),
                "steps": (rc or {}).get("delta_motors"), "sim": name in sims,
                "st_process": st_proc.get(name), "ps_state": (ps or {}).get("state"),
                "power": (power or {}).get(name, {}).get("level") if power else None,
                "motor": (motor or {}).get(name, {}).get("level") if motor else None,
            }
            if name == "Navis":
                robots[name].update(east_m=0.0, north_m=0.0, position_from="origin")

        # ideal places (plan 5.5) and where the deputies stand (5.4)
        ideal = {}
        dep_names = [n for n, s in self.roster if n != "Navis"]
        if tgt:
            for when, label in ((now, "now"), (now + 900, "15 min"), (now + 1800, "30 min")):
                az = self.site.altaz(tgt["ra_deg"], tgt["dec_deg"], when)[1]
                for n, (e, nn, h) in g.ideal_places(az, self.baseline_m, dep_names, float(self.gcfg.get("led_behind_axis_m", 0.055)),
                                                    float(self.gcfg.get("camera_from_navis_axis_m", 0.0))).items():
                    ideal.setdefault(n, {})[label] = {"east_m": e, "north_m": nn, "heading_deg": h}
        align = {}
        navis_pose = robots.get("Navis", {})
        for n in self.deputies:
            cm_src = "CM." + n
            _, st_text = self.store.answer(cm_src, "CM.status")
            cm_state = as_text(st_text) or ""
            at, ar = self._json(cm_src, "CM.getAlignmentError")
            _, dd = self._json(cm_src, "CM.getDistance")
            leds = self.leds[n].update(now, cm_state, at, ar, _num((dd or {}).get("d_mm")))
            rb = robots[n]
            default = None
            if n in ideal:
                default = (ideal[n]["now"]["east_m"], ideal[n]["now"]["north_m"])
            else:
                default = (self.baseline_m + 0.055, 0.0) if n == "Sinistra" else (-(self.baseline_m + 0.055), 0.0)
            place = self.places[n].update(leds, navis_pose, self.poses[n].out, self.poses[n].last_steps, hand.get(n), default)
            rb.update(east_m=place["east_m"], north_m=place["north_m"], position_from=place["position_from"],
                      position_note=place.get("note", ""), bearing_deg=place["bearing_deg"])
            on = cm_proc.get(n) not in (None, "STOP")
            if n == self.panel_deputy and panel.get("align_on") is not None:
                on = panel["align_on"]
            moving = (rng or {}).get(n, {}).get("state") in ("MOVING", "HOLD") if isinstance((rng or {}).get(n), dict) else False
            v = leds["value"] or {}
            fresh = leds["fresh"]
            lr, ud = (v.get("lr_mm"), v.get("ud_mm")) if fresh else (None, None)
            good = fresh and lr is not None and ud is not None and max(abs(lr), abs(ud)) <= self.good_mm
            herr = None
            if n in ideal and rb["heading_deg"] is not None and rb["heading_from"] in ("star", "sim", "steps"):
                herr = wrap180(rb["heading_deg"] - ideal[n]["now"]["heading_deg"])
            leds_px = None
            if v.get("a1") and v.get("a2"):      # back to camera pixels, for the marks on the large picture
                ppr = float(self.gcfg.get("pix_per_rad", 2202.898))
                cw, chh = self.gcfg.get("cm_image", [1440, 1080])
                leds_px = [[a[0] * ppr + (cw - 1) / 2.0, a[1] * ppr + (chh - 1) / 2.0] for a in (v["a1"], v["a2"])]
            align[n] = {"on": on, "process": cm_proc.get(n), "range": (rng or {}).get(n) if isinstance((rng or {}).get(n), dict) else None,
                        "leds_px": leds_px,
                        "range_moving": moving, "camera": cm_state, "fresh": fresh, "saving_one": leds["saving"],
                        "lr_mm": lr, "ud_mm": ud, "d_mm": v.get("d_mm") if fresh else None,
                        "heading_err_deg": herr, "level": "good" if good else ("warn" if on or fresh else "off"),
                        "note": "" if fresh else ("LEDs not updating" if (on or leds["saving"]) else "")}
        for n, s in self.roster:
            if s == "repair":
                base = ideal.get(n, {}).get("now")
                if base:
                    r = math.hypot(base["east_m"], base["north_m"])
                    k = (r + 0.6) / r if r > 0 else 1.0
                    e, nn, h = base["east_m"] * k, base["north_m"] * k, base["heading_deg"]
                else:
                    e, nn, h = -(self.baseline_m + 0.6), 0.0, 90.0
                robots[n] = {"name": n, "status": "repair", "color": self.rcfg[n].get("color", "#ff8a1f"), "label": "In repair",
                             "east_m": e, "north_m": nn, "heading_deg": h, "position_from": "none", "heading_from": "none",
                             "tau_deg": 0.0, "pointing": None, "pointing_from": "none", "line": None, "reply": "not asked",
                             "max_tilt_deg": float(self.rcfg[n].get("max_tilt_deg", 45.0)), "sides": self.rcfg[n].get("sides", ["+", "-"])}

        baseline = self.baseline_limits(align)
        stage, stage_text = self.stage(panel, fs_fresh, cm_proc, rng, robots)
        search = self.search_plot(now, fs_fresh, robots)
        fiber = self.fiber_plot(now, fs_fresh)
        for name in sims:
            warnings.insert(0, "SIMULATED SKY on %s" % name)
        if not panel["running"] and self.mode != "replay":       # a replay has no panel to warn about
            warnings.append("Panel not running: the emergency stop is not at hand")
        for n in self.active:
            if robots[n]["reply"] == "no reply":
                warnings.append("%s: no reply" % n)
        if tgt is not None:
            tgt["stale"] = tgt["age_s"] > float(self.lim.get("target_stale_s", 10.0))
            if tgt["stale"]:
                warnings.append("Target server not answering for %.0f s: the target shown may be old" % tgt["age_s"])
        sun_alt = self.site.sun_altaz(now)[0]
        common = g.common_min_alt([robots[n] for n in self.active], float(self.lim.get("min_target_alt_deg", 45.0)))
        frame = {
            "t": now, "frame": self.frame_no, "mode": self.mode, "stage": stage, "stage_text": stage_text,
            "made_from_logs": self.store.answer("meta", "about")[1] is not None,
            "target": tgt, "panel": panel, "warnings": warnings, "sim_sky": sims, "baseline_m": self.baseline_m,
            "robots": robots, "order": [n for n, _ in self.roster], "deputy": self.deputy, "ideal": ideal, "align": align,
            "baseline": baseline,
            "search": search, "fiber": fiber, "sun_alt_deg": sun_alt, "daylight": sun_alt > 0,
            "site": {"lat_deg": self.site.lat, "lon_deg": self.site.lon},
            "reach": {"common_min_alt_deg": common, "min_target_alt_deg": float(self.lim.get("min_target_alt_deg", 45.0)),
                      "ready_turn_deg": float(self.lim.get("ready_turn_deg", 3.0)), "leaving_minutes": float(self.lim.get("leaving_minutes", 30.0))},
            # live: only when the tracking switch is on (2026-12-21: switched in the window, as the command program
            # says); test: only when the test harness started a command program against the simulated robots
            # (view_state.py --cmd-port), and its switch is on; a replay: never
            "allow_tracking": (self.mode == "live" or (self.mode == "test" and self.test_tracking)) and self.switch_on("tracking"),
            "switches": self.switches() if self.mode != "replay" else None,
        }
        # how old the last answer of each source is (None: never answered): the checks must not take an old or
        # missing answer for 'fine' (the review of 2026-12-18)
        def age(src, cmd):
            t = self.store.answer(src, cmd)[0]
            return None if t is None else round(now - t, 1)
        frame["ages"] = {"fsm_cm": age("FSM", "fsm_status CM"), "fsm_st": age("FSM", "fsm_status ST"),
                         "range": age("FSM", "range_status"), "power": age("FSM", "power_status"),
                         "limits": age("FSM", "baseline_limits"),
                         "motor": age("FSM", "motor_status"), "search": age("FS", "FS.status"),
                         "target": age("TS", "TS.getCoordinates")}
        self.events_for(frame)
        frame["events"] = list(self.events)
        self.last = frame
        return frame

    # ------------------------------------------------------------------ baseline limits (2026-12-21)
    def baseline_limits(self, align):
        """{deputy: {"min_mm", "max_mm", "from", "d_mm", "outside", "trip"}} from the state machine's baseline_limits
        (gui/fsm.py: the distance from Navis each deputy must stay within, its board); None when it has not answered
        (a state machine from before 21 December). d_mm: the coarse metrology distance now (None: LEDs not updating);
        outside: "near", "far", or "" inside (None: not known)."""
        _, lims = self._json("FSM", "baseline_limits")
        if not isinstance(lims, dict):
            return None
        out = {}
        for n in self.deputies:
            b = lims.get(n)
            lo, hi = (_num(b.get("min_mm")), _num(b.get("max_mm"))) if isinstance(b, dict) else (None, None)
            if lo is None or hi is None:
                continue
            d = (align.get(n) or {}).get("d_mm")
            outside = None if d is None else ("near" if d < lo else "far" if d > hi else "")
            trip = b.get("trip") if isinstance(b.get("trip"), dict) else None
            out[n] = {"min_mm": lo, "max_mm": hi, "from": b.get("from"), "d_mm": d, "outside": outside,
                      "trip": None if trip is None else {k: trip.get(k) for k in ("what", "d_mm", "age_s")}}
        return out or None

    # ------------------------------------------------------------------ the two safety switches (2026-12-21)
    def take_switches(self, tracking, jog):
        """From view_state.py /api/switches: what the command program of this mode says now."""
        self.switches_said, self.switches_t = {"tracking": bool(tracking), "jog": bool(jog)}, time.monotonic()

    def switches(self):
        """{"tracking", "jog", "said"}: as the command program said within SWITCHES_STALE_S, else as they start (the
        config's, false: off; test: on, as the command program --fake starts them). said: from the command program."""
        if self.switches_said is not None and time.monotonic() - self.switches_t < SWITCHES_STALE_S:
            return dict(self.switches_said, said=True)
        test = self.mode == "test"
        return {"tracking": test or bool(self.cfg.get("allow_tracking", False)),
                "jog": test or bool(self.cfg.get("allow_jog", False)), "said": False}

    def switch_on(self, name):
        return bool(self.switches()[name])

    # ------------------------------------------------------------------ stage (plan 7.3)
    def stage(self, panel, fs, cm_proc, rng, robots):
        if panel["estop_active"]:
            return "stopped", "Emergency stop"
        if fs and ((fs.get("fine") or {}).get("on") or (fs.get("fibre") or {}).get("running")):
            return "fibre", "Light into the fibre"
        if fs and fs.get("state") in SEARCH_STATES:
            return "search", SEARCH_TEXT.get(fs["state"], fs["state"].capitalize())
        for n in self.deputies:
            r = (rng or {}).get(n)
            if cm_proc.get(n) not in (None, "STOP") or (isinstance(r, dict) and r.get("state") in ("MOVING", "HOLD")):
                return "align", "Alignment" if cm_proc.get(n) not in (None, "STOP") else "Moving %s to %s mm" % (n, r.get("target_mm", "?"))
        if any(robots[n].get("loop_status") == 4 for n in self.active):
            return "track", "Tracking"
        return "setup", "Setting up"

    # ------------------------------------------------------------------ the two small plots (plan 8)
    def search_plot(self, now, fs, robots):
        h = self.search_hist
        out = {"state": None, "deputies": {n: ("available" if n == self.deputy and n in self.active else "not available")
                                           for n, _ in self.roster if n != "Navis"}}
        if not fs:
            out["note"] = "search program not answering"
            return out
        st = fs.get("state", "IDLE")
        centre = fs.get("centre")
        key = (fs.get("file"), tuple(centre) if centre else None)
        if st in SEARCH_STATES and key != h["key"]:
            h.update(key=key, cmd=[], star=[], found=None, k=0, base=None)
        points = int(fs.get("points") or 0)
        rings = int(round((math.sqrt(points) - 1) / 2)) if points else 0
        out.update(state=st, text=SEARCH_TEXT.get(st, st.replace("_", " ").capitalize()), note=fs.get("note", ""),
                   point=fs.get("point"), points=points, rings=rings, step_arcsec=5.0 * ST_ARCSEC, seconds=fs.get("seconds"))
        if centre and st in SEARCH_STATES:
            ref = fs.get("ref_pix")
            if ref:
                p = [(ref[0] - centre[0]) * ST_ARCSEC, (ref[1] - centre[1]) * ST_ARCSEC]
                k = int(fs.get("point") or 0)
                # FS.status is read once a second; a point the search passed in less than that is filled in from
                # the spiral itself (search_core.square_spiral: point k is spiral[k-1] steps from the middle): points
                # skipped between two reads, the first points if the first read came late, and the points it went on
                # to just before it stopped searching (found the star)
                step = 5.0 * ST_ARCSEC
                if st == "SEARCHING" and points and 1 <= k <= points:
                    sp_pts = square_spiral(rings)
                    h["base"] = (p[0] - sp_pts[k - 1][0] * step, p[1] - sp_pts[k - 1][1] * step)
                    for m in range(h.get("k") or 0, k - 1):
                        h["cmd"].append([h["base"][0] + sp_pts[m][0] * step, h["base"][1] + sp_pts[m][1] * step])
                    h["k"] = k
                elif st != "SEARCHING" and h.get("base") and points and h.get("k") and h["k"] < k <= points:
                    sp_pts = square_spiral(rings)
                    for m in range(h["k"], k):
                        h["cmd"].append([h["base"][0] + sp_pts[m][0] * step, h["base"][1] + sp_pts[m][1] * step])
                    h["k"] = k
                if not h["cmd"] or h["cmd"][-1] != p:
                    h["cmd"].append(p)
            _, ps = self._json(self.deputy + ".PS", "PS.status")
            sp = fs.get("star_pixel")
            fresh = bool(sp) and ps is not None and now - _num(ps.get("star_pixel_t"), 0.0) < 5.0
            if sp and fresh:
                p = [(sp[0] - centre[0]) * ST_ARCSEC, (sp[1] - centre[1]) * ST_ARCSEC]
                if not h["star"] or h["star"][-1] != p:
                    h["star"].append(p)
            out["now"] = {"x": (h["star"] if fresh and h["star"] else h["cmd"] or [[0, 0]])[-1][0],
                          "y": (h["star"] if fresh and h["star"] else h["cmd"] or [[0, 0]])[-1][1], "measured": bool(fresh)}
            if st in ("FOUND", "CENTRING", "HOLDING", "VERIFYING") and h["found"] is None and st != "VERIFYING":
                last = (h["star"] or h["cmd"] or [[0, 0]])[-1]
                h["found"] = {"x": last[0], "y": last[1], "seconds": fs.get("seconds")}
        out["ref_pix"] = fs.get("ref_pix")            # star tracker pixels, for the marks on the large picture
        out["star_pixel"] = fs.get("star_pixel")
        out["path"] = h["cmd"][-800:]
        out["path_star"] = h["star"][-800:]
        out["found"] = h["found"]
        return out

    def fiber_plot(self, now, fs):
        _, p = self._json("FI", "FI.getparams")
        _, st = self.store.answer("FI", "FI.status")
        _, tt = self._json("FI", "FI.tiptilt_status")
        out = {"camera": as_text(st) or "no reply", "window": None, "targets": {}, "field": {"Sinistra": self.field},
               "spots": {}, "locked": {}, "fine_on": {}, "reach_px": 33.0, "arcsec_per_px": FI_ARCSEC}
        if p:
            try:
                out["window"] = [float(p["offsetX"]), float(p["offsetY"]), float(p["width"]), float(p["height"])]
            except (KeyError, TypeError, ValueError):
                pass
        for n in [m for m, _ in self.roster if m != "Navis"]:          # an absent deputy's target pixel: not drawn
            _, tp = self._json("FI", "FI.get_target_position %d" % (1 if n == "Dextra" else 2))
            if tp and _num(tp.get("x")) is not None:
                out["targets"][n] = [float(tp["x"]), float(tp["y"])]
        # Sinistra's spot: fine lock first (its own x, y), else the search's detection (x_seen, y_seen: the real place)
        spot = None
        d = (tt or {}).get(self.deputy) if tt else None
        if d and d.get("on"):
            out["fine_on"][self.deputy] = True
            out["locked"][self.deputy] = bool(d.get("locked"))
            if _num(d.get("found"), 0) > 0 and _num(d.get("x")) and _num(d.get("y")):
                spot = {"x": float(d["x"]), "y": float(d["y"]), "from": "fine lock"}
        if spot is None and fs:
            det = fs.get("detection") or {}
            tdet = det.get("t")
            if tdet != self.det_seen[0]:
                self.det_seen = (tdet, now)
            fresh = self.det_seen[1] is not None and now - self.det_seen[1] < 5.0
            if fresh and det.get("found"):
                x = _num(det.get("x_seen"), _num(det.get("x")))
                y = _num(det.get("y_seen"), _num(det.get("y")))
                if x is not None and y is not None:
                    spot = {"x": x, "y": y, "from": "search", "t": tdet}
        if spot is not None and self.deputy in out["targets"]:
            tx, ty = out["targets"][self.deputy]
            spot["off_px"] = math.hypot(spot["x"] - tx, spot["y"] - ty)
            spot["off_arcsec"] = spot["off_px"] * FI_ARCSEC
            out["spots"][self.deputy] = spot
        out["note"] = "" if out["spots"] else "no star"
        return out

    # ------------------------------------------------------------------ what happened (for the animations and the log)
    def events_for(self, frame):
        t = frame["t"]
        for n, r in frame["robots"].items():
            for k in ("line", "code", "reply", "position_from"):
                v, old = r.get(k), self.prev.get((n, k))
                if v != old and old is not None:
                    self.events.appendleft({"t": t, "robot": n, "what": k, "from": old, "to": v})
                self.prev[(n, k)] = v
        for k in ("stage",):
            v, old = frame[k], self.prev.get(k)
            if v != old and old is not None:
                self.events.appendleft({"t": t, "what": k, "from": old, "to": v})
            self.prev[k] = v
        for n, a in frame["align"].items():
            v, old = a["level"], self.prev.get((n, "align"))
            if v != old and old is not None:
                self.events.appendleft({"t": t, "robot": n, "what": "align", "from": old, "to": v})
            self.prev[(n, "align")] = v
