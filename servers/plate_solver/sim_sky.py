"""
Simulated sky for the plate solver (2026-12-09 evening): an indoor dry run of the star tracking.

When it is switched on (PS.sim_sky 1, from the GUI's star picker), the plate solver does not use
the camera. Instead:
  - at switch-on, the robot is taken to point at the centre of a stored star field (by default
    the stars the Navis star tracker found in four images of 2026-10-08, sim_sky/*.json), i.e.
    at that field's altitude/azimuth at that moment;
  - from then on the pointing is that altitude/azimuth plus what the robot has turned since,
    from its own step counts (RC.status delta_motors, with the same steps-to-angle factors as
    robot_driver and its elevation direction el_dir). The sky keeps turning as in real life;
  - the tracking loop sends RC.receive_ST_angles exactly as for a solved image (target minus
    pointing), about every SIM_PERIOD s, and the star picker (PS.solve_now) gets a synthetic
    picture of the stored stars around the current pointing.
Everything after the plate solver is real: the state machine, robot_driver, the Teensy and,
if their power is on, the motors.

What it cannot test: whether the elevation direction is right (the simulated pointing uses
the robot's own el_dir, so it always agrees with it), the camera, the solving itself.

It switches itself off after the given minutes, and is off whenever the plate solver starts.
"""
import json
import math
import os
import time
import base64

import numpy as np

import conversion

# robot_driver (robotControllerServerFuncs.cpp): arcsec per step of the SUM of the three wheel
# step counts in yaw, and per goniometer step. A rising wheel step sum is a clockwise turn seen
# from above, i.e. a rising azimuth (measured on Sinistra and Navis, 8 December).
ARCSEC_PER_YAW_STEP = 295e-9 / 0.295 / (math.pi / 180.0 / 3600.0) / 3.0
ARCSEC_PER_EL_STEP = 0.090
J2000_UNIX = 946728000.0  # 2000-01-01 12:00:00 UTC
DEFAULT_FILE = "sim_sky/sim_sky_2026-10-08.json"
SIM_PERIOD = 1.5          # s between offsets sent to the robot (the camera gives an image every ~2 s)
MIN_START_ALT = 15.0      # deg: refuse to start if the stored field is lower than this now


def lst_deg(t_unix):
    """Local sidereal time (deg) at Unix time t, same formula as conversion.GMST()."""
    D = (t_unix - J2000_UNIX) / 86400.0
    H = (t_unix % 86400.0) / 3600.0
    return (100.46061836999999 + 0.9856473662862001 * D + 15 * H + conversion.LON) % 360.0


def altaz(ra, dec, t_unix):
    """(alt, az) in degrees, azimuth north through east; same formulas as conversion.toAltAz_rad."""
    ha = math.radians((lst_deg(t_unix) - ra) % 360.0)
    d = math.radians(dec)
    sin_alt = math.sin(d) * conversion.sinLAT + math.cos(d) * conversion.cosLAT * math.cos(ha)
    alt = math.asin(max(-1.0, min(1.0, sin_alt)))
    cos_a = (math.sin(d) - sin_alt * conversion.sinLAT) / (math.cos(alt) * conversion.cosLAT)
    a = math.acos(max(-1.0, min(1.0, cos_a)))
    az = a if math.sin(ha) < 0 else 2 * math.pi - a
    return math.degrees(alt), math.degrees(az)


def radec(alt, az, t_unix):
    """(ra, dec) in degrees of the point at altitude/azimuth (deg) at Unix time t."""
    a, z = math.radians(alt), math.radians(az)
    sin_dec = math.sin(a) * conversion.sinLAT + math.cos(a) * conversion.cosLAT * math.cos(z)
    dec = math.asin(max(-1.0, min(1.0, sin_dec)))
    cos_ha = (math.sin(a) - sin_dec * conversion.sinLAT) / (math.cos(dec) * conversion.cosLAT)
    sin_ha = -math.sin(z) * math.cos(a) / math.cos(dec)
    ha = math.degrees(math.atan2(sin_ha, max(-1.0, min(1.0, cos_ha))))
    return (lst_deg(t_unix) - ha) % 360.0, math.degrees(dec)


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


