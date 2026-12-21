"""
The baseline limits (2026-12-21, Shan: the robots stand on three small boards; moved a little too far, a deputy goes over
the edge), on the simulated Pyxis of world.py: python -u test_limits.py [fsm] [run]

fsm   the state machine: the limits, set and kept over a restart; goto_range refuses a target outside them, brings back a
      deputy that was put outside, and stops one that goes further out; the pupil alignment sends no step outside them
      and stops (the robot is not stopped), a single reading outside only holds one step
run   star_to_fibre.py: the deputy put down outside the limits, the run waits at the LED step and says so, and goes on
      once it is moved back; pushed outside during the search, the run tries again by itself and waits the same way
"""
import json
import os
import sys
import time

import world
from world import World
import threading

from test_chain import check, failures, tool, begin, read_progress, wait_for, fsm_process, light

SIN = "Sinistra"


def limits(w):
    r = w.ask(w.fsm_port, "baseline_limits", 4000)
    return json.loads(r)[SIN] if isinstance(r, str) else r[SIN]


def rng(w):
    r = w.ask(w.fsm_port, "range_status", 4000)
    return (json.loads(r) if isinstance(r, str) else r)[SIN]


def cm_state(w):
    r = str(w.ask(w.fsm_port, "fsm_status CM"))
    return r.split("'%s': <CoarseMetState." % SIN)[1].split(":")[0]


def steps_sent(rc, since):
    """Alignment steps with a velocity (not 0, 0) the robot got since `since`."""
    out = []
    for t, m in list(rc.seen):
        if t > since and m.startswith("RC.receive_AlignmentError"):
            a = [float(x) for x in m.split(None, 1)[1].split(",")]
            if any(abs(x) > 1e-9 for x in a):
                out.append((t, m))
    return out


def wait(cond, timeout, step=0.2):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def cm_on(w):
    p = w.cm.port
    w.ask(p, "CM.connect", 5000)
    w.ask(p, "CM.start 1,0", 5000)
    w.ask(p, "CM.enableLEDs 1", 5000)


