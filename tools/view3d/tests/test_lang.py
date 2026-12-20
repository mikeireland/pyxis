"""English / 中文 (2026-12-18): the page switched to Chinese, everywhere a text can show.

    python tests/test_lang.py         (about 10 minutes; screenshots go to tests/out/lang_*.png)

  1. the switch: the button changes the page, the choice is kept by the state program (saved.json beside the config;
     the test uses a copy of the config in a temporary folder, so the real choice is not touched), a new page opens in
     it, the dry run's console follows it, and switching back gives the English page again
  2. the simulated Pyxis through the whole chain in Chinese (dry_run.py, as the desktop icon starts it): the card of
     the test star and of 20 other stars; the four views; a camera picture; Track from the card, which runs the whole
     chain (2026-12-18): tracking, the wait for Sinistra to be put in its box (asked for in Chinese; Enter in the dry
     run's console carries it in, lifted and set down turned, and it tracks again by itself), alignment, spiral
     search, fine lock and fibre
  3. the night of 9 December replayed in Chinese, 21:00 to 21:56 at 40 times the speed

All along, every text on the page and every text drawn in the two plots and on the camera picture is collected, and
it fails on
  - a word still in English (names of robots and stars, units and file names allowed),
  - a text from the programs that web/js/i18n.js does not know (it would stay English),
  - a text drawn past the edge of its plot.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fakes  # noqa: E402
from page import Page  # noqa: E402

VIEW = fakes.VIEW
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
fails = []

ALLOWED = {"Navis", "Sinistra", "Dextra", "Test", "star", "LED", "LEDs", "mm", "px", "GB", "ERROR", "HIGH", "OVER", "OFF",
           "el_dir", "star_to_fibre.py", "allow_tracking", "false", "view3d_config.toml", "Esc", "SIMBAD", "Claude",
           "English", "dry", "run", "DRY", "RUN", "Enter", "Chrome", "Pyxis", "fps",
           "Map_base",                                              # a raw error code from a server, shown as it is
           "allow_jog", "X", "Y", "Z", "ROBOT_TRACK"}               # the Robots panel (2026-12-20): a switch, axes, a state
ALLOWED |= {"alf", "bet", "gam", "del", "eps", "zet", "eta", "tet", "iot", "kap", "lam", "ksi", "omi", "rho", "sig", "tau",
            "ups", "phi", "chi", "psi", "ome"}                      # Bayer letters in SIMBAD names ("alf Eri")


def ok(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        fails.append(what)


def star_words():
    with open(os.path.join(VIEW, "web", "data", "stars.json"), encoding="utf-8") as f:
        d = json.load(f)
    w = set()
    for s in d["stars"]:
        for n in [s["name"]] + list(s.get("also") or []):
            w.update(re.findall(r"[A-Za-z][A-Za-z_.'-]*", n))
    return w


HOOK = """(() => {
  if (window.__lang_hook) return 1;
  window.__lang_hook = true;
  window.__ft = new Set(); window.__over = new Set();
  const o = CanvasRenderingContext2D.prototype.fillText;
  CanvasRenderingContext2D.prototype.fillText = function (t, x, y, ...a) {
    t = String(t);
    if (t) {
      window.__ft.add(t);
      const w = this.measureText(t).width, al = this.textAlign;
      const x0 = al === 'right' || al === 'end' ? x - w : al === 'center' ? x - w / 2 : x;
      if (this.canvas.id && (x0 < -1 || x0 + w > this.canvas.width + 1)) window.__over.add(this.canvas.id + ': ' + t);
    }
    return o.call(this, t, x, y, ...a);
  };
  import('/js/i18n.js').then(m => { window.__i18n = m; });
  return 1;
})()"""

SAMPLE = """(() => {
  const f = window.PYXIS.frame, P = window.PYXIS.picker, k = P.card, m = window.__i18n, miss = [];
  const chk = s => { if (m && s && !m.known(s)) miss.push(s); };
  if (f) {
    chk(f.stage_text); (f.warnings || []).forEach(chk); if (f.panel.estop) { chk(f.panel.text); chk(f.panel.estop.result); }
    for (const n of f.order) { const r = f.robots[n]; chk(r.label); chk(r.position_note); }
    if (f.search && f.search.state && f.search.state !== 'IDLE') chk(f.search.text);
    if (f.fiber) chk(f.fiber.note);
  }
  if (k && P.star) { if (k.state === 'unreachable') chk(k.why); k.checks.forEach(c => chk(c.text)); k.turns.forEach(t => chk(t.text)); if (k.switch) chk(k.confirm); }
  P.msg.forEach(chk); if (P.cmd) chk(P.cmd.preparing);
  const out = { body: document.body.innerText, canvas: [...window.__ft], over: [...window.__over], miss, lang: window.PYXIS.lang,
                top: document.getElementById('top').offsetHeight };
  window.__ft = new Set();
  return JSON.stringify(out);
})()"""


class Sweep:
    """Everything seen in Chinese: words still English, texts i18n.js does not know, texts past a plot's edge."""

    def __init__(self, allowed):
        self.allowed = allowed
        self.english = {}       # word -> a line it was in
        self.miss = set()
        self.over = set()
        self.samples = 0
        self.top = 0

    def take(self, p):
        try:
            d = json.loads(p.eval(SAMPLE))
        except Exception as ex:
            print("      (no sample: %s)" % ex)
            return
        if d["lang"] != "zh":
            return
        self.samples += 1
        self.top = max(self.top, d["top"])
        for line in d["body"].splitlines() + d["canvas"]:
            for w in re.findall(r"[A-Za-z][A-Za-z_.'-]*", line):
                w2 = w.rstrip(".")
                if len(w2) >= 3 and w2 not in self.allowed and w not in self.allowed:
                    self.english.setdefault(w2, line.strip()[:120])
        self.miss.update(d["miss"])
        self.over.update(d["over"])

    def report(self, what):
        ok(self.samples > 5, "%s: %d samples taken in Chinese" % (what, self.samples))
        ok(not self.english, "%s: no word left in English%s" % (what, "".join("\n        %-16s in: %s" % kv for kv in sorted(self.english.items()))))
        ok(not self.miss, "%s: every text from the programs is known to i18n.js%s" % (what, "".join("\n        %r" % s for s in sorted(self.miss))))
        ok(not self.over, "%s: no text past the edge of a plot%s" % (what, "".join("\n        %s" % s for s in sorted(self.over))))
        ok(self.top <= 62, "%s: the top line keeps to two lines at 1366 px (%d px high)" % (what, self.top))


