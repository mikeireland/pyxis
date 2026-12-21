// Pointing at a star: its card, the checks from the state program, and the one button that makes the robots move
// (plan 10). The button only asks view_command.py to start tools/night/star_to_fibre.py; it sends no motion command.
// 2026-12-18: that is the whole chain, from the star to its light in the fibre. Its one step done by hand, putting the
// deputy where Navis's camera sees its LEDs, is asked for in the run bar while the run waits for it.
//
// The buttons are made once and never replaced (only shown, hidden or relabelled): a click must not be lost because
// the card was redrawn between mouse down and mouse up (the review of 2026-12-18). The text above them is redrawn only
// when it changed, and it scrolls on its own: the buttons stay in sight. While a run of the command program goes on,
// a bar with its own Stop button stays on the screen, card open or not. 2026-12-20: the card's Stop also shows while
// any robot tracks (a run that has ended leaves them tracking), and the Robots panel (motion.js) has Stop at any time;
// all of them go through post(), which gives back the command program's answer.
import { fmtMin } from './astro.js';
import { T, tr } from './i18n.js';
import { hms, dms } from './coords.js';

const STEPS_EN = ['Ready', 'Target', 'Star images', 'Turning', 'Tracking', 'Deputy in place', 'Alignment', 'Search', 'Fine lock',
  'Fibre'];
const STEPS_ZH = ['就绪', '设目标', '解星图', '转向', '跟踪', '摆放', '光瞳对准', '搜索', '细锁', '进光纤'];
const steps = () => T(STEPS_EN, STEPS_ZH);
const ALL_DONE = STEPS_EN.length;
// star_to_fibre.py's steps (its progress file) -> the steps above; 'track' and 'align' are told apart below
const FROM_TOOL = { robots: 0, target: 1, level: 1, stars: 2, track: 3, align: 5, camera: 7, search: 7, lock: 8, fibre: 9 };

function mmss(s) { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); }
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

function button(act, cls, text) {
  const b = document.createElement('button');
  b.dataset.act = act;
  b.className = cls;
  b.textContent = text;
  return b;
}

export class Picker {
  constructor(el, ws, getFrame) {
    this.el = el;
    this.ws = ws;
    this.getFrame = getFrame;
    this.star = null;
    this.card = null;
    this.shownAt = 0;
    this.cmd = null;            // view_command.py status
    this.nextId = 1;
    this.pending = null;
    this.msg = [];              // the command program's answer to the last button (texts, shown one after the other)
    this.starting = false;      // a Track on its way: it can take long (stopping the old star first, up to 120 s)
    this.stopping = false;      // a Stop on its way. Only a Stop on its way greys out Stop: a Stop must get through
                                // while a Track is being prepared (the review of 2026-12-18)
    el.innerHTML = '';
    this.info = document.createElement('div');
    this.info.className = 'info';
    this.buttons = document.createElement('div');
    this.buttons.className = 'buttons';
    this.bTrack = button('track', 'go', 'Track this star');
    this.bStop = button('stop', 'stop', 'Stop (normal stop, not the emergency stop)');
    this.bClose = button('close', 'stop', 'Close');
    this.buttons.append(this.bTrack, this.bStop, this.bClose);
    el.append(this.info, this.buttons);
    el.addEventListener('click', e => this.click(e));
    // the run bar: what the command program is doing, and Stop, whether a card is open or not
    this.bar = document.createElement('div');
    this.bar.id = 'runbar';
    this.bar.className = 'panel';
    this.barText = document.createElement('span');
    this.barStop = button('stop', 'stop', 'Stop tracking');
    this.bar.append(this.barText, this.barStop);
    this.bar.addEventListener('click', e => this.click(e));
    document.body.appendChild(this.bar);
    this.lastInfo = null;
    this.lastBar = null;
  }

  open(star) {
    this.star = star;
    this.card = null;
    this.msg = [];
    this.ask();
    this.render();
  }

  close() { this.star = null; this.card = null; this.el.style.display = 'none'; this.lastInfo = null; }

