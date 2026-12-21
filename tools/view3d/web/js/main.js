// The page: draws what the state program says, five frames a second. All judgements are in the frame.
import { Scene } from './scene.js';
import { Robot } from './robots.js';
import { Sky } from './sky.js';
import { Reach } from './reach.js';
import { Stages } from './stages.js';
import { drawSearch, drawFiber } from './plots.js';
import { Cams } from './cams.js';
import { Picker } from './pick.js';
import { Motion } from './motion.js';
import { Limits } from './limits.js';
import { altaz, fmtTime, fmtMin, minutesLeft, site } from './astro.js';
import { T, tr, lang, setLang, onLang } from './i18n.js';
import { parseCoords, hms, dms } from './coords.js';

const $ = id => document.getElementById(id);
const S = new Scene($('view'));
let frame = null, gotAt = 0, stars = [], sky = null, reach = new Reach(S), stages = null;
const robots = {};
let builtKey = '', previewMin = 0, hover = -1, hoverAt = 0, mouse = null, lastSkyT = 0;
let cams = null;

// ------------------------------------------------------------------ the connection to the state program
class Link {
  constructor() { this.ws = null; this.open = false; this.connect(); }
  connect() {
    this.ws = new WebSocket('ws://' + location.host + '/ws');
    this.ws.onopen = () => { this.open = true; };
    this.ws.onclose = () => { this.open = false; setTimeout(() => this.connect(), 1000); };
    this.ws.onerror = () => {};
    this.ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.type === 'card') picker.onCard(m);
      else if (m.type === 'lookup') onLookup(m);
      else if (m.type === 'baseline') { if (!m.ok) alert(tr(m.message)); }
      else if (m.robots) { frame = m; gotAt = performance.now(); onFrame(); }
    };
  }
  send(m) { if (this.open) this.ws.send(JSON.stringify(m)); }
}
const link = new Link();
const picker = new Picker($('card'), link, () => frame);
// 2026-12-20: the Robots panel, Stop and the X/Y/Z jog; the frame counts as fresh as the grey 'Not connected' says
const fresh = () => !!(frame && link.open && performance.now() - gotAt < 3000);
const motion = new Motion($('motion'), picker, () => frame, robots, fresh);
picker.onCommand = () => motion.update();
const limits = new Limits(() => frame);     // 2026-12-21: the baseline limits, under "Baseline (m)"
window.PYXIS = { get frame() { return frame; }, scene: S, robots, picker, motion, get limits() { return limits; }, get sky() { return sky; }, get lang() { return lang; } };   // for the tests

// ------------------------------------------------------------------ English / 中文 (i18n.js)
// the choice is kept by the state program (saved.json); ?lang= in the address wins and is not saved
const urlLang = new URLSearchParams(location.search).get('lang');
let pendingLang = null;              // a switch sent to the state program, until a frame says it took it
function langButton() {
  const b = $('langbtn');
  b.textContent = lang === 'zh' ? 'English' : '中文';
  b.title = lang === 'zh' ? '切换成英文' : 'Switch to Chinese';
}
$('langbtn').onclick = () => {
  const l = lang === 'zh' ? 'en' : 'zh';
  setLang(l);
  if (!urlLang) { pendingLang = { l, until: performance.now() + 4000 }; link.send({ type: 'lang', lang: l }); }
};
onLang(() => {
  langButton(); viewButtons(); prevLabel();
  builtKey = ''; lastSkyT = 0;           // the drawings with words are made again
  S.relabel(); if (cams) cams.relabel();
  picker.lastInfo = null; picker.lastBar = null; picker.render();
  motion.update();
  if (frame) onFrame();
});
if (urlLang) setLang(urlLang);
langButton();

fetch('/data/stars.json').then(r => r.json()).then(d => {
  stars = d.stars;
  sky = new Sky(S, stars, d.lines);
});

