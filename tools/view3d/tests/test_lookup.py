"""A star name that is not in the local list (2026-12-21): looked up in SIMBAD, found again later without the internet,
RA and Dec typed in; the same card, checks and Track button as a star of the list. No network is used: SIMBAD is
stood in for by a file (PYXIS_VIEW_FAKE_SIMBAD), and "no internet" by a server name that does not exist.

    python tests/test_lookup.py           (about 2 minutes; needs node and Chrome)

1. lookup.py by itself: found, found in the local list too, not found, no internet (2 s, not 30), looked up before and
   found again with no internet; servers that answer 404 or hang (each 8 s, all 25 s, below the page's wait), the one
   that answered asked first next time; astroquery's tables (degrees; "01 37 42.8" of older versions; no V magnitude)
2. coords.js (node): the ways RA and Dec can be typed, and what is not taken for coordinates
3. the page on a simulated Pyxis, with the command program: a name looked up and tracked from its card (the robots turn
   to it and the target server gets its name), a name of the local list under another name, a name SIMBAD does not
   know, RA and Dec typed in, a star looked up before in the name list; then a state program with no internet
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import fakes  # noqa: E402
import lookup  # noqa: E402
from model import load_stars  # noqa: E402
from page import Page  # noqa: E402

OUT = os.path.join(HERE, "out")
fails = []


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def fake_file(d):
    path = os.path.join(tempfile.mkdtemp(prefix="pyxis_simbad_"), "simbad.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f)
    return path


SIRIUS = next(s for s in load_stars() if s["name"] == "Sirius")


# ------------------------------------------------------------------ 1. lookup.py
def part_lookup():
    cfg = {"_path": os.path.join(tempfile.mkdtemp(prefix="pyxis_cfg_"), "view3d_config.toml"), "pyxis_repo": "../.."}
    saved = os.path.join(os.path.dirname(cfg["_path"]), "lookups.json")
    os.environ["PYXIS_VIEW_LOOKUPS"] = saved
    os.environ["PYXIS_VIEW_FAKE_SIMBAD"] = fake_file({
        "HD 49798": {"ra": 102.5, "dec": -44.2, "main_id": "HD  49798", "mag": 8.3},
        "alf CMa": {"ra": SIRIUS["ra"] + 0.002, "dec": SIRIUS["dec"], "main_id": "* alf CMa", "mag": -1.46}})
    L = lookup.Lookup(cfg, load_stars(), fake=True)
    r = L.find("  hd   49798 ")
    ok(r["ok"] and r["from"] == "simbad" and r["star"]["name"] == "HD 49798" and abs(r["star"]["ra"] - 102.5) < 1e-9
       and r["star"]["mag"] == 8.3, "found in SIMBAD: %s" % json.dumps(r["star"], ensure_ascii=False)[:150])
    r = L.find("alf CMa")
    ok(r["ok"] and r["from"] == "local" and r["star"]["name"] == "Sirius" and r["star"]["mag"] == SIRIUS["mag"]
       and "* alf CMa" in r["star"]["also"] and r["star"]["looked_up"]["local"],
       "7 arcsec from Sirius of the local list: given back as Sirius (%s)" % ", ".join(r["star"]["also"]))
    r = L.find("No Such Star 1")
    ok(not r["ok"] and r["why"] == "not_found", "not in SIMBAD: %s" % r["why"])
    r = L.find("   ")
    ok(not r["ok"] and r["why"] == "empty", "no name: %s" % r["why"])
    ok(os.path.exists(saved) and len(json.load(open(saved, encoding="utf-8"))) == 2, "the two found are kept in lookups.json")
    ok([s["name"] for s in L.known()] == ["HD 49798"], "the name list gets the one that is not in the local list")

    # no internet: the same file, a SIMBAD stood in for by "offline"
    os.environ["PYXIS_VIEW_FAKE_SIMBAD"] = "offline"
    L2 = lookup.Lookup(cfg, load_stars(), fake=True)
    r = L2.find("HD 49798")
    ok(r["ok"] and r["from"] == "saved" and abs(r["star"]["dec"] + 44.2) < 1e-9, "looked up before: found with no internet")
    r = L2.find("ALF  cma")
    ok(r["ok"] and r["star"]["name"] == "Sirius", "and the other name of Sirius too")
    r = L2.find("HD 1")
    ok(not r["ok"] and r["why"] == "offline", "a new name with no internet: %s" % r["why"])

    # the real path with no internet: servers that cannot be reached answer 'offline' in about CONNECT_S
    os.environ.pop("PYXIS_VIEW_FAKE_SIMBAD")
    proxies = {k: os.environ.pop(k) for k in list(os.environ) if k.lower() in ("https_proxy", "all_proxy")}
    sys.path.insert(0, os.path.join(fakes.VIEW, "..", "..", "gui", "classes"))
    try:
        import simbad_mirror
        keep = simbad_mirror.SERVERS
        simbad_mirror.SERVERS = ["simbad.no-such-host.invalid", "10.255.255.1"]
        L3 = lookup.Lookup(cfg, load_stars(), fake=False)
        t0 = time.time()
        r = L3.find("HD 2")
        dt = time.time() - t0
        simbad_mirror.SERVERS = keep
        if r.get("why") == "no_astroquery":
            ok(False, "astroquery is not installed here")
        else:
            ok(not r["ok"] and r["why"] in ("offline", "servers") and dt < lookup.CONNECT_S + 0.5 + lookup.TOTAL_S + 1.0,
               "unreachable servers: '%s' after %.1f s (%s)" % (r["why"], dt, r["detail"][:80]))
            t0 = time.time()
            reach = L3._reachable(["simbad.no-such-host.invalid", "simbad2.no-such-host.invalid"])
            ok(reach is False and time.time() - t0 < lookup.CONNECT_S + 1.0,
               "the quick look: servers that cannot be reached, %s after %.1f s" % (reach, time.time() - t0))
    finally:
        os.environ.update(proxies)
    part_slow_servers(cfg)
    os.environ.pop("PYXIS_VIEW_LOOKUPS")

    # astroquery's tables
    from astropy.table import Table, MaskedColumn
    t = Table({"main_id": ["* alf CMa"], "ra": [101.28715533], "dec": [-16.71611586], "V": [-1.46]})
    ok(lookup.from_table(t) == (101.28715533, -16.71611586, "* alf CMa", -1.46), "astroquery 0.4.8+: degrees, V")
    t = Table({"MAIN_ID": [b"* alf Eri"], "RA": ["01 37 42.8466"], "DEC": ["-57 14 12.327"], "FLUX_V": [0.46]})
    ra, dec, mid, mag = lookup.from_table(t)
    ok(abs(ra - 24.428527) < 1e-5 and abs(dec + 57.236758) < 1e-5 and mid == "* alf Eri" and mag == 0.46,
       "older astroquery: sexagesimal, FLUX_V (%.6f, %.6f)" % (ra, dec))
    t = Table({"main_id": ["NAME Pyxis X"], "ra": [10.0], "dec": [-50.0]})
    t["V"] = MaskedColumn([0.0], mask=[True])
    ok(lookup.from_table(t)[3] is None, "no V magnitude: None")


def part_slow_servers(cfg):
    """2026-12-21 on the desktop: the main server answered 404, both mirrors hung, and a lookup took 83-91 s while the
    page waits 45 s. Now each server gets PER_SERVER_S and all TOTAL_S. astroquery's Simbad is stood in for here."""
    import re
    import astroquery.simbad as aqs
    from astropy.table import Table
    sys.path.insert(0, os.path.join(fakes.VIEW, "..", "..", "gui", "classes"))
    import simbad_mirror
    main, south, harvard = "simbad.cds.unistra.fr", "simbad.idia.ac.za", "simbad.harvard.edu"
    # 2026-12-21: the server that answered last is kept on disk; here in a file of the test's own
    good_file = os.path.join(tempfile.mkdtemp(prefix="pyxis_simbad_"), "simbad_server.txt")
    os.environ["PYXIS_SIMBAD_GOOD_FILE"] = good_file
    simbad_mirror.forget()
    ok(simbad_mirror.order()[0] == south, "nothing remembered: the South African mirror first (%s)" % ", ".join(simbad_mirror.order()))
    how = {}
    asked = []

    class FakeSimbad:
        def __init__(self, timeout=None, simbad_server=None, **k):
            self.server = simbad_server

        def add_votable_fields(self, *a):
            pass

        def query_object(self, name):
            asked.append(self.server)
            h = how.get(self.server, "hang")
            if h == "404":
                raise RuntimeError("404 Client Error: Not Found for url: https://%s/simbad/sim-tap/sync" % self.server)
            if h == "hang":
                time.sleep(300)
            return Table({"main_id": ["* alf Ret"], "ra": [63.6061], "dec": [-62.4738], "V": [3.33]})
    keep = aqs.Simbad
    aqs.Simbad = FakeSimbad
    os.environ.pop("PYXIS_VIEW_FAKE_SIMBAD", None)
    try:
        L = lookup.Lookup(cfg, load_stars(), fake=False)
        L._reachable = lambda servers: True
        how.update({main: "404", south: "hang", harvard: "hang"})
        t0 = time.time()
        r = L.find("Slow Star 1")
        dt = time.time() - t0
        ok(not r["ok"] and r["why"] == "servers" and dt <= lookup.TOTAL_S + 1.0,
           "main server 404, both mirrors hang: '%s' after %.1f s (at most %.0f): %s" % (r["why"], dt, lookup.TOTAL_S, r["detail"][:160]))
        ok("404" in r["detail"] and "no answer in 8 s" in r["detail"], "and the reasons, server by server")
        wait = float(re.search(r"LOOKUP_WAIT_S = (\d+)", open(os.path.join(fakes.VIEW, "web", "js", "main.js"), encoding="utf-8").read()).group(1))
        ok(lookup.CONNECT_S + 0.5 + lookup.TOTAL_S + 5.0 < wait, "the page waits %.0f s, more than the %.1f s a lookup can take" % (wait, lookup.CONNECT_S + 0.5 + lookup.TOTAL_S))
        how.update({main: "404", south: "hang", harvard: "ok"})
        del asked[:]
        t0 = time.time()
        r = L.find("alf Ret")
        ok(r["ok"] and r["server"] == harvard and abs(r["star"]["ra"] - 63.6061) < 0.01,
           "404, hang, then the third answers: found after %.1f s from %s" % (time.time() - t0, r.get("server")))
        del asked[:]
        r = L.find("Slow Star 2")
        ok(asked and asked[0] == harvard, "the server that answered is asked first next time (%s)" % ", ".join(asked))
        simbad_mirror.forget()      # as after a restart
        ok(open(good_file, encoding="utf-8").read().strip() == harvard and simbad_mirror.order()[0] == harvard,
           "and after a restart too: kept in %s" % good_file)
    finally:
        aqs.Simbad = keep
        os.remove(good_file) if os.path.exists(good_file) else None
        simbad_mirror.forget()
        os.environ.pop("PYXIS_SIMBAD_GOOD_FILE", None)


