#!/usr/bin/env python3
"""
Night-time helper for star tracking with Pyxis (2026-12-09). Runs on the control PC.

    python pyxis_night.py check [Navis Sinistra]     read-only: is everything ready?
    python pyxis_night.py where Navis                solve one image: where does it point, which
                                                     bright stars are in the field
    python pyxis_night.py where Navis --set 2        ... and make star 2 the target (0 = the
                                                     current pointing itself)
    python pyxis_night.py probe Navis                show what the direction test would do
    python pyxis_night.py probe Navis --go           do it: MOVES the goniometer and the wheels
                                                     by about 0.3 degrees and back

"check" and "where" (without --set) send nothing that changes anything. "where --set" only
writes the target coordinates to the target server. "probe --go" moves the robot a little:
solve, turn the goniometer, solve again -> does a rising goniometer step count raise or lower
the altitude? It then tells the robot controller (RC.set_el_dir), and checks the yaw direction
the same way (report only).

Addresses and ports come from gui/port_setup.toml. Solving happens on the robot
(servers/plate_solver/solve_now.py, called over ssh), so "where" and "probe" need ssh access
without a password prompt. Which key: --key, or the environment variable PYXIS_SSH_KEY, or the
path written in the file ssh_key.txt next to this script (not in git); otherwise ssh's own default.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import threading
import time

try:
    import tomllib
except ImportError:  # Python < 3.11
    import tomli as tomllib
import zmq

HERE = os.path.dirname(os.path.abspath(__file__))
PORT_SETUP = os.path.join(HERE, "..", "..", "gui", "port_setup.toml")

# What the plate solver on each robot is started with.
ROBOTS = {
    "Navis":    {"ps_config": "Navis_astrometry.toml",    "python": "~/miniconda3/bin/python3.9"},
    "Sinistra": {"ps_config": "Sinistra_astrometry.toml", "python": "/opt/miniconda3/bin/python3"},
    "Dextra":   {"ps_config": "Dextra_astrometry.toml",   "python": "~/miniconda3/bin/python3"},
}
SSH_USER = "pyxisuser"
ARCSEC_PER_EL_STEP = 0.090                                           # robotControllerServerFuncs.cpp
ARCSEC_PER_YAW_STEP = 295e-9 / 0.295 / (math.pi / 180 / 3600) / 3    # same file
BLIND_SLEW_DEG = 0.5                                                 # offsets above this start a blind slew

# Site, as in servers/plate_solver/conversion.py (Mt Stromlo)
LAT, LON = -35.321453, 149.006198

_ctx = zmq.Context()


# ------------------------------------------------------------------ plumbing
def load_setup():
    """{robot: {"ip":..., key: {"port":..., "prefix":..., ...}}} plus the FSM and target address.
    PYXIS_NIGHT_OVERRIDE (JSON, same shape, partial) replaces entries - used by the tests."""
    with open(PORT_SETUP, "rb") as f:
        cfg = tomllib.load(f)
    ips = cfg["Pyxis"]["IP"]
    setup = {"FSM": {"ip": ips["FSM"], "port": int(ips["FSM_port"])}}
    for robot in ("Navis", "Dextra", "Sinistra"):
        entry = {"ip": ips[robot]}
        for key, sub in cfg.get(robot, {}).items():
            if isinstance(sub, dict) and "port" in sub:
                entry[key] = {"port": int(sub["port"]), "prefix": sub.get("prefix", ""), "settings": sub}
        setup[robot] = entry
    override = os.environ.get("PYXIS_NIGHT_OVERRIDE")
    if override:
        for name, value in json.loads(override).items():
            if isinstance(value, dict) and isinstance(setup.get(name), dict):
                for k, v in value.items():
                    if isinstance(v, dict) and isinstance(setup[name].get(k), dict):
                        setup[name][k].update(v)
                    else:
                        setup[name][k] = v
            else:
                setup[name] = value
    return setup


_sockets = threading.local()


def ask(ip, port, command, timeout_ms=3000):
    """
    One request, one reply (text). None if nobody answers.

    One socket per server, kept (2026-12-17): with a new one for every request this program once hung for good inside
    libzmq on Windows, where making a socket sends a megabyte through a local connection and waits for it.
    """
    kept = _sockets.__dict__
    key = "%s:%s" % (ip, port)
    s = kept.get(key)
    if s is None:
        s = kept[key] = _ctx.socket(zmq.REQ)
        s.setsockopt(zmq.LINGER, 0)
        s.connect("tcp://" + key)
    s.RCVTIMEO = s.SNDTIMEO = timeout_ms
    try:
        s.send_string(command)
        return s.recv_string()
    except zmq.ZMQError:
        del kept[key]       # a late answer must not be taken for the next one
        s.close()
        return None


def ask_json(ip, port, command, timeout_ms=3000):
    reply = ask(ip, port, command, timeout_ms)
    if reply is None:
        return None
    try:
        return json.loads(reply)
    except ValueError:
        return {"_text": reply}


class Robot:
    """Addresses of one robot's servers and the few requests this tool makes."""

    def __init__(self, name, setup):
        self.name = name
        self.setup = setup
        self.ip = setup[name]["ip"]
        self.e = setup[name]
        self.cam_prefix = self.e["StarTracker"]["prefix"]  # FST on Navis, CST on the deputies

    def port(self, key):
        return self.e[key]["port"]

    def rc(self, command, timeout_ms=3000):
        return ask(self.ip, self.port("RobotControl"), command, timeout_ms)

    def rc_status(self):
        return ask_json(self.ip, self.port("RobotControl"), "RC.status")

    def cam(self, command, timeout_ms=3000):
        return ask(self.ip, self.port("StarTracker"), "%s.%s" % (self.cam_prefix, command), timeout_ms)

    def cam_json(self, command):
        return ask_json(self.ip, self.port("StarTracker"), "%s.%s" % (self.cam_prefix, command))

    def ps_status(self):
        return ask_json(self.ip, self.port("PlateSolver"), "PS.status")

    def aux_key(self):
        return "ChiefAux" if "ChiefAux" in self.e else "DeputyAux"

    def motor_current(self):
        """Motor-rail current in mA straight from the aux server, or None."""
        key = self.aux_key()
        command = "CA.status" if key == "ChiefAux" else "DA.reqpower"
        reply = ask_json(self.ip, self.port(key), command, 1500)
        try:
            return float(reply["Motor_current"])
        except (TypeError, KeyError, ValueError):
            return None


