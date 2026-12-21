"""The state program of the 3-D view (plan 3): reads the servers (or a fake Pyxis, or a replay), records every reply,
makes a frame 5 times a second and sends it to the page over a WebSocket. Serves the page itself.

    python view_state.py                       the robots (read-only)
    python view_state.py --fake PORT_SETUP     a simulated Pyxis on this PC (every address must be 127.0.0.1)
    python view_state.py --replay FILE|FOLDER  a recording, or tools/make_night.py's night [--speed 5] [--start UNIX]

Only on 127.0.0.1. Runs below normal priority, so that the panel always comes first. It sends nothing that changes
anything: links.STATE_COMMANDS is the whole list of what it may send. The two safety switches (2026-12-21) are the
command program's: it sends them here (POST /api/switches), and the frame and the card's checks show them.
"""
import argparse
import asyncio
import json
import math
import os
import sys
import time

from aiohttp import web, WSMsgType

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checks   # noqa: E402
import links    # noqa: E402
from lookup import Lookup             # noqa: E402
from model import Model, load_stars   # noqa: E402
from raw import Recorder               # noqa: E402
from store import Store                # noqa: E402

FRAMES_PER_S = 5.0


def lower_priority(level="below"):
    """Windows: BELOW_NORMAL_PRIORITY_CLASS (0x4000) or IDLE_PRIORITY_CLASS (0x40)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000 if level == "below" else 0x40)
    except Exception:
        pass


def clean(o):
    """JSON without NaN or tuples."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    return o


