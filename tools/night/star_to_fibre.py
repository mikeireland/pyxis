#!/usr/bin/env python3
"""
From a chosen star to its light in the fibre, one step after the other (2026-12-17). Runs on the control PC.

    python star_to_fibre.py status                     read-only: which steps are done
    python star_to_fibre.py run --target Achernar      preview: what would be done, nothing is sent
    python star_to_fibre.py run --target Achernar --go do it. THE ROBOTS MOVE.
    python star_to_fibre.py run --target 24.4285,-57.2368 --name Achernar --go     by coordinates, keeping the name
    python star_to_fibre.py run --go --to search       stop after the step "search"
    python star_to_fibre.py run --go --from lock       begin at the step "lock"
    python star_to_fibre.py watch                      read-only: one line every few seconds
    python star_to_fibre.py calibration                read-only: was the star tracker pixel measured again?
    python star_to_fibre.py calibration --save         make the new pixel the default (--discard, --undo)
    python star_to_fibre.py stop                       end everything, robots standing

Steps:
    robots   the control loops run, the readings make sense, the motors have power
    target   --target NAME (SIMBAD) or RA,DEC in degrees; without it the target already set is used
    stars    star tracker cameras on, one image solved on each robot: how far does it have to turn?
    track    the deputy first, then Navis: level, slew, closed loop
    align    LED flash, pupil alignment (stays on: the baseline turns with the sky)
    camera   fibre injection (FI) camera set for a star
    search   spiral search until the star is on the FI camera, then held on the target pixel
    lock     tip/tilt piezos on
    fibre    find the exact pixel of the fibre with the science camera

A step that is already done is skipped, so after a problem the same command can simply be given again. When a step
fails, the steps before it stay on (the robots go on tracking). Nothing here has any knowledge of its own: every loop
runs in the servers on the robots, so this program may be interrupted at any time. Interrupting it does NOT stop the
robots; "stop" does. "stop" is not an emergency stop: for that use the switch of the motor power.

While the star is held on the fibre, the search server measures which pixel of the deputy's star tracker belongs to it
and notes it down. "run" reports it at the end. It is the default for the next nights only after "calibration --save".
"""
import argparse
import json
import math
import os
import re
import sys
import time

from pyxis_night import Robot, altaz_now, ask, ask_json, load_setup, target_address, wrap180, HERE

STEPS = ["robots", "target", "stars", "track", "align", "camera", "search", "lock", "fibre"]
CHINESE = {"robots": "机器人就绪", "target": "设目标星", "stars": "星敏感器解星图", "track": "两台跟踪这颗星",
           "align": "光瞳对准", "camera": "光纤相机设成看星", "search": "螺旋搜索，把星挪到目标像素", "lock": "压电细锁",
           "fibre": "找光纤的准确位置"}

MIN_ALT_DEG = 45.0          # as in the GUI's Set Target button
TRACK_OK_ARCSEC = 90.0      # on the sky, median over 8 s
TRACK_TIMEOUT_S = 420.0
ALIGN_OK_MM, ALIGN_USABLE_MM, ALIGN_TIMEOUT_S = 5.0, 10.0, 300.0   # fi_search pauses beyond 10 mm
FI_WINDOW = (420, 252, 500, 600)                                   # x, y, width, height: contains the whole field
SLOW_MS = 70000             # connect, stop, reconfigure: the camera servers answer only when it is done


class StepFailed(Exception):
    pass