// ------------------------------------------------------------------ every frame from the state program
function onFrame() {
  const f = frame;
  if (!urlLang && f.lang) {
    if (pendingLang && (f.lang === pendingLang.l || performance.now() > pendingLang.until)) pendingLang = null;
    if (!pendingLang && f.lang !== lang) { setLang(f.lang); return; }     // setLang draws this frame again
  }
  site.lat = f.site.lat_deg; site.lon = f.site.lon_deg;
  if (!stages) stages = new Stages(S, robots);
  for (const n of f.order) {
    const r = f.robots[n];
    if (!robots[n]) robots[n] = new Robot(n, r.color, S.world);
  }
  for (const n of Object.keys(robots)) if (!f.robots[n]) robots[n].update(null);
  // top line
  $('stage').textContent = tr(f.stage_text);
  $('stage').style.color = { stopped: 'var(--alarm)', fibre: 'var(--good)', search: 'var(--info)', align: 'var(--warn)', track: 'var(--ink)', setup: 'var(--dim)' }[f.stage];
  $('tgt').textContent = f.target ? T('Target ', '目标 ') + f.target.name + T(' · alt ', ' · 高度 ') + f.target.alt_deg.toFixed(1) +
    T('° az ', '° 方位 ') + f.target.az_deg.toFixed(1) + '°' +
    (f.target.stale ? T(' (Target server not answering)', '（目标服务器没回话）') : '') : T('No target set', '没设目标');
  $('tgt').style.color = f.target && f.target.stale ? 'var(--warn)' : '';
  $('clock').textContent = fmtTime(f.t);
  $('estopstate').textContent = f.mode === 'replay' ? T('Panel: not in the recording', '面板：录像里没有') :
    (f.panel.running ? (f.panel.estop ? tr(f.panel.text) : T('Emergency stop: ready on the panel', '急停：在面板上，随时能按')) : T('Panel not running', '面板没开'));
  $("estopstate").style.color = f.mode === "replay" || (f.panel.running && !f.panel.estop_active) ? "var(--dim)" : "var(--alarm)";
  const mode = $('mode');
  mode.textContent = f.mode === 'live' ? '' : (f.mode === 'replay' ? (f.made_from_logs ? T('REPLAY · made from logs, steps reconstructed', '回放 · 由日志重建，步数是推算的')
    : T('REPLAY', '回放')) : T('TEST', '测试'));
  mode.style.background = f.mode === 'live' ? 'none' : '#7a4b00';
  $('daylight').textContent = f.daylight ? T('Daylight', '白天') : '';
  S.setDaylight(f.daylight ? 0.85 : 0);
  const w = (f.warnings || []).slice();
  if (f.recording && !f.recording.on && f.recording.why && f.mode === 'live') w.push(f.recording.why);
  $('warn').style.display = w.length ? 'block' : 'none';
  $('warn').textContent = w.map(tr).join('  ·  ');
  // emergency stop: everything held, red frame above everything
  $('estop').style.display = f.panel.estop_active ? 'block' : 'none';
  $('estoptext').textContent = f.panel.estop ? f.panel.estop.pressed + T(': ', '：') + tr(f.panel.estop.result) : '';
  if (document.activeElement !== $('baseline')) $('baseline').value = f.baseline_m.toFixed(2);
  limits.update();
  if (sky) sky.setReachBand(f.reach.common_min_alt_deg);
  reach.update(f);
  if (f.target && S.view === 'side' && Math.abs(S.sideAz - f.target.az_deg) > 5) S.setView('side', f.target.az_deg);
  drawSearch($('plotSearch'), f);
  drawFiber($('plotFiber'), f);
  if (!cams && f.cams_port) { cams = new Cams($('strip'), $('big'), f.cams_port); cams.marksFor = camMarks; }
  if (picker.star) picker.render();
  motion.update();
}

// marks over the large pictures, from the frame (sensor pixels; the camera program knows the binning)
function camMarks(name) {
  const f = frame;
  if (!f) return null;
  const col = n => (f.robots[n] && f.robots[n].color) || '#ffcc33';
  if (name === 'FI') {
    const fb = f.fiber || {}, out = [];
    for (const [n, p] of Object.entries(fb.targets || {})) out.push({ x: p[0], y: p[1], text: n + T(' target', ' 目标'), color: col(n) });
    for (const [n, p] of Object.entries(fb.spots || {})) out.push({ x: p.x, y: p.y, kind: 'spot', text: p.off_px.toFixed(1) + ' px', color: '#3ddc84' });
    return { marks: out, origin: fb.window ? [fb.window[0], fb.window[1]] : [0, 0] };
  }
  const cm = name.match(/^(\w+)_CM$/);
  if (cm) {
    const a = (f.align || {})[cm[1]];
    if (!a || !a.leds_px || !a.fresh) return { marks: [] };
    return { marks: a.leds_px.map((p, i) => ({ x: p[0], y: p[1], kind: 'spot', text: 'LED ' + (i + 1), color: col(cm[1]) })) };
  }
  if (name === f.deputy + '_ST') {
    const s = f.search || {}, out = [];
    if (s.ref_pix) out.push({ x: s.ref_pix[0], y: s.ref_pix[1], text: T('reference', '参考像素'), color: '#ffcc33' });
    if (s.star_pixel) out.push({ x: s.star_pixel[0], y: s.star_pixel[1], kind: 'spot', text: T('star', '星'), color: '#3ddc84' });
    return { marks: out };
  }
  if (name === 'Navis_ST') return { marks: [{ x: 1535.5, y: 1023.5, text: T('reference', '参考像素'), color: '#ffcc33' }] };
  return { marks: [] };
}

