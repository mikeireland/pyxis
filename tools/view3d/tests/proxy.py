"""A link with a delay, in its own process (tests/stress.py): for every pair LISTEN:TARGET, a REP socket on LISTEN
forwards each request to TARGET on 127.0.0.1 and the reply back, half the delay each way (the server is not busy
meanwhile, as with a real network). With --record FILE every request is written to FILE, one per line.
With --cache-pictures, the first 8 pictures of each kind are asked from the simulated camera and then handed out in
turn from here: on the robots every camera server is a program of its own; in the simulation they all share one
Python process with the robots' controllers, whose replies big pictures would slow down (a test artefact).

    python tests/proxy.py --delay 0.065 --record cmds.txt [--cache-pictures] 50001:41001 50002:41002 ...
"""
import argparse
import threading
import time

import zmq


def run(listen, target, delay, out, lock, cache):
    ctx = zmq.Context.instance()
    rep = ctx.socket(zmq.REP)
    rep.bind("tcp://127.0.0.1:%d" % listen)
    req = None
    while True:
        m = rep.recv_string()
        if out is not None:
            with lock:
                out.write("%.3f %d %s\n" % (time.time(), target, m.replace("\n", " ")))
                out.flush()
        time.sleep(delay / 2)
        made = cache.get(m) if cache is not None and ".getlatestimage" in m else None
        if made is not None and len(made) >= 8:
            made.append(made.pop(0))
            time.sleep(delay / 2)
            rep.send(made[0])
            continue
        if req is None:
            req = ctx.socket(zmq.REQ)
            req.setsockopt(zmq.LINGER, 0)
            req.RCVTIMEO = req.SNDTIMEO = 5000
            req.connect("tcp://127.0.0.1:%d" % target)
        try:
            req.send_string(m)
            r = req.recv()
        except zmq.ZMQError:
            req.close(0)
            req = None
            r = b'"proxy: no answer"'
        if cache is not None and ".getlatestimage" in m and r[:3] == b'"{\\':
            cache.setdefault(m, []).append(r)
        time.sleep(delay / 2)
        rep.send(r)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--delay", type=float, default=0.065)
    p.add_argument("--record")
    p.add_argument("--cache-pictures", action="store_true")
    p.add_argument("pairs", nargs="+")
    a = p.parse_args()
    out = open(a.record, "a", encoding="utf-8") if a.record else None
    lock = threading.Lock()
    for pair in a.pairs:
        listen, target = (int(x) for x in pair.split(":"))
        threading.Thread(target=run, args=(listen, target, a.delay, out, lock, {} if a.cache_pictures else None), daemon=True).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
