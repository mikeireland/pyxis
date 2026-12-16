"""
Simulation of the spiral search in virtual time (no servers, no robot): python test_search_core.py [runs]

The star's true place on the star tracker = commanded pixel + tracking error (a slow residual plus
jitter, given as arcsec rms per axis; on 2026-12-09 Sinistra had 21, 45 and 67 in three stretches of its
tracking, from the 90 % radii of 46, 97 and 144 arcsec); the FI camera sees it through a random linear
relation of the theoretical size and a hidden zero point. Star tracker: a solve every 0.53 s, 0.6 s late,
0.5 px noise. FI camera: 12 images/s with 8 % missed detections, plus ghosts that do not move.
"""
import sys
import numpy as np
from search_core import Search, square_spiral, ST_ARCSEC

FIELD = (584, 837, 520, 737)


class World(object):
    def __init__(self, seed, jitter=14.0, reach=18.0, ghost=True, gaps=False, navis=8.0):
        r = self.rng = np.random.default_rng(seed)
        self.t = 0.0
        self.dt = 0.05
        n = 400000
        # tracking error in star tracker px: AR(1) with 4 s correlation
        a = np.exp(-self.dt / 4.0)
        e = r.normal(0, np.sqrt(1 - a * a), (n, 2))
        for k in range(1, n):
            e[k] += a * e[k - 1]
            if k > 60000: break
        self.err = e * jitter / ST_ARCSEC
        self.nav = np.cumsum(r.normal(0, 0.15, n)) * navis / 20.0      # slow drift of Navis (FI px)
        self.cmd = self.old = np.zeros(2)
        self.t_move = (0.0, 0.0)
        ang, ang2 = r.uniform(0, 2 * np.pi), np.radians(r.choice([67, 122]))
        self.A = np.array([[np.cos(ang), np.cos(ang + ang2)], [np.sin(ang), np.sin(ang + ang2)]]) * \
            np.array([r.choice([1.94, 1.41]), 1.49]) * ST_ARCSEC
        self.hidden = np.array([67.4, -3.6]) + r.uniform(-reach, reach, 2)
        self.last_frame = self.last_solve = -1.0
        self.meas = (None, 0.0)
        self.ghost = (r.uniform(590, 830), r.uniform(525, 730)) if ghost and r.random() < 0.3 else None
        self.ghost_from = r.uniform(0, 120)
        self.gaps = [(x, x + r.uniform(3, 15)) for x in r.uniform(10, 250, 4)] if gaps else []
        self.log_lines = []

    def true_cmd(self, t):
        a, b = self.t_move
        f = 1.0 if t >= b else max(0.0, (t - a) / (b - a))
        return self.old + (self.cmd - self.old) * f

    def star(self, t):
        return self.true_cmd(t) + self.err[int(t / self.dt) % 60000]

    def now(self): return self.t
    def sleep(self, s): self.t += s
    def log(self, text): self.log_lines.append("%7.1f %s" % (self.t, text))

    def blocked(self): return any(a < self.t < b for a, b in self.gaps)

    def health(self):
        return (not self.blocked()), "no new solve", False

    def tracker(self):
        tm = self.t - 0.6
        if tm - self.last_solve > 0.53 and tm > self.t_move[1] - 0.6 and tm > 0 and not self.blocked():
            self.last_solve = tm
            s = self.star(tm) + self.rng.normal(0, 0.5, 2)
            self.meas = (tuple(s), tm)
        return {"ok": True, "why": "", "star": self.meas[0], "star_t": self.meas[1]}

    def move(self, dx, dy):
        self.old = self.true_cmd(self.t)
        self.cmd = np.array([dx, dy], float)
        wait = max(0.3, np.hypot(*(self.cmd - self.old)) * ST_ARCSEC / 100.0)
        self.t_move = (self.t, self.t + wait)
        return wait

    def frame(self):
        if self.t - self.last_frame < 0.08:
            return None
        self.last_frame = self.t
        f = np.array([633.0, 632.0]) + self.A @ (self.star(self.t) - self.hidden)
        f[0] += self.nav[int(self.t / self.dt)]
        inside = FIELD[0] < f[0] < FIELD[1] and FIELD[2] < f[1] < FIELD[3]
        if inside and self.rng.random() > 0.08:
            f = f + self.rng.normal(0, 0.7, 2)
            return self.t, {"found": True, "x": f[0], "y": f[1], "snr": 30.0, "why": ""}
        if self.ghost and self.t > self.ghost_from:
            return self.t, {"found": True, "x": self.ghost[0] + self.rng.normal(0, .3), "y": self.ghost[1], "snr": 12.0, "why": ""}
        return self.t, {"found": False, "x": None, "y": None, "snr": 2.0, "why": "too faint"}


