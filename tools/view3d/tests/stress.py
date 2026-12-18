"""Plan 12: does the 3-D view slow down the control and the emergency stop? Offline, on this laptop, simulated robots.

    python tests/stress.py                 the comparison: view closed, then open under stress (about 15 minutes)
    python tests/stress.py --soak 4        the same stress for 4 hours: memory of the view's programs (and the RTTs)

The same laptop and the same simulated Pyxis (world.py) for both halves. The view and the panel reach it through
proxies that add 65 ms (the laptop's outdoor link on 9 December: 54-72 ms); the state machine, which runs on Navis,
reaches it directly. Measured in both halves (from this laptop, directly: the time the servers take, queueing
behind the view's requests included):
  - RC.status reply time of both robots (every 0.25 s) and the state machine's 'status' (every 0.5 s);
  - the panel's emergency stop (pyxis_panel/estop.py imported, not changed) on these robots: press to confirmed stop;
  - the simulated fine lock's loop rate (FI camera servo of world.py).
The stress while the view is open (plan 12.2): pictures of the real sizes (Navis 3072 x 2048), the camera program
without its limits (5 times faster, every large picture open), a replay of 9 December at 5x in a second state program,
two browser pages on the view, the 65 ms delay. The view talks to world.py through recording proxies: every command
it sent is checked against the two command lists.
Results go to tests/out/stress_<time>.json and are printed. Simulation, not measurements on the robots.
"""
import argparse
import ctypes
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import tomllib
import urllib.request

import numpy as np
import zmq

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
import links  # noqa: E402
from page import Page  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
PANEL = os.path.expanduser(os.path.join("~", "pyxis_panel"))      # not in this repository


# ------------------------------------------------------------------ helpers
def memory_mb(pid):
    """Private bytes of a process (MB), without psutil."""
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + \
                   [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                   "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                                   "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000 | 0x0010, False, pid)
    if not h:
        return None
    try:
        c = PMC()
        c.cb = ctypes.sizeof(c)
        if not k.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
            return None
        return c.PrivateUsage / 1e6
    finally:
        k.CloseHandle(h)


