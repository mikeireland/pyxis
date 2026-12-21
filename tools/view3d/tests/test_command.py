"""Step 9 (plan 11.3): pointing at a star and tracking it, on the simulated robots only (world.py, all on 127.0.0.1).

    python tests/test_command.py        (about 10 minutes)

  - from the card in the page to the light in the fibre (2026-12-18: the whole chain) with no other help than putting
    the deputy in place: the card's button starts view_command.py's star_to_fibre.py, the progress line goes Ready ...
    Tracking from the robots' own states; then the run waits, both robots tracking, while the run bar and the card ask
    to move Sinistra into its box (it starts out of the camera's view); once it is there, alignment, search, fine
    lock and fibre follow by themselves, and star_to_fibre.py ends with 0
  - the command program refuses: a wrong token, a wrong origin, a second command while one runs, the panel not
    running, an emergency stop, an old reading, a star out of reach; and in live mode with the tracking switch off
  - the Stop button (a normal stop) runs star_to_fibre.py stop, and the robots stop tracking
  - an emergency stop pressed on the panel ends the program the command program started within 1 s
"""
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
from page import Page  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def wait_or_none(p, expr, timeout, every=0.5):
    try:
        return p.wait_for(expr, timeout=timeout, every=every)
    except TimeoutError:
        return None


