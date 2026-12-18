"""The command program of the 3-D view (plan 10): the only part of the view that can make robots move. It knows two
actions, nothing else:

    POST /track   {"token", "ra", "dec", "name"}   start  tools/night/autopilot.py run --target RA,DEC --name NAME --go
                                                   (aggressive-optimisation branch: the whole chain from the star to its
                                                   light in the fibre, by itself; it waits for a person only to bring the
                                                   deputy where its LEDs are seen, and lets go of a robot somebody moves)
    POST /stop    {"token"}                        end that program and run  autopilot.py stop  (a normal stop, not the
                                                   emergency stop)
    POST /status  {"token"}                        what it is doing: the autopilot's own state (stages, what it waits for,
                                                   what a person has to do), and the last lines of its log

It sends no robot command itself. Before starting, the state program's checks are made again (GET /api/check of
view_state.py) and must all pass; allow_tracking in the config must be true (live; false by default: Shan switches it
on). One action at a time: a second Track while one is being prepared or runs is refused; Stop pressed while a Track
is being prepared (for instance while the old star is being stopped) means it is not started; if the old star's stop
cannot confirm that the robots stand, nothing new is started. Just before starting, with the action still held, the
emergency stop is read again: pressed since the request came in (even if already finished) means not started.
autopilot.py runs under track_guard.py, outside the launcher's job (closing the window does not end a run
halfway); the guard reads the panel itself and ends it on an emergency stop; this program, started again, finds the
guard by logs/view_command_run.json (a simulated Pyxis: a file of its own, links.run_file). Every 0.2 s this program also reads the panel's status file itself: an emergency
stop ends the run at once (that alone does not stop the robots: the panel's emergency stop does). Requests must carry
the token given at start (environment PYXIS_VIEW_TOKEN, also in the page) and come from the page's own origin; only
127.0.0.1. Every request, check and result goes into logs/view_command_<date>.log; the run's output into
logs/track_<time>.txt; the autopilot's state into logs/autopilot_<run file>.

    python view_command.py                    the robots (refuses everything unless allow_tracking = true)
    python view_command.py --fake PORT_SETUP  the simulated robots of the tests (PYXIS_NIGHT_OVERRIDE must point every
                                              server at 127.0.0.1; never in a replay)
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import links  # noqa: E402
import procs  # noqa: E402

ESTOP_ACTIVE = ("stopping", "holding", "failed")


class Command:
    def __init__(self, args):
        self.args = args
        self.cfg = links.load_config(args.config)
        self.token = os.environ.get("PYXIS_VIEW_TOKEN", "")
        if len(self.token) < 16:
            raise SystemExit("PYXIS_VIEW_TOKEN is missing or too short: start the view with start_view.py")
        ports = self.cfg.get("ports", {})
        self.state_port = int(args.state_port or ports.get("state", 8770))
        self.origin = "http://127.0.0.1:%d" % self.state_port
        self.fake = bool(args.fake)
        if self.fake:
            o = json.loads(os.environ.get("PYXIS_NIGHT_OVERRIDE") or "{}")
            ips = {v.get("ip") for v in o.values() if isinstance(v, dict) and "ip" in v}
            if not o or ips != {"127.0.0.1"}:
                raise SystemExit("--fake: PYXIS_NIGHT_OVERRIDE must point every server at 127.0.0.1")
        self.repo = self.cfg["pyxis_repo"]
        self.tool = os.path.join(self.repo, "tools", "night", "autopilot.py")
        if self.fake and os.environ.get("PYXIS_VIEW_TOOL"):            # tests only: a stand-in for autopilot.py
            self.tool = os.environ["PYXIS_VIEW_TOOL"]
        self.python = self.cfg.get("python") or sys.executable
        if not os.path.exists(self.python):
            self.python = sys.executable
        self.panel_path = os.environ.get("PYXIS_VIEW_PANEL_STATUS") or self.cfg.get("panel_status")
        self.logs = os.path.join(HERE, "logs")
        os.makedirs(self.logs, exist_ok=True)
        self.lock = threading.Lock()         # guards self.child and self.run
        self.action = threading.Lock()       # one action at a time: a track being prepared, or a stop
        self.cancel = threading.Event()      # set by Stop and by an emergency stop: a track being prepared is not started
        self.preparing = None                # what a track being prepared is doing now
        self.child = None                    # the track_guard.py of the run (Popen, or procs.Running when found again)
        self.run = None                      # {"star", "started", "log", "exit", "why"}
        self.state_path = os.path.join(self.logs, links.run_file(args.fake))
        self.ap_path = os.path.join(self.logs, "autopilot_" + links.run_file(args.fake))   # the autopilot's own state
        self.last_pressed = self._estop()[0]
        self._find_earlier_run()
        threading.Thread(target=self._watch_estop, daemon=True, name="estop watch").start()

    # ------------------------------------------------------------------ the log
    def log(self, text):
        line = "%s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
        print(line, flush=True)
        with open(os.path.join(self.logs, "view_command_%s.log" % time.strftime("%Y-%m-%d")), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    # ------------------------------------------------------------------ a run started before this program (re)started
    def _read_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _find_earlier_run(self):
        """The guard of a run an earlier start of this program began is found by its pid and creation time (the state
        file the guard writes), so that Stop, status and the emergency stop reach it again."""
        st = self._read_state()
        if not st or st.get("exit") is not None or st.get("ended") or not st.get("guard_pid"):
            return
        try:
            child = procs.Running(st["guard_pid"], st.get("guard_created") or 0)
        except (ProcessLookupError, OSError, TypeError):
            return
        if child.poll() is not None:
            return
        self.child = child
        self.run = {"star": st.get("star"), "started": st.get("started"), "log": st.get("log"), "exit": None, "why": ""}
        self.log("found the tracking run started before this program started (guard pid %d)" % child.pid)
        threading.Thread(target=self._wait, args=(child,), daemon=True).start()

    # ------------------------------------------------------------------ the emergency stop, read directly
    def _estop(self):
        """(when the last emergency stop was pressed, as the panel writes it, or None; is it at work; panel file fresh)"""
        try:
            text, mtime = links.read_shared(self.panel_path)
            d = json.loads(text) if text.strip() else {}
        except Exception:
            return None, False, False
        e = d.get("estop")
        fresh = time.time() - mtime < 3.0
        if not e:
            return None, False, fresh
        return str(e.get("pressed")), str(e.get("result", "")) in ESTOP_ACTIVE, fresh

    def _watch_estop(self):
        while True:
            pressed, active, _ = self._estop()
            if active or (pressed is not None and pressed != self.last_pressed):
                self.cancel.set()                 # a track being prepared is not started
                with self.lock:
                    child = self.child
                if child is not None and child.poll() is None:
                    child.kill()                  # the guard; autopilot.py ends with it (its job)
                    self.log("EMERGENCY STOP seen in the panel's status file: ended the tracking run (guard pid %d)" % child.pid)
                    if self.run:
                        self.run["why"] = "ended by the emergency stop"
            if pressed is not None:
                self.last_pressed = pressed
            time.sleep(0.2)

    # ------------------------------------------------------------------ the two actions
    def checks(self, ra, dec, name):
        url = "%s/api/check?%s" % (self.origin, urllib.parse.urlencode({"ra": ra, "dec": dec, "name": name}))
        return json.loads(urllib.request.urlopen(url, timeout=5).read())

    def busy(self):
        with self.lock:
            # a run counts as running until its end is recorded (exit and why), not only until its process is gone:
            # otherwise a status asked in between says 'not running' with no exit
            return self.preparing is not None or (self.child is not None and (
                self.child.poll() is None or (self.run is not None and not self.run.get("done"))))

    def _env(self):
        return dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

    def track(self, ra, dec, name):
        if not self.fake and not self.cfg.get("allow_tracking", False):
            return False, "Tracking from this window is off (allow_tracking = false in view3d_config.toml)"
        if not self.action.acquire(blocking=False):
            return False, "Another command from this window is still running"
        try:
            with self.lock:
                if self.child is not None and self.child.poll() is None:
                    return False, "Another command from this window is still running"
                self.preparing = {"star": {"ra": ra, "dec": dec, "name": name}, "phase": "checking"}
            self.cancel.clear()
            pressed0, active, fresh = self._estop()      # the last press as the request came in
            if active or not fresh:
                return False, "Emergency stop pressed" if active else "The panel is not running"
            try:
                c = self.checks(ra, dec, name)
            except Exception as ex:
                return False, "The state program does not answer the checks (%s)" % ex
            want = "test" if self.fake else "live"
            if c.get("mode") != want:
                return False, "The state program runs in %s mode, not %s" % (c.get("mode"), want)
            bad = [k["text"] for k in c.get("checks", []) if k.get("blocking") and not k.get("ok")]
            self.log("track %s (RA %.5f, Dec %.5f): checks %s" % (name, ra, dec, "all pass" if c.get("allowed") and not bad else "; ".join(bad) or "not allowed"))
            if not c.get("allowed") or bad:
                return False, "Not allowed: " + ("; ".join(bad) or c.get("why", ""))
            path = os.path.join(self.logs, "track_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
            with open(path, "w", encoding="utf-8") as out:
                if c.get("switch"):
                    # the robots track another star: stop that first (the autopilot sets the target only while nothing tracks);
                    # if that cannot be confirmed, nothing new is started
                    self.preparing["phase"] = "stopping the old star"
                    out.write("== autopilot.py stop (switching from another star) ==\n")
                    out.flush()
                    r = subprocess.run([self.python, "-u", self.tool, "stop"], stdout=out, stderr=subprocess.STDOUT, env=self._env(),
                                       timeout=120, creationflags=procs.NO_WINDOW)
                    self.log("switching stars: autopilot.py stop ended with %s" % r.returncode)
                    if r.returncode != 0:
                        return False, "The old star's stop could not confirm that the robots stand: nothing new started"
            # the last look, with this action still held: Stop or an emergency stop since the request came in
            pressed1, active1, fresh1 = self._estop()
            t_look = time.time()
            while not fresh1 and not active1 and pressed1 == pressed0 and not self.cancel.is_set() and time.time() - t_look < 3.0:
                # the panel's file a little late (a busy computer): give it up to 3 s more before refusing
                time.sleep(0.2)
                pressed1, active1, fresh1 = self._estop()
            if self.cancel.is_set() or active1 or not fresh1 or pressed1 != pressed0:
                why = ("stopped from the window" if not (active1 or pressed1 != pressed0) else "emergency stop pressed") \
                    if fresh1 else "the panel stopped running"
                self.log("track %s not started: %s while it was being prepared" % (name, why))
                return False, "Not started: %s while it was being prepared" % why
            try:
                os.remove(self.ap_path)          # the state of an earlier run must not be shown for this one
            except OSError:
                pass
            cmd = [self.python, "-u", self.tool, "run", "--target", "%.6f,%.6f" % (ra, dec), "--name", name, "--go",
                   "--status", self.ap_path]
            with open(path, "a", encoding="utf-8") as out:
                out.write("== %s ==\n" % " ".join(cmd))
            star = {"ra": ra, "dec": dec, "name": name}
            guard = [self.python, "-u", os.path.join(HERE, "track_guard.py"), "--panel", self.panel_path,
                     "--estop-seen", json.dumps(pressed0), "--state", self.state_path, "--out", path, "--star", json.dumps(star), "--"] + cmd
            if os.path.exists(self.state_path):
                os.remove(self.state_path)
            with self.lock:
                # outside the launcher's job: closing the window does not end the run halfway
                self.child = procs.popen(guard, breakaway=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self._env(),
                                         cwd=HERE)
                self.run = {"star": star, "started": time.time(), "log": path, "exit": None, "why": ""}
            # the state file at once (the guard fills it in a moment later): a restart of this program finds the run
            try:
                fd = os.open(self.state_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"guard_pid": self.child.pid, "guard_created": procs.created(self.child.pid), "star": star,
                               "log": path, "started": self.run["started"], "exit": None, "why": ""}, f)
            except OSError:
                pass                              # the guard was quicker: its own state file is there
            self.log("started autopilot.py under its guard (pid %d), output in %s" % (self.child.pid, path))
            threading.Thread(target=self._wait, args=(self.child,), daemon=True).start()
            return True, "Started"
        finally:
            with self.lock:
                self.preparing = None
            self.action.release()

    def _wait(self, child):
        child.wait()
        st = self._read_state() or {}
        with self.lock:
            if self.run is not None and self.child is child:
                self.run["exit"] = st.get("exit") if st.get("guard_pid") == child.pid else child.returncode
                if st.get("why") and not self.run["why"]:
                    self.run["why"] = st["why"]
                self.run["done"] = True
        self.log("tracking run (guard pid %d) ended: exit %s %s" % (child.pid, (self.run or {}).get("exit"), st.get("why", "")))

    def stop(self):
        self.cancel.set()                         # a track being prepared now is not started
        with self.lock:
            child = self.child
        if child is not None and child.poll() is None:
            child.kill()
            self.log("stop: ended the tracking run (guard pid %d)" % child.pid)
            if self.run is not None:
                self.run["why"] = "stopped from the window"
        got = self.action.acquire(timeout=150)    # after a track being prepared has given up
        with self.lock:                           # one started in the very moment Stop came in: ended too
            child = self.child
        if child is not None and child.poll() is None:
            child.kill()
            self.log("stop: ended the tracking run (guard pid %d), started while Stop came in" % child.pid)
            if self.run is not None:
                self.run["why"] = "stopped from the window"
        try:
            path = (self.run or {}).get("log") or os.path.join(self.logs, "track_stop_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
            with open(path, "a", encoding="utf-8") as out:
                out.write("\n== autopilot.py stop (Stop button) ==\n")
                out.flush()
                r = subprocess.run([self.python, "-u", self.tool, "stop"], stdout=out, stderr=subprocess.STDOUT, env=self._env(),
                                   timeout=120, creationflags=procs.NO_WINDOW)
        finally:
            if got:
                self.action.release()
        self.log("stop: autopilot.py stop ended with %s" % r.returncode)
        return r.returncode == 0, "Stopped" if r.returncode == 0 else "autopilot.py stop could not confirm every robot stands: look"

    def status(self):
        with self.lock:
            run = dict(self.run) if self.run else None
            prep = dict(self.preparing) if self.preparing else None
        last = []
        if run and run.get("log") and os.path.exists(run["log"]):
            with open(run["log"], encoding="utf-8", errors="replace") as f:
                last = f.read().splitlines()[-6:]
        return {"running": self.busy(), "preparing": prep and prep["phase"], "star": (prep or run or {}).get("star"),
                "started": run and run["started"], "exit": run and run["exit"], "why": run and run["why"], "last": last,
                "mode": "test" if self.fake else "live", "allow_tracking": self.fake or bool(self.cfg.get("allow_tracking", False)),
                "autopilot": self.autopilot(run)}

    def autopilot(self, run):
        """The autopilot's own state (autopilot.py --status), if it belongs to this run: stages, what it does, what a
        person has to do. None before it has written it, or when it is older than the run."""
        if not run:
            return None
        try:
            with open(self.ap_path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return None
        if d.get("started", 0) < (run.get("started") or 0) - 5:
            return None
        d["age_s"] = round(time.time() - d.get("t", 0), 1)
        d["events"] = d.get("events", [])[-8:]
        return d


def make_app(cmd):
    def reply(d, status=200):
        r = web.json_response(d, status=status)
        r.headers["Access-Control-Allow-Origin"] = cmd.origin
        r.headers["Cache-Control"] = "no-store"
        return r

    async def guard(request):
        if request.remote not in ("127.0.0.1", "::1"):
            raise web.HTTPForbidden()
        if request.headers.get("Origin") != cmd.origin:
            cmd.log("refused a request from origin %r" % request.headers.get("Origin"))
            return None, reply({"ok": False, "message": "wrong origin"}, 403)
        try:
            body = json.loads(await request.text())
        except ValueError:
            return None, reply({"ok": False, "message": "bad request"}, 400)
        if body.get("token") != cmd.token:
            cmd.log("refused a request with a wrong token")
            return None, reply({"ok": False, "message": "wrong token"}, 403)
        return body, None

    async def track(request):
        body, bad = await guard(request)
        if bad:
            return bad
        try:
            ra, dec = float(body["ra"]), float(body["dec"])
            name = str(body.get("name") or "")[:60]
        except (KeyError, TypeError, ValueError):
            return reply({"ok": False, "message": "bad star"}, 400)
        import asyncio
        ok, msg = await asyncio.get_running_loop().run_in_executor(None, cmd.track, ra, dec, name)
        if not ok:
            cmd.log("track refused: " + msg)
        return reply({"ok": ok, "message": msg})

    async def stop(request):
        body, bad = await guard(request)
        if bad:
            return bad
        import asyncio
        ok, msg = await asyncio.get_running_loop().run_in_executor(None, cmd.stop)
        return reply({"ok": ok, "message": msg})

    async def status(request):
        body, bad = await guard(request)
        if bad:
            return bad
        return reply(cmd.status())

    a = web.Application()
    a.router.add_post("/track", track)
    a.router.add_post("/stop", stop)
    a.router.add_post("/status", status)
    return a


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--config")
    p.add_argument("--fake", metavar="PORT_SETUP")
    p.add_argument("--port", type=int)
    p.add_argument("--state-port", type=int)
    args = p.parse_args(argv)
    cmd = Command(args)
    port = args.port or int(cmd.cfg.get("ports", {}).get("command", 8772))
    cmd.log("command program started (%s), http://127.0.0.1:%d" % ("SIMULATED robots" if cmd.fake else "the robots", port))
    web.run_app(make_app(cmd), host="127.0.0.1", port=port, print=None, access_log=None)


if __name__ == "__main__":
    main()
