"""A dry run of the 3-D view on this PC, with no robot connected: a simulated Pyxis (the real state machine, plate
solvers and search server of the repository; simulated robots and cameras; everything on 127.0.0.1), a stand-in for
the panel's status file, and the view's three programs, in their own Chrome window.

    python dry_run.py          (the 'Robot View (dry run)' icon on the desktop)

In the window: type "Test" in the star name box, pick "Test star", press "Track this star into the fibre". The whole
chain runs (2026-12-18): the robots of the simulation turn and track it; then the run waits, as on the night, until
Sinistra has been put where Navis's camera sees its LEDs (it starts out of view). Press Enter in this console for
that: it stands for people lifting Sinistra, carrying it into its box and setting it down a little turned; it stops
tracking when it is lifted and tracks again by itself. Then alignment, spiral search, fine lock and fibre follow, and
the window shows them. With --placed, Sinistra starts in view and nothing waits. With --near (2026-12-20), Sinistra
starts only 60 mm beyond the edge of the camera's view: hold Y - in the window's Robots panel (about 12 s at 5 mm/s)
until the LEDs are seen, and the run goes on by itself, as on the night with the jog; Enter still carries it in. The
environment for star_to_fibre.py is also written to logs/dry_run_env.json.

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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tests"))
sys.path.insert(0, HERE)
import fakes    # noqa: E402
import links    # noqa: E402
import procs    # noqa: E402
from start_view import CHROME, let_go_jog  # noqa: E402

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
    p = subprocess.Popen(args, cwd=HERE, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=NO_WINDOW)     # not this console's input (2026-12-21: it waits for Enter on it)
    procs.put_in(JOB, p)
    return p


def carry_in(W):
    """Enter in the console: people lift Sinistra, carry it into its box (40 mm beside the line the camera on Navis
    looks along) and set it down 4 degrees turned, 5 s later. It stops tracking by itself while it is in the air; the
    run tracks it again once its LEDs have stood still for 10 s."""
    while True:
        try:
            input()
        except (EOFError, OSError):
            return
        W.rc["Sinistra"].lift(5.0, turn_deg=4.0)
        W.cm.offset[1] += -40.0 - W.cm.sideways()[1]
        say("Sinistra lifted, carried into its box, set down in 5 s. Press Enter again to carry it out of view.",
            "Sinistra 被抬起、搬进框里，5 秒后放下。再按一次回车，把它搬出相机的视野。")
        try:
            input()
        except (EOFError, OSError):
            return
        W.cm.offset[1] = -900.0
        say("Sinistra carried out of the camera's view (without lifting it). Press Enter to carry it into its box again.",
            "Sinistra 被挪出了相机的视野（没有抬起）。再按回车，把它搬回框里。")


def main():
    no_window = "--no-window" in sys.argv
    say("starting the simulated Pyxis ...", "正在启动假的 Pyxis（模拟机器人）……")
    W = fakes.world()
    near = "--near" in sys.argv
    if "--placed" not in sys.argv:
        # Sinistra out of the view of the camera on Navis, as before it is put in place; --near: 60 mm beyond the edge
        # of its view (400 mm sideways), to be jogged in from the window
        W.cm.offset[1] = -460.0 if near else -900.0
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
            "1. In the window: type Test in the Star name box, pick 'Test star', press 'Track this star into the fibre'.\n"
            "2. The robots turn and track (about 30 s). Then the bar at the bottom asks you to move Sinistra into its box.\n"
            "3. Press Enter HERE: that stands for lifting Sinistra, carrying it into its box and setting it down. It tracks\n"
            "   again by itself, then alignment, spiral search, fine lock and fibre follow (about 5 minutes).\n"
            "Close the window to end everything. The button at the top right of the window switches English / 中文.\n"
            + ("--near: Sinistra starts only 60 mm out of the camera's view. Instead of Enter, you can move it in from the\n"
               "window: in the Robots panel on the left, choose 5 and hold Y - (about 12 s) until the bar at the bottom\n"
               "no longer asks for it; the run goes on by itself.\n" if near else ""),
            "\nDRY RUN：全是模拟的机器人，不会问任何真机器人。\n"
            "1. 在三维窗口左上角的星名框里打 Test，选 'Test star'，点“跟踪这颗星，导入光纤”。\n"
            "2. 两台转向、跟踪（大约 30 秒）。然后窗口下面的提示条会请你把 Sinistra 挪到虚线框里。\n"
            "3. 在这个黑色窗口里按回车：代表把 Sinistra 抬起来、搬进框里、放下。它会自己重新跟踪，\n"
            "   然后光瞳对准、螺旋搜索、细锁、找光纤依次自动完成（大约 5 分钟）。\n"
            "关掉三维窗口就全部结束。窗口右上角的按钮可以切换 English / 中文。\n"
            + ("--near：Sinistra 开始时只在相机视野外 60 mm。除了按回车，也可以在窗口里把它挪进去：左边“机器人”\n"
               "面板里选 5，按住 Y −（大约 12 秒），直到下面的提示条不再叫你摆放；程序会自己接着做。\n" if near else ""))
    if sys.stdin is not None:
        # Enter carries Sinistra in: typed in this console, or written by a test (tests/test_lang.py)
        threading.Thread(target=carry_in, args=(W,), daemon=True).start()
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
        let_go_jog(cmd_port, sport, token)      # a jog going on: zero velocity before the programs are ended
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
