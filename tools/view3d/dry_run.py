"""A dry run of the 3-D view on this PC, with no robot connected: a simulated Pyxis (the real state machine, plate
solvers and search server of the repository; simulated robots and cameras; everything on 127.0.0.1), a stand-in for
the panel's status file, and the view's three programs, in their own Chrome window.

    python dry_run.py          (the 'Robot View (dry run)' icon on the desktop)

In the window: type "Test" in the star name box, pick "Test star", press "Track this star". The robots of the
simulation turn and track it. Then press Enter in this console: the rest of the chain (alignment, spiral search, fine
lock, fibre) runs with star_to_fibre.py against the same simulation, and the window shows it. The environment for
star_to_fibre.py is also written to logs/dry_run_env.json.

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


STAR_TO_FIBRE = os.path.join(fakes.CFG["pyxis_repo"], "tools", "night", "star_to_fibre.py")


def window_busy(cmd_port, sport, token):
    """True if the window's own tracking run (view_command.py) is still going; None if it cannot be asked."""
    req = urllib.request.Request("http://127.0.0.1:%d/status" % cmd_port, data=json.dumps({"token": token}).encode(),
                                 headers={"Content-Type": "text/plain", "Origin": "http://127.0.0.1:%d" % sport}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            d = json.loads(r.read())
        return bool(d.get("running") or d.get("preparing"))
    except Exception:
        return None


def rest_of_chain(env, ra, dec, cmd_port, sport, token):
    """Waits for Enter in the console, then runs the rest of the chain against the simulation."""
    while True:
        try:
            input()
        except (EOFError, OSError):
            return
        busy = window_busy(cmd_port, sport, token)
        if busy:
            say("The window's tracking run is still going. Wait until it says Tracking, then press Enter again.",
                "窗口里的跟踪还没做完。等左上角变成“跟踪中”，再按一次回车。")
            continue
        say("\nRunning the rest of the chain (alignment, spiral search, fine lock, fibre); about 4 minutes ...\n",
            "\n开始跑后半段：光瞳对准、螺旋搜索、细锁、找光纤，大约 4 分钟……\n")
        r = subprocess.run([sys.executable, "-u", STAR_TO_FIBRE, "run", "--target", "%.6f,%.6f" % (ra, dec),
                            "--name", "Test star", "--go"], env=env)
        say("\nstar_to_fibre.py ended (%s). Press Enter to run it again, or close the window to end the dry run.\n" % r.returncode,
            "\nstar_to_fibre.py 结束了（%s）。按回车可以再跑一遍；关掉三维窗口就结束 dry run。\n" % r.returncode)


def main():
    no_window = "--no-window" in sys.argv
    say("starting the simulated Pyxis ...", "正在启动假的 Pyxis（模拟机器人）……")
    W = fakes.world()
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
            "2. Wait until the window says Tracking (about 30 s).\n"
            "3. Then press Enter HERE to run the rest: alignment, spiral search, fine lock, fibre (about 4 minutes).\n"
            "Close the window to end everything. The button at the top right of the window switches English / 中文.\n",
            "\nDRY RUN：全是模拟的机器人，不会问任何真机器人。\n"
            "1. 在三维窗口左上角的星名框里打 Test，选 'Test star'，点“跟踪这颗星”。\n"
            "2. 等左上角变成“跟踪中”（大约 30 秒）。\n"
            "3. 然后在这个黑色窗口里按回车，跑后半段：光瞳对准、螺旋搜索、细锁、找光纤（大约 4 分钟）。\n"
            "关掉三维窗口就全部结束。窗口右上角的按钮可以切换 English / 中文。\n")
        threading.Thread(target=rest_of_chain, args=(W.env(), ra, dec, cmd_port, sport, token), daemon=True).start()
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
