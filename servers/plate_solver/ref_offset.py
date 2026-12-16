"""
Move the star to another star tracker pixel while tracking (2026-12-16), for the search for the
star on the fibre injection camera (servers/fi_search).

The plate solver keeps the target star on the reference pixel of its config file. This adds an
offset to it, PS.set_ref_offset dx,dy[,settle_s], in star tracker pixels. The offset is 0 whenever
the plate solver starts, is never written to the config file, and is limited to +-MAX_OFFSET_PX.

settle_s: the caller turns the robot itself (RC.nudge) and needs that long. An image taken during
that time fits neither the old nor the new pixel, so it is skipped. Images taken before the change
but solved after it are measured against the old pixel: their offsets are what RC.nudge, which adds
to the closed loop, expects. With settle_s = 0 the closed loop does the turning.
"""
import threading
import time

import numpy as np

import conversion

MAX_OFFSET_PX = 120.0   # 28' with the 14.2" pixels of the deputies' star trackers
MAX_SETTLE_S = 20.0
EXPOSURE_S = 0.35       # an image file is this much younger than the start of its exposure


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


class RefOffset(object):
    def __init__(self, config):
        a = config["Astrometry"]
        self.ref = (float(a["ref_pix_x"]), float(a["ref_pix_y"]))
        self.lock = threading.Lock()
        self.offset = (0.0, 0.0)
        self.changes = []           # [(t_from, t_until, offset before)], oldest first
        self.to_radec = None        # function (x, y) -> (ra, dec) of the last solved image
        self.star = None            # (x, y) where the target was in the last solved image
        self.star_t = 0.0
        self.star_alt = None        # altitude of the target, deg

    def set(self, dx, dy, settle_s=0.0):
        """The command. Returns the turn the robot has to make, d_az and d_alt in arcsec (None: no image solved yet)."""
        dx, dy, settle_s = float(dx), float(dy), float(settle_s)
        if not (abs(dx) <= MAX_OFFSET_PX and abs(dy) <= MAX_OFFSET_PX):
            raise ValueError("PS.set_ref_offset: more than %.0f pixels" % MAX_OFFSET_PX)
        if not 0 <= settle_s <= MAX_SETTLE_S:
            raise ValueError("PS.set_ref_offset: settle_s must be 0 to %.0f" % MAX_SETTLE_S)
        with self.lock:
            old, now = self.offset, time.time()
            if (dx, dy) != old:
                self.changes.append((now, now + settle_s, old))
                del self.changes[:-20]
                self.offset = (dx, dy)
            turn = self._turn(old, (dx, dy))
        out = {"ok": True, "offset": [dx, dy], "ref_pix": [self.ref[0] + dx, self.ref[1] + dy],
               "d_az": None, "d_alt": None}
        if turn is not None:
            out["d_az"], out["d_alt"] = turn
        return out

    def _turn(self, old, new):
        if self.to_radec is None:
            return None
        altaz = [np.degrees(conversion.toAltAz_rad(*self.to_radec(self.ref[0] + o[0], self.ref[1] + o[1])))
                 for o in (old, new)]
        # What the old pixel sees now, the new pixel has to see afterwards.
        return (float(wrap180(altaz[0][1] - altaz[1][1]) * 3600.0), float((altaz[0][0] - altaz[1][0]) * 3600.0))

    def for_image(self, t_file):
        """Offset to use for an image written at t_file (Unix time), or None: taken during a change, skip it."""
        with self.lock:
            result = self.offset
            for t_from, t_until, before in reversed(self.changes):
                settling = t_until > t_from
                if t_file > t_until + (EXPOSURE_S if settling else 0.0):
                    return result       # after this change
                if settling and t_file > t_from:
                    return None         # during it
                result = before         # before it: look at the change before that one, too
            return result

    def solved(self, to_radec, star, t, alt_deg):
        """Remember a solved image: pixel -> sky function, pixel and altitude of the target star, time of the image."""
        with self.lock:
            self.to_radec, self.star, self.star_t, self.star_alt = to_radec, star, t, alt_deg

    def solved_wcs(self, wcs_file, target, t):
        """The same from the .wcs file of astrometry.net."""
        from astropy.io import fits
        from astropy.wcs import WCS
        with fits.open(wcs_file) as f:
            w = WCS(f[0].header)
        # origin 1: the same pixel numbers as in the .axy file and ref_pix_x, ref_pix_y
        x, y = w.all_world2pix(target[0], target[1], 1, quiet=True)
        self.solved(lambda px, py: tuple(float(v) for v in w.all_pix2world(px, py, 1)), (float(x), float(y)), t,
                    float(np.degrees(conversion.toAltAz_rad(target[0], target[1])[0])))

    def status(self):
        with self.lock:
            return {"ref_offset": list(self.offset),
                    "ref_pix": [self.ref[0] + self.offset[0], self.ref[1] + self.offset[1]],
                    "star_pixel": None if self.star is None else [round(self.star[0], 2), round(self.star[1], 2)],
                    "star_pixel_t": self.star_t, "star_alt_deg": self.star_alt}
