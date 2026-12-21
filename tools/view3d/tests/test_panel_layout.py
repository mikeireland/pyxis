"""Where the Robots panel goes (2026-12-21: on the control PC it lay over the view buttons at the top left, cut off,
and could not be moved), on the simulated Pyxis with a command program, in headless Chrome at several window sizes.

    python tests/test_panel_layout.py        (about 2 minutes)

  sizes    1920 x 1080, 1366 x 768, 1366 x 697 (the laptop maximised, 21 December: the panel lay 42 px over the
           top left one), 1366 x 650, 1280 x 600, 1100 x 520: the panel never over the top left panel, inside the window, Stop all on the screen; where it
           does not fit, it scrolls down to the jog buttons; clear of the camera strip (that moves to its right when the
           panel needs the room down to the bottom); in
           English and Chinese (the longest texts)
  drag     its title line drags it (real mouse events); kept after the page is opened again; kept inside the window
           when the window gets smaller; a double click puts it back under the top left panel
  names    the star name list open: the panel does not jump
Pictures in tests/out/layout_*.png.
"""
import os
import secrets
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
from page import Page  # noqa: E402
from test_jog_command import Cmd  # noqa: E402
from test_motion_panel import start_cams  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
fails = []


def ok(cond, what):
    print("%s  %s  %s" % (time.strftime("%H:%M:%S"), "PASS" if cond else "FAIL", what), flush=True)
    if not cond:
        fails.append(what)


def rect(p, sel):
    return p.eval("(()=>{const e=document.querySelector(%r); if (!e || getComputedStyle(e).display === 'none') return null; "
                  "const r=e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]})()" % sel)


def overlap(a, b):
    return bool(a and b and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])


def inside(a, w, h):
    return a and a[0] >= 0 and a[1] >= 0 and a[2] <= w + 0.5 and a[3] <= h + 0.5


def drag(p, x0, y0, x1, y1, steps=8):
    p.call("Input.dispatchMouseEvent", type="mouseMoved", x=x0, y=y0)
    p.call("Input.dispatchMouseEvent", type="mousePressed", x=x0, y=y0, button="left", clickCount=1)
    for i in range(1, steps + 1):
        p.call("Input.dispatchMouseEvent", type="mouseMoved", x=x0 + (x1 - x0) * i / steps, y=y0 + (y1 - y0) * i / steps, button="left")
    p.call("Input.dispatchMouseEvent", type="mouseReleased", x=x1, y=y1, button="left", clickCount=1)


def size(p, w, h):
    p.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
    p.width, p.height = w, h
    time.sleep(0.8)


def ready(p):
    p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.picker.cmd && "
               "getComputedStyle(document.getElementById('motion')).display !== 'none'", timeout=40)
    time.sleep(0.6)


