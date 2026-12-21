// What is drawn for each stage (plan 7.4-7.7): the ideal places on the ground, the lines from the tubes to the star,
// the beam between Navis and the deputy, the search. Animations play only when the state changes, then the picture is still.
import * as THREE from 'three';
import { dir3, w3, idealPlaces, altaz } from './astro.js';
import { SKY_R, label } from './scene.js';
import { T, tr } from './i18n.js';

const COL = { good: 0x3ddc84, warn: 0xffcc33, lost: 0xff8a3d, slew: 0x7fb2ff, grey: 0x7a8294 };

function lineMat(color, dashed, opacity = 1) {
  return dashed ? new THREE.LineDashedMaterial({ color, dashSize: 0.25, gapSize: 0.18, transparent: true, opacity })
                : new THREE.LineBasicMaterial({ color, transparent: true, opacity });
}

function seg(a, b, color, dashed = false, opacity = 1) {
  const g = new THREE.BufferGeometry().setFromPoints([a, b]);
  const l = new THREE.Line(g, lineMat(color, dashed, opacity));
  if (dashed) l.computeLineDistances();
  return l;
}

function fmtMm(v) { return Math.abs(v) < 10 ? Math.abs(v).toFixed(1) : Math.abs(v).toFixed(0); }

export class Stages {
  constructor(scene3, robots) {
    this.s = scene3;
    this.robots = robots;
    this.g = new THREE.Group();          // rebuilt every frame (a few objects only)
    scene3.scene.add(this.g);
    this.anim = [];                      // {kind, robot, t0}
    this.prev = {};
  }

  clear() {
    while (this.g.children.length) {
      const c = this.g.children.pop();
      c.traverse(o => {
        if (o.geometry) o.geometry.dispose();
        if (o.material) o.material.dispose();
        if (o.element) o.element.remove();
      });
    }
  }

  add(o) { this.g.add(o); return o; }

  // true while an animation is playing: then the stage drawing is rebuilt every screen refresh, otherwise 5 times a second
  busy(now) { return this.anim.some(a => now - a.t0 < 1.6); }

  // animations start when a state changes between two frames
  _triggers(f, now) {
    for (const n of f.order) {
      const r = f.robots[n];
      const was = this.prev['line' + n];
      if (was !== undefined && was !== r.line) {
        if (r.line === 'good') this.anim.push({ kind: 'green', robot: n, t0: now });
        if (r.line === 'lost') this.anim.push({ kind: 'lost', robot: n, t0: now });
      }
      this.prev['line' + n] = r.line;
    }
    for (const n in f.align) {
      const was = this.prev['align' + n];
      if (was !== undefined && was !== 'good' && f.align[n].level === 'good') this.anim.push({ kind: 'landed', robot: n, t0: now });
      this.prev['align' + n] = f.align[n].level;
    }
    const st = f.search && f.search.state;
    if (this.prev.search && !['FOUND', 'CENTRING', 'HOLDING'].includes(this.prev.search) && ['FOUND', 'CENTRING', 'HOLDING'].includes(st))
      this.anim.push({ kind: 'found', robot: f.deputy, t0: now });
    this.prev.search = st;
    this.anim = this.anim.filter(a => now - a.t0 < 1.6);
  }

  animOf(kind, robot, now, dur) {
    const a = this.anim.find(x => x.kind === kind && x.robot === robot);
    return a ? Math.min(1, (now - a.t0) / dur) : null;
  }

  update(f, now, previewT) {
    this.clear();
    this._triggers(f, now);
    const t = previewT ?? f.t;
    this._ideal(f, t, previewT !== null);
    this._limits(f, t);
    this._marks(f, t);
    this._track(f, now);
    this._align(f, now);
    this._search(f, now);
  }