def fsm():
    w = World()
    print("\nfiles: %s" % w.dir, flush=True)
    w.start()
    s = w.rc[SIN]
    try:
        b = limits(w)
        check(b["min_mm"] == 500 and b["max_mm"] == 2500 and b["from"] == "default", "not set: 500-2500 mm, as goto_range (nothing more): %s" % b)
        for bad in ("set_baseline_limits Navis 900 1400", "set_baseline_limits Sinistra 1400 900", "set_baseline_limits Sinistra 400 1400",
                    "set_baseline_limits Sinistra 1000 1010", "set_baseline_limits Sinistra x 1400", "set_baseline_limits Sinistra"):
            r = w.ask(w.fsm_port, bad, 4000)
            check(str(r).startswith("Not set"), "%s: %s" % (bad, r))
        r = w.ask(w.fsm_port, "set_baseline_limits Sinistra 1200 1420", 4000)
        b = limits(w)
        check(r in (None, "None") and (b["min_mm"], b["max_mm"], b["from"]) == (1200, 1420, "saved"), "set 1200-1420: %s, %s" % (r, b))
        saved = os.path.join(w.dir, "gui", "baseline_limits.json")
        check(os.path.exists(saved) and json.load(open(saved))[SIN]["max_mm"] == 1420, "kept in gui/baseline_limits.json")
        w.kill("fsm")
        w.spawn("fsm")
        wait(lambda: w.ask(w.fsm_port, "status", 1500) is not None, 30)
        b = limits(w)
        check((b["min_mm"], b["max_mm"], b["from"]) == (1200, 1420, "saved"), "still 1200-1420 after the state machine starts again: %s" % b)
        r = w.ask(w.fsm_port, "set_baseline_limits Sinistra 1000 1400", 4000)

        # goto_range
        cm_on(w)
        w.ask(s.port, "RC.start")
        for target in (900, 1450):
            r = w.ask(w.fsm_port, "goto_range Sinistra %d" % target, 6000)
            check("outside the baseline limits" in str(r), "goto_range %d refused: %s" % (target, r))
        r = w.ask(w.fsm_port, "goto_range Sinistra 1320", 6000)
        ok = wait(lambda: rng(w)["state"] not in ("MOVING", "HOLD"), 60)
        st = rng(w)
        check(r in (None, "None") and ok and st["state"] == "DONE" and abs(w.cm.distance() - 1320) < 5,
              "goto_range 1320 inside the limits: %s, now %.0f mm" % (st.get("message"), w.cm.distance()))
        w.cm.d0_mm += 1440 - w.cm.distance()        # put down outside (40 mm beyond 1400)
        r = w.ask(w.fsm_port, "goto_range Sinistra 1380", 6000)
        ok = wait(lambda: rng(w)["state"] not in ("MOVING", "HOLD"), 60)
        st = rng(w)
        check(r in (None, "None") and st["state"] == "DONE" and abs(w.cm.distance() - 1380) < 5,
              "put down outside, goto_range brings it back in: %s, now %.0f mm" % (st.get("message"), w.cm.distance()))
        w.cm.x_sign = -1.0                          # it goes the wrong way
        w.cm.d0_mm += 1420 - w.cm.distance()
        r = w.ask(w.fsm_port, "goto_range Sinistra 1350", 6000)
        ok = wait(lambda: rng(w)["state"] not in ("MOVING", "HOLD"), 60)
        st = rng(w)
        time.sleep(1.5)
        b = limits(w)
        check(st["state"] == "FAILED" and "baseline limits" in st["message"] and w.cm.distance() < 1420 + 10 + 6 and not s.moving(),
              "put down at 1420 mm, going further out: stopped at %.0f mm (limit 1400, 10 mm more allowed): %s" % (w.cm.distance(), st["message"]))
        check(b["trip"] and b["trip"]["what"] == "move to a distance", "baseline_limits says what was stopped: %s" % b["trip"])
        w.cm.x_sign = 1.0

        # the pupil alignment
        w.cm.d0_mm += 1350 - w.cm.distance()
        t0 = time.time()
        r = w.ask(w.fsm_port, "start_CMalign Sinistra", 6000)
        ok = wait(lambda: len(steps_sent(s, t0)) >= 3, 30)
        check(r in (None, "None") and ok and cm_state(w) in ("AQUIRING", "TRACKING"), "inside the limits the alignment moves it (%s)" % cm_state(w))
        w.cm.d0_mm += 300.0                          # pushed out, 1650 mm (a light taken for an LED, or carried)
        time.sleep(1.5)
        w.cm.d0_mm -= 300.0
        time.sleep(4)
        check(cm_state(w) in ("AQUIRING", "TRACKING"), "1.5 s of readings outside: it goes on (%s)" % cm_state(w))
        w.cm.d0_mm += 120.0                          # 1470 mm: outside for good
        t1 = time.time()
        ok = wait(lambda: cm_state(w) == "STOP", 10)
        t2 = time.time()
        time.sleep(2)
        late = [m for t, m in steps_sent(s, t1 + 0.6)]
        b = limits(w)
        check(ok and t2 - t1 < 6 and not late, "outside: the alignment stops after %.1f s, %d steps after the first reading outside" % (t2 - t1, len(late)))
        check(b["trip"] and b["trip"]["what"] == "pupil alignment" and b["d_mm"] > 1400, "baseline_limits: %s, %s mm" % (b["trip"], b["d_mm"]))
        check(s.state != 1 and not s.moving(), "the robot is not stopped by it, and stands (state %s)" % s.state)
        t3 = time.time()
        w.ask(w.fsm_port, "start_CMalign Sinistra", 6000)
        time.sleep(5)
        check(cm_state(w) == "STOP" and not steps_sent(s, t3), "started again while outside: it stops at once, no step (%s)" % cm_state(w))
        w.cm.d0_mm -= 120.0
        t4 = time.time()
        w.ask(w.fsm_port, "start_CMalign Sinistra", 6000)
        ok = wait(lambda: len(steps_sent(s, t4)) >= 2, 30)
        check(ok and cm_state(w) != "STOP", "moved back in: Start Align works again")
        w.ask(w.fsm_port, "stop_CMalign Sinistra", 6000)
    finally:
        w.stop()