class Night(object):
    def __init__(self, setup, args):
        self.setup, self.args = setup, args
        self.deputy = args.deputy
        self.robots = {n: Robot(n, setup) for n in (self.deputy, "Navis")}
        navis = setup["Navis"]
        self.ip = navis["ip"]
        self.ports = {"CM": navis["%sCoarseMet" % self.deputy]["port"], "FI": navis["FiberInjection"]["port"],
                      "SC": navis["ScienceCamera"]["port"],
                      "FS": int(navis["FiberInjection"].get("search_port") or navis["FiberInjection"]["settings"].get("search_port", 4140))}
        self.log_file = None
        if getattr(args, "go", False) or args.command == "stop":
            folder = os.path.join(HERE, "logs")
            os.makedirs(folder, exist_ok=True)
            self.log_file = os.path.join(folder, time.strftime("star_to_fibre_%Y%m%d.log"))

    # -------------------------------------------------------------- talking
    def say(self, text):
        line = time.strftime("%H:%M:%S  ") + text
        print(line, flush=True)
        if self.log_file:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def ask(self, prefix, command, timeout_ms=4000):
        r = ask(self.ip, self.ports[prefix], "%s.%s" % (prefix, command), timeout_ms)
        return None if r is None else r.strip().strip('"')

    def ask_json(self, prefix, command, timeout_ms=4000):
        """The reply as a dictionary, {} if there is none."""
        r = ask_json(self.ip, self.ports[prefix], "%s.%s" % (prefix, command), timeout_ms)
        return r if isinstance(r, dict) and "_text" not in r else {}

    def fsm(self, command, timeout_ms=6000):
        for _ in range(3):      # it is busy for some seconds when a server does not answer
            r = ask(self.setup["FSM"]["ip"], self.setup["FSM"]["port"], command, timeout_ms)
            if r is not None:
                return r
        raise StepFailed("状态机不回话（命令 %s）。看 Navis 上 fsm.py 在不在跑" % command.split()[0])

    def fsm_start(self, command):
        r = self.fsm(command).strip().strip('"')
        if r not in ("null", "None", ""):
            raise StepFailed("状态机拒绝了 %s：%s" % (command, r))

    def process(self, kind, robot):
        """State of a process of the state machine: "STOP", "SLEW_CLOSE", "TRACKING", ..."""
        m = re.search(r"'%s': <\w+\.(\w+)" % robot, self.fsm("fsm_status %s" % kind))
        return m.group(1) if m else "?"

    @staticmethod
    def wait(condition, timeout_s, every_s=0.5):
        end = time.time() + timeout_s
        while True:
            r = condition()
            if r:
                return r
            if time.time() > end:
                return r
            time.sleep(every_s)

    # -------------------------------------------------------------- 1 robots
    def loop_runs(self, robot):
        a = robot.rc_status()
        if not a or "loop_counter" not in a:
            return None, False
        time.sleep(0.3)
        b = robot.rc_status() or a
        return b, b.get("loop_counter") != a["loop_counter"]

    def robots_done(self):
        for name, r in self.robots.items():
            s, runs = self.loop_runs(r)
            if not s:
                return False, "%s 的机器人控制不回话" % name
            if not runs:
                return False, "%s 的控制循环没开" % name
            if s.get("link", "ok") != "ok" or s.get("fault"):
                return False, "%s：%s" % (name, s.get("fault") or s.get("link"))
            if s.get("gss_state") == "ROBOT_IDLE":
                return False, "%s 在空闲状态，没和电机板说话" % name
            if s.get("roll") is None or s.get("pitch") is None or max(abs(s["roll"]), abs(s["pitch"])) > 18000:
                return False, "%s 的倾角读数不对（横滚 %s，俯仰 %s）" % (name, s.get("roll"), s.get("pitch"))
            if not s.get("el_dir_set"):
                return False, "%s 的俯仰方向没设（先运行 pyxis_night.py probe %s）" % (name, name)
        try:
            m = json.loads(self.fsm("motor_status"))
            p = json.loads(self.fsm("power_status"))
        except ValueError:
            return False, "状态机没给出电机电流"
        for name in self.robots:
            if m.get(name, {}).get("level") not in ("OK", "UNKNOWN"):
                return False, "%s 的电机电源：%s" % (name, m.get(name, {}).get("level"))
            if p.get(name, {}).get("level") == "CRITICAL":
                return False, "%s 的电池太低，先换电池" % name
        return True, "两台的控制循环都在转，读数正常"

    def robots_do(self):
        for name, r in self.robots.items():
            s, runs = self.loop_runs(r)
            if not s:
                raise StepFailed("%s 的机器人控制不回话" % name)
            if not runs or s.get("gss_state") == "ROBOT_IDLE":
                self.say("%s：启动控制循环（RC.start，再发零速度 RC.stop）" % name)
                r.rc("RC.start")
                time.sleep(1.5)
                r.rc("RC.stop")
        self.wait(lambda: self.robots_done()[0], 10)

    # -------------------------------------------------------------- 2 target
    def target(self):
        ip, port = target_address(self.setup)
        c = ask_json(ip, port, "TS.getCoordinates") or {}
        try:
            return float(c["RA"]), float(c["DEC"])
        except (KeyError, TypeError, ValueError):
            return None

    def wanted(self):
        """(ra, dec, name) asked for with --target, or None."""
        text = self.args.target
        if not text:
            return None
        if getattr(self, "_wanted", None):
            return self._wanted
        m = re.fullmatch(r"\s*([-+\d.]+)\s*,\s*([-+\d.]+)\s*", text)
        if m:
            # 2026-12-17: --name keeps the star's name in the target server when it is given by coordinates
            name = (getattr(self.args, "name", None) or "").strip() or "RA %s Dec %s" % m.groups()
            self._wanted = float(m.group(1)) % 360.0, float(m.group(2)), name
            return self._wanted
        sys.path.insert(0, os.path.join(HERE, "..", "..", "gui", "classes"))
        import simbad_mirror
        try:
            table, server = simbad_mirror.run(lambda simbad: simbad.query_object(text))
        except RuntimeError as error:
            raise StepFailed("查不到星名（%s）。可以直接给坐标：--target RA度,Dec度" % error)
        if table is None or len(table) == 0:
            raise StepFailed("SIMBAD 里没有“%s”" % text)
        low = {c.lower(): c for c in table.colnames}
        ra, dec = table[low["ra"]][0], table[low["dec"]][0]
        if not isinstance(ra, (int, float)) and " " in str(ra):     # older astroquery: "01 37 42.8"
            from astropy.coordinates import SkyCoord
            p = SkyCoord(str(ra), str(dec), unit=("hourangle", "deg"))
            ra, dec = p.ra.deg, p.dec.deg
        self._wanted = float(ra), float(dec), text
        return self._wanted

    def target_done(self):
        have, want = self.target(), self.wanted()
        if have is None:
            return False, "Target 服务器不回话"
        if want is not None and (abs(wrap180(have[0] - want[0])) > 0.01 or abs(have[1] - want[1]) > 0.01):
            return False, "要把目标设成 %s（RA %.4f，Dec %.4f）" % (want[2], want[0], want[1])
        if have == (0.0, 0.0):
            return False, "还没有目标：用 --target 给一颗星"
        alt, az = altaz_now(*have)
        if alt < MIN_ALT_DEG:
            return False, "目标现在高度只有 %.1f°（至少要 %.0f°）" % (alt, MIN_ALT_DEG)
        return True, "目标 RA %.4f  Dec %.4f，高度 %.1f°，方位 %.1f°" % (have[0], have[1], alt, az)

    def target_do(self):
        want = self.wanted()
        if want is None:
            return
        alt, az = altaz_now(want[0], want[1])
        if alt < MIN_ALT_DEG:
            raise StepFailed("%s 现在高度只有 %.1f°（至少要 %.0f°），换一颗星或等一等" % (want[2], alt, MIN_ALT_DEG))
        tracking = [n for n, r in self.robots.items() if (r.rc_status() or {}).get("gss_state") == "ROBOT_TRACK"]
        if tracking:
            raise StepFailed("%s 正在跟踪另一颗星。先运行 stop，再换目标" % "、".join(tracking))
        ip, port = target_address(self.setup)
        ask(ip, port, "TS.setCoordinates %.6f,%.6f" % (want[0], want[1]))
        ask(ip, port, 'TS.setTargetName "%s"' % want[2].replace('"', ""))

    # -------------------------------------------------------------- 3 stars
    def tracking(self, name):
        s = self.robots[name].rc_status() or {}
        return s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status") == 3, s

    def stars_done(self):
        if all(self.tracking(n)[0] for n in self.robots):
            return True, "两台已经在跟踪"
        return False, "要让两台的星敏感器每帧存盘，各解一张星图"

    def camera_saving(self, name):
        r = self.robots[name]
        state = (r.cam_json("status") or {}).get("camstate", "")
        if not state:
            raise StepFailed("%s 的星敏感器服务器不回话" % name)
        if "Not Connected" in state:
            self.say("%s：连接星敏感器" % name)
            reply = r.cam("connect", SLOW_MS)
            state = (r.cam_json("status") or {}).get("camstate", "")
            if "Not Connected" in state or not state:
                raise StepFailed("%s 的星敏感器连不上：%s" % (name, reply))
        exptime = (r.cam_json("getparams") or {}).get("exptime", 0)
        if "Saving 1 frames" in state and exptime >= 100000:
            return
        if name == "Navis":
            reply = r.cam("switchPlateSolve", SLOW_MS) or ""
            if "Switched" not in reply:
                raise StepFailed("Navis 的星敏感器没有切到解星图模式：%s" % reply)
        else:
            if "Running" in state:
                r.cam("stop", SLOW_MS)
            reply = r.cam("start 1,0", SLOW_MS) or ""
            if "Starting" not in reply:
                raise StepFailed("%s 的星敏感器没有开拍：%s" % (name, reply))
            if exptime < 100000:
                self.say("注意：%s 的星敏感器曝光只有 %.0f ms，解星图一般用 250 ms" % (name, exptime / 1000.0))

    def solve(self, name):
        r, why = self.robots[name], "不回话"
        for _ in range(3):
            a = ask_json(r.ip, r.port("PlateSolver"), "PS.solve_now 12,5") or {}
            if "id" not in a:
                raise StepFailed("%s 的 plate solver 不回话，或版本太旧" % name)

            def result():
                b = ask_json(r.ip, r.port("PlateSolver"), "PS.solve_result") or {}
                return b.get("result") if not b.get("running", True) else None
            res = self.wait(result, 30) or {}
            if res.get("solved"):
                return res
            why = res.get("reason", "没有结果")
            time.sleep(1)
        raise StepFailed("%s 解不出星图：%s。看镜头盖、云、露水、对焦" % (name, why))

    def stars_do(self):
        ra, dec = self.target()
        for name in self.robots:
            if self.tracking(name)[0]:
                continue
            self.camera_saving(name)
            s = self.solve(name)
            alt, az = altaz_now(ra, dec)
            d_az, d_alt = wrap180(az - s["az_deg"]), alt - s["alt_deg"]
            self.say("%s 现在指向高度 %.1f°、方位 %.1f°；到目标要转：方位 %+.1f°，高度 %+.1f°" % (name, s["alt_deg"], s["az_deg"], d_az, d_alt))
            if max(abs(d_az), abs(d_alt)) > self.args.max_turn:
                raise StepFailed("%s 要转的角度超过 %.0f°。先用手把它摆得近一些；线缆够长的话，也可以加 --max-turn %d" % (
                    name, self.args.max_turn, math.ceil(max(abs(d_az), abs(d_alt)) / 5.0) * 5))
        self.solved = True

    # -------------------------------------------------------------- 4 track
    def error_arcsec(self, s):
        """How far the star is from the reference pixel, on the sky; None if there is no fresh measurement."""
        o, t = s.get("st_offsets") or [0, 0], self.target()
        if not t or not 0 <= s.get("offset_age_s", -1) < 10:
            return None
        return math.hypot(o[0] * math.cos(math.radians(altaz_now(*t)[0])), o[1])

    def track_done(self):
        parts = []
        for name in self.robots:
            ok, s = self.tracking(name)
            ps = self.robots[name].ps_status() or {}
            if not ok or ps.get("state") != 1:
                return False, "%s 还没在跟踪（%s / %s）" % (name, s.get("gss_state"), s.get("st_state"))
            e = self.error_arcsec(s)
            if e is not None and e > 400:
                return False, "%s 离星还有 %.0f\"" % (name, e)
            parts.append("%s %s" % (name, "离星 %.0f\"" % e if e is not None else "最近没解出星图"))
        return True, "都在跟踪：" + "，".join(parts)

    def track_do(self):
        for name in self.robots:
            ok, s = self.tracking(name)
            e = self.error_arcsec(s) if ok else None
            if ok and e is not None and e < TRACK_OK_ARCSEC:
                continue
            if not ok and not getattr(self, "solved", False):
                self.stars_do()     # with --from track: nobody has looked yet how far it has to turn
            self.track_one(name, start=not ok)

    def track_one(self, name, start):
        r = self.robots[name]
        if start:
            self.say("%s：开始找星流程（会调平、盲转，再进闭环跟踪）" % name)
            self.fsm_start("start_STprocess %s" % name)
        t0, state, first_alt, good, t_closed = time.time(), "", None, [], None
        while True:
            time.sleep(0.5)
            s = r.rc_status() or {}
            if s.get("st_state") and s["st_state"] != state:
                state = s["st_state"]
                o = s.get("st_offsets", [0, 0])
                self.say("%s：%s（离目标 方位 %+.0f\"，高度 %+.0f\"）" % (name, state, o[0], o[1]))
                if state == "ST_SLEW_BLIND":
                    first_alt = abs(o[1])
                t_closed = time.time() if state == "ST_SLEW_CLOSE" else None
            if time.time() - t0 > 5 and self.process("ST", name) == "STOP":
                raise StepFailed("%s 的找星流程自己停了：%s" % (name, s.get("fault") or "看状态机的事件日志"))
            fresh = 0 <= s.get("offset_age_s", -1) < 2 and t_closed and time.time() - t_closed > 2
            if fresh:
                alt = abs(s["st_offsets"][1])
                if first_alt is None:
                    first_alt = alt
                # with the elevation direction the wrong way round it turns away from the star
                if alt > first_alt + 900 and alt > 1.3 * first_alt:
                    self.fsm("stop_STprocess %s" % name)
                    raise StepFailed("%s 的高度偏差越转越大（%.0f\" 变成 %.0f\"），已停下。镜头多半倒向了另一侧：发 RC.set_el_dir %d 再来" % (
                        name, first_alt, alt, -int(s.get("el_dir", 1))))
                good = [(t, e) for t, e in good if time.time() - t < 8] + [(time.time(), self.error_arcsec(s))]
                values = sorted(e for _, e in good if e is not None)
                if len(values) >= 8 and values[len(values) // 2] < TRACK_OK_ARCSEC:
                    self.say("%s：跟上了，离星 %.0f\"" % (name, values[len(values) // 2]))
                    return
            if time.time() - t0 > TRACK_TIMEOUT_S:
                ps = r.ps_status() or {}
                raise StepFailed("%s %.0f 分钟还没跟上（%s；plate solver：%s）" % (name, TRACK_TIMEOUT_S / 60, state, ps.get("description")))

    # -------------------------------------------------------------- 5 align
    def alignment(self):
        """(up/down mm, sideways mm, measurement) or None."""
        c = self.setup["Navis"]["%sCoarseMet" % self.deputy]["settings"]
        r = self.ask_json("CM", "getAlignmentError %s, %s, %s, %s" % (c["beta"], c["gamma"], json.dumps({"x": c["x0"][0], "y": c["x0"][1]}),
                                                                     json.dumps({"x": c["alpha_c"][0], "y": c["alpha_c"][1]})))
        try:
            return float(r["dlt_p"]["x"]), float(r["dlt_p"]["y"]), (r["alpha_1"], r["alpha_2"])
        except (KeyError, TypeError, ValueError):
            return None

    def align_done(self):
        if self.process("CM", self.deputy) == "STOP":
            return False, "光瞳对准没开"
        a = self.alignment()
        time.sleep(1.5)
        b = self.alignment()
        if a is None or b is None:
            return False, "粗测量相机不回话"
        if a[2] == b[2]:
            return False, "灯的位置不更新"
        ok = max(abs(b[0]), abs(b[1])) < ALIGN_USABLE_MM
        return ok, "上下 %+.1f mm，左右 %+.1f mm" % b[:2]

    def align_do(self):
        state = self.ask_json("CM", "status").get("camstate", "")
        if not state:
            raise StepFailed("粗测量相机服务器不回话")
        if "Not Connected" in state:
            self.say("连接粗测量相机")
            reply = self.ask("CM", "connect", SLOW_MS)
            state = self.ask_json("CM", "status").get("camstate", "")
            if "Not Connected" in state or not state:
                raise StepFailed("粗测量相机连不上：%s" % reply)
        if "Saving 1 frames" not in state:
            # the LED flash is only measured right with one frame per file
            if "Running" in state:
                self.ask("CM", "stop", SLOW_MS)
            reply = self.ask("CM", "start 1,0", SLOW_MS) or ""
            if "Starting" not in reply:
                raise StepFailed("粗测量相机没有开拍：%s" % reply)
        before = self.ask_json("CM", "getLEDs")
        self.ask("CM", "enableLEDs 1")

        def new():
            d = self.ask_json("CM", "getLEDs")
            return d if d and d != before and min(d.values()) > 0 else None
        if not self.wait(new, 12):
            raise StepFailed("粗测量相机没有同时看到 %s 的两颗灯：灯要朝着 Navis、都在画面里，中间没有东西挡着" % self.deputy)
        if self.process("CM", self.deputy) == "STOP":
            self.say("开始光瞳对准（%s 会左右、上下慢慢挪，每秒最多 3 mm；之后一直开着）" % self.deputy)
            self.fsm_start("start_CMalign %s" % self.deputy)
        t0, good, history, last_said, seen = time.time(), 0, [], 0.0, None
        while True:
            time.sleep(1.0)
            a = self.alignment()
            if a is None:
                continue
            if a[2] != seen:
                seen = a[2]
                good = good + 1 if max(abs(a[0]), abs(a[1])) < ALIGN_OK_MM else 0
                history = [h for h in history if time.time() - h[0] < 25] + [(time.time(), a[0], a[1])]
            if good >= 3:
                self.say("光瞳对准了：上下 %+.1f mm，左右 %+.1f mm" % a[:2])
                return
            if time.time() - last_said > 8:
                last_said = time.time()
                self.say("光瞳：上下 %+.1f mm，左右 %+.1f mm" % a[:2])
            still = len(history) > 10 and history[-1][0] - history[0][0] > 20 and max(h[1] for h in history) - min(h[1] for h in history) < 0.5
            if still and abs(a[1]) < ALIGN_OK_MM:
                if abs(a[0]) < ALIGN_USABLE_MM:
                    self.say("注意：上下偏差停在 %+.1f mm 不动了，%s 的腿可能降到底了。还能用，继续" % (a[0], self.deputy))
                    return
                raise StepFailed("上下偏差停在 %+.1f mm 不动了：%s 的腿多半到头了。把 Navis 升高一些再来" % (a[0], self.deputy))
            if time.time() - t0 > ALIGN_TIMEOUT_S:
                raise StepFailed("光瞳对准 %.0f 分钟没收敛（上下 %+.1f mm，左右 %+.1f mm）" % ((ALIGN_TIMEOUT_S / 60,) + a[:2]))

    # -------------------------------------------------------------- 6 camera
    def camera_done(self):
        t = self.ask_json("FI", "tiptilt_status")
        if not t:
            return False, "光纤相机服务器不回话，或版本太旧"
        if t.get("flag"):
            return True, "细锁已经开着，相机设置不动"
        state = self.ask_json("FI", "status").get("camstate", "")
        p = self.ask_json("FI", "getparams")
        want = (self.args.exposure * 1000.0, self.args.gain) + FI_WINDOW
        have = (p.get("exptime", 0), p.get("gain", 0), p.get("offsetX"), p.get("offsetY"), p.get("width"), p.get("height"))
        if "Running" in state and abs(have[0] - want[0]) < 0.05 * want[0] and abs(have[1] - want[1]) < 0.5 and have[2:] == want[2:]:
            return True, "在拍，%g ms，增益 %g" % (self.args.exposure, self.args.gain)
        return False, "要设成 %g ms、增益 %g（现在 %g ms、增益 %g，%s）" % (self.args.exposure, self.args.gain, have[0] / 1000.0, have[1], state or "没连接")

    def camera_do(self):
        state = self.ask_json("FI", "status").get("camstate", "")
        if "Not Connected" in state:
            self.say("连接光纤相机")
            reply = self.ask("FI", "connect", SLOW_MS)
            state = self.ask_json("FI", "status").get("camstate", "")
            if "Not Connected" in state or not state:
                raise StepFailed("光纤相机连不上：%s" % reply)
        if "Running" in state:
            self.ask("FI", "stop", SLOW_MS)
        p = self.ask_json("FI", "getparams")
        p.update(exptime=self.args.exposure * 1000.0, gain=self.args.gain, offsetX=FI_WINDOW[0], offsetY=FI_WINDOW[1], width=FI_WINDOW[2], height=FI_WINDOW[3])
        reply = self.ask("FI", "reconfigure_all " + json.dumps(p), SLOW_MS)
        reply2 = self.ask("FI", "start 0,0", SLOW_MS)
        if reply != "Camera Reconfigured" or "Starting" not in (reply2 or ""):
            raise StepFailed("光纤相机没有设好：%s / %s" % (reply, reply2))
        time.sleep(1.5)

    # -------------------------------------------------------------- 7 search
    def search_done(self):
        s = self.ask_json("FS", "status")
        if not s:
            return False, "搜索程序不回话（Navis 上的 fi_search.py）"
        if s.get("state") == "HOLDING":
            return True, "星在光纤相机上，粗锁保持着"
        return False, "还没找到星（%s）" % s.get("state")

    def search_do(self):
        rings = [int(v) for v in str(self.args.rings).split(",")]
        s = self.ask_json("FS", "status")
        attempts = rings if not s.get("running") else [None] + rings
        for n in attempts:
            if n is not None:
                r = self.ask_json("FS", "start %d" % n, 10000)
                if not r.get("ok"):
                    raise StepFailed("搜索没有开始：%s" % r.get("message", "不回话"))
                self.say("螺旋搜索，%d 圈（%d 个点）：%s 一小步一小步地转" % (n, (2 * n + 1) ** 2, self.deputy))
            said, t_said = "", 0.0
            while True:
                time.sleep(1.0)
                s = self.ask_json("FS", "status")
                state = s.get("state", "")
                if state != said or time.time() - t_said > 15:
                    said, t_said = state, time.time()
                    if s:
                        self.say("搜索：%s，第 %s / %s 点  %s" % (state, s.get("point"), s.get("points"), s.get("note", "")))
                if state == "HOLDING":
                    self.say("找到了，并挪到了目标像素。星敏感器上的参考像素现在是 %s" % (s.get("result") or {}).get("ref_pix"))
                    return
                if state == "NOT_FOUND":
                    break
                if state in ("FAILED", "STOPPED", "IDLE", "FOUND"):
                    raise StepFailed("搜索结束了：%s %s" % (state, s.get("note", "")))
        raise StepFailed("%d 圈都没找到。先在收光镜头前放一张白纸，看 %s 的光有没有照进来" % (rings[-1], self.deputy))

    # -------------------------------------------------------------- 8 lock
    def lock_state(self):
        t = self.ask_json("FI", "tiptilt_status")
        return t.get(self.deputy, {}), t

    def lock_done(self):
        d, t = self.lock_state()
        if not t:
            return False, "光纤相机服务器不回话，或版本太旧"
        if not d.get("on"):
            return False, "细锁没开"
        v = d.get("volts", [0, 0])
        return bool(d.get("locked")), "星在画面里 %.0f%% 的时间，离目标 %.1f 像素，压电 %.0f、%.0f V%s" % (
            100 * d.get("found", 0), d.get("rms_px", 0), v[0], v[1], ("，" + t["chief_aux_error"]) if t.get("chief_aux_error") else "")

    def lock_do(self):
        flag = 1 if self.deputy == "Dextra" else 2
        d, t = self.lock_state()
        if not d.get("on"):
            reply = self.ask("FI", "enable_tiptiltservo %d" % flag, SLOW_MS) or "不回话"
            self.say("开细锁：%s" % reply)
            if "servo on" not in reply and "already" not in reply:
                raise StepFailed("细锁没有开起来：%s" % reply)
        since = [None]

        def steady():
            if not self.lock_done()[0]:
                since[0] = None
                return False
            since[0] = since[0] or time.time()
            return time.time() - since[0] > 4
        if not self.wait(steady, 90):
            d, _ = self.lock_state()
            raise StepFailed("细锁 90 秒没有稳定锁住：%s（%s）" % (self.lock_done()[1], d.get("why", "")))

    # -------------------------------------------------------------- 9 fibre
    def fibre_done(self):
        f = self.ask_json("FS", "status").get("fibre") or {}
        if f.get("state") == "IN_FIBRE" and not f.get("running"):
            t, now = f["result"]["target"], self.ask_json("FI", "get_target_position %d" % (1 if self.deputy == "Dextra" else 2))
            if now and math.hypot(now.get("x", 0) - t[0], now.get("y", 0) - t[1]) < 0.5:
                return True, "星在光纤里，目标像素 (%.1f, %.1f)" % tuple(t)
        return False, "还没用科学相机找过光纤的位置"

    def fibre_do(self):
        state = self.ask("SC", "status") or ""
        if not state:
            raise StepFailed("科学相机服务器不回话")
        if "Not Connected" in state:
            self.say("连接科学相机")
            reply = self.ask("SC", "connect", SLOW_MS)
            if "Waiting" not in (self.ask("SC", "status") or ""):
                raise StepFailed("科学相机连不上：%s" % reply)
        for radius in (6, 10):
            f = self.ask_json("FS", "status").get("fibre") or {}
            if not f.get("running"):
                r = self.ask_json("FS", "fibre %d,0,%g" % (radius, self.args.science_exposure), 10000)
                if not r.get("ok"):
                    raise StepFailed("找光纤没有开始：%s" % r.get("message", "不回话"))
            self.say("把目标像素在 ±%d 像素里一点一点挪，看科学相机上有没有光" % radius)
            said, t_said = "", 0.0
            while True:
                time.sleep(1.0)
                f = self.ask_json("FS", "status").get("fibre") or {}
                if f and (f.get("state") != said or time.time() - t_said > 20):
                    said, t_said = f.get("state"), time.time()
                    self.say("找光纤：%s  %s" % (said, f.get("note", "")))
                if f and not f.get("running"):
                    break
            if f.get("state") == "IN_FIBRE":
                r = f["result"]
                self.say("星光进光纤了。光纤的准确位置是光纤相机上的 (%.1f, %.1f)，比原来的目标偏 %.1f 像素；亮、灭对比是噪声的 %.0f 倍" % (
                    r["target"][0], r["target"][1], r["moved_px"], r["onoff_snr"]))
                if r.get("spectrum"):
                    p = r["spectrum"]
                    self.say("光谱在科学相机（全幅坐标）：第一条的左上角 x=%d, y=%d，6 条里认出 %d 条" % (p["x"], p["y"], p["lines"]))
                self.say("这个目标像素只在内存里。要长期用，就把它写进 NavisFiberInjection.toml 的 %s target_x、target_y" % self.deputy)
                return
            if f.get("state") != "NO_LIGHT":
                raise StepFailed("找光纤结束了：%s %s" % (f.get("state"), f.get("note", "")))
        raise StepFailed("目标周围 ±10 像素里，科学相机上都看不到光。可能的原因：星太暗（加长 --science-exposure）；光纤没接到合束器；"
                         "光谱不在读出的窗口里（fi_search.toml 的 [fibre] window）")

    # -------------------------------------------------------------- the star tracker pixel, measured again
    def calibration_text(self, c):
        """Lines about the calibration in FS.status / FS.calibration."""
        new, now = c.get("proposed"), c.get("default")
        if not new:
            return ["星敏感器的标定像素：没有新的。%s" % (
                "现在用的默认值是 (%.1f, %.1f)（高度 %.0f° 时），来自%s" % (tuple(now["pixel"]) + (now["altitude_deg"], self.calibration_from(now["from"]))) if now else "")]
        out = ["星敏感器的新标定像素：(%.1f, %.1f)，高度 %.0f° 时，%s 测的，%d 秒里最多偏离 %.1f 像素，%s" % (
            tuple(new["pixel"]) + (new["altitude_deg"], new["when"], new["seconds"], new["spread_px"],
                                   "科学相机确认过光进了光纤" if new["in_fibre"] else "星在光纤相机的目标像素上，还没有用科学相机确认"))]
        out.append("现在的默认值是 (%.1f, %.1f)，来自%s，差 %.1f 像素，也就是 %.1f 角分" % (
            tuple(new["default"]) + (self.calibration_from(new["default_from"]), new["shift_px"], new["shift_arcmin"])))
        if new["simulated"]:
            out.append("这是在模拟天空里测的，不算数，存不了")
        else:
            out.append("已经记下来，但还没存成默认值。先问 Shan：要存就运行 star_to_fibre.py calibration --save，不要就 --discard")
        return out

    @staticmethod
    def calibration_from(text):
        m = re.search(r"saved on (.+)", text)
        return " %s 存的标定" % m.group(1) if m else " 2025 年 10 月的室内标定（fi_search.toml）"

    def calibration_report(self, wait_s):
        """At the end of "run": wait until the pixel has been measured in this hold, then tell."""
        s = self.ask_json("FS", "status")
        if s.get("state") != "HOLDING" or "calibration" not in s:
            return
        run, fibre = s.get("file", "").replace(".csv", ""), (s.get("fibre") or {}).get("state") == "IN_FIBRE"

        def there():
            c = self.ask_json("FS", "calibration")
            new = c.get("proposed")
            return c if new and new["run"] == run and (new["in_fibre"] or not fibre) else None
        c = there()
        if not c and wait_s:
            self.say("再等一会儿，等星稳定，记下它在星敏感器上的像素")
            c = self.wait(there, wait_s, 2.0)
        c = c or self.ask_json("FS", "calibration")
        for text in self.calibration_text(c):
            self.say(text)

    # -------------------------------------------------------------- everything
    def line(self):
        out = []
        for name in self.robots:
            s = self.robots[name].rc_status() or {}
            e = self.error_arcsec(s) if s else None
            good = s.get("gss_state") == "ROBOT_TRACK" and s.get("st_status") == 3
            out.append("%s %s%s" % (name, "跟踪" if good else "没在跟踪（%s）" % s.get("st_state"), " %.0f\"" % e if e is not None else ""))
            if s.get("fault"):
                out.append("！" + s["fault"])
        a = self.alignment()
        out.append("光瞳 %+.1f/%+.1f mm" % a[:2] if a else "光瞳 ?")
        f = self.ask_json("FS", "status")
        h = f.get("hold") or {}
        out.append("粗锁 %s%s" % (f.get("state", "?"), " %s px" % h["error_px"] if h.get("error_px") else ""))
        out.append("细锁 " + self.lock_done()[1])
        return " | ".join(out)


def cmd_status(night):
    print("%-8s %-6s %s" % ("步骤", "", ""))
    for step in STEPS:
        try:
            ok, text = getattr(night, step + "_done")()
        except StepFailed as error:
            ok, text = False, str(error)
        print("[%s] %-7s %s：%s" % ("好" if ok else "没", step, CHINESE[step], text), flush=True)
    return 0


def cmd_run(night, args):
    first, last = STEPS.index(args.first), STEPS.index(args.to)
    if last < first:
        print("--to 在 --from 前面")
        return 2
    if not args.go:
        print("这是预览，什么都没动。加 --go 才会做（机器人会动，要有人在旁边，能马上断电机电源）。\n")
    for step in STEPS[first:last + 1]:
        try:
            ok, text = getattr(night, step + "_done")()
            if ok:
                night.say("[%s] 已经好了：%s" % (CHINESE[step], text))
                continue
            night.say("[%s] %s" % (CHINESE[step], text))
            if not args.go:
                continue
            getattr(night, step + "_do")()
            if step == "stars":
                continue
            ok, text = getattr(night, step + "_done")()
            if not ok:
                raise StepFailed(text)
            night.say("[%s] 好了：%s" % (CHINESE[step], text))
        except StepFailed as error:
            night.say("[%s] 停在这一步：%s" % (CHINESE[step], error))
            on = [n for n, r in night.robots.items() if (r.rc_status() or {}).get("gss_state") == "ROBOT_TRACK"]
            if args.go and on:
                night.say("%s 还在跟踪。处理好以后重新运行同一条命令；要全部停下，运行 star_to_fibre.py stop" % "、".join(on))
            return 1
        except KeyboardInterrupt:
            night.say("被打断。机器人不会因此停下；要停下，运行 star_to_fibre.py stop")
            return 130
    if args.go and last >= STEPS.index("search"):
        night.calibration_report(90)
    return 0


def cmd_calibration(night, args):
    command = "calibration" + ("_save" if args.save else "_discard" if args.discard else "_undo" if args.undo else "")
    r = night.ask_json("FS", command)
    if not r or "default" not in r.get("calibration", r) and "proposed" not in r.get("calibration", r):
        print("搜索程序不回话，或版本太旧（Navis 上的 fi_search.py）")
        return 1
    if command != "calibration":
        done = {"_save": "存好了，以后的搜索从这个像素开始", "_discard": "新的不要了，默认值没变", "_undo": "退回到上一个默认值"}[command[11:]]
        night.say(done if r.get("ok") else "没有成功：%s" % r.get("message"))
    for text in night.calibration_text(r.get("calibration", r)):
        night.say(text)
    return 0 if r.get("ok", True) else 1


def cmd_watch(night, args):
    end = time.time() + args.seconds if args.seconds else None
    try:
        while end is None or time.time() < end:
            try:
                night.say(night.line())
            except StepFailed as error:
                night.say(str(error))
            time.sleep(args.every)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_stop(night):
    """The last step first, so that nothing pushes a robot that has just been stopped."""
    night.say("停下：搜索和粗锁、细锁、光瞳对准、两台的跟踪")
    night.say("搜索：%s" % night.ask("FS", "stop"))
    if night.lock_state()[1].get("flag"):
        night.say("细锁：%s" % night.ask("FI", "enable_tiptiltservo 0", SLOW_MS))
    bad = []
    for command in ["stop_CMalign %s" % night.deputy, "stop_range %s" % night.deputy] + ["stop_STprocess %s" % n for n in night.robots]:
        try:
            night.fsm(command)
        except StepFailed as error:
            bad.append(str(error))
    for name, r in night.robots.items():
        # the state machine has sent RC.stop; look whether the robot stands, and stop it directly if not
        def standing():
            a = r.rc_status() or {}
            time.sleep(1.0)
            b = r.rc_status() or {}
            if not a or not b:
                return False
            moved = max(abs(p - q) for p, q in zip(a["delta_motors"], b["delta_motors"]))
            return b.get("gss_state") != "ROBOT_TRACK" and moved < 20
        if not night.wait(standing, 4):
            r.rc("RC.stop")
            r.rc("RC.set_st 0")
            if not night.wait(standing, 8):
                bad.append("%s 没有确认停下，去断电机电源" % name)
                continue
        night.say("%s 停住了" % name)
    night.ask("CM", "enableLEDs 0")
    for text in bad:
        night.say("！" + text)
    return 1 if bad else 0


def main(argv=None):
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="From a chosen star to its light in the fibre")
    parser.add_argument("--deputy", default="Sinistra", choices=["Sinistra", "Dextra"])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="read-only: which steps are done")
    p = sub.add_parser("run", help="do the steps (preview without --go)")
    p.add_argument("--target", help="star name (SIMBAD), or RA,DEC in degrees")
    p.add_argument("--name", help="with --target RA,DEC: the star's name, kept in the target server (default: 'RA ... Dec ...')")
    p.add_argument("--go", action="store_true", help="really do it: the robots move")
    p.add_argument("--from", dest="first", default=STEPS[0], choices=STEPS)
    p.add_argument("--to", default=STEPS[-1], choices=STEPS)
    p.add_argument("--max-turn", type=float, default=45.0, help="refuse to turn a robot further than this (degrees)")
    p.add_argument("--rings", default="4,8,13", help="spiral search: rings, tried one after the other")
    p.add_argument("--exposure", type=float, default=20.0, help="FI camera, ms")
    p.add_argument("--gain", type=float, default=24.0, help="FI camera")
    p.add_argument("--science-exposure", type=float, default=0.0, help="science camera while looking for the fibre, ms (0: fi_search.toml)")
    p = sub.add_parser("watch", help="read-only: one line every few seconds")
    p.add_argument("--every", type=float, default=5.0)
    p.add_argument("--seconds", type=float, default=0.0, help="stop after this long (0: until interrupted)")
    sub.add_parser("stop", help="end everything, robots standing")
    p = sub.add_parser("calibration", help="the star tracker pixel measured on the sky (without option: only show it)")
    p = p.add_mutually_exclusive_group()
    p.add_argument("--save", action="store_true", help="make the new pixel the default for the next searches")
    p.add_argument("--discard", action="store_true", help="throw the new pixel away")
    p.add_argument("--undo", action="store_true", help="back to the default before the last one saved")
    args = parser.parse_args(argv)
    for name, value in (("target", None), ("name", None), ("exposure", 20.0), ("gain", 24.0), ("rings", "4,8,13")):
        if not hasattr(args, name):
            setattr(args, name, value)
    night = Night(load_setup(), args)
    if args.command == "status":
        return cmd_status(night)
    if args.command == "run":
        return cmd_run(night, args)
    if args.command == "watch":
        return cmd_watch(night, args)
    if args.command == "calibration":
        return cmd_calibration(night, args)
    return cmd_stop(night)


if __name__ == "__main__":
    sys.exit(main())
