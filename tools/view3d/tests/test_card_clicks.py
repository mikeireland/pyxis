"""The card's buttons take every press (the review of 2026-12-18: 14 of 40 at 0.1 s, none at 0.25 s), with real mouse
events, while the page redraws five times a second; the buttons are in sight on a 1366 x 768 screen without scrolling;
the run bar's Stop is on the screen while a run goes on, card open or not. Simulated Pyxis, no command program needed:
the card's click handler is replaced by a counter.

    python tests/test_card_clicks.py      (about 1 minute)
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
from page import Page  # noqa: E402

fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def presses(p, sel, n=40):
    out = {}
    for hold in (0.0, 0.1, 0.15, 0.25):
        p.eval("window.__h = []; 1")
        for i in range(n):
            x, y = p.eval("(()=>{const r=document.querySelector(%r).getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()" % sel)
            for t in ("mouseMoved", "mousePressed"):
                p.call("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
            time.sleep(hold)
            p.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
            time.sleep(0.07 + 0.013 * (i % 9))
        out[hold] = p.eval("window.__h.length")
    return out


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    port, cport = fakes.free_port(), fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport)], port,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": "y" * 32})
    try:
        t0 = time.time()
        while time.time() - t0 < 40:
            f = fakes.frame(port)
            if f["robots"]["Navis"].get("pointing") and f["robots"]["Sinistra"].get("pointing"):
                break
            time.sleep(0.5)
        ra, dec = W.star
        with Page("http://127.0.0.1:%d/" % port) as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.picker")
            p.eval("window.__h = []; window.PYXIS.picker.click = e => { const b = e.target.closest && e.target.closest('button[data-act]'); "
                   "if (b) window.__h.push(b.dataset.act); }; 1")
            p.eval("window.PYXIS.picker.open({ra: %.6f, dec: %.6f, name: 'Test star', mag: 1.0}); 1" % (ra, dec))
            p.wait_for("window.PYXIS.picker.card && document.getElementById('card').innerText.includes('Altitude')", timeout=20)
            time.sleep(1)
            # in sight without scrolling (the window is 1366 x 768)
            for sel in ("#card button[data-act=close]",):
                bottom = p.eval("document.querySelector(%r).getBoundingClientRect().bottom" % sel)
                ok(0 < bottom <= 768, "%s in sight: bottom at %.0f px of 768" % (sel, bottom))
            # the text scrolls on its own and keeps its place through the redraws
            p.eval("document.querySelector('#card .info').scrollTop = 9999; 1")
            top0 = p.eval("document.querySelector('#card .info').scrollTop")
            time.sleep(1.5)
            top1 = p.eval("document.querySelector('#card .info').scrollTop")
            ok(top1 == top0, "the card's text keeps its scroll through 1.5 s of redraws (%s -> %s)" % (top0, top1))
            res = presses(p, "#card button[data-act=close]")
            ok(all(v == 40 for v in res.values()), "Close: presses that reached the button at 0 / 100 / 150 / 250 ms: %s of 40" % list(res.values()))
            # a run going on: the card's Stop and the run bar's Stop
            p.eval("window.PYXIS.picker.pollCommand = async () => {}; 1")      # no command program here: a run is made up
            p.eval("window.PYXIS.picker.cmd = {running: true, preparing: null, star: {ra: %.6f, dec: %.6f, name: 'Test star'}, exit: null}; "
                   "window.PYXIS.picker.render(); 1" % (ra, dec))
            time.sleep(0.5)
            ok(p.eval("getComputedStyle(document.querySelector('#card button[data-act=stop]')).display") != "none", "while a run goes on, the card shows Stop")
            res = presses(p, "#card button[data-act=stop]")
            ok(all(v == 40 for v in res.values()), "card's Stop: %s of 40" % list(res.values()))
            p.eval("window.PYXIS.picker.close(); 1")
            time.sleep(0.5)
            vis = p.eval("(()=>{const b=document.querySelector('#runbar button[data-act=stop]'); const r=b.getBoundingClientRect(); "
                         "return getComputedStyle(document.getElementById('runbar')).display !== 'none' && r.bottom <= 768 && r.top >= 0})()")
            ok(vis, "card closed: the run bar's Stop is on the screen")
            res = presses(p, "#runbar button[data-act=stop]")
            ok(all(v == 40 for v in res.values()), "run bar's Stop: %s of 40" % list(res.values()))
            p.shot(os.path.join(HERE, "out", "card_runbar.png"))
            p.eval("window.PYXIS.picker.cmd = {running: false, exit: 0, star: null}; window.PYXIS.picker.render(); 1")
            time.sleep(0.3)
            ok(p.eval("getComputedStyle(document.getElementById('runbar')).display") == "none", "no run: no run bar")
            errors = [c for c in p.console if "EXCEPTION" in c]
            ok(not errors, "no errors on the page %s" % errors[:3])
    finally:
        st.kill()
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