class App:
    def __init__(self, args):
        self.cfg = links.load_config(args.config)
        self.store = Store()
        self.args = args
        if args.replay:
            from sources.replay import ReplaySource
            self.source = ReplaySource(self.store, args.replay, args.speed, args.start, loop=args.loop)
            self.recorder = None
            mode = "replay"
        else:
            from sources.live import LiveSource
            rec_cfg = self.cfg.get("record", {})
            on = rec_cfg.get("on", True) and not args.no_record
            folder = os.path.join(HERE, "recordings" if not args.fake else os.path.join("recordings", "test"))
            self.recorder = Recorder(folder, rec_cfg.get("min_free_gb", 20.0), on)
            self.source = LiveSource(self.cfg, self.store, self.recorder, port_setup=args.fake, require_local=bool(args.fake))
            mode = "test" if args.fake else "live"
        self.stars = load_stars()
        self.model = Model(self.cfg, self.store, mode, self.stars)
        self.lookup = Lookup(self.cfg, self.stars, fake=bool(args.fake))   # 2026-12-21: names not in the local list
        self.frame = None
        self.text = "null"
        self.clients = set()
        self.token = os.environ.get("PYXIS_VIEW_TOKEN", "")
        self.test_star = None       # with --fake only: PYXIS_VIEW_TEST_STAR = "ra,dec,name" (dry_run.py)
        if args.fake and os.environ.get("PYXIS_VIEW_TEST_STAR"):
            ra, dec, name = os.environ["PYXIS_VIEW_TEST_STAR"].split(",", 2)
            self.test_star = {"ra": float(ra), "dec": float(dec), "name": name, "mag": 1.0, "also": ["Test"]}

    def now(self):
        return self.source.now()

    async def ticker(self):
        period = 1.0 / FRAMES_PER_S
        while True:
            t0 = time.monotonic()
            try:
                f = self.model.frame(self.now())
                f["lang"] = (self.cfg.get("_saved") or {}).get("lang", "en")     # English or 中文, set in the window
                if self.recorder is not None:
                    f["recording"] = {"on": self.recorder.on, "why": self.recorder.stopped_why, "lines": self.recorder.lines}
                ports = self.cfg.get("ports", {})
                if f["mode"] == "live":
                    f["cmd_port"] = self.args.cmd_port or ports.get("command", 8772)
                else:       # no command program in a replay; in a test only if the harness started one
                    f["cmd_port"] = self.args.cmd_port if f["mode"] == "test" else None
                f["cams_port"] = self.args.cams_port or ports.get("cams", 8771)
                if self.args.replay:
                    f["replay"] = {"from": self.source.t_first, "to": self.source.t_last, "speed": self.source.speed}
                if f["mode"] == "test" and self.test_star:
                    f["test_star"] = self.test_star     # a dry run: the simulated sky's star, findable in the search box
                self.frame = f
                self.text = json.dumps(clean(f), ensure_ascii=False, separators=(",", ":"))
            except Exception as e:      # one bad reply must not stop the frames
                import traceback
                traceback.print_exc()
                self.text = json.dumps({"error": repr(e), "t": self.now()})
            for ws in list(self.clients):
                if not ws.closed and ws._busy is False:
                    ws._busy = True
                    asyncio.ensure_future(self._send(ws, self.text))
            await asyncio.sleep(max(0.01, period - (time.monotonic() - t0)))

    async def _send(self, ws, text):
        try:
            await ws.send_str(text)
        except Exception:
            pass
        finally:
            ws._busy = False        # a slow page gets fewer frames, never a queue

    async def ws_handler(self, request):
        ws = web.WebSocketResponse(heartbeat=10.0, max_msg_size=1 << 20)
        await ws.prepare(request)
        ws._busy = False
        self.clients.add(ws)
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    m = json.loads(msg.data)
                except ValueError:
                    continue
                if m.get("type") == "lookup":       # SIMBAD can take seconds: the frames go on meanwhile
                    asyncio.ensure_future(self.lookup_reply(ws, m))
                    continue
                reply = self.handle(m)
                if reply is not None:
                    await ws.send_str(json.dumps(clean(reply), ensure_ascii=False))
        finally:
            self.clients.discard(ws)
        return ws

    def handle(self, m):
        kind = m.get("type")
        if kind == "baseline":
            try:
                v = round(float(m.get("m")), 3)
            except (TypeError, ValueError):
                return {"type": "baseline", "ok": False, "message": "not a number"}
            if not 0.5 <= v <= 2.5:
                return {"type": "baseline", "ok": False, "message": "0.5 to 2.5 m"}
            self.model.baseline_m = v
            try:
                links.save_setting(self.cfg, "baseline_m", v)
            except OSError:
                pass
            return {"type": "baseline", "ok": True, "m": v}
        if kind == "lang":                      # the language of the page (web/js/i18n.js); saved like the baseline
            v = m.get("lang")
            if v not in ("en", "zh"):
                return {"type": "lang", "ok": False}
            try:
                links.save_setting(self.cfg, "lang", v)
            except OSError:
                self.cfg.setdefault("_saved", {})["lang"] = v
            return {"type": "lang", "ok": True, "lang": v}
        if kind == "check":
            return dict(self.check(m), type="card", id=m.get("id"))
        return None

    async def lookup_reply(self, ws, m):
        """A star name that the page's list does not have: lookups.json, else SIMBAD (lookup.py). Only reads."""
        try:
            out = await asyncio.get_running_loop().run_in_executor(None, self.lookup.find, m.get("name"))
        except Exception as e:      # never let a lookup take the state program down
            out = {"ok": False, "why": "failed", "detail": repr(e)[:300]}
        out.update(type="lookup", id=m.get("id"), name=m.get("name"))
        try:
            await ws.send_str(json.dumps(clean(out), ensure_ascii=False))
        except Exception:
            pass

    async def api_lookups(self, request):
        """The stars looked up before, for the page's name list."""
        return web.Response(text=json.dumps(clean(self.lookup.known()), ensure_ascii=False), content_type="application/json",
                            headers={"Cache-Control": "no-store"})

    def check(self, m):
        f = self.frame or self.model.frame(self.now())
        star = {"ra": m.get("ra"), "dec": m.get("dec"), "name": m.get("name"), "mag": m.get("mag")}
        return checks.card(f, self.model.site, self.cfg, star, self.now())

    # ------------------------------------------------------------------ plain HTTP
    async def index(self, request):
        with open(os.path.join(HERE, "web", "index.html"), encoding="utf-8") as f:
            html = f.read()
        give = self.model.mode == "live" or (self.model.mode == "test" and self.model.test_tracking)
        html = html.replace("__TOKEN__", self.token if give else "")
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})

    async def api_switches(self, request):
        """From view_command.py (2026-12-21): its two safety switches, every second. Only with the token, and only from
        a command program of this program's own mode (a live one never sets a test view's switches, nor the reverse)."""
        try:
            b = json.loads(await request.text())
        except ValueError:
            raise web.HTTPBadRequest()
        if not self.token or b.get("token") != self.token:
            raise web.HTTPForbidden()
        if b.get("mode") != self.model.mode:
            return web.json_response({"ok": False, "message": "not this mode"})
        self.model.take_switches(b.get("tracking") is True, b.get("jog") is True)
        return web.json_response({"ok": True})

    async def api_frame(self, request):
        return web.Response(text=self.text, content_type="application/json")

    async def api_check(self, request):
        """For view_command.py: the checks, made again now. Only from this PC."""
        if request.remote not in ("127.0.0.1", "::1"):
            raise web.HTTPForbidden()
        q = request.query
        try:
            m = {"ra": float(q["ra"]), "dec": float(q["dec"]), "name": q.get("name", ""), "mag": q.get("mag")}
        except (KeyError, ValueError):
            raise web.HTTPBadRequest()
        f = self.model.frame(self.now())
        out = checks.card(f, self.model.site, self.cfg, m, self.now())
        out["frame_t"] = f["t"]
        out["mode"] = f["mode"]
        return web.Response(text=json.dumps(clean(out), ensure_ascii=False), content_type="application/json")


