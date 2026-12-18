"""
A whole simulated Pyxis on this PC (127.0.0.1 only, random ports), for testing the chain from a chosen star to its
light in the fibre (2026-12-17). Never talks to the robots.

Real code (from the repository this file is in): gui/fsm.py, plate_solver/run_plate_solver.py twice (with its
simulated sky), fi_search/fi_search.py, tools/night/star_to_fibre.py.
Simulated: the robot controllers with their motors (a port of robotThread.cpp / robotControllerServerFuncs.cpp,
including the firmware's speed steps), target server, all cameras, the tip/tilt servo of the FI camera server, aux servers.

Where the star falls: pointing of Sinistra from its step counts -> pixel on its star tracker (sim_sky's own
arithmetic) -> FI camera through a hidden linear relation. The fibre is not where the FI server's target is.
Light gets into it as exp(-(r/1.35 px)^2); the science camera's pictures show six spectra then.
"""
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

import cv2
import numpy as np
import zmq

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.environ.get("PYXIS_REPO", os.path.join(HERE, "..", "..", "..")))
GSS = {1: "ROBOT_IDLE", 2: "ROBOT_TRANSLATE", 3: "ROBOT_RESONANCE", 4: "ROBOT_TRACK", 5: "ROBOT_DISCONNECT"}
ST = {0: "ST_IDLE", 1: "ST_READY_TO_SLEW", 2: "ST_SLEW_BLIND", 3: "ST_SLEW_CLOSE", 4: "ST_CENTROIDING"}
ARC = 206265.0
YAW_STEP, EL_STEP = 0.068755, 0.090
DIST = np.array([295, 295, 295, 39, 39, 39, 436])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server(object):
    def __init__(self):
        self.port, self.silent_until, self.seen, self.quit = free_port(), 0.0, [], False
        threading.Thread(target=self._loop, daemon=True).start()

    def silent(self, seconds):
        """Takes requests but does not answer for a while (like a server that is busy)."""
        self.silent_until = time.time() + seconds

    def _loop(self):
        s = zmq.Context.instance().socket(zmq.REP)
        s.setsockopt(zmq.LINGER, 0)
        s.bind("tcp://127.0.0.1:%d" % self.port)
        while not self.quit:
            if not s.poll(100):
                continue
            m = s.recv_string()
            while time.time() < self.silent_until:
                time.sleep(0.02)
            self.seen.append((time.time(), m))
            del self.seen[:-20000]
            try:
                r = self.handle(m)
            except Exception as e:
                r = {"error": repr(e)}
            s.send_string(r if isinstance(r, str) else json.dumps(r))

    def handle(self, m):
        return {"error": "_Map_base::at"}


def args(m):
    """The arguments of a command as a list."""
    p = m.split(None, 1)
    return json.loads("[" + p[1] + "]") if len(p) > 1 else []


def limited(v, lim):
    return max(-lim, min(lim, v))