def fsm(setup, command, timeout_ms=4000):
    return ask(setup["FSM"]["ip"], setup["FSM"]["port"], command, timeout_ms)


def target_address(setup):
    return setup["Navis"]["ip"], setup["Navis"]["TargetControl"]["port"]


def ssh_command(robot, remote, key, timeout=60):
    """Run a command on the robot over ssh. Returns (exit code, output)."""
    cmd = ["ssh"] + (["-i", key] if key else []) + ["-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
                                                    "%s@%s" % (SSH_USER, robot.ip), remote]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "ssh timed out after %d s" % timeout
    except OSError as error:
        return 127, "could not run ssh: %s" % error


def solve_on_robot(robot, key, newer_than=0.0, wait=12.0, stars=8):
    """Solve the camera's latest image on the robot. Returns the dict from solve_now.py."""
    info = ROBOTS[robot.name]
    remote = ("cd ~/pyxis/servers/plate_solver && %s solve_now.py %s --stars %d --newer-than %.3f --wait %.1f"
              % (info["python"], info["ps_config"], stars, newer_than, wait))
    code, out = ssh_command(robot, remote, key, timeout=int(wait) + 60)
    for line in out.splitlines():
        if line.startswith("SOLVE_NOW_JSON "):
            return json.loads(line[len("SOLVE_NOW_JSON "):])
    return {"solved": False, "reason": "solve_now.py gave no result (ssh exit %d): %s" % (code, out.strip()[-300:])}


def altaz_now(ra, dec, t_unix=None):
    """Altitude, azimuth (degrees) of RA/Dec (degrees) at the site, by this PC's clock."""
    t = time.time() if t_unix is None else t_unix
    D = (t - 946728000.0) / 86400.0
    H = (t % 86400.0) / 3600.0
    gmst = (100.46061836999999 + 0.9856473662862001 * D + 15 * H) % 360
    ha = math.radians((gmst + LON - ra) % 360)
    d, lat = math.radians(dec), math.radians(LAT)
    sin_alt = math.sin(d) * math.sin(lat) + math.cos(d) * math.cos(lat) * math.cos(ha)
    alt = math.asin(max(-1.0, min(1.0, sin_alt)))
    cos_a = (math.sin(d) - sin_alt * math.sin(lat)) / (math.cos(alt) * math.cos(lat))
    cos_a = max(-1.0, min(1.0, cos_a))
    az = math.acos(cos_a) if math.sin(ha) < 0 else 2 * math.pi - math.acos(cos_a)
    return math.degrees(alt), math.degrees(az)


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


