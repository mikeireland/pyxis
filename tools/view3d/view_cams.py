"""The camera program of the 3-D view (plan 9): fetches pictures from the camera servers the way the old GUI does
(getlatestimage), but never more often than the limits in view3d_config.toml [cams], and serves them to the page.

    python view_cams.py                       the robots' cameras (read-only)
    python view_cams.py --fake PORT_SETUP     a simulated Pyxis on this PC (every address must be 127.0.0.1)

Limits (plan 9.2): one request in flight per camera; a small picture every small_every_s; while someone has the large
picture of that camera open, at most large_per_s a second (the fibre camera at most fi_max_while_search while the
search, the hold or the fine lock runs, because the search reads the same camera); a reply slower than slow_s doubles
the interval, up to max_interval_s, and each quick reply divides it by 4 again. A camera that is
not running is asked every not_running_s. 2026-12-21: a camera can have a slow_s of its own (Navis's star tracker:
its 3072 x 2048 picture takes some 0.55 s on the laptop, and with 0.5 s for all it was slowed down to one picture in
30 s); and a camera is never asked again sooner than its last reply took (busy at most half the time), whatever its
interval. Only the commands in links.CAMERA_COMMANDS can be sent.

HTTP on 127.0.0.1 only:
    /cams                    JSON: every camera, its pictures per second, the age of its last picture, its state
    /cam/NAME/small|large    multipart JPEG (an <img> shows it); the large stream is what makes the large pictures
Runs at IDLE priority: the panel, the state machine and the state program always come first.
"""
import argparse
import asyncio
import json
import os
import sys
import threading
import time
import urllib.request

import numpy as np
from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import links  # noqa: E402
from view_state import lower_priority  # noqa: E402

BOUNDARY = "pyxisframe"
SMALL_W = 240


def decode(reply):
    """(8-bit image, None) from a getlatestimage reply, or (None, the camera's own words)."""
    if reply is None:
        return None, "no reply"
    import cv2
    try:
        d = json.loads(reply)
        if isinstance(d, str):
            d = json.loads(d)
        data = np.asarray(d["Image"]["data"], dtype=np.uint8)
    except (ValueError, TypeError, KeyError):
        text = reply.strip().strip('"')
        return None, text[:80] or "no picture"
    img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None, "picture could not be read"
    if img.dtype != np.uint8:
        img = (img / 256).astype(np.uint8)
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img, None


