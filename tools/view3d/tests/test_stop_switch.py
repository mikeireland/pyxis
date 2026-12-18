"""Stop while switching stars, pressed with the mouse in the page (the review of 2026-12-18), simulated robots only.

    python tests/test_stop_switch.py        (about 12 minutes)

Track star A from the command program; when its run has ended (2026-12-18: the whole chain, light in the fibre, the
robots go on tracking), open star B (1.5 deg away) in the page and press its Track
button with the mouse. While the old star is being stopped (the command program is 'preparing'), press Stop with the
mouse: once in the run bar at the bottom, once on the card. Each time:
  - the Stop button is not greyed out while the Track is on its way, and the press gets through
  - /track answers 'Not started: stopped from the window', no new run starts, both robots stop tracking
  - the Track button stays greyed out while either is on its way
"""
import os
import secrets
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
import test_command as tc  # noqa: E402
from page import Page  # noqa: E402
from sky import Site  # noqa: E402

fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def main():
    W = fakes.world()
    P = fakes.FakePanel(W)
    token = secrets.token_hex(16)
    sport, cport = fakes.free_port(), fakes.free_port()
    origin = "http://127.0.0.1:%d" % sport
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport)], sport,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token})
    cmd = tc.start_cmd(W, cport, sport, token, P.path)
    site = Site.from_config(fakes.CFG)
    ra, dec = W.star
    A = {"ra": ra, "dec": dec, "name": "A"}

    def robots():
        f = fakes.frame(sport)
        return {n: (f["robots"][n]["loop_status"], f["robots"][n]["st_status"]) for n in ("Navis", "Sinistra")}

    def track_a():
        for _ in range(60):
            r = tc.post(cport, "track", A, origin, token)
            if r["ok"]:
                break
            time.sleep(1)
        t0 = time.time()
        while tc.post(cport, "status", {}, origin, token)["running"] and time.time() - t0 < 600:
            time.sleep(0.5)
        return r, tc.post(cport, "status", {}, origin, token)["exit"]

    try:
        time.sleep(8)
        with Page(origin + "/") as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.frame.cmd_port", timeout=30)

            def wait(expr, timeout):
                try:
                    return p.wait_for(expr, timeout=timeout, every=0.05)
                except TimeoutError:
                    return None

            def press(sel):
                x, y = p.eval("(()=>{const r=document.querySelector('%s').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()" % sel)
                for ty in ("mouseMoved", "mousePressed", "mouseReleased"):
                    p.call("Input.dispatchMouseEvent", type=ty, x=x, y=y, button="left", clickCount=1)
                    if ty == "mousePressed":
                        time.sleep(0.1)          # a person's press, not an instant one

            for where, sel in (("the run bar", "#runbar button"), ("the card", "#card button[data-act=stop]")):
                print("\n== Stop in %s while switching to B" % where, flush=True)
                r, code = track_a()
                ok(r["ok"] and code == 0, "A tracked (%s, exit %s)" % (r["message"], code))
                alt, az = site.altaz(ra, dec, time.time())
                b = site.radec(alt + 0.3, az + 1.5, time.time())
                p.eval("window.PYXIS.picker.msg=[];window.PYXIS.picker.open({ra:%.6f,dec:%.6f,name:'B',mag:1});1" % b)
                p.wait_for("window.PYXIS.picker.card && window.PYXIS.picker.card.allowed", timeout=60)
                time.sleep(0.8)
                press("#card button[data-act=track]")
                t0 = time.time()
                seen = None
                while time.time() - t0 < 20:
                    q = p.eval("(()=>{const k=window.PYXIS.picker,c=k.cmd||{};return [c.preparing||null,k.starting,k.bTrack.disabled,"
                               "getComputedStyle(document.querySelector('%s')).display,document.querySelector('%s').disabled]})()" % (sel, sel))
                    if q[0] == "stopping the old star":
                        seen = q
                        break
                    time.sleep(0.1)
                ok(seen is not None, "the switch is being prepared ('stopping the old star') after %.1f s" % (time.time() - t0))
                if seen is None:
                    continue
                ok(seen[1] and seen[2], "while the Track is on its way, the Track button is greyed out")
                ok(seen[3] != "none" and not seen[4], "while the Track is on its way, Stop in %s is shown and can be pressed" % where)
                press(sel)
                tp = time.time()
                g = wait("window.PYXIS.picker.stopping", 2)
                ok(bool(g), "the press got through: a Stop is on its way")
                ok(p.eval("window.PYXIS.picker.bTrack.disabled") is True, "while the Stop is on its way, Track stays greyed out")
                done = wait("!window.PYXIS.picker.starting && !window.PYXIS.picker.stopping", 150)
                msg = p.eval("window.PYXIS.picker.msg.join(' ')")
                ok(bool(done) and "Not started: stopped from the window" in msg, "%.1f s later: %r" % (time.time() - tp, msg))
                time.sleep(4)
                s = tc.post(cport, "status", {}, origin, token)
                ok(not s["running"] and s["star"] and s["star"]["name"] == "A", "no new run started (last run: %s)" % (s["star"] or {}).get("name"))
                rb = robots()
                ok(all(v[0] != 4 for v in rb.values()), "both robots stopped tracking: %s" % rb)
                ok(not p.eval("window.PYXIS.picker.bTrack.disabled"), "Track can be pressed again afterwards")
                p.eval("window.PYXIS.picker.close();1")
                time.sleep(2)
            errors = [c for c in p.console if "EXCEPTION" in c]
            ok(not errors, "no errors on the page %s" % errors[:3])
    finally:
        for q in (st, cmd):
            q.kill()
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