class RC(Server):
    def __init__(self):
        self.lk = threading.RLock()
        self.state, self.st, self.on, self.counter = 1, 0, False, 0
        self.vel = dict.fromkeys(("v", "x", "y", "z", "yaw", "el"), 0.0)
        self.steps = np.zeros(7)
        self.gains = [0.0] * 4
        self.az = self.alt = self.ys = self.es = 0.0
        self.t_off = 0.0
        self.el_dir = -1
        self.el_true = -1                  # what the goniometer really does
        self.nudge = {"active": False, "left": [0.0, 0.0], "count": 0, "timeouts": 0}
        self.target = [0.0, 0.0]
        self.y_mm = self.z_mm = 0.0        # moved sideways / up, true
        self.raw = np.zeros(7)
        self.fault = ""
        self.tilt = [10.0, -20.0]          # roll, pitch in arcsec (somebody picking the robot up changes them)
        self.in_air_until = 0.0            # lifted by somebody until then (see lift)
        self.hidden_yaw = 0.0              # yaw steps the robot has been turned by hand while lifted
        super().__init__()
        threading.Thread(target=self._motors, daemon=True).start()

    def lift(self, seconds, turn_deg=0.0):
        """2026-12-18 (as master's world.py): somebody lifts the robot and puts it down `seconds` later, turned by
        turn_deg. As on a robot (robotThread.cpp, AbortTracking): while it tracks, accelerometer readings that make no
        sense stop the tracking; the controller says why in "fault" and goes on sending zero velocities. RC.track or
        RC.start clear the fault; tracking in the air stops again. The sky sees the turn (sky_angles)."""
        with self.lk:
            if self.state == 4:
                self._abort()
            self.in_air_until = time.time() + seconds
            self.hidden_yaw += turn_deg * 3600.0 / YAW_STEP

    def in_air(self):
        return time.time() < self.in_air_until

    def _abort(self):
        self.fault = "the accelerometer readings make no sense (roll 31000.000000\", pitch -42000.000000\")"
        self.state, self.st, self.gains, self.ys, self.es = 2, 0, [0.0] * 4, 0.0, 0.0
        self.nudge["active"] = False
        self.vel.update(dict.fromkeys(self.vel, 0.0))

    def _motors(self):
        last = time.perf_counter()
        while not self.quit:
            time.sleep(0.004)
            now = time.perf_counter()
            dt, last = now - last, now
            with self.lk:
                v = np.trunc(15000.0 * np.trunc(1000.0 * np.trunc(self.raw) / 32767.0))
                f = np.sign(v) * np.floor(np.abs(v) / DIST)
                self.steps += f * dt
                w = f * DIST * 1e-6 * dt   # mm
                self.y_mm += (-2 * w[0] + w[1] + w[2]) / 3.0
                self.z_mm += -(w[3] + w[4] + w[5]) / 3.0
                if self.on:
                    self.counter += 1 + int(dt * 900)
                    self._pass(dt)

    def _pass(self, dt):
        V = self.vel
        yaw, el = V["yaw"], V["el"]
        if self.state == 1:
            return
        if self.state == 5:
            self.raw[:] = 0
            self.on = False
            return
        if self.state == 4 and self.in_air():
            self._abort()               # as robotThread.cpp: readings that make no sense for 0.3 s
        if self.state == 4:
            s = self.steps
            if self.st == 2:
                if V["el"] and (s[6] - self.target[1]) * V["el"] >= 0:
                    V["el"] = 0.0
                if V["yaw"] and (s[0] + s[1] + s[2] - self.target[0]) * -V["yaw"] >= 0:
                    V["yaw"] = 0.0
                if V["el"] == 0 and V["yaw"] == 0:
                    self.az = self.alt = self.ys = self.es = 0.0
                    self.st = 3
                yaw, el = V["yaw"], V["el"]
            yc = ec = yn = en = 0.0
            if self.st == 3:
                age = time.time() - self.t_off
                a = self.az * math.exp(-abs(self.gains[0]) * age)
                b = self.alt * math.exp(-abs(self.gains[1]) * age)
                if age < 3.0:
                    self.ys += dt * limited(a, 600.0)
                    self.es += dt * limited(b, 600.0)
                    if self.gains[2]:
                        self.ys = limited(self.ys, 120.0 / abs(self.gains[2]))
                    if self.gains[3]:
                        self.es = limited(self.es, 30.0 / abs(self.gains[3]))
                if age < 120.0:
                    yc = limited(self.gains[0] * a + self.gains[2] * self.ys, 600.0)
                    ec = limited(self.gains[1] * b + self.gains[3] * self.es, 300.0)
            n = self.nudge
            if n["active"]:
                if self.st != 3 or time.time() > n["end"]:
                    n["active"] = False
                    n["timeouts"] += self.st == 3
                else:
                    n["loop"][0] += -dt * yc
                    n["loop"][1] += dt * ec
                    ta = (s[0] + s[1] + s[2] - n["s0"][0]) * YAW_STEP - n["loop"][0]
                    tb = self.el_dir * (s[6] - n["s0"][1]) * EL_STEP - n["loop"][1]
                    n["left"] = [n["ask"][0] - ta, n["ask"][1] - tb]
                    for k in (0, 1):
                        if n["left"][k] * n["ask"][k] <= 0:
                            n["rate"][k] = 0.0
                    if n["rate"] == [0.0, 0.0]:
                        n["active"] = False
                    else:
                        yn = -math.copysign(n["rate"][0], n["ask"][0])
                        en = math.copysign(n["rate"][1], n["ask"][1])
            yaw, el = yaw + yc + yn, el + self.el_dir * (ec + en)
        y, x, z = [1e-3 * V["v"] * V[k] for k in "yxz"]
        s3, c3, spin = math.sin(math.pi / 3), math.cos(math.pi / 3), yaw / ARC * 0.295
        m = [-y - spin, -x * s3 + y * c3 - spin, x * s3 + y * c3 - spin, -z, -z, -z, el / ARC]
        self.raw = np.clip(np.array(m) * 32677.0 / 0.015, -32767, 32767)

    def carry(self, yaw_arcsec=0.0, el_arcsec=0.0, y_mm=0.0, seconds=4.0):
        """Somebody picks the robot up, turns and moves it, and puts it down again (tests): during the carry the tilt
        readings are off; the pointing changes by yaw/el (the sky moves as if the motors had turned that much: the
        simulated sky only knows the step counts) and the robot moves sideways by y_mm."""
        def go():
            n = max(1, int(seconds / 0.1))
            for i in range(n):
                with self.lk:
                    self.tilt = [10.0 + 2500.0 * math.sin(math.pi * (i + 1) / n), -20.0 + 1800.0 * math.sin(math.pi * (i + 1) / n)]
                    self.steps[0:3] += yaw_arcsec / YAW_STEP / 3.0 / n
                    self.steps[6] += self.el_dir * el_arcsec / EL_STEP / n
                    self.y_mm += y_mm / n
                time.sleep(seconds / n)
            with self.lk:
                self.tilt = [10.0, -20.0]
        threading.Thread(target=go, daemon=True).start()

    def angles(self):
        """Azimuth step sum and goniometer steps now."""
        with self.lk:
            return float(self.steps[0] + self.steps[1] + self.steps[2]), float(self.steps[6])

    def sky_angles(self):
        """As angles(), with a turn by hand while lifted added: what the sky and the coarse metrology camera see."""
        y, e = self.angles()
        return y + self.hidden_yaw, e

    def moving(self):
        with self.lk:
            return bool(np.any(np.abs(self.raw) > 40))

    def handle(self, m):
        c, a = m.split()[0][3:], args(m)
        with self.lk:
            V = self.vel
            if c == "status":
                steps = [int(v) for v in self.steps]
                steps[0] += int(round(self.hidden_yaw))     # the simulated sky follows the step counts (sim_sky.py)
                air = self.in_air()
                return {"roll": float(np.random.uniform(-40000, 40000)) if air else self.tilt[0],
                        "pitch": float(np.random.uniform(-40000, 40000)) if air else self.tilt[1],
                        "delta_motors": steps, "loop_status": self.state,
                        "gss_state": GSS[self.state], "loop_counter": self.counter, "st_status": self.st, "st_state": ST[self.st],
                        "gonio_limits": 3, "link": "ok", "fault": self.fault, "el_dir": self.el_dir, "el_dir_set": True, "el_dir_from": "config",
                        "gains": self.gains, "st_offsets": [self.az, self.alt], "offset_age_s": time.time() - self.t_off if self.t_off else -1.0,
                        "int_rates": [self.gains[2] * self.ys, self.gains[3] * self.es],
                        "nudge": {k: self.nudge[k] for k in ("active", "left", "count", "timeouts")}}
            if c == "start":
                self.state, self.on, self.fault = 1, True, ""
            elif c == "stop":
                self.state, self.gains, self.ys, self.es = 2, [0.0] * 4, 0.0, 0.0
                self.nudge["active"] = False
                V.update(dict.fromkeys(V, 0.0))
            elif c in ("translate", "track"):
                V.update(v=a[0], x=a[1], y=a[2], z=a[3], yaw=a[6], el=a[7])
                self.state = 2 if c == "translate" else 4
                if c == "track":
                    self.fault = ""     # as track_robot()
            elif c == "set_st":
                self.st = int(a[0])
            elif c == "set_gains":
                self.gains, self.ys, self.es = list(a), 0.0, 0.0
            elif c == "set_el_dir":
                self.el_dir = int(a[0])
            elif c == "receive_AlignmentError":
                if self.state == 4:
                    V["x"], V["v"] = V["x"] * V["v"], 1.0
                else:
                    V.update(dict.fromkeys(V, 0.0), v=1.0)
                    self.state = 2
                V["y"], V["z"] = limited(a[1] / 10.0, 3.0), limited(a[0] / 10.0, 3.0)
            elif c == "nudge":
                if self.state != 4 or self.st != 3 or self.nudge["active"] or abs(a[0]) > 2000 or abs(a[1]) > 600:
                    return {"error": "refused"}
                self.nudge = {"active": True, "left": a[:2], "ask": a[:2], "count": self.nudge["count"] + 1, "timeouts": self.nudge["timeouts"],
                              "rate": [0.0 if abs(a[0]) < 8 else max(abs(a[0]) / a[2], 25.0), 0.0 if abs(a[1]) < 3 else max(abs(a[1]) / a[2], 10.0)],
                              "loop": [0.0, 0.0], "s0": list(self.angles()), "end": time.time() + 2 * a[2] + 1}
                return "true"
            elif c == "receive_ST_angles":
                az = a[0] * ARC / 3600.0
                self.az, self.alt, self.t_off = ((az + 180.0) % 360.0 - 180.0) * 3600.0, a[1] * ARC, time.time()
                if a[0] == 0 and a[1] == 0:
                    self.ys = self.es = 0.0
                if self.st == 1 and self.state == 4:
                    if abs(self.az) < 1800 and abs(self.alt) < 1800:
                        self.st, self.ys, self.es = 3, 0.0, 0.0
                    else:
                        y0, e0 = self.angles()
                        self.target = [y0 + self.az / YAW_STEP, e0 + self.el_dir * self.alt / EL_STEP]
                        V["yaw"] = -3600.0 if self.az > 1800 else 3600.0 if self.az < -1800 else 0.0
                        V["el"] = self.el_dir * math.copysign(2600.0, self.alt) if abs(self.alt) > 1800 else 0.0
                        self.st = 2
            else:
                return {"error": "_Map_base::at"}
        return "null"


