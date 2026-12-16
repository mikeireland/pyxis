"""
Search server: finds the star on the fibre injection (FI) camera (2026-12-16).

    python fi_search.py fi_search.toml

While Sinistra (and Navis) track a star, this moves the star over Sinistra's star tracker on a
square spiral (search_core.py), looks at the FI camera's pictures for it (star_detect.py), and puts
it on the pixel of the fibre and keeps it there (state HOLDING) until FS.stop. It needs the plate solver with PS.set_ref_offset and the robot_driver
with RC.nudge (both 2026-12-16), and an FI camera that is taking pictures.

Commands (port 4140):
    FS.start [rings[, x, y]]  start; x, y: star tracker pixel to start from (default: [centre] in the config)
    FS.pause / FS.resume
    FS.stop                   stop searching or holding; the robot goes on tracking with the star where it is now
    FS.move x, y              go to the star tracker pixel x, y and stay there
    FS.reset                  back to the plate solver's own reference pixel
    FS.status

Fine lock: "FI.enable_tiptiltservo 2" (the T/T button) can be switched on and off while the star is held.
The piezos then take out the fast part on the camera; this server sees from their voltages how far they
have to reach, and turns the robot so that they can go back to the middle of their range.

Nothing is written to any configuration: the result is in FS.status and in the CSV file.
"""
import csv
import json
import math
import os
import sys
import threading
import time

import cv2
import numpy as np
import zmq

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "plate_solver"))
from commander import commander      # noqa: E402
import conversion                    # noqa: E402
from search_core import Search, Failed, ST_ARCSEC  # noqa: E402
from star_detect import detect, without_piezos, DEFAULTS as DETECT_DEFAULTS  # noqa: E402


class Client(object):
    """One server; a new socket after a time-out. Use each object from one thread only."""

    def __init__(self, address, timeout_s=1.0):
        self.address, self.timeout = address, int(1000 * timeout_s)
        self.socket = None

    def ask(self, command):
        """Reply text, or None if there was no answer."""
        if self.socket is None:
            self.socket = zmq.Context.instance().socket(zmq.REQ)
            self.socket.setsockopt(zmq.LINGER, 0)
            self.socket.RCVTIMEO = self.socket.SNDTIMEO = self.timeout
            self.socket.connect("tcp://" + self.address)
        try:
            self.socket.send_string(command)
            return self.socket.recv_string()
        except zmq.ZMQError:
            self.socket.close()
            self.socket = None
            return None

    def ask_json(self, command):
        """Reply as a dict, or None (no answer, not JSON, or an error)."""
        reply = self.ask(command)
        try:
            out = json.loads(reply)
            while isinstance(out, str):
                out = json.loads(out)
            return out if isinstance(out, dict) and "error" not in out else None
        except (TypeError, ValueError):
            return None


