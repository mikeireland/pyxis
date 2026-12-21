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
//
// Where the panel goes (2026-12-21: on the control PC it lay over the view buttons, cut off, and could not be moved):
// just under the panel at the top left, down to the camera strip, or past it to the bottom of the window if it needs
// the room (the camera strip then moves to its right); in a window lower still it scrolls (Stop all at its top). Its title line drags it anywhere in the window
// (kept in this browser); a double click on the title line puts it back.
//
// The two safety switches (2026-12-21, Shan: no more editing the config): "Track: OFF/ON" (the card's Track button) and
// "Jog: OFF/ON" (the X/Y/Z jog). The command program holds them; they start off every time the view is opened (allow_tracking and
// allow_jog of the config are only where they start). Switching one on opens a dialog that says what it lets the
// robots do and asks to confirm (Cancel has the focus; Esc, or a click beside it, cancels; its button can be pressed
// only after 0.6 s); off is one click, at once. Stop needs no switch.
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
    this.title = el('span', 'title');
    this.stopAll = el('button', 'stopall');
    this.stopAll.dataset.act = 'stopall';
    this.rowBox = el('div', 'rows');
    // the two safety switches, each on the line of what it is for (no line more: the panel stays clear of the others
    // at 768 px): tracking beside the panel's title, the jog beside "Move Sinistra"
    this.sw = {};
    for (const name of ['tracking', 'jog']) {
      const b = el('button', 'sw off');
      b.dataset.sw = name;
      b.tabIndex = -1;
      this.sw[name] = { b };
    }
    this.swBusy = false;
    this.makeDialog();
    const head = el('div', 'hrow head');
    head.append(this.title, this.sw.tracking.b);
    this.head = head;
    this.placed = null;                     // {left, top} where it was dragged to; null: under the top left panel
    try { this.placed = JSON.parse(localStorage.getItem('pyxis.robotsPanel') || 'null'); } catch (err) { this.placed = null; }
    this.autoTop = null;
    head.addEventListener('pointerdown', e => this.dragStart(e));
    head.addEventListener('dblclick', e => { if (!e.target.closest('button')) { this.placed = null; this.savePlace(); this.layout(); } });
    window.addEventListener('resize', () => this.layout());
    this.jogBox = el('div', 'jog');
    this.jogTitle = el('span', 'title2');
    const jhead = el('div', 'hrow jh');
    jhead.append(this.jogTitle, this.sw.jog.b);
    const sp = el('div', 'row');
    this.speedLabel = el('span', 'lbl');
    sp.append(this.speedLabel);
    this.speedButtons = [];
    root.append(head, this.stopAll, this.rowBox, this.jogBox);
    this.jogBox.append(jhead, sp);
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
    const ht = T('Drag to move it; double click: back to its place', '拖动可以挪开；双击回到原位');
    if (this.head.title !== ht) this.head.title = ht;
    setText(this.stopAll, this.picker.stopping ? T('Stopping…', '正在停…') : T('Stop all robots', '全部停下'));
    setText(this.jogTitle, T('Move ', '挪动 ') + this.jogRobot());
    setText(this.speedLabel, T('Speed', '速度'));
    for (const r of Object.values(this.rows)) setText(r.stop, T('Stop', '停'));
    if (this.dlg.name) this.fillDialog();
  }

  // ------------------------------------------------------------------ where the panel goes
  layout() {
    const r = this.root;
    if (r.style.display === 'none') return;
    const H = window.innerHeight, W = window.innerWidth, m = 8;
    const box = id => { const e = document.getElementById(id); return e && getComputedStyle(e).display !== 'none' ? e.getBoundingClientRect() : null; };
    const cs = getComputedStyle(r), px = k => parseFloat(cs[k]) || 0;
    const frame = px('borderTopWidth') + px('borderBottomWidth'), pad = px('paddingTop') + px('paddingBottom');
    const need = r.scrollHeight + frame;      // its whole height, border included (scrollHeight has the padding)
    let left = m, top, bottom = H - m;
    if (this.placed) {                         // where it was dragged, but whole inside the window if it can be
      left = Math.max(0, Math.min(this.placed.left, W - r.offsetWidth));
      top = Math.max(32, Math.min(this.placed.top, H - m - need));
    } else {
      const c = document.getElementById('controls');
      // while the star name list is open the top left panel is longer for a moment: the panel stays where it was
      if (!(c && c.classList.contains('suggesting') && this.autoTop !== null)) {
        const cb = box('controls');
        this.autoTop = Math.round((cb ? cb.bottom : 56) + m);
      }
      top = this.autoTop;
      const cams = box('cams');
      if (cams && cams.top - m - top >= need) bottom = cams.top - m;     // clear of the camera strip when it fits
    }
    // down over the camera strip (a low window): the strip moves to its right, so that no picture is under it
    const ce = document.getElementById('cams');
    if (ce) {
      const ct = ce.getBoundingClientRect().top;
      const over = !this.placed && top + Math.min(need, Math.max(60, bottom - top)) > ct - m;
      const cl = over ? (left + r.offsetWidth + m) + 'px' : '', cw = over ? 'calc(100% - 590px - ' + (r.offsetWidth + m) + 'px)' : '';
      if (ce.style.left !== cl) ce.style.left = cl;
      if (ce.style.maxWidth !== cw) ce.style.maxWidth = cw;
    }
    const room = Math.max(60, bottom - top);  // its whole height may be this much
    const set = (k, v) => { if (r.style[k] !== v) r.style[k] = v; };
    set('left', left + 'px');
    set('top', top + 'px');
    set('bottom', 'auto');
    set('maxHeight', (room - frame - pad) + 'px');      // max-height is of the content (box-sizing: content-box)
    set('overflowY', need > room + 0.5 ? 'auto' : 'visible');
  }

  dragStart(e) {
    if (e.button !== 0 || e.target.closest('button')) return;
    e.preventDefault();
    const r = this.root.getBoundingClientRect(), x0 = e.clientX, y0 = e.clientY;
    const move = ev => { this.placed = { left: Math.round(r.left + ev.clientX - x0), top: Math.round(r.top + ev.clientY - y0) }; this.layout(); };
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); this.savePlace(); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  }

  savePlace() {
    try {
      if (this.placed) localStorage.setItem('pyxis.robotsPanel', JSON.stringify(this.placed));
      else localStorage.removeItem('pyxis.robotsPanel');
    } catch (err) { /* not kept: no harm */ }
  }

  // ------------------------------------------------------------------ the two safety switches
  switches() { const c = this.cmd(); return (c && c.switches) || null; }

  renderSwitches() {
    const sw = this.switches();
    const names = { tracking: T('Track', '跟踪'), jog: T('Jog', '点动') };
    for (const [name, { b }] of Object.entries(this.sw)) {
      const on = !!(sw && sw[name]);
      setText(b, names[name] + T(': ', '：') + (!sw ? '?' : (on ? T('ON', '开') : T('OFF', '关'))));
      b.classList.toggle('on', on);
      b.classList.toggle('off', !on);
      setDisabled(b, !sw || this.swBusy);
      const what = name === 'tracking' ? T('The card\'s "Track this star into the fibre" button', '星卡片上的「跟踪这颗星，导入光纤」按钮')
        : T('The X/Y/Z jog below', '下面的 X/Y/Z 点动');
      const tip = what + T('. ', '。') + (!sw ? T('The command program does not answer', '命令程序没回话')
        : on ? T('On: click to switch it off', '开着：点一下就关') : T('Off: click to switch it on (asks first)', '关着：点一下打开（会先问你）')) +
        T('. Off every time the view is opened; Stop needs no switch.', '。每次打开视图都是关的；「停」不受开关限制。');
      if (b.title !== tip) b.title = tip;
    }
  }

  makeDialog() {
    const d = el('div');
    d.id = 'confirm';
    d.setAttribute('role', 'dialog');
    d.setAttribute('aria-modal', 'true');
    const box = el('div', 'box');
    this.dlg = { root: d, box, h: el('h3'), what: el('div', 'what'), list: el('ul'), foot: el('div', 'foot'),
      no: el('button', 'no'), yes: el('button', 'yes'), name: null, timer: null };
    const btns = el('div', 'btns');
    this.dlg.no.dataset.dlg = 'no';
    this.dlg.yes.dataset.dlg = 'yes';
    btns.append(this.dlg.no, this.dlg.yes);
    box.append(this.dlg.h, this.dlg.what, this.dlg.list, this.dlg.foot, btns);
    d.append(box);
    document.body.appendChild(d);
    d.addEventListener('click', e => {
      const b = e.target && e.target.closest ? e.target.closest('button[data-dlg]') : null;
      if (b && b.dataset.dlg === 'yes') { if (!b.disabled) this.confirmed(); return; }
      if (b || e.target === d) this.closeDialog();          // Cancel, or a click beside the box
    });
    // Esc cancels; nothing else reaches the page while it is open (Enter does not switch anything on)
    window.addEventListener('keydown', e => {
      if (!this.dlg.name) return;
      if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); this.closeDialog(); }
      else if (e.key === 'Enter' && document.activeElement !== this.dlg.no) { e.preventDefault(); e.stopImmediatePropagation(); }
    }, true);
  }

  fillDialog() {
    const g = this.dlg, r = this.jogRobot(), j = (this.cmd() && this.cmd().jog) || {};
    const top = Math.max(...((j.speeds && j.speeds.length) ? j.speeds : [5])), zt = j.z_max || 3;
    const items = [];
    if (g.name === 'tracking') {
      setText(g.h, T('Switch on tracking from this window?', '打开这个窗口的跟踪？'));
      setText(g.what, T('Once it is on, the "Track this star into the fibre" button of a star\'s card makes the robots move by ' +
        'themselves: they level, turn to the star and track it, then go on to the pupil alignment, the search, the fine lock ' +
        'and the fibre.',
        '打开以后，星卡片上的「跟踪这颗星，导入光纤」按钮就能按了。按下去机器人会自己动：调平、转向星、跟踪，' +
        '再一路做光瞳对准、搜索、细锁，直到光进光纤。'));
      items.push(T('Nobody and nothing in the way of the robots', '机器人周围没有人、没有挡路的东西'));
    } else {
      setText(g.h, T('Switch on the X/Y/Z jog?', '打开 X/Y/Z 点动？'));
      setText(g.what, T('Once it is on, holding an X, Y or Z button moves ' + r + ' (at most ' + top + ' mm/s, Z at most ' + zt +
        ' mm/s); letting go stops it.', '打开以后，按住 X、Y、Z 按钮 ' + r + ' 就会动（最快 ' + top + ' mm/s，Z 最快 ' + zt + ' mm/s），松手就停。'));
      items.push(T('Nobody and nothing in the way of ' + r, r + ' 周围没有人、没有挡路的东西'));
    }
    items.push(T('The emergency stop is at hand, and the panel is running', '急停就在手边，面板在运行'));
    const key = items.join('|');
    if (g.list.dataset.key !== key) {
      g.list.dataset.key = key;
      g.list.innerHTML = '';
      for (const t of items) g.list.append(el('li', '', t));
    }
    setText(g.foot, T('Check these first. It can be switched off again with one click at any time, and it is off again ' +
      'every time the view is opened.', '先确认上面这些。之后随时点一下就能关；每次重新打开三维视图，它也会自动回到关。'));
    setText(g.no, T('Cancel', '取消'));
    setText(g.yes, T('Switch on', '确认打开'));
  }

  openDialog(name) {
    const g = this.dlg;
    g.name = name;
    this.fillDialog();
    g.yes.disabled = true;                  // no double click straight into it
    clearTimeout(g.timer);
    g.timer = setTimeout(() => { g.yes.disabled = false; }, 600);
    g.root.style.display = 'block';
    g.no.focus();
  }

  closeDialog() {
    const g = this.dlg;
    g.name = null;
    clearTimeout(g.timer);
    g.root.style.display = 'none';
  }

  async confirmed() {
    const name = this.dlg.name;
    this.closeDialog();
    if (name) await this.setSwitch(name, true);
  }

  async setSwitch(name, on) {
    if (this.swBusy || !this.port()) return;
    const running = !!(this.cmd() && this.cmd().running);
    if (!on && name === 'jog' && this.jog) this.letGo('switched off');
    this.swBusy = true;
    this.renderSwitches();
    const body = { name, on };
    if (on) body.confirmed = true;          // only from the dialog
    const d = await this.send('switch', body);
    this.swBusy = false;
    await this.picker.pollCommand(this.port());
    if (this.picker.star) this.picker.ask();        // the card's checks again, with the switch as it is now
    if (!d || !d.ok) this.say(tr((d && d.message) || 'The command program does not answer.'));
    else if (!on && name === 'tracking' && running)
      this.say(T('Tracking switched off: no new Track. The run going on goes on; Stop ends it.',
        '跟踪开关关掉了：不能再开始新的跟踪。正在跑的不受影响，要停请按「停」。'), 10);
    this.update();
    // the card's checks once more when the state program has had the switch (it gets it within a second)
    if (this.picker.star) setTimeout(() => { if (this.picker.star) this.picker.ask(); }, 1200);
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
    if (c.switches && !c.switches.jog) return T('The jog switch is off (above)', '点动开关关着（在上面打开）');
    if (!j || !j.allowed) return (j && j.why_off) || 'Jog from this window is off: switch it on in the Robots panel';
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
    if (on) this.layout();
    if (!on) { if (this.jog) this.letGo('no command program'); if (this.dlg.name) this.closeDialog(); return; }
    this.ensureRows(f);
    this.relabel();
    this.renderSwitches();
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
    if (b.dataset.sw) {                     // a safety switch: off at once, on only through the dialog
      const sw = this.switches();
      if (!sw || this.swBusy) return;
      if (sw[b.dataset.sw]) this.setSwitch(b.dataset.sw, false);
      else this.openDialog(b.dataset.sw);
      return;
    }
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
