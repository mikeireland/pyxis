// Camera thumbnails (plan 9.4). Pictures come from view_cams.py as multipart JPEG into plain <img> elements; the 3-D
// picture never waits for them. Click one for the large picture; Esc or a click outside closes it.
import { T, tr } from './i18n.js';

export class Cams {
  constructor(strip, big, port) {
    this.strip = strip; this.big = big; this.port = port;
    this.items = {};
    this.open = null;
    this.info = {};
    this.marksFor = () => null;          // set by main.js: {marks: [{x, y, kind, text, color}], origin: [x, y]} in sensor pixels
    document.getElementById('bigclose').onclick = () => this.close();
    big.addEventListener('click', e => { if (e.target === big) this.close(); });
    window.addEventListener('keydown', e => { if (e.key === 'Escape') this.close(); });
    document.getElementById('bright').oninput = e => { document.getElementById('bigimg').style.filter = 'brightness(' + e.target.value + ')'; };
    document.getElementById('marks').onchange = () => this.drawMarks();
    document.getElementById('camfold').onclick = e => { this.strip.classList.toggle('hidden'); e.target.textContent = this.strip.classList.contains('hidden') ? '+' : '–'; };
  }

  url(name, size) { return 'http://127.0.0.1:' + this.port + '/cam/' + encodeURIComponent(name) + '/' + size; }

  async poll() {
    let d;
    try {
      const r = await fetch('http://127.0.0.1:' + this.port + '/cams', { cache: 'no-store' });
      d = await r.json();
    } catch (e) { d = null; }
    if (!d) {
      for (const n in this.items) this.items[n].fps.textContent = T('no picture program', '传图程序没开');
      return;
    }
    this.info = d;
    for (const c of d.cams) {
      if (!this.items[c.name]) this.add(c.name, c.label);
      const it = this.items[c.name];
      const age = c.age_s;
      it.fps.textContent = c.state ? tr(c.state) : (c.fps ? c.fps.toFixed(1) + T(' fps', ' 帧/秒') : '') +
        (age !== null && age !== undefined ? ' · ' + age.toFixed(1) + T(' s ago', ' 秒前') : '');
      it.el.classList.toggle('old', !(age !== null && age !== undefined && age < 5));
      if (this.open === c.name) {
        document.getElementById('bigfps').textContent = (c.fps_large ? c.fps_large.toFixed(1) + T(' fps', ' 帧/秒') : '') + (c.size ? ' · ' + c.size.join('×') : '');
        this.openInfo = c;
        this.drawMarks();
      }
    }
  }

  add(name, labelText) {
    const el = document.createElement('div');
    el.className = 'cam';
    const img = document.createElement('img');
    img.src = this.url(name, 'small');
    const tag = document.createElement('div'); tag.className = 'tag'; tag.textContent = tr(labelText || name);
    const fps = document.createElement('div'); fps.className = 'fps';
    el.append(img, tag, fps);
    el.onclick = () => this.show(name, labelText);
    this.strip.appendChild(el);
    this.items[name] = { el, img, fps, tag, labelText: labelText || name };
  }

  show(name, labelText) {
    this.open = name;
    document.getElementById('bigname').textContent = tr(labelText || name);
    this.openLabel = labelText || name;
    document.getElementById('bigimg').src = this.url(name, 'large');
    this.big.style.display = 'block';
  }

  relabel() {                                         // the language changed
    for (const n in this.items) this.items[n].tag.textContent = tr(this.items[n].labelText);
    if (this.open) document.getElementById('bigname').textContent = tr(this.openLabel);
  }

  close() {
    if (!this.open) return;
    this.open = null;
    document.getElementById('bigimg').src = '';            // closing the stream stops the large pictures
    this.big.style.display = 'none';
  }

  // target points, reference pixel, spot found: drawn over the large picture, can be switched off
  drawMarks() {
    const cv = document.getElementById('bigmarks'), img = document.getElementById('bigimg');
    const w = img.clientWidth, h = img.clientHeight;
    cv.width = w; cv.height = h;
    const ctx = cv.getContext('2d');
    ctx.clearRect(0, 0, w, h);
    const c = this.openInfo;
    const mk = c ? this.marksFor(c.name) : null;
    if (!c || !document.getElementById('marks').checked || !c.size || !mk || !mk.marks.length) return;
    const k = Math.min(w / c.size[0], h / c.size[1]);
    const ox = (w - c.size[0] * k) / 2, oy = (h - c.size[1] * k) / 2;
    const b = c.binning || 1, o = mk.origin || [0, 0];
    for (const m of mk.marks) {
      const x = ox + (m.x - o[0]) / b * k, y = oy + (m.y - o[1]) / b * k;
      ctx.strokeStyle = m.color || '#ffcc33'; ctx.lineWidth = 1.5;
      if (m.kind === 'spot') { ctx.beginPath(); ctx.arc(x, y, 8, 0, 2 * Math.PI); ctx.stroke(); }
      else { ctx.beginPath(); ctx.moveTo(x - 9, y); ctx.lineTo(x + 9, y); ctx.moveTo(x, y - 9); ctx.lineTo(x, y + 9); ctx.stroke(); }
      ctx.fillStyle = m.color || '#ffcc33'; ctx.font = '11px Segoe UI, Microsoft YaHei'; ctx.fillText(m.text || '', x + 10, y - 6);
    }
  }
}