def run():
    w = begin()
    try:
        ra, dec = w.star
        s = w.rc[SIN]
        progress = os.path.join(w.dir, "progress.json")
        result = []

        def start(*extra):
            result.clear()
            if os.path.exists(progress):
                os.remove(progress)
            th = threading.Thread(target=lambda: result.append(tool(
                w, "run", "--target", "%.5f,%.5f" % (ra, dec), "--go", "--progress", progress, *extra, quiet=True)))
            th.start()
            return th

        def placing_outside():
            p = read_progress(progress)
            return p.get("wait") == "place" and (p.get("place") or {}).get("outside") and p

        r = w.ask(w.fsm_port, "set_baseline_limits Sinistra 1000 1300", 4000)
        check(r in (None, "None") and abs(w.cm.distance() - 1350) < 2, "limits 1000-1300 mm; Sinistra stands at 1350 mm, 5 cm too far")
        t0 = time.time()
        start("--to", "lock")
        p = wait_for(lambda: placing_outside() or result, 900)
        check(bool(p) and not result and p["place"]["limits_mm"] == [1000.0, 1300.0],
              "the run waits at the LED step: outside its limits (%.0f s; %s)" % (time.time() - t0, (p or {}).get("place")))
        time.sleep(12)
        check(fsm_process(w, "CM") == "STOP" and not steps_sent(s, t0) and placing_outside(),
              "still waiting 12 s later, no pupil alignment, no step sent")
        w.cm.d0_mm -= 100.0                         # carried back onto its board: 1250 mm
        t1 = time.time()
        p = wait_for(lambda: (read_progress(progress).get("step") in ("search", "lock") and read_progress(progress)) or result, 900)
        check(bool(p) and not result, "moved back inside: the run goes on, aligned, now %s (%.0f s)" % ((p or {}).get("step"), time.time() - t1))
        check(len(steps_sent(s, t1)) > 0, "the pupil alignment moved it after it was back")
        w.cm.d0_mm += 100.0                          # pushed off its board during the search: 1350 mm
        t2 = time.time()
        p = wait_for(lambda: placing_outside() or result, 120)
        t3 = time.time()
        late = steps_sent(s, t2 + 2.0)
        check(bool(p) and not result and fsm_process(w, "CM") == "STOP" and not late,
              "pushed outside during the %s: the alignment stops, the run tries again and waits at the LED step (%.0f s, %d steps)"
              % ((p or {}).get("step") or "search", t3 - t2, len(late)))
        check(s.state == 4, "Sinistra goes on tracking meanwhile")
        time.sleep(5)
        w.cm.d0_mm -= 100.0
        wait_for(lambda: result, 1500)
        code, text = result[0] if result else (None, "TIMEOUT")
        check(code == 0 and "这次运行中途被打断了 1 次，都自己恢复了" in text and "超出了基线限位" in text and "超出基线限位" in text,
              "back inside: the run goes on to the fine lock (exit %s, %.0f s) and says why it waited" % (code, time.time() - t0))
        for line in text.splitlines():
            if "基线限位" in line:
                print("    | " + line.strip())
        tool(w, "stop", quiet=True)
    finally:
        w.stop()


if __name__ == "__main__":
    for part in sys.argv[1:] or ["fsm", "run"]:
        print("\n===== %s" % part, flush=True)
        globals()[part]()
    print("\n%d failures%s" % (len(failures), ": " + "; ".join(failures) if failures else ""))
    os._exit(len(failures))
