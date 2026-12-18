"""
How quickly the state machine (gui/fsm.py) answers a command while some servers do not answer (aggressive-optimisation
branch, 2026-12-18). Runs the simulated Pyxis of world.py with the gui/ of the repository given (default: this one):

    python bench_fsm.py                       this branch
    PYXIS_REPO=/path/to/master python bench_fsm.py      the same with master's fsm.py

Prints the time for "fsm_status ST" (median, 95 %, longest of 60) with every server answering, and with 1 and 3
servers silent (they take requests and never answer, like a camera server that is connecting).
"""
import json
import os
import sys
import time

import numpy as np
import zmq

from world import World


def timed(port, n=60, gap=0.05):
    ctx = zmq.Context.instance()
    s = ctx.socket(zmq.REQ)
    s.setsockopt(zmq.LINGER, 0)
    s.RCVTIMEO = 20000
    s.connect("tcp://127.0.0.1:%d" % port)
    out = []
    for _ in range(n):
        t = time.perf_counter()
        s.send_string("fsm_status ST")
        s.recv_string()
        out.append(1000 * (time.perf_counter() - t))
        time.sleep(gap)
    s.close()
    a = np.array(out)
    return {"median_ms": round(float(np.median(a)), 1), "p95_ms": round(float(np.percentile(a, 95)), 1), "max_ms": round(float(a.max()), 1)}


def main():
    w = World()
    try:
        w.start()
        w.sim_sky_on()
        time.sleep(3)
        res = {"repo": os.environ.get("PYXIS_REPO", "this branch")}
        res["all answer"] = timed(w.fsm_port)
        w.rc["Sinistra"].silent(1e6)
        time.sleep(3)
        res["1 silent (Sinistra's robot controller)"] = timed(w.fsm_port)
        w.cm.silent(1e6)
        w.fi.silent(1e6)
        time.sleep(3)
        res["3 silent (+ coarse metrology, FI camera)"] = timed(w.fsm_port)
        print(json.dumps(res, indent=1), flush=True)
    finally:
        w.stop()
        os._exit(0)


if __name__ == "__main__":
    main()
