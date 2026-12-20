// The Robots panel (2026-12-20): Stop for all robots or for one, at any time, and the X, Y, Z jog of the deputy.
//
// Stop goes through the same Picker.post() as the card's and the run bar's Stop (one 'stopping' for all three): the
// command program ends a run started from this window and runs star_to_fibre.py stop [--robot NAME]. It is greyed
// out only while a Stop is on its way; nothing else holds it back (no run, jog off, emergency stop, panel not running,
// state program gone: it still gets through). No confirmation, no delay.
//
// The jog: the robot moves only while a button is held down with the mouse or a finger. The first request starts it,
// the same id every 0.2 s keeps it going; let go (or the window loses the focus, the page is hidden, the button is
// greyed out, the frame gets old, an emergency stop shows) and /jog_stop goes out. The command program also lets go by
// itself when the keep-alives stop for 1 s. No key does anything here: a key let go while the focus is elsewhere is
// never heard. The page greys the buttons out by its own reading of the frame; the command program decides.
//
// The buttons are made once and never replaced (as in pick.js): a click must not be lost to a redraw.
import { T, tr } from './i18n.js';

const AXES = [['x', 'X', '−', '+'], ['y', 'Y', '−', '+'], ['z', 'Z', '↓', '↑']];

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function setText(e, t) { if (e.textContent !== t) e.textContent = t; }
function setDisabled(b, d) { if (b.disabled !== d) b.disabled = d; }
function show(e, on, how = '') { const d = on ? how : 'none'; if (e.style.display !== d) e.style.display = d; }

export class Motion {
  constructor(root, picker, getFrame, robots, isFresh) {
    this.root = root;
    this.picker = picker;
    this.getFrame = getFrame;
    this.isFresh = isFresh;            // the frame is new and the state program connected (as the grey 'Not connected')
    this.robots = robots;              // the Robot objects of the scene (for the arrows)
    this.rows = {};                    // name -> {row, state, stop}
    this.rowKey = '';
    this.speed = null;                 // chosen speed (mm/s); the command program's default until a button is pressed
    this.jog = null;                   // the jog going on: {id, body, btn, start, timer, ended}
    this.note = null;                  // {text, until}: the last answer worth showing
    this.hover = false;
    root.innerHTML = '';
    this.title = el('div', 'title');
    this.stopAll = el('button', 'stopall');
    this.stopAll.dataset.act = 'stopall';
    this.rowBox = el('div', 'rows');
    this.jogBox = el('div', 'jog');
    this.jogTitle = el('div', 'title2');
    const sp = el('div', 'row');
    this.speedLabel = el('span', 'lbl');
    sp.append(this.speedLabel);
    this.speedButtons = [];
    root.append(this.title, this.stopAll, this.rowBox, this.jogBox);
    this.jogBox.append(this.jogTitle, sp);
    for (const v of [1, 3, 5]) {          // relabelled from /status once it is known
      const b = el('button', 'speed', String(v));
      b.dataset.speed = String(v);
      b.tabIndex = -1;
      sp.append(b);
      this.speedButtons.push(b);
    }
    sp.append(el('span', 'unit', 'mm/s'));
    this.jogButtons = [];
    for (const [axis, name, minus, plus] of AXES) {
      const r = el('div', 'row');
      r.append(el('span', 'lbl axis', name));
      for (const [dir, text] of [[-1, minus], [1, plus]]) {
        const b = el('button', 'jogb', text);
        b.dataset.jog = '1';
        b.dataset.axis = axis;
        b.dataset.dir = String(dir);
        b.tabIndex = -1;
        b.addEventListener('pointerdown', e => this.down(e, b));
        for (const ev of ['pointerup', 'pointercancel', 'lostpointercapture']) b.addEventListener(ev, () => this.letGo(ev));
        b.addEventListener('contextmenu', e => e.preventDefault());
        r.append(b);
        this.jogButtons.push(b);
      }
      this.jogBox.append(r);
    }
    this.noteEl = el('div', 'note');
    root.append(this.noteEl);
    root.addEventListener('click', e => this.click(e));
    this.jogBox.addEventListener('pointerenter', () => { this.hover = true; this.update(); });
    this.jogBox.addEventListener('pointerleave', () => { this.hover = false; this.update(); });
    window.addEventListener('blur', () => this.letGo('blur'));
    document.addEventListener('visibilitychange', () => { if (document.hidden) this.letGo('hidden', true); });
    window.addEventListener('pagehide', () => this.letGo('pagehide', true));
    this.relabel();
  }