  ask() {
    if (!this.star) return;
    this.pending = this.nextId++;
    this.ws.send({ type: 'check', id: this.pending, ra: this.star.ra, dec: this.star.dec, name: this.star.name, mag: this.star.mag });
  }

  onCard(c) {
    if (!this.star || c.id !== this.pending) return;
    const first = !this.card || this.card.allowed !== c.allowed;
    this.card = c;
    if (first) this.shownAt = performance.now();    // the button cannot be pressed in its first 0.5 s
    this.render();
  }

  progress(f) {
    // up to Tracking from what the robots report; after that (2026-12-18) from the step star_to_fibre.py is at, as
    // its progress file says: the robots cannot tell whether it waits for the deputy or aligns it
    const tg = f.target, s = this.cmd && this.cmd.star;
    const act = f.order.filter(n => f.robots[n].status === 'active');
    let k = 0;
    if (this.cmd && (this.cmd.running || this.cmd.exit !== null)) k = 1;
    if (k && tg && s && Math.abs(tg.ra_deg - s.ra) < 0.01 && Math.abs(tg.dec_deg - s.dec) < 0.01) k = 2;
    if (k >= 2 && act.some(n => (f.robots[n].st_status ?? 0) >= 1)) k = 3;
    if (k >= 3 && act.some(n => f.robots[n].st_status === 2)) k = 4;
    if (k >= 2 && act.every(n => f.robots[n].loop_status === 4 && f.robots[n].st_status === 3)) k = 5;
    const p = this.cmd && this.cmd.progress;
    if (!p || !p.step || FROM_TOOL[p.step] === undefined) return k;
    if (p.done) return ALL_DONE;
    if (p.step === 'track') return Math.max(3, Math.min(k, 4));
    if (p.step === 'align') return p.wait === 'align' ? 6 : 5;
    return Math.max(FROM_TOOL[p.step], Math.min(k, 2));
  }

  waiting(f) {
    // what the run asks people to do now, or ''
    const p = this.cmd && this.cmd.running && this.cmd.progress;
    if (!p || p.done || p.failed) return '';
    const dep = p.deputy || (f && f.deputy) || 'Sinistra';
    if (p.wait === 'set_down') {
      const r = p.robot || dep;
      return T(r + ' stopped tracking when it was lifted or tipped. Set it down: once it has stood still for 10 s, it turns to the star again by itself.',
               r + ' 被抬起或倾斜，自己停了跟踪。把它放下：站稳 10 秒后，会自己重新转向星。');
    }
    if (p.wait === 'recover') {
      // 2026-12-21: interrupted from the pupil alignment on; star_to_fibre.py tries again by itself (--recover)
      const r = p.recover || {};
      const n = r.n ? ' (' + r.n + ' / ' + r.max + ')' : '', zn = r.n ? '（第 ' + r.n + ' 次，最多 ' + r.max + ' 次）' : '';
      return T('Interrupted: the run tries again by itself' + n + '. Hands off the robots.',
               '被打断了' + (r.why ? '：' + r.why : '') + '。程序自动重来' + zn + '。别碰机器人。');
    }
    if (p.wait === 'level') {
      // 2026-12-21: star_to_fibre.py levels each robot with its legs first, then turns it
      const r = p.robot || dep;
      return T(r + ' is levelling (legs only) before it turns. Hands off it.', r + ' 在调平（只动腿），然后才转向星。手离开它。');
    }
    if (p.wait === 'retrack') {
      const r = p.robot || dep;
      return T(r + ' is set down: it levels and turns to the star again. Hands off it.', r + ' 放好了：正在重新调平、转向星。手离开它。');
    }
    if (p.wait !== 'place') return '';
    const pl = p.place || {};
    const waited = pl.since ? (Date.now() / 1000 - pl.since) : 0;
    let t = T('Move ' + dep + ' into its box (the dashed square) so that Navis\'s camera sees both its LEDs, then let go. ' +
              'Tracking goes on; the run goes on by itself.',
              '请把 ' + dep + ' 挪到虚线框里，让 Navis 的相机看到它的两颗灯，然后放手。跟踪不会停，程序会自己接着做。');
    // 2026-12-21: off its board (the baseline limits, the two red arcs): the run waits until it is moved back
    if (pl.leds_seen && pl.outside && pl.limits_mm && pl.d_mm) {
      const lo = (pl.limits_mm[0] / 1000).toFixed(2), hi = (pl.limits_mm[1] / 1000).toFixed(2), d = (pl.d_mm / 1000).toFixed(2);
      t += T(' Both LEDs seen, but ' + dep + ' is ' + d + ' m from Navis, outside its limits ' + lo + '–' + hi + ' m (its board, the two red arcs): ' +
             'move it back between them. The run does not push it.',
             '两颗灯都看到了，但 ' + dep + ' 离 Navis ' + d + ' 米，超出限位 ' + lo + '–' + hi + ' 米（它的板子，地上两条红弧）：' +
             '把它挪回两条红弧之间。程序不推它。');
    } else if (pl.leds_seen) t += T(' Both LEDs seen' + (pl.d_mm ? ' (' + (pl.d_mm / 1000).toFixed(2) + ' m)' : '') + ': hold still.',
                             '两颗灯都看到了' + (pl.d_mm ? '（' + (pl.d_mm / 1000).toFixed(2) + ' 米）' : '') + '：别动。');
    const lifted = pl.lifted || [];
    if (lifted.length) t += T(' ' + lifted.join(' and ') + ' stopped tracking when it was lifted: it tracks again by itself once it stands ' +
                              'where the LEDs are seen.',
                              lifted.join('、') + ' 被抬起时自己停了跟踪：放到能看到灯的地方站稳后，会自己重新跟踪。');
    if (pl.since) t += T(' Waiting ' + mmss(waited) + ' (at most ' + (pl.limit_min || 30) + ' min).',
                         '已等 ' + mmss(waited) + '（最多 ' + (pl.limit_min || 30) + ' 分钟）。');
    return t;
  }

