"""The Robots panel of the page (2026-12-20): Stop for all robots or for one, and the X, Y, Z jog of Sinistra, pressed
with real mouse events in a headless Chrome (as tests/test_card_clicks.py), on the simulated robots (sim/world.py), with
view_command.py --fake and view_cams.py --fake as dry_run.py starts them.

    python tests/test_motion_panel.py       (about 8 minutes; pictures: tests/out/motion_panel.png, motion_panel_zh.png)

  layout     1366 x 768 and 1920 x 1080: the panel whole on the screen and clear of #controls, #cams, #card, #runbar,
             also with the longest line under it, in English and in Chinese
  stop       Stop all with no run: both robots standing; Stop Sinistra stops Sinistra only, Stop Navis Navis only;
             the card's Stop shows while a robot tracks, with no run
  presses    Stop all and Stop Sinistra take 40 of 40 presses at 0 / 100 / 150 / 250 ms (the command program's answer
             is made up here, so that 320 presses do not run 320 stops)
  jog        Y+ held 1.5 s: Sinistra moves, and stands within 1 s of the release; the same when the mouse leaves the
             button before the release, when the window loses the focus, when the page is hidden (those two events
             are dispatched by the test: a headless Chrome has no other window to go to); greyed out while held
             (the alignment starts): let go
  tracking   tracking: RC.track there and back, still tracking after it
  greyed     greyed out with the reason beside: allow_jog off (a live command program), levelling before the slew,
             alignment moving, emergency stop; a press on a greyed-out button sends nothing
  speed      the speed chosen is the speed sent; Z never faster than z_max
  arrows     X+ and Y+ in the scene point as geometry.body_to_world() at headings 0, 90, 210 and the robot's own
             (within 1 degree); not drawn when the heading is not known
  zh         ?lang=zh: no word of the panel left in English
  replay     a replay (no command program): no panel
  offline    the state program gone (#offline over the page): Stop all still takes a press and stops the robots
"""
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
import geometry as g  # noqa: E402
import raw  # noqa: E402
from page import Page  # noqa: E402
from test_jog_command import Cmd, moves, wait_for, standing_translate, tracking_by_hand  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
fails = []
JOG = "#motion button[data-jog][data-axis=%s][data-dir='%s']"
ALLOWED = {"Navis", "Sinistra", "Dextra", "mm", "LED", "LEDs", "ROBOT_TRACK", "ROBOT_RESONANCE", "ROBOT_DISCONNECT",
           "allow_jog", "false", "view3d_config.toml", "star_to_fibre.py"}


def ok(cond, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if cond else "FAIL", what), flush=True)
    if not cond:
        fails.append(what)


def center(p, sel):
    return p.eval("(()=>{const r=document.querySelector(%r).getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()" % sel)


def mouse(p, kind, x, y, held=False):
    p.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left" if kind != "mouseMoved" or held else "none",
           buttons=1 if (held or kind == "mousePressed") else 0, clickCount=1 if kind != "mouseMoved" else 0)


def press(p, sel, hold=0.05):
    x, y = center(p, sel)
    mouse(p, "mouseMoved", x, y)
    mouse(p, "mousePressed", x, y)
    time.sleep(hold)
    mouse(p, "mouseReleased", x, y)


def presses(p, sel, n=40):
    out = {}
    for hold in (0.0, 0.1, 0.15, 0.25):
        p.eval("window.__h = []; 1")
        for i in range(n):
            x, y = center(p, sel)
            mouse(p, "mouseMoved", x, y)
            mouse(p, "mousePressed", x, y)
            time.sleep(hold)
            mouse(p, "mouseReleased", x, y)
            time.sleep(0.07 + 0.013 * (i % 9))
        time.sleep(0.2)
        out[hold] = p.eval("window.__h.length")
    return out


def rect(p, sel):
    return p.eval("(()=>{const e=document.querySelector(%r); if (!e || getComputedStyle(e).display === 'none') return null; "
                  "const r=e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]})()" % sel)


def overlap(a, b):
    return a and b and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def note(p):
    return p.eval("document.querySelector('#motion .note').textContent")


