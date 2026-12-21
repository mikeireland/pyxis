"""Steps 1 and 2 (plan 11.3): the command lists, a robot that stops answering, and the recording.

    python tests/test_links.py          (about 1 minute)

1. The state program and the camera program can send only the commands on their lists (plan 4.1): every command that
   would move, stop, start or set something is refused before it leaves this PC. The command program's jog list
   (2026-12-20, JOG_COMMANDS): X, Y or Z, one at a time, at most 5 mm/s, with RC.track or RC.translate; RC.stop,
   RC.status, RC.get_movement; nothing else.
2. On the simulated Pyxis: when Sinistra's robot control stops answering, the view says 'no reply' within 2 s, and
   Navis is not affected; when it answers again, it is back.
3. A recording reads back as it was written.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request

import zmq

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
import links  # noqa: E402
import raw  # noqa: E402

fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


# things the view must never send, whatever the server
REFUSED = [
    "RC.stop", "RC.start", "RC.disconnect", "RC.translate 1,0,0,3,0,0,0,0", "RC.track 0,0,0,0,0,0,0,0", "RC.set_st 1",
    "RC.set_gains -0.05,0.05,-0.0015,0.0015", "RC.set_el_dir -1", "RC.nudge 10,0,2", "RC.receive_ST_angles 0.1,0,0",
    "RC.receive_AlignmentError 0, 0", "RC.set_el_90", "RC.move_motor 1,100",
    "PS.solve_now", "PS.set_ps_st 1", "PS.set_ps_st 0, \"manual stop\"", "PS.sim_sky 1", "PS.set_ref_offset 1,2",
    "FS.start", "FS.stop", "FS.move 1,1", "FS.fibre", "FS.calibration_save", "FS.forget",
    "FI.enable_tiptiltservo 2", "FI.set_target 2,633,632", "FI.start 0,0", "FI.stop", "FI.connect",
    "CM.enableLEDs 1", "CM.start 1,0", "CM.stop", "CM.reconfigure_all 1",
    "CA.moveSDC 100", "CA.centreTipTilt 3", "SC.start 0", "SC.stop",
    "TS.setCoordinates 24.4,-57.2", "TS.setTargetName \"x\"",
    "start_STprocess Navis", "stop_STprocess Navis", "start_CMalign Sinistra", "stop_CMalign Sinistra",
    "goto_range Sinistra 1300", "stop_range Sinistra", "quit", "reconnect NavisRobotControl", "reboot",
    "RC.status; RC.stop", "RC.status\nRC.stop", "RC.status RC.stop", " RC.status", "rc.status", "RC.statusX",
    "CM.getAlignmentError; CM.stop", "fsm_status CM; quit",
]
ALLOWED = ["RC.status", "PS.status", "PS.solve_result", "PS.sim_status", "fsm_status CM", "fsm_status ST",
           "range_status", "power_status", "motor_status", "CM.status", "CM.getDistance", "TS.getCoordinates",
           "TS.getTargetName", "FS.status", "FI.status", "FI.tiptilt_status", "FI.getparams"]
CAMERA_OK = ["CST.getlatestimage 2,1", "FST.getlatestimage 2,1", "CM.getlatestimage 2,1", "FI.getlatestimage 1,0",
             "SC.getlatestimage 2,0", "FI.status"]
CAMERA_REFUSED = ["FI.start 0,0", "FI.stop", "CM.enableLEDs 1", "RC.status", "FST.switchPlateSolve", "SC.start 0",
                  "FI.getlatestimage 1,0; FI.stop", "FI.getparams"]


# the command program's jog (2026-12-20): only these, and the like with other velocities up to 5 mm/s
JOG_OK = ["RC.status", "RC.get_movement", "RC.stop", "RC.track 1,0,-5.0,0,0,0,0,0", "RC.track 1,0,0,0,0,0,0,0",
          "RC.track 1,1.0,0,0,0,0,0,0", "RC.track 1,0,0,3.0,0,0,0,0", "RC.translate 1,0,3.0,0,0,0,0,0",
          "RC.translate 1,0,0,-3.0,0,0,0,0", "RC.translate 1,-5.0,0,0,0,0,0,0", "RC.translate 1,0,0,0,0,0,0,0",
          "RC.translate 0,0,0,0,0,0,0,0"]
JOG_REFUSED = ["RC.track 1,0,5.0,0,0,0,0,1", "RC.track 1,3.0,3.0,0,0,0,0,0", "RC.nudge 10,0,2", "RC.nudge 0,0,1",
               "RC.track 1,0,50.0,0,0,0,0,0", "RC.track 1,0,5.1,0,0,0,0,0", "RC.track 1,0,-9.9,0,0,0,0,0",
               "RC.track 1,0,5,0,0,0,0,0", "RC.track 1,0,1.25,0,0,0,0,0", "RC.track 0,0,0,0,0,0,0,0",
               "RC.track 2,0,5.0,0,0,0,0,0", "RC.translate 1,0,0,0,0,0,3.0,0", "RC.translate 1,0,0,0,1.0,0,0,0",
               "RC.translate 1,0,0,0,0,0,0,3.0", "RC.track 1,0,0,0,0,0,-3600,0", "RC.start", "RC.set_st 0",
               "RC.set_st 1", "RC.set_gains 0,0,0,0", "RC.receive_AlignmentError 0, 0", "RC.receive_ST_angles 0.1,0,0",
               "RC.set_el_90", "RC.disconnect", "RC.move_motor 1,100", "RC.status; RC.stop", "RC.stop\n",
               "RC.stop ", "rc.stop", "RC.track 1,0,3.0,0,0,0,0,0\nRC.start", "stop_STprocess Sinistra", "FS.stop",
               "CM.enableLEDs 0", "RC.resonance 1,0,3.0,0,0,0,0"]


def echo_server():
    """A server that answers everything it gets, and keeps a list: to see what really left."""
    ctx = zmq.Context.instance()
    s = ctx.socket(zmq.REP)
    port = s.bind_to_random_port("tcp://127.0.0.1")
    seen = []

    def loop():
        while True:
            m = s.recv_string()
            seen.append(m)
            s.send_string("{}")
    threading.Thread(target=loop, daemon=True).start()
    return port, seen


def test_lists():
    port, seen = echo_server()
    L = links.Link(("127.0.0.1", port), links.STATE_COMMANDS)
    refused = 0
    for c in REFUSED:
        try:
            L.ask(c, timeout=0.5)
        except links.NotAllowed:
            refused += 1
    ok(refused == len(REFUSED), "state program: %d of %d writing commands refused" % (refused, len(REFUSED)))
    good = 0
    for c in ALLOWED:
        try:
            good += L.ask(c, timeout=1.0) is not None
        except links.NotAllowed:
            print("      refused but should not be:", c)
    ok(good == len(ALLOWED), "state program: %d of %d reading commands sent" % (good, len(ALLOWED)))
    ok(not any(c in seen for c in REFUSED), "nothing refused ever reached the server (%d messages seen)" % len(seen))
    C = links.Link(("127.0.0.1", port), links.CAMERA_COMMANDS)
    n = 0
    for c in CAMERA_REFUSED:
        try:
            C.ask(c, timeout=0.5)
        except links.NotAllowed:
            n += 1
    ok(n == len(CAMERA_REFUSED), "camera program: %d of %d other commands refused" % (n, len(CAMERA_REFUSED)))
    n = 0
    for c in CAMERA_OK:
        try:
            n += C.ask(c, timeout=1.0) is not None
        except links.NotAllowed:
            print("      refused but should not be:", c)
    ok(n == len(CAMERA_OK), "camera program: %d of %d picture commands sent" % (n, len(CAMERA_OK)))
    J = links.Link(("127.0.0.1", port), links.JOG_COMMANDS)
    n, before = 0, len(seen)
    for c in JOG_REFUSED:
        try:
            J.ask(c, timeout=0.5)
            print("      sent but should not be:", repr(c))
        except links.NotAllowed:
            n += 1
    ok(n == len(JOG_REFUSED) and len(seen) == before,
       "jog (command program): %d of %d other commands refused, none reached the server" % (n, len(JOG_REFUSED)))
    n = 0
    for c in JOG_OK:
        try:
            n += J.ask(c, timeout=1.0) is not None
        except links.NotAllowed:
            print("      refused but should not be:", c)
    ok(n == len(JOG_OK), "jog (command program): %d of %d jog commands sent" % (n, len(JOG_OK)))
    # 2026-12-21: the baseline limits, set in the state machine by the command program, and nothing else
    lim_ok = ["baseline_limits", "set_baseline_limits Sinistra 1000.0 1300.0", "set_baseline_limits Dextra 950 1450"]
    lim_refused = ["set_baseline_limits Navis 1000.0 1300.0", "set_baseline_limits Sinistra 1000.0", "goto_range Sinistra 1300",
                   "start_CMalign Sinistra", "set_baseline_limits Sinistra 1000.0 1300.0\nquit", "set_baseline_limits Sinistra -1 1300",
                   "set_baseline_limits Sinistra 1e3 1300", "baseline_limits Sinistra", "quit"]
    Lm = links.Link(("127.0.0.1", port), links.LIMIT_COMMANDS)
    n, before = 0, len(seen)
    for c in lim_refused:
        try:
            Lm.ask(c, timeout=0.5)
            print("      sent but should not be:", repr(c))
        except links.NotAllowed:
            n += 1
    ok(n == len(lim_refused) and len(seen) == before, "limits (command program): %d of %d other commands refused" % (n, len(lim_refused)))
    n = 0
    for c in lim_ok:
        try:
            n += Lm.ask(c, timeout=1.0) is not None
        except links.NotAllowed:
            print("      refused but should not be:", c)
    ok(n == len(lim_ok), "limits (command program): %d of %d sent" % (n, len(lim_ok)))
    ok(links.STATE_COMMANDS.fullmatch("baseline_limits") and not links.STATE_COMMANDS.fullmatch("set_baseline_limits Sinistra 1000 1300"),
       "the state program reads the limits and cannot set them")


def test_no_reply():
    W = fakes.world()
    P = fakes.FakePanel()
    port = fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record"], port, {"PYXIS_VIEW_PANEL_STATUS": P.path})
    get = lambda: json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/frame" % port, timeout=3).read())  # noqa: E731
    try:
        t0 = time.time()
        while True:
            try:
                f = get()
                if f["robots"]["Sinistra"].get("reply") == "ok" and f["robots"]["Navis"].get("reply") == "ok":
                    break
            except Exception:
                pass
            assert time.time() - t0 < 40, "no frame"
            time.sleep(0.3)
        ok(True, "both robots answer")
        W.rc["Sinistra"].silent(8.0)
        t_off = time.time()
        seen_at, navis_ok = None, True
        while time.time() - t_off < 6.0:
            f = get()
            if not f["robots"]["Navis"].get("reply") == "ok":
                navis_ok = False
            if f["robots"]["Sinistra"].get("reply") == "no reply" and seen_at is None:
                seen_at = time.time() - t_off
            time.sleep(0.1)
        ok(seen_at is not None and seen_at <= 2.3, "Sinistra 'no reply' after %s s (plan: 2 s; the frame comes every 0.2 s)" % (None if seen_at is None else round(seen_at, 2)))
        ok(navis_ok, "Navis answered all the time")
        ok(any("Sinistra: no reply" in w for w in f["warnings"]), "a warning says so")
        t1 = time.time()
        back = None
        while time.time() - t1 < 12:
            f = get()
            if f["robots"]["Sinistra"].get("reply") == "ok":
                back = time.time() - t1
                break
            time.sleep(0.2)
        ok(back is not None, "Sinistra back to 'ok' when it answers again")
    finally:
        st.kill()
        W.stop()


def test_recording():
    d = tempfile.mkdtemp(prefix="view3d_rec_")
    try:
        r = raw.Recorder(d, min_free_gb=0.0)
        t0 = time.time()
        written = []
        for i in range(3000):
            rec = (t0 + i * 0.01, "Sinistra.RC" if i % 2 else "FSM", "RC.status" if i % 2 else "fsm_status CM",
                   json.dumps({"i": i, "text": "ünïcode ✓"}) if i % 7 else None, 0.0123 if i % 3 else None)
            r.add(*rec)
            written.append(rec)
        r.close()
        back = raw.read(d)
        same = len(back) == len(written) and all(
            abs(b["t"] - round(w[0], 3)) < 1e-6 and b["src"] == w[1] and b["cmd"] == w[2] and b["reply"] == w[3]
            for b, w in zip(back, written))
        ok(same, "3000 replies read back as written (%d read)" % len(back))
        # a file cut short (the program killed while writing): what came before is still read
        f = sorted(os.path.join(a, b) for a, _, bs in os.walk(d) for b in bs if b.endswith(".jsonl.gz"))[0]
        data = open(f, "rb").read()
        open(f, "wb").write(data[: len(data) // 2])
        half = raw.read(d)
        ok(0 < len(half) < 3000, "a file cut in half: the first %d replies are still read" % len(half))
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    test_lists()
    test_recording()
    test_no_reply()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    sys.exit(1 if fails else 0)