  runPart(f, run) {
    // the steps of the run, what it asks for now, and why it stopped
    const k = this.progress(f);
    let h = '<div class="run"><div class="steps">' + steps().map((x, i) => '<span class="' + (i < k ? 'done' : (i === k && run ? 'now' : '')) + '">' + x + '</span>').join('') + '</div>';
    const ask = run ? this.waiting(f) : '';
    if (ask) h += '<div class="ask">' + esc(ask) + '</div>';
    // why it stopped: star_to_fibre.py's own words (Chinese), else the command program's (a Stop, the emergency stop)
    const why = this.cmd && this.cmd.progress && this.cmd.progress.failed, ended = this.cmd && this.cmd.why;
    if (!run && this.cmd.exit) h += '<div style="color:var(--alarm)">' + T('Stopped at "', '停在“') + steps()[Math.max(0, Math.min(ALL_DONE - 1, k))] +
      T('". ', '”。') + (why ? T('star_to_fibre.py says (in Chinese): ', '原因：') + esc(why)
        : ended ? esc(tr(ended)) : T('Ask Claude for the reason.', '原因问 Claude。')) + '</div>';
    return h + '</div>';
  }

  source(s) {
    // 2026-12-21: where a star not in the local list came from (main.js: SIMBAD, looked up before, typed in), and its
    // coordinates both ways, so that a slip is seen before Track
    const pos = () => 'RA ' + hms(s.ra) + ' (' + s.ra.toFixed(4) + '°), Dec ' + dms(s.dec) + ' (' + s.dec.toFixed(4) + '°)';
    if (s.typed) return '<div class="legend" style="color:var(--warn)">' + T('Typed in: ', '手输坐标：') + pos() + '</div>';
    const l = s.looked_up;
    if (!l) return '';
    if (l.local) return '<div class="legend">' + T('Found in SIMBAD' + (l.main_id ? ' as ' + esc(l.main_id) : '') + ': this star of the local list',
      'SIMBAD 查到' + (l.main_id ? '（' + esc(l.main_id) + '）' : '') + '：就是本地星表里的这颗') + '</div>';
    const when = l.t ? new Date(l.t * 1000).toLocaleString() : '';
    return '<div class="legend">' + T('From SIMBAD', '来自 SIMBAD') + (l.server ? ' (' + esc(l.server) + ')' : '') + (when ? T(', ', '，') + when : '') +
      T(': ', '：') + pos() + '</div>';
  }