setInterval(() => { if (cams) cams.poll(); }, 1000);
setInterval(() => { if (frame) picker.pollCommand(frame.cmd_port); }, 1000);
setInterval(() => motion.update(), 250);          // also when no frame comes: an old frame lets go of a jog
setInterval(() => { if (picker.star && frame) picker.ask(); }, 3000);

// ------------------------------------------------------------------ drawing, about 60 times a second
function loop() {
  requestAnimationFrame(loop);
  const now = performance.now() / 1000;
  const fresh = frame && link.open && performance.now() - gotAt < 3000;
  $('offline').style.display = fresh ? 'none' : 'block';           // never let an old picture look like now
  if (frame && !frame.panel.estop_active) {
    for (const n of frame.order) robots[n] && robots[n].update(frame.robots[n], now);
  }
  if (frame) {
    const t = frame.t + previewMin * 60;
    if (sky && (Math.abs(t - lastSkyT) >= 1 || previewMin !== 0 && t !== lastSkyT)) {
      sky.update(t, frame.reach.common_min_alt_deg);
      const ring = [];
      if (frame.target) ring.push({ ra: frame.target.ra_deg, dec: frame.target.dec_deg });
      if (hover >= 0) ring.push(stars[hover]);
      if (picker.star) ring.push(picker.star);
      for (const s of stars) { if (s.mag > 2.0) break; ring.push(s); }
      sky.leavingRings(ring, t, frame.reach.common_min_alt_deg, frame.reach.leaving_minutes);
      lastSkyT = t;
    }
    // the stage drawing (lines, beam, places) is rebuilt for each new frame, and every refresh only while something moves
    const key = frame.frame + ':' + previewMin + ':' + (picker.star ? picker.star.name : '');
    if (stages) stages.picked = picker.star;
    const moving = Object.values(robots).some(R => R.sliding);
    if (stages && !frame.panel.estop_active && (key !== builtKey || moving || stages.busy(now))) {
      stages.update(frame, now, previewMin ? frame.t + previewMin * 60 : null);
      builtKey = key;
    }
  }
  hoverTip();
  S.render();
}
requestAnimationFrame(loop);

// ------------------------------------------------------------------ views, search, baseline, time
function viewButtons() {
  const words = { free: T('Free', '自由'), top: T('Top', '俯视'), sky: T('Sky', '看天'),
                  side: S.view === 'side' && S.across ? T('Side 90°', '侧视 90°') : T('Side', '侧视') };
  document.querySelectorAll('[data-view]').forEach(b => { if (b.textContent !== words[b.dataset.view]) b.textContent = words[b.dataset.view]; });
}
document.querySelectorAll('[data-view]').forEach(b => b.onclick = () => {
  // pressing Side again turns it a quarter: from 'along the star' (heights) to 'along the baseline' (tube tilt)
  if (b.dataset.view === 'side') S.across = S.view === 'side' ? !S.across : false;
  document.querySelectorAll('[data-view]').forEach(x => x.classList.toggle('on', x === b));
  S.setView(b.dataset.view, frame && frame.target ? frame.target.az_deg : 180);
  viewButtons();
});
$('lines').onchange = e => { if (sky) sky.setLines(e.target.checked); lastSkyT = 0; };
$('baseline').onchange = e => link.send({ type: 'baseline', m: parseFloat(e.target.value) });
function prevLabel() {
  $('prevlabel').textContent = previewMin && frame ? T('Preview ', '预览 ') + fmtTime(frame.t + previewMin * 60).slice(0, 5) : T('Time: now', '时间：现在');
}
$('slider').oninput = e => {
  previewMin = parseInt(e.target.value, 10);
  prevLabel();
  lastSkyT = 0;
};
$('nowbtn').onclick = () => { $('slider').value = 0; previewMin = 0; prevLabel(); lastSkyT = 0; };

