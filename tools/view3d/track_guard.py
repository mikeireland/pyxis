"""Runs one tools/night/autopilot.py (star_to_fibre.py before the aggressive-optimisation branch) for the command
program and stands guard over it (plan 10.3). Started outside the launcher's job, so closing the 3-D window does not end
a run halfway (the autopilot's own checks, such as stopping when the tilt goes the wrong way, go on); the command
program, started again, finds it by the state file.

  - before starting the autopilot, and every 0.1 s while it runs, reads the panel's status file itself: an
    emergency stop pressed since the command program took the request (another 'pressed' time) or one still at work
    ends it at once
  - the autopilot runs in a job of its own that ends with this guard: ending the guard ends the autopilot
  - writes what happened into the state file: pid and creation time of the guard, the star, the exit code, why

    python track_guard.py --panel STATUS.JSON --estop-seen JSON --state STATE.JSON --out LOG.TXT --star JSON -- CMD ...
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import links  # noqa: E402
import procs  # noqa: E402

ESTOP_ACTIVE = ("stopping", "holding", "failed")


def estop(panel):
    """(when the last emergency stop was pressed, as the panel writes it, or None; is it still at work). A file that
    cannot be read this time counts as neither: it is read again 0.1 s later."""
    try:
        text, _ = links.read_shared(panel)
        e = (json.loads(text) if text.strip() else {}).get("estop")
    except Exception:
        return None, False
    if not e:
        return None, False
    return str(e.get("pressed")), str(e.get("result", "")) in ESTOP_ACTIVE


def pressed_since(panel, seen):
    """A press newer than the one the command program saw when the request came in, or one still at work."""
    p, active = estop(panel)
    return active or (p is not None and p != seen)


def write(path, d):
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--panel", required=True)
    a.add_argument("--estop-seen", default="null")
    a.add_argument("--state", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--star", default="{}")
    a.add_argument("cmd", nargs=argparse.REMAINDER)
    args = a.parse_args()
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    seen = json.loads(args.estop_seen)          # the 'pressed' of the last press the command program had seen, or null
    me = {"guard_pid": os.getpid(), "guard_created": procs.created(os.getpid()), "star": json.loads(args.star),
          "log": args.out, "started": time.time(), "exit": None, "why": ""}
    out = open(args.out, "a", encoding="utf-8")

    def done(code, why):
        me.update(exit=code, why=why, ended=time.time())
        write(args.state, me)
        out.write("\n== guard: %s (exit %s) ==\n" % (why or "ended", code))
        out.close()
        sys.exit(0 if code == 0 else 1)

    if pressed_since(args.panel, seen):
        done(None, "not started: emergency stop pressed while it was being prepared")
    job = procs.job(kill_on_close=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    child = procs.popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env, cwd=os.path.dirname(cmd[2]) if len(cmd) > 2 else None)
    procs.put_in(job, child)
    me["tool_pid"] = child.pid
    write(args.state, me)
    while True:
        code = child.poll()
        if code is not None:
            done(code, "")
        if pressed_since(args.panel, seen):
            procs.end_job(job)
            child.kill()
            child.wait(5)
            done(child.returncode, "ended by the emergency stop")
        time.sleep(0.1)


if __name__ == "__main__":
    main()