# ------------------------------------------------------------------ check
OK, WARN, BAD = "  好  ", " 注意 ", " 不行 "


class Report:
    def __init__(self):
        self.rows = []
        self.problems = 0

    def add(self, level, what, detail, todo=""):
        self.rows.append((level, what, detail, todo))
        if level == BAD:
            self.problems += 1

    def show(self, title):
        print("\n== %s ==" % title)
        for level, what, detail, todo in self.rows:
            print("[%s] %-10s %s" % (level, what, detail))
            if todo:
                print("          -> %s" % todo)


def check_robot(robot, setup, key, use_ssh=True):
    r = Report()
    # robot controller
    s1 = robot.rc_status()
    if s1 is None:
        r.add(BAD, "机器人控制", "不回话", "看这台电脑上 robot_driver 在不在跑")
    else:
        time.sleep(0.3)
        s2 = robot.rc_status() or s1
        running = s2.get("loop_counter", 0) != s1.get("loop_counter", 0)
        state = "%s / %s" % (s2.get("gss_state"), s2.get("st_state"))
        if not running:
            r.add(BAD, "控制循环", "没在转（%s）" % state, "Robot Control 页点 START")
        else:
            r.add(OK, "控制循环", "在转（%s），倾角 roll %.0f\" pitch %.0f\"" % (state, s2.get("roll", 0), s2.get("pitch", 0)))
        if "el_dir" not in s2:
            r.add(WARN, "俯仰方向", "这版 robot_driver 没有方向开关", "换上新程序后才有 RC.set_el_dir")
        elif not s2.get("el_dir_set"):
            r.add(WARN, "俯仰方向", "还没测（现在按默认 +1）；状态机会把俯仰增益发成 0",
                  "相机出图后运行: pyxis_night.py probe %s --go" % robot.name)
        elif s2.get("el_dir_from") == "config":
            r.add(OK, "俯仰方向", "%+d，来自配置文件（按 12 月 9 日晚镜头倒的那一侧；倒向另一侧时要反过来）" % s2["el_dir"])
        else:
            r.add(OK, "俯仰方向", "已设为 %+d" % s2["el_dir"])
        if "gains" in s2:
            g = s2["gains"]
            r.add(OK, "增益", "转向 %g  俯仰 %g  积分 %g / %g（进入闭环时状态机会自动设）" % tuple(g))
        if s2.get("gonio_limits", 3) not in (3, -1, -2):
            r.add(WARN, "俯仰限位", "限位开关读数 %s（3 = 都没碰到）" % s2.get("gonio_limits"))

    # motor power and battery, from the state machine
    motors = fsm(setup, "motor_status")
    try:
        m = json.loads(motors)[robot.name]
        text = "%s，中位数 %.0f mA（偏高门槛 %.0f，超限 %.0f）" % (m["level"], m["median_mA"], m["high_mA"], m["over_mA"])
        if m["level"] == "OK":
            r.add(OK, "电机电源", text)
        elif m["level"] == "OFF":
            r.add(BAD, "电机电源", text, "电机那一路没电：接上电机电源")
        else:
            r.add(BAD, "电机电源", text, "电流偏高时状态机拒绝启动流程；先查原因")
    except (TypeError, ValueError, KeyError):
        r.add(WARN, "电机电源", "状态机没给出读数（%r）" % (motors if motors is None else motors[:60]))
    if robot.name != "Navis":
        power = fsm(setup, "power_status")
        try:
            p = json.loads(power)[robot.name]
            text = "%s，读数 %.2f V（估计电池 %.2f V；低于 %.1f V 报警，低于 %.1f V 停流程）" % (
                p["level"], p["reading_V"], p["battery_estimate_V"], p["voltage_warn"], p["voltage_critical"])
            r.add(OK if p["level"] == "OK" else (BAD if p["level"] == "CRITICAL" else WARN), "电池", text,
                  "" if p["level"] == "OK" else "换一块满电的电池")
        except (TypeError, ValueError, KeyError):
            r.add(WARN, "电池", "状态机没给出读数")

    # star tracker camera
    cam = robot.cam_json("status")
    saving = False
    if cam is None:
        r.add(BAD, "星敏感器", "相机服务器不回话")
    else:
        camstate = cam.get("camstate", str(cam))
        params = robot.cam_json("getparams") or {}
        ptxt = "曝光 %.0f ms，增益 %g" % (params.get("exptime", 0) / 1000.0, params.get("gain", 0))
        if "Not Connected" in camstate:
            r.add(BAD, "星敏感器", "相机没连接", "Star Tracker Camera 页点 Connect")
        elif "Running" in camstate:
            saving = "Saving 1 frames" in camstate
            if saving:
                r.add(OK, "星敏感器", "在拍，每帧存盘（%s）" % ptxt)
            else:
                r.add(BAD, "星敏感器", "在拍，但不是每帧存盘（%s）" % camstate,
                      "Stop Camera，帧数框填 1，再 Start Camera" if robot.name != "Navis"
                      else "启动找星流程后状态机会自己切换；想先解图就运行 where 时加 --start-camera")
            if params.get("exptime", 250000) < 100000:
                r.add(WARN, "曝光", "%s：解星图一般用 250 ms" % ptxt)
        else:
            if robot.name == "Navis":
                r.add(WARN, "星敏感器", "已连接，没在拍（%s）" % ptxt, "启动找星流程后状态机会自己切到解星图模式")
            else:
                r.add(BAD, "星敏感器", "已连接，没在拍（%s）" % ptxt, "帧数框填 1，点 Start Camera（状态机不管副星的相机）")
        latest = (robot.cam("getlatestfilename") or "").strip('"')
        if saving:
            r.add(OK if latest.endswith(".fits") else WARN, "最新图像", latest or "?")

    # plate solver
    ps = robot.ps_status()
    if ps is None:
        r.add(BAD, "plate solver", "不回话")
    else:
        names = {0: "IDLE", 1: "RUNNING", 2: "DISCONNECTED", 3: "ERROR"}
        text = "%s：%s" % (names.get(ps.get("state"), ps.get("state")), ps.get("description", ""))
        if ps.get("state") == 1:
            text += "（已解出 %s 张，连续失败 %s 张）" % (ps.get("solved"), ps.get("failed_in_a_row"))
        r.add(OK if ps.get("state") in (0, 1) else BAD, "plate solver", text)

    # clock
    if use_ssh:
        code, out = ssh_command(robot, "date +%s.%N", key, timeout=10)
        try:
            diff = float(out.strip().splitlines()[0]) - time.time()
            r.add(OK if abs(diff) < 5 else BAD, "时钟", "和这台电脑差 %.1f 秒" % diff,
                  "" if abs(diff) < 5 else "高度、方位是按电脑时间算的，差得多会算错")
        except (ValueError, IndexError):
            r.add(WARN, "时钟", "ssh 查不到（%s）" % out.strip()[:80])
    return r