// 2026-12-21 (Shan: the local list first, the internet as the fallback): a name the local list does not have is looked
// up in SIMBAD by the state program (lookup.py), only when asked for (the last line of the list, or Enter on it). Stars
// looked up before are kept on this PC and found again as typed, without the internet. RA and Dec can be typed too
// (coords.js). Such a star gets the same card, checks and Track button as one of the list.
const search = $('search'), sug = $('suggest');
let sugList = [], sugSel = 0, sugNote = '', lookedUp = [], lookupId = 0, lookingFor = null;
const LOOKUP_WAIT_S = 45;       // lookup.py gives up after CONNECT_S + TOTAL_S (about 27 s); no answer by this: the state program is gone
function names(s) { return [s.name].concat(s.also || []); }
const escH = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const normQ = q => q.trim().replace(/\s+/g, ' ').toLowerCase();
function loadLookedUp() { fetch('/api/lookups').then(r => r.json()).then(d => { if (Array.isArray(d)) lookedUp = d; }).catch(() => {}); }
loadLookedUp();
function sugLine(it, i) {
  const cls = i === sugSel ? 'sel' : '';
  if (it.lookup !== undefined) return '<div class="' + cls + '" data-i="' + i + '">' + T('Look up “', '联网查 “') + escH(it.lookup) +
    T('” in SIMBAD (internet)', '”（SIMBAD）') + '</div>';
  const s = it.star;
  if (s.typed) return '<div class="' + cls + '" data-i="' + i + '">RA ' + hms(s.ra) + ', Dec ' + dms(s.dec) + ' <span class="legend">' +
    T('typed in', '手输坐标') + '</span></div>';
  return '<div class="' + cls + '" data-i="' + i + '">' + escH(s.name) + ' <span class="legend">' + (s.mag ?? '') +
    (s.looked_up ? T(' · looked up before', ' · 以前联网查过') : '') + '</span></div>';
}
function showSug() {
  sug.innerHTML = sugList.map(sugLine).join('') + (sugNote ? '<div class="legend" style="white-space:normal">' + sugNote + '</div>' : '');
  $('controls').classList.toggle('suggesting', !!sug.innerHTML);
}
search.oninput = () => {
  const q = normQ(search.value);
  const pool = (frame && frame.mode === 'test' && frame.test_star ? [frame.test_star].concat(stars) : stars).concat(lookedUp);  // dry run
  const hip = q.match(/^hip ?(\d+)$/);
  const found = !q ? [] : pool.filter(s => names(s).some(n => n.toLowerCase().startsWith(q)) || (hip && s.hip === +hip[1])).slice(0, 8);
  const typed = parseCoords(search.value);
  sugList = found.map(star => ({ star }));
  if (typed) sugList.unshift({ star: Object.assign({ mag: null, also: [], typed: true }, typed) });
  else if (q.length >= 2) sugList.push({ lookup: search.value.trim().replace(/\s+/g, ' ') });
  sugSel = 0;
  sugNote = q && !found.length && !typed ? escH(T('Not in the local list. Enter: look it up in SIMBAD. Or type RA and Dec, e.g. 06:45:08.9 -16:42:58',
                                                    '本地星表里没有。按回车联网查 SIMBAD；也可以直接输入 RA 和 Dec，例如 06:45:08.9 -16:42:58')) : '';
  if (lookingFor !== null && normQ(lookingFor) !== q) lookingFor = null;     // typed on: that answer is not waited for
  if (lookingFor !== null) sugNote = escH(T('Looking up “' + lookingFor + '” in SIMBAD… (at most 30 s)', '正在联网查 “' + lookingFor + '”（SIMBAD）…（最多 30 秒）'));
  showSug();
};
function choose(it) {
  if (!it) return;
  if (it.lookup !== undefined) {
    lookingFor = it.lookup;
    const id = ++lookupId;
    link.send({ type: 'lookup', id, name: it.lookup });
    search.oninput();
    // lookup.py answers within about 27 s, whatever SIMBAD does; no answer by LOOKUP_WAIT_S (the state program gone): say so
    setTimeout(() => { if (id === lookupId && lookingFor !== null) onLookup({ id, ok: false, why: 'no_answer', name: it.lookup }); }, LOOKUP_WAIT_S * 1000);
    return;
  }
  picker.open(it.star);
  sugList = []; sugNote = ''; showSug();
}
function onLookup(m) {
  if (m.id !== lookupId || lookingFor === null) return;          // an old question, or typed on since
  lookingFor = null;
  if (m.ok && m.star) {
    if (!m.star.looked_up || !m.star.looked_up.local) lookedUp = lookedUp.filter(s => s.name !== m.star.name).concat([m.star]);
    picker.open(m.star);
    sugList = []; sugNote = ''; showSug();
    return;
  }
  const q = '“' + (m.name || '') + '”';
  const why = {
    offline: T('SIMBAD cannot be reached from this PC (no internet on this network?).', '这台电脑连不上 SIMBAD（这个网络可能没有外网）。'),
    servers: T('None of SIMBAD\'s three servers answered this time (reasons below). Try again later.', 'SIMBAD 的三台服务器这次都没给出结果（原因见下面），过一会儿再试。'),
    not_found: T('SIMBAD does not know ' + q + '. Check the spelling.', 'SIMBAD 里没有 ' + q + '，检查一下拼写。'),
    no_astroquery: T('astroquery is not installed (pip install -r requirements.txt).', '没装 astroquery（pip install -r requirements.txt）。'),
    failed: T('SIMBAD answered, but not with coordinates.', 'SIMBAD 回了话，但没有坐标。'),
    no_answer: T('No answer from the state program.', '状态程序没有回答。'),
  }[m.why] || T('The lookup failed.', '查询失败。');
  sugList = []; sugSel = 0;
  sugNote = '<span style="color:var(--warn)">' + escH(why) + '</span> ' + escH(T('You can type RA and Dec instead, e.g. 06:45:08.9 -16:42:58 or 101.287 -16.716.',
    '可以改成直接输入 RA 和 Dec，例如 06:45:08.9 -16:42:58 或 101.287 -16.716。')) + (m.detail ? '<br><span title="' + escH(m.detail) + '">' +
    escH(m.detail.slice(0, 120)) + '</span>' : '');
  showSug();
}
search.onkeydown = e => {
  if (e.key === 'ArrowDown') { sugSel = Math.min(sugList.length - 1, sugSel + 1); showSug(); e.preventDefault(); }
  if (e.key === 'ArrowUp') { sugSel = Math.max(0, sugSel - 1); showSug(); e.preventDefault(); }
  if (e.key === 'Enter') choose(sugList[sugSel]);
};
sug.onclick = e => { const i = e.target.closest('[data-i]'); if (i) choose(sugList[+i.dataset.i]); };

