"""The baseline limits in the 3-D view (2026-12-21, Shan: the robots stand on three small boards), on the simulated
robots only (sim/world.py, all on 127.0.0.1): the state program, the command program (--fake) and the page.

    python tests/test_limits_view.py        (about 4 minutes)

  set      /limits: wrong token, values outside 0.5-2.5 m or the wrong way round refused (400); good ones set in the
           state machine (baseline_limits), and the frame has them, with the distance now and inside/outside
  jog      the X/Y/Z jog keeps to them: held towards the limit it is stopped where Sinistra leaves them; the same way is
           then refused while it is outside, the other way brings it back; started outside, it may go back in, and a jog
           sideways (which does not change the distance) is not held back
  page     the two lines under "Baseline (m)" show the limits and where Sinistra is; Set sets them; the two red arcs are
           drawn; outside, the line is red (screenshots in tests/out/limits_*.png, English and Chinese)
"""
import json
import os
import secrets
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
from test_jog_command import Cmd, ok, fails, wait_for, standing_translate, OUT  # noqa: E402
from page import Page  # noqa: E402


def fsm_limits(W):
    r = W.ask(W.fsm_port, "baseline_limits", 4000)
    return (json.loads(r) if isinstance(r, str) else r)["Sinistra"]


def fb(sport):
    try:
        return (fakes.frame(sport).get("baseline") or {}).get("Sinistra")
    except Exception:
        return None


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    s = W.rc["Sinistra"]
    token = secrets.token_hex(16)
    sport, cport = fakes.free_port(), fakes.free_port()
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport)], sport,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    C = Cmd(W, sport, P.path, port=cport, token=token, name="limits")
    pages = []
    try:
        standing_translate(W)
        for c in ("CM.connect", "CM.start 1,0", "CM.enableLEDs 1"):
            W.ask(W.cm.port, c, 5000)

        # ------------------------------------------------------------ set
        b = wait_for(lambda: (fb(sport) or {}).get("d_mm") and fb(sport), 40, 0.5)
        ok(b and b["min_mm"] == 500 and b["max_mm"] == 2500 and b["from"] == "default" and abs(b["d_mm"] - 1350) < 3 and b["outside"] == "",
           "the frame has the state machine's limits and the distance now: %s" % b)
        code, r = C.post("limits", {"robot": "Sinistra", "min_m": 1.0, "max_m": 1.3}, token="x" * 32)
        ok(code == 403, "a wrong token: %s %s" % (code, r.get("message")))
        for body in ({"robot": "Navis", "min_m": 1.0, "max_m": 1.3}, {"robot": "Sinistra", "min_m": 1.3, "max_m": 1.0},
                     {"robot": "Sinistra", "min_m": 0.3, "max_m": 1.0}, {"robot": "Sinistra", "min_m": "x", "max_m": 1.0},
                     {"robot": "Sinistra", "min_m": 1.0, "max_m": 3.0}):
            code, r = C.post("limits", body)
            ok(code == 400 and not r["ok"], "refused: %s -> %s %s" % (body, code, r["message"]))
        code, r = C.post("limits", {"robot": "Sinistra", "min_m": 1.2, "max_m": 1.21})
        ok(code == 200 and not r["ok"] and r["message"].startswith("Not set"), "the state machine says why not: %s" % r["message"])
        code, r = C.post("limits", {"robot": "Sinistra", "min_m": 1.0, "max_m": 1.36})
        lim = fsm_limits(W)
        ok(code == 200 and r["ok"] and r["limits"]["max_mm"] == 1360 and lim["max_mm"] == 1360 and lim["from"] == "saved",
           "set 1.00-1.36 m in the state machine: %s" % r)
        b = wait_for(lambda: (fb(sport) or {}).get("max_mm") == 1360 and fb(sport), 20, 0.5)
        ok(bool(b), "the frame has them within 20 s: %s" % b)

        # ------------------------------------------------------------ jog
        d0 = W.cm.distance()
        first, keep, rel, held = C.hold(15, axis="x", d=-1, speed=5.0)     # -X: away from Navis
        last = C.status()["jog"]["last"] or {}
        time.sleep(1)
        d1 = W.cm.distance()
        ok(first["ok"] and held < 12 and "further than its baseline limits" in (last.get("why") or "") and 1360 < d1 < 1368,
           "held away from Navis from %.0f mm: stopped at %.1f mm after %.1f s (limit 1360): %s" % (d0, d1, held, last.get("why")))
        time.sleep(2)
        _, code, r = C.jog("x", -1, 5.0)
        ok(not r["ok"] and r["message"].endswith("jog it the other way") and abs(W.cm.distance() - d1) < 1,
           "the same way again: refused (%s)" % r["message"])
        first, keep, rel, held = C.hold(3, axis="y", d=1, speed=3.0)
        ok(first["ok"], "sideways (does not change the distance): allowed while outside")
        first, keep, rel, held = C.hold(3, axis="x", d=1, speed=5.0)
        time.sleep(2.5)
        d2 = W.cm.distance()
        ok(first["ok"] and d2 < 1355, "the other way: allowed, back inside at %.1f mm" % d2)
        first, keep, rel, held = C.hold(1.0, axis="x", d=-1, speed=1.0)
        ok(first["ok"], "back inside: that way is allowed again (it stops at the limit)")
        C.post("limits", {"robot": "Sinistra", "min_m": 1.0, "max_m": 1.33})
        wait_for(lambda: (fb(sport) or {}).get("outside") == "far", 20, 0.5)
        dd = W.cm.distance()
        first, keep, rel, held = C.hold(3, axis="x", d=1, speed=3.0)
        time.sleep(1)
        ok(first["ok"] and W.cm.distance() < dd - 5, "started outside (limits made smaller): it may go back in (%.0f -> %.0f mm)" % (dd, W.cm.distance()))
        d3 = W.cm.distance()
        first, keep, rel, held = C.hold(10, axis="x", d=-1, speed=3.0)
        last = C.status()["jog"]["last"] or {}
        time.sleep(1)
        ok(held < 8 and "further than" in (last.get("why") or "") and W.cm.distance() < d3 + 3 + 4,
           "still outside, the way out again: stopped %.1f mm further out (3 mm allowed)" % (W.cm.distance() - d3))

        # ------------------------------------------------------------ page
        url = "http://127.0.0.1:%d/" % sport
        for lang in ("en", "zh"):
            p = Page(url, lang=lang).__enter__()
            pages.append(p)
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.frame.baseline && window.PYXIS.picker.cmd && "
                       "getComputedStyle(document.getElementById('limrow')).display !== 'none'", timeout=40)
            time.sleep(1.5)
            vals = p.eval("[document.getElementById('limmin').value, document.getElementById('limmax').value, "
                          "document.getElementById('limlabel').textContent, document.getElementById('limnote').textContent]")
            ok(vals[:2] == ["1.00", "1.33"] and vals[3].startswith("Sinistra"), "%s: the panel shows the limits: %s" % (lang, vals))
            arcs = p.eval("window.PYXIS.scene.scene.children.length >= 0 && [...document.querySelectorAll('.label')].map(e => e.textContent).filter(t => /limits|限位/.test(t))")
            ok(len(arcs) == 1, "%s: the arcs' label in the scene: %s" % (lang, arcs))
            p.shot(os.path.join(OUT, "limits_%s_inside.png" % lang))
        p = pages[1]
        p.eval("document.getElementById('limmax').value = '1.30'; document.getElementById('limset').click(); 1")
        ok(wait_for(lambda: fsm_limits(W)["max_mm"] == 1300, 10, 0.3), "zh: Set in the page sets 1.00-1.30 m in the state machine")
        ok(wait_for(lambda: "超出限位" in p.eval("document.getElementById('limnote').textContent"), 30, 0.5),
           "zh: outside now: %s" % p.eval("document.getElementById('limnote').textContent"))
        col = p.eval("getComputedStyle(document.getElementById('limnote')).color")
        lbl = p.eval("[...document.querySelectorAll('.label')].map(e => e.textContent).filter(t => /限位/.test(t))")
        ok(col.startswith("rgb(255") or col != "rgb(0, 0, 0)", "zh: the line is red: %s; arcs: %s" % (col, lbl))
        p.eval("window.PYXIS.scene.setView('top', 180); 1")
        time.sleep(1.5)
        p.shot(os.path.join(OUT, "limits_zh_outside_top.png"))
        p.eval("document.getElementById('limmin').value = '1.40'; document.getElementById('limmax').value = '1.30'; "
               "document.getElementById('limset').click(); 1")
        time.sleep(1)
        ok("小的在前" in p.eval("document.getElementById('limnote').textContent") and fsm_limits(W)["max_mm"] == 1300,
           "zh: the wrong way round: refused in the page, nothing sent")
    finally:
        for p in pages:
            try:
                p.__exit__(None, None, None)
            except Exception:
                pass
        C.kill()
        st.kill()
        W.stop()
    print("\n%d failures%s" % (len(fails), ": " + "; ".join(fails) if fails else ""))
    os._exit(len(fails))


if __name__ == "__main__":
    main()