  // ---------------------------------------------------------------- setup: where the deputies should stand (7.4)
  _ideal(f, t, preview) {
    if (!f.target) return;
    const deps = f.order.filter(n => n !== 'Navis');
    const list = [['now', 0], ['15 min', 900], ['30 min', 1800]];
    const at = {};
    for (const [tag, dt] of list) {
      const az = altaz(f.target.ra_deg, f.target.dec_deg, t + dt)[1];
      at[tag] = idealPlaces(az, f.baseline_m, deps);
    }
    for (const n of deps) {
      const p = at['now'][n], p30 = at['30 min'][n];
      const r = f.robots[n];
      const c = new THREE.Color(r ? r.color : '#cccccc');
      // a dashed square 0.62 m wide around the place, an arrow for the heading, the distance written beside it
      const h = p.heading_deg * Math.PI / 180, s = 0.31;
      const fwd = [Math.sin(h), Math.cos(h)], left = [-Math.cos(h), Math.sin(h)];
      const corner = (a, b) => { const q = w3(p.east_m + fwd[0] * a + left[0] * b, p.north_m + fwd[1] * a + left[1] * b, 0.005); return new THREE.Vector3(...q); };
      const pts = [corner(s, s), corner(s, -s), corner(-s, -s), corner(-s, s), corner(s, s)];
      const sq = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lineMat(c, true, 0.9));
      sq.computeLineDistances();
      this.add(sq);
      this.add(seg(corner(0, 0), corner(0.42, 0), c, false, 0.9));
      // the text goes on the side the place is NOT moving to, so it never sits on the 15 and 30 minute marks
      const moving = (p30.east_m - p.east_m) * left[0] + (p30.north_m - p.north_m) * left[1];
      const side = moving > 0 ? -1 : 1;
      const words = this.s.view !== 'side';                       // seen edge-on, ground writing only piles up
      if (words) {
        const l = label((preview ? T('Preview: ', '预览：') : '') + n + T(' here, ', ' 站这里，') + f.baseline_m.toFixed(2) + T(' m', ' 米') +
          (r && r.status === 'repair' ? T(' (in repair)', '（送修中）') : ''), 'label small');
        l.position.copy(corner(0, side * (s + 0.06)));
        this.add(l);
      }
      // where the place will be in 15 and 30 minutes: two rings; one label when they are too close to read apart
      const q15 = at['15 min'][n], gap = Math.hypot(p30.east_m - q15.east_m, p30.north_m - q15.north_m);
      for (const tag of ['15 min', '30 min']) {
        const q0 = at[tag][n];
        const q = new THREE.Vector3(...w3(q0.east_m, q0.north_m, 0.004));
        const m = new THREE.Mesh(new THREE.RingGeometry(0.05, 0.065, 24), new THREE.MeshBasicMaterial({ color: c, transparent: true, opacity: 0.6, side: THREE.DoubleSide }));
        m.rotation.x = -Math.PI / 2; m.position.copy(q);
        this.add(m);
        if (words && (tag === '30 min' || gap > 0.15)) {
          const text = tag === '30 min' && gap <= 0.15 ? T('in 15 and 30 min', '15 和 30 分钟后')
            : T('in ' + tag, tag.replace(' min', ' 分钟后'));
          const lb = label(text, 'label small'); lb.position.copy(q); this.add(lb);
        }
      }
    }
  }

  // ---------------------------------------------------------------- the baseline limits (2026-12-21)
  // Two red arcs on the ground around Navis, at the smallest and the largest distance the state machine lets the deputy
  // be (its board), across where the deputy stands (else its place): it must stay between them. Bright when it is
  // outside them. None while the limits have not been set (the state machine's "from": "default").
  _limits(f, t) {
    const B = f.baseline;
    if (!B) return;
    for (const n of Object.keys(B)) {
      const b = B[n], r = f.robots[n];
      if (b.from === 'default') continue;      // not set yet: nothing is limited but 0.5-2.5 m, and no arcs that look like a board
      let e = r && r.east_m, nn = r && r.north_m;
      if ((e === null || e === undefined) && f.target) {
        const p = idealPlaces(altaz(f.target.ra_deg, f.target.dec_deg, t)[1], f.baseline_m, [n])[n];
        e = p.east_m; nn = p.north_m;
      }
      if (e === null || e === undefined) continue;
      const bearing = Math.atan2(e, nn), out = !!b.outside;
      const color = out ? 0xff3b3b : 0xff6b6b;
      let farLabel = null;
      for (const mm of [b.min_mm, b.max_mm]) {
        const rad = mm / 1000 + 0.055, pts = [];
        for (let k = -30; k <= 30; k += 2) {
          const a = bearing + k * Math.PI / 180;
          pts.push(new THREE.Vector3(...w3(rad * Math.sin(a), rad * Math.cos(a), 0.006)));
        }
        const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lineMat(color, !out, out ? 1 : 0.85));
        if (!out) l.computeLineDistances();
        l.material.depthTest = false;          // seen over the robot that stands on it
        l.renderOrder = 5;
        this.add(l);
        farLabel = pts[pts.length - 1];
      }
      if (this.s.view !== 'side' && farLabel) {
        const text = n + T(' limits ', ' 限位 ') + (b.min_mm / 1000).toFixed(2) + '–' + (b.max_mm / 1000).toFixed(2) + T(' m', ' 米') +
          (out ? T(': OUTSIDE', '：超出了') : '');
        const lb = label(text, 'label small');
        lb.position.copy(farLabel);
        if (out) lb.element.style.color = '#ff6b6b';
        this.add(lb);
      }
    }
  }

  // ---------------------------------------------------------------- the target star and the star on the open card
  _marks(f, t) {
    const ring = (ra, dec, color, r, text) => {
      const [alt, az] = altaz(ra, dec, t);
      if (alt < -2) return;
      const d = dir3(az, alt), p = new THREE.Vector3(d[0], d[1], d[2]).multiplyScalar(SKY_R * 0.97);
      const m = this.add(new THREE.Mesh(new THREE.RingGeometry(r, r * 1.18, 40),
        new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.9, side: THREE.DoubleSide, depthWrite: false })));
      m.position.copy(p);
      m.lookAt(0, 0, 0);
      if (text) {
        const l = label(text, 'label small');
        l.position.copy(p.clone().add(new THREE.Vector3(0, -r * 1.4, 0)));
        l.center.set(0.5, 0);
        this.add(l);
      }
    };
    if (f.target) ring(f.target.ra_deg, f.target.dec_deg, 0x3ddc84, 0.9, T('Target: ', '目标：') + f.target.name);
    const p = this.picked;
    if (p && !(f.target && Math.abs(p.ra - f.target.ra_deg) < 0.01 && Math.abs(p.dec - f.target.dec_deg) < 0.01))
      ring(p.ra, p.dec, 0xffffff, 0.7, null);
  }

  // ---------------------------------------------------------------- track: tube to star (7.5)
  _track(f, now) {
    const tgt = f.target;
    for (const n of f.order) {
      const r = f.robots[n], R = this.robots[n];
      if (!R || r.status !== 'active' || !r.line) continue;
      const from = R.mouthWorld();
      if (r.line === 'slew' && r.slew && r.pointing && tgt) {
        // the arc the tube sweeps, from where it points to the star
        const pts = [];
        const a0 = r.pointing.az_deg, h0 = r.pointing.alt_deg;
        const da = ((tgt.az_deg - a0 + 540) % 360) - 180, dh = tgt.alt_deg - h0;
        for (let k = 0; k <= 30; k++) { const d = dir3(a0 + da * k / 30, h0 + dh * k / 30); pts.push(new THREE.Vector3(d[0] * SKY_R * 0.98, d[1] * SKY_R * 0.98, d[2] * SKY_R * 0.98)); }
        this.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lineMat(COL.slew, true))).computeLineDistances();
        const deg = Math.abs(r.slew.left_deg ?? r.slew.turn_deg ?? 0);
        const l = label(deg >= 0.5 ? n + T(': turning ', '：转 ') + deg.toFixed(0) + '°' : n + T(': turning', '：在转'), 'label');
        l.position.copy(pts[15]);
        this.add(l);
        continue;
      }
      if (!tgt || tgt.alt_deg < 0) continue;
      const d = dir3(tgt.az_deg, tgt.alt_deg);
      const to = new THREE.Vector3(d[0] * SKY_R * 0.98, d[1] * SKY_R * 0.98, d[2] * SKY_R * 0.98);
      let color = COL[r.line] ?? COL.grey, op = 0.9;
      if (r.line === 'lost') {
        const k = this.animOf('lost', n, now, 1.2);
        if (k !== null) op = (Math.floor(k * 4) % 2 === 0) ? 1 : 0.15;     // flashes twice
        const mid = from.clone().lerp(to, 0.08);
        this.add(seg(from, mid, color, true, op));
        this.add(seg(from.clone().lerp(to, 0.12), to, color, true, op * 0.8));
      } else {
        this.add(seg(from, to, color, false, op));
        const k = this.animOf('green', n, now, 0.8);
        if (k !== null) {                                   // light runs from the tube to the star
          const a = from.clone().lerp(to, Math.max(0, k - 0.15)), b = from.clone().lerp(to, k);
          const glow = seg(a, b, 0xeafff2, false, 1);
          this.add(glow);
        }
      }
      if (r.off_sky_arcsec !== null && r.off_sky_arcsec !== undefined && f.stage !== 'setup') {
        const l = label(T('', '偏 ') + Math.round(r.off_sky_arcsec) + T('″ off', '″'), 'label small');
        l.position.copy(from.clone().lerp(to, 0.025));
        this.add(l);
      }
    }
  }

  // ---------------------------------------------------------------- align: the deputy goes to its place (7.6)
  _align(f, now) {
    const N = this.robots.Navis;
    for (const n in f.align) {
      const a = f.align[n], r = f.robots[n], R = this.robots[n];
      if (!R || !N || !r) continue;
      const showBeam = a.on || a.fresh;
      if (!showBeam) continue;
      const from = N.fibreUnit ? N.fibreUnit.getWorldPosition(new THREE.Vector3()) : N.mouthWorld();
      const to = R.leds.children.length ? R.leds.children[0].getWorldPosition(new THREE.Vector3()) : R.mouthWorld();
      const color = a.fresh ? (a.level === 'good' ? COL.good : COL.warn) : COL.grey;
      this.add(seg(from, to, color, !a.fresh, 0.9));
      const mid = from.clone().lerp(to, 0.5);
      const l = label(a.fresh ? (a.d_mm ? (a.d_mm / 1000).toFixed(3) + T(' m', ' 米') : '') : tr('LEDs not updating'), 'label small');
      l.position.set(mid.x, mid.y + 0.08, mid.z);
      this.add(l);
      const ip = f.ideal && f.ideal[n] && f.ideal[n].now;
      if (ip && a.fresh && r.east_m !== null) {
        const p0 = new THREE.Vector3(...w3(r.east_m, r.north_m, 0.01)), p1 = new THREE.Vector3(...w3(ip.east_m, ip.north_m, 0.01));
        this.add(seg(p0, p1, color, false, 0.9));
        const parts = [];
        if (a.lr_mm !== null) parts.push(T('', a.lr_mm >= 0 ? '偏左 ' : '偏右 ') + fmtMm(a.lr_mm) + ' mm' + T(a.lr_mm >= 0 ? ' left' : ' right', ''));
        if (a.ud_mm !== null) parts.push(T('', a.ud_mm >= 0 ? '偏低 ' : '偏高 ') + fmtMm(a.ud_mm) + ' mm' + T(a.ud_mm >= 0 ? ' low' : ' high', ''));
        if (a.heading_err_deg !== null && a.heading_err_deg !== undefined)
          parts.push(T('heading ', '朝向偏 ') + Math.abs(a.heading_err_deg).toFixed(1) + T('° off', '°'));
        // hung under the middle of the beam (the distance stands above it), on the screen, so that also from straight
        // above it keeps clear of the robots and their labels; two short lines
        const t = label(parts.slice(0, 2).join(' · ') + (parts.length > 2 ? '<br>' + parts[2] : ''), 'label under');
        t.center.set(0.5, 0.0);
        t.position.copy(mid);
        this.add(t);
        // the landing ring closes once when both are within 5 mm
        const k = this.animOf('landed', n, now, 0.8);
        const rr = k === null ? (a.level === 'good' ? 0.12 : 0.2) : 0.2 - 0.08 * k;
        const ring = new THREE.Mesh(new THREE.RingGeometry(rr, rr + 0.015, 48, 1, 0, a.level === 'good' ? Math.PI * 2 : Math.PI * 1.7),
          new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide, transparent: true, opacity: 0.9 }));
        ring.rotation.x = -Math.PI / 2; ring.position.copy(p1);
        this.add(ring);
      }
    }
  }

  // ---------------------------------------------------------------- search: a magnified spiral at the deputy's line (7.7)
  _search(f, now) {
    const s = f.search;
    const R = this.robots[f.deputy];
    if (!s || !R || !['SEARCHING', 'PAUSED', 'VERIFYING', 'CENTRING', 'FOUND', 'HOLDING'].includes(s.state) || !f.target) return;
    const mouth = R.mouthWorld();
    const d = dir3(f.target.az_deg, f.target.alt_deg);
    const DIST = 2.0, HALF = 0.3;                                 // drawn 2 m out along the line to the star, 0.6 m wide
    const centre = mouth.clone().add(new THREE.Vector3(d[0], d[1], d[2]).multiplyScalar(DIST));
    // the spiral's plane: across the line of sight
    const up = new THREE.Vector3(0, 1, 0), los = new THREE.Vector3(d[0], d[1], d[2]);
    const u = new THREE.Vector3().crossVectors(los, up).normalize(), v = new THREE.Vector3().crossVectors(u, los).normalize();
    const span = Math.max(1, s.rings) * s.step_arcsec;            // arcsec from the middle to the edge
    const scale = HALF / span;                                    // metres per arcsec: magnified a great deal
    const mag = Math.round(scale / (Math.PI / 180 / 3600 * DIST));
    const pts = (s.path || []).map(p => centre.clone().addScaledVector(u, p[0] * scale).addScaledVector(v, -p[1] * scale));
    if (pts.length > 1) this.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lineMat(new THREE.Color(f.robots[f.deputy].color), false)));
    const box = [[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]].map(([a, b]) => centre.clone().addScaledVector(u, a * HALF).addScaledVector(v, b * HALF));
    this.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(box), lineMat(COL.grey, false, 0.5)));
    const l = label(T('Search, drawn ' + mag.toLocaleString('en') + ' times larger', '螺旋搜索，放大 ' + mag.toLocaleString('en') + ' 倍画的'), 'label small');
    l.position.copy(box[2]);
    this.add(l);
    const k = this.animOf('found', f.deputy, now, 1.2);
    const N = this.robots.Navis;
    if (k !== null && N && N.fibreUnit) {
      N.fibreUnit.material.emissive = new THREE.Color(0x3ddc84).multiplyScalar(Math.sin(Math.PI * k));
    } else if (N && N.fibreUnit && N.fibreUnit.material.emissive) {
      N.fibreUnit.material.emissive.setHex(0x000000);
    }
  }
}