def jog_disabled(p):
    return p.eval("[...document.querySelectorAll('#motion button[data-jog]')].every(b => b.disabled)")


def english(text):
    return sorted({w for w in re.findall(r"[A-Za-z][A-Za-z_.'-]*", text) if len(w.rstrip(".")) >= 3 and w not in ALLOWED and w.rstrip(".") not in ALLOWED})


def angle(a, b):
    d = math.degrees(math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1]))
    return abs(d)


def layout(p, what, h):
    """The panel whole on the screen, clear of the others, also with the longest line under it."""
    m = rect(p, "#motion")
    ok(m is not None and m[1] >= 0 and m[3] <= h, "%s: the panel whole on the screen %s" % (what, m))
    others = {s: rect(p, s) for s in ("#controls", "#cams", "#card")}
    # the run bar as during a run (pick.js shows it only then; set and measured in one go, before it is drawn again)
    others["#runbar"] = p.eval("(()=>{const e=document.getElementById('runbar'); const d=e.style.display; e.style.display='flex'; "
                               "const r=e.getBoundingClientRect(); e.style.display=d; return [r.left, r.top, r.right, r.bottom]})()")
    ok(others["#cams"] is not None and others["#card"] is not None and others["#runbar"] is not None,
       "%s: the camera strip, the card and the run bar on the screen (to be compared)" % what)
    bad = [s for s, r in others.items() if overlap(m, r)]
    ok(not bad, "%s: clear of %s%s" % (what, ", ".join(others), (": over " + ", ".join("%s %s" % (s, others[s]) for s in bad)) if bad else ""))
    for longest in ("Jog from this window is off (allow_jog = false in view3d_config.toml)",
                    "Could not confirm that Sinistra stopped: look at it"):
        p.eval("window.PYXIS.motion.say(window.__tr(%r), 30); 1" % longest)
        m2 = rect(p, "#motion")
        bad = [s for s, r in others.items() if overlap(m2, r)]
        ok(m2[1] >= 0 and not bad, "%s, with '%s' under it: clear (%s)" % (what, p.eval("document.querySelector('#motion .note').textContent")[:40], m2))
    p.eval("window.PYXIS.motion.note = null; window.PYXIS.motion.update(); 1")


def start_cams(W, port, sport):
    out = open(os.path.join(OUT, "view_cams_motion.txt"), "w", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-u", os.path.join(fakes.VIEW, "view_cams.py"), "--fake", W.port_setup, "--port", str(port),
                          "--state-port", str(sport)], cwd=fakes.VIEW, env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"),
                         stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + 20
    while time.time() < end:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/cams" % port, timeout=1).read()
            return p
        except Exception:
            time.sleep(0.3)
    raise RuntimeError("view_cams.py did not start")


def open_page(url, **k):
    p = Page(url, **k).__enter__()
    try:
        p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.motion && window.PYXIS.picker.cmd "
                   "&& getComputedStyle(document.getElementById('motion')).display !== 'none'", timeout=40)
        p.eval("import('/js/i18n.js').then(m => { window.__tr = m.tr; }); 1")
        p.wait_for("!!window.__tr", timeout=10)
    except Exception:
        p.__exit__(None, None, None)
        raise
    return p


def levelling(W, on):
    """Sinistra levelling before its slew (ROBOT_TRACK, ST_READY_TO_SLEW), held there: the simulated plate solver's
    next star offsets would take it to the closed loop at once, so they are not heard meanwhile."""
    s = W.rc["Sinistra"]
    if on:
        real = type(s).handle.__get__(s)
        s.handle = lambda m: "null" if m.split()[0] == "RC.receive_ST_angles" else real(m)
        s.handle("RC.track 1,0,0,0,0,0,0,0")
        s.handle("RC.set_st 1")
    else:
        s.__dict__.pop("handle", None)
        standing_translate(W)


