"""
Find the exact pixel of the fibre on the fibre injection (FI) camera, with the star itself (2026-12-17).

The fine lock keeps the star on a target pixel of the FI camera. That pixel was measured in the lab with light
sent backwards through the fibre. The fibre accepts only about 2 FI pixels (1.5" on the sky), so a target a few
pixels off gives no light at all, and nothing on the FI camera would show it. Only the science camera, behind the
fibres and the beam combiner, can tell.

This moves the target over a small grid while the fine lock follows, takes a picture with the science camera at
each place, and looks for light that comes and goes with the target. Where on the science camera it appears need
not be known. Then it puts the target on the best place and compares it a few times with a place next to it
("on" and "off"): only if the light follows does it say that the star is in the fibre.

The logic only; fi_search.py has the io object for the real servers, the test a simulated one:
    now(), sleep(s), log(text)
    target() -> (x, y), set_target(x, y)
    lock() -> {"found": part of the images with the star, "rms_px": ..., ...} or None
    picture() -> 2-D array, the mean of some images that were all taken after the call
    begin(), end()   science camera to the settings for this, and back
"""
import math

import cv2
import numpy as np

from search_core import Failed, Stopped

# The six spectra on the science camera (science_camera/src/setup.cpp, setPixelPositions): rows from the first
# one, two rows each, ten wavelength channels wide.
SPECTRUM_ROWS = (0, 8, 14, 22, 28, 36)
SPECTRUM_WIDTH = 10


def disc(radius, step):
    """Grid points inside a circle, from the middle outwards."""
    n = int(math.floor(radius / step + 1e-9))
    pts = [(i * step, j * step) for i in range(-n, n + 1) for j in range(-n, n + 1) if math.hypot(i, j) * step <= radius + 1e-9]
    return sorted(pts, key=lambda p: (round(math.hypot(*p), 6), math.atan2(p[1], p[0])))


def _flat(img):
    """Without smooth light wider than a spectrum."""
    img = np.asarray(img, np.float32)
    return img - cv2.GaussianBlur(img, (0, 0), 12)


