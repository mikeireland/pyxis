"""Plan 12.3: the 3-D picture draws at least 30 frames a second, on the built-in graphics (Intel) and on the graphics
card (NVIDIA), in every view, with the simulated robots moving. Chrome runs headless but draws on the real graphics
(not in software as the page tests do).

    python tests/test_fps.py          (about 2 minutes)
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
from page import Page  # noqa: E402

fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


RENDERER = ("(() => { const g = window.PYXIS.scene.renderer.getContext(); const e = g.getExtension('WEBGL_debug_renderer_info'); "
            "return e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : '?'; })()")
FPS = ("new Promise(r => { let n = 0; const t0 = performance.now(); function f() { n++; "
       "if (performance.now() - t0 < 4000) requestAnimationFrame(f); else r(n * 1000 / (performance.now() - t0)); } "
       "requestAnimationFrame(f); })")


def main():
    W = fakes.world()
    fakes.add_pictures(W, cache=True)
    P = fakes.FakePanel()
    port = fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record"], port, {"PYXIS_VIEW_PANEL_STATUS": P.path})
    try:
        t0 = time.time()
        while time.time() - t0 < 40:
            f = fakes.frame(port)
            if f["robots"]["Navis"].get("pointing") and f["robots"]["Sinistra"].get("pointing"):
                break
            time.sleep(0.5)
        for n in ("Navis", "Sinistra"):                 # something moving
            W.ask(W.rc[n].port, "RC.start")
            W.ask(W.rc[n].port, "RC.translate 1,0,0,0,0,0,300,0")
        for label, extra in (("built-in graphics", []), ("graphics card", ["--force_high_performance_gpu"])):
            with Page("http://127.0.0.1:%d/" % port, gpu=True, extra=extra) as p:
                p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.scene")
                time.sleep(3)
                r = p.eval(RENDERER)
                print("  %s: %s" % (label, r))
                for view in ("free", "top", "side", "side", "sky"):     # side twice: along the star, then along the baseline
                    p.eval("document.querySelector('#controls button[data-view=%s]').click()" % view)
                    time.sleep(1)
                    fps = p.eval(FPS)
                    ok(fps >= 30, "%s, %s view: %.0f frames a second" % (label, view, fps))
                errors = [c for c in p.console if "EXCEPTION" in c]
                ok(not errors, "%s: no errors on the page %s" % (label, errors[:2]))
        for n in ("Navis", "Sinistra"):
            W.ask(W.rc[n].port, "RC.stop")
    finally:
        st.kill()
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
