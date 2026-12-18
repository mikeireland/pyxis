"""Step 8 (plan 11.3): the camera program on the simulated cameras (real picture sizes: Navis's star tracker 3072 x 2048).

    python tests/test_cams.py           (about 3 minutes)

Counted at the simulated camera servers themselves (every getlatestimage they received):
  - with nobody looking at a large picture: each camera at most its small rate (1 a second; Navis's star tracker
    one every 2 s);
  - with a large picture open: at most its large rate (5 a second; Navis's star tracker 1), and it does speed up;
  - the fibre camera with a large picture open: at most 5 a second when no search runs; at most 2 a second when the
    program cannot tell whether a search runs (the state program stopped);
  - a camera whose replies are slow (0.8 s) is asked less and less (interval doubling up to 30 s), and comes back
    when it is quick again;
  - a camera that is not running is asked every 5 s;
  - the rate and age shown agree with what was really received; Dextra's cameras (in repair) are not asked at all;
  - the page shows the small pictures and opens a large one.
"""
import json
import os
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
from page import Page  # noqa: E402

fails = []
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def asked(cam, t0, t1):
    return sum(1 for t, m in list(cam.seen) if t0 <= t < t1 and ".getlatestimage" in m)


def start_cams(W, port, state_port):
    import subprocess
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    out = open(os.path.join(OUT, "view_cams.txt"), "w", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-u", os.path.join(fakes.VIEW, "view_cams.py"), "--fake", W.port_setup, "--port", str(port),
                          "--state-port", str(state_port)], cwd=fakes.VIEW, env=env, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + 20
    while time.time() < end:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/cams" % port, timeout=1).read()
            return p
        except Exception:
            time.sleep(0.3)
    raise RuntimeError("view_cams.py did not start")


def cams(port):
    return {c["name"]: c for c in json.loads(urllib.request.urlopen("http://127.0.0.1:%d/cams" % port, timeout=3).read())["cams"]}


class Viewer:
    """Holds a large stream open, like the page's large picture, and counts the pictures that arrive."""

    def __init__(self, port, name):
        self.n, self.stop = 0, False
        self.r = urllib.request.urlopen("http://127.0.0.1:%d/cam/%s/large" % (port, name), timeout=10)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while not self.stop:
                line = self.r.readline()
                if not line:
                    return
                if line.startswith(b"--pyxisframe"):
                    self.n += 1
        except Exception:
            pass                    # closed

    def close(self):
        self.stop = True
        self.r.close()


