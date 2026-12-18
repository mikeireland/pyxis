"""The command program's actions one at a time, and the emergency stop at every moment of them (the review of
2026-12-18, items 1, 3 and 5). star_to_fibre.py is replaced by tests/stubs/stub_tool.py and the state program's
checks by a small stand-in: nothing here can reach a robot.

    python tests/test_command_edges.py        (about 2 minutes)

  A  emergency stop pressed and already finished while the old star is being stopped: the new run is not started
  A2 emergency stop still at work when the old star's stop ends: not started
  B  Stop while the old star is being stopped: the new run is not started, Stop answers after it gave up
  C  two Track requests at the same moment: one run, the other refused
  D  the old star's stop cannot confirm that the robots stand: nothing new is started
  E  the command program started again while its run goes on: it finds the run; its Stop ends it
  F  the window closed (the launcher's job ended) while a run goes on: the run goes on; an emergency stop still ends
     it within 1 s (its guard reads the panel itself)
  G  the guard started after the press: does not start star_to_fibre.py at all
"""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW = os.path.dirname(HERE)
sys.path[:0] = [VIEW, HERE]
STUB = os.path.join(HERE, "stubs", "stub_tool.py")
tmp = tempfile.mkdtemp(prefix="pyxis_cmd_edges_")
PANEL = os.path.join(tmp, "status.json")
LOG = os.path.join(tmp, "tool.log")
os.environ.update(PYXIS_VIEW_TOKEN="x" * 32, PYXIS_VIEW_PANEL_STATUS=PANEL, STUB_LOG=LOG, PYXIS_VIEW_TOOL=STUB,
                  PYXIS_NIGHT_OVERRIDE=json.dumps({"FSM": {"ip": "127.0.0.1", "port": 1}}))
import procs  # noqa: E402
import view_command as vc  # noqa: E402

fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


EST = [None]


def panel_loop():
    while True:
        with open(PANEL + ".t", "w") as f:
            f.write(json.dumps({"estop": EST[0]}))
        try:
            os.replace(PANEL + ".t", PANEL)
        except OSError:
            pass
        time.sleep(0.3)


threading.Thread(target=panel_loop, daemon=True).start()
time.sleep(0.6)
SWITCH = [True]