class Camera(Server):
    """What all camera servers have in common. Commands wait as the real ones do."""

    def __init__(self, prefix, connected=False, **params):
        self.prefix, self.connected, self.frames, self.t_start = prefix, connected, None, 0.0
        self.params = dict({"gain": 10.0, "exptime": 5000.0, "width": 1440, "height": 1080, "offsetX": 0, "offsetY": 0,
                            "blacklevel": 0, "buffersize": 100, "savedir": "data/test"}, **params)
        super().__init__()

    def state(self):
        if not self.connected:
            return "Camera Not Connected!"
        return "Camera Waiting" if self.frames is None else "Camera Running! Saving %d frames per file" % self.frames

    def handle(self, m):
        c = m.split()[0].split(".")[1]
        if c == "status":
            return {"camstate": self.state(), "status": 0}
        if c == "connect":
            time.sleep(1.0)
            self.connected = True
            return '"Camera Connected"'
        if c == "getparams":
            return self.params
        if not self.connected:
            return '"Camera Not Connected or Currently Connecting!"'
        if c == "start":
            if self.frames is not None:
                return '"Camera already running!"'
            self.frames, self.t_start = int(args(m)[0]), time.time()
            return '"Starting Camera Exposures"'
        if c == "stop":
            if self.frames is None:
                return '"Camera not running!"'
            time.sleep(0.2)
            self.frames = None
            return '"Stopping Camera Exposures"'
        if c == "reconfigure_all":
            if self.frames is not None:
                return '"Camera Running! Stop the camera before reconfiguring."'
            self.params.update(args(m)[0])
            time.sleep(0.3)
            return '"Camera Reconfigured"'
        if c == "switchPlateSolve":
            time.sleep(0.4)
            self.frames, self.params["exptime"] = 1, 250000.0
            return '"Switched to Plate Solving Mode"'
        if c == "getlatestfilename":
            return '"CAMERA_NOT_SAVING"'
        return {"error": "_Map_base::at"}


