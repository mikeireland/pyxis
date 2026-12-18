"""Step 1 (plan 11.3): the launcher, on the simulated Pyxis (never the robots).

    python tests/test_launcher.py       (about 1 minute; uses ports 8770 and 8771, which must be free)

  - start_view.py starts its programs; killing one leaves the other answering all the time, and the killed one is
    started again by itself;
  - killing the launcher ends them all (a Windows job object).
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402

fails = []
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def up(url):
    try:
        urllib.request.urlopen(url, timeout=1).read()
        return True
    except Exception:
        return False


def pid_on(port):
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        p = line.split()
        if len(p) >= 5 and p[1] == "127.0.0.1:%d" % port and p[3] == "LISTENING":
            return int(p[4])
    return None


def main():
    S, C = "http://127.0.0.1:8770/api/frame", "http://127.0.0.1:8771/cams"
    if up(S) or up(C):
        print("ports 8770/8771 are in use: stop the view first")
        return 1
    W = fakes.world()
    fakes.add_pictures(W)
    P = fakes.FakePanel()
    env = dict(os.environ, PYXIS_VIEW_PANEL_STATUS=P.path, PYTHONIOENCODING="utf-8")
    log = open(os.path.join(OUT, "launcher.txt"), "w", encoding="utf-8")
    L = subprocess.Popen([sys.executable, "-u", os.path.join(fakes.VIEW, "start_view.py"), "--fake", W.port_setup, "--no-window"],
                         cwd=fakes.VIEW, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        t0 = time.time()
        while time.time() - t0 < 30 and not (up(S) and up(C)):
            time.sleep(0.3)
        ok(up(S) and up(C), "both programs answer")
        for victim, other, name in ((8771, S, "camera"), (8770, C, "state")):
            pid = pid_on(victim)
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            t1 = time.time()
            other_ok, back = True, None
            while time.time() - t1 < 12:
                if not up(other):
                    other_ok = False
                if back is None and up("http://127.0.0.1:%d/%s" % (victim, "cams" if victim == 8771 else "api/frame")) and pid_on(victim) != pid:
                    back = time.time() - t1
                time.sleep(0.2)
            ok(other_ok, "%s program killed: the other one answered all the time" % name)
            ok(back is not None and back < 10, "and the %s program is back after %s s" % (name, None if back is None else round(back, 1)))
        f = json.loads(urllib.request.urlopen(S, timeout=2).read())
        ok(f.get("mode") == "test" and f.get("cmd_port") is None, "simulated Pyxis: test mode, no command program")
    finally:
        L.terminate()
        try:
            L.wait(10)
        except subprocess.TimeoutExpired:
            L.kill()
    time.sleep(3)
    # terminate() on Windows ends the launcher at once, without its own clean-up: the job object must end its children
    left = [pid for pid in (pid_on(8770), pid_on(8771)) if pid]
    ok(not left, "the launcher killed: its programs ended with it")
    for pid in left:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