@web.middleware
async def local_only(request, handler):
    if request.remote not in ("127.0.0.1", "::1"):
        raise web.HTTPForbidden()
    resp = await handler(request)
    return resp


def make_app(app):
    a = web.Application(middlewares=[local_only])
    a.router.add_get("/", app.index)
    a.router.add_get("/ws", app.ws_handler)
    a.router.add_get("/api/frame", app.api_frame)
    a.router.add_get("/api/check", app.api_check)
    a.router.add_get("/api/lookups", app.api_lookups)
    a.router.add_post("/api/switches", app.api_switches)
    a.router.add_static("/js/", os.path.join(HERE, "web", "js"))
    a.router.add_static("/vendor/", os.path.join(HERE, "web", "vendor"))
    a.router.add_static("/data/", os.path.join(HERE, "web", "data"))

    async def start(_):
        app.source.start()
        asyncio.ensure_future(app.ticker())
    a.on_startup.append(start)

    async def stop(_):
        if app.recorder is not None:
            app.recorder.close(5.0)          # write what is still queued
    a.on_cleanup.append(stop)
    return a


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--config")
    p.add_argument("--fake", metavar="PORT_SETUP", help="a simulated Pyxis: its port_setup.toml (all 127.0.0.1)")
    p.add_argument("--replay", metavar="FILE_OR_FOLDER")
    p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--start", type=float)
    p.add_argument("--loop", action="store_true")
    p.add_argument("--no-record", action="store_true")
    p.add_argument("--port", type=int)
    p.add_argument("--cams-port", type=int, help="where view_cams.py runs (default from the config)")
    p.add_argument("--cmd-port", type=int, help="where view_command.py runs; with --fake, it also lets the simulated "
                                                 "robots be told to track from the window (tests only)")
    args = p.parse_args(argv)
    if args.replay and args.cmd_port:
        p.error("no command program with a replay")
    lower_priority("below")
    app = App(args)
    app.model.test_tracking = bool(args.fake and args.cmd_port)
    port = args.port or int(app.cfg.get("ports", {}).get("state", 8770))
    print("3-D view state program: %s, http://127.0.0.1:%d" % (app.model.mode, port), flush=True)
    web.run_app(make_app(app), host="127.0.0.1", port=port, print=None, access_log=None)


if __name__ == "__main__":
    main()