class CM(Camera):
    """
    Coarse metrology camera looking at Sinistra's LEDs. Offsets: up/down and sideways in mm. About 1.7 px per mm, as at
    1.3 m with 2203 px/rad. 2026-12-18: when the LEDs are not in its field, as the real server: one "LED" at a random
    place (a reflection), the other not found (-1, -1), no distance; with noise = True, as the server reports noise
    (CHANGES 7g): two "LEDs" at random places in every new picture, at the distance their separation gives, with an
    alignment error that makes no sense. While Sinistra is in the air (RC.lift) they jump by some 20 px.
    """

    def __init__(self, world):
        self.w, self.flash, self.offset, self.out, self.legs_mm = world, False, [9.0, -32.0], None, 1e9
        self.field_mm = (150.0, 300.0)      # up/down, sideways: the LEDs are only seen inside this (both of them)
        self.noise = False
        self.flip = False                   # tests: the alignment error with the wrong sign (a calibration gone wrong)
        super().__init__("CM", exptime=3000.0)

    def leds_seen(self):
        return self.out is not None and abs(self.out[1]) < self.field_mm[0] and abs(self.out[2]) < self.field_mm[1]

    def handle(self, m):
        c = m.split()[0][3:]
        if c == "enableLEDs":
            self.flash = bool(args(m)[0])
            return '"Changing enable flag to: %d"' % self.flash
        if c in ("getLEDs", "getAlignmentError", "getDistance"):
            s = self.w.rc["Sinistra"]
            t = time.time()
            if self.out is None or (self.flash and self.frames == 1 and t - self.out[0] > 0.4):
                n = np.random.normal(0, 0.05, 2)
                if s.in_air():
                    n += np.random.normal(0, 12.0, 2)
                turn = self.w.rc["Navis"].sky_angles()[0] * YAW_STEP / ARC * 1350.0     # Navis turns: the beam moves sideways
                down = min(-s.z_mm, self.legs_mm)      # the legs end somewhere
                rnd = tuple(np.random.uniform(0, 1440, 2)) + tuple(np.random.uniform(0, 1080, 2))
                self.out = (t, self.offset[0] + down + n[0], self.offset[1] - s.y_mm + 0.5 * turn + n[1], rnd)
            _, v, h, (x1, x2, y1, y2) = self.out
            if not self.leds_seen():
                if not self.noise:
                    x2 = y2 = -1.0
                sep = math.hypot(x2 - x1, y2 - y1)
                if c == "getLEDs":
                    return {"LED1_x": x1, "LED1_y": y1, "LED2_x": x2, "LED2_y": y2}
                if c == "getDistance":
                    if not self.noise:
                        return {"valid": False, "d_mm": -1.0, "d_raw_mm": -1.0, "sep_px": 1500.0, "range_scale": 1.023}
                    d = 90.0 / (max(sep, 25.0) / 2203.0) * 1.023
                    return {"valid": True, "d_mm": d, "d_raw_mm": d / 1.023, "sep_px": sep, "range_scale": 1.023}
                if not self.noise:
                    z = {"x": 0.0, "y": 0.0}
                    return {"alpha_1": z, "alpha_2": z, "dlt_p": {"x": -1.0, "y": -1.0}, "alpha_t": z, "exp_alpha_t": z, "d_mm": -1.0, "d_raw_mm": -1.0}
                a1, a2 = {"x": (x1 - 720) / 2203.0, "y": (y1 - 540) / 2203.0}, {"x": (x2 - 720) / 2203.0, "y": (y2 - 540) / 2203.0}
                return {"alpha_1": a1, "alpha_2": a2, "dlt_p": {"x": (y1 - 540) * 0.46, "y": (x1 - 720) * 0.35}, "alpha_t": a1,
                        "exp_alpha_t": a2, "d_mm": 1350.0, "d_raw_mm": 1320.0}
            if c == "getLEDs":
                return {"LED1_x": 686 + 1.7 * h, "LED1_y": 538 + 1.7 * v, "LED2_x": 789 + 1.7 * h, "LED2_y": 548 + 1.7 * v}
            if c == "getDistance":
                return {"valid": True, "d_mm": 1350.0, "d_raw_mm": 1320.0, "sep_px": 103.5, "range_scale": 1.023}
            a = {"x": 0.1 + 1e-4 * v, "y": 0.1 + 1e-4 * h}
            k = -1.0 if self.flip else 1.0
            return {"alpha_1": a, "alpha_2": a, "dlt_p": {"x": k * v, "y": k * h}, "alpha_t": a, "exp_alpha_t": a, "d_mm": 1350.0, "d_raw_mm": 1320.0}
        return super().handle(m)