class Watch(threading.Thread):
    """Asks all servers for their status a few times a second, so that the search never waits for them."""

    def __init__(self, cfg):
        super().__init__(daemon=True)
        s, self.h = cfg["servers"], cfg["health"]
        self.clients = {k: Client(s[k]) for k in s if k not in ("fi_camera", "chief_aux")}
        h = self.h
        self.cm_command = "CM.getAlignmentError %s, %s, %s, %s" % (
            h["beta"], h["gamma"], json.dumps(dict(zip("xy", h["x0"]))), json.dumps(dict(zip("xy", h["alpha_c"]))))
        self.lock = threading.Lock()
        self.last = {}          # name -> (local time, reply or None)
        self.leds = (None, 0.0)

    def run(self):
        while True:
            t0 = time.time()
            for name, command in (("deputy_robot", "RC.status"), ("deputy_plate_solver", "PS.status"),
                                  ("navis_robot", "RC.status"), ("navis_plate_solver", "PS.status"),
                                  ("coarse_met", self.cm_command)):
                if name == "coarse_met" and not self.h["pupil_max_mm"]:
                    continue
                if name.startswith("navis") and not self.h["navis_solve_age_s"]:
                    continue
                before = time.time()
                reply = self.clients[name].ask_json(command)
                now = time.time()
                if reply is not None:
                    if name.endswith("plate_solver") and reply.get("star_pixel_t") and "time" in reply:
                        # image times are in that computer's clock: translate
                        reply["star_t_local"] = reply["star_pixel_t"] - reply["time"] + 0.5 * (before + now)
                    if name == "coarse_met":
                        key = json.dumps([reply.get("alpha_1"), reply.get("alpha_2")], sort_keys=True)
                        if key != self.leds[0]:
                            self.leds = (key, now)
                with self.lock:
                    if reply is not None or now - self.last.get(name, (0, None))[0] > 3.0:
                        self.last[name] = (now, reply)
            time.sleep(max(0.02, 0.2 - (time.time() - t0)))

    def get(self, name):
        with self.lock:
            return self.last.get(name, (0.0, None))[1]

    def problem(self):
        """(ok, why, fatal)"""
        h, now = self.h, time.time()
        rc, ps = self.get("deputy_robot"), self.get("deputy_plate_solver")
        if rc is None:
            return False, "Sinistra's robot controller does not answer", False
        if rc.get("gss_state") != "ROBOT_TRACK" or rc.get("st_state") != "ST_SLEW_CLOSE":
            return False, "Sinistra is not tracking (%s, %s)" % (rc.get("gss_state"), rc.get("st_state")), True
        if "nudge" not in rc:
            return False, "Sinistra's robot_driver is too old (no RC.nudge)", True
        if ps is None:
            return False, "Sinistra's plate solver does not answer", False
        if "ref_offset" not in ps:
            return False, "Sinistra's plate solver is too old (no PS.set_ref_offset)", True
        if ps.get("state") != 1:
            return False, "Sinistra's plate solver is not running", False
        age = now - ps.get("star_t_local", 0.0)
        if age > h["deputy_solve_age_s"]:
            return False, "no solved image from Sinistra for more than %.0f s" % h["deputy_solve_age_s"], False
        off = math.hypot(ps["star_pixel"][0] - ps["ref_pix"][0], ps["star_pixel"][1] - ps["ref_pix"][1]) * ST_ARCSEC
        if off > h["max_error_arcsec"] and not rc["nudge"]["active"]:
            return False, "Sinistra is more than %.0f\" from where it should be" % h["max_error_arcsec"], False
        if h["navis_solve_age_s"]:
            rc, ps = self.get("navis_robot"), self.get("navis_plate_solver")
            if rc is None or ps is None:
                return False, "Navis's robot controller or plate solver does not answer", False
            if rc.get("gss_state") != "ROBOT_TRACK" or rc.get("st_state") != "ST_SLEW_CLOSE":
                return False, "Navis is not tracking (%s, %s)" % (rc.get("gss_state"), rc.get("st_state")), False
            if now - ps.get("star_t_local", 0.0) > h["navis_solve_age_s"]:
                return False, "no solved image from Navis for more than %.0f s" % h["navis_solve_age_s"], False
        if h["pupil_max_mm"]:
            cm = self.get("coarse_met")
            if cm is None or "dlt_p" not in cm:
                return False, "the coarse metrology camera does not answer", False
            if now - self.leds[1] > 4.0:
                return False, "the LED positions are not updating: is Start Align on?", False
            if max(abs(cm["dlt_p"]["x"]), abs(cm["dlt_p"]["y"])) > h["pupil_max_mm"]:
                return False, "pupil alignment more than %.0f mm off" % h["pupil_max_mm"], False
        return True, "", False