// ------------------------------------------------------------------ pointing at stars
const canvas = S.renderer.domElement;
canvas.addEventListener('mousemove', e => { mouse = [e.offsetX, e.offsetY]; });
canvas.addEventListener('mouseleave', () => { mouse = null; hover = -1; });
let downAt = null;
canvas.addEventListener('pointerdown', e => { downAt = [e.offsetX, e.offsetY]; });
canvas.addEventListener('pointerup', e => {
  if (!downAt || Math.hypot(e.offsetX - downAt[0], e.offsetY - downAt[1]) > 4 || !sky || !frame) return;
  if (frame.panel.estop_active) return;
  const i = sky.pick(S.camera, e.offsetX, e.offsetY, canvas.clientWidth, canvas.clientHeight);
  if (i >= 0) picker.open(stars[i]);
});

function hoverTip() {
  const tip = $('tip');
  if (!mouse || !sky || !frame) { tip.style.display = 'none'; return; }
  const i = sky.pick(S.camera, mouse[0], mouse[1], canvas.clientWidth, canvas.clientHeight);
  if (i !== hover) { hover = i; hoverAt = performance.now(); }
  if (hover < 0 || performance.now() - hoverAt < 200) { tip.style.display = 'none'; return; }
  const s = stars[hover], t = frame.t + previewMin * 60;
  const [alt, az] = altaz(s.ra, s.dec, t);
  const left = minutesLeft(s.ra, s.dec, t, frame.reach.common_min_alt_deg);
  tip.innerHTML = '<b>' + s.name + '</b> · ' + T('mag ', '星等 ') + s.mag + '<br>' + T('alt ', '高度 ') + alt.toFixed(1) + T('°, az ', '°，方位 ') +
    az.toFixed(1) + '°<br>' + (alt < frame.reach.common_min_alt_deg ? T('too low for all robots', '太低，哪台都够不着') : T('can be tracked ', '还能跟踪 ') + fmtMin(left));
  tip.style.display = 'block';
  tip.style.left = (mouse[0] + 14) + 'px';
  tip.style.top = (mouse[1] + 14) + 'px';
}