def main():
    W = fakes.world()
    P = fakes.FakePanel()             # no world: align.on is set by the test (P.align_on)
    s, nav = W.rc["Sinistra"], W.rc["Navis"]
    sport, cport, camport = fakes.free_port(), fakes.free_port(), fakes.free_port()
    token = secrets.token_hex(16)
    st_args = ["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport), "--cams-port", str(camport)]
    st = fakes.start_state(st_args, sport, {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    cams = start_cams(W, camport, sport)
    C = Cmd(W, sport, P.path, port=cport, token=token, name="motion")
    others = []
    url = "http://127.0.0.1:%d/" % sport
    pages = []
    try:
        standing_translate(W)
        t0 = time.time()
        while time.time() - t0 < 40:
            f = fakes.frame(sport)
            if f["robots"]["Navis"].get("pointing") and f["robots"]["Sinistra"].get("pointing"):
                break
            time.sleep(0.5)

        # ------------------------------------------------------------ layout, 1366 x 768 and 1920 x 1080
        for (w, h) in ((1366, 768), (1920, 1080)):
            for lang in ("en", "zh"):
                p = open_page(url, width=w, height=h, lang=lang)
                try:
                    p.wait_for("document.querySelectorAll('#cams .cam').length >= 3", timeout=20)
                    ra, dec = W.star
                    p.eval("window.PYXIS.picker.open({ra: %.6f, dec: %.6f, name: 'Test star', mag: 1.0}); 1" % (ra, dec))
                    p.wait_for("window.PYXIS.picker.card && document.getElementById('card').innerText.length > 50", timeout=20)
                    layout(p, "%d x %d, %s" % (w, h, lang), h)
                finally:
                    p.__exit__(None, None, None)

        p = open_page(url)
        pages.append(p)
        # ------------------------------------------------------------ Stop all, Stop Sinistra, Stop Navis (real stops)
        for rc in (s, nav):
            tracking_by_hand(rc)
        p.wait_for("window.PYXIS.frame.robots.Sinistra.loop_status === 4 && window.PYXIS.frame.robots.Navis.loop_status === 4", timeout=10)
        vis = p.eval("(()=>{const b=document.querySelector('#motion button[data-act=stopall]'); const r=b.getBoundingClientRect(); "
                     "return !b.disabled && r.top >= 0 && r.bottom <= 768 && !window.PYXIS.picker.cmd.running})()")
        ok(vis, "no run: Stop all on the screen and not greyed out")
        # the card's Stop while a robot tracks, with no run (4.4)
        ra, dec = W.star
        p.eval("window.PYXIS.picker.open({ra: %.6f, dec: %.6f, name: 'Test star', mag: 1.0}); 1" % (ra, dec))
        shown = wait_for(lambda: p.eval("(()=>{const b=document.querySelector('#card button[data-act=stop]'); return !!b && getComputedStyle(b).display !== 'none'})()"), 10, 0.3)
        ok(shown, "the robots track, no run: the card shows Stop")
        p.eval("window.PYXIS.picker.close(); 1")
        t0 = time.time()
        press(p, "#motion button[data-act=stopall]")
        stopped = wait_for(lambda: s.state == 2 and nav.state == 2 and not s.moving() and not nav.moving(), 60, 0.2)
        got_s, got_n = moves(s, t0), moves(nav, t0)
        ok(stopped and "RC.stop" in got_s and "RC.stop" in got_n, "Stop all, no run: both standing (%s / %s)" % (got_s, got_n))
        ok(wait_for(lambda: note(p) == "Stopped", 10, 0.2), "and the line under it: %s" % note(p))
        for name, rc, other in (("Sinistra", s, nav), ("Navis", nav, s)):
            for x in (s, nav):
                tracking_by_hand(x)
            p.wait_for("window.PYXIS.frame.robots.Sinistra.loop_status === 4 && window.PYXIS.frame.robots.Navis.loop_status === 4", timeout=10)
            time.sleep(0.5)
            t0 = time.time()
            press(p, "#motion button[data-act=stop1][data-robot=%s]" % name)
            done = wait_for(lambda: rc.state == 2, 60, 0.2)
            wait_for(lambda: note(p) == "Stopped " + name, 10, 0.2)
            ok(done and "RC.stop" in moves(rc, t0) and (other.state, other.st) == (4, 3) and "RC.stop" not in moves(other, t0),
               "Stop %s: it stands, the other still tracks (%d, %d), and got no RC.stop; the line: %s" % (name, other.state, other.st, note(p)))
        standing_translate(W)

        # ------------------------------------------------------------ 40 presses (the answer made up)
        p.eval("window.__post = window.PYXIS.picker.post; window.__h = []; window.PYXIS.picker.post = async (port, what, body) => "
               "{ window.__h.push(what + ':' + ((body && body.robot) || '')); return {ok: true, message: 'Stopped'}; }; 1")
        for sel, what in (("#motion button[data-act=stopall]", "Stop all"), ("#motion button[data-act=stop1][data-robot=Sinistra]", "Stop Sinistra")):
            res = presses(p, sel)
            ok(all(v == 40 for v in res.values()), "%s: presses that reached it at 0 / 100 / 150 / 250 ms: %s of 40" % (what, list(res.values())))
        ok(p.eval("window.__h.every(x => x === 'stop:Sinistra')"), "Stop Sinistra's presses all asked for Sinistra alone")
        p.eval("window.PYXIS.picker.post = window.__post; 1")

        # ------------------------------------------------------------ the jog: Y+ held 1.5 s with the mouse
        p.wait_for("!document.querySelector(%r).disabled" % (JOG % ("y", 1)), timeout=10)
        p.eval("window.PYXIS.motion.note = null; 1")          # the last Stop's answer shows for 8 s
        ok(wait_for(lambda: note(p) == "Not tracking: it simply moves", 3, 0.2), "not tracking, the line under it: %s" % note(p))
        x, y = center(p, JOG % ("y", 1))
        mouse(p, "mouseMoved", x, y)
        time.sleep(0.4)
        ok(p.eval("!!(window.PYXIS.robots.Sinistra.arrows && window.PYXIS.robots.Sinistra.arrows.visible)"), "the mouse over the jog buttons: the arrows in the scene")
        t0, y0 = time.time(), s.y_mm
        mouse(p, "mousePressed", x, y)
        began = wait_for(s.moving, 1.0, 0.02)
        time.sleep(max(0.0, 1.5 - (time.time() - t0)))
        mouse(p, "mouseReleased", x, y)
        t_rel = time.time()
        still = wait_for(lambda: not s.moving() and time.time(), 3, 0.02)
        ok(began and still and still - t_rel < 1.0 and s.y_mm - y0 > 2.0,
           "Y+ held 1.5 s: moved %.1f mm, standing %.2f s after the release" % (s.y_mm - y0, (still or 0) - t_rel))
        got = moves(s, t0)
        ok(got == ["RC.translate 1,0,3.0,0,0,0,0,0", "RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"],
           "the commands: %s" % got)
        mouse(p, "mouseMoved", 700, 300)

        def held_then(what, during, release_at=None):
            x, y = center(p, JOG % ("x", 1))
            mouse(p, "mouseMoved", x, y)
            t0 = time.time()
            mouse(p, "mousePressed", x, y)
            began = wait_for(s.moving, 1.0, 0.02)
            time.sleep(0.6)
            t1 = during(x, y)
            still = wait_for(lambda: not s.moving() and time.time(), 3, 0.02)
            if release_at is None:
                mouse(p, "mouseReleased", x, y)
            time.sleep(0.3)
            ok(began and still and still - t1 < 1.0 and p.eval("window.PYXIS.motion.jog === null"),
               "%s: standing %.2f s after it (%s)" % (what, (still or 0) - t1, moves(s, t0)[-1:]))
            return t0

        def move_out(x, y):
            mouse(p, "mouseMoved", x + 160, y - 40, held=True)
            time.sleep(0.4)
            ok(s.moving(), "the mouse moved off the button, still held: it still moves (the button keeps the press)")
            mouse(p, "mouseReleased", x + 160, y - 40)
            return time.time()
        held_then("the mouse moved off the button, then let go", move_out, release_at="out")

        def blur(x, y):
            p.eval("window.dispatchEvent(new Event('blur')); 1")
            return time.time()
        held_then("the window loses the focus while held", blur)

        def hidden(x, y):
            p.eval("Object.defineProperty(document, 'hidden', {configurable: true, get: () => true}); "
                   "document.dispatchEvent(new Event('visibilitychange')); 1")
            return time.time()
        held_then("the page hidden while held", hidden)
        p.eval("delete document.hidden; 1")

        def align_starts(x, y):
            P.align_on = True
            return time.time()
        held_then("the alignment starts while held (the buttons grey out)", align_starts)
        P.align_on = None
        p.wait_for("!document.querySelector(%r).disabled" % (JOG % ("y", 1)), timeout=10)

        # ------------------------------------------------------------ the speed chosen is the speed sent; Z at most z_max
        for v, axis, d, want in ((1, "y", 1, "RC.translate 1,0,1.0,0,0,0,0,0"), (5, "x", -1, "RC.translate 1,-5.0,0,0,0,0,0,0"),
                                 (5, "z", 1, "RC.translate 1,0,0,3.0,0,0,0,0"), (3, "y", -1, "RC.translate 1,0,-3.0,0,0,0,0,0")):
            press(p, "#motion button[data-speed='%d']" % v)
            on = p.eval("document.querySelector(\"#motion button[data-speed='%d']\").classList.contains('on')" % v)
            t0 = time.time()
            press(p, JOG % (axis, d), hold=0.6)
            time.sleep(0.8)
            got = moves(s, t0)
            ok(on and got[:1] == [want], "speed %d chosen, %s%s: %s" % (v, axis.upper(), "+" if d > 0 else "-", got[:1]))

        # ------------------------------------------------------------ tracking: RC.track there and back
        tracking_by_hand(s)
        p.wait_for("window.PYXIS.frame.robots.Sinistra.loop_status === 4 && !document.querySelector(%r).disabled" % (JOG % ("y", 1)), timeout=10)
        ok(note(p) == "Tracking goes on while it moves", "tracking, the line under it: %s" % note(p))
        x, y = center(p, JOG % ("y", 1))
        mouse(p, "mouseMoved", x, y)
        t0 = time.time()
        mouse(p, "mousePressed", x, y)
        wait_for(s.moving, 1.0, 0.02)
        time.sleep(0.5)
        p.shot(os.path.join(OUT, "motion_panel.png"))
        time.sleep(0.4)
        mouse(p, "mouseReleased", x, y)
        time.sleep(0.8)
        got = moves(s, t0)
        ok(got == ["RC.track 1,0,3.0,0,0,0,0,0", "RC.track 1,0,0,0,0,0,0,0"] and (s.state, s.st) == (4, 3),
           "tracking: %s, still %d, %d" % (got, s.state, s.st))

        # ------------------------------------------------------------ the arrows
        for H in (0.0, 90.0, 210.0, None):
            d = p.eval("(() => { const R = window.PYXIS.robots.Sinistra, f = window.PYXIS.frame; "
                       "const r = Object.assign({}, f.robots.Sinistra, %s); R.update(r, performance.now() / 1000); "
                       "R.setJogArrows(true); return {dirs: R.jogArrowDirs(), h: R.heading}; })()" % ("{heading_deg: %s}" % H if H is not None else "{}"))
            hh = d["h"]
            want = {"X+": g.body_to_world(1, 0, hh), "Y+": g.body_to_world(0, 1, hh)}
            errs = {k: angle(d["dirs"][k], want[k]) for k in want}
            ok(max(errs.values()) < 1.0, "the arrows at heading %.0f%s: off by %s degrees" % (
                hh, "" if H is not None else " (the robot's own)", {k: round(v, 3) for k, v in errs.items()}))
        p.eval("window.__gf = window.PYXIS.motion.getFrame; window.PYXIS.motion.getFrame = () => { const f = JSON.parse(JSON.stringify(window.PYXIS.frame)); "
               "f.robots.Sinistra.heading_from = 'none'; return f; }; window.PYXIS.motion.hover = true; window.PYXIS.motion.update(); 1")
        time.sleep(0.3)
        hid = p.eval("!window.PYXIS.robots.Sinistra.arrows.visible")
        ok(hid and "Heading not known" in note(p), "heading not known: no arrows (%s)" % note(p))
        p.eval("window.PYXIS.motion.getFrame = window.__gf; window.PYXIS.motion.hover = false; window.PYXIS.motion.update(); 1")

        # ------------------------------------------------------------ greyed out, with the reason
        def greyed(what, want, prepare, undo):
            prepare()
            got = wait_for(lambda: jog_disabled(p) and note(p) == want, 15, 0.2)
            t0 = time.time()
            press(p, JOG % ("y", 1), hold=0.5)
            time.sleep(0.5)
            sent = [m for m in moves(s, t0) if m.startswith(("RC.track 1,", "RC.translate"))]
            stop_ok = p.eval("!document.querySelector('#motion button[data-act=stopall]').disabled")
            ok(got and not sent and stop_ok, "%s: greyed out, '%s'; a press sends nothing %s; Stop all not greyed out" % (what, note(p), sent))
            undo()
        greyed("levelling before turning to the star", "Sinistra is levelling or turning to its star: wait until it tracks",
               lambda: levelling(W, True), lambda: levelling(W, False))
        greyed("the alignment moving", "Pupil alignment is moving Sinistra", lambda: setattr(P, "align_on", True), lambda: setattr(P, "align_on", None))
        greyed("emergency stop", "Emergency stop pressed", lambda: P.press("stopping"), lambda: setattr(P, "estop", None))
        time.sleep(2)
        # allow_jog = false: a live command program (not --fake) in place of the test one, its Sinistra a recorder
        import world as wmod

        class Seen(wmod.Server):
            def handle(self, m):
                return {"error": "_Map_base::at"}
        rec = Seen()
        with open(W.port_setup, encoding="utf-8") as f:
            text = f.read()
        ps2 = os.path.join(tempfile.mkdtemp(prefix="pyxis_motion_live_"), "port_setup.toml")
        with open(ps2, "w", encoding="utf-8") as f:
            f.write(text.replace('"%d"' % s.port, '"%d"' % rec.port))
        C.kill()
        L = Cmd(W, sport, P.path, fake=False, env_extra={"PYXIS_VIEW_PORT_SETUP": ps2}, name="motion_live", port=cport, token=token)
        others.append(L)
        greyed("allow_jog = false", "Jog from this window is off (allow_jog = false in view3d_config.toml)", lambda: None, lambda: None)
        ok(not rec.seen, "and that robot control got nothing at all (%d requests)" % len(rec.seen))
        L.kill()
        rec.quit = True
        C = Cmd(W, sport, P.path, port=cport, token=token, name="motion2")
        p.wait_for("!document.querySelector(%r).disabled" % (JOG % ("y", 1)), timeout=15)

        # ------------------------------------------------------------ in Chinese
        pz = open_page(url, lang="zh")
        pages.append(pz)
        seen = {}

        def take(what):
            t = pz.eval("document.getElementById('motion').innerText")
            for w in english(t):
                seen.setdefault(w, what + ": " + " | ".join(t.splitlines())[:160])
        pz.wait_for("!document.querySelector(%r).disabled" % (JOG % ("y", 1)), timeout=15)
        take("not tracking")
        ok("挪动 Sinistra" in pz.eval("document.getElementById('motion').innerText") and pz.eval("document.querySelector('#motion .stopall').textContent") == "全部停下",
           "zh: the title and Stop all: %s" % pz.eval("document.querySelector('#motion .stopall').textContent"))
        for prepare, undo, what in ((lambda: tracking_by_hand(s), lambda: None, "tracking"),
                                    (lambda: levelling(W, True), lambda: levelling(W, False), "levelling"),
                                    (lambda: setattr(P, "align_on", True), lambda: setattr(P, "align_on", None), "alignment"),
                                    (lambda: P.press("stopping"), lambda: setattr(P, "estop", None), "emergency stop"),
                                    (lambda: s.handle("RC.start"), lambda: standing_translate(W), "control loop idle")):
            prepare()
            time.sleep(2.0)
            take(what)
            undo()
        time.sleep(1.5)
        press(pz, "#motion button[data-act=stop1][data-robot=Sinistra]")
        z = wait_for(lambda: pz.eval("document.querySelector('#motion .note').textContent") == "Sinistra 停了", 60, 0.3)
        ok(z, "zh: Stop Sinistra, the line under it: %s" % pz.eval("document.querySelector('#motion .note').textContent"))
        take("after Stop Sinistra")
        pz.shot(os.path.join(OUT, "motion_panel_zh.png"))
        ok(not seen, "zh: no word of the panel left in English%s" % "".join("\n        %-16s in %s" % kv for kv in sorted(seen.items())))
        errors = [c for c in pz.console if "EXCEPTION" in c]
        ok(not errors, "zh: no errors on the page %s" % errors[:3])
        pz.__exit__(None, None, None)
        pages.remove(pz)

        # ------------------------------------------------------------ the state program gone: Stop all still gets through
        standing_translate(W)
        for rc in (s, nav):
            tracking_by_hand(rc)
        time.sleep(1.0)
        st.kill()
        st.wait()
        off = wait_for(lambda: p.eval("getComputedStyle(document.getElementById('offline')).display") == "block", 15, 0.2)
        top = p.eval("(()=>{const [x,y]=(()=>{const r=document.querySelector('#motion button[data-act=stopall]').getBoundingClientRect();"
                     "return [r.x+r.width/2,r.y+r.height/2]})(); const e=document.elementFromPoint(x,y); return e && e.dataset.act})()")
        t0 = time.time()
        press(p, "#motion button[data-act=stopall]")
        stopped = wait_for(lambda: s.state == 2 and nav.state == 2, 60, 0.2)
        ok(off and top == "stopall" and stopped and "RC.stop" in moves(s, t0) and "RC.stop" in moves(nav, t0),
           "the state program gone (#offline shown: %s): Stop all on top (%s), and both stop" % (off, top))
        errors = [c for c in p.console if "EXCEPTION" in c]
        ok(not errors, "no errors on the page %s" % errors[:3])
        p.__exit__(None, None, None)
        pages.remove(p)

        # ------------------------------------------------------------ a replay: no panel
        # 8 s of the simulated robots recorded here as the state program records them (its own LiveSource and
        # Recorder), into a folder of the test's own (recordings/test is shared with the dry runs)
        from sources.live import LiveSource
        from store import Store
        rport = fakes.free_port()
        tmp = tempfile.mkdtemp(prefix="pyxis_motion_replay_")
        recorder = raw.Recorder(tmp, 0.0, True)
        src = LiveSource(fakes.CFG, Store(), recorder, port_setup=W.port_setup, require_local=True).start()
        time.sleep(8)
        src.close()
        time.sleep(1)
        recorder.close(5.0)
        recs = raw.read(tmp)
        st3 = fakes.start_state(["--replay", tmp, "--no-record"], rport, {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
        try:
            with Page("http://127.0.0.1:%d/" % rport) as pr:
                pr.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.motion", timeout=30)
                time.sleep(2)
                d = pr.eval("JSON.stringify({mode: window.PYXIS.frame.mode, port: window.PYXIS.frame.cmd_port, "
                            "shown: getComputedStyle(document.getElementById('motion')).display})")
                d = json.loads(d)
                ok(len(recs) > 50 and d["mode"] == "replay" and d["port"] is None and d["shown"] == "none",
                   "a replay (%d records): no panel %s" % (len(recs), d))
        finally:
            st3.kill()
            shutil.rmtree(tmp, ignore_errors=True)
    finally:
        for p in pages:
            p.__exit__(None, None, None)
        for o in others:
            try:
                o.kill()
            except Exception:
                pass
        try:
            C.kill()
        except Exception:
            pass
        cams.kill()
        st.kill()
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