def cmd_check(args, setup):
    robots = args.robots or ["Navis", "Sinistra"]
    for name in robots:
        if name not in ROBOTS:
            print("不认识的机器人：%s（可用 %s）" % (name, " ".join(ROBOTS)))
            return 2
    general = Report()
    states = fsm(setup, "fsm_status ST")
    if states is None:
        general.add(BAD, "状态机", "不回话", "看 Navis 上 fsm.py 在不在跑")
    else:
        general.add(OK, "状态机", "找星流程状态：%s" % states.replace("<StarTrackerState.", "").replace(">", ""))
    ip, port = target_address(setup)
    coords = ask_json(ip, port, "TS.getCoordinates")
    if coords is None:
        general.add(BAD, "目标", "Target 服务器不回话")
    else:
        try:
            ra, dec = float(coords["RA"]), float(coords["DEC"])
            if ra == 0 and dec == 0:
                general.add(BAD, "目标", "还没设（0, 0）：plate solver 不会给机器人发偏差",
                            "Target 页查星名后点 Set Target，或运行: pyxis_night.py where Navis --set N")
            else:
                alt, az = altaz_now(ra, dec)
                general.add(OK if alt > 0 else BAD, "目标", "RA %.4f  Dec %.4f，现在高度 %.1f° 方位 %.1f°" % (ra, dec, alt, az),
                            "" if alt > 0 else "目标在地平线以下，plate solver 不会发偏差")
        except (KeyError, TypeError, ValueError):
            general.add(WARN, "目标", "看不懂 Target 服务器的回话：%r" % coords)
    general.show("公共部分")
    problems = general.problems
    for name in robots:
        rep = check_robot(Robot(name, setup), setup, args.key, use_ssh=not args.no_ssh)
        rep.show(name)
        problems += rep.problems
    print("\n%s" % ("都准备好了。" if problems == 0 else "有 %d 项“不行”，先处理它们。" % problems))
    return 0 if problems == 0 else 1


