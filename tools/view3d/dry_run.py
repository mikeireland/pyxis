"""A dry run of the 3-D view on this PC, with no robot connected: a simulated Pyxis (the real state machine, plate
solvers and search server of the repository; simulated robots and cameras; everything on 127.0.0.1), a stand-in for
the panel's status file, and the view's three programs, in their own Chrome window.

    python dry_run.py          (the 'Robot View (dry run)' icon on the desktop)

In the window: type "Test" in the star name box, pick "Test star", press "Track this star". tools/night/autopilot.py
then goes the whole way by itself (aggressive-optimisation branch): the robots of the simulation turn and track it,
the pupil is aligned, the star is found on the FI camera, locked, and put into the fibre; the window shows each stage.

    python dry_run.py --far    Sinistra starts where Navis's camera cannot see its LEDs: the window asks for it to be
                               moved, and Enter in this console plays the person who drives it there.

Enter in this console plays "somebody moves Sinistra by hand": driven to where its LEDs are seen if they are not
seen, otherwise picked up, turned a little and put down. The autopilot lets go of it, and carries on by itself once
it is still. The environment for the tools in tools/night is also written to logs/dry_run_env.json.

Closing the window (or this console) ends everything. No real robot is asked anything: world.py refuses lab addresses, and the view's
programs run with --fake (127.0.0.1 only).
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tests"))
sys.path.insert(0, HERE)
import fakes    # noqa: E402
import links    # noqa: E402
import procs    # noqa: E402
from start_view import CHROME  # noqa: E402

JOB = procs.job(kill_on_close=True, breakaway_ok=True)
LOGS = os.path.join(HERE, "logs")


def say(en, zh):
    """Prints in the language chosen in the window (saved.json beside the config, like the baseline)."""
    try:
        cfg = os.environ.get("PYXIS_VIEW_CONFIG") or os.path.join(HERE, "view3d_config.toml")      # as links.load_config
        with open(os.path.join(os.path.dirname(cfg), "saved.json"), encoding="utf-8") as f:
            zh_on = json.load(f).get("lang") == "zh"
    except (OSError, ValueError):
        zh_on = False
    print(zh if zh_on else en, flush=True)
os.makedirs(LOGS, exist_ok=True)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def child(name, args, env):
    out = open(os.path.join(LOGS, "dry_run_%s.txt" % name), "w", encoding="utf-8")
    p = subprocess.Popen(args, cwd=HERE, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    procs.put_in(JOB, p)
    return p


def somebody_moves(W):
    """Enter in the console: a person moves Sinistra by hand, as the panel's joystick would (RC.translate, which ends
    its tracking), or picks it up. The autopilot must let go of it and carry on by itself once it is still."""
    rc = W.rc["Sinistra"]
    while True:
        try:
            input()
        except (EOFError, OSError):
            return
        W.ask(W.cm.port, "CM.getLEDs")          # where the LEDs are now (the simulation's own numbers)
        if not W.cm.leds_seen():
            say("Somebody drives Sinistra sideways, towards where Navis's camera sees its LEDs (about 25 s) ...",
                "有人把 Sinistra 往 Navis 相机能看到灯的方向开过去（大约 25 秒）……")
            end = time.time() + 60
            while not (W.cm.leds_seen() and abs(W.cm.out[2]) < 120) and time.time() < end:
                W.ask(rc.port, "RC.translate 1,0,%g,0,0,0,0,0" % (-15.0 if W.cm.out[2] < 0 else 15.0))
                time.sleep(0.5)
            W.ask(rc.port, "RC.translate 1,0,0,0,0,0,0,0")
            say("... and lets go. The window shows the autopilot waiting until it is still, then carrying on.",
                "……然后松手。窗口里能看到自动驾驶等它静止，然后自己接着做。")
        else:
            say("Somebody picks Sinistra up, turns it by 0.3 degrees and puts it down 40 mm further (4 s).",
                "有人把 Sinistra 搬起来，转了 0.3 度，往旁边挪 40 mm 放下（4 秒）。")
            rc.carry(yaw_arcsec=1100.0, el_arcsec=-300.0, y_mm=40.0, seconds=4.0)
        say("Press Enter again to move it once more.", "再按一次回车可以再挪一次。")


def main():
    no_window = "--no-window" in sys.argv
    say("starting the simulated Pyxis ...", "正在启动假的 Pyxis（模拟机器人）……")
    W = fakes.world()
    if "--far" in sys.argv:
        W.cm.offset[1] = -520.0         # Navis's coarse metrology camera does not see Sinistra's LEDs from here
    for p in W.proc.values():
        procs.put_in(JOB, p)
    P = fakes.FakePanel(W)
    token = secrets.token_hex(16)
    sport, cam_port, cmd_port = fakes.free_port(), fakes.free_port(), fakes.free_port()
    ra, dec = W.star
    base = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYXIS_VIEW_TOKEN=token,
                PYXIS_VIEW_PANEL_STATUS=P.path, PYXIS_VIEW_TEST_STAR="%.6f,%.6f,Test star" % (ra, dec))
    py = sys.executable
    kids = [child("state", [py, "-u", "view_state.py", "--fake", W.port_setup, "--no-record", "--port", str(sport),
                            "--cams-port", str(cam_port), "--cmd-port", str(cmd_port)], base),
            child("cams", [py, "-u", "view_cams.py", "--fake", W.port_setup, "--port", str(cam_port), "--state-port", str(sport)], base),
            child("command", [py, "-u", "view_command.py", "--fake", W.port_setup, "--port", str(cmd_port), "--state-port", str(sport)],
                  dict(W.env(), PYXIS_VIEW_TOKEN=token, PYXIS_VIEW_PANEL_STATUS=P.path))]
    env_file = os.path.join(LOGS, "dry_run_env.json")
    with open(env_file, "w", encoding="utf-8") as h:
        json.dump({"PYXIS_NIGHT_OVERRIDE": W.env()["PYXIS_NIGHT_OVERRIDE"], "star": [ra, dec], "state_port": sport,
                   "world_dir": W.dir, "panel_status": P.path, "pid": os.getpid(),
                   "cmd_port": cmd_port, "token": token}, h, indent=1)
    end = time.time() + 30
    while time.time() < end:
        try:
            fakes.frame(sport)
            break
        except Exception:
            time.sleep(0.3)
    url = "http://127.0.0.1:%d/" % sport
    print("dry run ready: %s  (star %.5f, %.5f; simulation in %s)" % (url, ra, dec, W.dir), flush=True)
    if not no_window and sys.stdin is not None and sys.stdin.isatty():
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Pyxis dry run (simulated robots)")
        except Exception:
            pass
        say("\nDRY RUN: simulated robots only. No real robot is asked anything.\n"
            "1. In the window: type Test in the Star name box, pick 'Test star', press 'Track this star'.\n"
            "2. The autopilot goes the whole way by itself: tracking, pupil, search, fine lock, fibre (a few minutes);\n"
            "   the card and the bar at the bottom show each stage, and in yellow what a person has to do.\n"
            "3. Press Enter HERE to play somebody moving Sinistra by hand (with --far: driving it to where its LEDs are seen).\n"
            "Close the window to end everything. The button at the top right of the window switches English / 中文.\n",
            "\nDRY RUN：全是模拟的机器人，不会问任何真机器人。\n"
            "1. 在三维窗口左上角的星名框里打 Test，选 'Test star'，点“跟踪这颗星”。\n"
            "2. 自动驾驶一路自己做完：跟踪、光瞳对准、搜索、细锁、进光纤（几分钟）；\n"
            "   星卡和下方的条会显示每一步，要人做的事用黄字显示。\n"
            "3. 在这个黑色窗口里按回车，可以模拟“有人用手挪 Sinistra”（加 --far 时：把它开到能看到灯的地方）。\n"
            "关掉三维窗口就全部结束。窗口右上角的按钮可以切换 English / 中文。\n")
        threading.Thread(target=somebody_moves, args=(W,), daemon=True).start()
    try:
        if no_window:
            while True:
                time.sleep(1)
        exe = next((c for c in CHROME if os.path.exists(c)), None)
        if exe is None:
            print("no Chrome or Edge found: open %s yourself" % url, flush=True)
            while True:
                time.sleep(1)
        profile = os.path.join(tempfile.gettempdir(), "pyxis_view3d_dryrun_window")
        t0 = time.time()
        win = subprocess.Popen([exe, "--app=" + url, "--user-data-dir=" + profile, "--no-first-run",
                                "--no-default-browser-check", "--window-size=1366,768"])
        win.wait()
        if time.time() - t0 < 5:    # handed to a Chrome already running with this profile: it no longer tells us when it closes
            say("The window went to a Chrome that was already open. Close THIS console to end the dry run.",
                "窗口开在了一个已经打开的 Chrome 里。要结束 dry run，请关掉这个黑色窗口。")
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for k in kids:
            k.kill()
        W.stop()
        for f in (env_file, os.path.join(LOGS, links.run_file(W.port_setup))):     # the run file of this simulated world
            try:
                os.remove(f)
            except OSError:
                pass
        say("dry run ended", "dry run 结束了")


if __name__ == "__main__":
    main()
