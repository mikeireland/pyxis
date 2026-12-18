"""
Square spiral search for the star on the fibre injection (FI) camera: the logic only. (2026-12-16)

Sinistra tracks the star with its star tracker, i.e. keeps it on a reference pixel. The search
moves that pixel outward on a square spiral around a centre, until the star shows up on the FI
camera. Then it checks that the spot really follows the robot, measures how FI pixels and star
tracker pixels are related, and puts the star on the FI target pixel. The star tracker pixel
where that happens is the new reference pixel.

All talking to servers is in the io object (fi_search.py has the real one, the tests a simulated
one), which must provide:
    now(), sleep(s)
    tracker()  -> {"ok", "why", "star": (x, y) or None, "star_t": time it was measured}
                  star = where the target star was in the last solved image, in star tracker pixels
                  from the plate solver's configured reference pixel (the same numbers as move())
    health()   -> (ok, why, fatal): may the search go on?
    move(dx, dy) -> seconds until the robot has got there: put the star (dx, dy) pixels from the
                  plate solver's configured reference pixel
    frame()    -> (t, detection of star_detect.detect) of a NEW FI image, or None
    log(text)
and may provide:
    fine_lock() -> {"on": bool, ...} or None: the tip/tilt piezos are keeping the spot on the target. frame()
                  must then give where the spot would be with the piezos in the middle of their range.
    target()   -> FI pixel of the fibre now, or None: it may change while the star is held (fibre_scan.py)
"""
import math
import numpy as np

ST_ARCSEC = 14.2          # star tracker, arcsec per pixel
FI_ARCSEC = 0.67          # FI camera, arcsec on the sky per pixel (approximate)


def square_spiral(rings):
    """[(0,0), (1,0), (1,1), (0,1), (-1,1), ...]: (2*rings+1)^2 grid points, each one step from the last."""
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


class Stopped(Exception):
    pass


class Failed(Exception):
    pass


class LostSpot(Failed):
    pass


