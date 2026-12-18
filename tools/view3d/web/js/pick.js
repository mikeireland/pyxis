// Pointing at a star: its card, the checks from the state program, and the one button that makes the robots move
// (plan 10). The button only asks view_command.py to start tools/night/autopilot.py, which goes from the star to its
// light in the fibre by itself (aggressive-optimisation branch); it sends no motion command. While it runs, the card
// and the run bar show its stages, what it is doing, and in yellow what a person has to do (bring the deputy where its
// LEDs are seen; a robot moved by hand is left alone until it is still).
//
// The buttons are made once and never replaced (only shown, hidden or relabelled): a click must not be lost because
// the card was redrawn between mouse down and mouse up (the review of 2026-12-18). The text above them is redrawn only
// when it changed, and it scrolls on its own: the buttons stay in sight. While a run of the command program goes on,
// a bar with its own Stop button stays on the screen, card open or not.
import { fmtMin } from './astro.js';
import { T, tr } from './i18n.js';

const STEPS_EN = ['Ready', 'Target', 'Tracking', 'LEDs', 'Pupil', 'Search', 'Fine lock', 'Fibre'];
const STEPS_ZH = ['就绪', '设目标', '跟踪', '看到灯', '光瞳', '搜索', '细锁', '进光纤'];
const steps = () => T(STEPS_EN, STEPS_ZH);
const LAST = STEPS_EN.length;            // all stages reached: the star is in the fibre
const say = x => (x ? T(x.en, x.zh) : '');
const esc = t => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;');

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
    this.barPrompt = document.createElement('div');       // what a person has to do, in yellow (the autopilot's prompt)
    this.barPrompt.className = 'prompt';
    this.barStop = button('stop', 'stop', 'Stop tracking');
    const words = document.createElement('div');
    words.className = 'words';
    words.append(this.barText, this.barPrompt);
    this.bar.append(words, this.barStop);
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

  ap() { const a = this.cmd && this.cmd.autopilot; return a && Array.isArray(a.stages) ? a : null; }

  progress(f) {
    // the autopilot's own stages (it looks at the servers 4 times a second); before it has written them, from what
    // the robots report
    const a = this.ap();
    if (a) { const i = a.stages.findIndex(x => !x.ok); return i < 0 ? LAST : i; }
    if (!f) return 0;
    const tg = f.target, s = this.cmd && this.cmd.star;
    const act = f.order.filter(n => f.robots[n].status === 'active');
    let k = 0;
    if (this.cmd && (this.cmd.running || this.cmd.exit !== null)) k = 1;
    if (k && tg && s && Math.abs(tg.ra_deg - s.ra) < 0.01 && Math.abs(tg.dec_deg - s.dec) < 0.01) k = 2;
    if (k >= 2 && act.some(n => (f.robots[n].st_status ?? 0) >= 1)) k = 3;
    if (k >= 2 && act.every(n => f.robots[n].loop_status === 4 && f.robots[n].st_status === 3)) k = 3;
    return Math.min(k, 3);
  }

  // what a person has to do now (yellow), and what the autopilot is doing
  prompt() { const a = this.ap(); return a && a.prompts && a.prompts.length ? a.prompts[0] : null; }
  doing() {
    const a = this.ap();
    if (!a) return '';
    if (a.in_fibre) return T('The star is in the fibre; everything is kept in place.', '星光在光纤里；一切保持着。');
    const d = (a.doing || []).slice().sort((x, y) => y.since - x.since)[0];
    if (d) return say(d);
    const st = a.stages.find(x => !x.ok);
    return st ? T(st.text_en, st.text_zh) : '';
  }

  show(b, on, how = '') { const d = on ? how : 'none'; if (b.style.display !== d) b.style.display = d; }

  renderBar(f) {
    const run = !!(this.cmd && this.cmd.running) || this.starting || this.stopping;
    let t = '';
    let p = null;
    if (run) {
      const k = this.progress(f);
      const cmd = this.cmd || {};
      const name = (cmd.running && cmd.star && cmd.star.name) || (this.star && this.star.name) || T('a star', '一颗星');
      p = this.stopping ? null : this.prompt();
      t = this.stopping ? T('Stopping…', '正在停…')
        : (cmd.preparing || !cmd.running) ? T('Preparing to track ', '准备跟踪 ') + name + T(': ', '：') + tr(cmd.preparing || 'starting')
        : T('Star to fibre, ', '星光进光纤：') + name + T(': ', '：') + (k >= LAST ? T('in the fibre', '在光纤里') : steps()[k]) +
          (this.doing() ? ' · ' + this.doing() : '');
    }
    const key = t + '|' + (p ? say(p) : '');
    if (key !== this.lastBar) {
      this.barText.textContent = t;
      this.barPrompt.textContent = p ? say(p) : '';
      this.barPrompt.style.display = p ? 'block' : 'none';
      this.lastBar = key;
    }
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
    let h = '<h3>' + s.name + '</h3>';
    h += '<div class="legend">' + T('mag ', '星等 ') + (s.mag ?? '?') + (s.also && s.also.length ? ' · ' + s.also.join(', ') : '') + '</div>';
    let canTrack = false;
    if (!c) h += '<div>' + T('Checking…', '检查中…') + '</div>';
    else {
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
        const mine = this.cmd && this.cmd.star && Math.abs(this.cmd.star.ra - s.ra) < 1e-6 && Math.abs(this.cmd.star.dec - s.dec) < 1e-6;
        if (run || (mine && this.cmd.exit !== null)) {
          const k = this.progress(f), a = this.ap();
          const blocked = i => a && a.stages[i] && a.stages[i].blocked;
          h += '<div class="steps">' + steps().map((x, i) => '<span class="' + (i < k ? 'done' : (i === k && run ? (blocked(i) ? 'now blocked' : 'now') : '')) + '">' + x + '</span>').join('') + '</div>';
          if (run && this.doing()) h += '<div class="doing">' + esc(this.doing()) + '</div>';
          const pr = run ? this.prompt() : null;
          if (pr) h += '<div class="prompt">' + esc(say(pr)) + '</div>';
          // 2026-12-18: why it ended, in the autopilot's own words (somebody stopped a robot: exit 4), else the command
          // program's (a Stop from this window, the emergency stop)
          const ended = a && a.ended, why = this.cmd && this.cmd.why;
          if (!run && this.cmd.exit) h += '<div style="color:var(--alarm)">' + T('Stopped at "', '停在“') + steps()[Math.max(0, Math.min(LAST - 1, k))] +
            T('". ', '”。') + (ended ? esc(say(ended)) : why ? esc(tr(why)) : T('Ask Claude for the reason.', '原因问 Claude。')) + '</div>';
        }
        // after a run has ended, Track starts again (the autopilot carries on from where things are)
        if (!run && c.allowed) {
          if (c.switch) h += '<div style="color:var(--warn);margin-top:6px">' + tr(c.confirm) + '</div>';
          canTrack = true;
        }
      }
    }
    if (this.msg.length) h += '<div style="color:var(--warn);margin-top:6px">' + this.msg.map(tr).join(' ') + '</div>';
    if (h !== this.lastInfo) { this.info.innerHTML = h; this.lastInfo = h; }
    this.show(this.bTrack, canTrack);
    this.show(this.bStop, run || this.stopping);
    const busy = this.starting || this.stopping;
    if (this.bTrack.disabled !== busy) this.bTrack.disabled = busy;
    const label = this.starting ? T('Starting…', '正在启动…') : T('Track this star', '跟踪这颗星');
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
    const flag = what === 'stop' ? 'stopping' : 'starting';
    this[flag] = true;
    this.render();
    try {
      const r = await fetch('http://127.0.0.1:' + port + '/' + what, {
        method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: JSON.stringify(Object.assign({ token: window.PYXIS_TOKEN }, body)) });
      const d = await r.json();
      // a Track refused because of a Stop pressed meanwhile: keep its 'Not started: stopped from the window'
      if (what === 'stop') this.msg = d.ok ? (this.msg.length && this.msg[0].startsWith('Not started') ? this.msg.concat(['Stopped.']) : ['Stopped.']) : [d.message || 'refused'];
      else this.msg = d.ok ? [] : [d.message || 'refused'];
    } catch (err) { this.msg = ['The command program does not answer.']; }
    this[flag] = false;
    await this.pollCommand(port);
    this.render();
  }

  async pollCommand(port) {
    if (!port) { this.cmd = null; this.renderBar(this.getFrame()); return; }
    try {
      const r = await fetch('http://127.0.0.1:' + port + '/status', { method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: JSON.stringify({ token: window.PYXIS_TOKEN }) });
      this.cmd = await r.json();
    } catch (err) { this.cmd = null; }
    this.renderBar(this.getFrame());
  }
}