class Checks(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(0.2)
        b = json.dumps({"mode": "test", "allowed": True, "checks": [], "switch": {"from": "old"} if SWITCH[0] else None}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Checks)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def reset():
    open(LOG, "w").close()
    EST[0] = None
    time.sleep(0.7)


def new():
    reset()
    c = vc.Command(types.SimpleNamespace(config=None, state_port=srv.server_port, fake="x", port=None))
    return c


def tool():
    return [line.split(" ", 1)[1].strip() for line in open(LOG)]


def bg(f, *a):
    r = {}
    t = threading.Thread(target=lambda: r.update(v=f(*a)))
    t.start()
    return t, r


def press(result="stopping"):
    EST[0] = {"pressed": time.strftime("%H:%M:%S"), "result": result, "robots": {}}


def end(c):
    if c.child is not None and c.child.poll() is None:
        c.child.kill()
        c.child.wait(5)
    time.sleep(0.5)


def main():
    os.environ["STUB_STOP_S"] = "3"
    c = new()
    t, r = bg(c.track, 1.0, 2.0, "new")
    time.sleep(1.2)
    press("stopping")
    time.sleep(1.0)
    EST[0]["result"] = "stopped"
    t.join()
    time.sleep(1.5)
    ok(not r["v"][0] and "emergency stop" in r["v"][1] and "run begin" not in tool(), "A: pressed and finished during the old star's stop: %s" % r["v"][1])
    end(c)

    c = new()
    t, r = bg(c.track, 1.0, 2.0, "new")
    time.sleep(1.2)
    press("stopping")
    t.join()
    time.sleep(1.0)
    ok(not r["v"][0] and "run begin" not in tool(), "A2: still at work when the old star's stop ends: %s" % r["v"][1])
    end(c)

    c = new()
    t, r = bg(c.track, 1.0, 2.0, "new")
    time.sleep(1.2)
    t2, r2 = bg(c.stop)
    t.join()
    t2.join()
    time.sleep(1)
    ok(not r["v"][0] and "stopped from the window" in r["v"][1] and "run begin" not in tool() and r2["v"][0],
       "B: Stop during the old star's stop: track %s; stop %s; tool %s" % (r["v"][1], r2["v"][1], tool()))
    end(c)

    SWITCH[0] = False
    c = new()
    t, r = bg(c.track, 1.0, 2.0, "a")
    t2, r2 = bg(c.track, 3.0, 4.0, "b")
    t.join()
    t2.join()
    time.sleep(1.5)
    ok([r["v"][0], r2["v"][0]].count(True) == 1 and tool().count("run begin") == 1, "C: two at once: %s / %s; tool %s" % (r["v"], r2["v"], tool()))
    end(c)

    SWITCH[0] = True
    os.environ["STUB_STOP_CODE"], os.environ["STUB_STOP_S"] = "1", "1"
    c = new()
    res = c.track(1.0, 2.0, "new")
    time.sleep(1)
    ok(not res[0] and "nothing new" in res[1] and "run begin" not in tool(), "D: old star's stop failed (exit 1): %s" % res[1])
    end(c)
    os.environ["STUB_STOP_CODE"], os.environ["STUB_STOP_S"] = "0", "1"

    # E: restarted; the new program finds the run and its Stop ends it
    SWITCH[0] = False
    os.environ["STUB_RUN_S"] = "60"
    c = new()
    ok(c.track(1.0, 2.0, "e")[0], "E: started")
    guard = c.child
    t0 = time.time()
    while "run begin" not in tool() and time.time() - t0 < 10:
        time.sleep(0.1)
    time.sleep(0.3)
    tool_pid = json.load(open(os.path.join(VIEW, "logs", vc.links.run_file("x")), encoding="utf-8")).get("tool_pid")
    c.child = None                      # the first program is gone (its watcher has nothing to end any more)
    c2 = vc.Command(types.SimpleNamespace(config=None, state_port=srv.server_port, fake="x", port=None))
    ok(c2.status()["running"] and c2.child is not None and c2.child.pid == guard.pid, "E: the program started again finds the run (guard pid %d)" % guard.pid)
    res = c2.stop()
    time.sleep(1.0)
    ok(guard.poll() is not None and tool_pid and procs.created(tool_pid) is None and "run end" not in tool(),
       "E: and its Stop ends it, star_to_fibre.py with it (guard exit %s; tool %s)" % (guard.poll(), tool()))
    ok(not c2.status()["running"], "E: then it says it is not running")

    # F: the window closed: the command program ran in the launcher's job, which is ended
    reset()
    env = dict(os.environ)
    port = srv.server_port
    cport = int(subprocess.check_output([sys.executable, "-c", "import socket;s=socket.socket();s.bind(('127.0.0.1',0));print(s.getsockname()[1])"]).strip())
    job = procs.job(kill_on_close=True, breakaway_ok=True)
    cp = procs.popen([sys.executable, "-u", os.path.join(VIEW, "view_command.py"), "--fake", "x", "--port", str(cport),
                      "--state-port", str(port)], env=env, stdout=open(os.path.join(tmp, "cmd.txt"), "w"), stderr=subprocess.STDOUT)
    procs.put_in(job, cp)
    time.sleep(2.5)
    req = urllib.request.Request("http://127.0.0.1:%d/track" % cport, data=json.dumps({"token": "x" * 32, "ra": 1, "dec": 2, "name": "f"}).encode(),
                                 headers={"Origin": "http://127.0.0.1:%d" % port}, method="POST")
    ok(json.loads(urllib.request.urlopen(req, timeout=30).read())["ok"], "F: started from a command program inside the launcher's job")
    time.sleep(1.5)
    st = json.load(open(os.path.join(VIEW, "logs", vc.links.run_file("x")), encoding="utf-8"))
    g = procs.Running(st["guard_pid"], st["guard_created"])
    procs.end_job(job)                  # the window is closed: the launcher's job ends
    time.sleep(2.0)
    ok(cp.poll() is not None and g.poll() is None and tool()[-1] == "run begin", "F: window closed: the command program ended, the run goes on")
    press("stopping")
    t0 = time.time()
    while g.poll() is None and time.time() - t0 < 3:
        time.sleep(0.05)
    ok(g.poll() is not None and time.time() - t0 < 1.0, "F: an emergency stop still ends it, after %.2f s (at most 1)" % (time.time() - t0))
    time.sleep(0.5)
    st = json.load(open(os.path.join(VIEW, "logs", vc.links.run_file("x")), encoding="utf-8"))
    ok(st.get("why") == "ended by the emergency stop" and "run end" not in tool(), "F: the guard says why: %r" % st.get("why"))

    # G: the guard sees a press newer than the one the request came with: nothing started
    reset()
    press("stopped")
    time.sleep(0.5)
    r = subprocess.run([sys.executable, "-u", os.path.join(VIEW, "track_guard.py"), "--panel", PANEL, "--estop-seen", json.dumps("00:00:00"),
                        "--state", os.path.join(tmp, "g.json"), "--out", os.path.join(tmp, "g.txt"), "--", sys.executable, "-u", STUB, "run"],
                       timeout=20, env=env)
    ok(r.returncode != 0 and "run begin" not in tool(), "G: guard started after a press: star_to_fibre.py not started (%s)" %
       json.load(open(os.path.join(tmp, "g.json"))).get("why"))
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