def jpeg(img, width=None, quality=80):
    import cv2
    if width and img.shape[1] > width:
        h = max(1, int(round(img.shape[0] * width / img.shape[1])))
        img = cv2.resize(img, (width, h), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else None


class Camera:
    """One camera: one thread, one request in flight."""

    def __init__(self, name, c, addr, glob, busy):
        self.name, self.c, self.addr, self.glob, self.busy = name, c, addr, glob, busy
        self.label = c.get("label", name)
        self.binning = 2 if c["command"].strip().endswith(",1") else 1
        self.base = float(c.get("small_every_s", 1.0))
        self.slow_factor = 1.0          # doubles after a slow reply
        self.viewers_large = 0
        self.small, self.large = None, None          # (t, jpeg bytes)
        self.size = None
        self.state = "starting"
        self.got = []                   # times of pictures received (for the rate shown)
        self.asked = []                 # times of requests (the tests count them here too)
        self.cond = threading.Condition()
        self.closing = False

    def interval(self):
        if self.state not in (None, "starting") and self.state != "":
            base = max(self.base, float(self.glob.get("not_running_s", 5.0)))
        elif self.viewers_large > 0:
            per_s = float(self.c.get("large_per_s", 1.0))
            if self.name == "FI" and self.busy():
                per_s = min(per_s, float(self.glob.get("fi_max_while_search", 2.0)))
            base = min(self.base, 1.0 / per_s)
        else:
            base = self.base
        return min(float(self.glob.get("max_interval_s", 30.0)), base * self.slow_factor)

    def run(self):
        link = links.Link(self.addr, links.CAMERA_COMMANDS)
        nxt = 0.0
        while not self.closing:
            now = time.monotonic()
            if now < nxt:
                with self.cond:
                    self.cond.wait(min(0.2, nxt - now))     # woken early when a large viewer arrives
                continue
            t0 = time.monotonic()
            self.asked.append(time.time())
            del self.asked[:-2000]
            try:
                reply = link.ask(self.c["command"], timeout=max(2.0, self.slow_s() * 8))
            except links.NotAllowed:
                self.state = "command not allowed"
                return
            dt = time.monotonic() - t0
            img, why = decode(reply)
            if img is not None:
                t = time.time()
                self.size = [int(img.shape[1]), int(img.shape[0])]
                small = jpeg(img, SMALL_W, 70)
                large = jpeg(img, None, 85) if self.viewers_large > 0 else None
                with self.cond:
                    self.small = (t, small)
                    if large:
                        self.large = (t, large)
                    self.cond.notify_all()
                self.state = ""
                self.got.append(t)
                del self.got[:-200]
            else:
                self.state = why
            nxt = self.after(t0, dt)
        link.close()

    def slow_s(self):
        """A reply slower than this is slow: the camera's own slow_s, else the [cams] one (2026-12-21)."""
        return float(self.c.get("slow_s", self.glob.get("slow_s", 0.5)))

    def after(self, t0, dt):
        """A request sent at t0 (time.monotonic()) took dt s: when to send the next. A slow reply doubles the interval
        (up to max_interval_s), a quick one divides it by 4 again; and never sooner than dt after the reply came, so
        that a camera that is slow to send its picture is busy at most half the time."""
        if dt > self.slow_s():
            self.slow_factor = min(self.slow_factor * 2.0, 64.0)
        elif self.slow_factor > 1.0:
            self.slow_factor = max(1.0, self.slow_factor / 4.0)     # quick again: back in a few steps
        return max(t0 + self.interval(), t0 + 2.0 * dt)

    def wake(self):
        with self.cond:
            self.cond.notify_all()

    def info(self, now):
        recent = [t for t in self.got if now - t < 10.0]
        rate = (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) > 2 and recent[-1] > recent[0] else 0.0
        age = None if self.small is None else now - self.small[0]
        return {"name": self.name, "label": self.label, "fps": round(rate, 2), "age_s": None if age is None else round(age, 2),
                "state": self.state, "size": self.size, "binning": self.binning, "large_open": self.viewers_large,
                "fps_large": round(rate, 2) if self.viewers_large else None, "interval_s": round(self.interval(), 2),
                "slowed": self.slow_factor > 1.0}


class App:
    def __init__(self, args):
        self.cfg = links.load_config(args.config)
        self.setup = links.Setup(self.cfg, port_setup=args.fake, require_local=bool(args.fake))
        glob = {k: v for k, v in self.cfg.get("cams", {}).items() if not isinstance(v, dict)}
        active = set(links.active(self.cfg))
        self.page_origin = "http://127.0.0.1:%d" % int(args.state_port or self.cfg.get("ports", {}).get("state", 8770))
        self.state_url = self.page_origin + "/api/frame"
        self._busy = (0.0, True)
        self.cams = {}
        for name, c in self.cfg.get("cams", {}).items():
            if not isinstance(c, dict):
                continue
            if c.get("robot") and c["robot"] not in active:
                continue                    # a robot in repair or absent: its cameras are not asked
            if c["server"] not in self.setup.addr:
                continue
            self.cams[name] = Camera(name, c, self.setup.addr[c["server"]], glob, self.busy)

    def busy(self):
        """Is the search, hold or fine lock running? Asked of the state program, at most every 2 s; when it
        cannot tell, assume yes (the lower limit)."""
        t, v = self._busy
        if time.monotonic() - t < 2.0:
            return v
        try:
            f = json.loads(urllib.request.urlopen(self.state_url, timeout=0.5).read())
            v = f.get("stage") in ("search", "fibre")
        except Exception:
            v = True
        self._busy = (time.monotonic(), v)
        return v

    def start(self):
        for cam in self.cams.values():
            threading.Thread(target=cam.run, daemon=True, name="cam " + cam.name).start()

    def cors(self, resp):
        resp.headers["Access-Control-Allow-Origin"] = self.page_origin
        resp.headers["Cache-Control"] = "no-store"
        return resp

    async def list(self, request):
        now = time.time()
        return self.cors(web.json_response({"cams": [c.info(now) for c in self.cams.values()], "t": now}))

    async def stream(self, request):
        cam = self.cams.get(request.match_info["name"])
        size = request.match_info["size"]
        if cam is None or size not in ("small", "large"):
            raise web.HTTPNotFound()
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=" + BOUNDARY,
                                           "Cache-Control": "no-store", "Access-Control-Allow-Origin": self.page_origin})
        await resp.prepare(request)
        if size == "large":
            cam.viewers_large += 1
            cam.wake()
        sent = None
        try:
            while True:
                pic = cam.large if size == "large" else cam.small
                if size == "large" and pic is None:
                    pic = cam.small                 # until the first large one comes
                if pic is not None and pic[0] != sent:
                    sent = pic[0]
                    body = pic[1]
                    await resp.write(b"--" + BOUNDARY.encode() + b"\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(body)
                                     + body + b"\r\n")
                await asyncio.sleep(0.05 if size == "large" else 0.2)
        except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            if size == "large":
                cam.viewers_large = max(0, cam.viewers_large - 1)
        return resp


@web.middleware
async def local_only(request, handler):
    if request.remote not in ("127.0.0.1", "::1"):
        raise web.HTTPForbidden()
    return await handler(request)


def make_app(app):
    a = web.Application(middlewares=[local_only])
    a.router.add_get("/cams", app.list)
    a.router.add_get("/cam/{name}/{size}", app.stream)

    async def start(_):
        app.start()
    a.on_startup.append(start)
    return a


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--fake", metavar="PORT_SETUP")
    p.add_argument("--config", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--state-port", type=int, default=None, help="the state program's port (the page's origin)")
    args = p.parse_args(argv)
    lower_priority("idle")
    app = App(args)
    port = args.port or int(app.cfg.get("ports", {}).get("cams", 8771))
    web.run_app(make_app(app), host="127.0.0.1", port=port, print=None, access_log=None)


if __name__ == "__main__":
    main()
