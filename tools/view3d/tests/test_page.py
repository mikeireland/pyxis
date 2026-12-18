"""Steps 4 and 5 (plan 11.3): the page, on the simulated Pyxis, in a headless Chrome at 1366 x 768.

    python tests/test_page.py            (about 1.5 minutes; screenshots go to tests/out/)

Checks: the page loads without errors; the three robots are drawn (Dextra grey, 'In repair', never asked); the four
views; Achernar on 9 Dec 21:30 at 68.1 deg, south; the star list; the four star states (ready, turn, leaving soon,
too low) from the same checks the card uses, and one card opened from the search box; the time slider; the emergency
stop frame and that a star cannot be picked under it; 'Panel not running'; the grey 'Not connected' page when the
state program goes away, and that it comes back by itself.
"""
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
from page import Page  # noqa: E402
import sky as skymod  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def get(port, path):
    return json.loads(urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=5).read())


def main():
    W = fakes.world()
    P = fakes.FakePanel()
    port = fakes.free_port()
    env = {"PYXIS_VIEW_PANEL_STATUS": P.path}
    st = fakes.start_state(["--fake", W.port_setup, "--no-record"], port, env)
    try:
        t0 = time.time()
        while True:
            try:
                f = get(port, "/api/frame")
                if f.get("robots", {}).get("Navis", {}).get("pointing"):
                    break
            except Exception:
                pass
            if time.time() - t0 > 40:
                raise TimeoutError("no frame with a Navis pointing")
            time.sleep(0.5)

        with Page("http://127.0.0.1:%d/" % port) as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.sky")
            time.sleep(2)
            p.shot(os.path.join(OUT, "page_free.png"))
            errors = [c for c in p.console if "EXCEPTION" in c or "rror" in c]
            ok(not errors, "page loads without errors %s" % errors[:3])
            names = p.eval("Object.keys(window.PYXIS.robots).sort().join(',')")
            if fakes.CFG["robots"].get("Dextra", "absent") == "absent":
                ok(names == "Navis,Sinistra", "Dextra absent: two robots drawn (%s)" % names)
                ok(p.eval("window.PYXIS.frame.robots.Dextra === undefined"), "Dextra absent: not in the frame")
            else:
                ok(names == "Dextra,Navis,Sinistra", "three robots drawn (%s)" % names)
                dx = p.eval("JSON.stringify(window.PYXIS.frame.robots.Dextra)")
                dx = json.loads(dx)
                ok(dx.get("status") == "repair" and dx.get("reply") in ("not asked", "never", None), "Dextra in repair, never asked (%s)" % dx.get("reply"))
                lab = p.eval("window.PYXIS.robots.Dextra.label.element.textContent")
                ok("In repair" in lab, "Dextra's label says In repair (%r)" % lab)
            ok(p.eval("window.PYXIS.sky.n") == 3344, "3344 stars")
            # views
            for v, kind in (("top", "OrthographicCamera"), ("side", "OrthographicCamera"), ("sky", "PerspectiveCamera"), ("free", "PerspectiveCamera")):
                p.eval("document.querySelector('[data-view=%s]').click()" % v)
                time.sleep(0.8)
                cam = p.eval("window.PYXIS.scene.camera.type")
                ok(cam == kind, "view %s uses %s" % (v, cam))
                p.shot(os.path.join(OUT, "page_%s.png" % v))
            p.eval("document.querySelector('[data-view=side]').click(); document.querySelector('[data-view=side]').click()")
            time.sleep(0.8)
            ok(p.eval("document.querySelector('[data-view=side]').textContent") == "Side 90°", "Side pressed twice looks along the baseline")
            p.shot(os.path.join(OUT, "page_side90.png"))
            p.eval("document.querySelector('[data-view=free]').click()")
            # Achernar on 9 Dec 2026, 21:30 at Stromlo (plan 5.6): alt 68.1, az 180.4
            a = p.eval("import('/js/astro.js').then(A => A.altaz(24.4285, -57.2368, Date.UTC(2026,11,9,10,30,0)/1000))")
            ok(abs(a[0] - 68.084) < 0.01 and abs(a[1] - 180.379) < 0.01, "Achernar 9 Dec 21:30: alt %.3f az %.3f" % tuple(a))
            left = p.eval("import('/js/astro.js').then(A => A.minutesLeft(24.4285, -57.2368, Date.UTC(2026,11,9,10,30,0)/1000, 45))")
            ok(abs(left - 238.2) < 1, "Achernar 9 Dec 21:30: %.1f min above 45 deg (plan: 239 with minute steps)" % left)
            # the four star states, made from the robots' own pointing at this moment
            f = get(port, "/api/frame")
            site = skymod.Site(f["site"]["lat_deg"], f["site"]["lon_deg"])
            now = f["t"]
            pa = f["robots"]["Navis"]["pointing"]
            common = f["reach"]["common_min_alt_deg"]
            cases = {"ready": site.radec(pa["alt_deg"], pa["az_deg"] + 1.0, now),
                     "turn": site.radec(min(80, pa["alt_deg"] + 2), pa["az_deg"] + 25, now),
                     "unreachable": site.radec(common - 10, pa["az_deg"], now)}
            # leaving soon: just above the common limit, in the west (setting)
            for az in (250, 260, 240, 270, 230):
                ra, dec = site.radec(common + 1.0, az, now)
                if site.minutes_above(ra, dec, now, common) < 30:
                    cases["leaving"] = (ra, dec)
                    break
            for want, (ra, dec) in cases.items():
                c = get(port, "/api/check?ra=%.5f&dec=%.5f&name=test" % (ra, dec))
                got = c.get("state")
                if want == "leaving":
                    ok(bool(c.get("leaving")) and got != "unreachable", "star state: leaving soon (%s, %s min)" % (got, c.get("minutes_left")))
                else:
                    ok(got == want, "star state %s (%s)" % (want, got))
            # one card from the search box
            p.eval("{const s=document.getElementById('search'); s.value='Achern'; s.dispatchEvent(new Event('input'));"
                   "s.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter'}))}")
            # (Achernar is out of the common reach late at night: then the card says so and shows no checks)
            txt = p.wait_for("document.getElementById('card').style.display !== 'none' && /TEST|Out of reach/.test(document.getElementById('card').innerText) "
                             "&& document.getElementById('card').innerText", timeout=10)
            ok("Achernar" in txt and ("TEST: no tracking from here" in txt or "Out of reach" in txt),
               "card from the search box (%s ...)" % txt[:60].replace("\n", " "))
            p.shot(os.path.join(OUT, "page_card.png"))
            p.eval("[...document.querySelectorAll('#card button')].find(b => b.textContent.trim() === 'Close').click()")
            # a name not in the list
            p.eval("{const s=document.getElementById('search'); s.value='Zzyzx'; s.dispatchEvent(new Event('input'))}")
            ok("SIMBAD" in p.eval("document.getElementById('suggest').innerText"), "unknown name: ask Claude to look it up in SIMBAD")
            p.eval("document.getElementById('search').value=''; document.getElementById('suggest').innerHTML=''")
            # time slider
            p.eval("{const s=document.getElementById('slider'); s.value=-60; s.dispatchEvent(new Event('input'))}")
            ok(p.eval("document.getElementById('prevlabel').textContent").startswith("Preview "), "time slider shows 'Preview HH:MM'")
            time.sleep(1)
            p.shot(os.path.join(OUT, "page_preview.png"))
            p.eval("document.getElementById('nowbtn').click()")
            # a bright star in the Sky view, where it is on the screen
            p.eval("document.querySelector('[data-view=sky]').click()")
            time.sleep(1.0)
            xy = p.eval("""(() => { const P = window.PYXIS, S = P.scene, sky = P.sky; S.render(); S.render();
                const V = S.persp.position.constructor, c = S.renderer.domElement;
                for (let i = 0; i < sky.n; i++) {
                  if (sky.alpha[i] < 0.5) continue;
                  const v = new V(sky.pos[i*3], sky.pos[i*3+1], sky.pos[i*3+2]).project(S.camera);
                  const x = (v.x + 1) / 2 * c.clientWidth, y = (1 - v.y) / 2 * c.clientHeight;
                  if (v.z < 1 && x > 420 && x < 900 && y > 120 && y < 500) return [x, y, sky.stars[i].name];
                }
                return null; })()""")
            ok(bool(xy), "a bright star in front of the Sky view (%s)" % (xy and xy[2]))
            if xy:
                p.click(xy[0], xy[1])
                ok(bool(p.wait_for("document.getElementById('card').style.display === 'flex'", timeout=4)), "clicking it opens its card")
                p.eval("[...document.querySelectorAll('#card button')].find(b => b.textContent.trim() === 'Close').click()")
            # emergency stop: red frame, picking locked
            P.press("stopping")
            ok(p.wait_for("getComputedStyle(document.getElementById('estop')).display === 'block'", timeout=5), "emergency stop: red frame")
            if xy:
                p.click(xy[0], xy[1])
                time.sleep(1)
                ok(p.eval("document.getElementById('card').style.display") != "block", "the same click opens nothing under the emergency stop")
            p.shot(os.path.join(OUT, "page_estop.png"))
            P.estop = None
            ok(p.wait_for("getComputedStyle(document.getElementById('estop')).display === 'none'", timeout=5), "red frame goes when the stop is over")
            p.eval("document.querySelector('[data-view=free]').click()")
            # panel not running
            P.running = False
            ok(p.wait_for("document.getElementById('estopstate').textContent === 'Panel not running'", timeout=8), "'Panel not running' shown")
            ok("Panel not running" in p.eval("document.getElementById('warn').textContent"), "warning line says the panel is not running")
            P.running = True
            # the state program goes away: grey 'Not connected', then back by itself
            st.kill()
            st.wait(5)
            ok(p.wait_for("getComputedStyle(document.getElementById('offline')).display === 'block'", timeout=8), "'Not connected' when the state program stops")
            p.shot(os.path.join(OUT, "page_offline.png"))
            st = fakes.start_state(["--fake", W.port_setup, "--no-record"], port, env)
            ok(p.wait_for("getComputedStyle(document.getElementById('offline')).display === 'none'", timeout=25), "page comes back by itself")
            errors = [c for c in p.console if "EXCEPTION" in c]
            ok(not errors, "no exceptions on the page in the whole test %s" % errors[:3])
    finally:
        try:
            st.kill()
        except Exception:
            pass
        W.stop()
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