# ------------------------------------------------------------------ 2. coords.js
CASES = {
    "101.2872 -16.7161": (101.2872, -16.7161), "101.2872, -16.7161": (101.2872, -16.7161),
    "06:45:08.9 -16:42:58": (101.28708, -16.71611), "06 45 08.9 -16 42 58": (101.28708, -16.71611),
    "6h45m08.9s -16d42m58s": (101.28708, -16.71611), "6h45m08.9s \u221216\u00b042\u203258\u2033": (101.28708, -16.71611),
    "6.7525h -16.7161": (101.2875, -16.7161), "RA 101.2872, Dec -16.7161": (101.2872, -16.7161),
    "06 45 -16 42": (101.25, -16.7), "00:30:00 -00:30:00": (7.5, -0.5), "12.5 +45.2\u00b0": (12.5, 45.2),
    "Sirius": None, "HD 12345": None, "M42": None, "61 Cyg": None, "alf CMa": None, "400 10": None, "10 95": None,
    "25:00:00 10:00:00": None, "-0 30 00 -0 30 00": None, "06:61:00 10:00:00": None,
}


def part_coords():
    js = ("import { parseCoords } from %s;\nconst c = %s;\nconst out = {};\nfor (const k of Object.keys(c)) out[k] = parseCoords(k);\n"
          "console.log(JSON.stringify(out));\n" % (json.dumps("file:///" + os.path.join(fakes.VIEW, "web", "js", "coords.js").replace("\\", "/").lstrip("/")),
                                                  json.dumps(CASES)))
    path = os.path.join(tempfile.mkdtemp(prefix="pyxis_coords_"), "t.mjs")
    with open(path, "w", encoding="utf-8") as f:
        f.write(js)
    got = json.loads(subprocess.run(["node", path], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    bad = []
    for k, want in CASES.items():
        g = got[k]
        if want is None:
            if g is not None:
                bad.append("%r -> %s" % (k, g))
        elif g is None or abs(g["ra"] - want[0]) > 2e-4 or abs(g["dec"] - want[1]) > 2e-4:
            bad.append("%r -> %s" % (k, g))
    ok(not bad, "coords.js: %d ways of typing RA and Dec, and %d texts that are not coordinates%s"
       % (sum(v is not None for v in CASES.values()), sum(v is None for v in CASES.values()), ("; wrong: " + "; ".join(bad)) if bad else ""))


# ------------------------------------------------------------------ 3. the page
def typed(p, text, enter=True):
    p.eval("(() => { const s = document.getElementById('search'); s.focus(); s.value = %s; s.dispatchEvent(new Event('input')); })(); 1"
           % json.dumps(text))
    time.sleep(0.3)
    sug = p.eval("document.getElementById('suggest').innerText")
    if enter:
        p.eval("document.getElementById('search').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'})); 1")
    return sug


def sexa_text(ra, dec):
    """06:45:08.90 -16:42:58.0"""
    s = round(ra / 15.0 * 3600.0, 2)
    h, m = int(s // 3600), int(s % 3600 // 60)
    a = round(abs(dec) * 3600.0, 1)
    d, am = int(a // 3600), int(a % 3600 // 60)
    return "%02d:%02d:%05.2f %s%02d:%02d:%04.1f" % (h, m, s - h * 3600 - m * 60, "-" if dec < 0 else "+", d, am, a - d * 3600 - am * 60)


def card_text(p, has, timeout=15):
    try:
        return p.wait_for("(d => d.innerText.includes(%s) && d.innerText)(document.getElementById('card'))" % json.dumps(has), timeout=timeout)
    except TimeoutError:
        return p.eval("document.getElementById('card').innerText") or ""


def part_page():
    import test_command as tc
    os.makedirs(OUT, exist_ok=True)
    W = fakes.world()
    P = fakes.FakePanel(W)
    # the simulated readings need some seconds before every check passes (the first Track waits up to 90 s for them)
    ra, dec = W.star                    # the simulated sky's star; not in the local list
    lookups = os.path.join(tempfile.mkdtemp(prefix="pyxis_lookups_"), "lookups.json")
    simbad = fake_file({"Pyxis Test Target": {"ra": ra, "dec": dec, "main_id": "NAME Pyxis Test Target", "mag": 2.5},
                        "alf CMa": {"ra": SIRIUS["ra"], "dec": SIRIUS["dec"], "main_id": "* alf CMa", "mag": -1.46}})
    token = secrets.token_hex(16)
    sport, cport, oport = fakes.free_port(), fakes.free_port(), fakes.free_port()
    origin = "http://127.0.0.1:%d" % sport
    st = fakes.start_state(["--fake", W.port_setup, "--no-record", "--cmd-port", str(cport)], sport,
                           {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_TOKEN": token, "PYXIS_VIEW_FAKE_SIMBAD": simbad,
                            "PYXIS_VIEW_LOOKUPS": lookups})
    cmd = tc.start_cmd(W, cport, sport, token, P.path)
    off = None
    try:
        t0 = time.time()
        while time.time() - t0 < 40:
            f = fakes.frame(sport)
            if f["robots"]["Navis"].get("pointing") and f["robots"]["Sinistra"].get("pointing"):
                break
            time.sleep(0.5)
        with Page(origin + "/") as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.frame.cmd_port")
            # a name that is not in the local list: the list offers SIMBAD; Enter looks it up and opens its card
            sug = typed(p, "Pyxis Test Target", enter=False)
            ok("Look up" in sug and "SIMBAD" in sug and "Not in the local list" in sug, "not in the local list: %s" % sug.replace("\n", " | ")[:160])
            typed(p, "Pyxis Test Target")
            txt = card_text(p, "Altitude")
            ok("Pyxis Test Target" in txt and "From SIMBAD (fake)" in txt and "NAME Pyxis Test Target" in txt,
               "looked up: its card, with where it came from: %s" % txt.replace("\n", " | ")[:200])
            txt = tc.wait_or_none(p, "(b => b && getComputedStyle(b).display !== 'none' && document.getElementById('card').innerText)"
                                     "(document.querySelector('#card button[data-act=track]'))", 90) or p.eval("document.getElementById('card').innerText")
            ok("Track this star" in txt and "Can be tracked" in txt, "the same checks and Track button as a star of the list: %s" % txt.replace("\n", " | ")[-300:])
            p.shot(os.path.join(OUT, "lookup_card.png"))
            # the same card as for the same place given as a star of the list
            same = p.eval("JSON.stringify(window.PYXIS.picker.card.checks.map(c => [c.ok, c.text]))")
            p.eval("window.PYXIS.picker.open({ra: %.6f, dec: %.6f, name: 'Test star', mag: 1.0}); 1" % (ra, dec))
            p.wait_for("window.PYXIS.picker.card && window.PYXIS.picker.card.checks", timeout=15)
            ok(p.eval("JSON.stringify(window.PYXIS.picker.card.checks.map(c => [c.ok, c.text]))") == same, "its checks are those of the same star from the list")
            # Track: the command program starts star_to_fibre.py with its name; the robots turn to it
            typed(p, "Pyxis Test Target")
            card_text(p, "From SIMBAD")
            p.wait_for("(b => b && getComputedStyle(b).display !== 'none')(document.querySelector('#card button[data-act=track]'))", timeout=20)
            time.sleep(0.7)
            p.eval("document.querySelector('#card button[data-act=track]').click(); 1")
            r = tc.wait_or_none(p, "window.PYXIS.picker.cmd && window.PYXIS.picker.cmd.running", 20)
            ok(bool(r), "Track: the command program started star_to_fibre.py")
            t1 = time.time()
            name = None
            while time.time() - t1 < 240:
                f = fakes.frame(sport)
                name = (f.get("target") or {}).get("name")
                if name == "Pyxis Test Target" and all(f["robots"][n]["loop_status"] == 4 for n in ("Navis", "Sinistra")):
                    break
                time.sleep(1.0)
            ok(name == "Pyxis Test Target" and all(f["robots"][n]["loop_status"] == 4 for n in ("Navis", "Sinistra")),
               "the target server has its name and both robots track it after %.0f s" % (time.time() - t1))
            p.shot(os.path.join(OUT, "lookup_tracking.png"))
            r = tc.post(cport, "stop", {}, origin, token)
            ok(r["ok"], "Stop: %s" % r.get("message", ""))
            # another name of a star of the local list: that star
            typed(p, "alf CMa")
            txt = card_text(p, "Found in SIMBAD")
            ok(txt.startswith("Sirius") and "Found in SIMBAD as * alf CMa: this star of the local list" in txt, "alf CMa: Sirius of the local list")
            # a name SIMBAD does not know
            typed(p, "Nonexistent Star 7")
            msg = tc.wait_or_none(p, "(d => d.innerText.includes('does not know') && d.innerText)(document.getElementById('suggest'))", 10) or ""
            ok("SIMBAD does not know" in msg and "type RA and Dec" in msg, "not in SIMBAD: %s" % msg.replace("\n", " ")[:160])
            # RA and Dec typed in
            sug = typed(p, sexa_text(ra, dec))
            txt = card_text(p, "Altitude")
            ok("typed in" in sug and "Typed in: RA" in txt and "Altitude" in txt, "RA and Dec typed in (%s): %s" % (sexa_text(ra, dec), txt.replace("\n", " | ")[:140]))
            p.wait_for("(b => b && getComputedStyle(b).display !== 'none')(document.querySelector('#card button[data-act=track]'))", timeout=20)
            ok(True, "and its card has the Track button")
            p.shot(os.path.join(OUT, "lookup_typed.png"))
            # the Chinese words
            p.eval("document.getElementById('langbtn').click(); 1")
            sug = typed(p, "Nonexistent Star 8", enter=False)
            ok("联网查" in sug and "本地星表里没有" in sug, "中文: %s" % sug.replace("\n", " | ")[:100])
            p.eval("document.getElementById('langbtn').click(); 1")
            # a star looked up before is in the name list, also after the page is loaded again
            p.call("Page.reload")
            time.sleep(3)
            p.wait_for("window.PYXIS && window.PYXIS.frame")
            sug = typed(p, "Pyxis T", enter=False)
            ok("Pyxis Test Target" in sug and "looked up before" in sug, "looked up before, in the name list: %s" % sug.replace("\n", " | ")[:120])

        # a state program on a network with no internet, with what was looked up before
        off = fakes.start_state(["--fake", W.port_setup, "--no-record"], oport,
                                {"PYXIS_VIEW_PANEL_STATUS": P.path, "PYXIS_VIEW_FAKE_SIMBAD": "offline", "PYXIS_VIEW_LOOKUPS": lookups})
        with Page("http://127.0.0.1:%d/" % oport) as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame")
            time.sleep(1)
            typed(p, "Pyxis Test Target")
            txt = card_text(p, "Altitude")         # the checks' answer, not only the source line shown at once
            ok("Pyxis Test Target" in txt and "Altitude" in txt, "no internet: a star looked up before still opens its card")
            typed(p, "Achernar B")
            msg = tc.wait_or_none(p, "(d => d.innerText.includes('cannot be reached') && d.innerText)(document.getElementById('suggest'))", 10) or ""
            ok("SIMBAD cannot be reached from this PC" in msg and "06:45:08.9 -16:42:58" in msg, "no internet: %s" % msg.replace("\n", " ")[:170])
            p.shot(os.path.join(OUT, "lookup_offline.png"))
    finally:
        for q in (st, cmd, off):
            if q is not None:
                q.terminate()
        W.stop()


def main():
    part_lookup()
    part_coords()
    if "--no-page" not in sys.argv:
        part_page()
    print("\n%s" % ("ALL PASS" if not fails else "%d FAILED:\n  " % len(fails) + "\n  ".join(fails)), flush=True)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
