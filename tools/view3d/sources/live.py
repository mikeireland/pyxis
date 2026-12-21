"""Reading the servers (plan 4.1): one thread and one connection per server, read-only commands only.
A server that does not answer only affects its own entries. Robots that are not "active" are never asked.

Test mode (sources "fake"): the same, but every address has to be 127.0.0.1 or it does not start.
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from links import roster, STATE_COMMANDS, Link, Setup, as_json, as_text, read_shared   # noqa: E402


SEARCH_ACTIVE = ("SEARCHING", "PAUSED", "VERIFYING", "CENTRING", "FOUND", "HOLDING", "MOVING")


class LiveSource:
    kind = "live"

    def __init__(self, cfg, store, recorder=None, port_setup=None, require_local=False):
        self.cfg = cfg
        self.store = store
        self.recorder = recorder
        self.setup = Setup(cfg, port_setup, require_local=require_local)
        self.kind = "test" if require_local else "live"
        self.closing = False
        self.p = dict(cfg.get("poll", {}))
        self.panel_path = os.environ.get("PYXIS_VIEW_PANEL_STATUS") or cfg.get("panel_status")
        self.threads = []

    def now(self):
        return time.time()

    # ------------------------------------------------------------------ schedules
    def jobs(self):
        """{server: [(command or function, period s, timeout s)]}"""
        p, s = self.p, self.setup
        j = {}
        for r in s.robots:
            j[r + ".RC"] = [("RC.status", p.get("rc", 0.5), 1.0)]
            j[r + ".PS"] = [("PS.status", p.get("ps", 1.0), 1.0), ("PS.solve_result", p.get("solve_result", 5.0), 1.0),
                            (self._sim_status(r), p.get("sim_status", 2.0), 1.0)]
        j["FSM"] = [(self._fsm, p.get("fsm", 1.0), 3.0)]
        for dep in s.cm:
            j["CM." + dep] = [("CM.status", p.get("cm_status", 2.0), 1.0), (self._cm_measure(dep), p.get("cm_measure", 1.0), 1.0)]
        j["TS"] = [("TS.getCoordinates", p.get("target", 2.0), 1.0), ("TS.getTargetName", p.get("target", 2.0), 1.0)]
        if "FS" in s.addr:
            j["FS"] = [("FS.status", p.get("search", 1.0), 1.0)]
        fi = p.get("fi", 5.0)
        busy = p.get("fi_busy", 1.0)
        j["FI"] = [("FI.status", fi, 1.0), ("FI.getparams", fi, 1.0),
                   (self._fi_busy("FI.tiptilt_status", fi), busy, 1.0)] + \
                  [(self._fi_busy("FI.get_target_position %d" % s.fi_index(d), fi), busy, 1.0) for d in ("Dextra", "Sinistra")
                   if dict(roster(s.cfg)).get(d) != "absent"]       # the arm of Navis's camera of an absent deputy: not asked
        return j

    def start(self):
        for name, jobs in self.jobs().items():
            th = threading.Thread(target=self._loop, args=(name, jobs), daemon=True, name="read " + name)
            th.start()
            self.threads.append(th)
        if self.panel_path:
            threading.Thread(target=self._panel, daemon=True, name="read panel").start()
        return self

    def close(self):
        self.closing = True

    def _put(self, src, cmd, reply, rtt=None):
        t = time.time()
        self.store.put(t, src, cmd, reply, rtt)
        if self.recorder is not None:
            self.recorder.add(t, src, cmd, reply, rtt)

    def _loop(self, name, jobs):
        if name not in self.setup.addr:
            return
        link = Link(self.setup.addr[name], STATE_COMMANDS)
        due = [0.0] * len(jobs)
        while not self.closing:
            now = time.monotonic()
            k = min(range(len(jobs)), key=lambda i: due[i])
            if due[k] > now:
                time.sleep(min(0.05, due[k] - now))
                continue
            what, period, timeout = jobs[k]
            due[k] = now + period
            try:
                if callable(what):
                    what(name, link, timeout)
                else:
                    self._ask(name, link, what, timeout)
            except Exception as e:                  # a reply in an odd shape must not end this server's thread
                self._put(name, "_error", repr(e))
        link.close()

    def _ask(self, name, link, command, timeout):
        reply = link.ask(command, timeout)
        self._put(name, command, reply, link.last_rtt if reply is not None else None)
        return reply

    # ------------------------------------------------------------------ the conditional ones
    def _sim_status(self, robot):
        def f(name, link, timeout):
            _, ps = self.store.answer(name, "PS.status")
            d = as_json(ps)
            if d and d.get("sim_sky"):
                self._ask(name, link, "PS.sim_status", timeout)
        return f

    def _fi_busy(self, command, quiet):
        """Once a second while the search or the fine lock runs (the search moves the target pixel, the plot must
        follow it), otherwise every `quiet` seconds."""
        last = [0.0]

        def f(name, link, timeout):
            _, fs = self.store.answer("FS", "FS.status")
            d = as_json(fs) or {}
            _, tt = self.store.answer(name, "FI.tiptilt_status")
            t = as_json(tt) or {}
            active = d.get("state") in SEARCH_ACTIVE or bool((d.get("fibre") or {}).get("running")) or \
                any(isinstance(v, dict) and v.get("on") for v in t.values())
            now = time.monotonic()
            if active or now - last[0] >= quiet:
                last[0] = now
                self._ask(name, link, command, timeout)
        return f

    def _fsm(self, name, link, timeout):
        """One command every `fsm` s (3), in turn; power and motors every `fsm_power` s (30). The state machine handles one
        command per loop: every command of this window that waits there delays the emergency stop's (tests/stress.py)."""
        n = getattr(self, "_fsm_n", 0)
        self._fsm_n = n + 1
        every = max(1, int(round(self.p.get("fsm_power", 10.0) / max(0.2, self.p.get("fsm", 1.0)))))
        if n % every == 0:
            self._ask(name, link, "power_status", timeout)
            self._ask(name, link, "motor_status", timeout)
        # 2026-12-21: the baseline limits in turn too (each of the four every 4 x `fsm` s)
        self._ask(name, link, ("fsm_status CM", "fsm_status ST", "range_status", "baseline_limits")[n % 4], timeout)

    def _cm_measure(self, deputy):
        def f(name, link, timeout):
            _, st = self.store.answer(name, "CM.status")
            if "Saving 1 frames" not in (as_text(st) or ""):
                return                              # the LED positions only mean something with one frame per file
            r = self._ask(name, link, self.setup.align_command(deputy), timeout)
            d = as_json(r)
            if d is not None and "d_mm" not in d:   # an older server: the corrected distance comes separately
                self._ask(name, link, "CM.getDistance", timeout)
        return f

    def _panel(self):
        """The panel's status.json: only its time and the emergency stop are used."""
        while not self.closing:
            try:
                text, mtime = read_shared(self.panel_path)
                reply = '{"mtime": %.3f, "status": %s}' % (mtime, text if text.strip() else "null")
            except (OSError, ValueError):
                reply = None
            self._put("panel", "status.json", reply)
            time.sleep(self.p.get("panel", 0.5))
