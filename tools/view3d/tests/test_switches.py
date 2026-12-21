"""The two safety switches of the Robots panel (2026-12-21, Shan: no more editing view3d_config.toml to switch on
Track or the jog), on the simulated robots only (sim/world.py, all on 127.0.0.1): the state program in test mode
with a command program --fake, a live command program (not --fake) whose Sinistra is a recorder, and the page.

    python tests/test_switches.py        (about 3 minutes)

  command    /status has both switches (--fake: they start on); a wrong token, a wrong name or value: refused; on
             without "confirmed": refused; tracking off: Track refused, the state program's frame and the card's
             checks say so within 2.5 s; on again (confirmed): Track allowed again in the checks
  jog        jog off: refused, the robot gets nothing; on again: it moves; switched off while held: zero velocity at
             once, the page's next keep-alive refused
  live       a live command program starts with both off (as the config says); its Track and jog are refused and
             its robot control gets nothing; its switches never reach the test view (only its own mode's); jog on
             (confirmed): its requests reach the robot control; off again: refused again
  page       the panel shows ON/OFF; ON is switched off with one click, no question; OFF opens the dialog (Cancel has
             the focus, "Switch on" greyed for its first 0.6 s, Esc and a click beside it cancel, nothing switched);
             "Switch on" switches on; the card's check and the jog buttons follow; English and 中文; the panel stays
             clear of the other panels at 1366 x 768; pictures in tests/out/switches_*.png
"""
import os
import sys
import tempfile
import threading
import time
import urllib.request
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
from page import Page  # noqa: E402
from test_jog_command import Cmd, moves, wait_for, standing_translate  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
TRACK_OFF = "Tracking from this window is off: switch it on in the Robots panel"
JOG_OFF = "Jog from this window is off: switch it on in the Robots panel"
fails = []


def ok(cond, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if cond else "FAIL", what), flush=True)
    if not cond:
        fails.append(what)


def check(sport, ra, dec):
    q = "ra=%.6f&dec=%.6f&name=Test" % (ra, dec)
    return json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/check?%s" % (sport, q), timeout=5).read())


def check_texts(sport, ra, dec):
    return [(k["text"], k["ok"], k.get("blocking")) for k in check(sport, ra, dec)["checks"]]


def frame_sw(sport):
    try:
        f = fakes.frame(sport)
        return f.get("switches"), f.get("allow_tracking")
    except Exception:
        return None, None


def rect(p, sel):
    return p.eval("(()=>{const e=document.querySelector(%r); if (!e || getComputedStyle(e).display === 'none') return null; "
                  "const r=e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]})()" % sel)