# ------------------------------------------------------------------ where
def star_names(stars, radius_arcmin):
    """Look the stars up in SIMBAD by position (needs internet). Returns a list of names ('' if none)."""
    names = [""] * len(stars)
    try:
        # 2026-12-17: falls back to the mirrors, as the GUI does (the main server was down on 9 December)
        sys.path.insert(0, os.path.join(HERE, "..", "..", "gui", "classes"))
        import simbad_mirror
        from astropy.coordinates import SkyCoord
        import astropy.units as u
        for i, star in enumerate(stars):
            try:
                table, _ = simbad_mirror.run(lambda simbad: simbad.query_region(SkyCoord(star["ra"], star["dec"], unit="deg"), radius=radius_arcmin * u.arcmin),
                                             configure=lambda simbad: simbad.add_votable_fields("V"))
            except Exception:
                break  # no network: do not wait for every star
            if table is None or len(table) == 0:
                continue
            best = 0
            vcol = next((c for c in table.colnames if c.lower() in ("v", "flux_v")), None)
            if vcol is not None:
                mags = [float(v) if str(v) not in ("--", "", "nan") else 99.0 for v in table[vcol]]
                best = min(range(len(mags)), key=lambda k: mags[k])
                mag = mags[best]
            else:
                mag = 99.0
            idcol = next((c for c in table.colnames if c.lower() == "main_id"), table.colnames[0])
            names[i] = str(table[idcol][best]) + ("  V=%.1f" % mag if mag < 90 else "")
    except Exception:
        pass
    return names


def start_camera_saving(robot):
    """Put the star tracker camera in 'save every frame' mode (asked for with --start-camera)."""
    if robot.name == "Navis":
        return robot.cam("switchPlateSolve", 10000)
    state = (robot.cam_json("status") or {}).get("camstate", "")
    if "Running" in state:
        robot.cam("stop", 15000)
        time.sleep(0.5)
    return robot.cam("start 1,0", 15000)


def print_solution(sol):
    print("当前指向（参考像素 %s）：RA %.4f°  Dec %.4f°   高度 %.2f°  方位 %.2f°" % (
        sol.get("ref_pix"), sol["ra"], sol["dec"], sol["alt_deg"], sol["az_deg"]))
    print("图像 %s，%.1f 秒前拍的；%d 个星点；%.2f\"/像素；解图用时 %.1f s" % (
        os.path.basename(sol["image"]), sol.get("image_age_s", 0), sol["n_sources"],
        sol["pixscale_arcsec"], sol.get("solve_s", 0)))