class Search(object):
    DEFAULTS = {
        "step_px": 5.0,        # star tracker pixels between points (71")
        "rings": 4,
        "max_rings": 13,
        # aggressive-optimisation branch 2026-12-18: settle 0.8 -> 0.5 s and dwell 0.6 s / 5 images -> 0.4 s / 4 images
        # (the images are watched all the time while the robot moves and settles, and the field of the FI camera is
        # about 2.5 steps wide, so a point seen too briefly is seen again from the next one); the waits for the star
        # tracker's next measurement end as soon as it is there (_await_solve); spots far from where the star should
        # be are not used while centring (_near_model). test_search_core.py, 400 searches in virtual time each:
        # found within 60" 394 -> 394, wrong place 5 -> 3, median time 89/91/111/106 s -> 78/85/98/89 s.
        # Shorter looks while verifying and centring were faster still but went wrong more often with 45-67" of jitter.
        "settle_s": 0.5,       # after the robot has got there
        "dwell_s": 0.4,        # look for at least this long at each point ...
        "dwell_frames": 4,     # ... and at least this many new FI images (give up waiting after dwell_max_s)
        "dwell_max_s": 4.0,
        "confirm_n": 3,        # of confirm_of images must show the star within confirm_px of each other
        "confirm_of": 8,
        "confirm_px": 45.0,    # the tracking jitter moves it (17" typical = 25 px)
        "dither_px": 2.0,      # star tracker pixels, to see whether the spot follows the robot
        "verify_look_s": 1.2,  # at each of the 10 places of the dither
        "verify_frames": 6,
        "centre_look_s": 3.0,  # after each step towards the target
        "centre_frames": 20,
        "centre_gate_px": 90.0,  # FI pixels: farther from where the relation puts the star, a spot is not the star
        "solve_wait_s": 1.5,   # longest wait for the star tracker's measurement after the last image (was always 1.2 s)
        "target": [633.0, 632.0],
        "target_tol_px": 10.0,
        "centre_tries": 14,
        "centre_step_px": 4.0,   # longest step towards the target (about 85 FI pixels)
        "max_offset_px": 120.0,  # from the configured reference pixel (the plate solver's own limit too)
        "max_hop_px": 16.0,    # longest single move
        "pause_max_s": 300.0,
        "hold": True,          # after finding the star, keep it on the target pixel until Stop
        "hold_look_s": 2.0,    # watch the spot for this long, then correct
        "hold_keep_s": 8.0,    # use what was seen in the last so many seconds
        "hold_min_px": 3.0,    # FI pixels: leave smaller errors alone
        "hold_min_fine_px": 8.0,  # the same while the fine lock is on: the piezos reach about 33 px
        "hold_gain": 0.7,
        "hold_lost_s": 20.0,   # spot gone for this long (while everything is healthy): look for it again ...
        "hold_rings": 2,       # ... on a small spiral around the last place
        "hold_searches": 3,    # ... at most so many times in a row without success
        "star_gap_s": 3.5,     # longest time between two star tracker measurements to interpolate over
    }

    def __init__(self, io, cfg=None):
        self.io = io
        self.c = dict(self.DEFAULTS)
        self.c.update(cfg or {})
        self.pos = (0.0, 0.0)
        self.stop = False
        self.pause = False
        self.state = "IDLE"
        self.note = ""
        self.point = 0
        self.points = 0
        self.history = []      # star tracker measurements: time, measured minus asked-for pixel (x, y)
        self.moves = []        # (time, offset) of the moves
        self.rejected = []     # spots that do not follow the robot
        self.result = None
        self.hold_error = None # FI pixels from the target (x, y), smoothed, while holding
        self.hold_since = None
        self.corrections = 0
        self.t_spot = -1e9     # when the spot was last seen

    # ---------------------------------------------------------------- small steps
    def _set(self, state, note=""):
        if (state, note) != (self.state, self.note):
            self.state, self.note = state, note
            self.io.log("%s %s" % (state, note))

    def _poll(self):
        """Take in one FI image and the star tracker's news. Returns (t, detection) or None."""
        if self.stop:
            raise Stopped()
        tr = self.io.tracker()
        if tr["star"] is not None and (not self.history or tr["star_t"] > self.history[-1][0] + 0.05):
            c = self._cmd_at(tr["star_t"])
            self.history.append((tr["star_t"], tr["star"][0] - c[0], tr["star"][1] - c[1]))
            del self.history[:-400]
        got = self.io.frame()
        if got is None:
            self.io.sleep(0.02)
            return None
        t, d = got
        if d["found"]:
            for (rx, ry) in self.rejected:
                if math.hypot(d["x"] - rx, d["y"] - ry) < 12:
                    d = dict(d, found=False, why="known ghost")
                    break
        if d["found"]:
            self.t_spot = t
        return t, d

    def _wait_healthy(self):
        """Hold while something is wrong (or Pause was pressed); Failed if it cannot recover."""
        state, note = self.state, self.note
        t0, good_since = self.io.now(), None
        while True:
            if self.stop:
                raise Stopped()
            ok, why, fatal = self.io.health()
            if fatal:
                raise Failed(why)
            if ok and not self.pause:
                if self.state != "PAUSED":
                    return
                if good_since is None:
                    good_since = self.io.now()
                if self.io.now() - good_since >= 2.0:
                    self._set(state, note)
                    return
            else:
                good_since = None
                self._set("PAUSED", "paused by the operator" if self.pause else why)
                if not self.pause and self.io.now() - t0 > self.c["pause_max_s"]:
                    raise Failed("waited %.0f s: %s" % (self.c["pause_max_s"], why))
            self.io.sleep(0.25)

    def _goto(self, x, y, watch=False):
        """Move to offset (x, y) in hops. With watch, return the first detection on the way (and stop there)."""
        if max(abs(x), abs(y)) > self.c["max_offset_px"]:
            raise Failed("offset (%.1f, %.1f) is beyond the limit of %.0f pixels" % (x, y, self.c["max_offset_px"]))
        while True:
            dx, dy = x - self.pos[0], y - self.pos[1]
            dist = math.hypot(dx, dy)
            if dist < 0.02:
                return None
            f = min(1.0, self.c["max_hop_px"] / dist)
            new = (self.pos[0] + dx * f, self.pos[1] + dy * f)
            self._wait_healthy()
            if not self.moves:
                self.moves.append((self.io.now(), self.pos))
            wait = self.io.move(new[0], new[1])
            self.pos = new
            self.moves.append((self.io.now(), new))
            del self.moves[1:-100]
            end = self.io.now() + wait + self.c["settle_s"]
            hit = None
            while self.io.now() < end:
                got = self._poll()
                if got and got[1]["found"] and watch and hit is None:
                    hit = got
            if hit:
                return hit

    def _look(self, seconds, frames, stop_at_hit=False):
        """Detections (t, d) of the next images. At least `frames` images and `seconds`."""
        t0, out = self.io.now(), []
        while True:
            got = self._poll()
            if got:
                out.append(got)
                if stop_at_hit and got[1]["found"]:
                    return out
            el = self.io.now() - t0
            if (el >= seconds and len(out) >= frames) or el > max(self.c["dwell_max_s"], 2 * seconds):
                if not out:
                    raise Failed("no new images from the FI camera")
                return out

    def _await_solve(self, t):
        """Take in images until the star tracker has a measurement from time t or later, so that _star_at can place the
        spots seen until t; at most solve_wait_s (aggressive-optimisation branch: this was a fixed look of 1.2 s)."""
        end = self.io.now() + self.c["solve_wait_s"]
        while self.io.now() < end and not (self.history and self.history[-1][0] >= t):
            self._poll()

    def _confirm(self):
        """Several images in a short time show a spot in about the same place?"""
        seen = [d for _, d in self._look(0.5, self.c["confirm_of"]) if d["found"]]
        if len(seen) < self.c["confirm_n"]:
            return None
        x, y = np.median([d["x"] for d in seen]), np.median([d["y"] for d in seen])
        near = [d for d in seen if math.hypot(d["x"] - x, d["y"] - y) < self.c["confirm_px"]]
        return (float(x), float(y)) if len(near) >= self.c["confirm_n"] else None

    # ---------------------------------------------------------------- relation FI pixel <-> star tracker pixel
    def _cmd_at(self, t):
        """Offset the star was asked to be at, at time t."""
        for t_move, pos in reversed(self.moves):
            if t >= t_move:
                return pos
        return self.moves[0][1] if self.moves else self.pos

    def _star_at(self, t):
        """
        Star tracker pixel of the star at time t = where it was asked to be + the tracking error, which is
        interpolated between the measurements before and after t (it changes over seconds, not at the moves).
        None without a measurement close enough.
        """
        h = self.history
        for a, b in zip(h[-2::-1], h[::-1]):
            if a[0] <= t <= b[0]:
                if b[0] - a[0] > self.c["star_gap_s"]:
                    return None
                f = (t - a[0]) / max(b[0] - a[0], 1e-6)
                c = self._cmd_at(t)
                return c[0] + a[1] + f * (b[1] - a[1]), c[1] + a[2] + f * (b[2] - a[2])
        return None

    def _fit(self, spots):
        """
        FI = A * ST + b from spots [(t, x, y)], robustly. Uses where the star tracker says the star
        really was, so the tracking jitter helps instead of hurting. Returns (A, b, scatter_px, n) or None.
        """
        rows = [(self._star_at(t), (x, y)) for t, x, y in spots]
        rows = [(s, f) for s, f in rows if s is not None]
        if len(rows) < 12:
            return None
        S = np.array([s for s, _ in rows])
        F = np.array([f for _, f in rows])
        keep = np.ones(len(rows), bool)
        for _ in range(6):
            if keep.sum() < 10:
                return None
            mid = S[keep].mean(0)
            X = np.column_stack([S - mid, np.ones(len(S))])
            P, _, rank, _ = np.linalg.lstsq(X[keep], F[keep], rcond=None)
            r = np.hypot(*(F - X @ P).T)
            new = r < max(3.6 * np.median(r[keep]), 6.0)
            if (new == keep).all():
                break
            keep = new
        if rank < 3:
            return None
        A = P[:2].T
        b = P[2] - A @ mid
        return A, b, float(np.median(r[keep])), int(keep.sum())

    def _measure(self):
        """Small square around the present point while watching the spot. Returns the fit or None."""
        x0, y0 = self.pos
        d = self.c["dither_px"]
        spots, t_last = [], self.io.now()
        for k, (u, v) in enumerate([(0, 0), (d, 0), (d, d), (0, d), (-d, d), (-d, 0), (-d, -d), (0, -d), (d, -d), (0, 0)]):
            self._set("VERIFYING", "does the spot follow the robot? step %d of 10" % (k + 1))
            self._goto(x0 + u, y0 + v)
            looks = self._look(self.c["verify_look_s"], self.c["verify_frames"])
            t_last = looks[-1][0]
            spots += [(t, q["x"], q["y"]) for t, q in looks if q["found"]]
        self._await_solve(t_last)  # the star tracker measurement after the last image
        spots = self._drop_still_spot(spots)
        fit = self._fit(spots)
        self.io.log("measured with %d spots: %s" % (len(spots), "no fit" if fit is None else
                    "A = %s FI px per star tracker px, scatter %.1f px, %d used" % (np.round(fit[0], 1).tolist(), fit[2], fit[3])))
        return fit, spots

    def _drop_still_spot(self, spots):
        """
        The robot has just moved the star over a square of about 80 FI pixels. A spot that was seen on the same
        3 pixels nearly all that time is a ghost, also if the star was seen as well: ignore it from now on.
        """
        if len(spots) < 12:
            return spots
        P = np.array(spots)
        near = np.hypot(P[:, None, 1] - P[None, :, 1], P[:, None, 2] - P[None, :, 2]) < 3.0
        k = int(near.sum(1).argmax())
        T = P[near[k], 0]
        if len(T) < 0.2 * len(P) or len(T) < 8 or T.max() - T.min() < 8.0:
            return spots
        g = (float(np.median(P[near[k], 1])), float(np.median(P[near[k], 2])))
        self.rejected.append(g)
        self.io.log("the spot at FI (%.0f, %.0f) does not follow the robot: ignored from now on" % g)
        return [s for s in spots if math.hypot(s[1] - g[0], s[2] - g[1]) >= 12]

    def _near_model(self, spots, A, b):
        """
        aggressive-optimisation branch 2026-12-18: only the spots within centre_gate_px of where the relation so far
        puts the star (from the star tracker's measurement at the time of the image). A ghost or a hot pixel that
        shows up while the star is out of the field stays where it is while the robot moves the star, and used to be
        taken for the star: the search then said "centred" on it.
        """
        out = []
        for t, x, y in spots:
            st = self._star_at(t)
            if st is None:
                out.append((t, x, y))   # cannot tell: as before
                continue
            p = A @ np.array(st) + b
            if math.hypot(x - p[0], y - p[1]) <= self.c["centre_gate_px"]:
                out.append((t, x, y))
        if len(out) < len(spots):
            self.io.log("%d of %d spots are more than %.0f px from where the star should be: not used" % (
                len(spots) - len(out), len(spots), self.c["centre_gate_px"]))
        return out

    @staticmethod
    def _plausible(fit):
        """The FI spot of the star moves 14.2/0.67 = 21 px per star tracker pixel, 0.7 to 1.5 times that in
        theory, depending on direction and altitude. A ghost or a hot pixel does not move at all."""
        if fit is None or fit[2] > 30.0:   # px of scatter: not one spot that follows the robot
            return False
        s = np.linalg.svd(fit[0])[1] * FI_ARCSEC / ST_ARCSEC
        return 0.35 < s[1] and s[0] < 2.5

    # ---------------------------------------------------------------- the search
    def run(self, centre, rings=None, ref=(0.0, 0.0)):
        """
        centre: star tracker pixel to start from; ref: the plate solver's configured reference pixel.
        Returns the result dict (also in self.result). Leaves the robot tracking where it is.
        """
        self.stop = False
        self.result = None
        rings = int(self.c["rings"] if rings is None else rings)
        rings = max(0, min(rings, int(self.c["max_rings"])))
        cx, cy = centre[0] - ref[0], centre[1] - ref[1]
        t0 = self.io.now()
        try:
            hit = self._spiral(cx, cy, rings)
            if not hit:
                self.result = {"found": False, "points": self.points, "seconds": round(self.io.now() - t0, 1),
                               "rejected": [list(map(float, r)) for r in self.rejected]}
                self._set("NOT_FOUND", "%d points, no star. Make the search larger, or check that the light of the "
                          "deputy reaches the collecting lens." % self.points)
                return self.result
            self.result = self._centre(hit, ref)
            self.result["seconds"] = round(self.io.now() - t0, 1)
            self.result["points"] = self.point
            self._set("FOUND", "star at FI (%.0f, %.0f); new star tracker reference pixel (%.1f, %.1f)%s" % (
                self.result["fi"][0], self.result["fi"][1], self.result["ref_pix"][0], self.result["ref_pix"][1],
                "" if self.result["centred"] else " - NOT on the target yet"))
            if self.c["hold"]:
                self._hold(ref)
            return self.result
        except Stopped:
            self._set("STOPPED", "stopped by the operator; the robot keeps tracking where it is")
        except Failed as e:
            self._set("FAILED", str(e))
        return self.result

    def _spiral(self, cx, cy, rings):
        """Search around offset (cx, cy). Returns (fit, spots) of a verified star, or None."""
        path = square_spiral(rings)
        self.points = len(path)
        step = self.c["step_px"]
        for k, (i, j) in enumerate(path):
            self.point = k + 1
            ring = max(abs(i), abs(j))
            self._set("SEARCHING", "ring %d of %d, point %d of %d" % (ring, rings, k + 1, len(path)))
            before, here = self.pos, (cx + i * step, cy + j * step)
            seen = self._goto(here[0], here[1], watch=True) is not None  # also on the way there
            self._wait_healthy()
            if not seen:
                looks = self._look(self.c["dwell_s"], self.c["dwell_frames"], stop_at_hit=True)
                seen = looks[-1][1]["found"]
            if seen:
                hit = self._acquire(here, self.pos, before)
                if hit:
                    return hit
        return None

    def _hold(self, ref):
        """
        Keep the star on the target pixel until Stop. The star tracker loop already takes out what it can see
        (the star's distance from the reference pixel). What it cannot see is the relation between the two
        cameras changing: Navis turning, bending, the pupil alignment moving the deputy. That is b in
        FI = A * ST + b, so only b is followed here and the two loops do not work against each other.
        """
        target = np.array(self.c["target"], float)
        A = np.array(self.result["matrix"])
        seen, t_seen, failed = [], self.io.now(), 0
        self.hold_since = self.io.now()
        while True:
            self._set("HOLDING", "keeping the star on the target pixel")
            new = getattr(self.io, "target", lambda: None)()
            if new is not None and math.hypot(new[0] - target[0], new[1] - target[1]) > 0.05:
                self.io.log("the target pixel is now (%.1f, %.1f), it was (%.1f, %.1f)" % (tuple(new) + tuple(target)))
                target = np.array(new, float)
                self.c["target"] = [float(v) for v in new]
            t_before = self.io.now()
            self._wait_healthy()
            t_seen += self.io.now() - t_before          # time spent waiting does not count as lost
            seen += [(t, d["x"], d["y"]) for t, d in self._look(self.c["hold_look_s"], 5) if d["found"]]
            now = self.io.now()
            seen = [s for s in seen if now - s[0] < self.c["hold_keep_s"]]
            if seen:
                t_seen = max(t_seen, seen[-1][0])
            res = [np.array([x, y]) - A @ np.array(s) for s, x, y in ((self._star_at(t), x, y) for t, x, y in seen)
                   if s is not None]
            if len(res) >= 5:
                failed = 0
                b = np.median(res, axis=0)
                error = A @ np.array(self.pos) + b - target   # of a star exactly on the reference pixel
                self.hold_error = [round(float(v), 1) for v in error]
                fine = (getattr(self.io, "fine_lock", dict)() or {}).get("on")
                if math.hypot(*error) > self.c["hold_min_fine_px" if fine else "hold_min_px"]:
                    go = -self.c["hold_gain"] * np.linalg.solve(A, error)
                    n = math.hypot(*go)
                    if n > self.c["centre_step_px"]:
                        go = go * self.c["centre_step_px"] / n
                    self._goto(self.pos[0] + go[0], self.pos[1] + go[1])
                    self.corrections += 1
                self.result.update(offset=[float(v) for v in self.pos], error_px=float(math.hypot(*error)),
                                   ref_pix=[float(self.pos[k] + ref[k]) for k in (0, 1)],
                                   fi=[float(v) for v in target + error], centred=bool(math.hypot(*error) < self.c["target_tol_px"]))
            elif now - t_seen > self.c["hold_lost_s"]:
                failed += 1
                self.hold_error = None
                self.io.log("the spot has been gone for %.0f s: looking for it again (%d of %d)" % (
                    now - t_seen, failed, self.c["hold_searches"]))
                if failed > self.c["hold_searches"]:
                    raise Failed("lost the star and did not find it again")
                last = tuple(self.result["offset"])
                try:
                    hit = self._spiral(last[0], last[1], int(self.c["hold_rings"]))
                    if hit:
                        self.result.update(self._centre(hit, ref))
                        A = np.array(self.result["matrix"])
                except LostSpot as e:
                    self.io.log(str(e))
                    hit = None
                if not hit:
                    self._goto(*last)
                seen, t_seen = [], self.io.now()

    def go_only(self, x, y):
        """Just move to offset (x, y)."""
        self.point = self.points = 0
        try:
            self._set("MOVING", "to offset (%.1f, %.1f)" % (x, y))
            self._goto(x, y)
            self._set("IDLE", "at offset (%.1f, %.1f)" % (x, y))
        except Stopped:
            self._set("STOPPED", "stopped by the operator; the robot keeps tracking where it is")
        except Failed as e:
            self._set("FAILED", str(e))

    def _acquire(self, here, now_at, before):
        """Something was seen at or on the way to the point `here`: find a place to see it well, verify it."""
        places = [now_at, here, before, ((here[0] + before[0]) / 2, (here[1] + before[1]) / 2)]
        for p in places:
            self._goto(*p)
            spot = self._confirm()
            if spot is None:
                continue
            self._set("VERIFYING", "spot at FI (%.0f, %.0f)" % spot)
            fit, spots = self._measure()
            if self._plausible(fit):
                return fit, spots
        self._goto(*here)
        return None

    def _centre(self, hit, ref):
        """
        Step towards the target pixel. The first relation may be poor (measured at the edge of the field,
        where half of the spots are cut off), so it is fitted again after every step with all spots so far,
        the steps are short until it has been confirmed, and a lost star means going back.
        """
        (A, b, _, _), spots = hit
        spots = list(spots)
        target = np.array(self.c["target"], float)
        best, seen_at, longest, recent = None, self.pos, self.c["centre_step_px"], []
        for k in range(int(self.c["centre_tries"])):
            # star tracker pixel where the star has to be, from the fitted relation
            go = np.linalg.solve(A, target - b) - self.pos
            n = math.hypot(*go)
            if n > longest:
                go = go * longest / n
            self._set("CENTRING", "try %d" % (k + 1))
            self._goto(self.pos[0] + go[0], self.pos[1] + go[1])
            looks = self._look(self.c["centre_look_s"], self.c["centre_frames"])
            new = [(t, d["x"], d["y"]) for t, d in looks if d["found"]]
            self._await_solve(looks[-1][0])
            new = self._near_model(new, A, b)
            if len(new) < 5:
                self._goto(*seen_at)
                longest = max(longest / 2, 1.0)
                continue
            seen_at = self.pos
            spots += new
            fit = self._fit(spots)
            if self._plausible(fit):
                A = fit[0]
            # the zero point from the last three tries: one alone is as uncertain as the tracking is unsteady
            recent.append([(s, (x, y)) for s, x, y in ((self._star_at(t), x, y) for t, x, y in new) if s is not None])
            del recent[:-3]
            res = [np.array(f) - A @ np.array(s) for pairs in recent for s, f in pairs]
            fi = np.median([(x, y) for _, x, y in new], axis=0)
            if len(res) >= 3:
                b = np.median(res, axis=0)
                at = A @ np.array(self.pos) + b   # FI pixel for a star exactly on the reference pixel
            else:
                at = fi
                b = fi - A @ np.array(self.pos)
            err = math.hypot(*(at - target))
            if best is None or err < best["error_px"]:
                best = {"found": True, "centred": bool(err < self.c["target_tol_px"]),
                        "fi": [float(at[0]), float(at[1])], "matrix": A.tolist(), "error_px": float(err),
                        "ref_pix": [float(self.pos[0] + ref[0]), float(self.pos[1] + ref[1])],
                        "offset": [float(self.pos[0]), float(self.pos[1])]}
            if best["centred"]:
                return best
        if best is None:
            raise LostSpot("found the star but lost it while moving it to the target")
        if self.pos != tuple(best["offset"]):
            self._goto(*best["offset"])
        return best