class FI(Camera):
    """Fibre injection camera with its tip/tilt servo and the piezos."""
    M0 = np.array([[0.24, 0.56], [-0.55, 0.19]])     # as fi_search.toml has it
    M = M0 * 1.15                                    # what they really do

    def __init__(self, world):
        self.w = world
        self.target = {1: [595.0, 436.0], 2: [633.0, 632.0]}
        self.volts, self.flag, self.before = np.array([-12.0, -12.0]), 0, None
        self.hist, self.hide, self.peak = [], False, 80.0
        super().__init__("FI", exptime=100000.0, gain=1.0, width=500, height=600, offsetX=420, offsetY=252)
        threading.Thread(target=self._servo, daemon=True).start()

    def spot(self):
        p = self.w.star_on_fi()
        return None if p is None else p + self.M @ (self.volts - 44.0)

    def visible(self, p):
        return p is not None and not self.hide and 584 < p[0] < 837 and 520 < p[1] < 737

    def _servo(self):
        guess = np.linalg.inv(self.M0 / 0.78)        # what the servo assumes
        while not self.quit:
            time.sleep(max(0.006, self.params["exptime"] * 1e-6))
            if not (self.flag & 2 and self.frames is not None):
                continue
            p, t = self.spot(), time.time()
            ok = self.visible(p) and max(abs(np.array(self.target[2]) - p)) < 100
            d = np.array(self.target[2]) - p if ok else np.zeros(2)
            if ok:
                self.volts = np.clip(self.volts + 0.5 * guess @ (d + np.random.normal(0, 0.3, 2)), -12, 100)
            self.hist = [h for h in self.hist if t - h[0] < 1.0] + [(t, ok, float(d @ d))]

    def picture(self):
        x0, y0, w, h = [int(self.params[k]) for k in ("offsetX", "offsetY", "width", "height")]
        img = np.random.normal(1.0, 0.5, (h, w))
        p = self.spot()
        if self.visible(p):
            yy, xx = np.mgrid[0:h, 0:w]
            img += self.peak * np.exp(-((xx + x0 - p[0]) ** 2 + (yy + y0 - p[1]) ** 2) / (2 * 3.0 ** 2))
        png = cv2.imencode(".png", np.clip(img, 0, 255).astype(np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 1])[1]
        return json.dumps(json.dumps({"Image": {"data": png.ravel().tolist()}}))

    def handle(self, m):
        c = m.split()[0][3:]
        if c == "getlatestimage":
            return self.picture() if self.frames is not None else '"Camera not running!"'
        if c == "get_target_position":
            t = self.target[int(args(m)[0])]
            return {"x": t[0], "y": t[1]}
        if c == "set_target":
            a = args(m)
            self.target[int(a[0])] = [float(a[1]), float(a[2])]
            return '"Target of %s at (%.2f, %.2f), was somewhere"' % ("Dextra" if a[0] == 1 else "Sinistra", a[1], a[2])
        if c == "enable_tiptiltservo":
            f = int(args(m)[0])
            if f == self.flag:
                return '"Flag is already set"'
            if f and self.frames is None:
                return '"Camera not running! Start it first."'
            time.sleep(1.0)
            self.volts = np.array([44.0, 44.0])
            if f:
                self.before = self.before or dict(self.params)
                self.params.update(width=204, height=204, offsetX=532, offsetY=528)
            else:
                self.params.update({k: self.before[k] for k in ("width", "height", "offsetX", "offsetY")})
                self.before = None
            self.flag, self.hist = f, []
            return '"Tip/tilt servo %s"' % ("on for Sinistra, camera window 204x204" if f else "off")
        if c == "tiptilt_status":
            on, H = bool(self.flag & 2) and self.frames is not None, list(self.hist)
            found = sum(h[1] for h in H) / max(len(H), 1)
            rms = math.sqrt(np.mean([h[2] for h in H if h[1]])) if found else 0.0
            d = {"on": on, "locked": bool(on and found >= 0.9 and rms < 3.0), "found": found if on else 0.0, "rms_px": rms,
                 "at_limit": float(np.any((self.volts < -11) | (self.volts > 99))), "x": 0, "y": 0, "snr": 30, "sigma_px": 2, "why": "",
                 "volts": self.volts.tolist()}
            return {"flag": self.flag, "running": self.frames is not None, "fps": 50.0, "gain": 0.5, "chief_aux_error": "",
                    "Dextra": dict(d, on=False, locked=False, found=0.0), "Sinistra": d}
        if c == "stop" and self.flag:
            self.handle("FI.enable_tiptiltservo 0")
        return super().handle(m)


class SC(Camera):
    """Science camera: writes FITS files; light of the six spectra when the star is on the fibre."""

    def __init__(self, world, folder):
        self.w, self.folder, self.latest, self.light = world, folder, "NOFILESAVED", 350.0
        self.where = (1021, 1003)
        os.makedirs(os.path.join(folder, "data"), exist_ok=True)
        super().__init__("SC", exptime=3000.0, gain=5.0, width=100, height=120, offsetX=1000, offsetY=1020, buffersize=50000)
        threading.Thread(target=self._files, daemon=True).start()

    def handle(self, m):
        c = m.split()[0][3:]
        if c == "status":
            return json.dumps(self.state())
        if c == "getlatestfilename":
            return json.dumps(self.latest)
        if c == "start" and self.frames is None and int(args(m)[0]) > self.params["buffersize"]:
            return '"Too many frames per file!"'
        return super().handle(m)

    def _files(self):
        from astropy.io import fits
        n, run = 0, 0.0
        while not self.quit:
            N = self.frames
            if not N:
                time.sleep(0.05)
                continue
            if run != self.t_start:
                run, n = self.t_start, 0
            e, p = self.params["exptime"] * 1e-6, dict(self.params)
            cube, left = [], time.time()
            yy, xx = np.mgrid[0:p["height"], 0:p["width"]]
            glow = 300 + 2500 * np.exp(-((xx + p["offsetX"] - 1060) ** 2 + (yy + p["offsetY"] - 1000) ** 2) / (2 * 70.0 ** 2))
            for _ in range(N):
                parts = []
                while True:
                    parts.append(0.0 if self.w.fi.hide else self.w.in_fibre())
                    if time.time() - left >= e:
                        break
                    time.sleep(0.008)
                left = max(left + e, time.time() - 0.2)
                img = glow + np.random.normal(0, 139, glow.shape)
                x, y = int(self.where[0] - p["offsetX"]), int(self.where[1] - p["offsetY"])
                for r in (0, 8, 14, 22, 28, 36):
                    img[max(0, y + r):max(0, y + r + 2), max(0, x):max(0, x + 10)] += self.light * np.mean(parts)
                cube.append(np.clip(img, 0, 65535).astype(np.uint16))
                if self.frames is None or run != self.t_start:
                    break
            if len(cube) == N:
                name = "data/test_%s_%04d.fits" % (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(run)), n)
                fits.writeto(os.path.join(self.folder, name), np.array(cube), overwrite=True)
                self.latest, n = name, n + 1