def cmd_where(args, setup):
    robot = Robot(args.robot, setup)
    if args.start_camera:
        print("让相机每帧存盘：%s" % start_camera_saving(robot))
        time.sleep(3)
    sol = solve_on_robot(robot, args.key, newer_than=time.time() - args.max_age, wait=args.wait, stars=args.stars)
    if not sol.get("solved"):
        print("没解出来：%s" % sol.get("reason", sol))
        print("先运行 check 看相机是不是在每帧存盘；镜头盖摘了吗？有云吗？")
        return 2
    print_solution(sol)
    stars = sol.get("stars", [])
    names = star_names(stars, 2.0 if sol["pixscale_arcsec"] > 5 else 0.5) if not args.no_names else [""] * len(stars)
    print("\n视场里最亮的 %d 颗（按亮度排）。“差”= 把它设成目标时机器人要转的角度：" % len(stars))
    print("  0   当前指向本身（差 0，直接进闭环）")
    for i, (star, name) in enumerate(zip(stars, names), start=1):
        blind = abs(star["d_az_deg"]) > BLIND_SLEW_DEG or abs(star["d_alt_deg"]) > BLIND_SLEW_DEG
        print("  %-3d RA %9.4f  Dec %9.4f   方位差 %+6.2f°  高度差 %+6.2f°  %s  %s" % (
            i, star["ra"], star["dec"], star["d_az_deg"], star["d_alt_deg"],
            "要盲转" if blind else "直接闭环", name))
    choice = args.set
    if choice is None and sys.stdin.isatty() and not args.no_prompt:
        text = input("\n把哪一个设成目标？输入编号，直接回车不设：").strip()
        choice = int(text) if text.isdigit() else None
    if choice is None:
        return 0
    if choice == 0:
        ra, dec, label = sol["ra"], sol["dec"], "%s pointing" % robot.name
    elif 1 <= choice <= len(stars):
        ra, dec = stars[choice - 1]["ra"], stars[choice - 1]["dec"]
        label = (names[choice - 1].split("  V=")[0] or "star %d in %s field" % (choice, robot.name))
    else:
        print("没有编号 %d。" % choice)
        return 2
    alt, az = altaz_now(ra, dec)
    ip, port = target_address(setup)
    r1 = ask(ip, port, "TS.setCoordinates %.6f,%.6f" % (ra, dec))
    r2 = ask(ip, port, 'TS.setTargetName "%s"' % label.replace('"', ""))
    back = ask(ip, port, "TS.getCoordinates")
    print("\n已设目标：RA %.4f  Dec %.4f（%s），现在高度 %.1f°。Target 服务器回：%s / %s；读回：%s" % (
        ra, dec, label, alt, r1, r2, back))
    if alt < 45:
        print("注意：高度低于 45°（GUI 的 Set Target 按钮不让设这么低的目标）。")
    return 0


# ------------------------------------------------------------------ probe
class ProbeAbort(Exception):
    pass


def stop_robot(robot):
    robot.rc("RC.translate 1,0,0,0,0,0,0,0")
    robot.rc("RC.translate 0,0,0,0,0,0,0,0")


def jog(robot, yaw=0.0, el=0.0, seconds=2.0, rest_ma=None, log=print):
    """Run the yaw and/or goniometer axis at a fixed rate (arcsec/s) for a time, then stop.
    Watches the motor-rail current; stops and raises ProbeAbort if it climbs."""
    limit = None if rest_ma is None else min(max(rest_ma * 1.5, rest_ma + 600.0), rest_ma + 1000.0)
    t0 = time.time()
    reply = robot.rc("RC.translate 1,0,0,0,0,0,%g,%g" % (yaw, el))
    if reply is None:
        stop_robot(robot)
        raise ProbeAbort("the robot controller did not answer RC.translate")
    peak = 0.0
    try:
        while time.time() - t0 < seconds:
            ma = robot.motor_current()
            if ma is not None:
                peak = max(peak, ma)
                if ma >= 4090 or (limit is not None and ma > limit):
                    raise ProbeAbort("motor current %.0f mA above the limit %.0f mA" % (ma, limit or 4090))
            time.sleep(0.1)
    finally:
        stop_robot(robot)
    time.sleep(0.2)
    return peak


def steps(status):
    m = status["delta_motors"]
    return m[0] + m[1] + m[2], m[6]


def judge(d_angle_arcsec, d_steps, arcsec_per_step, min_arcsec=300.0):
    """Compare a measured angle change with the commanded step change.
    Returns (verdict, ratio): verdict +1 = same sense, -1 = opposite, 0 = cannot tell."""
    expected = d_steps * arcsec_per_step
    if abs(expected) < 1e-9:
        return 0, float("nan")
    ratio = d_angle_arcsec / expected
    if abs(d_angle_arcsec) < min_arcsec or not (0.4 <= abs(ratio) <= 2.6):
        return 0, ratio
    return (1 if ratio > 0 else -1), ratio


