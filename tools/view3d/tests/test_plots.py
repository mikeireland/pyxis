"""Step 7 (plan 11.3): the two small plots, on a whole simulated run from 'track' to 'light into the fibre'.

    python tests/test_plots.py          (about 6 minutes; screenshots of the page go to tests/out/)

  - the search plot: every point the search server commanded (FS.status: ref_pix - centre, x 14.2"/px) is on the
    plot's path, in the same order;
  - the fibre camera plot: the spot's distance to the target (pixels) agrees with the simulated truth (the world's
    own spot on the fibre camera at that moment);
  - the page draws both plots without an error, and the stage line goes setup -> track -> ... -> fibre.
The run is autopilot.py (star_to_fibre.py before the aggressive-optimisation branch) on world.py (real state machine,
plate solvers and search server; simulated robots and cameras), the same as ../sim.
"""
import json
import math
import os
import statistics
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
from page import Page  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
fails = []
ST_ARCSEC = 14.2


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    port = fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record"], port, {"PYXIS_VIEW_PANEL_STATUS": P.path})
    tool = os.path.join(fakes.CFG["pyxis_repo"], "tools", "night", "autopilot.py")
    log = open(os.path.join(OUT, "plots_autopilot.txt"), "w", encoding="utf-8")
    run = None
    get = lambda: json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/frame" % port, timeout=3).read())  # noqa: E731
    fs_points, spot_pairs, stages, shots, best, dets = [], [], [], set(), [], {}
    try:
        t0 = time.time()
        while time.time() - t0 < 40:
            try:
                if get().get("robots", {}).get("Navis", {}).get("pointing"):
                    break
            except Exception:
                pass
            time.sleep(0.3)
        run = subprocess.Popen([sys.executable, "-u", tool, "run", "--target", "%.5f,%.5f" % W.star, "--name", "Test star", "--go"],
                               env=W.env(), stdout=log, stderr=subprocess.STDOUT)
        with Page("http://127.0.0.1:%d/" % port) as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.sky")
            t_fibre = None
            t0 = time.time()
            while time.time() - t0 < 540:
                f = get()
                if not stages or stages[-1] != f["stage"]:
                    stages.append(f["stage"])
                    print("      stage %s at %.0f s" % (f["stage"], time.time() - t0), flush=True)
                fs = W.ask(W.fs_port, "FS.status", 1000)
                if isinstance(fs, dict) and fs.get("state") == "SEARCHING" and fs.get("centre") and fs.get("ref_pix"):
                    pt = ((fs["ref_pix"][0] - fs["centre"][0]) * ST_ARCSEC, (fs["ref_pix"][1] - fs["centre"][1]) * ST_ARCSEC)
                    if not fs_points or math.hypot(pt[0] - fs_points[-1][0], pt[1] - fs_points[-1][1]) > 0.5:
                        fs_points.append(pt)
                sp = (f.get("search") or {}).get("path") or []
                if len(sp) >= len(best):
                    best = sp
                spot = (f.get("fiber") or {}).get("spots", {}).get("Sinistra")
                det = (fs or {}).get("detection") if isinstance(fs, dict) else None
                truth = W.fi.spot()
                if det and det.get("found") and det.get("t") not in dets:
                    tx, ty = W.fi.target[2]
                    xs, ys = det.get("x_seen", det.get("x")), det.get("y_seen", det.get("y"))
                    tru = math.hypot(truth[0] - tx, truth[1] - ty) if truth is not None else None
                    dets[det["t"]] = (xs, ys, math.hypot(xs - tx, ys - ty), tru, time.time() - float(det["t"]) < 0.6, fs.get("state"))
                if spot and spot.get("t") in dets:
                    xs, ys, d_off, tru, fresh, state = dets[spot["t"]]
                    ftx, fty = f["fiber"]["targets"]["Sinistra"]
                    wtx, wty = W.fi.target[2]
                    spot_pairs.append((math.hypot(spot["x"] - xs, spot["y"] - ys), d_off, tru, fresh, state, f["stage"],
                                       math.hypot(ftx - wtx, fty - wty), abs(spot["off_px"] - math.hypot(spot["x"] - ftx, spot["y"] - fty))))
                if f["stage"] in ("search", "fibre") and f["stage"] not in shots:
                    shots.add(f["stage"])
                    time.sleep(1.0)
                    p.shot(os.path.join(OUT, "plots_%s.png" % f["stage"]))
                if f["stage"] == "fibre" and t_fibre is None:
                    t_fibre = time.time()
                if t_fibre and time.time() - t_fibre > 30:
                    p.shot(os.path.join(OUT, "plots_fibre_late.png"))
                    last = f
                    break
                time.sleep(0.25)
            else:
                last = get()
            errors = [c for c in p.console if "EXCEPTION" in c]
            ok(not errors, "no errors on the page while it drew the run %s" % errors[:3])
        ok("fibre" in stages, "the run reached 'light into the fibre' (stages %s)" % " -> ".join(stages))
        ok(stages[:1] in (["setup"], ["track"]) and "search" in stages, "stages in order: %s" % " -> ".join(stages))
        # the search path
        frame_path = [tuple(q) for q in best]          # the longest path the frames carried during the search
        # the spiral's own points (on its 5-pixel grid); the first move from where the star was to the spiral's middle
        # goes in short steps the search passes in under a second, and the path may start at any of them
        grid = 5.0 * ST_ARCSEC
        fs_points = [q for q in fs_points if all(abs(v / grid - round(v / grid)) < 0.01 for v in q)]
        missing = [q for q in fs_points if not any(math.hypot(q[0] - r[0], q[1] - r[1]) < 0.5 for r in frame_path)]
        if missing:
            print("      commanded:", [(round(a), round(b)) for a, b in fs_points])
            print("      path     :", [(round(a), round(b)) for a, b in frame_path])
        ok(len(fs_points) >= 2 and not missing, "search plot: all %d spiral points the search server went to are on the path (%d missing; path %d points)" % (len(fs_points), len(missing), len(frame_path)))
        # in the same order: each commanded point found on the path after the one before (the path may visit a point twice)
        j, in_order = 0, True
        for q in fs_points:
            while j < len(frame_path) and math.hypot(q[0] - frame_path[j][0], q[1] - frame_path[j][1]) >= 0.5:
                j += 1
            if j >= len(frame_path):
                in_order = False
                break
        ok(in_order, "and in the same order")
        # the fibre camera spot
        if spot_pairs:
            same = [q[0] for q in spot_pairs]
            ok(max(same) < 0.05, "fibre plot: the spot is where the search server saw it, to %.3f px (%d frames)" % (max(same), len(same)))
            inner = [q[7] for q in spot_pairs]
            ok(max(inner) < 0.01, "and its distance is measured to the target drawn beside it")
            lag = [q[6] for q in spot_pairs]
            good = sum(v < 0.05 for v in lag) / len(lag)
            ok(good > 0.85, "the target drawn is the fibre camera's current target in %.0f %% of the frames (it moves during the fibre scan; read every second)" % (100 * good))
            hold = [abs(q[1] - q[2]) for q in spot_pairs if q[3] and q[2] is not None and q[4] == "HOLDING"]
            if hold:
                ok(statistics.median(hold) < 1.5, "and agrees with the simulated truth while holding: median %.2f px, worst %.2f px (%d fresh detections)" % (
                    statistics.median(hold), max(hold), len(hold)))
            else:
                ok(False, "no fresh detection while holding")
            moving = [abs(q[1] - q[2]) for q in spot_pairs if q[3] and q[2] is not None and q[4] in ("SEARCHING", "VERIFYING", "CENTRING")]
            if moving:
                print("      while the search moves the robot: median %.1f px off the truth (the picture is up to 0.6 s old and the spot moves)" % statistics.median(moving))
        else:
            ok(False, "fibre plot: no spot seen")
    finally:
        if run is not None and run.poll() is None:
            subprocess.call([sys.executable, "-u", tool, "stop"], env=W.env(), stdout=log, stderr=subprocess.STDOUT, timeout=60)
            run.kill()
        st.kill()
        W.stop()
        log.close()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
