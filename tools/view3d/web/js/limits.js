// The baseline limits (2026-12-21, Shan: the robots stand on three small boards; moved a little too far, a deputy goes
// over the edge). Two lines under "Baseline (m)" in the panel at the top left: the smallest and the largest distance
// from Navis the deputy may be (metres, coarse metrology, as "Baseline (m)"), Set, and where it is now.
//
// The state machine holds them (gui/fsm.py set_baseline_limits, kept in baseline_limits.json beside its config): its
// pupil alignment and its move to a distance keep to them, and so does the jog of the Robots panel (view_command.py).
// Set goes to the command program (/limits), which sets them there; in a replay there is none, and they only show.
// The two arcs on the ground (stages.js) are the same two numbers. Until they are set the state machine holds only to
// 0.5-2.5 m (the size of the boards is not known): the boxes are empty, the line says so, there are no arcs.
import { T, tr } from './i18n.js';

const $ = id => document.getElementById(id);

export class Limits {
  constructor(getFrame) {
    this.getFrame = getFrame;
    this.lo = $('limmin'); this.hi = $('limmax'); this.set = $('limset'); this.label = $('limlabel'); this.note = $('limnote');
    this.pending = null;        // {robot, min, max, until}: sent, until a frame shows them
    this.msg = null;            // {text, bad, until}
    this.busy = false;
    this.set.addEventListener('click', () => this.send());
    for (const i of [this.lo, this.hi]) i.addEventListener('keydown', e => { if (e.key === 'Enter') this.send(); });
  }

  robot(f) {
    const B = f && f.baseline;
    if (!B) return null;
    return B[f.deputy] ? f.deputy : Object.keys(B)[0] || null;
  }

  async send() {
    const f = this.getFrame(), r = this.robot(f);
    if (!f || !r || !f.cmd_port || this.busy) return;
    const lo = parseFloat(this.lo.value), hi = parseFloat(this.hi.value);
    if (!(lo >= 0.5 && hi <= 2.5 && hi - lo >= 0.02)) {
      this.msg = { text: T('Limits: 0.5 to 2.5 m, the smaller first, at least 2 cm apart', '限位：0.5 到 2.5 米，小的在前，至少差 2 厘米'), bad: true, until: performance.now() + 6000 };
      this.update();
      return;
    }
    this.busy = true;
    this.update();
    let d;
    try {
      const res = await fetch('http://127.0.0.1:' + f.cmd_port + '/limits', { method: 'POST', headers: { 'Content-Type': 'text/plain' },
        body: JSON.stringify({ token: window.PYXIS_TOKEN, robot: r, min_m: lo, max_m: hi }) });
      d = await res.json();
    } catch (err) { d = { ok: false, message: 'The command program does not answer.' }; }
    this.busy = false;
    if (d.ok) this.pending = { robot: r, min: lo, max: hi, until: performance.now() + 20000 };
    this.msg = { text: d.ok ? T('Set: ', '设好了：') + lo.toFixed(2) + '–' + hi.toFixed(2) + T(' m', ' 米') : tr(d.message || 'refused'),
                 bad: !d.ok, until: performance.now() + 8000 };
    this.lo.blur(); this.hi.blur();
    this.update();
  }

  update() {
    const f = this.getFrame(), r = this.robot(f);
    const row = $('limrow');
    row.style.display = r ? '' : 'none';
    this.note.style.display = r ? '' : 'none';
    if (!r) return;
    const b = f.baseline[r], now = performance.now();
    if (this.pending && (now > this.pending.until || (Math.abs(b.min_mm - this.pending.min * 1000) < 1 && Math.abs(b.max_mm - this.pending.max * 1000) < 1)))
      this.pending = null;
    const unset = b.from === 'default' && !this.pending;    // never set: the state machine holds only to 0.5-2.5 m
    const lo = this.pending ? this.pending.min : b.min_mm / 1000, hi = this.pending ? this.pending.max : b.max_mm / 1000;
    if (document.activeElement !== this.lo) this.lo.value = unset ? '' : lo.toFixed(2);
    if (document.activeElement !== this.hi) this.hi.value = unset ? '' : hi.toFixed(2);
    this.lo.placeholder = this.hi.placeholder = unset ? T('none', '未设') : '';
    const can = !!(f.cmd_port && window.PYXIS_TOKEN) && f.mode !== 'replay';
    this.lo.disabled = this.hi.disabled = !can;
    this.set.disabled = !can || this.busy;
    this.set.style.display = can ? '' : 'none';
    const lt = T('Limits', '限位');
    if (this.label.textContent !== lt) this.label.textContent = lt;
    this.label.title = T('The deputy must stay this far from Navis: its board. The pupil alignment, the move to a distance and the jog keep to it.',
                         '副镜离 Navis 只能在这个范围里（它的板子）。光瞳对准、走到某个距离、点动都守这个限位。');
    this.set.textContent = T('Set', '设定');
    let text, bad = false;
    const where = b.d_mm === null || b.d_mm === undefined ? '' : T(' (now ' + (b.d_mm / 1000).toFixed(2) + ' m)', '（现在 ' + (b.d_mm / 1000).toFixed(2) + ' 米）');
    if (this.msg && now < this.msg.until) { text = this.msg.text; bad = this.msg.bad; }
    else if (unset) { text = T('not set: nothing limited yet', '没设限位：现在不限制') + where; bad = true; }
    else if (b.d_mm === null || b.d_mm === undefined) text = T('now not measured (LEDs not updating), metres from Navis', '现在没测到（灯不更新）；单位是离 Navis 的米数');
    else if (b.outside) {
      bad = true;
      text = T('now ' + (b.d_mm / 1000).toFixed(2) + ' m: OUTSIDE, too ' + (b.outside === 'near' ? 'close' : 'far'),
               '现在 ' + (b.d_mm / 1000).toFixed(2) + ' 米：超出限位，太' + (b.outside === 'near' ? '近' : '远'));
    } else text = T('now ' + (b.d_mm / 1000).toFixed(2) + ' m: inside', '现在 ' + (b.d_mm / 1000).toFixed(2) + ' 米：在限位内');
    if (!(this.msg && now < this.msg.until) && b.trip && b.trip.age_s !== null && b.trip.age_s < 600) {
      bad = true;
      const what = b.trip.what === 'pupil alignment' ? T('pupil alignment', '光瞳对准') : T('move to a distance', '走距离');
      text += T(' · stopped the ' + what + ' ' + Math.round(b.trip.age_s / 60) + ' min ago', ' · ' + Math.round(b.trip.age_s / 60) + ' 分钟前停了' + what);
    }
    text = r + T(' ', '：') + text;
    if (this.note.textContent !== text) this.note.textContent = text;
    this.note.style.color = bad ? 'var(--alarm)' : 'var(--dim)';
  }
}