def cmd_probe(args, setup, solver=solve_on_robot):
    robot = Robot(args.robot, setup)
    amount = args.rate * args.seconds
    print("方向测试（%s）：俯仰台以 %g\"/s 转 %g 秒（约 %.2f°）再转回来；然后转向同样来回一次。" % (
        robot.name, args.rate, args.seconds, amount / 3600.0))
    print("每一步前后各解一张星图，比较高度角和方位角。")

    # preconditions (read-only)
    problems = []
    st = robot.rc_status()
    if st is None:
        problems.append("机器人控制不回话")
    else:
        time.sleep(0.3)
        st2 = robot.rc_status() or st
        if st2.get("loop_counter") == st.get("loop_counter"):
            problems.append("控制循环没在转：Robot Control 页点 START")
        if st2.get("gss_state") not in ("ROBOT_IDLE", "ROBOT_TRANSLATE"):
            problems.append("机器人在 %s 状态：先在主界面 Stop 找星流程" % st2.get("gss_state"))
        if "el_dir" not in st2:
            problems.append("这版 robot_driver 没有 RC.set_el_dir（能测，但设不了）")
    states = fsm(setup, "fsm_status ST") or ""
    if ("'%s': <StarTrackerState.STOP" % robot.name) not in states:
        problems.append("状态机里 %s 的找星流程不是 STOP（%s）" % (robot.name, states[:120]))
    rest = robot.motor_current()
    if rest is None:
        problems.append("读不到电机电流")
    elif rest < 100:
        problems.append("电机那一路没电（%.0f mA）" % rest)
    camstate = (robot.cam_json("status") or {}).get("camstate", "不回话")
    if "Saving 1 frames" not in camstate:
        problems.append("相机不是在每帧存盘（%s）：先让它存图（where --start-camera，或 GUI 里帧数 1 再 Start）" % camstate)
    for p in problems:
        print("  [不行] " + p)
    hard = [p for p in problems if "设不了" not in p]
    if not args.go:
        print("\n这是预览，什么都没动。确认后加 --go 才会转。")
        return 1 if hard else 0
    if hard:
        print("\n条件不满足，没有转。")
        return 1

    def solve_fresh(label):
        sol = solver(robot, args.key, newer_than=time.time() + args.settle, wait=args.wait, stars=0)
        if not sol.get("solved"):
            raise ProbeAbort("%s：没解出星图（%s）" % (label, sol.get("reason")))
        print("  %-10s 高度 %.4f°  方位 %.4f°" % (label, sol["alt_deg"], sol["az_deg"]))
        return sol

    result = {"el": 0, "yaw": 0}
    try:
        a = solve_fresh("起点")
        y0, e0 = steps(robot.rc_status())
        peak = jog(robot, el=+args.rate, seconds=args.seconds, rest_ma=rest)
        y1, e1 = steps(robot.rc_status())
        b = solve_fresh("俯仰 + 后")
        jog(robot, el=-args.rate, seconds=args.seconds, rest_ma=rest)
        y2, e2 = steps(robot.rc_status())
        c = solve_fresh("俯仰转回")
        d_alt = (b["alt_deg"] - a["alt_deg"]) * 3600.0
        verdict, ratio = judge(d_alt, e1 - e0, ARCSEC_PER_EL_STEP)
        result["el"] = verdict
        print("\n俯仰：步数 %+d（按 %.3f\"/步应是 %+.0f\"），高度实际变了 %+.0f\"，方位变了 %+.0f\"；比值 %.2f；电流峰值 %.0f mA" % (
            e1 - e0, ARCSEC_PER_EL_STEP, (e1 - e0) * ARCSEC_PER_EL_STEP, d_alt,
            wrap180(b["az_deg"] - a["az_deg"]) * 3600.0, ratio, peak))
        print("      转回后离起点：高度 %+.0f\"，步数 %+d" % ((c["alt_deg"] - a["alt_deg"]) * 3600.0, e2 - e0))
        if verdict == 0:
            print("  => 判断不了（变化太小，或和步数对不上）。俯仰方向没有改。")
        else:
            print("  => 步数增加时高度%s，俯仰方向 = %+d" % ("增加" if verdict > 0 else "减小", verdict))
            if args.no_set:
                print("     （--no-set：没有发给机器人）")
            else:
                reply = robot.rc("RC.set_el_dir %d" % verdict)
                back = (robot.rc_status() or {})
                print("     已发 RC.set_el_dir %d，回话 %s；现在 el_dir = %s" % (verdict, reply, back.get("el_dir")))

        if not args.no_yaw:
            peak = jog(robot, yaw=-args.rate, seconds=args.seconds, rest_ma=rest)  # yaw < 0: step sum rises
            y3, e3 = steps(robot.rc_status())
            d = solve_fresh("转向后")
            jog(robot, yaw=+args.rate, seconds=args.seconds, rest_ma=rest)
            y4, _ = steps(robot.rc_status())
            e = solve_fresh("转向转回")
            d_az = wrap180(d["az_deg"] - c["az_deg"]) * 3600.0
            verdict, ratio = judge(d_az, y3 - y2, ARCSEC_PER_YAW_STEP)
            result["yaw"] = verdict
            print("\n转向：步数和 %+d（应是方位 %+.0f\"），方位实际变了 %+.0f\"，高度变了 %+.0f\"；比值 %.2f；电流峰值 %.0f mA" % (
                y3 - y2, (y3 - y2) * ARCSEC_PER_YAW_STEP, d_az, (d["alt_deg"] - c["alt_deg"]) * 3600.0, ratio, peak))
            print("      转回后离起点：方位 %+.0f\"，步数和 %+d" % (wrap180(e["az_deg"] - c["az_deg"]) * 3600.0, y4 - y2))
            if verdict > 0:
                print("  => 方位方向和程序里的约定一致：转向增益用负的，盲转方向对。")
            elif verdict < 0:
                print("  => 方位方向和程序里的约定相反！先不要启动找星流程，把这个结果告诉 Claude。")
            else:
                print("  => 判断不了（变化太小，或和步数对不上；高度角很高时方位角变化会放大）。")
    except ProbeAbort as error:
        stop_robot(robot)
        robot.rc("RC.stop")
        print("\n中止：%s。已发零速度和 RC.stop。" % error)
        return 3
    except BaseException:
        stop_robot(robot)
        robot.rc("RC.stop")
        print("\n被打断，已发零速度和 RC.stop。")
        raise
    args.result = result
    return 0