def main():
    W = fakes.world()
    fakes.add_pictures(W)
    for cam, frames in ((W.cst, 1), (W.fst, 1), (W.cm, 0), (W.fi, 0), (W.sc, 0)):
        cam.connected, cam.frames = True, frames
    P = fakes.FakePanel()
    sport, cport = fakes.free_port(), fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cams-port", str(cport)], sport, {"PYXIS_VIEW_PANEL_STATUS": P.path})
    cp = start_cams(W, cport, sport)
    try:
        time.sleep(6)
        c = cams(cport)
        ok(set(c) == {"Sinistra_ST", "Navis_ST", "Sinistra_CM", "FI", "SC"}, "cameras: %s (none of Dextra's)" % ", ".join(sorted(c)))
        # A: nobody looking at a large picture
        t0 = time.time()
        time.sleep(20)
        t1 = time.time()
        for cam, name, most in ((W.cst, "Sinistra_ST", 1.0), (W.fst, "Navis_ST", 0.5), (W.cm, "Sinistra_CM", 1.0), (W.fi, "FI", 1.0), (W.sc, "SC", 1.0)):
            r = asked(cam, t0, t1) / (t1 - t0)
            ok(r <= most * 1.1 and r >= most * 0.6, "%s small pictures only: %.2f a second (at most %.1f)" % (name, r, most))
        c = cams(cport)
        ok(all(v["age_s"] is not None and v["age_s"] < 3 for v in c.values()), "every camera has a picture less than 3 s old")
        r_cst = asked(W.cst, t1 - 10, t1) / 10.0
        ok(abs(c["Sinistra_ST"]["fps"] - r_cst) < 0.3, "the rate shown (%.2f) is what was received (%.2f)" % (c["Sinistra_ST"]["fps"], r_cst))
        # B: large pictures open
        for cam, name, most in ((W.cst, "Sinistra_ST", 5.0), (W.fst, "Navis_ST", 1.0), (W.fi, "FI", 5.0)):
            v = Viewer(cport, name)
            time.sleep(2)
            t0 = time.time()
            time.sleep(10)
            t1 = time.time()
            v.close()
            r = asked(cam, t0, t1) / (t1 - t0)
            ok(r <= most * 1.1 and r >= min(most, 1.0) * 0.8 and (most <= 1.0 or r > 1.5),
               "%s large picture open: %.2f a second (at most %.1f); %d pictures arrived" % (name, r, most, v.n))
        time.sleep(3)
        t0 = time.time()
        time.sleep(8)
        r = asked(W.cst, t0, time.time()) / (time.time() - t0)
        ok(r <= 1.1, "large picture closed: back to %.2f a second" % r)
        # C: a slow camera
        old = W.cm.handle

        def slow(m):
            if ".getlatestimage" in m:
                time.sleep(0.8)
            return old(m)
        W.cm.handle = slow
        t0 = time.time()
        time.sleep(45)
        t1 = time.time()
        n = asked(W.cm, t0, t1)
        c = cams(cport)
        ok(n <= 8 and c["Sinistra_CM"]["slowed"], "a camera answering in 0.8 s: asked %d times in 45 s, interval now %.0f s" % (n, c["Sinistra_CM"]["interval_s"]))
        W.cm.handle = old
        t0 = time.time()
        time.sleep(60)
        c = cams(cport)
        n = asked(W.cm, t0 + 45, time.time())
        ok(not c["Sinistra_CM"]["slowed"] and n >= 8, "quick again: back to normal (%d pictures in the last 15 s)" % n)
        # D: a camera that is not running
        W.sc.frames = None
        time.sleep(3)
        t0 = time.time()
        time.sleep(20)
        n = asked(W.sc, t0, time.time())
        c = cams(cport)
        ok(n <= 5 and "not running" in (c["SC"]["state"] or ""), "camera not running: asked %d times in 20 s; shows '%s'" % (n, c["SC"]["state"]))
        W.sc.frames = 0
        # E: the fibre camera when nobody can say whether a search runs (the state program gone): at most 2 a second
        st.kill()
        st.wait(5)
        time.sleep(3)
        v = Viewer(cport, "FI")
        time.sleep(3)
        t0 = time.time()
        time.sleep(10)
        r = asked(W.fi, t0, time.time()) / (time.time() - t0)
        v.close()
        ok(r <= 2.2 and r > 1.4, "fibre camera, large open, search state unknown: %.2f a second (at most 2)" % r)
        # F: the page
        st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cams-port", str(cport)], sport, {"PYXIS_VIEW_PANEL_STATUS": P.path})
        with Page("http://127.0.0.1:%d/" % sport) as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame")
            n = p.wait_for("[...document.querySelectorAll('#strip img')].filter(i => i.naturalWidth > 0).length >= 5 && "
                           "[...document.querySelectorAll('#strip img')].filter(i => i.naturalWidth > 0).length", timeout=20)
            ok(n >= 5, "the page shows %s small pictures" % n)
            p.eval("document.querySelectorAll('#strip .cam')[0].click()")
            ok(bool(p.wait_for("document.getElementById('bigimg').naturalWidth > 300", timeout=10)), "a click opens the large picture")
            time.sleep(2)
            p.shot(os.path.join(OUT, "cams_large.png"))
            p.eval("window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
            ok(p.eval("document.getElementById('big').style.display") == "none", "Esc closes it")
            time.sleep(4)
            ok(all(v["large_open"] == 0 for v in cams(cport).values()), "and the large stream stops with it")
            p.shot(os.path.join(OUT, "cams_strip.png"))
            errors = [x for x in p.console if "EXCEPTION" in x]
            ok(not errors, "no errors on the page %s" % errors[:3])
    finally:
        for proc in (st, cp):
            try:
                proc.kill()
            except Exception:
                pass
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
