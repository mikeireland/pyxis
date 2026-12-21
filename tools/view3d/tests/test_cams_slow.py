"""Navis's star tracker in the camera program (2026-12-21: on the laptop its 3072 x 2048 picture took some 0.55 s,
more than the 0.5 s slow_s of all cameras, so its picture was slowed down to one in 30 s). It has a slow_s of its own
now (1.5 s, view3d_config.toml), and no camera is asked again sooner than its last reply took.

    python tests/test_cams_slow.py           (about 2 minutes)

  rules    Camera.after() with the config: Navis's star tracker at 0.55 s and 1.2 s is not slowed; at 2 s it is,
           doubling up to 30 s; quick again, back in a few steps; the others still slowed at 0.8 s; never asked
           sooner than the last reply took
  live     the simulated Navis star tracker (real picture size) answering in 0.6 s: a picture about every 2 s, not
           slowed; in 1.2 s: about every 2.4 s (busy at most half the time), not slowed; in 2 s: slowed down
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
import links  # noqa: E402
from test_cams import asked, start_cams, cams  # noqa: E402
from view_cams import Camera  # noqa: E402

fails = []


def ok(cond, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if cond else "FAIL", what), flush=True)
    if not cond:
        fails.append(what)


def rules():
    cfg = links.load_config()
    allc = cfg["cams"]
    glob = {k: v for k, v in allc.items() if not isinstance(v, dict)}
    nav = Camera("Navis_ST", allc["Navis_ST"], None, glob, lambda: False)
    nav.state = ""
    ok(nav.slow_s() == 1.5 and Camera("Sinistra_CM", allc["Sinistra_CM"], None, glob, lambda: False).slow_s() == 0.5,
       "slow_s: Navis's star tracker 1.5 s of its own, the others the [cams] 0.5 s")
    for dt in (0.55, 0.55, 0.55, 1.2, 1.2):
        nxt = nav.after(100.0, dt)
    ok(nav.slow_factor == 1.0 and abs(nxt - (100.0 + 2.4)) < 1e-9, "0.55 s and 1.2 s replies: not slowed; after 1.2 s the next "
       "in 2.4 s, not 2 s (%.2f)" % (nxt - 100.0))
    ok(abs(nav.after(100.0, 0.55) - 102.0) < 1e-9, "after 0.55 s: the next in 2 s, its small_every_s")
    seen = []
    for _ in range(6):
        seen.append(round(nav.after(100.0, 2.0) - 100.0, 1))
    ok(nav.slow_factor > 1.0 and seen[-1] == 30.0, "2 s replies: slowed, doubling up to 30 s: %s" % seen)
    back = []
    for _ in range(4):
        back.append(round(nav.after(100.0, 0.55) - 100.0, 1))
    ok(nav.slow_factor == 1.0 and back[-1] == 2.0, "quick again: back in a few steps: %s" % back)
    cm = Camera("Sinistra_CM", allc["Sinistra_CM"], None, glob, lambda: False)
    cm.state = ""
    cm.after(100.0, 0.8)
    ok(cm.slow_factor == 2.0, "another camera answering in 0.8 s is still slowed (as before)")
    cm2 = Camera("Sinistra_CM", allc["Sinistra_CM"], None, glob, lambda: False)
    cm2.state = ""
    ok(abs(cm2.after(100.0, 0.4) - 101.0) < 1e-9, "a quick camera keeps its interval (1 s)")


def live():
    W = fakes.world()
    fakes.add_pictures(W)
    W.fst.connected, W.fst.frames = True, 1
    P = fakes.FakePanel()
    sport, cport = fakes.free_port(), fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cams-port", str(cport)], sport, {"PYXIS_VIEW_PANEL_STATUS": P.path})
    cp = start_cams(W, cport, sport)
    old = W.fst.handle
    delay = {"s": 0.6}

    def slow(m):
        if ".getlatestimage" in m:
            time.sleep(delay["s"])
        return old(m)
    W.fst.handle = slow
    try:
        for d, lo, hi, slowed in ((0.6, 1.8, 2.3, False), (1.2, 2.2, 2.8, False)):
            delay["s"] = d
            time.sleep(8)
            t0 = time.time()
            time.sleep(24)
            t1 = time.time()
            n = asked(W.fst, t0, t1)
            c = cams(cport)["Navis_ST"]
            every = (t1 - t0) / max(n, 1)
            ok(lo <= every <= hi and bool(c["slowed"]) == slowed and c["age_s"] is not None and c["age_s"] < hi + d + 0.5,
               "answering in %.1f s: a picture every %.2f s (%d in %.0f s), slowed %s, newest %.1f s old" % (
                   d, every, n, t1 - t0, c["slowed"], c["age_s"] or -1))
        delay["s"] = 2.0
        time.sleep(30)
        c = cams(cport)["Navis_ST"]
        ok(c["slowed"] and c["interval_s"] > 4, "answering in 2 s: slowed down (interval %.0f s)" % c["interval_s"])
    finally:
        W.fst.handle = old
        cp.kill()
        st.kill()


def main():
    rules()
    live()
    print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