# ------------------------------------------------------------------ main
def main(argv=None):
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    default_key = os.environ.get("PYXIS_SSH_KEY", "")
    key_file = os.path.join(HERE, "ssh_key.txt")
    if not default_key and os.path.isfile(key_file):
        with open(key_file, encoding="utf-8") as f:
            default_key = os.path.expanduser(f.read().strip())
    parser = argparse.ArgumentParser(description="Pyxis night helper: check, where, probe")
    parser.add_argument("--key", default=default_key, help="ssh private key for the robots")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check", help="read-only: is everything ready?")
    p.add_argument("robots", nargs="*", help="default: Navis Sinistra")
    p.add_argument("--no-ssh", action="store_true", help="skip the clock comparison")

    p = sub.add_parser("where", help="solve one image; list bright stars; optionally set the target")
    p.add_argument("robot", choices=list(ROBOTS))
    p.add_argument("--set", type=int, help="make this star the target (0 = current pointing)")
    p.add_argument("--stars", type=int, default=8)
    p.add_argument("--max-age", type=float, default=15.0, help="accept an image up to this many seconds old")
    p.add_argument("--wait", type=float, default=12.0)
    p.add_argument("--no-names", action="store_true", help="do not ask SIMBAD for star names")
    p.add_argument("--no-prompt", action="store_true")
    p.add_argument("--start-camera", action="store_true", help="first put the camera in save-every-frame mode")

    p = sub.add_parser("probe", help="measure the elevation (and yaw) direction on the sky")
    p.add_argument("robot", choices=list(ROBOTS))
    p.add_argument("--go", action="store_true", help="really move (without it: preview only)")
    p.add_argument("--rate", type=float, default=600.0, help="arcsec/s")
    p.add_argument("--seconds", type=float, default=2.0)
    p.add_argument("--settle", type=float, default=1.0, help="s to wait after a move before using an image")
    p.add_argument("--wait", type=float, default=20.0)
    p.add_argument("--no-yaw", action="store_true")
    p.add_argument("--no-set", action="store_true", help="measure only, do not send RC.set_el_dir")

    args = parser.parse_args(argv)
    setup = load_setup()
    if args.command == "check":
        return cmd_check(args, setup)
    if args.command == "where":
        return cmd_where(args, setup)
    return cmd_probe(args, setup)


if __name__ == "__main__":
    sys.exit(main())