  // ------------------------------------------------------------------ what the panel shows
  cmd() { return this.picker.cmd; }
  port() { const f = this.getFrame(); return f && f.cmd_port; }
  available() { return !!(this.port() && window.PYXIS_TOKEN); }       // never in a replay: no command program there
  jogRobot() { const j = this.cmd() && this.cmd().jog; return (j && j.robots && j.robots[0]) || 'Sinistra'; }

  relabel() {
    setText(this.title, T('Robots', '机器人'));
    setText(this.stopAll, this.picker.stopping ? T('Stopping…', '正在停…') : T('Stop all robots', '全部停下'));
    setText(this.jogTitle, T('Move ', '挪动 ') + this.jogRobot());
    setText(this.speedLabel, T('Speed', '速度'));
    for (const r of Object.values(this.rows)) setText(r.stop, T('Stop', '停'));
  }

  ensureRows(f) {
    const act = f.order.filter(n => f.robots[n] && f.robots[n].status === 'active');
    const key = act.join(',');
    if (key === this.rowKey) return;
    this.rowKey = key;
    this.rowBox.innerHTML = '';
    this.rows = {};
    for (const n of act) {
      const row = el('div', 'rrow'), name = el('span', 'nm', n), state = el('span', 'st'), stop = el('button', 'stop1', T('Stop', '停'));
      stop.dataset.act = 'stop1';
      stop.dataset.robot = n;
      row.append(name, state, stop);
      this.rowBox.append(row);
      this.rows[n] = { row, state, stop };
    }
  }

  // why the jog buttons are greyed out now, by the page's own reading; '' if they can be pressed
  whyNot(f, fresh) {
    const c = this.cmd(), r = this.jogRobot();
    if (!c) return 'The command program does not answer.';
    const j = c.jog;
    if (!j || !j.allowed) return (j && j.why_off) || 'Jog from this window is off (allow_jog = false in view3d_config.toml)';
    if (!fresh) return 'Not connected';
    if (!f.panel.running) return 'The panel is not running';
    if (f.panel.estop_active) return 'Emergency stop pressed';
    if (this.picker.starting || this.picker.stopping || c.preparing) return 'Another command from this window is still running';
    const rb = f.robots[r];
    if (!rb || rb.reply !== 'ok') return r + "'s robot control does not answer";
    const loop = rb.loop_status, st = rb.st_status;
    if (loop === 4 && (st === 1 || st === 2)) return r + ' is levelling or turning to its star: wait until it tracks';
    if (loop === 4 && st !== 3) return r + ' is in ROBOT_TRACK but not in the closed loop';
    if (loop === 1) return r + "'s control loop is idle: Track starts it";
    if (loop !== 2 && loop !== 4) return r + ' is in ' + ({ 3: 'ROBOT_RESONANCE', 5: 'ROBOT_DISCONNECT' }[loop] || 'state ' + loop) + ': it cannot be jogged now';
    const a = (f.align || {})[r] || {};
    if (a.on) return 'Pupil alignment is moving ' + r;
    if (a.range_moving) return r + ' is being moved to a distance';
    return '';
  }