class ServerIO(object):
    """What search_core.Search needs, with the real servers. One object per search, used in its thread only."""

    def __init__(self, cfg, watch):
        self.cfg, self.watch = cfg, watch
        s = cfg["servers"]
        self.ps, self.rc = Client(s["deputy_plate_solver"], 2.0), Client(s["deputy_robot"], 2.0)
        self.fi = Client(s["fi_camera"], 2.0)
        self.ca = Client(s["chief_aux"], 0.3)
        self.piezo = cfg["piezo"]
        self.volts, self.volts_ok, self.volts_next = None, None, 0.0
        self.fine, self.fine_next = None, 0.0
        self.detect_cfg = dict(DETECT_DEFAULTS, **cfg.get("detect", {}))
        self.last_bytes, self.last_t = None, 0.0
        self.lines = []
        self.cmd = (0.0, 0.0)
        self.search = None
        self.last_detection = None
        self.images = 0
        p = self.fi.ask_json("FI.getparams")
        if p is None:
            raise Failed("the FI camera server does not answer")
        self._camera(p)
        out = cfg["out_folder"]
        self.out = out if os.path.isabs(out) else os.path.join(HERE, out)
        self.name = time.strftime("fi_search_%Y%m%d_%H%M%S")
        os.makedirs(self.out, exist_ok=True)
        self.file = open(os.path.join(self.out, self.name + ".csv"), "w", newline="")
        self.csv = csv.writer(self.file)
        self.csv.writerow(["unix_time", "what", "state", "point", "cmd_dx", "cmd_dy", "star_dx", "star_dy",
                           "found", "x", "y", "snr", "peak", "rms", "why", "piezo_x_V", "piezo_y_V", "x_seen", "y_seen"])
        self.log("FI camera: exposure %.1f ms, gain %s, window offset %s" % (1000 * self.exposure, p.get("gain"), self.offset))

    def _camera(self, p):
        self.offset = (int(p["offsetX"]), int(p["offsetY"]))
        self.size = (int(p["width"]), int(p["height"]))
        self.exposure = float(p["exptime"]) / 1e6

    def close(self):
        self.file.close()

    def piezos(self):
        """Voltages (X, Y) of Sinistra's tip/tilt piezos; the last known ones if the server does not answer."""
        now = time.time()
        if now >= self.volts_next:
            r = self.ca.ask_json("CA.getTipTilt")
            ok = r is not None and "Sinistra_X_V" in r
            if ok:
                self.volts = (float(r["Sinistra_X_V"]), float(r["Sinistra_Y_V"]))
            else:
                self.volts_next = now + 3.0     # do not lose 0.3 s at every image
            if ok != self.volts_ok:
                self.volts_ok = ok
                self.log("tip/tilt piezos at %.0f, %.0f V" % self.volts if ok else
                         "the chief aux server does not tell where the tip/tilt piezos are: %s" % (
                             "taking the last known voltages" if self.volts else "taking them as not moving"))
        return self.volts

    def fine_lock(self):
        """Reply of FI.tiptilt_status for Sinistra with "on", "locked", ... or None (old server, no answer)."""
        now = time.time()
        if now >= self.fine_next:
            r = self.fi.ask_json("FI.tiptilt_status")
            self.fine = r.get("Sinistra") if r else None
            self.fine_next = now + (1.0 if r else 10.0)
        return self.fine

    def centre_piezos(self):
        """
        Tip/tilt piezos to the middle of their range before the search: they start at one end, and going to
        the middle later would move the star by 50 pixels. Not while the fine lock uses them.
        """
        if (self.fine_lock() or {}).get("on"):
            return
        if self.ca.ask_json("CA.centreTipTilt 2") is None:
            self.log("could not put the tip/tilt piezos in the middle of their range (chief aux server)")

    def now(self):
        return time.time()

    def sleep(self, s):
        time.sleep(s)

    def log(self, text):
        print(time.strftime("%H:%M:%S ") + text, flush=True)
        self.lines.append(time.strftime("%H:%M:%S ") + text)
        del self.lines[:-200]
        self.csv.writerow(["%.3f" % time.time(), "log " + text])
        self.file.flush()

    def health(self):
        return self.watch.problem()

    def tracker(self):
        ps = self.watch.get("deputy_plate_solver")
        if ps is None or not ps.get("star_pixel"):
            return {"ok": False, "why": "no answer", "star": None, "star_t": 0.0}
        config = [ps["ref_pix"][k] - ps["ref_offset"][k] for k in (0, 1)]
        star = (ps["star_pixel"][0] - config[0], ps["star_pixel"][1] - config[1])
        # the file is written at the end of the 0.25 s exposure; the star is where it was in the middle of it
        return {"ok": True, "why": "", "star": star, "star_t": ps["star_t_local"] - 0.15}

    def move(self, dx, dy):
        dist = math.hypot(dx - self.cmd[0], dy - self.cmd[1]) * ST_ARCSEC
        need = max(0.6, dist / 100.0)
        end = time.time() + 3.0
        while (self.watch.get("deputy_robot") or {}).get("nudge", {}).get("active") and time.time() < end:
            time.sleep(0.05)
        turn = self.ps.ask_json("PS.set_ref_offset %.3f,%.3f,%.2f" % (dx, dy, need + 0.3))
        if turn is None or turn.get("d_az") is None:
            raise Failed("the plate solver did not accept the new reference pixel: %s" % (turn,))
        need = max(need, abs(turn["d_az"]) / 550.0, abs(turn["d_alt"]) / 180.0)
        for attempt in range(5):
            reply = self.rc.ask("RC.nudge %.1f,%.1f,%.2f" % (turn["d_az"], turn["d_alt"], need))
            if reply == "true":
                self.cmd = (dx, dy)
                return need
            time.sleep(0.3)
        raise Failed("the robot controller did not accept RC.nudge: %s" % reply)

    def frame(self):
        self.fine_lock()
        volts = self.piezos()   # just before the image: the server sends the latest one it has
        data = self.fi.ask_json("FI.getlatestimage 1,0")
        t = time.time()
        try:
            raw = bytes(bytearray(data["Image"]["data"]))
        except (TypeError, KeyError, ValueError):
            return None  # "Camera not running", "no frame yet", no answer
        # A dark picture can be the same twice, so after a little more than the exposure it counts as new anyway
        if raw == self.last_bytes and t - self.last_t < 1.5 * self.exposure + 0.1:
            return None
        self.last_bytes, self.last_t = raw, t
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        if (img.shape[1], img.shape[0]) != self.size:
            # The tip/tilt servo (T/T buttons) was switched on or off: the FI server changes the window
            p = self.fi.ask_json("FI.getparams")
            if p is not None:
                self._camera(p)
                self.log("the FI camera's window is now %s at %s" % (self.size, self.offset))
            if (img.shape[1], img.shape[0]) != self.size:
                return None
        self.images += 1
        d = without_piezos(detect(img, self.offset, self.detect_cfg), volts, self.piezo)
        self.last_detection = dict(d, t=t)
        star = self.tracker()["star"] or ("", "")
        s = self.search
        self.csv.writerow(["%.3f" % t, "image", s.state, s.point, "%.2f" % self.cmd[0], "%.2f" % self.cmd[1]]
                          + [v if v == "" else "%.2f" % v for v in star]
                          + [int(d["found"]), d["x"], d["y"], d["snr"], d["peak"], d["rms"], d["why"]]
                          + ["" if v is None else "%.1f" % v for v in (volts or (None, None)) + (d.get("x_seen"), d.get("y_seen"))])
        if d["found"] and (s.state == "SEARCHING" or self.images % 20 == 0):
            cv2.imwrite(os.path.join(self.out, "%s_%04d.png" % (self.name, self.images)), img)
        return t - 0.5 * self.exposure - 0.03, d