def proxied_port_setup(W, name, record=None, delay=0.065, cache=False):
    """A copy of world.py's port_setup with every port replaced by a port of tests/proxy.py (its own process: the
    laptop's side of the link, 65 ms). Returns the path and the proxy process."""
    text = open(W.port_setup, encoding="utf-8").read()
    pairs = {}

    def sub(m):
        p = int(m.group(2))
        if p not in pairs:
            pairs[p] = fakes.free_port()
        return '%s = "%d"' % (m.group(1), pairs[p])
    out = re.sub(r'(port|FSM_port|search_port)\s*=\s*"(\d+)"', sub, text)
    path = os.path.join(os.path.dirname(W.port_setup), "port_setup_%s.toml" % name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)
    args = [sys.executable, "-u", os.path.join(HERE, "proxy.py"), "--delay", str(delay)] + (["--record", record] if record else []) + \
        (["--cache-pictures"] if cache else [])
    proc = subprocess.Popen(args + ["%d:%d" % (v, k) for k, v in pairs.items()], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(1.0)
    return path, proc


def stress_config():
    """The view's config with the camera limits taken off: 5 times faster."""
    src = links.load_config()
    text = open(os.path.join(fakes.VIEW, "view3d_config.toml"), encoding="utf-8").read()
    text = re.sub(r"small_every_s = ([\d.]+)", lambda m: "small_every_s = %.3f" % (float(m.group(1)) / 5), text)
    text = re.sub(r"large_per_s = ([\d.]+)", lambda m: "large_per_s = %.1f" % (float(m.group(1)) * 5), text)
    text = re.sub(r"fi_max_while_search = ([\d.]+)", lambda m: "fi_max_while_search = %.1f" % (float(m.group(1)) * 5), text)
    path = os.path.join(OUT, "stress_config.toml")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    tomllib.loads(text)
    assert src
    return path


class Meter:
    """RC.status of both robots every 0.25 s, the state machine's status every 0.5 s, the simulated fine lock's rate."""

    def __init__(self, W, linked_rc_ports=()):
        self.W = W
        self.rc, self.fsm, self.lock, self.rc_link = [], [], [], []
        self.on = True
        for name in ("Navis", "Sinistra"):
            threading.Thread(target=self._ask, args=(W.rc[name].port, "RC.status", 0.25, self.rc), daemon=True).start()
        for port in linked_rc_ports:        # the same, as the panel sees it: through the 65 ms link
            threading.Thread(target=self._ask, args=(port, "RC.status", 0.5, self.rc_link), daemon=True).start()
        threading.Thread(target=self._ask, args=(W.fsm_port, "status", 0.5, self.fsm), daemon=True).start()
        threading.Thread(target=self._lock, daemon=True).start()

    def _ask(self, port, cmd, every, out):
        s = None
        while True:
            if s is None:
                s = zmq.Context.instance().socket(zmq.REQ)
                s.setsockopt(zmq.LINGER, 0)
                s.RCVTIMEO = s.SNDTIMEO = 5000
                s.connect("tcp://127.0.0.1:%d" % port)
            t = time.perf_counter()
            try:
                s.send_string(cmd)
                s.recv_string()
                if self.on:
                    out.append(time.perf_counter() - t)
            except zmq.ZMQError:
                s.close(0)
                s = None
                if self.on:
                    out.append(5.0)
            time.sleep(every)

    def _lock(self):
        while True:
            time.sleep(1.0)
            if self.on and self.W.fi.flag & 2:
                h = list(self.W.fi.hist)
                self.lock.append(len([x for x in h if time.time() - x[0] < 1.0]))

    def reset(self):
        for v in (self.rc, self.fsm, self.lock, self.rc_link):
            del v[:]

    def summary(self):
        def q(v, f):
            return round(1000 * sorted(v)[int(f * (len(v) - 1))], 1) if v else None
        return {"rc_ms": {"median": q(self.rc, 0.5), "p95": q(self.rc, 0.95), "n": len(self.rc)},
                "rc_link_ms": {"median": q(self.rc_link, 0.5), "p95": q(self.rc_link, 0.95), "n": len(self.rc_link)},
                "fsm_ms": {"median": q(self.fsm, 0.5), "p95": q(self.fsm, 0.95), "n": len(self.fsm)},
                "fine_lock_per_s": {"median": statistics.median(self.lock) if self.lock else None, "n": len(self.lock)}}


def estop_on_world(W, port_setup, trials=10):
    """The panel's emergency stop in its own process at normal priority (tests/estop_runner.py), on these robots."""
    r = subprocess.run([sys.executable, "-u", os.path.join(HERE, "estop_runner.py"), port_setup, str(W.fs_port),
                        str(W.rc["Navis"].port), str(W.rc["Sinistra"].port), str(trials)],
                       capture_output=True, text=True, timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print(r.stdout[-2000:], r.stderr[-2000:])
        return [{"stopped_s": None, "moved_after": None}]


def robot_side_first(W):
    """The simulated robots, state machine, plate solvers and search stand for other computers: they get priority on
    this laptop (HIGH_PRIORITY_CLASS), so that what the view takes from the laptop does not slow them down here more
    than it could on the robots. The panel's stop, the proxies (the laptop's side of the link) and the view keep
    normal priority, as on the laptop."""
    k = ctypes.windll.kernel32
    k.SetPriorityClass(k.GetCurrentProcess(), 0x80)
    for p in W.proc.values():
        h = k.OpenProcess(0x0200 | 0x0400, False, p.pid)
        if h:
            k.SetPriorityClass(h, 0x80)
            k.CloseHandle(h)


def start(args, name, env):
    out = open(os.path.join(OUT, "stress_%s.txt" % name), "w", encoding="utf-8")
    return subprocess.Popen([sys.executable, "-u"] + args, cwd=fakes.VIEW, env=env, stdout=out, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=5.0, help="each half")
    ap.add_argument("--soak", type=float, default=0.0, help="hours with the view open (memory)")
    a = ap.parse_args()
    W = fakes.world()
    fakes.add_pictures(W, cache=True)
    fi_old, fi_made = W.fi.handle, []

    def fi_handle(m):                                   # the fibre camera's pictures: made once, handed out in turn
        if m.split()[0] == "FI.getlatestimage" and W.fi.frames is not None:
            if len(fi_made) < 8:
                fi_made.append(fi_old(m))
            fi_made.append(fi_made.pop(0))
            return fi_made[0]
        return fi_old(m)
    W.fi.handle = fi_handle
    robot_side_first(W)
    for cam, frames in ((W.cst, 1), (W.fst, 1), (W.cm, 1), (W.fi, 0), (W.sc, 0)):
        cam.connected, cam.frames = True, frames
    W.cm.handle("CM.enableLEDs 1")
    W.fi.handle("FI.enable_tiptiltservo 2")             # the simulated fine lock runs in both halves
    W.fi.params["exptime"] = 5000.0                     # the simulated servo then runs as fast as it can (about 160 a second)
    for n in ("Navis", "Sinistra"):                     # the tilt readings jitter as on the robots (the panel's check)
        old = W.rc[n].handle

        def handle(m, old=old):
            r = old(m)
            if isinstance(r, dict) and "roll" in r:
                r["roll"] += float(np.random.normal(0, 3))
                r["pitch"] += float(np.random.normal(0, 3))
            return r
        W.rc[n].handle = handle
    P = fakes.FakePanel()
    panel_ps, pp = proxied_port_setup(W, "panel")            # the panel's emergency stop: through its own 65 ms link
    with open(panel_ps, "rb") as f:
        pst = tomllib.load(f)
    M = Meter(W, [int(pst[n]["RobotControl"]["port"]) for n in ("Navis", "Sinistra")])
    result = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "minutes_each": a.minutes}
    procs, pages = [pp], []
    try:
        # ------------------------------------------------ the view closed
        if not a.soak:
            print("view closed: %.0f min" % a.minutes, flush=True)
            time.sleep(20)
            M.reset()
            t0 = time.time()
            while time.time() - t0 < a.minutes * 60:
                time.sleep(5)
            result["closed"] = M.summary()
            result["closed_estop"] = estop_on_world(W, panel_ps)
            print("closed:", json.dumps(result["closed"]), result["closed_estop"], flush=True)
        # ------------------------------------------------ the view open, under stress
        record = os.path.join(OUT, "stress_view_commands.txt")
        if os.path.exists(record):
            os.remove(record)
        ps, vp = proxied_port_setup(W, "view", record, cache=True)
        procs.append(vp)
        cfgp = stress_config()
        sport, cport, rport = fakes.free_port(), fakes.free_port(), fakes.free_port()
        env = dict(os.environ, PYXIS_VIEW_PANEL_STATUS=P.path, PYTHONIOENCODING="utf-8", PYXIS_VIEW_CONFIG=cfgp)
        night = os.path.join(fakes.VIEW, "recordings", "night_2026-12-09")
        procs.append(start(["view_state.py", "--fake", ps, "--no-record", "--port", str(sport), "--cams-port", str(cport)], "state", env))
        procs.append(start(["view_cams.py", "--fake", ps, "--port", str(cport), "--state-port", str(sport)], "cams", env))
        procs.append(start(["view_state.py", "--replay", night, "--speed", "5", "--loop", "--no-record", "--port", str(rport)], "replay", env))
        time.sleep(8)
        viewers = []
        cams = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/cams" % cport, timeout=5).read())["cams"]
        for c in cams:                                    # every large picture open
            r = urllib.request.urlopen("http://127.0.0.1:%d/cam/%s/large" % (cport, c["name"]), timeout=10)
            viewers.append(r)

            def drain(r=r):
                try:
                    while r.read(65536):
                        pass
                except Exception:
                    pass
            threading.Thread(target=drain, daemon=True).start()
        for url in ("http://127.0.0.1:%d/" % sport, "http://127.0.0.1:%d/" % sport):
            pg = Page(url, gpu=True).__enter__()
            pages.append(pg)
        time.sleep(20)
        M.reset()
        t0 = time.time()
        if not a.soak:
            print("view open, under stress: %.0f min" % a.minutes, flush=True)
            while time.time() - t0 < a.minutes * 60:
                time.sleep(5)
            result["open"] = M.summary()
            result["open_estop"] = estop_on_world(W, panel_ps)
            print("open:", json.dumps(result["open"]), result["open_estop"], flush=True)
        else:
            mem = []
            t_end = t0 + a.soak * 3600
            while time.time() < t_end:
                row = {"t_min": round((time.time() - t0) / 60, 1)}
                for name, p in zip(("state", "cams", "replay"), procs[2:]):
                    row[name] = memory_mb(p.pid)
                    row[name + "_alive"] = p.poll() is None
                for i, pg in enumerate(pages):
                    try:
                        m = {x["name"]: x["value"] for x in pg.call("Performance.getMetrics")["metrics"]}
                        row["page%d_js_mb" % i] = round(m.get("JSHeapUsedSize", 0) / 1e6, 1)
                    except Exception:
                        row["page%d_js_mb" % i] = None
                row.update(M.summary())
                mem.append(row)
                with open(os.path.join(OUT, "stress_soak.json"), "w", encoding="utf-8") as f:
                    json.dump(mem, f, indent=1)
                print(json.dumps(row), flush=True)
                time.sleep(60)
            result["soak"] = mem
        # what the view sent
        seen = [line.rstrip("\n").split(" ", 2)[2] for line in open(record, encoding="utf-8") if line.count(" ") >= 2]
        bad = sorted({m for m in seen if not (links.STATE_COMMANDS.match(m) or links.CAMERA_COMMANDS.match(m))})
        result["view_commands"] = {"sent": len(seen), "kinds": sorted({m.split(" ")[0] for m in seen}), "not_on_the_lists": bad}
        print("view sent %d commands; not on the lists: %s" % (len(seen), bad or "none"), flush=True)
        for pg in pages:
            try:
                fps = pg.eval("new Promise(r => { let n = 0; const t0 = performance.now(); "
                              "function f() { n++; if (performance.now() - t0 < 3000) requestAnimationFrame(f); else r(n / 3); } "
                              "requestAnimationFrame(f); })")
                result.setdefault("headless_fps", []).append(round(fps, 1))
            except Exception as e:
                result.setdefault("headless_fps", []).append(repr(e))
    finally:
        for pg in pages:
            try:
                pg.__exit__(None, None, None)
            except Exception:
                pass
        for p in procs:
            p.kill()
        W.stop()
        path = os.path.join(OUT, "stress_%s.json" % time.strftime("%Y%m%d_%H%M"))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, ensure_ascii=False)
        print("written", path)
    if not a.soak and "open" in result:
        c, o = result["closed"], result["open"]
        verdict = []
        for k in ("rc_ms", "rc_link_ms", "fsm_ms"):
            for q in ("median", "p95"):
                if c[k][q] and o[k][q]:
                    verdict.append(("%s %s %.1f -> %.1f ms" % (k, q, c[k][q], o[k][q]), o[k][q] <= c[k][q] * 1.10))
        ce = [x["stopped_s"] for x in result["closed_estop"]]
        oe = [x["stopped_s"] for x in result["open_estop"]]
        if None not in ce + oe:
            def p90(v):
                return sorted(v)[int(0.9 * (len(v) - 1))]
            for what, f in (("median", statistics.median), ("mean", statistics.mean), ("90th percentile", p90)):
                verdict.append(("emergency stop to confirmed stop, %s of %d: closed %.2f s, open %.2f s" % (what, len(ce), f(ce), f(oe)),
                                f(oe) - f(ce) <= 0.2))
        else:
            verdict.append(("emergency stop confirmed every time: closed %s, open %s" % (ce, oe), False))
        verdict.append(("no movement after the stop", all(x["moved_after"] is not None and x["moved_after"] < 1
                                                          for x in result["closed_estop"] + result["open_estop"])))
        lc, lo = c["fine_lock_per_s"]["median"], o["fine_lock_per_s"]["median"]
        if lc and lo:
            verdict.append(("simulated fine lock %.0f -> %.0f a second" % (lc, lo), lo >= lc * 0.95))
        verdict.append(("every command the view sent is on its lists", not result["view_commands"]["not_on_the_lists"]))
        print()
        for text, good in verdict:
            print(("PASS  " if good else "FAIL  ") + text)


if __name__ == "__main__":
    main()