  show(b, on, how = '') { const d = on ? how : 'none'; if (b.style.display !== d) b.style.display = d; }

  renderBar(f) {
    const run = !!(this.cmd && this.cmd.running) || this.starting || this.stopping;
    let t = '', ask = '';
    if (run) {
      const k = f ? this.progress(f) : 0;
      const cmd = this.cmd || {};
      const name = (cmd.running && cmd.star && cmd.star.name) || (this.star && this.star.name) || T('a star', '一颗星');
      t = this.stopping ? T('Stopping…', '正在停…')
        : (cmd.preparing || !cmd.running) ? T('Preparing to track ', '准备跟踪 ') + name + T(': ', '：') + tr(cmd.preparing || 'starting')
        : T('Star to fibre, ', '从星到光纤：') + name + T(': ', '：') + (k >= ALL_DONE ? T('light in the fibre', '星光进光纤了')
          : steps()[Math.max(0, Math.min(ALL_DONE - 1, k))]);
      if (!this.stopping && cmd.running && !cmd.preparing) ask = this.waiting(f);
    }
    if (ask) t += T(' — ', ' —— ') + ask;
    if (t !== this.lastBar) { this.barText.textContent = t; this.lastBar = t; this.bar.classList.toggle('ask', !!ask); }
    const sl = T('Stop tracking', '停止跟踪');
    if (this.barStop.textContent !== sl) this.barStop.textContent = sl;
    this.show(this.bar, run, 'flex');
    if (this.barStop.disabled !== this.stopping) this.barStop.disabled = this.stopping;
  }

  render() {
    const f = this.getFrame();
    this.renderBar(f);
    if (!this.star) { this.show(this.el, false); return; }
    this.show(this.el, true, 'flex');
    const c = this.card, s = this.star;
    const run = !!(this.cmd && this.cmd.running) || this.starting;
    let h = '<h3>' + esc(s.name) + '</h3>';
    h += '<div class="legend">' + T('mag ', '星等 ') + (s.mag ?? '?') + (s.also && s.also.length ? ' · ' + esc(s.also.join(', ')) : '') + '</div>';
    h += this.source(s);
    let canTrack = false;
    if (!c) h += '<div>' + T('Checking…', '检查中…') + '</div>';
    else {
      const mine = this.cmd && this.cmd.star && Math.abs(this.cmd.star.ra - s.ra) < 1e-6 && Math.abs(this.cmd.star.dec - s.dec) < 1e-6;
      const showRun = run || (mine && this.cmd.exit !== null);
      // 2026-12-18: a run's ten steps first, above the checks, so that they are seen without scrolling the card
      if (showRun) h += this.runPart(f, run);
      h += '<div>' + T('Altitude ', '高度 ') + c.alt_deg.toFixed(1) + T('°, azimuth ', '°，方位 ') + c.az_deg.toFixed(1) + '°</div>';
      if (c.state === 'unreachable') h += '<div style="color:var(--alarm)">' + T('Out of reach: ', '够不着：') + tr(c.why) + '</div>';
      else {
        h += '<div>' + T('Can be tracked ', '还能跟踪 ') + fmtMin(c.minutes_left) + (c.leaving ? ' <b style="color:var(--warn)">' + T('(leaving soon)', '（快要出范围了）') + '</b>' : '') + '</div>';
        h += '<div>' + (c.state === 'ready' ? T('Ready: every robot is within 3°', '就绪：每台离星都在 3° 以内') : c.turns.map(t => tr(t.text)).join('<br>')) + '</div>';
        if (c.deputy_move_m !== null && c.deputy_move_m !== undefined && c.deputy_move_m > 0.005)
          h += '<div>' + f.order.filter(n => n !== 'Navis' && f.robots[n].status === 'active').join(T(', ', '、')) +
            T(' has to move ' + c.deputy_move_m.toFixed(2) + ' m around Navis', ' 要绕着 Navis 挪 ' + c.deputy_move_m.toFixed(2) + ' 米') + '</div>';
        h += '<div style="margin-top:6px">';
        for (const k of c.checks) h += '<div class="check ' + (k.ok ? 'ok' : (k.blocking ? 'no' : 'warn')) + '">' + tr(k.text) + '</div>';
        h += '</div>';
        // after a run has ended, Track again goes on from where it stopped (star_to_fibre.py skips what is done)
        if (!run && c.allowed) {
          if (c.switch) h += '<div style="color:var(--warn);margin-top:6px">' + tr(c.confirm) + '</div>';
          canTrack = true;
        }
      }
    }
    if (this.msg.length) h += '<div style="color:var(--warn);margin-top:6px">' + this.msg.map(tr).join(' ') + '</div>';
    if (h !== this.lastInfo) { this.info.innerHTML = h; this.lastInfo = h; }
    this.show(this.bTrack, canTrack);
    // 2026-12-20: also while any robot tracks: after a run has ended (it leaves them tracking), or before switching
    const tracking = !!f && f.order.some(n => f.robots[n] && f.robots[n].status === 'active' && f.robots[n].loop_status === 4);
    this.show(this.bStop, run || this.stopping || tracking);
    const busy = this.starting || this.stopping;
    if (this.bTrack.disabled !== busy) this.bTrack.disabled = busy;
    const label = this.starting ? T('Starting…', '正在启动…') : T('Track this star into the fibre', '跟踪这颗星，导入光纤');
    if (this.bTrack.textContent !== label) this.bTrack.textContent = label;
    const ls = T('Stop (normal stop, not the emergency stop)', '停（普通停止，不是急停）'), lc = T('Close', '关闭');
    if (this.bStop.textContent !== ls) this.bStop.textContent = ls;
    if (this.bClose.textContent !== lc) this.bClose.textContent = lc;
    if (this.bStop.disabled !== this.stopping) this.bStop.disabled = this.stopping;
  }