def look(p, what, w, h, lang):
    ok(p.eval("window.innerWidth") == w and p.eval("window.innerHeight") == h, "%s %dx%d: the window is that size" % (lang, w, h))
    m, c, cams = rect(p, "#motion"), rect(p, "#controls"), rect(p, "#cams")
    stop = rect(p, "#motion button[data-act=stopall]")
    ok(inside(m, w, h) and not overlap(m, c), "%s %dx%d: inside the window, not over the top left panel (%s; top left panel %s)" % (
        lang, w, h, [round(v) for v in m or []], [round(v) for v in c or []]))
    ok(stop and stop[1] >= m[1] and stop[3] <= m[3] and inside(stop, w, h), "%s %dx%d: Stop all on the screen" % (lang, w, h))
    need, have = p.eval("document.getElementById('motion').scrollHeight"), p.eval("document.getElementById('motion').clientHeight")
    if need > have + 1:
        ok(p.eval("getComputedStyle(document.getElementById('motion')).overflowY") == "auto", "%s %dx%d: too low for all of it: it scrolls" % (lang, w, h))
        p.eval("document.getElementById('motion').scrollTop = 1e6; 1")
        time.sleep(0.2)
        z = rect(p, "#motion button[data-jog][data-axis=z][data-dir='1']")
        m2 = rect(p, "#motion")
        ok(z and z[3] <= m2[3] + 0.5 and z[1] >= m2[1], "%s %dx%d: scrolled down, the Z buttons can be reached" % (lang, w, h))
        p.eval("document.getElementById('motion').scrollTop = 0; 1")
    else:
        ok(True, "%s %dx%d: all of it shown (%d px)" % (lang, w, h, need))
    ok(not overlap(m, cams), "%s %dx%d: clear of the camera strip (%s), above it or beside it" % (lang, w, h, [round(v) for v in cams or []]))
    pl = rect(p, "#plots")
    ok(not overlap(cams, pl), "%s %dx%d: the camera strip clear of the plots" % (lang, w, h))
    p.shot(os.path.join(OUT, "layout_%s_%dx%d_%s.png" % (what, w, h, lang)))


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    fakes.add_pictures(W, real_sizes=False, cache=True)
    token = secrets.token_hex(16)
    sport, cport, kport = fakes.free_port(), fakes.free_port(), fakes.free_port()
    cams = start_cams(W, kport, sport)         # the camera strip as on the control PC, with its pictures
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport), "--cams-port", str(kport)], sport,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    C = Cmd(W, sport, P.path, port=cport, token=token, name="layout")
    url = "http://127.0.0.1:%d/" % sport
    try:
        for lang in ("en", "zh"):
            with Page(url, lang=lang, width=1366, height=768) as p:
                ready(p)
                for w, h in ((1920, 1080), (1366, 768), (1366, 697), (1366, 650), (1280, 600), (1100, 520)):
                    size(p, w, h)
                    look(p, "auto", w, h, lang)
                errs = [c for c in p.console if c.startswith("EXCEPTION")]
                ok(not errs, "%s: no errors in the page %s" % (lang, errs[:2]))

        with Page(url, lang="en", width=1366, height=768) as p:
            ready(p)
            m0 = rect(p, "#motion")
            hd = rect(p, "#motion .hrow.head")
            x0, y0 = hd[0] + 20, (hd[1] + hd[3]) / 2
            drag(p, x0, y0, x0 + 500, y0 - 120)
            time.sleep(0.4)
            m1 = rect(p, "#motion")
            ok(m1 and abs(m1[0] - (m0[0] + 500)) < 3 and abs(m1[1] - (m0[1] - 120)) < 3, "dragged by its title line: %s -> %s" % (
                [round(v) for v in m0], [round(v) for v in m1]))
            ok(p.eval("!!localStorage.getItem('pyxis.robotsPanel')"), "its place is kept in the browser")
            sw = rect(p, "#motion button[data-sw=tracking]")
            drag(p, (sw[0] + sw[2]) / 2, (sw[1] + sw[3]) / 2, (sw[0] + sw[2]) / 2 + 200, (sw[1] + sw[3]) / 2 + 50)
            time.sleep(0.4)
            ok(rect(p, "#motion") == m1, "a drag that starts on the switch does not move it")
            p.goto(url + "?lang=en")
            ready(p)
            m2 = rect(p, "#motion")
            ok(m2 and abs(m2[0] - m1[0]) < 3 and abs(m2[1] - m1[1]) < 3, "the page opened again: where it was put %s" % [round(v) for v in m2])
            drag(p, m2[0] + 30, m2[1] + 10, 3000, 3000)
            time.sleep(0.4)
            m3 = rect(p, "#motion")
            ok(inside(m3, 1366, 768) and rect(p, "#motion button[data-act=stopall]")[1] < 768, "dragged past the corner: kept inside the window %s" % [round(v) for v in m3])
            size(p, 1000, 560)
            m4 = rect(p, "#motion")
            ok(m4 and m4[2] <= 1000.5 and m4[1] < 560 - 40, "the window made smaller: still in it %s" % [round(v) for v in m4])
            size(p, 1366, 768)
            hd = rect(p, "#motion .hrow.head")
            x, y = hd[0] + 20, (hd[1] + hd[3]) / 2
            p.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
            p.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
            p.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=2)
            p.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=2)
            time.sleep(0.4)
            m5 = rect(p, "#motion")
            ok(m5 and abs(m5[0] - m0[0]) < 3 and abs(m5[1] - m0[1]) < 3 and not p.eval("!!localStorage.getItem('pyxis.robotsPanel')"),
               "a double click: back under the top left panel %s" % [round(v) for v in m5])
            # the star name list open: no jump
            p.eval("(() => { const s = document.getElementById('search'); s.focus(); s.value = 'a'; s.dispatchEvent(new Event('input')); return 1; })()")
            time.sleep(0.6)
            sug = p.eval("document.getElementById('controls').classList.contains('suggesting')")
            m6 = rect(p, "#motion")
            ok(sug and m6 == m5, "the star name list open (%s): the panel stays where it was" % sug)
            p.eval("(() => { const s = document.getElementById('search'); s.value = ''; s.dispatchEvent(new Event('input')); s.blur(); return 1; })()")
            p.shot(os.path.join(OUT, "layout_after_drag.png"))
    finally:
        C.kill()
        st.kill()
        cams.kill()
    print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