class Aux(Server):
    def __init__(self, world, motor):
        self.w, self.motor = world, motor
        super().__init__()

    def handle(self, m):
        if m in ("DA.reqpower", "DA.status", "CA.status"):
            return {"PC_voltage": 12800, "PC_current": 600, "Motor_voltage": 12700, "Motor_current": self.motor + int(np.random.normal(0, 8))}
        if m.startswith("CA.centreTipTilt"):
            self.w.fi.volts = np.array([44.0, 44.0])
        if m.startswith(("CA.getTipTilt", "CA.centreTipTilt")):
            v = self.w.fi.volts
            return {"Dextra_X_V": 44.0, "Dextra_Y_V": 44.0, "Sinistra_X_V": float(v[0]), "Sinistra_Y_V": float(v[1]),
                    "V_centre": 44.0, "V_min": -12.0, "V_max": 100.0}
        return super().handle(m)


class TS(Server):
    def __init__(self):
        self.ra = self.dec = 0.0
        self.name = ""
        super().__init__()

    def handle(self, m):
        if m.startswith("TS.setCoordinates"):
            self.ra, self.dec = args(m)
            return "null"
        if m.startswith("TS.setTargetName"):
            self.name = args(m)[0]
            return "null"
        if m == "TS.getCoordinates":
            return {"RA": self.ra, "DEC": self.dec}
        if m == "TS.getTargetName":
            return json.dumps(self.name)
        return '"Server Running"' if m == "TS.status" else super().handle(m)


