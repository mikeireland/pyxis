"""
Simulation of the scan for the fibre (fibre_scan.py) in virtual time, no servers: python test_fibre_scan.py [runs]

The fibre is up to 5 FI pixels from the target the scan starts with, and takes exp(-(r/1.35)^2) of the light at r
pixels (1/e half width 0.9" on the sky, about what a 94 mm telescope gives; an assumption). The fine lock leaves
the star 0.7 px rms from the target. Science camera: mean of 10 images, 16-bit counts, noise as measured on
7 December 2026 (139 counts per pixel and image), on a smooth glow that drifts, with pixels that flicker and the
column that is frozen. Light: six spectra of 10 x 2 pixels, `light` counts per pixel with the star exactly in the fibre.
"""
import sys

import numpy as np

import fibre_scan
from fibre_scan import FibreScan, SPECTRUM_ROWS

N_IMAGES = 10


class World(object):
    def __init__(self, seed, light=400.0, reach=5.0, lost=False, outside=False, poor=0.0):
        r = self.rng = np.random.default_rng(seed)
        self.poor, self.poor_now = poor, False     # part of the pictures taken while the lock lets the star wander
        self.t, self.start = 0.0, (633.0, 632.0)
        a, d = r.uniform(0, 2 * np.pi), r.uniform(0, reach)
        self.fibre = (633 + d * np.cos(a), 632 + d * np.sin(a)) if not outside else (660.0, 632.0)
        self.at, self.light = self.start, light
        self.h, self.w = 160, 200
        yy, xx = np.mgrid[0:self.h, 0:self.w]
        self.glow = 3000 * np.exp(-((xx - 60) ** 2 + (yy - 90) ** 2) / (2 * 70.0 ** 2)) + 300
        self.place = (int(r.integers(5, 180)), int(r.integers(3, 115)))
        self.flicker = [(int(r.integers(self.h)), int(r.integers(self.w))) for _ in range(40)]
        self.lines = []
        self.lost = (30.0, 45.0) if lost else (-1.0, -1.0)
        self.set_calls = []

    def now(self): return self.t
    def sleep(self, s): self.t += s
    def log(self, text): self.lines.append("%6.1f %s" % (self.t, text))
    def target(self): return self.at
    def begin(self): self.t += 3
    def end(self): self.t += 3

    def set_target(self, x, y):
        self.at = (x, y)
        self.set_calls.append((x, y))

    def lock(self):
        if self.lost[0] < self.t < self.lost[1]:
            return {"found": 0.0, "rms_px": 0.0}
        return {"found": 1.0, "rms_px": 3.0 if self.poor_now else 0.7}

    def picture(self):
        self.t += 1.2
        r = self.rng
        img = self.glow * (1 + 0.1 * np.sin(self.t / 40)) + r.normal(0, 139 / np.sqrt(N_IMAGES), (self.h, self.w))
        for y, x in self.flicker:
            img[y, x] += 4000 * (r.random() < 0.15)
        img[:, 85] = 39136
        self.poor_now = self.poor > 0 and r.random() < self.poor     # 3 px rms: under lock_rms_px, so the scan takes it
        away = np.array(self.at) - self.fibre + r.normal(0, 3.0 if self.poor_now else 0.5, (N_IMAGES, 2))
        part = np.exp(-(away ** 2).sum(1) / 1.35 ** 2).mean()
        x0, y0 = self.place
        for row in SPECTRUM_ROWS:
            img[y0 + row:y0 + row + 2, x0:x0 + 10] += self.light * part
        return img


def one(cfg=None, **k):
    w = World(**k)
    s = FibreScan(w, cfg)
    s.run()
    return w, s


if __name__ == "__main__":
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    for light in (1000, 300, 150, 80, 40):
        err, secs, wrong = [], [], 0
        for k in range(runs):
            w, s = one(seed=k, light=light)
            e = np.hypot(s.result["target"][0] - w.fibre[0], s.result["target"][1] - w.fibre[1])
            if s.state == "IN_FIBRE":
                err.append(e); secs.append(w.t); wrong += e > 1.5
                sp = s.result["spectrum"]
                if light >= 300:
                    assert sp and abs(sp["x"] - w.place[0]) <= 1 and abs(sp["y"] - w.place[1]) <= 1, (sp, w.place)
        print("light %4d counts per pixel: found %2d of %d, error median %.2f px, largest %.2f; %.0f s" % (
            light, len(err), runs, np.median(err) if err else np.nan, max(err) if err else np.nan, np.median(secs) if secs else 0), flush=True)
        assert wrong == 0
        assert light < 300 or len(err) == runs
    # one picture in eight taken while the lock lets the star wander 3 px rms (seen in the simulation of 18 December):
    # those next to the light are taken again (redo_rms_px); without that the target can end up 1 px and more off
    for name, cfg in (("taken again", None), ("not taken again", {"redo_rms_px": 1e9})):
        err = []
        for k in range(runs):
            w, s = one(cfg, seed=200 + k, light=300, poor=0.125)
            if s.state == "IN_FIBRE":
                err.append(np.hypot(s.result["target"][0] - w.fibre[0], s.result["target"][1] - w.fibre[1]))
        print("poor lock in 1 of 8 pictures, %s: found %d of %d, error median %.2f px, largest %.2f, %d more than 0.8 px" % (
            name, len(err), runs, np.median(err), max(err), sum(e > 0.8 for e in err)), flush=True)
        if cfg is None:
            assert len(err) == runs and max(err) < 0.8, err
    # no light at all, or the fibre far away: never "found", and the target is put back
    for k in range(runs):
        w, s = one(seed=100 + k, light=0)
        assert s.state == "NO_LIGHT" and w.at == w.start, (s.state, s.note)
    w, s = one(seed=1, outside=True)
    assert s.state == "NO_LIGHT" and w.at == w.start, (s.state, s.note)
    # the lock is lost for 15 s: waits, then goes on
    w, s = one(seed=2, light=300, lost=True)
    assert s.state == "IN_FIBRE" and any("WAITING" in l for l in w.lines), s.state
    # stopped by the operator, and a server that fails half-way: target back, camera put back
    for how in ("stop", "fail"):
        w = World(3, light=300)
        s, real, n = FibreScan(w), w.picture, [0]
        ended = []
        w.end = lambda: ended.append(1)

        def picture():
            n[0] += 1
            if n[0] == 7:
                if how == "fail":
                    raise fibre_scan.Failed("the science camera does not answer")
                s.stop = True
            return real()
        w.picture = picture
        s.run()
        assert s.state == ("STOPPED" if how == "stop" else "FAILED") and w.at == w.start and ended, (how, s.state, w.at)
    print("no light, far away, lock lost, stop and failure: ok")