class Server(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.watch = Watch(cfg)
        self.watch.start()
        self.lock = threading.Lock()
        self.thread = None
        self.search = None
        self.io = None
        self.started = self.ended = 0.0
        self.centre = None
        self.target_client = None

    # ------------------------------------------------------------------ commands
    def _busy(self):
        return self.thread is not None and self.thread.is_alive()

    def _launch(self, job):
        with self.lock:
            if self._busy():
                return {"ok": False, "message": "already running (FS.stop first)"}
            ok, why, fatal = self.watch.problem()
            if not ok and fatal:
                return {"ok": False, "message": why}
            ps = self.watch.get("deputy_plate_solver")
            if not ps or not ps.get("star_pixel"):
                return {"ok": False, "message": "Sinistra's plate solver has not solved an image yet"}
            try:
                io = ServerIO(self.cfg, self.watch)
            except Failed as e:
                return {"ok": False, "message": str(e)}
            search = Search(io, {k: v for k, v in self.cfg["search"].items() if k != "comment"})
            io.search = search
            search.c["settle_s"] += 1.5 * io.exposure
            io.cmd = search.pos = tuple(float(v) for v in ps["ref_offset"])
            ref = tuple(ps["ref_pix"][k] - ps["ref_offset"][k] for k in (0, 1))
            self.search, self.io, self.started, self.ended = search, io, time.time(), 0.0
            self.thread = threading.Thread(target=self._run, args=(job, search, io, ref), daemon=True)
            self.thread.start()
            return {"ok": True, "message": "started"}

    def _run(self, job, search, io, ref):
        try:
            job(search, ref)
        except Exception as e:  # e.g. the disk is full: say so instead of vanishing
            search.state, search.note = "FAILED", "error: %r" % (e,)
            print("search failed: %r" % (e,), flush=True)
        finally:
            self.ended = time.time()
            try:
                if search.result:
                    io.log("RESULT " + json.dumps(search.result))
                io.close()
            except Exception as e:
                print("closing the log: %r" % (e,), flush=True)

    def start(self, rings=-1, x=0.0, y=0.0):
        rings = int(rings) if int(rings) >= 0 else int(self.cfg["search"]["rings"])
        if x and y:
            centre = (float(x), float(y))
        else:
            ps = self.watch.get("deputy_plate_solver")
            if not ps or ps.get("star_alt_deg") is None:
                return {"ok": False, "message": "the altitude of the star is not known yet (no solved image)"}
            c, tilt = self.cfg["centre"], 90.0 - ps["star_alt_deg"]
            centre = tuple(c["pixel"][k] + c["slope"][k] * tilt for k in (0, 1))
        self.centre = [round(v, 1) for v in centre]
        def job(s, ref):
            s.io.centre_piezos()
            s.run(centre, rings, ref)
        out = self._launch(job)
        out["centre"], out["rings"] = self.centre, rings
        return out

    def move(self, x, y):
        return self._launch(lambda s, ref: s.go_only(float(x) - ref[0], float(y) - ref[1]))

    def reset(self):
        return self._launch(lambda s, ref: s.go_only(0.0, 0.0))

    def pause(self, on=1):
        if not self._busy():
            return {"ok": False, "message": "nothing is running"}
        self.search.pause = bool(int(on))
        return {"ok": True, "message": "pausing" if int(on) else "going on"}

    def resume(self):
        return self.pause(0)

    def stop(self):
        if not self._busy():
            return {"ok": True, "message": "nothing is running"}
        self.search.stop = True
        return {"ok": True, "message": "stopping; the robot goes on tracking"}

    def status(self):
        ok, why, _ = self.watch.problem()
        ps = self.watch.get("deputy_plate_solver") or {}
        out = {"state": "IDLE", "note": "", "running": self._busy(), "ready": ok, "problem": why,
               "ref_pix": ps.get("ref_pix"), "star_pixel": ps.get("star_pixel"), "centre": self.centre}
        s, io = self.search, self.io
        if s is not None:
            out["hold"] = None if s.hold_since is None else {
                "seconds": round((self.ended or time.time()) - s.hold_since, 1), "error_px": s.hold_error,
                "corrections": s.corrections}
            out["fine"], out["piezo_V"] = io.fine, io.volts
            out.update({"state": s.state, "note": s.note, "point": s.point, "points": s.points, "paused": s.pause, "result": s.result,
                        "seconds": round((self.ended or time.time()) - self.started, 1), "file": io.name + ".csv",
                        "images": io.images, "detection": io.last_detection, "log": io.lines[-8:]})
        return out


def load(path):
    import pytomlpp
    with open(path, "rb") as f:
        return pytomlpp.load(f)


if __name__ == "__main__":
    server = Server(load(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "fi_search.toml")))
    c = commander(server.cfg["port"])
    for name, text in (("start", "Start the spiral search [rings[, x, y]]"), ("stop", "Stop; the robot goes on tracking"),
                       ("pause", "Pause"), ("resume", "Go on"), ("status", "Status, result and last detection"),
                       ("move", "Put the star on star tracker pixel [x, y]"),
                       ("reset", "Back to the plate solver's own reference pixel")):
        c.def_("FS." + name, getattr(server, name), text)
    print("FI search server on port %s" % server.cfg["port"], flush=True)
    while True:
        time.sleep(1.0)
