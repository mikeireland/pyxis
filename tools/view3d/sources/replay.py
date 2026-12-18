"""Replaying a recording (raw.py) or a night made from logs (tools/make_night.py) through the same model as live.

The clock of the replay is the recorded one: now() = first record time + (wall time since start) x speed.
Tests call advance_to(t) instead and run without the wall clock.
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import raw  # noqa: E402


class ReplaySource:
    kind = "replay"

    def __init__(self, store, path, speed=1.0, start=None, loop=False):
        self.store = store
        self.records = raw.read(path)
        if not self.records:
            raise ValueError("nothing to replay in %s" % path)
        self.t_first, self.t_last = self.records[0]["t"], self.records[-1]["t"]
        self.speed = float(speed)
        self.loop = loop
        self.i = 0
        self.t_now = self.t_first if start is None else float(start)
        self.wall0 = None
        self.t0 = self.t_now
        self.closing = False
        self.lock = threading.Lock()
        if start is not None:
            self.advance_to(float(start))

    def now(self):
        if self.wall0 is None:
            return self.t_now
        return min(self.t_last, self.t0 + (time.monotonic() - self.wall0) * self.speed)

    def advance_to(self, t):
        with self.lock:
            while self.i < len(self.records) and self.records[self.i]["t"] <= t:
                r = self.records[self.i]
                self.store.put(r["t"], r["src"], r["cmd"], r.get("reply"), r.get("rtt"))
                self.i += 1
            self.t_now = t

    def done(self):
        return self.i >= len(self.records)

    def start(self):
        self.wall0 = time.monotonic()
        self.t0 = self.t_now
        threading.Thread(target=self._run, daemon=True, name="replay").start()
        return self

    def _run(self):
        while not self.closing:
            t = self.now()
            self.advance_to(t)
            if t >= self.t_last:
                if not self.loop:
                    return
                self.i, self.t_now = 0, self.t_first
                self.store.__init__()
                self.wall0, self.t0 = time.monotonic(), self.t_first
            time.sleep(0.05)

    def close(self):
        self.closing = True