def behaviour():
    """Stop, pause, a fatal fault, a star that is not there, a ghost, the limit of the offset."""
    class W(World):
        fault = None

        def health(self):
            if self.fault and self.fault[0] < self.t < self.fault[1]:
                return False, "no new solve", self.fault[2]
            return True, "", False

    def go(hook=None, rings=2, fault=None, hidden=(300.0, 0.0), ghost=None, cfg=None, centre=(0.0, 0.0)):
        w = W(1, ghost=False)
        w.hidden, w.ghost, w.ghost_from, w.fault = np.array(hidden), ghost, 0, fault
        s = Search(w, cfg)
        moves, real = [], w.move

        def move(x, y):
            moves.append((w.t, x, y))
            if hook:
                hook(s, w, len(moves))
            return real(x, y)
        w.move = move
        s.run(centre, rings)
        return s, w, moves

    s, w, m = go()
    assert s.state == "NOT_FOUND" and s.point == 25 and len(m) == 24, (s.state, s.point, len(m))
    s, w, m = go(ghost=(700.0, 600.0))
    assert s.state == "NOT_FOUND" and len(s.rejected) == 1, (s.state, s.rejected)
    s, w, m = go(hook=lambda s, w, n: setattr(s, "stop", n == 5))
    assert s.state == "STOPPED" and len(m) == 5, (s.state, len(m))
    s, w, m = go(fault=(10, 40, False))
    assert s.state == "NOT_FOUND" and not [t for t, _, _ in m if 10.5 < t < 41.5], s.state
    s, w, m = go(fault=(10, 1e9, False))
    assert s.state == "FAILED" and not [t for t, _, _ in m if t > 10.5] and w.t < 330, (s.state, w.t)
    s, w, m = go(fault=(10, 1e9, True))
    assert s.state == "FAILED" and not [t for t, _, _ in m if t > 10.5] and w.t < 15, (s.state, w.t)
    s, w, m = go(centre=(118.0, 0.0))
    assert s.state == "FAILED" and max(abs(x) for _, x, _ in m) <= 120, s.state
    print("behaviour (not found, ghost, stop, pause, faults, limit): OK")


