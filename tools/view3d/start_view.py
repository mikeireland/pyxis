"""Starts the 3-D view: the state program, the camera program and the command program as three separate processes,
and opens the page in its own Chrome window. Closing that window ends all three; a tracking run the command program
started goes on under its guard (track_guard.py), which still ends it on an emergency stop. (Double-click the
'Robot View' icon.)

    pythonw start_view.py                     the robots: reads them; the command program refuses Track and the jog
                                              until they are switched on in the window (Robots panel, Safety
                                              switches: off at every start); Stop always
    python start_view.py --fake PORT_SETUP    a simulated Pyxis (tests): state and camera programs only
    python start_view.py --replay FILE        a recording or a night made from logs: the state program only
    --no-window                               do not open Chrome (tests)

A program that ends by itself is started again after 3 s (then 6, 12 ... up to 60 s); the others go on as they are.
Before the programs are ended, the command program is asked to let go of a jog that may be going on (/jog_stop).
Everything they print goes to logs/<program>_<date>.txt. A fresh random token for the command program is made at
every start and given only to the page and the command program.
"""
import argparse
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import links  # noqa: E402
import procs  # noqa: E402

CHROME = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]


# Windows: a job object that ends every program of the view when this launcher ends, however it ends (closed, killed,
# crashed). It lets the command program start its tracking guard outside it (procs.BREAKAWAY): closing the window does
# not end a tracking run halfway (plan 10.3); the guard still ends it on an emergency stop.
JOB = procs.job(kill_on_close=True, breakaway_ok=True)


def into_job(proc):
    procs.put_in(JOB, proc)


class Child:
    def __init__(self, name, args, env, logs):
        self.name, self.args, self.env, self.logs = name, args, env, logs
        self.proc = None
        self.closing = False
        self.restarts = 0

    def start(self):
        out = open(os.path.join(self.logs, "%s_%s.txt" % (self.name, time.strftime("%Y-%m-%d"))), "a", encoding="utf-8")
        out.write("\n== %s started %s ==\n" % (self.name, time.strftime("%H:%M:%S")))
        out.flush()
        self.proc = subprocess.Popen(self.args, cwd=HERE, env=self.env, stdin=subprocess.DEVNULL, stdout=out,
                                     stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        into_job(self.proc)

    def keep(self):
        wait = 3.0
        while not self.closing:
            code = self.proc.wait()
            if self.closing:
                return
            time.sleep(wait)
            if self.closing:
                return
            self.restarts += 1
            print("%s ended (%s); starting it again" % (self.name, code), flush=True)
            self.start()
            wait = min(60.0, wait * 2)

    def stop(self):
        self.closing = True
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def let_go_jog(cmd_port, state_port, token):
    """2026-12-20: before the programs are ended, ask the command program to let go of a jog that may be going on
    (zero velocity). On Windows terminate() ends it outright, before its own let-go on closing can run; the page's
    let-go may not have gone out when its window closed. Token and origin as the page's; 2 s at most; a command
    program that is already gone is simply gone."""
    import json
    import urllib.request
    req = urllib.request.Request("http://127.0.0.1:%d/jog_stop" % int(cmd_port), data=json.dumps({"token": token}).encode(),
                                 method="POST", headers={"Content-Type": "text/plain", "Origin": "http://127.0.0.1:%d" % int(state_port)})
    try:
        with urllib.request.urlopen(req, timeout=2.0) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--config")
    p.add_argument("--fake", metavar="PORT_SETUP")
    p.add_argument("--replay", metavar="FILE_OR_FOLDER")
    p.add_argument("--speed", default="1")
    p.add_argument("--no-window", action="store_true")
    args = p.parse_args(argv)
    cfg = links.load_config(args.config)
    ports = cfg.get("ports", {})
    logs = os.path.join(HERE, "logs")
    os.makedirs(logs, exist_ok=True)
    py = sys.executable
    if py.lower().endswith("pythonw.exe"):
        py = py[:-len("pythonw.exe")] + "python.exe"      # the children write to their logs
    env = dict(os.environ, PYXIS_VIEW_TOKEN=secrets.token_hex(16), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    extra = ["--config", args.config] if args.config else []
    kids = []
    if args.replay:
        kids.append(Child("view_state", [py, "-u", "view_state.py", "--replay", args.replay, "--speed", args.speed, "--no-record"] + extra, env, logs))
    elif args.fake:
        kids.append(Child("view_state", [py, "-u", "view_state.py", "--fake", args.fake, "--no-record"] + extra, env, logs))
        kids.append(Child("view_cams", [py, "-u", "view_cams.py", "--fake", args.fake] + extra, env, logs))
    else:
        kids.append(Child("view_state", [py, "-u", "view_state.py"] + extra, env, logs))
        kids.append(Child("view_cams", [py, "-u", "view_cams.py"] + extra, env, logs))
        kids.append(Child("view_command", [py, "-u", "view_command.py"] + extra, env, logs))
    for k in kids:
        k.start()
        threading.Thread(target=k.keep, daemon=True).start()
    print("3-D view: %s started; http://127.0.0.1:%d" % (", ".join(k.name for k in kids), int(ports.get("state", 8770))), flush=True)
    try:
        if args.no_window:
            while True:
                time.sleep(1)
        exe = next((c for c in CHROME if os.path.exists(c)), None)
        if exe is None:
            print("no Chrome or Edge found: open http://127.0.0.1:%d yourself" % int(ports.get("state", 8770)), flush=True)
            while True:
                time.sleep(1)
        profile = os.path.join(tempfile.gettempdir(), "pyxis_view3d_window")   # its own window: closing it ends the view
        win = subprocess.Popen([exe, "--app=http://127.0.0.1:%d/" % int(ports.get("state", 8770)), "--user-data-dir=" + profile,
                                "--no-first-run", "--no-default-browser-check", "--window-size=1366,768"])
        win.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if any(k.name == "view_command" for k in kids):
            let_go_jog(ports.get("command", 8772), ports.get("state", 8770), env["PYXIS_VIEW_TOKEN"])
        for k in kids:
            k.stop()


if __name__ == "__main__":
    main()
