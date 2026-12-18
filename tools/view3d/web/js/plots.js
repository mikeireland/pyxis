// The two small plots in the corner (plan 8), always shown: the search path in arcsec, and the fibre camera with the
// targets and the spot. Only coordinates come over the network, no pictures.
import { squareSpiral } from './astro.js';
import { T, tr } from './i18n.js';

const INK = '#e8ecf2', DIM = '#6b7689', FAINT = '#2a3550', GOOD = '#3ddc84';

function clear(ctx, w, h, title) {
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = '#070b16'; ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = INK; ctx.font = '600 12px Segoe UI, Microsoft YaHei'; ctx.textAlign = 'left'; ctx.fillText(title, 6, 14);
}

export function drawSearch(canvas, f) {
  const ctx = canvas.getContext('2d'), w = canvas.width, h = canvas.height;
  clear(ctx, w, h, T('Search', '螺旋搜索'));
  const s = (f && f.search) || {};
  const rings = Math.max(4, s.rings || 0), step = s.step_arcsec || 71;
  const span = (rings + 0.6) * step;
  const cx = w / 2, cy = h / 2 + 8, k = (Math.min(w, h - 34) / 2) / span;
  const X = x => cx + x * k, Y = y => cy + y * k;          // star tracker +y drawn downwards, as on its pictures
  // axes and scale
  ctx.strokeStyle = FAINT; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(X(-span), cy); ctx.lineTo(X(span), cy); ctx.moveTo(cx, Y(-span)); ctx.lineTo(cx, Y(span)); ctx.stroke();
  ctx.fillStyle = DIM; ctx.font = '10px Segoe UI, Microsoft YaHei'; ctx.textAlign = 'right';
  const tick = step * Math.max(1, Math.round(rings / 2));
  ctx.fillText(Math.round(tick) + '″', X(tick), cy + 11);
  ctx.beginPath(); ctx.moveTo(X(tick), cy - 3); ctx.lineTo(X(tick), cy + 3); ctx.stroke();
  // every point the search may go to
  ctx.fillStyle = '#3a4766';
  if (s.rings) for (const [i, j] of squareSpiral(s.rings)) { ctx.fillRect(X(i * step) - 1, Y(j * step) - 1, 2, 2); }
  const color = (f && f.robots && f.robots[f.deputy] && f.robots[f.deputy].color) || '#3d8bff';
  const path = s.path || [];
  if (path.length > 1) {
    ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.beginPath();
    path.forEach((p, i) => i ? ctx.lineTo(X(p[0]), Y(p[1])) : ctx.moveTo(X(p[0]), Y(p[1])));
    ctx.stroke();
  }
  if (s.now) {
    ctx.beginPath(); ctx.arc(X(s.now.x), Y(s.now.y), 4, 0, 2 * Math.PI);
    if (s.now.measured) { ctx.fillStyle = color; ctx.fill(); } else { ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.stroke(); }
  }
  if (s.found) {
    ctx.strokeStyle = GOOD; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(X(s.found.x), Y(s.found.y), 9, 0, 2 * Math.PI); ctx.stroke();
    ctx.fillStyle = GOOD; ctx.textAlign = 'left'; ctx.font = '11px Segoe UI, Microsoft YaHei';
    const txt = s.found.seconds ? T('found after ' + Math.round(s.found.seconds) + ' s', Math.round(s.found.seconds) + ' 秒后找到') : T('found', '找到了');
    const tw = ctx.measureText(txt).width, fx = X(s.found.x);
    ctx.fillText(txt, fx + 11 + tw > w - 4 ? fx - 11 - tw : fx + 11, Y(s.found.y) + 4);   // never cut at the edge
  }
  // legend: every deputy, available or not
  ctx.textAlign = 'left'; ctx.font = '11px Segoe UI, Microsoft YaHei'; let y = h - 20;
  for (const [n, av] of Object.entries(s.deputies || {})) {
    const c = (f.robots[n] && f.robots[n].color) || '#888';
    ctx.fillStyle = c; ctx.fillRect(6, y - 7, 10, 3);
    ctx.fillStyle = av === 'available' ? INK : DIM;
    ctx.fillText(n + (av === 'available' ? '' : T(': not available', '：用不了')), 20, y - 3);
    y += 13;
  }
  ctx.fillStyle = DIM; ctx.textAlign = 'right';
  const st = s.state && s.state !== 'IDLE' ? tr(s.text || s.state) + (s.points ? ' · ' + (s.point || 0) + '/' + s.points : '') : T('not searching', '没在搜索');
  ctx.fillText(st, w - 6, 14);
}