def start_cmd(W, port, state_port, token, panel, fake=True):
    env = dict(W.env() if fake else os.environ, PYXIS_VIEW_TOKEN=token, PYXIS_VIEW_PANEL_STATUS=panel, PYTHONIOENCODING="utf-8")
    args = [sys.executable, "-u", os.path.join(fakes.VIEW, "view_command.py"), "--port", str(port), "--state-port", str(state_port)]
    if fake:
        args += ["--fake", W.port_setup]
    out = open(os.path.join(OUT, "view_command_%d.txt" % port), "w", encoding="utf-8")
    p = subprocess.Popen(args, cwd=fakes.VIEW, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(2.5)
    return p


def post(port, what, body, origin, token):
    req = urllib.request.Request("http://127.0.0.1:%d/%s" % (port, what), data=json.dumps(dict(body, token=token)).encode(),
                                 headers={"Content-Type": "text/plain", "Origin": origin}, method="POST")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=150).read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    token = secrets.token_hex(16)
    sport, cport, lport = fakes.free_port(), fakes.free_port(), fakes.free_port()
    origin = "http://127.0.0.1:%d" % sport
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport)], sport,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    cmd = start_cmd(W, cport, sport, token, P.path)
    live = start_cmd(W, lport, sport, token, P.path, fake=False)
    ra, dec = W.star
    star = {"ra": ra, "dec": dec, "name": "Test star"}
    try:
        t0 = time.time()
        while time.time() - t0 < 40:
            f = fakes.frame(sport)
            if f["robots"]["Navis"].get("pointing") and f["robots"]["Sinistra"].get("pointing"):
                break
            time.sleep(0.5)
        # refusals before anything runs
        r = post(cport, "track", star, origin, "x" * 32)
        ok(not r["ok"] and "token" in r["message"], "a wrong token: %s" % r["message"])
        r = post(cport, "track", star, "http://evil.example", token)
        ok(not r["ok"] and "origin" in r["message"], "a wrong origin: %s" % r["message"])
        r = post(lport, "track", star, origin, token)
        ok(not r["ok"] and r["message"] == "Tracking from this window is off: switch it on in the Robots panel", "live mode, tracking switch off (as it starts): %s" % r["message"])
        from sky import Site
        site = Site.from_config(fakes.CFG)
        a_ra, a_dec = site.radec(40.0, 180.0, time.time())
        r = post(cport, "track", {"ra": a_ra, "dec": a_dec, "name": "low"}, origin, token)
        ok(not r["ok"] and "Out of reach" in r["message"], "a star at 40 deg: %s" % r["message"][:80])
        P.running = False
        time.sleep(4)
        r = post(cport, "track", star, origin, token)
        ok(not r["ok"] and "panel" in r["message"].lower(), "panel not running: %s" % r["message"][:80])
        P.running = True
        P.press("stopping")
        time.sleep(1.5)
        r = post(cport, "track", star, origin, token)
        ok(not r["ok"] and "Emergency stop" in r["message"], "emergency stop pressed: %s" % r["message"][:80])
        P.estop = None
        time.sleep(1.5)
        W.rc["Sinistra"].silent(6.0)
        time.sleep(3.0)
        r = post(cport, "track", star, origin, token)
        ok(not r["ok"] and "No fresh reading from Sinistra" in r["message"], "an old reading: %s" % r["message"][:80])
        time.sleep(5)
        # from the card to the fibre; Sinistra starts out of the view of the camera on Navis, as before people put it
        # in place
        W.cm.offset[1] = -900.0
        with Page(origin + "/") as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.frame.cmd_port")
            p.eval("window.PYXIS.picker.open({ra: %.6f, dec: %.6f, name: 'Test star', mag: 1.0})" % (ra, dec))
            txt = p.wait_for("(b => b && getComputedStyle(b).display !== 'none' && document.getElementById('card').innerText)"
                             "(document.querySelector('#card button[data-act=track]'))", timeout=20)
            ok("Track this star" in txt, "the card shows the Track button")
            p.eval("document.querySelector('#card button[data-act=track]').click()")
            time.sleep(0.2)
            ok(p.eval("window.PYXIS.picker.cmd && window.PYXIS.picker.cmd.running") in (None, False),
               "a click in the first 0.5 s does nothing")
            time.sleep(0.6)
            p.eval("document.querySelector('#card button[data-act=track]') && document.querySelector('#card button[data-act=track]').click()")
            t_click = time.time()
            r = p.wait_for("window.PYXIS.picker.cmd && window.PYXIS.picker.cmd.running", timeout=20)
            ok(bool(r), "the command program started star_to_fibre.py")
            r2 = post(cport, "track", star, origin, token)
            ok(not r2["ok"] and "still running" in r2["message"], "a second command while it runs: %s" % r2["message"])
            k = p.wait_for("window.PYXIS.frame && window.PYXIS.picker.progress(window.PYXIS.frame) >= 5 && "
                           "window.PYXIS.picker.progress(window.PYXIS.frame)", timeout=240, every=1.0)
            ok(k == 5, "progress passed Tracking after %.0f s: now 'Deputy in place'" % (time.time() - t_click))
            f = fakes.frame(sport)
            ok(all(f["robots"][n]["loop_status"] == 4 and f["robots"][n]["st_status"] == 3 for n in ("Navis", "Sinistra")),
               "both robots track (ROBOT_TRACK, ST_SLEW_CLOSE)")
            ok(f["target"] and f["target"]["name"] == "Test star", "the target server has the star's name (--name)")
            p.shot(os.path.join(OUT, "command_tracking.png"))
            # the one step done by hand: the run asks for it and waits, the robots tracking
            bar = wait_or_none(p, "(b => b && b.classList.contains('ask') && b.innerText)(document.getElementById('runbar'))", 30) or ""
            ok("Move Sinistra into its box" in bar, "the run bar asks to move Sinistra into its box: %s" % bar[:110])
            # the card is redrawn a moment after the bar
            card = wait_or_none(p, "(d => d && d.innerText.includes('Move Sinistra into its box') && d.innerText)"
                                   "(document.querySelector('#card .ask'))", 10) or ""
            ok("Move Sinistra into its box" in card, "and so does the card")
            p.shot(os.path.join(OUT, "command_place.png"))
            time.sleep(8)
            f = fakes.frame(sport)
            s = post(cport, "status", {}, origin, token)
            ok(s["running"] and (s.get("progress") or {}).get("wait") == "place" and p.eval("window.PYXIS.picker.progress(window.PYXIS.frame)") == 5,
               "8 s later it still waits")
            ok(all(f["robots"][n]["loop_status"] == 4 and f["robots"][n]["st_status"] == 3 for n in ("Navis", "Sinistra")),
               "and both robots still track")
            W.cm.offset[1] = -32.0          # people put it in place: Navis's camera sees its LEDs
            t1 = time.time()
            k = wait_or_none(p, "window.PYXIS.picker.progress(window.PYXIS.frame) >= 6 && window.PYXIS.picker.progress(window.PYXIS.frame)", 60)
            ok(k == 6, "Sinistra in its box: the alignment starts by itself after %.0f s" % (time.time() - t1))
            ok(not p.eval("document.getElementById('runbar').classList.contains('ask')"), "the run bar asks nothing any more")
            # the rest of the chain by itself
            seen, t1 = set(), time.time()
            while time.time() - t1 < 600:
                seen.add(p.eval("window.PYXIS.picker.progress(window.PYXIS.frame)"))
                if not p.eval("!!(window.PYXIS.picker.cmd && window.PYXIS.picker.cmd.running)"):
                    break
                time.sleep(1)
            s = post(cport, "status", {}, origin, token)
            pr = s.get("progress") or {}
            ok(s["exit"] == 0 and pr.get("done") and pr.get("step") == "fibre",
               "star_to_fibre.py ran the whole chain and ended by itself with 0 after %.0f s (%s, %s)" % (time.time() - t_click, s["exit"], pr.get("step")))
            ok({6, 7, 8, 9} <= seen, "the card went through Alignment, Search, Fine lock and Fibre (%s)" % sorted(x for x in seen if x is not None))
            k = wait_or_none(p, "window.PYXIS.picker.progress(window.PYXIS.frame) === 10 && 10", 10)
            txt = p.eval("document.getElementById('card').innerText") or ""
            ok(k == 10 and "Stopped at" not in txt, "the card shows every step done")
            p.shot(os.path.join(OUT, "command_fibre.png"))
            # the Stop button: a normal stop
            p.eval("window.PYXIS.picker.post(window.PYXIS.frame.cmd_port, 'stop', {})")
            t1 = time.time()
            stopped = False
            while time.time() - t1 < 60:
                f = fakes.frame(sport)
                if all(f["robots"][n]["loop_status"] != 4 for n in ("Navis", "Sinistra")):
                    stopped = True
                    break
                time.sleep(1)
            ok(stopped, "Stop: both robots stopped tracking after %.0f s" % (time.time() - t1))
            errors = [c for c in p.console if "EXCEPTION" in c]
            ok(not errors, "no errors on the page %s" % errors[:3])
        # the emergency stop ends the program at once
        time.sleep(3)
        r = post(cport, "track", star, origin, token)
        ok(r["ok"], "started again (%s)" % r["message"])
        time.sleep(3)
        s = post(cport, "status", {}, origin, token)
        ok(s["running"], "running")
        P.press("stopping")
        t1 = time.time()
        while time.time() - t1 < 3:
            s = post(cport, "status", {}, origin, token)
            if not s["running"]:
                break
            time.sleep(0.05)
        dt = time.time() - t1
        ok(not s["running"] and dt < 1.0, "emergency stop: star_to_fibre.py ended after %.2f s (at most 1)" % dt)
        ok(s["why"] == "ended by the emergency stop", "and the command program says why")
        P.estop = None
        subprocess.call([sys.executable, "-u", os.path.join(fakes.CFG["pyxis_repo"], "tools", "night", "star_to_fibre.py"), "stop"],
                        env=W.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        logs = os.path.join(fakes.VIEW, "logs")
        day = [x for x in os.listdir(logs) if x.startswith("view_command_") and x.endswith(".log")]   # not view_command_run.json
        text = open(os.path.join(logs, sorted(day)[-1]), encoding="utf-8").read()
        # the emergency stop ends the run from the command program's watch or from the run's guard, whichever is first
        ok("checks all pass" in text and ("EMERGENCY STOP seen" in text or "ended by the emergency stop" in text) and "wrong token" in text,
           "every request, check and result is in the log")
    finally:
        for proc in (st, cmd, live):
            try:
                proc.kill()
            except Exception:
                pass
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