  update() {
    const f = this.getFrame();
    const on = !!(f && this.available());
    show(this.root, on, 'block');
    if (!on) { if (this.jog) this.letGo('no command program'); return; }
    this.ensureRows(f);
    this.relabel();
    const fresh = this.isFresh();
    const stopping = !!this.picker.stopping;
    setDisabled(this.stopAll, stopping);
    const c = this.cmd();
    const alone = (c && c.stop_robots) || f.order.filter(n => n === 'Navis' || n === f.deputy);
    for (const [n, r] of Object.entries(this.rows)) {
      const rb = f.robots[n] || {};
      setText(r.state, rb.reply === 'no reply' ? tr('No reply') : tr(rb.label || ''));
      show(r.stop, alone.includes(n), '');
      setDisabled(r.stop, stopping);
    }
    // the jog
    const j = c && c.jog;
    const speeds = (j && j.speeds) || [1, 3, 5];
    if (this.speed === null || !speeds.includes(this.speed)) this.speed = (j && j.default) || speeds[Math.min(1, speeds.length - 1)];
    this.speedButtons.forEach((b, i) => {
      const v = speeds[i];
      show(b, v !== undefined, '');
      if (v === undefined) return;
      if (b.dataset.speed !== String(v)) { b.dataset.speed = String(v); b.textContent = String(v); }
      b.classList.toggle('on', v === this.speed);
    });
    const why = this.whyNot(f, fresh);
    for (const b of this.jogButtons) setDisabled(b, !!why);
    // a jog that goes on: let go when its button is greyed out, the frame is old, or an emergency stop shows
    if (this.jog && (why || !fresh || f.panel.estop_active)) this.letGo('greyed out');
    // the arrows in the scene: over the jog buttons or while a jog goes on
    const robot = this.robots[this.jogRobot()], rb = f.robots[this.jogRobot()] || {};
    const known = rb.heading_from && rb.heading_from !== 'none';
    if (robot && robot.setJogArrows) robot.setJogArrows((this.hover || !!this.jog) && known && !why);
    // the line under it: the last answer for a while, else why it cannot move, else what a press does
    let text = '';
    if (this.note && performance.now() < this.note.until) text = this.note.text;
    else if (why) text = tr(why);
    else {
      text = rb.loop_status === 4 ? T('Tracking goes on while it moves', '挪的时候跟踪不会断') : T('Not tracking: it simply moves', '没在跟踪，只是平移');
      if (!known) text += T('. Heading not known: no arrows drawn', '。朝向不知道，箭头不画');
    }
    setText(this.noteEl, text);
  }

  say(text, seconds = 8) { this.note = { text, until: performance.now() + seconds * 1000 }; this.update(); }

  // ------------------------------------------------------------------ Stop
  async click(e) {
    const b = e.target && e.target.closest ? e.target.closest('button') : null;
    if (!b) return;
    if (b.dataset.speed) { this.speed = parseFloat(b.dataset.speed); this.update(); return; }
    const act = b.dataset.act;
    if (act !== 'stopall' && act !== 'stop1') return;
    if (this.picker.stopping || !this.port()) return;
    if (this.jog) this.letGo('Stop');
    const body = act === 'stop1' ? { robot: b.dataset.robot } : {};
    const d = await this.picker.post(this.port(), 'stop', body);
    this.say(tr((d && d.message) || 'refused'));
  }

  // ------------------------------------------------------------------ the jog
  send(what, body, keepalive = false) {
    const port = this.port();
    if (!port) return Promise.resolve(null);
    return fetch('http://127.0.0.1:' + port + '/' + what, {
      method: 'POST', headers: { 'Content-Type': 'text/plain' }, keepalive,
      body: JSON.stringify(Object.assign({ token: window.PYXIS_TOKEN }, body)) })
      .then(r => r.json()).catch(() => null);
  }

  down(e, b) {
    if (e.button !== 0 || b.disabled || this.jog) return;
    e.preventDefault();
    try { b.setPointerCapture(e.pointerId); } catch (err) { /* the press still counts */ }
    const id = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now()).replace(/-/g, '');
    const jc = (this.cmd() && this.cmd().jog) || {};
    // Z never faster than z_max (the command program holds to it as well)
    const speed = b.dataset.axis === 'z' && jc.z_max ? Math.min(this.speed, jc.z_max) : this.speed;
    const body = { id, robot: this.jogRobot(), axis: b.dataset.axis, dir: parseInt(b.dataset.dir, 10), speed };
    const j = { id, body, btn: b, timer: null, ended: false };
    this.jog = j;
    b.classList.add('held');
    j.start = this.send('jog', body).then(d => {
      if (!d || !d.ok) { this.say(tr((d && d.message) || 'The command program does not answer.')); this.letGo('refused'); return d; }
      if (!j.ended) j.timer = setInterval(() => this.keep(j), 200);
      return d;
    });
    this.update();
  }

  keep(j) {
    if (j.ended) return;
    this.send('jog', j.body).then(d => {
      if (j.ended) return;
      if (!d || !d.ok) { this.say(tr((d && d.message) || 'The command program does not answer.')); this.letGo('ended'); }
    });
  }

  letGo(why, now = false) {
    const j = this.jog;
    if (!j || j.ended) return;
    j.ended = true;
    if (j.timer) clearInterval(j.timer);
    j.btn.classList.remove('held');
    this.jog = null;
    // after the press's own answer, so that it never arrives first; the page going away: at once as well (the command
    // program never begins a jog whose id it has already been told to let go)
    if (now) this.send('jog_stop', { id: j.id }, true);
    j.start.then(() => this.send('jog_stop', { id: j.id }, true));
    this.update();
  }
}
