"""For tests/stress.py: the panel's emergency stop (pyxis_panel/estop.py, imported, not changed) in a process of its
own at normal priority, as the panel is on the laptop. Both simulated robots are set moving (2 mm/s, directly on their
ports), the stop is pressed, and the time to 'stopped' for both is printed; then 6 s of watching for movement.

    python tests/estop_runner.py PORT_SETUP_FOR_THE_PANEL FS_PORT NAVIS_RC_PORT SINISTRA_RC_PORT [TRIALS]

Prints one JSON line: [{"stopped_s": ..., "moved_after": ..., "fsm_s": ..., "robots_s": [...]}, ...]
"""
import json
import os
import re
import sys
import time

import zmq

PANEL = os.path.expanduser(os.path.join("~", "pyxis_panel"))      # not in this repository
sys.path.insert(0, PANEL)
import estop as E  # noqa: E402
import net  # noqa: E402


def ask(port, cmd):
    s = zmq.Context.instance().socket(zmq.REQ)
    s.setsockopt(zmq.LINGER, 0)
    s.RCVTIMEO = s.SNDTIMEO = 3000
    s.connect("tcp://127.0.0.1:%d" % port)
    try:
        s.send_string(cmd)
        return s.recv_string()
    except zmq.ZMQError:
        return None
    finally:
        s.close(0)


def steps(port):
    try:
        return json.loads(ask(port, "RC.status"))["delta_motors"]
    except (TypeError, ValueError, KeyError):
        return None


def main():
    ps, fs, rcs = sys.argv[1], int(sys.argv[2]), [int(sys.argv[3]), int(sys.argv[4])]
    trials = int(sys.argv[5]) if len(sys.argv) > 5 else 3
    cfg = dict(net.load_config(), port_setup=ps, robots=["Navis", "Sinistra"], deputy="Sinistra", search={"port": fs})
    logs = []
    e = E.EStop(net.Setup(cfg), log=logs.append)
    time.sleep(3)
    out = []
    for _ in range(trials):
        for p in rcs:
            ask(p, "RC.start")
            ask(p, "RC.translate 1,0,2,0,0,0,0,0")
        time.sleep(2.0)
        del logs[:]
        t0 = time.monotonic()
        e.press("stress test")
        t = None
        while time.monotonic() - t0 < 20:
            s = e.snapshot()
            if s and s["overall"] == E.STOPPED:
                t = time.monotonic() - t0
                break
            time.sleep(0.02)
        text = "\n".join(logs)
        a = [steps(p) for p in rcs]
        time.sleep(6)
        b = [steps(p) for p in rcs]
        moved = max(max(abs(x - y) for x, y in zip(u, v)) for u, v in zip(a, b)) if None not in a + b else None
        fsm = re.findall(r"confirmed stopped, ([\d.]+) s", text)
        out.append({"stopped_s": None if t is None else round(t, 2), "moved_after": moved,
                    "fsm_s": float(fsm[0]) if fsm else None,
                    "robots_s": [float(x) for x in re.findall(r": stopped, ([\d.]+) s after", text)],
                    "rc_stop_ms": [int(x) for x in re.findall(r"RC\.stop answered (\d+) ms", text)]})
        time.sleep(3)
    e.close()
    print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
