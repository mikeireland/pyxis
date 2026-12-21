"""The X, Y, Z jog of the command program (2026-12-20), on the simulated robots only (sim/world.py, all on 127.0.0.1):
view_command.py --fake with the state program and a fake panel, no page; the requests are made here as the page
makes them, and every command the simulated robot controls get is noted.

    python tests/test_jog_command.py        (about 12 minutes)

  refusals     a wrong token or origin; Navis, an axis that is not X/Y/Z, speed 7, dir 0 (400 'bad jog'); a robot
               whose control loop is idle; the panel not running; an emergency stop: nothing reaches the robot
  switch       a live command program (not --fake) starts with the jog switch off and refuses before it asks any
               robot anything (2026-12-21: switched in the window; tests/test_switches.py switches it)
  translate    not tracking: RC.translate there, the GUI's two commands back, and about speed x time moved
  keep-alive   no keep-alive from the page: zero within hold_timeout_s + 0.5 s; held longer than max_hold_s: zero
  released     let go before the press arrives: the press never begins
  two          a second jog while one goes on is refused; the first goes on
  Z            no further up from 40 mm (refused, and stopped on the way from 38 mm); never faster than 3 mm/s
  estop        the panel's emergency stop ends a jog
  track        tracking (run --go --to track): RC.track there and back, ROBOT_TRACK / ST_SLEW_CLOSE all the time
  others       somebody else's RC.stop, or a lift, ends the jog and nothing sets the robot tracking again
  turning      levelling or turning to the star: refused
  Stop         Stop pressed during a jog: the zero first, then the stop; no RC.track after the first RC.stop
  chain        star_to_fibre.py run --to align with Sinistra just out of the camera's view: the run waits; a jog
               held until its LEDs are seen moves it in; the run goes on by itself to the end of the alignment
  alignment    refused while its pupil alignment or a move to a distance runs; not refused for a state program
               that does not answer
  closing      SIGTERM to the command program during a jog: the zero is sent before it ends (not on Windows,
               where terminate() kills it outright: start_view.py sends /jog_stop first there)
"""
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
TOOL = os.path.join(os.path.dirname(fakes.VIEW), "night", "star_to_fibre.py")
MOVES = ("RC.track", "RC.translate", "RC.stop", "RC.start", "RC.set_st")
fails = []


def ok(cond, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if cond else "FAIL", what), flush=True)
    if not cond:
        fails.append(what)