  async click(e) {
    const b = e.target && e.target.closest ? e.target.closest('button[data-act]') : null;
    const act = b && b.dataset.act;
    if (!act) return;
    if (act === 'close') { this.close(); return; }
    const f = this.getFrame();
    if (!f || !f.cmd_port) return;
    if (act === 'track') {
      if (this.starting || this.stopping) return;
      if (performance.now() - this.shownAt < 500) return;      // no double click into it
      await this.post(f.cmd_port, 'track', { ra: this.star.ra, dec: this.star.dec, name: this.star.name });
    } else if (act === 'stop') {
      if (this.stopping) return;
      await this.post(f.cmd_port, 'stop', {});
    }
  }

  async post(port, what, body) {
    // the command program's answer ({ok, message}) is given back (2026-12-20: the Robots panel shows it)
    const flag = what === 'stop' ? 'stopping' : 'starting';
    this[flag] = true;
    this.render();
    if (this.onCommand) this.onCommand();
    let d = null;
    try {
      const r = await fetch('http://127.0.0.1:' + port + '/' + what, {
        method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: JSON.stringify(Object.assign({ token: window.PYXIS_TOKEN }, body)) });
      d = await r.json();
      // a Track refused because of a Stop pressed meanwhile: keep its 'Not started: stopped from the window'
      if (what === 'stop') this.msg = d.ok ? (this.msg.length && this.msg[0].startsWith('Not started') ? this.msg.concat(['Stopped.']) : ['Stopped.']) : [d.message || 'refused'];
      else this.msg = d.ok ? [] : [d.message || 'refused'];
    } catch (err) { this.msg = ['The command program does not answer.']; d = { ok: false, message: 'The command program does not answer.' }; }
    this[flag] = false;
    await this.pollCommand(port);
    this.render();
    return d;
  }

  async pollCommand(port) {
    if (!port) { this.cmd = null; this.renderBar(this.getFrame()); if (this.onCommand) this.onCommand(); return; }
    try {
      const r = await fetch('http://127.0.0.1:' + port + '/status', { method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: JSON.stringify({ token: window.PYXIS_TOKEN }) });
      this.cmd = await r.json();
    } catch (err) { this.cmd = null; }
    this.renderBar(this.getFrame());
    if (this.onCommand) this.onCommand();
  }
}