def overlap(a, b):
    return a and b and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def click_el(p, sel):
    r = rect(p, sel)
    if r is None:
        return False
    p.click((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
    return True


def key(p, k, code, vk, text=None):
    p.call("Input.dispatchKeyEvent", type="keyDown", key=k, code=code, windowsVirtualKeyCode=vk, **({"text": text} if text else {}))
    p.call("Input.dispatchKeyEvent", type="keyUp", key=k, code=code, windowsVirtualKeyCode=vk)


SW = "#motion button[data-sw=%s]"


def sw_on(p, name):
    """True: shown on, False: shown off, None: not known (the command program not answering)"""
    return p.eval("(b => b.textContent.endsWith('?') ? null : b.classList.contains('on'))(document.querySelector(%r))" % (SW % name))


def dialog_open(p):
    return p.eval("getComputedStyle(document.getElementById('confirm')).display !== 'none'")


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    s = W.rc["Sinistra"]
    import secrets
    token = secrets.token_hex(16)
    sport, cport = fakes.free_port(), fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport)], sport,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    C = Cmd(W, sport, P.path, port=cport, token=token, name="switches")
    ra, dec = W.star
    others, pages = [], []
    try:
        standing_translate(W)
        t0 = time.time()
        while time.time() - t0 < 40:
            f = fakes.frame(sport)
            if f["robots"]["Navis"].get("pointing") and f["robots"]["Sinistra"].get("pointing"):
                break
            time.sleep(0.5)

        # ------------------------------------------------------------ the command program
        stat = C.status()
        ok(stat.get("switches") == {"tracking": True, "jog": True} and stat.get("allow_tracking") is True,
           "--fake: both switches start on (as before): %s" % stat.get("switches"))
        sw = wait_for(lambda: (frame_sw(sport)[0] or {}).get("said") and frame_sw(sport)[0], 5, 0.2)
        ok(sw and sw.get("tracking") and sw.get("jog"), "the state program has them from the command program: %s" % sw)
        code, r = C.post("switch", {"name": "tracking", "on": False}, token="x" * 32)
        ok(code == 403 and r["message"] == "wrong token", "a wrong token: %s %s" % (code, r["message"]))
        code, r = C.post("switch", {"name": "tracking", "on": False}, origin="http://evil.example")
        ok(code == 403 and r["message"] == "wrong origin", "a wrong origin: %s %s" % (code, r["message"]))
        for body, what in (({"name": "stop", "on": False}, "name stop"), ({"name": "jog", "on": "no"}, "on 'no'"),
                           ({"name": "jog", "on": 0}, "on 0"), ({"on": True, "confirmed": True}, "no name")):
            code, r = C.post("switch", body)
            ok(code == 400 and r["message"] == "bad switch", "%s: %s %s" % (what, code, r["message"]))
        ok(C.status()["switches"] == {"tracking": True, "jog": True}, "nothing changed by them")

        code, r = C.post("switch", {"name": "tracking", "on": False})
        ok(code == 200 and r["ok"] and r["switches"] == {"tracking": False, "jog": True}, "tracking off, no question: %s" % r)
        got = wait_for(lambda: frame_sw(sport)[1] is False and (frame_sw(sport)[0] or {}).get("tracking") is False, 2.5, 0.1)
        ok(got, "the frame says it within 2.5 s: %s" % (frame_sw(sport),))
        texts = check_texts(sport, ra, dec)
        ok((TRACK_OFF, False, True) in texts, "the card's checks: '%s', blocking" % TRACK_OFF)
        code, r = C.post("track", {"ra": ra, "dec": dec, "name": "Test star"})
        ok(not r["ok"] and r["message"] == TRACK_OFF, "Track refused: %s" % r["message"])
        code, r = C.post("switch", {"name": "tracking", "on": True})
        ok(not r["ok"] and r["message"] == "Not confirmed" and C.status()["switches"]["tracking"] is False,
           "on without confirmed: refused, still off (%s)" % r["message"])
        code, r = C.post("switch", {"name": "tracking", "on": True, "confirmed": "yes"})
        ok(not r["ok"] and C.status()["switches"]["tracking"] is False, "confirmed must be true itself, not 'yes'")
        code, r = C.post("switch", {"name": "tracking", "on": True, "confirmed": True})
        ok(r["ok"] and r["switches"]["tracking"] is True, "on, confirmed: %s" % r)
        got = wait_for(lambda: frame_sw(sport)[1] is True, 2.5, 0.1)
        ok(got and ("Tracking from this window is on", True, True) in check_texts(sport, ra, dec), "the frame and the card's checks: on again")

        # ------------------------------------------------------------ the jog
        time.sleep(1.0)
        code, r = C.post("switch", {"name": "jog", "on": False})
        ok(r["ok"] and r["switches"] == {"tracking": True, "jog": False}, "jog off: %s" % r["switches"])
        t0 = time.time()
        _, code, r = C.jog()
        time.sleep(0.5)
        ok(not r["ok"] and r["message"] == JOG_OFF and moves(s, t0) == [], "a jog refused: %s; the robot got %s" % (r["message"], moves(s, t0)))
        j = C.status()["jog"]
        ok(j["allowed"] is False and j["why_off"] == JOG_OFF, "/status: jog not allowed, why: %s" % j["why_off"])
        C.post("switch", {"name": "jog", "on": True, "confirmed": True})
        t0, y0 = time.time(), s.y_mm
        first, keep, rel, held = C.hold(1.5, "y", 1, 3.0)
        time.sleep(0.3)
        ok(first.get("ok") and s.y_mm - y0 > 2.0, "on again: it moves (%.2f mm in %.1f s)" % (s.y_mm - y0, held))
        # switched off while held: zero at once
        t0 = time.time()
        jid, code, first = C.jog("y", -1, 3.0)
        stop = threading.Event()
        last = {}

        def keep_alive():
            while not stop.is_set():
                time.sleep(0.2)
                last["r"] = C.post("jog", {"id": jid, "robot": "Sinistra", "axis": "y", "dir": -1, "speed": 3.0})[1]
        th = threading.Thread(target=keep_alive, daemon=True)
        th.start()
        time.sleep(1.0)
        moving = s.moving()
        t_off = time.time()
        code, r = C.post("switch", {"name": "jog", "on": False})
        t_ans = time.time() - t_off
        still = not wait_for(lambda: not s.moving(), 0.5, 0.02)     # the simulated motors run down in a moment
        time.sleep(0.6)
        stop.set()
        th.join()
        got = moves(s, t0)
        ok(first.get("ok") and moving and not still and r["ok"], "held, then jog off: moving before (%s), standing within 0.5 s of the switch's "
           "answer (%s; it answered in %.2f s; %s)" % (moving, not still, t_ans, first))
        ok(got == ["RC.translate 1,0,-3.0,0,0,0,0,0", "RC.translate 1,0,0,0,0,0,0,0", "RC.translate 0,0,0,0,0,0,0,0"],
           "the GUI's two commands back, nothing more: %s" % got)
        ok(not last.get("r", {}).get("ok") and (C.status()["jog"]["last"] or {}).get("why") == "Jog switched off",
           "the next keep-alive refused (%s); /status: ended by 'Jog switched off'" % last.get("r", {}).get("message"))
        C.post("switch", {"name": "jog", "on": True, "confirmed": True})

        # ------------------------------------------------------------ a live command program
        import world as wmod

        class Seen(wmod.Server):
            def handle(self, m):
                return {"error": "_Map_base::at"}
        rec = Seen()
        with open(W.port_setup, encoding="utf-8") as f:
            text = f.read()
        ps2 = os.path.join(tempfile.mkdtemp(prefix="pyxis_switch_live_"), "port_setup.toml")
        with open(ps2, "w", encoding="utf-8") as f:
            f.write(text.replace('"%d"' % s.port, '"%d"' % rec.port))
        L = Cmd(W, sport, P.path, fake=False, env_extra={"PYXIS_VIEW_PORT_SETUP": ps2}, name="switches_live", token=token)
        others.append(L)
        ls = L.status()
        ok(ls.get("switches") == {"tracking": False, "jog": False} and ls.get("allow_tracking") is False and ls["jog"]["allowed"] is False,
           "live: both start off, as the config says: %s" % ls.get("switches"))
        code, r = L.post("track", {"ra": ra, "dec": dec, "name": "Test star"})
        ok(not r["ok"] and r["message"] == TRACK_OFF, "live: Track refused: %s" % r["message"])
        _, code, r = L.jog()
        time.sleep(0.5)
        ok(not r["ok"] and r["message"] == JOG_OFF and not rec.seen, "live: jog refused, its robot control got nothing (%d)" % len(rec.seen))
        bad = []
        for _ in range(12):
            sw = frame_sw(sport)[0] or {}
            if not (sw.get("tracking") and sw.get("jog")):
                bad.append(sw)
            time.sleep(0.25)
        ok(not bad, "its switches (off) never reach the test view: %s" % (bad[:2],))
        code, r = L.post("switch", {"name": "jog", "on": True, "confirmed": True})
        ok(r["ok"] and L.status()["jog"]["allowed"] is True, "live: jog on (confirmed): allowed")
        _, code, r = L.jog()
        ok(wait_for(lambda: len(rec.seen) > 0, 3), "live: now its requests reach the robot control (%d; %s)" % (len(rec.seen), r.get("message")))
        n = len(rec.seen)
        L.post("switch", {"name": "jog", "on": False})
        _, code, r = L.jog()
        time.sleep(0.5)
        ok(not r["ok"] and r["message"] == JOG_OFF and len(rec.seen) == n, "live: off again: refused, nothing more sent")
        log = open(L.out, encoding="utf-8").read()
        ok("switch jog ON in the window" in log and "switch jog OFF in the window" in log, "the switches are in its log")
        L.kill()
        others.remove(L)
        rec.quit = True

        # ------------------------------------------------------------ the page
        url = "http://127.0.0.1:%d/" % sport
        for lang in ("en", "zh"):
            p = Page(url, lang=lang).__enter__()
            pages.append(p)
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.picker.cmd && "
                       "getComputedStyle(document.getElementById('motion')).display !== 'none'", timeout=40)
            on_t = "ON" if lang == "en" else "开"
            ok(wait_for(lambda: sw_on(p, "tracking") is True and sw_on(p, "jog") is True, 5) and
               p.eval("document.querySelector(%r).textContent" % (SW % "jog")).endswith(on_t), "%s: both shown on (%s)" % (
                   lang, [p.eval("document.querySelector(%r).textContent" % (SW % n)) for n in ("tracking", "jog")]))
            # the layout: the panel whole, clear of the others
            m = rect(p, "#motion")
            p.eval("window.PYXIS.picker.open({ra: %.6f, dec: %.6f, name: 'Test star', mag: 1.0}); 1" % (ra, dec))
            time.sleep(1.0)
            others_r = {q: rect(p, q) for q in ("#controls", "#cams", "#card")}
            hit = [q for q, r2 in others_r.items() if overlap(m, r2)]
            ok(m and m[1] >= 0 and m[3] <= 768 and not hit, "%s: the panel whole on the screen %s, clear of the others %s" % (lang, m, others_r))
            p.shot(os.path.join(OUT, "switches_%s_on.png" % lang))
            # on -> off: one click
            click_el(p, SW % "tracking")
            ok(wait_for(lambda: C.status()["switches"]["tracking"] is False and sw_on(p, "tracking") is False, 4) and not dialog_open(p),
               "%s: ON clicked: off at once, no dialog" % lang)
            ok(wait_for(lambda: p.eval("document.querySelector('#card').innerText").find(
                "Tracking from this window is off" if lang == "en" else "跟踪开关关着") >= 0, 6),
               "%s: the card's check says it is off, and where to switch it on" % lang)
            ok(wait_for(lambda: p.eval("getComputedStyle(document.querySelector('#card button[data-act=track]')).display") == "none", 3),
               "%s: no Track button on the card" % lang)
            # off -> the dialog
            click_el(p, SW % "tracking")
            ok(wait_for(lambda: dialog_open(p), 2), "%s: OFF clicked: the dialog" % lang)
            ok(p.eval("document.activeElement === document.querySelector('#confirm button.no')"), "%s: Cancel has the focus" % lang)
            ok(p.eval("document.querySelector('#confirm button.yes').disabled"), "%s: 'Switch on' greyed at first" % lang)
            click_el(p, "#confirm button.yes")
            time.sleep(0.2)
            ok(C.status()["switches"]["tracking"] is False, "%s: a click on it straight away does nothing" % lang)
            time.sleep(0.6)
            p.shot(os.path.join(OUT, "switches_%s_dialog_tracking.png" % lang))
            dtext = p.eval("document.getElementById('confirm').innerText")
            ok(("Track this star into the fibre" in dtext and "emergency stop" in dtext) if lang == "en" else
               ("跟踪这颗星，导入光纤" in dtext and "急停" in dtext), "%s: it says what it lets the robots do: %s" % (lang, dtext.splitlines()[0]))
            key(p, "Escape", "Escape", 27)
            time.sleep(0.3)
            ok(not dialog_open(p) and C.status()["switches"]["tracking"] is False, "%s: Esc: closed, still off" % lang)
            click_el(p, SW % "tracking")
            wait_for(lambda: dialog_open(p), 2)
            key(p, "Enter", "Enter", 13, "\r")
            time.sleep(0.3)
            ok(not dialog_open(p) and C.status()["switches"]["tracking"] is False, "%s: Enter (Cancel has the focus): closed, still off" % lang)
            click_el(p, SW % "tracking")
            wait_for(lambda: dialog_open(p), 2)
            p.click(20, 20)                      # beside the box
            time.sleep(0.3)
            ok(not dialog_open(p) and C.status()["switches"]["tracking"] is False, "%s: a click beside it: closed, still off" % lang)
            click_el(p, SW % "tracking")
            wait_for(lambda: dialog_open(p), 2)
            time.sleep(0.8)
            click_el(p, "#confirm button.yes")
            ok(wait_for(lambda: C.status()["switches"]["tracking"] is True and sw_on(p, "tracking") is True, 4) and not dialog_open(p),
               "%s: 'Switch on': on" % lang)
            on_text = "Tracking from this window is on" if lang == "en" else "可以从这个窗口跟踪"
            ok(wait_for(lambda: on_text in p.eval("document.querySelector('#card').innerText"), 6),
               "%s: the card's check says '%s' again" % (lang, on_text))
            # the jog
            click_el(p, SW % "jog")
            ok(wait_for(lambda: C.status()["switches"]["jog"] is False, 4), "%s: jog off with one click" % lang)
            want = "The jog switch is off (above)" if lang == "en" else "点动开关关着（在上面打开）"
            ok(wait_for(lambda: p.eval("[...document.querySelectorAll('#motion button[data-jog]')].every(b => b.disabled)") and
                        p.eval("document.querySelector('#motion .note').textContent") == want, 4),
               "%s: the jog buttons greyed out: '%s'" % (lang, want))
            p.shot(os.path.join(OUT, "switches_%s_jog_off.png" % lang))
            click_el(p, SW % "jog")
            wait_for(lambda: dialog_open(p), 2)
            time.sleep(0.8)
            dtext = p.eval("document.getElementById('confirm').innerText")
            ok("Sinistra" in dtext and "5 mm/s" in dtext, "%s: the jog's dialog names Sinistra and its speed" % lang)
            p.shot(os.path.join(OUT, "switches_%s_dialog_jog.png" % lang))
            click_el(p, "#confirm button.yes")
            ok(wait_for(lambda: C.status()["switches"]["jog"] is True and
                        not p.eval("[...document.querySelectorAll('#motion button[data-jog]')].some(b => b.disabled)"), 5),
               "%s: on again: the jog buttons can be pressed" % lang)
            errs = [c for c in p.console if c.startswith("EXCEPTION")]
            ok(not errs, "%s: no errors in the page %s" % (lang, errs[:2]))
            p.__exit__(None, None, None)
            pages.remove(p)
    finally:
        for p in pages:
            p.__exit__(None, None, None)
        for o in others:
            o.kill()
        C.kill()
        st.kill()
        P.stop() if hasattr(P, "stop") else None
        W.stop() if hasattr(W, "stop") else None
    print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