class SimSky(object):
    def __init__(self, config, ask_robot):
        """
        config: the plate solver config (reference pixel, and optional [SimSky] keys width,
                height, pixscale_arcsec for the simulated camera).
        ask_robot(command) -> reply text or None: a request to this robot's controller.
        """
        self.config = config
        self.ask_robot = ask_robot
        self.on = False
        self.still = False
        self.note = "Simulated sky is off."
        ref = (float(config["Astrometry"]["ref_pix_x"]), float(config["Astrometry"]["ref_pix_y"]))
        sim = config.get("SimSky", {})
        if ref[0] > 1000:  # Navis fine star tracker, 3072 x 2048, 1.46"/pixel (solved images)
            geometry = {"width": 3072, "height": 2048, "pixscale_arcsec": 1.459}
        else:              # deputy coarse star trackers, 1440 x 1080, 14.2"/pixel (Dextra, 2025-08-06)
            geometry = {"width": 1440, "height": 1080, "pixscale_arcsec": 14.206}
        geometry.update({k: sim[k] for k in ("width", "height", "pixscale_arcsec") if k in sim})
        self.geometry = geometry
        self.ref = ref

    # ------------------------------------------------------------------ switching
    def robot_steps(self):
        """(yaw step sum, goniometer steps, el_dir) from RC.status, or None."""
        reply = self.ask_robot("RC.status")
        try:
            status = json.loads(reply)
            steps = status["delta_motors"]
            return (float(steps[0] + steps[1] + steps[2]), float(steps[6]), int(status.get("el_dir", 1)),
                    int(status.get("st_status", -1)))
        except Exception:
            return None

    def sky_time(self, t):
        """The time the simulated sky is at: with still=True it stays at the moment of switching on (2026-12-16)."""
        return self.t_on if self.still else t

    def enable(self, minutes=30.0, sky_file=DEFAULT_FILE, still=False):
        minutes = float(minutes)
        if not (0 < minutes <= 240):
            return {"ok": False, "message": "minutes must be between 0 and 240"}
        try:
            with open(sky_file) as f:
                sky = json.load(f)
            stars = sky["stars"]
            base = sky["base"]
        except Exception as error:
            return {"ok": False, "message": "cannot read the simulated sky file %s: %r" % (sky_file, error)}
        steps = self.robot_steps()
        if steps is None:
            return {"ok": False, "message": "the robot controller does not answer RC.status; not switched on"}
        t = time.time()
        alt0, az0 = altaz(base["ra"], base["dec"], t)
        if alt0 < MIN_START_ALT:
            return {"ok": False, "message": "the stored star field (RA %.2f, Dec %.2f) is at altitude %.0f deg now, "
                    "below %.0f deg; not switched on" % (base["ra"], base["dec"], alt0, MIN_START_ALT)}
        self.sky_file, self.stars, self.base = sky_file, stars, base
        self.t_on, self.t_off = t, t + 60.0 * minutes
        self.alt0, self.az0 = alt0, az0
        self.yaw0, self.el0 = steps[0], steps[1]
        self.still = bool(still)
        self.on = True
        self.note = ("Simulated sky ON since %s, until %s: pointing starts at the stored field (RA %.3f, Dec %.3f; "
                     "alt %.2f, az %.2f) and follows the robot's step counts." % (
                         time.strftime("%H:%M:%S", time.localtime(t)), time.strftime("%H:%M:%S", time.localtime(self.t_off)),
                         base["ra"], base["dec"], alt0, az0) + (" The sky stands still." if still else ""))
        return {"ok": True, "message": self.note, "until": self.t_off}

    def disable(self, why="switched off"):
        was = self.on
        self.on = False
        if was:
            self.note = "Simulated sky OFF (%s at %s)." % (why, time.strftime("%H:%M:%S"))
        return was

    def active(self):
        """True while on; switches off when the time is up."""
        if self.on and time.time() > self.t_off:
            self.disable("time up")
        return self.on

    def status(self):
        out = {"on": self.active(), "note": self.note}
        if self.on:
            out.update({"until": self.t_off, "minutes_left": round((self.t_off - time.time()) / 60.0, 1),
                        "file": self.sky_file, "base": self.base, "start_alt_az": [self.alt0, self.az0]})
        return out

    # ------------------------------------------------------------------ pointing and offsets
    def pointing(self, t=None):
        """Where the simulated telescope points now: dict with alt, az, ra, dec (deg), or None."""
        steps = self.robot_steps()
        if steps is None:
            return None
        t = time.time() if t is None else t
        yaw, el, el_dir, st_status = steps
        alt = self.alt0 + el_dir * (el - self.el0) * ARCSEC_PER_EL_STEP / 3600.0
        az = self.az0 + (yaw - self.yaw0) * ARCSEC_PER_YAW_STEP / 3600.0
        if alt > 90.0:  # tilted past the zenith: now looking down the other side
            alt, az = 180.0 - alt, az + 180.0
        az %= 360.0
        ra, dec = radec(alt, az, self.sky_time(t))
        return {"alt": alt, "az": az, "ra": ra, "dec": dec, "t": t, "st_status": st_status}

    def offsets(self, target, t=None, ref_offset=(0.0, 0.0)):
        """(dAZ, dALT, pos) in radians, as conversion.diffRaDec2AltAz gives for a solved image
        (target minus pointing; the robot wraps the azimuth), plus the pointing. None if the
        robot does not answer. ref_offset (2026-12-16): the star is to be kept this many pixels
        from the configured reference pixel."""
        p = self.pointing(t)
        if p is None:
            return None, None
        alt_t, az_t = altaz(target[0], target[1], self.sky_time(p["t"]))
        alt_p, az_p = p["alt"], p["az"]
        if tuple(ref_offset) != (0.0, 0.0):
            ra, dec = self.unproject(self.ref[0] + ref_offset[0], self.ref[1] + ref_offset[1], p)
            alt_p, az_p = altaz(ra, dec, self.sky_time(p["t"]))
        angles = np.array([math.radians(az_t - az_p), math.radians(alt_t - alt_p),
                           math.radians(float(self.base.get("orientation_deg", 0.0)))])
        return angles, p

    # ------------------------------------------------------------------ star picker
    def project(self, ra, dec, p):
        """Pixel position of (ra, dec) on the simulated camera pointed at p (gnomonic)."""
        ra0, dec0 = math.radians(p["ra"]), math.radians(p["dec"])
        r, d = math.radians(ra), math.radians(dec)
        cosc = math.sin(dec0) * math.sin(d) + math.cos(dec0) * math.cos(d) * math.cos(r - ra0)
        if cosc <= 0.1:
            return None
        xi = math.cos(d) * math.sin(r - ra0) / cosc
        eta = (math.cos(dec0) * math.sin(d) - math.sin(dec0) * math.cos(d) * math.cos(r - ra0)) / cosc
        th = math.radians(float(self.base.get("orientation_deg", 0.0)))
        u = xi * math.cos(th) - eta * math.sin(th)
        v = xi * math.sin(th) + eta * math.cos(th)
        scale = math.radians(self.geometry["pixscale_arcsec"] / 3600.0)
        return self.ref[0] - u / scale, self.ref[1] - v / scale

    def altitude(self, target, t):
        """Altitude (deg) of target (ra, dec) in the simulated sky at time t."""
        return altaz(target[0], target[1], self.sky_time(t))[0]

    def unproject(self, x, y, p):
        """(ra, dec) at a pixel of the simulated camera pointed at p: the inverse of project() (2026-12-16)."""
        ra0, dec0 = math.radians(p["ra"]), math.radians(p["dec"])
        scale = math.radians(self.geometry["pixscale_arcsec"] / 3600.0)
        u, v = (self.ref[0] - x) * scale, (self.ref[1] - y) * scale
        th = math.radians(float(self.base.get("orientation_deg", 0.0)))
        xi, eta = u * math.cos(th) + v * math.sin(th), -u * math.sin(th) + v * math.cos(th)
        den = math.cos(dec0) - eta * math.sin(dec0)
        ra = ra0 + math.atan2(xi, den)
        dec = math.atan2(math.sin(dec0) + eta * math.cos(dec0), math.hypot(xi, den))
        return math.degrees(ra) % 360.0, math.degrees(dec)

    def solve_result(self, n_stars=15):
        """(result, picture) in the same form as solve_now.solve() and solve_now.thumbnail()."""
        t = time.time()
        p = self.pointing(t)
        w, h = int(self.geometry["width"]), int(self.geometry["height"])
        if p is None:
            return {"solved": False, "simulated": True, "image": "SIMULATED SKY", "image_time": t,
                    "ref_pix": list(self.ref),
                    "reason": "simulated sky: the robot controller does not answer RC.status"}, None
        seen = []
        for s in self.stars:
            xy = self.project(s["ra"], s["dec"], p)
            if xy is None or not (0 <= xy[0] < w and 0 <= xy[1] < h):
                continue
            s_alt, s_az = altaz(s["ra"], s["dec"], self.sky_time(t))
            seen.append({"x": round(xy[0], 1), "y": round(xy[1], 1), "flux": s["flux"], "peak": s["flux"],
                         "ra": s["ra"], "dec": s["dec"], "alt_deg": s_alt, "az_deg": s_az,
                         "d_az_deg": wrap180(s_az - p["az"]), "d_alt_deg": s_alt - p["alt"]})
        seen.sort(key=lambda s: -s["flux"])
        result = {"solved": True, "simulated": True,
                  "image": "SIMULATED SKY (%s)" % os.path.basename(self.sky_file),
                  "image_time": t, "image_age_s": 0.0, "ref_pix": list(self.ref), "n_sources": len(seen),
                  "image_size": [w, h], "ra": p["ra"], "dec": p["dec"], "alt_deg": p["alt"], "az_deg": p["az"],
                  "orientation_deg": float(self.base.get("orientation_deg", 0.0)),
                  "pixscale_arcsec": self.geometry["pixscale_arcsec"],
                  "field_deg": [w * self.geometry["pixscale_arcsec"] / 60.0, h * self.geometry["pixscale_arcsec"] / 60.0],
                  "field_units": "arcminutes", "solve_s": 0.0, "stars": seen[:max(0, int(n_stars))]}
        if not seen:
            result["note"] = "No stored star is in the simulated field of view: the robot has turned away from the stored field."
        return result, self.picture(seen, w, h)

    def picture(self, stars, w, h, max_w=800):
        """A synthetic 8-bit picture of the stars, like solve_now.thumbnail()."""
        f = max(1, int(math.ceil(w / float(max_w))))
        pw, ph = w // f, h // f
        img = np.random.default_rng(1).normal(0.0, 0.02, (ph, pw))
        sigma = max(0.7, 2.0 / f)
        yy, xx = np.mgrid[-4:5, -4:5]
        for s in stars:
            cx, cy = (s["x"] + 0.5) / f - 0.5, (s["y"] + 0.5) / f - 0.5
            ix, iy = int(round(cx)), int(round(cy))
            amp = math.sqrt(max(s["flux"], 0.0))
            spot = amp * np.exp(-((xx + ix - cx) ** 2 + (yy + iy - cy) ** 2) / (2 * sigma ** 2))
            y0, y1, x0, x1 = iy - 4, iy + 5, ix - 4, ix + 5
            sy0, sx0 = max(0, -y0), max(0, -x0)
            y0c, y1c, x0c, x1c = max(0, y0), min(ph, y1), max(0, x0), min(pw, x1)
            if y1c > y0c and x1c > x0c:
                img[y0c:y1c, x0c:x1c] += spot[sy0:sy0 + (y1c - y0c), sx0:sx0 + (x1c - x0c)]
        top = max(1e-6, float(np.percentile(img, 99.99)))
        u8 = (np.sqrt(np.clip(img / top, 0.0, 1.0)) * 255.0).astype(np.uint8)
        return {"w": pw, "h": ph, "binning": f, "full_w": w, "full_h": h,
                "data": base64.b64encode(np.ascontiguousarray(u8).tobytes()).decode("ascii")}