def find_light(images):
    """
    Light that is in some of the images and not in most of them, anywhere, in patches like a piece of a spectrum.
    Returns {"snr", "flux" (one number per image, in units of its noise), "weights" (image), "sigma" (image)}.
    """
    I = np.stack([_flat(i) for i in images])
    D = I - np.median(I, axis=0)
    s = 1.4826 * np.median(np.abs(D), axis=0)
    s = np.maximum(s, max(0.7 * float(np.median(s)), 1e-6))
    # clipped, so that one flickering pixel cannot look like a patch of 20
    z = np.clip(D / s, -6, 6).astype(np.float32)

    def patches(a):
        return cv2.boxFilter(a, -1, (SPECTRUM_WIDTH, 2)) * math.sqrt(2 * SPECTRUM_WIDTH)
    f = np.stack([patches(a) for a in z])
    f /= max(1.4826 * float(np.median(np.abs(f - np.median(f)))), 1e-6)
    k, y, x = np.unravel_index(int(np.argmax(f)), f.shape)
    snr = float(f[k, y, x])
    flux = f[:, y, x]
    for _ in range(3):
        # what the images with light have in common; then how much of it each image has
        u = np.clip(flux, 0, None)
        T = np.tensordot(u, z, 1) / max(math.sqrt(float((u * u).sum())), 1e-6)
        w = np.where(patches(T) > 5.0, np.clip(T, 0, None), 0.0)
        if not w.any():
            w[max(0, y - 1):y + 1, max(0, x - SPECTRUM_WIDTH // 2):x + SPECTRUM_WIDTH // 2] = 1.0
        flux = np.tensordot(D / s, w, 2) / math.sqrt(float((w * w).sum()))
        flux = flux - np.median(flux)
    return {"snr": snr, "flux": flux, "weights": w, "sigma": s}


def fit_peak(points, flux):
    """Round Gaussian + constant. Returns {"x", "y", "fwhm", "height", "base", "scatter"}."""
    P, F = np.asarray(points, float), np.asarray(flux, float)
    lo, hi = P.min(0), P.max(0)
    best = None

    def tries(xs, ys, widths):
        nonlocal best
        for s in widths:
            for x in xs:
                g = np.exp(-((P[:, 0] - x) ** 2 + (P[:, 1, None] - np.asarray(ys)[None, :]).T ** 2) / (2 * s * s))  # one row per y
                gm, fm = g.mean(1, keepdims=True), F.mean()
                gg = ((g - gm) ** 2).sum(1)
                h = ((g - gm) * (F - fm)).sum(1) / np.maximum(gg, 1e-9)
                c = fm - h * gm[:, 0]
                r = ((F - (h[:, None] * g + c[:, None])) ** 2).sum(1)
                r = np.where(h > 0, r, np.inf)
                j = int(np.argmin(r))
                if np.isfinite(r[j]) and (best is None or r[j] < best[0]):
                    best = (float(r[j]), float(x), float(ys[j]), float(s), float(h[j]), float(c[j]))
    widths = (0.6, 0.8, 1.0, 1.3, 1.7, 2.2, 2.8)
    tries(np.arange(lo[0] - 1, hi[0] + 1.01, 0.5), np.arange(lo[1] - 1, hi[1] + 1.01, 0.5), widths)
    if best is None:
        return None
    for d in (0.2, 0.05):
        _, x, y, s, _, _ = best
        tries(x + d * np.arange(-3, 4), y + d * np.arange(-3, 4), [s * v for v in (0.85, 0.92, 1.0, 1.08, 1.17)])
    r, x, y, s, h, c = best
    return {"x": x, "y": y, "fwhm": 2.355 * s, "height": h, "base": c, "scatter": math.sqrt(r / max(len(F) - 5, 1))}


def spectrum_place(weights):
    """(x, y, contrast) of the first pixel of the first spectrum, if all six are where they should be."""
    w = np.asarray(weights, np.float32)
    h, wd = w.shape
    need = SPECTRUM_ROWS[-1] + 2
    if h < need or wd < SPECTRUM_WIDTH or not w.any():
        return None
    c = np.cumsum(np.cumsum(np.pad(w, ((1, 0), (1, 0))), 0), 1)
    box = c[2:, SPECTRUM_WIDTH:] - c[:-2, SPECTRUM_WIDTH:] - c[2:, :-SPECTRUM_WIDTH] + c[:-2, :-SPECTRUM_WIDTH]
    n = h - need + 1
    each = np.stack([box[r:r + n] for r in SPECTRUM_ROWS])
    total = each.sum(0)
    y, x = np.unravel_index(int(np.argmax(total)), total.shape)
    inside = float(total[y, x]) / float(w.sum())
    lit = int((each[:, y, x] > 0.2 * each[:, y, x].max()).sum())
    return {"x": int(x), "y": int(y), "inside": inside, "lines": lit}


class FibreScan(object):
    DEFAULTS = {
        "radius_px": 6.0,        # FI pixels around the present target
        "step_px": 1.5,
        "max_passes": 3,         # light at the edge of the grid: again around that place
        "max_from_start_px": 18.0,
        "first_radius_px": 3.0,  # from this radius on, look for the light after every ring (aggressive-optimisation branch)
        # 0.4 s before the aggressive-optimisation branch; the picture is from the file after next anyway, which began
        # after the call, so the lock has had at least this long, usually a few tenths of a second more
        "settle_s": 0.15,        # the fine lock needs about 0.1 s for a step of a few pixels
        "lock_found_min": 0.8,   # part of the images with the star ...
        "lock_rms_px": 4.0,      # ... and their distance from the target, otherwise the place is done again
        "lock_wait_s": 60.0,
        "tries": 3,
        # 2026-12-18: a place next to the light measured while the lock was much worse than usual is taken again
        # before the fit (more than this and more than twice the median of the scan)
        "redo_rms_px": 1.5,
        "snr_min": 7.0,
        "onoff": 4,              # comparisons at the end
        "onoff_away_px": 10.0,
        "onoff_snr": 6.0,
    }

    def __init__(self, io, cfg=None):
        self.io = io
        self.c = dict(self.DEFAULTS)
        self.c.update(cfg or {})
        self.stop = False
        self.state, self.note = "IDLE", ""
        self.point = self.points = 0
        self.result = None
        self.table = []          # (pass, x, y, rms_px of the lock, flux)

    def _set(self, state, note=""):
        if (state, note) != (self.state, self.note):
            self.state, self.note = state, note
            self.io.log("fibre: %s %s" % (state, note))

    def _locked(self):
        l = self.io.lock()
        return l is not None and l.get("found", 0) >= self.c["lock_found_min"] and l.get("rms_px", 99) <= self.c["lock_rms_px"], l

    def _wait_locked(self):
        t0, state, note = self.io.now(), self.state, self.note
        while True:
            if self.stop:
                raise Stopped()
            ok, l = self._locked()
            if ok:
                self._set(state, note)
                return l
            waited = self.io.now() - t0
            if waited > 3.0:
                self._set("WAITING", "the fine lock does not have the star")
            if waited > self.c["lock_wait_s"]:
                raise Failed("the fine lock has not had the star for %.0f s" % waited)
            self.io.sleep(0.3)

    def _picture_at(self, x, y):
        """The science camera's picture with the star on FI pixel (x, y), and the lock's rms during it."""
        for k in range(int(self.c["tries"])):
            if self.stop:
                raise Stopped()
            self.io.set_target(x, y)
            self.io.sleep(self.c["settle_s"])
            self._wait_locked()
            img = self.io.picture()
            ok, l = self._locked()      # over the last second
            if ok:
                break
            self.io.log("fibre: the lock was bad at (%.1f, %.1f), again" % (x, y))
        return img, float(l.get("rms_px", 0.0)) if l else 0.0

    def run(self):
        c, t0 = self.c, self.io.now()
        start = None
        try:
            start = tuple(float(v) for v in self.io.target())
            self._set("SCANNING", "setting up the science camera")
            self.io.begin()
            try:
                self._scan(start)
            finally:
                # the target first: if the rest fails it must not stay on a place next to the fibre
                good = self.result is not None and self.result.get("found")
                self.io.set_target(*(self.result["target"] if good else start))
                self.io.end()
            self.result["seconds"] = round(self.io.now() - t0, 1)
            r = self.result
            if r["found"]:
                self._set("IN_FIBRE", "the star is in the fibre: best FI pixel (%.1f, %.1f), it was (%.1f, %.1f)" % (tuple(r["target"]) + start))
            else:
                self._set("NO_LIGHT", r["why"])
        except Stopped:
            self._set("STOPPED", "stopped by the operator; target back at (%.1f, %.1f)" % start if start else "stopped by the operator")
        except Failed as e:
            self._set("FAILED", str(e))
        except Exception as e:
            self._set("FAILED", "error: %r" % (e,))
        return self.result

    def _scan(self, start):
        """
        aggressive-optimisation branch 2026-12-18: the places are taken ring by ring from the middle outwards, and from
        first_radius_px on the light is looked for after every ring; the scan ends as soon as the brightest place has
        been measured all around (places at least one step beyond it in every direction) and the light follows the
        target (_verify). Light that does not follow does not end the scan: it goes on with the next rings. A pass
        around a new centre measures only the places not measured yet. Before, all 49 places were always taken, and
        a pass around a new centre took 49 more.
        """
        c = self.c
        grid = disc(c["radius_px"], c["step_px"])
        if len(grid) < 13:
            raise Failed("the grid has only %d places: make the radius larger or the step smaller" % len(grid))
        centre, places, images, rms = start, [], [], []
        light, peak, refused = None, None, []
        for n in range(int(c["max_passes"])):
            todo = [(centre[0] + dx, centre[1] + dy, math.hypot(dx, dy)) for dx, dy in grid]
            todo = [p for p in todo if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 0.3 * c["step_px"] for q in places)]
            self.points, peak, k = len(todo), None, 0
            while k < len(todo):
                ring = todo[k][2]
                while k < len(todo) and abs(todo[k][2] - ring) < 1e-6:
                    x, y = todo[k][0], todo[k][1]
                    self.point = k + 1
                    self._set("SCANNING", "pass %d, place %d of %d" % (n + 1, k + 1, len(todo)))
                    img, r = self._picture_at(x, y)
                    places.append((x, y)); images.append(img); rms.append(r)
                    k += 1
                if ring + 1e-6 < c["first_radius_px"] and k < len(todo):
                    continue
                light = find_light(images)
                peak = fit_peak(places, light["flux"]) if light["snr"] >= c["snr_min"] else None
                if peak is None or any(math.hypot(peak["x"] - a, peak["y"] - b) < c["step_px"] for a, b in refused):
                    continue
                if math.hypot(peak["x"] - centre[0], peak["y"] - centre[1]) > ring - c["step_px"] + 1e-6 and k < len(todo):
                    continue        # not measured all around yet: the next ring
                break
            if peak is not None and self._redo_doubtful(places, images, rms, peak):
                light = find_light(images)
                peak = fit_peak(places, light["flux"]) if light["snr"] >= c["snr_min"] else None
            self.table = [(n + 1, round(p[0], 2), round(p[1], 2), round(q, 2), round(float(f), 2)) for p, q, f in zip(places, rms, light["flux"])]
            self.io.log("fibre: pass %d, %d places: strongest patch of light %.1f times the noise%s" % (n + 1, len(places), light["snr"],
                        "" if peak is None else ", best place (%.1f, %.1f), width %.1f px" % (peak["x"], peak["y"], peak["fwhm"])))
            if peak is None:
                self.result = {"found": False, "target": list(start), "snr": light["snr"], "places": len(places),
                               "why": "no light on the science camera with the target within %.1f px of (%.1f, %.1f)" % (c["radius_px"], centre[0], centre[1])}
                return
            if math.hypot(peak["x"] - start[0], peak["y"] - start[1]) > c["max_from_start_px"]:
                self.result = {"found": False, "target": list(start), "snr": light["snr"], "places": len(places),
                               "why": "the light gets stronger more than %.0f px from the target: move the target there (FI.set_target) and check what that is" % c["max_from_start_px"]}
                return
            off = math.hypot(peak["x"] - centre[0], peak["y"] - centre[1])
            if off <= c["radius_px"] - c["step_px"] or k < len(todo):
                self._verify(start, peak, light, len(places))
                if self.result["found"] or k >= len(todo):
                    return
                refused.append((peak["x"], peak["y"]))   # light that does not follow: look further
                continue
            centre = (peak["x"], peak["y"])     # it is at the edge: look around there too
        self._verify(start, peak, light, len(places))

    def _redo_doubtful(self, places, images, rms, peak):
        """
        A place next to the light whose picture was taken while the lock was much worse than usual (the star moving
        about, so most of its light missed the fibre) gives too little light and pulls the fit off the fibre: in the
        simulation two such places put the target 1.2 px off, with 43 % of the light. They are taken again once, and
        the better of the two pictures is kept. 2026-12-18.
        """
        c = self.c
        limit = max(c["redo_rms_px"], 2.0 * float(np.median(rms)))
        redo = [i for i, (p, r) in enumerate(zip(places, rms))
                if r > limit and math.hypot(p[0] - peak["x"], p[1] - peak["y"]) < 2.0 * c["step_px"]]
        for i in redo:
            x, y = places[i]
            self._set("SCANNING", "again at (%.1f, %.1f): the lock was %.1f px rms there" % (x, y, rms[i]))
            img, r = self._picture_at(x, y)
            if r < rms[i]:
                images[i], rms[i] = img, r
        return len(redo)

    def _verify(self, start, peak, light, n_places):
        """On the best place and next to it, a few times: does the light follow?"""
        c = self.c
        w, s = light["weights"], light["sigma"]
        x, y, away = peak["x"], peak["y"], c["onoff_away_px"]
        def flux(img):       # in units of its noise, as in find_light
            return float((_flat(img) / s * w).sum()) / math.sqrt(float((w * w).sum()))
        diffs = []
        for k in range(int(c["onoff"])):
            self._set("CHECKING", "on and next to the best place, %d of %d" % (k + 1, c["onoff"]))
            a = 0.5 * math.pi * k + 0.25 * math.pi
            on, _ = self._picture_at(x, y)
            off, _ = self._picture_at(x + away * math.cos(a), y + away * math.sin(a))
            diffs.append(flux(on) - flux(off))
        snr = float(np.mean(diffs)) / math.sqrt(2.0 / len(diffs))
        good = min(diffs) > 0 and snr >= c["onoff_snr"]
        self.io.log("fibre: on minus off: %s times the noise" % ", ".join("%.1f" % d for d in diffs))
        ys, xs = np.nonzero(w)
        self.result = {"found": bool(good), "target": [round(x, 2), round(y, 2)] if good else list(start), "start": list(start),
                       "moved_px": round(math.hypot(x - start[0], y - start[1]), 2), "width_px": round(peak["fwhm"], 2),
                       "snr": round(light["snr"], 1), "onoff_snr": round(snr, 1), "places": n_places,
                       "light": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())], "spectrum": spectrum_place(w),
                       "why": "" if good else "light was seen while scanning but it does not follow the target reliably"}