def holding(name, runs, minutes=10, drift=0.5, off=(), **kw):
    """Find the star, then hold it while the relation between the cameras drifts by `drift` FI px/s (Navis turning)."""
    import math as m
    rms, worst, states, inside, corr = [], [], {}, [], []
    for seed in range(runs):
        w = World(seed, ghost=False, **kw)
        s = Search(w)
        ang = w.rng.uniform(0, 2 * np.pi)
        real, truth, t0 = w.frame, [], [None]

        def frame():
            if s.hold_since is not None and t0[0] is None:
                t0[0] = w.t
            if t0[0] is None:
                return real()
            el = w.t - t0[0]
            if el > minutes * 60:
                s.stop = True
            d = drift * el * np.array([np.cos(ang), np.sin(ang)])
            gone = any(a < el < b for a, b in off)
            f = np.array([633.0, 632.0]) + w.A @ (w.star(w.t) - w.hidden) + d
            if w.t - w.last_frame < 0.08:
                return None
            w.last_frame = w.t
            truth.append((el, f[0] - 633.0, f[1] - 632.0, *(w.A @ (w.true_cmd(w.t) - w.hidden) + d)))
            if not gone and FIELD[0] < f[0] < FIELD[1] and FIELD[2] < f[1] < FIELD[3] and w.rng.random() > 0.08:
                return w.t, {"found": True, "x": f[0], "y": f[1], "snr": 30.0, "why": ""}
            return w.t, {"found": False, "x": None, "y": None, "snr": 2.0, "why": "too faint"}
        w.frame = frame
        s.run((707 + 67.4, 579 - 3.6), 4, (707.0, 579.0))
        states[s.state] = states.get(s.state, 0) + 1
        if s.state != "STOPPED" and "-v" in sys.argv:
            print("seed", seed, s.state, s.note, "\n   ", "\n    ".join(w.log_lines[-8:]))
        T = np.array(truth)
        if len(T) < 50:
            continue
        T = T[T[:, 0] > 30]
        mean = np.hypot(T[:, 3], T[:, 4])       # without the jitter that only the piezos can take out
        rms.append(np.median(mean)); worst.append(np.percentile(mean, 99)); corr.append(s.corrections)
        inside.append(np.mean(np.hypot(T[:, 1], T[:, 2]) < 33))
    print("%-34s %s | slow error median %.0f px, 99%% %.0f px | spot within the piezos' 33 px %.0f%% of the time | %.0f corrections in %d min" % (
        name, states, np.median(rms), np.median(worst), 100 * np.mean(inside), np.median(corr), minutes))


def campaign(name, runs, **kw):
    ok = centred = wrong = claimed = 0
    sec, err, states = [], [], {}
    for seed in range(runs):
        w = World(seed, **kw)
        s = Search(w, {"hold": False})
        r = s.run((707 + 67.4, 579 - 3.6), 4, (707.0, 579.0))
        states[s.state] = states.get(s.state, 0) + 1
        if r and r["found"]:
            e = np.hypot(*(np.array(r["offset"]) - w.hidden)) * ST_ARCSEC
            if e < 60:
                ok += 1
                centred += r["centred"] and e < 20
                err.append(e)
                sec.append(r["seconds"])
            else:
                wrong += 1
                claimed += r["centred"]
        if s.state not in ("FOUND",) and "-v" in sys.argv:
            print("seed", seed, s.state, s.note, "\n   ", "\n    ".join(w.log_lines[-12:]))
    print("%-34s found %d/%d, within 20\" %d, off by more %d (%d of them claimed to be on target) | error median %.0f\" 95%% %.0f\" | time median %.0f s, longest %.0f s | %s" % (
        name, ok, runs, centred, wrong, claimed, np.median(err or [0]), np.percentile(err or [0], 95), np.median(sec or [0]), max(sec or [0]), states))
    return ok, wrong


if __name__ == "__main__" and "hold" in sys.argv:
    n = 20
    holding("hold, very calm (14\")", n)
    holding("hold, 9 Dec, best part (21\")", n, jitter=21.0)
    holding("hold, 9 Dec, worse (45\")", n, jitter=45.0)
    holding("hold, 9 Dec, worst (67\")", n, jitter=67.0)
    holding("hold, best part, drift 2 px/s", n, jitter=21.0, drift=2.0)
    holding("hold, best part, gone 10 s + 60 s", n, jitter=21.0, off=((100, 110), (200, 260)))
elif __name__ == "__main__":
    p = square_spiral(4)
    assert len(p) == 81 == len(set(p)) and max(max(abs(a), abs(b)) for a, b in p) == 4
    assert all(abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 for a, b in zip(p, p[1:]))
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 100
    behaviour()
    campaign("9 Dec, best part (21\")", n, jitter=21.0)
    campaign("9 Dec, worse (45\")", n, jitter=45.0)
    campaign("9 Dec, worst (67\")", n, jitter=67.0)
    campaign("best part, gaps in the solves", n, jitter=21.0, gaps=True)
    campaign("best part, Navis drifting fast", n, jitter=21.0, navis=40.0)
