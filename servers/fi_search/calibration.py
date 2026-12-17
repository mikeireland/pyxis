"""
The star tracker pixel that sends the star into the fibre, measured on the sky (2026-12-17).

Whenever fi_search.py holds the star on the pixel of the fibre on the FI camera, the place of the star on Sinistra's
star tracker is a calibration of that pixel, better than any made in the lab: same telescope, same light, same
fibre. This keeps the numbers of the last two minutes, and when they have been steady for half a minute writes them down as
a PROPOSAL. It becomes the new default, i.e. the place where the next searches start, only after FS.calibration_save.

Everything is in one file next to this one (calibration.json, not in git): "proposed", and "history" with all that was saved;
the last entry is the default. Without one, [centre] in fi_search.toml is. The pixel depends on the tilt of the telescope:
it is carried over to other altitudes with the slope in [centre].

A calibration made with the simulated sky (PS.sim_sky) is never saved: it says nothing about the real telescope.
No servers in here; test_calibration.py tests it.
"""
import json
import math
import os
import threading
import time

ARCMIN = 14.2 / 60.0        # arcmin per star tracker pixel


def _when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


class Calibration(object):
    DEFAULTS = {
        "file": "calibration.json",
        "steady_s": 30.0,           # held on the target for at least this long ...
        "window_s": 120.0,          # ... the median over at most this long
        "max_spread_px": 4.0,       # star tracker pixels between the numbers and their median
        "allow_simulated": False,   # for tests only
    }
    MIN_SAMPLES, GAP_S, NIGHT_S = 5, 20.0, 12 * 3600.0

    def __init__(self, folder, centre, cfg=None, log=print):
        self.c = dict(self.DEFAULTS)
        self.c.update(cfg or {})
        self.path = os.path.join(folder, self.c["file"])
        self.base, self.slope, self.log = centre["pixel"], centre["slope"], log
        self.lock = threading.RLock()
        self.samples, self.key = [], None
        self.note = ""
        self.data = {"proposed": None, "history": [], "undone": []}
        self._read()

    # ------------------------------------------------------------------ the file
    def _read(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            for e in d["history"] + ([d["proposed"]] if d["proposed"] else []):
                [float(e[k]) for k in ("t", "tilt")] + [float(v) for v in e["pixel"]]
            self.data.update(d)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            # do not write over it: somebody may want to repair it
            bad = self.path + time.strftime(".bad-%Y%m%d%H%M%S")
            self.log("cannot read %s (%r): kept as %s, starting without it" % (self.path, e, bad))
            try:
                os.replace(self.path, bad)
            except OSError:
                pass

    def _write(self, data):
        """Returns an error text, or None. self.data changes only if the file was written."""
        try:
            with open(self.path + ".new", "w") as f:
                json.dump(data, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(self.path + ".new", self.path)
        except (OSError, TypeError, ValueError) as e:
            self.log("could not write %s: %r" % (self.path, e))
            return "could not write %s: %r" % (self.path, e)
        self.data = data
        return None

    # ------------------------------------------------------------------ where a search starts
    def default(self, el_dir=None):
        """
        The last saved calibration, or None. el_dir: which way the elevation motor turns the telescope up, i.e. to which
        side it leans. The slope only holds for one side, so a calibration of the other side does not count.
        """
        for e in reversed(self.data["history"]):
            if el_dir is None or e.get("el_dir") is None or e["el_dir"] == el_dir:
                return e
        return None

    def at(self, entry, tilt):
        return [entry["pixel"][k] + self.slope[k] * (tilt - entry["tilt"]) for k in (0, 1)]

    def centre(self, tilt, el_dir=None):
        """(pixel, where it comes from) for a telescope `tilt` degrees from vertical."""
        with self.lock:
            e = self.default(el_dir)
        if e is None:
            return [self.base[k] + self.slope[k] * tilt for k in (0, 1)], "the calibration in fi_search.toml"
        return self.at(e, tilt), "the calibration saved on " + _when(e["saved"])

    # ------------------------------------------------------------------ measuring
    def sample(self, run, t, pixel, tilt, el_dir=None, in_fibre=False, simulated=False, **more):
        """
        The star is on the target pixel of the FI camera now. run: a name for this search. in_fibre: FS.fibre has seen
        the light behind the fibre. more: numbers to note down. Returns the proposal if a new one was made.
        """
        key = (run, el_dir, in_fibre, simulated)
        if key != self.key or not self.samples or not 0 <= t - self.samples[-1][0] < self.GAP_S:
            self.key, self.samples = key, []
        self.samples.append((t, pixel[0], pixel[1], tilt, more))
        while t - self.samples[0][0] > self.c["window_s"]:
            del self.samples[0]
        seconds = t - self.samples[0][0]
        if seconds < self.c["steady_s"] or len(self.samples) < self.MIN_SAMPLES:
            self.note = "measuring, %.0f of %.0f s" % (seconds, self.c["steady_s"])
            return None
        now = self._median([s[3] for s in self.samples])
        # all carried over to the same tilt: the star climbs or sinks meanwhile
        P = [[s[1 + k] + self.slope[k] * (now - s[3]) for k in (0, 1)] for s in self.samples]
        mid = [self._median([p[k] for p in P]) for k in (0, 1)]
        spread = max(math.hypot(p[0] - mid[0], p[1] - mid[1]) for p in P)
        if spread > self.c["max_spread_px"]:
            self.note = "not steady: %.1f star tracker pixels around the median" % spread
            return None
        self.note = "steady"
        new = {"t": t, "run": run, "pixel": [round(v, 2) for v in mid], "tilt": round(now, 2), "el_dir": el_dir,
               "in_fibre": bool(in_fibre), "simulated": bool(simulated), "seconds": round(seconds), "spread_px": round(spread, 2)}
        for k in more:
            v = [s[4][k] for s in self.samples if s[4].get(k) is not None]
            new[k] = None if not v else v[-1] if not isinstance(v[-1], float) else round(self._median(v), 2)
        with self.lock:
            return self._offer(new)

    @staticmethod
    def _median(v):
        v = sorted(v)
        n = len(v)
        return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])

    def _offer(self, new):
        old, saved = self.data["proposed"], self.data["history"][-1] if self.data["history"] else None
        if self.data.get("discarded") == new["run"]:
            return None
        if saved is not None and saved["run"] == new["run"] and (saved["in_fibre"] or not new["in_fibre"]):
            return None         # this one has been saved already
        if old is not None:
            if new["simulated"] and not old["simulated"]:
                return None
            if old["in_fibre"] and not new["in_fibre"] and not old["simulated"] and 0 <= new["t"] - old["t"] < self.NIGHT_S:
                return None     # the better one of this night stays
            if old["run"] == new["run"] and old["in_fibre"] == new["in_fibre"] and new["t"] - old["t"] < self.c["steady_s"]:
                return None
        fresh = old is None or (old["run"], old["in_fibre"]) != (new["run"], new["in_fibre"])
        if self._write(dict(self.data, proposed=new)) is None and fresh:
            self.log("new calibration of the star tracker pixel: (%.1f, %.1f) at altitude %.1f deg, %s. Not the default before FS.calibration_save" % (
                tuple(new["pixel"]) + (90 - new["tilt"], "the light goes into the fibre" if new["in_fibre"] else "the star is on the FI camera's target")))
        return new

    # ------------------------------------------------------------------ commands
    def save(self):
        with self.lock:
            new = self.data["proposed"]
            if new is None:
                return {"ok": False, "message": "there is no new calibration to save"}
            if new["simulated"] and not self.c["allow_simulated"]:
                return {"ok": False, "message": "it was made with the simulated sky: not saved"}
            error = self._write(dict(self.data, proposed=None, history=self.data["history"] + [dict(new, saved=time.time())]))
            if error:
                return {"ok": False, "message": error}
            self.log("calibration saved: (%.1f, %.1f) at altitude %.1f deg" % (tuple(new["pixel"]) + (90 - new["tilt"],)))
            return {"ok": True, "message": "saved: the next searches start from it"}

    def discard(self):
        with self.lock:
            new = self.data["proposed"]
            if new is None:
                return {"ok": True, "message": "there is no new calibration"}
            error = self._write(dict(self.data, proposed=None, discarded=new["run"]))
            return {"ok": not error, "message": error or "thrown away; the default stays as it was"}

    def undo(self):
        with self.lock:
            h = self.data["history"]
            if not h:
                return {"ok": False, "message": "nothing has been saved; the default is [centre] in fi_search.toml"}
            error = self._write(dict(self.data, history=h[:-1], undone=(self.data["undone"] + h[-1:])[-20:]))
            return {"ok": not error, "message": error or "back to " + (
                "the calibration saved on " + _when(h[-2]["saved"]) if len(h) > 1 else "the calibration in fi_search.toml")}

    def status(self, tilt=None, el_dir=None):
        """For FS.status: the default and the proposal, both at the tilt of the proposal (or at `tilt`)."""
        with self.lock:
            new, n = self.data["proposed"], len(self.data["history"])
        out = {"proposed": None, "saved": n, "note": self.note}
        if new is not None:
            was, came_from = self.centre(new["tilt"], new["el_dir"])
            shift = math.hypot(new["pixel"][0] - was[0], new["pixel"][1] - was[1])
            out["proposed"] = dict(new, altitude_deg=round(90 - new["tilt"], 1), when=_when(new["t"]), default=[round(v, 1) for v in was],
                                   default_from=came_from, shift_px=round(shift, 1), shift_arcmin=round(shift * ARCMIN, 1))
        if tilt is None and new is not None:
            tilt = new["tilt"]
        if tilt is not None:
            p, came_from = self.centre(tilt, el_dir)
            out["default"] = {"pixel": [round(v, 1) for v in p], "altitude_deg": round(90 - tilt, 1), "from": came_from}
        return out