export function drawFiber(canvas, f) {
  const ctx = canvas.getContext('2d'), w = canvas.width, h = canvas.height;
  clear(ctx, w, h, T('Fibre camera', '光纤相机'));
  const fb = (f && f.fiber) || {};
  const win = fb.window || [420, 252, 500, 600];
  const top = 22, box = [win[0] - 20, win[1] - 20, win[2] + 40, win[3] + 40];
  const k = Math.min((w - 12) / box[2], (h - top - 6) / box[3]);
  const ox = (w - box[2] * k) / 2, oy = top + (h - top - box[3] * k) / 2;
  const X = x => ox + (x - box[0]) * k, Y = y => oy + (y - box[1]) * k;
  // where Sinistra's light can arrive (measured 8 December), and the camera window
  const fld = (fb.field || {}).Sinistra;
  if (fld) { ctx.fillStyle = 'rgba(61,139,255,0.10)'; ctx.fillRect(X(fld[0]), Y(fld[2]), (fld[1] - fld[0]) * k, (fld[3] - fld[2]) * k); }
  ctx.strokeStyle = '#4a5a7a'; ctx.lineWidth = 1; ctx.strokeRect(X(win[0]), Y(win[1]), win[2] * k, win[3] * k);
  for (const [n, t] of Object.entries(fb.targets || {})) {
    const c = (f.robots[n] && f.robots[n].color) || '#888';
    const x = X(t[0]), y = Y(t[1]);
    ctx.strokeStyle = c; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(x - 6, y); ctx.lineTo(x + 6, y); ctx.moveTo(x, y - 6); ctx.lineTo(x, y + 6); ctx.stroke();
    if (n === f.deputy) {
      ctx.setLineDash([3, 3]); ctx.strokeStyle = 'rgba(200,210,230,0.45)';
      ctx.beginPath(); ctx.arc(x, y, (fb.reach_px || 33) * k, 0, 2 * Math.PI); ctx.stroke(); ctx.setLineDash([]);
      if ((fb.locked || {})[n]) { ctx.strokeStyle = GOOD; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, 7, 0, 2 * Math.PI); ctx.stroke(); }
    }
    const avail = f.robots[n] && f.robots[n].status === 'active';
    ctx.fillStyle = avail ? c : DIM; ctx.font = '10px Segoe UI, Microsoft YaHei'; ctx.textAlign = 'left';
    ctx.fillText(n + (avail ? '' : T(': not available', '：用不了')), x + 8, y - 6);
  }
  let note = tr(fb.note || '');
  for (const [n, s] of Object.entries(fb.spots || {})) {
    const c = (f.robots[n] && f.robots[n].color) || '#888';
    const t = (fb.targets || {})[n];
    if (t) { ctx.strokeStyle = c; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(X(s.x), Y(s.y)); ctx.lineTo(X(t[0]), Y(t[1])); ctx.stroke(); }
    ctx.fillStyle = c; ctx.beginPath(); ctx.arc(X(s.x), Y(s.y), 3.5, 0, 2 * Math.PI); ctx.fill();
    if (s.off_px !== undefined) note = T(n + ': ' + s.off_px.toFixed(1) + ' px from the target (' + s.off_arcsec.toFixed(1) + '″ on the sky)',
      n + '：离目标 ' + s.off_px.toFixed(1) + ' 像素（天上 ' + s.off_arcsec.toFixed(1) + '″）');
  }
  ctx.fillStyle = fb.note === 'no star' && !Object.keys(fb.spots || {}).length ? DIM : INK; ctx.font = '11px Segoe UI, Microsoft YaHei'; ctx.textAlign = 'left';
  ctx.fillText(note, 6, h - 6);
  ctx.textAlign = 'right'; ctx.fillStyle = DIM;
  const cam = fb.camera || '';
  ctx.fillText(cam.startsWith('Camera Running') ? T('running', '在拍')
    : T(cam.replace('Camera ', '').replace('!', ''), { 'Camera Waiting': '等待中', 'Camera Not Connected!': '没连上', 'no reply': '没回话' }[cam] ?? tr(cam)), w - 6, 14);
}