class World(object):
    def __init__(self, jitter=10.0, hidden=(77.0, 8.0), drift=(0.03, -0.02)):
        self.dir = tempfile.mkdtemp(prefix="pyxis_chain_")
        self.A, self.hidden, self.drift = np.array([[20.0, -10.0], [12.0, 19.0]]), np.array(hidden), np.array(drift)
        self.fibre = np.array([636.2, 629.9])       # where the light really goes in; the target starts at (633, 632)
        self.jitter, self.err, self.err2, self.t_err, self.t0 = jitter, np.zeros(2), np.zeros(2), time.time(), time.time()
        self.sky = self.looked_at = None
        self.lk = threading.Lock()
        self.rc = {"Navis": RC(), "Sinistra": RC()}
        self.ts = TS()
        self.fst, self.cst = Camera("FST", exptime=10000.0, gain=1.0), Camera("CST", exptime=250000.0, gain=25.0)
        self.cm, self.fi = CM(self), FI(self)
        self.sc = SC(self, os.path.join(self.dir, "science_camera"))
        self.ca, self.da = Aux(self, 2900), Aux(self, 880)
        self.other = {}
        self.ps_port = {"Navis": free_port(), "Sinistra": free_port()}
        self.fs_port, self.fsm_port = free_port(), free_port()
        self.proc = {}
        self._files()

    # ------------------------------------------------------------- the sky
    def _true_sky(self):
        """sim_sky of Sinistra's plate solver, with the same switch-on values."""
        if self.sky is None:
            sys.path.insert(0, os.path.join(self.dir, "plate_solver"))
            import pytomlpp
            import sim_sky
            with open(os.path.join(self.dir, "plate_solver", "Sinistra.toml"), "rb") as f:
                cfg = pytomlpp.load(f)
            rc = self.rc["Sinistra"]

            def ask(_):
                y, e = rc.sky_angles()
                return json.dumps({"delta_motors": [y, 0, 0, 0, 0, 0, e], "el_dir": rc.el_true})
            self.sky = sim_sky.SimSky(cfg, ask)
        return self.sky

    def sim_sky_on(self, minutes=60):
        for name in ("Navis", "Sinistra"):
            self.sim_sky_on_one(name, minutes)

    def sim_sky_on_one(self, name, minutes=60):
        r = self.ask(self.ps_port[name], "PS.sim_sky 1,%d" % minutes, 5000)
        assert r and r["ok"], r
        if name == "Sinistra":
            st, s = r["status"], self._true_sky()
            y, e = self.rc[name].sky_angles()
            s.alt0, s.az0 = st["start_alt_az"]
            s.base, s.yaw0, s.el0, s.still, s.t_on, s.on = st["base"], y, e, False, time.time(), True

    def star_on_fi(self):
        """FI pixel of the star with the piezos in the middle, or None."""
        s = self.sky
        if self.ts.ra:
            self.looked_at = (self.ts.ra, self.ts.dec)  # the star stays in the sky when the target server forgets it
        if s is None or not s.on or self.looked_at is None:
            return None
        with self.lk:
            t = time.time()
            dt = t - self.t_err
            a = math.exp(-dt / 4.0)
            self.t_err = t
            self.err = a * self.err + np.random.normal(0, 1, 2) * math.sqrt(max(0.0, 1 - a * a)) * self.jitter / 14.2
            b = math.exp(-dt / 0.5)     # nothing faster than about 0.3 Hz, as far as the data of 9 December show
            self.err2 = b * self.err2 + (1 - b) * self.err
            e = self.err2.copy()
        xy = s.project(self.looked_at[0], self.looked_at[1], s.pointing(t))
        if xy is None:
            return None
        d = np.array([xy[0] - s.ref[0], xy[1] - s.ref[1]]) + e
        return np.array([633.0, 632.0]) + self.A @ (d - self.hidden) + self.drift * (t - self.t0)

    def true_pixel(self):
        """Star tracker pixel that puts the star on the FI server's target now."""
        t = np.array(self.fi.target[2]) - np.array([633.0, 632.0]) - self.drift * (time.time() - self.t0)
        return np.array(self._true_sky().ref) + self.hidden + np.linalg.solve(self.A, t)

    def in_fibre(self):
        p = self.fi.spot()
        return 0.0 if p is None else math.exp(-float((p - self.fibre) @ (p - self.fibre)) / 1.35 ** 2)

    # ------------------------------------------------------------- the real programs
    def _files(self):
        j = os.path.join
        S = j(REPO, "servers")
        shutil.copytree(j(S, "plate_solver"), j(self.dir, "plate_solver"),
                        ignore=shutil.ignore_patterns("index_files", "output", "__pycache__", "astrometry", "tetra3*"))
        shutil.copytree(j(S, "fi_search"), j(self.dir, "fi_search"), ignore=shutil.ignore_patterns("data", "__pycache__"))
        os.makedirs(j(self.dir, "plate_solver", "output"), exist_ok=True)
        for f in ("sep", "tetra3"):     # needed to find stars in real images only
            with open(j(self.dir, "plate_solver", f + ".py"), "w") as h:
                h.write("# not used with the simulated sky\n")
        # the stored stars, moved so that they cross the meridian about now at altitude ~70
        p = j(self.dir, "plate_solver", "sim_sky", "sim_sky_2026-10-08.json")
        with open(p) as h:
            s = json.load(h)
        t = time.time()
        lst = (100.46061837 + 0.98564736629 * (t - 946728000) / 86400 + 15 * ((t % 86400) / 3600) + 149.0062) % 360
        shift = lst - 1.0 - s["base"]["ra"]
        for x in s["stars"] + [s["base"]]:
            x["ra"], x["dec"] = (x["ra"] + shift) % 360, x["dec"] - 10.0
        with open(p, "w") as h:
            json.dump(s, h)
        near = [x for x in s["stars"] if 0.6 < math.hypot((x["ra"] - s["base"]["ra"]) * 0.54, x["dec"] - s["base"]["dec"]) < 1.2]
        best = max(near, key=lambda x: x["flux"])
        self.star = (best["ra"], best["dec"])
        for name, cam in (("Navis", self.fst), ("Sinistra", self.cst)):
            with open(j(S, "plate_solver", name + "_astrometry.toml"), encoding="utf-8") as h:
                t = h.read()
            for k, v in (("IP", "127.0.0.1"), ("target_IP", "127.0.0.1"), ("NavisIP", "127.0.0.1"), ("target_port", self.ts.port),
                         ("platesolver_port", self.ps_port[name]), ("robot_control_port", self.rc[name].port), ("camera_port", cam.port),
                         ("tiptilt_port", self.fi.port)):
                t = re.sub(r'(?m)^%s = "[^"]*"' % k, '%s = "%s"' % (k, v), t)
            assert "192.168" not in re.sub(r"#.*", "", t)
            with open(j(self.dir, "plate_solver", name + ".toml"), "w", encoding="utf-8") as h:
                h.write(t + "\n[SimSky]\nperiod_s = %s\n" % (0.4 if name == "Sinistra" else 1.5))
        with open(j(S, "fi_search", "fi_search.toml"), encoding="utf-8") as h:
            t = h.read()
        t = re.sub(r"(?m)^port = \d+", "port = %d" % self.fs_port, t)
        for k, v in (("deputy_plate_solver", self.ps_port["Sinistra"]), ("deputy_robot", self.rc["Sinistra"].port),
                     ("navis_plate_solver", self.ps_port["Navis"]), ("navis_robot", self.rc["Navis"].port), ("fi_camera", self.fi.port),
                     ("coarse_met", self.cm.port), ("chief_aux", self.ca.port), ("science_camera", self.sc.port)):
            t, n = re.subn(r'(?m)^(%s\s*)= "[^"]*"' % k, r'\1= "127.0.0.1:%d"' % v, t)
            assert n == 1, k
        assert "192.168" not in re.sub(r"#.*", "", t)
        t, n = re.subn(r"(?m)^\[calibration\].*$", "[calibration]\nallow_simulated = true", t)
        assert n == 1
        with open(j(self.dir, "fi_search", "test.toml"), "w", encoding="utf-8") as h:
            h.write(t)
        # state machine
        g = j(self.dir, "gui")
        os.makedirs(j(g, "classes"))
        os.makedirs(j(g, "FSMcommand_log"))
        shutil.copy(j(REPO, "gui", "fsm.py"), g)
        for f in os.listdir(j(REPO, "gui", "classes")):
            if f.endswith(".py"):
                shutil.copy(j(REPO, "gui", "classes", f), j(g, "classes"))
        ports = {"NavisRobotControl": self.rc["Navis"].port, "SinistraRobotControl": self.rc["Sinistra"].port,
                 "NavisPlateSolver": self.ps_port["Navis"], "SinistraPlateSolver": self.ps_port["Sinistra"],
                 "NavisStarTracker": self.fst.port, "SinistraStarTracker": self.cst.port, "SinistraCoarseMet": self.cm.port,
                 "NavisFiberInjection": self.fi.port, "NavisScienceCam": self.sc.port, "NavisTargetControl": self.ts.port,
                 "NavisChiefAux": self.ca.port, "SinistraDeputyAux": self.da.port}
        with open(j(REPO, "gui", "port_setup.toml"), encoding="utf-8") as h:
            lines = h.read().splitlines()
        out, name = [], None
        for line in lines:
            if re.match(r"\s*(FSM|Navis|Dextra|Sinistra|External)\s*=\s*\"", line):
                line = re.sub(r'"[^"]*"', '"127.0.0.1"', line, count=1)
            elif re.match(r"\s*FSM_port\s*=", line):
                line = 'FSM_port = "%d"' % self.fsm_port
            m = re.match(r"\s*name\s*=\s*\"(\w+)\"", line)
            name = m.group(1) if m else name
            if re.match(r"\s*search_port\s*=", line):
                line = 'search_port = "%d"' % self.fs_port
            if re.match(r"\s*port\s*=", line):
                if name not in ports:
                    self.other[name] = Server()
                    ports[name] = self.other[name].port
                line = 'port = "%d"' % ports[name]
            out.append(line)
        self.port_setup = j(g, "port_setup.toml")
        with open(self.port_setup, "w", encoding="utf-8") as h:
            h.write("\n".join(out))
        self.lab_ips = [l for l in out if "192.168" in l.split("#")[0]]

    def spawn(self, name):
        j = os.path.join
        where, cmd = {"fsm": ("gui", ["fsm.py", self.port_setup]), "fs": ("fi_search", ["fi_search.py", "test.toml"]),
                      "ps_Navis": ("plate_solver", ["run_plate_solver.py", "Navis.toml"]),
                      "ps_Sinistra": ("plate_solver", ["run_plate_solver.py", "Sinistra.toml"])}[name]
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        with open(j(self.dir, name + ".txt"), "a", encoding="utf-8") as out:
            self.proc[name] = subprocess.Popen([sys.executable, "-u"] + cmd, cwd=j(self.dir, where), env=env, stdout=out, stderr=subprocess.STDOUT,
                                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def kill(self, name):
        self.proc[name].kill()
        self.proc[name].wait()

    def start(self):
        assert not self.lab_ips, self.lab_ips
        for name in ("ps_Navis", "ps_Sinistra", "fs", "fsm"):
            self.spawn(name)
        end = time.time() + 60
        for port, cmd in ((self.ps_port["Navis"], "PS.status"), (self.ps_port["Sinistra"], "PS.status"), (self.fs_port, "FS.status"),
                          (self.fsm_port, "status")):
            while self.ask(port, cmd, 1500) is None:
                assert time.time() < end, "%s: no answer, see %s" % (cmd, self.dir)
                time.sleep(0.3)
        return self

    def stop(self):
        for p in self.proc.values():
            p.kill()

    @staticmethod
    def ask(port, command, ms=3000):
        s = zmq.Context.instance().socket(zmq.REQ)
        s.setsockopt(zmq.LINGER, 0)
        s.RCVTIMEO = s.SNDTIMEO = ms
        s.connect("tcp://127.0.0.1:%d" % port)
        try:
            s.send_string(command)
            r = s.recv_string()
        except zmq.ZMQError:
            return None
        finally:
            s.close()
        try:
            return json.loads(r)
        except ValueError:
            return r

    def env(self):
        """Environment for tools/night/*.py."""
        import tomllib
        with open(self.port_setup, "rb") as h:
            cfg = tomllib.load(h)
        o = {"FSM": {"ip": "127.0.0.1", "port": self.fsm_port}}
        for robot in ("Navis", "Dextra", "Sinistra"):
            o[robot] = {"ip": "127.0.0.1"}
            for k, v in cfg[robot].items():
                if isinstance(v, dict) and "port" in v:
                    o[robot][k] = {"port": int(v["port"])}
        o["Navis"]["FiberInjection"]["search_port"] = self.fs_port
        return dict(os.environ, PYXIS_NIGHT_OVERRIDE=json.dumps(o), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")


if __name__ == "__main__":      # does it start?
    w = World()
    print(w.dir, w.star, flush=True)
    try:
        w.start()
        w.sim_sky_on()
        for port, cmd in ((w.fs_port, "FS.status"), (w.fsm_port, "motor_status"), (w.fsm_port, "fsm_status ST"), (w.ps_port["Sinistra"], "PS.sim_status")):
            print(cmd, str(w.ask(port, cmd))[:300])
    finally:
        w.stop()
