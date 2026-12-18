"""Helpers for the tests: the simulated Pyxis of the repository (../sim/world.py: real
state machine, plate solvers and search server; simulated robots and cameras, all on 127.0.0.1), a fake panel status
file, and the view's programs started as on the night.
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW = os.path.dirname(HERE)
sys.path.insert(0, VIEW)
import links  # noqa: E402

CFG = links.load_config()
CHAIN = os.path.join(VIEW, "sim")
sys.path.insert(0, CHAIN)


def world(**k):
    """A started World with the simulated sky on."""
    import world as w
    W = w.World(**k)
    W.start()
    W.sim_sky_on()
    return W


class FakePanel:
    """Writes a status.json like the panel's, every 0.5 s. estop: None or a dict like the panel's. Given the simulated
    world, it also asks its state machine about Sinistra's alignment every 2 s, as the panel does, and writes align.on."""

    def __init__(self, world=None):
        self.path = os.path.join(tempfile.mkdtemp(prefix="pyxis_view_panel_"), "status.json")
        self.estop = None
        self.running = True
        self.align_on = None
        if world is not None:
            threading.Thread(target=self._align, args=(world,), daemon=True).start()
        threading.Thread(target=self._loop, daemon=True).start()

    def _align(self, W):
        while True:
            r = W.ask(W.fsm_port, "fsm_status CM")
            if r is not None and "'Sinistra'" in r:
                self.align_on = "'Sinistra': <CoarseMetState.STOP" not in r
            time.sleep(2.0)

    def _loop(self):
        while True:
            if self.running:
                d = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "estop": self.estop, "robots": {},
                     "align": {"on": self.align_on, "title": "", "note": "", "lr": None, "ud": None, "d": None}}
                try:
                    with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                        json.dump(d, f)
                    os.replace(self.path + ".tmp", self.path)
                except OSError:
                    pass                # as the panel: a write that fails is simply the next one
            time.sleep(0.5)

    def press(self, result="stopped"):
        self.estop = {"pressed": time.strftime("%H:%M:%S"), "result": result, "robots": {}}


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_state(args, port, env_extra=None, log=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", **(env_extra or {}))
    out = open(log or os.path.join(tempfile.gettempdir(), "view_state_%d.txt" % port), "w", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-u", os.path.join(VIEW, "view_state.py"), "--port", str(port)] + list(args),
                         cwd=VIEW, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + 30
    while time.time() < end:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/frame" % port, timeout=1).read()
            return p
        except Exception:
            time.sleep(0.3)
    p.kill()
    raise RuntimeError("view_state.py did not start, see %s" % out.name)


def frame(port):
    with urllib.request.urlopen("http://127.0.0.1:%d/api/frame" % port, timeout=3) as r:
        return json.loads(r.read().decode("utf-8"))


def add_pictures(W, real_sizes=True, cache=False):
    """Gives the simulated star trackers, coarse metrology and science cameras a getlatestimage (world.py has it only
    for the fibre camera), answering like the real servers: PNG of the 8-bit picture, halved when binning is 1, in
    JSON-in-JSON; 'Camera not running!' when not running. real_sizes: Navis's star tracker 3072 x 2048.
    cache: make 8 replies of each kind once and hand them out in turn (tests/stress.py: on the robots the camera servers
    are C++ programs on their own computers; here making a picture would take this test's Python, the simulated robots'
    and the state machine's servers with it)."""
    import cv2
    import numpy as np
    if real_sizes:
        W.fst.params.update(width=3072, height=2048)
    rng = np.random.default_rng(1)

    def wrap(cam):
        old = cam.handle
        base = {}

        made = {}

        def handle(m):
            if m.split()[0].endswith(".getlatestimage"):
                if cam.frames is None:
                    return '"Camera not running!"'
                comp, binning = (int(v) for v in m.split()[1].split(","))
                if cache:
                    k = (int(cam.params["width"]), int(cam.params["height"]), comp, binning)
                    if k not in made:
                        made[k] = [picture(comp, binning, t=7.0 * i) for i in range(8)]
                    v = made[k]
                    v.append(v.pop(0))
                    return v[0]
                return picture(comp, binning)
            return old(m)

        def picture(comp, binning, t=None):
            if True:
                w, h = int(cam.params["width"]), int(cam.params["height"])
                key = (w, h)
                if key not in base:
                    base[key] = np.clip(rng.normal(3.0, 1.0, (h, w)), 0, 255).astype(np.uint8)
                img = base[key].copy()
                t = time.time() if t is None else t
                for k in range(6):                      # a few stars drifting slowly
                    x = int((0.15 + 0.13 * k) * w + 3 * math.sin(t / 7 + k)) % w
                    y = int((0.2 + 0.1 * k) * h + 3 * math.cos(t / 5 + k)) % h
                    cv2.circle(img, (x, y), 3, 200 - 20 * k, -1)
                if binning:
                    img = cv2.resize(img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
                png = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, comp])[1]
                return json.dumps(json.dumps({"Image": {"data": png.ravel().tolist(), "rows": img.shape[0], "cols": img.shape[1]}}))
        cam.handle = handle

    for cam in (W.fst, W.cst, W.cm, W.sc):
        wrap(cam)