class Cmd(object):
    """A view_command.py and how to talk to it as the page does."""

    def __init__(self, W, sport, panel, fake=True, env_extra=None, name="jog", port=None, token=None):
        self.port, self.token, self.origin = port or fakes.free_port(), token or secrets.token_hex(16), "http://127.0.0.1:%d" % sport
        env = dict(W.env() if fake else os.environ, PYXIS_VIEW_TOKEN=self.token, PYXIS_VIEW_PANEL_STATUS=panel,
                   PYTHONIOENCODING="utf-8", **(env_extra or {}))
        args = [sys.executable, "-u", os.path.join(fakes.VIEW, "view_command.py"), "--port", str(self.port), "--state-port", str(sport)]
        if fake:
            args += ["--fake", W.port_setup]
        self.out = os.path.join(OUT, "view_command_%s.txt" % name)
        self.p = subprocess.Popen(args, cwd=fakes.VIEW, env=env, stdout=open(self.out, "w", encoding="utf-8"),
                                  stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        end = time.time() + 20
        while time.time() < end:
            try:
                self.post("status", {})
                return
            except Exception:
                time.sleep(0.3)
        raise RuntimeError("view_command.py did not start, see %s" % self.out)

    def post(self, what, body, origin=None, token=None):
        """(HTTP status, answer)"""
        data = json.dumps(dict(body, token=self.token if token is None else token)).encode()
        req = urllib.request.Request("http://127.0.0.1:%d/%s" % (self.port, what), data=data, method="POST",
                                     headers={"Content-Type": "text/plain", "Origin": origin or self.origin})
        try:
            with urllib.request.urlopen(req, timeout=150) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def jog(self, axis="y", d=1, speed=3.0, robot="Sinistra", jid=None):
        jid = jid or uuid.uuid4().hex
        code, r = self.post("jog", {"id": jid, "robot": robot, "axis": axis, "dir": d, "speed": speed})
        return jid, code, r

    def hold(self, seconds, axis="y", d=1, speed=3.0, robot="Sinistra", until=None):
        """Press, keep it going every 0.2 s for `seconds` (or until until() is true), let go. (first answer, last
        keep-alive answer, release answer, seconds held)"""
        jid, code, first = self.jog(axis, d, speed, robot)
        t0, keep = time.time(), None
        if first.get("ok"):
            while time.time() - t0 < seconds and not (until and until()):
                time.sleep(0.2)
                _, keep = self.post("jog", {"id": jid, "robot": robot, "axis": axis, "dir": d, "speed": speed})
                if not keep.get("ok"):
                    break
        held = time.time() - t0
        _, rel = self.post("jog_stop", {"id": jid})
        return first, keep, rel, held

    def status(self):
        return self.post("status", {})[1]

    def kill(self):
        self.p.kill()
        self.p.wait()


def moves(rc, t0, t1=None):
    """The commands that move or stop the robot it got between t0 and t1."""
    return [m for t, m in list(rc.seen) if t >= t0 and (t1 is None or t <= t1) and m.split()[0] in MOVES]


def wait_for(what, timeout, every=0.1):
    end = time.time() + timeout
    while time.time() < end:
        r = what()
        if r:
            return r
        time.sleep(every)
    return what()


def tool(W, *a, timeout=900):
    p = subprocess.run([sys.executable, "-u", TOOL] + [str(v) for v in a], env=W.env(), capture_output=True, text=True,
                       encoding="utf-8", timeout=timeout)
    return p.returncode, p.stdout + p.stderr


def standing_translate(W):
    """Both robots' control loops on and in ROBOT_TRANSLATE, not tracking (as after star_to_fibre.py's robots step)."""
    for rc in W.rc.values():
        if not rc.on:
            rc.handle("RC.start")
        rc.handle("RC.stop")
        rc.handle("RC.set_st 0")


def tracking_by_hand(rc):
    """Back in ROBOT_TRACK, ST_SLEW_CLOSE (as test_jog.py): enough for the jog, which only looks at the two states."""
    rc.handle("RC.track 1,0,0,0,0,0,0,0")
    rc.handle("RC.set_st 3")


def frame_says(sport, what):
    try:
        return what(fakes.frame(sport))
    except Exception:
        return None


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    s, nav = W.rc["Sinistra"], W.rc["Navis"]
    sport = fakes.free_port()
    token = secrets.token_hex(16)
    st_args = ["--fake", W.port_setup, "--no-record"]
    st = fakes.start_state(st_args, sport, {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    C = Cmd(W, sport, P.path)
    others = []
    try:
        standing_translate(W)
        time.sleep(2)
        stat = C.status()
        j = stat.get("jog") or {}
        ok(j.get("allowed") and j.get("robots") == ["Sinistra"] and j.get("speeds") == [1.0, 3.0, 5.0] and j.get("default") == 3.0
           and j.get("z_max") == 3.0 and j.get("live") is None, "/status has the jog: %s" % {k: j.get(k) for k in ("allowed", "robots", "speeds", "default", "z_max")})
        ok(stat.get("stop_robots") == ["Navis", "Sinistra"], "and who can be stopped alone: %s" % stat.get("stop_robots"))

        # ------------------------------------------------------------ refusals: nothing reaches the robot
        t0 = time.time()
        jid = uuid.uuid4().hex
        body = {"id": jid, "robot": "Sinistra", "axis": "y", "dir": 1, "speed": 3.0}
        code, r = C.post("jog", body, token="x" * 32)
        ok(code == 403 and r["message"] == "wrong token", "a wrong token: %s %s" % (code, r["message"]))
        code, r = C.post("jog", body, origin="http://evil.example")
        ok(code == 403 and r["message"] == "wrong origin", "a wrong origin: %s %s" % (code, r["message"]))
        for change, what in (({"robot": "Navis"}, "Navis"), ({"axis": "w"}, "axis w"), ({"axis": "yaw"}, "axis yaw"),
                             ({"speed": 7.0}, "speed 7"), ({"speed": 2.0}, "speed 2 (not in the list)"), ({"dir": 0}, "dir 0"),
                             ({"dir": 5}, "dir 5"), ({"robot": "Dextra"}, "Dextra (in repair)"), ({"id": 5}, "no id")):
            code, r = C.post("jog", dict(body, **change))
            ok(code == 400 and r["message"] == "bad jog", "%s: %s %s" % (what, code, r["message"]))
        s.handle("RC.start")                       # control loop idle (ROBOT_IDLE)
        _, code, r = C.jog()
        ok(code == 200 and not r["ok"] and r["message"] == "Sinistra's control loop is idle: Track starts it", "ROBOT_IDLE: %s" % r["message"])
        s.handle("RC.stop")
        P.running = False
        time.sleep(4)
        _, code, r = C.jog()
        ok(not r["ok"] and r["message"] == "The panel is not running", "panel not running: %s" % r["message"])
        P.running = True
        P.press("stopping")
        time.sleep(1.5)
        _, code, r = C.jog()
        ok(not r["ok"] and r["message"] == "Emergency stop pressed", "emergency stop at work: %s" % r["message"])
        P.estop = None
        time.sleep(1.5)
        got = moves(s, t0)
        ok(got == [], "the robot got nothing from the refused jogs %s" % got)

        # ------------------------------------------------------------ live, the jog switch off: refused before asking
        import world as wmod

        class Seen(wmod.Server):
            def handle(self, m):
                return {"error": "_Map_base::at"}
        rec = Seen()
        with open(W.port_setup, encoding="utf-8") as f:
            text = f.read()
        assert text.count('"%d"' % s.port) == 1
        ps2 = os.path.join(tempfile.mkdtemp(prefix="pyxis_jog_live_"), "port_setup.toml")
        with open(ps2, "w", encoding="utf-8") as f:
            f.write(text.replace('"%d"' % s.port, '"%d"' % rec.port))
        L = Cmd(W, sport, P.path, fake=False, env_extra={"PYXIS_VIEW_PORT_SETUP": ps2}, name="jog_live")
        others.append(L)
        jl = L.status().get("jog") or {}
        ok(jl.get("allowed") is False and jl.get("why_off") == "Jog from this window is off: switch it on in the Robots panel", "live, the jog switch off: /status says why (%s)" % jl.get("why_off"))
        _, code, r = L.jog()
        time.sleep(1.0)
        ok(not r["ok"] and r["message"] == "Jog from this window is off: switch it on in the Robots panel" and not rec.seen,
           "live, the jog switch off: refused, and its robot control got nothing at all (%d requests): %s" % (len(rec.seen), r["message"]))
        _, code, r = L.jog(speed=7.0)
        ok(not r["ok"] and r["message"] == "Jog from this window is off: switch it on in the Robots panel" and not rec.seen, "also with wrong values: the switch first")
        code, r = L.post("stop", {"robot": "Dextra"})
        ok(code == 400 and r["message"] == "bad robot", "Stop of a robot that is not in the run: 400 %s" % r["message"])
        L.kill()
        rec.quit = True

        # ------------------------------------------------------------ not tracking: RC.translate
        t0, y0 = time.time(), s.y_mm
        first, keep, rel, held = C.hold(2.0, "y", 1, 3.0)
        time.sleep(0.5)
        got = moves(s, t0)
        moved = s.y_mm - y0
        ok(first.get("ok") and first.get("how") == "translate" and keep and keep.get("ok"), "Y+ 3 mm/s, not tracking: %s" % first)
        ok(got == ["RC.translate 1,0,3.0,0,0,0,0,0", "RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"],
           "RC.translate there, the GUI's two commands back: %s" % got)
        ok(abs(moved - 3.0 * held) < 0.25 * 3.0 * held, "moved %.2f mm in %.2f s (3 mm/s: %.2f)" % (moved, held, 3.0 * held))
        ok(not s.moving() and s.state == 2, "standing after it")
        ok((C.status()["jog"]["last"] or {}).get("why") == "Released", "/status: the last one ended: Released")
        t0, x0 = time.time(), s.movement()["x"]
        C.hold(1.0, "x", -1, 1.0)
        time.sleep(0.3)
        got = moves(s, t0)
        ok(got[:1] == ["RC.translate 1,-1.0,0,0,0,0,0,0"] and s.movement()["x"] < x0 - 0.5, "X- 1 mm/s: %s, %.2f mm" % (got[:1], s.movement()["x"] - x0))

        # ------------------------------------------------------------ keep-alive and the longest press
        t0, y0 = time.time(), s.y_mm
        jid, code, r = C.jog("y", -1, 5.0)
        began = wait_for(s.moving, 1, 0.01)
        t_end = wait_for(lambda: not s.moving() and time.time(), 5, 0.02)
        after = t_end - t0 if (t_end and began) else None
        last = C.status()["jog"]["last"] or {}
        ok(r.get("ok") and after is not None and after < 1.0 + 0.5, "no keep-alive: standing %.2f s after the press" % (after or -1))
        ok(abs(s.y_mm - y0) < 5.0 * 1.6, "moved %.2f mm at most (5 mm/s)" % abs(s.y_mm - y0))
        ok("no keep-alive from the page for 1 s" == last.get("why"), "the reason: %s" % last.get("why"))
        _, keep = C.post("jog", {"id": jid, "robot": "Sinistra", "axis": "y", "dir": -1, "speed": 5.0})
        ok(not keep["ok"] and keep["message"] == "no keep-alive from the page for 1 s", "a late keep-alive gets the reason: %s" % keep["message"])
        cfg2 = os.path.join(tempfile.mkdtemp(prefix="pyxis_jog_cfg_"), "view3d_config.toml")
        with open(os.path.join(fakes.VIEW, "view3d_config.toml"), encoding="utf-8") as f:
            text = f.read()
        assert text.count("max_hold_s = 20.0") == 1
        with open(cfg2, "w", encoding="utf-8") as f:
            f.write(text.replace("max_hold_s = 20.0", "max_hold_s = 2.0"))
        C2 = Cmd(W, sport, P.path, env_extra={"PYXIS_VIEW_CONFIG": cfg2}, name="jog_maxhold")
        others.append(C2)
        t0 = time.time()
        first, keep, rel, held = C2.hold(5.0, "y", 1, 1.0)
        ok(first.get("ok") and keep and not keep["ok"] and keep["message"] == "held for 2 s: press again" and 1.9 < held < 3.0,
           "max_hold_s = 2: ended after %.1f s held: %s" % (held, keep and keep["message"]))
        ok(not s.moving(), "and standing")
        C2.kill()

        # ------------------------------------------------------------ let go before the press arrives; two at once
        t0 = time.time()
        jid = uuid.uuid4().hex
        C.post("jog_stop", {"id": jid})
        _, _, r = C.jog(jid=jid)
        time.sleep(0.5)
        ok(not r["ok"] and r["message"] == "Released" and moves(s, t0) == [], "released first: the press never begins (%s, %s)" % (r["message"], moves(s, t0)))
        a, code, r = C.jog("y", 1, 1.0)
        b, code, r2 = C.jog("y", -1, 1.0)
        ok(r["ok"] and not r2["ok"] and r2["message"] == "Another jog is still on", "a second jog while one goes on: %s" % r2["message"])
        _, k = C.post("jog", {"id": a, "robot": "Sinistra", "axis": "y", "dir": 1, "speed": 1.0})
        ok(k["ok"] and wait_for(s.moving, 1, 0.01) and C.status()["jog"]["live"]["id"] == a, "the first goes on")
        C.post("jog_stop", {"id": a})
        time.sleep(0.3)
        ok(not s.moving(), "let go: standing")

        # ------------------------------------------------------------ Z
        s.set_height(40.0)
        t0 = time.time()
        _, code, r = C.jog("z", 1, 1.0)
        ok(not r["ok"] and r["message"] == "Sinistra is at the top (40 mm)" and moves(s, t0) == [], "at 40 mm, Z up: %s" % r["message"])
        first, keep, rel, held = C.hold(0.6, "z", -1, 5.0)
        got = moves(s, t0)
        ok(first.get("ok") and got[:1] == ["RC.translate 1,0,0,-3.0,0,0,0,0"], "Z down allowed, and at 3 mm/s even when 5 is asked: %s" % got[:1])
        s.set_height(38.0)
        t0 = time.time()
        first, keep, rel, held = C.hold(5.0, "z", 1, 3.0)
        top = -s.movement()["z"]
        ok(first.get("ok") and keep and not keep["ok"] and keep["message"] == "Sinistra is at the top (40 mm)" and 40.0 <= top < 42.0 and held < 2.5,
           "from 38 mm up: stopped at %.2f mm after %.1f s (%s)" % (top, held, keep and keep["message"]))
        ok(moves(s, t0)[-2:] == ["RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"], "with the GUI's zero")
        s.set_height(10.0)

        # ------------------------------------------------------------ the emergency stop
        jid, code, r = C.jog("y", 1, 1.0)
        P.press("stopping")
        t0 = time.time()
        ended = wait_for(lambda: not s.moving() and (C.status()["jog"]["last"] or {}).get("why") == "emergency stop", 3)
        ok(r["ok"] and ended, "emergency stop during a jog: let go after %.1f s" % (time.time() - t0))
        _, k = C.post("jog", {"id": jid, "robot": "Sinistra", "axis": "y", "dir": 1, "speed": 1.0})
        ok(not k["ok"] and k["message"] == "emergency stop", "the page's keep-alive hears why: %s" % k["message"])
        time.sleep(1)
        P.estop = None
        time.sleep(1.5)

        # ------------------------------------------------------------ tracking: RC.track
        W.cm.offset[1] = -900.0               # the camera on Navis cannot see the LEDs: nothing aligns
        code, text = tool(W, "run", "--target", "%.5f,%.5f" % W.star, "--go", "--to", "track")
        ok(code == 0 and s.state == 4 and s.st == 3 and nav.state == 4 and nav.st == 3, "run --go --to track: both track (exit %s)" % code)
        t0 = time.time()
        states = []
        stop_watch = threading.Event()

        def sample():
            while not stop_watch.is_set():
                states.append((s.state, s.st))
                time.sleep(0.2)
        th = threading.Thread(target=sample)
        th.start()
        y0 = s.y_mm
        first, keep, rel, held = C.hold(2.0, "y", -1, 5.0)
        time.sleep(0.6)
        stop_watch.set()
        th.join()
        got = moves(s, t0)
        ok(first.get("how") == "track" and got == ["RC.track 1,0,-5.0,0,0,0,0,0", "RC.track 1,0,0,0,0,0,0,0"],
           "Y- 5 mm/s while tracking: RC.track there and back %s" % got)
        ok(states and all(x == (4, 3) for x in states), "ROBOT_TRACK, ST_SLEW_CLOSE all the time (%d looks)" % len(states))
        ok(abs((y0 - s.y_mm) - 5.0 * held) < 0.25 * 5.0 * held, "moved %.1f mm in %.1f s" % (y0 - s.y_mm, held))

        # somebody else stops it
        t0 = time.time()
        jid, code, r = C.jog("y", 1, 1.0)
        W.ask(s.port, "RC.stop")              # the GUI or another tool
        t1 = time.time()
        ended = wait_for(lambda: (C.status()["jog"]["live"] is None) and time.time(), 3)
        time.sleep(1.5)
        after = [m for m in moves(s, t1) if m.startswith("RC.track")]
        ok(r["ok"] and ended and ended - t1 < 1.0 and not after and s.state == 2,
           "somebody else's RC.stop: the jog ends after %.2f s, no RC.track after it (%s)" % ((ended or 99) - t1, after))
        ok((C.status()["jog"]["last"] or {}).get("why") == "Sinistra stopped tracking", "the reason: %s" % (C.status()["jog"]["last"] or {}).get("why"))

        # lifted
        tracking_by_hand(s)
        time.sleep(0.5)
        t0 = time.time()
        jid, code, r = C.jog("x", 1, 1.0)
        s.lift(2.0)
        t1 = time.time()
        ended = wait_for(lambda: (C.status()["jog"]["live"] is None) and time.time(), 3)
        time.sleep(1.0)
        late = [m for m in moves(s, t1) if m.startswith(("RC.track", "RC.translate"))]
        ok(r["ok"] and r.get("how") == "track" and ended and not late and not s.moving(),
           "lifted during a jog: it ends (%.2f s), nothing sent after (%s)" % ((ended or 99) - t1, late))
        time.sleep(2.0)

        # levelling or turning
        s.handle("RC.track 1,0,0,0,0,0,0,0")
        s.handle("RC.set_st 1")
        t0 = time.time()
        _, code, r = C.jog()
        ok(not r["ok"] and r["message"] == "Sinistra is levelling or turning to its star: wait until it tracks", "levelling: %s" % r["message"])
        s.target = [1e9, 0.0]
        s.handle("RC.track 1,0,0,0,0,0,-3600,0")
        s.handle("RC.set_st 2")
        _, code, r = C.jog()
        ok(not r["ok"] and "levelling or turning" in r["message"] and s.st == 2, "a blind slew: %s" % r["message"])
        s.handle("RC.set_st 0")
        _, code, r = C.jog()
        ok(not r["ok"] and r["message"] == "Sinistra is in ROBOT_TRACK but not in the closed loop", "ROBOT_TRACK, ST_IDLE: %s" % r["message"])
        ok(moves(s, t0) == [], "nothing from the jog (%s)" % moves(s, t0))
        tracking_by_hand(s)
        time.sleep(0.5)

        # Stop during a jog
        t0 = time.time()
        jid, code, r = C.jog("y", 1, 1.0)
        time.sleep(0.5)
        code, r2 = C.post("stop", {})
        got = moves(s, t0)
        first_stop = got.index("RC.stop") if "RC.stop" in got else None
        ok(r["ok"] and r2["ok"] and r2["message"] == "Stopped", "Stop during a jog: %s" % r2["message"])
        ok(first_stop is not None and "RC.track 1,0,0,0,0,0,0,0" in got[:first_stop],
           "the jog's zero first, then the stop: %s" % got)
        ok(first_stop is not None and not [m for m in got[first_stop:] if m.startswith("RC.track")], "no RC.track after the first RC.stop")
        ok(s.state == 2 and s.st == 0 and nav.state == 2 and not s.moving(), "standing: %s, %s" % (s.state, s.st))
        ok((C.status()["jog"]["last"] or {}).get("why") == "Stop pressed", "the jog's reason: Stop pressed")

        # ------------------------------------------------------------ the whole chain, Sinistra jogged into view
        W.cm.offset[1] = -900.0               # far out of the camera's view; 60 mm beyond its edge below
        progress = os.path.join(tempfile.mkdtemp(prefix="pyxis_jog_chain_"), "progress.json")
        result = []
        run = threading.Thread(target=lambda: result.append(tool(W, "run", "--go", "--to", "align", "--progress", progress, "--place-wait", 10)))
        run.start()

        def read_progress():
            try:
                with open(progress, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                return {}
        p = wait_for(lambda: read_progress().get("wait") == "place" and read_progress(), 400, 0.5)
        ok(bool(p) and not result, "the run waits for Sinistra to be put in place")
        W.cm.offset[1] += -460.0 - W.cm.sideways()[1]        # 60 mm beyond the edge (400 mm)
        t0, states = time.time(), []
        stop_watch.clear()

        def sample_both():
            while not stop_watch.is_set():
                states.append((s.state, s.st, nav.state, nav.st))
                time.sleep(0.2)
        th = threading.Thread(target=sample_both)
        th.start()
        seen = lambda: abs(W.cm.sideways()[1]) < W.cm.view_mm[1] - 15.0
        first, keep, rel, held = C.hold(20.0, "y", -1, 5.0, until=seen)
        ok(first.get("ok") and first.get("how") == "track" and seen(), "Y- held %.1f s: Sinistra in the camera's view (%.0f mm)" % (held, W.cm.sideways()[1]))
        wait_for(lambda: result, 600, 1.0)
        stop_watch.set()
        th.join()
        run.join(5)
        code, text = result[0] if result else (None, "")
        ok(code == 0 and "光瞳对准" in text, "the run went on by itself to the end of the alignment (exit %s, %.0f s)" % (code, time.time() - t0))
        ok(states and all(x == (4, 3, 4, 3) for x in states), "both tracked all the time (%d looks)" % len(states))

        # ------------------------------------------------------------ refused while the alignment or a move to a distance runs
        on = wait_for(lambda: frame_says(sport, lambda f: f["align"]["Sinistra"]["on"]), 15, 0.5)
        t0 = time.time()
        _, code, r = C.jog()
        ok(on and not r["ok"] and r["message"] == "Pupil alignment is moving Sinistra", "alignment on: %s" % r["message"])
        ok(not [m for m in moves(s, t0) if m.startswith(("RC.track 1,", "RC.translate"))], "nothing sent")
        tool(W, "stop")
        standing_translate(W)
        r = W.ask(W.fsm_port, "goto_range Sinistra 1300", 6000)
        mv = wait_for(lambda: frame_says(sport, lambda f: f["align"]["Sinistra"]["range_moving"]), 15, 0.5)
        _, code, r2 = C.jog()
        ok(mv and not r2["ok"] and r2["message"] == "Sinistra is being moved to a distance", "a move to a distance (%s): %s" % (r, r2["message"]))
        W.ask(W.fsm_port, "stop_range Sinistra", 6000)
        wait_for(lambda: not frame_says(sport, lambda f: f["align"]["Sinistra"]["range_moving"]), 15, 0.5)
        standing_translate(W)
        st.kill()
        st.wait()
        first, keep, rel, held = C.hold(0.6, "y", 1, 1.0)
        ok(first.get("ok"), "the state program does not answer: not refused for that (%s)" % first.get("message"))
        st = fakes.start_state(st_args, sport, {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})

        # ------------------------------------------------------------ the command program closing during a jog
        if os.name != "nt":
            t0 = time.time()
            jid, code, r = C.jog("y", 1, 1.0)
            time.sleep(0.4)
            C.p.send_signal(signal.SIGTERM)
            C.p.wait(10)
            time.sleep(0.3)
            got = moves(s, t0)
            ok(r["ok"] and got[-2:] == ["RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"] and not s.moving(),
               "SIGTERM during a jog: the zero before it ended (%s)" % got)
        else:
            print("SKIP  SIGTERM during a jog: on Windows terminate() kills outright; start_view.py sends /jog_stop first")
    finally:
        for c in [C] + others:
            try:
                c.kill()
            except Exception:
                pass
        st.kill()
        W.stop()
    print("\n%d failed: %s" % (len(fails), "; ".join(fails)) if fails else "\nall passed")
    os._exit(1 if fails else 0)


if __name__ == "__main__":
    main()