def wait_file(path, pid, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("pid") == pid:
                return d
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise TimeoutError("dry_run.py did not get ready")


def open_card(p, name):
    p.eval("(() => { const s = document.getElementById('search'); s.value = %s; s.oninput(); return 1; })()" % json.dumps(name))
    time.sleep(0.4)
    p.eval("document.getElementById('search').onkeydown({key: 'Enter', preventDefault() {}}); 1")
    p.wait_for("window.PYXIS.picker.card && window.PYXIS.picker.star", timeout=15)
    time.sleep(0.6)


def part_switch(sport, tmp, dr_log):
    print("== 1. the switch", flush=True)
    saved = os.path.join(tmp, "saved.json")
    url = "http://127.0.0.1:%d/" % sport
    with Page(url, lang=None) as p:
        p.wait_for("window.PYXIS && window.PYXIS.frame", timeout=30)
        time.sleep(1)
        ok(p.eval("window.PYXIS.lang") == "en", "a new page with nothing chosen is in English")
        ok(p.eval("document.getElementById('langbtn').textContent") == "中文", "the button offers 中文")
        p.eval("document.getElementById('langbtn').click(); 1")
        ok(bool(p.wait_for("window.PYXIS.lang === 'zh'", timeout=3)), "pressed: the page is in Chinese")
        time.sleep(2)
        try:
            with open(saved, encoding="utf-8") as f:
                s = json.load(f)
        except (OSError, ValueError):
            s = {}
        ok(s.get("lang") == "zh", "the choice is saved by the state program: %s" % s)
        ok(bool(p.wait_for("window.PYXIS.frame.lang === 'zh'", timeout=5)), "the frames say zh")
        ok(p.eval("document.getElementById('stage').textContent") in ("准备中", "跟踪中", "正在连接"), "the top line is Chinese: %s"
           % p.eval("document.getElementById('stage').textContent"))
        ok(p.eval("document.getElementById('langbtn').textContent") == "English", "the button now offers English")
        time.sleep(3)
        ok(p.eval("window.PYXIS.lang") == "zh", "it stays Chinese (no frame switches it back)")
    with Page(url, lang=None) as p:
        ok(bool(p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.lang === 'zh'", timeout=30)), "a new page opens in Chinese")
        ok(p.eval("document.querySelector('[data-view=top]').textContent") == "俯视", "the view buttons are Chinese")
        ok(p.eval("document.getElementById('search').placeholder") == "星名", "the search box is Chinese")
        p.shot(os.path.join(OUT, "lang_zh_start.png"))
    sys.path.insert(0, VIEW)
    import dry_run          # say() reads the same saved.json (PYXIS_VIEW_CONFIG points to the copy)
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        dry_run.say("english", "中文")
    ok(buf.getvalue().strip() == "中文", "the dry run's console follows the choice")
    with open(dr_log, encoding="utf-8") as f:
        ok("dry run ready" in f.read(), "dry_run.py started (it was started in English, before the switch)")


def part_dry_run(e, sweep, dr):
    print("== 2. the simulated Pyxis, the whole chain, in Chinese", flush=True)
    sport = e["state_port"]
    with Page("http://127.0.0.1:%d/" % sport, lang=None) as p:
        p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.sky && window.PYXIS.lang === 'zh'", timeout=30)
        p.eval(HOOK)
        p.wait_for("window.__i18n", timeout=10)
        time.sleep(2)
        sweep.take(p)
        # the cards of 20 bright stars: ready, turn, leaving, out of reach
        with open(os.path.join(VIEW, "web", "data", "stars.json"), encoding="utf-8") as f:
            stars = json.load(f)["stars"]
        for s in stars[:20]:
            open_card(p, s["name"])
            sweep.take(p)
        p.shot(os.path.join(OUT, "lang_zh_card_other.png"))
        open_card(p, "Test")
        sweep.take(p)
        p.shot(os.path.join(OUT, "lang_zh_card_test.png"))
        # the views
        for v in ("top", "side", "side", "sky", "free"):
            p.eval("document.querySelector('[data-view=%s]').click(); 1" % v)
            time.sleep(1.2)
            sweep.take(p)
            if v != "free":
                p.shot(os.path.join(OUT, "lang_zh_view_%s.png" % v))
        # a camera picture
        p.eval("(() => { const c = document.querySelector('#cams .cam'); if (c) c.click(); return 1; })()")
        time.sleep(3)
        sweep.take(p)
        p.shot(os.path.join(OUT, "lang_zh_camera.png"))
        p.eval("document.getElementById('bigclose').click(); 1")
        # Track from the card: the whole chain (2026-12-18). Sinistra starts out of the view of the camera on Navis; when
        # the run asks for it, Enter in the dry run's console carries it into its box, as people would
        p.wait_for("(b => b && getComputedStyle(b).display !== 'none' && !b.disabled)(document.querySelector('#card button[data-act=track]'))", timeout=20)
        time.sleep(0.8)
        p.eval("document.querySelector('#card button[data-act=track]').click(); 1")
        stages, shots, asked, carried, cmd = set(), {}, "", False, {}
        t0 = time.time()
        while time.time() - t0 < 900:
            sweep.take(p)
            st = p.eval("document.getElementById('stage').textContent")
            stages.add(st)
            if st not in shots:
                shots[st] = 1
                p.shot(os.path.join(OUT, "lang_zh_stage_%d.png" % len(shots)))
            cmd = json.loads(p.eval("JSON.stringify(window.PYXIS.picker.cmd || {})") or "{}")
            wait = (cmd.get("progress") or {}).get("wait")
            if wait == "place" and not carried:
                time.sleep(2)
                sweep.take(p)
                asked = p.eval("document.getElementById('runbar').innerText") or ""
                p.shot(os.path.join(OUT, "lang_zh_place.png"))
                dr.stdin.write("\n")
                dr.stdin.flush()
                carried = True
            if wait == "retrack" and "retrack" not in shots:
                shots["retrack"] = 1
                p.shot(os.path.join(OUT, "lang_zh_retrack.png"))
            if not cmd.get("running") and cmd.get("exit") is not None and time.time() - t0 > 10:
                break
            time.sleep(1)
        ok(carried and "虚线框" in asked, "the run asked, in Chinese, to move Sinistra into its box: %s" % asked[:90])
        ok(cmd.get("exit") == 0 and (cmd.get("progress") or {}).get("done"), "Track from the card in Chinese: the whole chain ran to the end "
           "(%s, %.0f s): stages seen %s" % (cmd.get("exit"), time.time() - t0, sorted(stages)))
        ok("跟踪中" in stages and "光进光纤" in stages, "the top line went from 跟踪中 to 光进光纤")
        p.shot(os.path.join(OUT, "lang_zh_card_fibre.png"))
        p.eval("window.PYXIS.picker.close(); 1")
        time.sleep(2)
        sweep.take(p)
        p.shot(os.path.join(OUT, "lang_zh_fibre.png"))
        # back to English: everything in English again
        p.eval("document.getElementById('langbtn').click(); 1")
        p.wait_for("window.PYXIS.lang === 'en'", timeout=3)
        time.sleep(2)
        body = p.eval("document.body.innerText")
        cjk = re.findall(r"[一-鿿]+", body)
        ok(cjk == ["中文"], "switched back: no Chinese left on the page but the button (%s)" % cjk[:8])
        ok(p.eval("document.getElementById('stage').textContent") == "Light into the fibre", "the top line is English again")
        p.shot(os.path.join(OUT, "lang_en_fibre.png"))


def part_replay(cfgp, sweep):
    print("== 3. the night of 9 December, replayed in Chinese", flush=True)
    rec = os.path.join(VIEW, "recordings", "night_2026-12-09")
    start = time.mktime((2026, 12, 9, 21, 0, 0, 0, 0, -1))
    port = fakes.free_port()
    st = fakes.start_state(["--replay", rec, "--speed", "40", "--start", str(start), "--no-record"], port,
                           {"PYXIS_VIEW_CONFIG": cfgp})
    try:
        with Page("http://127.0.0.1:%d/?lang=zh" % port) as p:
            p.wait_for("window.PYXIS && window.PYXIS.frame && window.PYXIS.sky", timeout=30)
            p.eval(HOOK)
            p.wait_for("window.__i18n", timeout=10)
            t0 = time.time()
            shot = 0
            while time.time() - t0 < 90:
                sweep.take(p)
                clock = p.eval("document.getElementById('clock').textContent")
                if clock[:5] in ("21:08", "21:20", "21:38", "21:46", "21:47") and clock[:5] not in getattr(sweep, "shot_at", set()):
                    sweep.shot_at = getattr(sweep, "shot_at", set()) | {clock[:5]}
                    shot += 1
                    p.shot(os.path.join(OUT, "lang_zh_replay_%s.png" % clock[:5].replace(":", "")))
                if clock[:5] >= "21:56":
                    break
                time.sleep(0.5)
            ok(shot >= 3, "replay pictures taken at %s" % sorted(getattr(sweep, "shot_at", set())))
    finally:
        st.kill()


def main():
    tmp = tempfile.mkdtemp(prefix="pyxis_view_lang_")
    cfgp = os.path.join(tmp, "view3d_config.toml")
    shutil.copy(os.path.join(VIEW, "view3d_config.toml"), cfgp)
    os.environ["PYXIS_VIEW_CONFIG"] = cfgp          # this process too: dry_run.say() reads the copy's saved.json
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    dr_log = os.path.join(OUT, "lang_dry_run.txt")
    out = open(dr_log, "w", encoding="utf-8")
    dr = subprocess.Popen([sys.executable, "-u", os.path.join(VIEW, "dry_run.py"), "--no-window"], cwd=VIEW, env=env,
                          stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, text=True, encoding="utf-8")
    allowed = ALLOWED | star_words()
    try:
        e = wait_file(os.path.join(VIEW, "logs", "dry_run_env.json"), dr.pid, 90)
        part_switch(e["state_port"], tmp, dr_log)
        s1 = Sweep(allowed)
        part_dry_run(e, s1, dr)
        s1.report("dry run")
    finally:
        subprocess.run(["taskkill", "/PID", str(dr.pid), "/T", "/F"], capture_output=True)
        out.close()
    s2 = Sweep(allowed)
    part_replay(cfgp, s2)
    s2.report("replay")
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
