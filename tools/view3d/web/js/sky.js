// The sky over Stromlo (plan 6.1): the plate solver's bright stars on a 50 m sphere, redrawn every second with the
// plate solver's own formulas; constellation lines on request; stars outside the common reach are dimmed (6.2).
import * as THREE from 'three';
import { altaz, dir3, minutesLeft } from './astro.js';
import { SKY_R, label } from './scene.js';
import { T } from './i18n.js';

const VERT = `
attribute float size; attribute float alpha; attribute vec3 tint; varying float vA; varying vec3 vC;
void main() { vA = alpha; vC = tint; vec4 mv = modelViewMatrix * vec4(position, 1.0); gl_Position = projectionMatrix * mv; gl_PointSize = size; }`;
const FRAG = `
varying float vA; varying vec3 vC;
void main() { vec2 p = gl_PointCoord - 0.5; float r = length(p); if (r > 0.5) discard; gl_FragColor = vec4(vC, vA * smoothstep(0.5, 0.2, r)); }`;

export class Sky {
  constructor(scene3, stars, lines) {
    this.s = scene3;
    this.stars = stars;
    this.n = stars.length;
    const g = new THREE.BufferGeometry();
    this.pos = new Float32Array(this.n * 3);
    this.size = new Float32Array(this.n);
    this.alpha = new Float32Array(this.n);
    this.tint = new Float32Array(this.n * 3);
    this.altaz = new Float32Array(this.n * 2);
    for (let i = 0; i < this.n; i++) {
      const m = stars[i].mag;
      this.size[i] = Math.max(1.6, Math.min(9, 7.5 - 1.15 * (m + 0.5)));  // brightest about 9 px, faintest 1.6 px
      this.tint.set([1, 1, 1], i * 3);
    }
    g.setAttribute('position', new THREE.BufferAttribute(this.pos, 3));
    g.setAttribute('size', new THREE.BufferAttribute(this.size, 1));
    g.setAttribute('alpha', new THREE.BufferAttribute(this.alpha, 1));
    g.setAttribute('tint', new THREE.BufferAttribute(this.tint, 3));
    this.geom = g;
    this.points = new THREE.Points(g, new THREE.ShaderMaterial({ vertexShader: VERT, fragmentShader: FRAG, transparent: true, depthWrite: false }));
    this.points.frustumCulled = false;
    scene3.scene.add(this.points);
    // constellation lines
    this.lineData = lines;
    this.lineGeom = new THREE.BufferGeometry();
    this.linePos = new Float32Array(lines.length * 6);
    this.lineGeom.setAttribute('position', new THREE.BufferAttribute(this.linePos, 3));
    this.lines = new THREE.LineSegments(this.lineGeom, new THREE.LineBasicMaterial({ color: 0x4a6aa8, transparent: true, opacity: 0.45 }));
    this.lines.visible = false;
    this.lines.frustumCulled = false;
    scene3.scene.add(this.lines);
    // below the common reach: a dark band from the horizon up (rebuilt when the limit changes)
    this.band = null; this.bandAlt = null;
    // horizon
    const hz = [];
    for (let a = 0; a <= 360; a += 2) { const d = dir3(a, 0); hz.push(d[0] * SKY_R, 0, d[2] * SKY_R); }
    const hg = new THREE.BufferGeometry(); hg.setAttribute('position', new THREE.Float32BufferAttribute(hz, 3));
    scene3.scene.add(new THREE.Line(hg, new THREE.LineBasicMaterial({ color: 0x5b6a88 })));
    this.rings = new THREE.Group();
    scene3.scene.add(this.rings);
    this.t = null;
  }

  setLines(on) { this.lines.visible = on; }

  setReachBand(minAlt) {
    if (this.bandAlt === minAlt) return;
    this.bandAlt = minAlt;
    if (this.band) { this.s.scene.remove(this.band); this.band.geometry.dispose(); }
    const th0 = (90 - minAlt) * Math.PI / 180;           // from the zenith angle of the limit down to the horizon
    const geo = new THREE.SphereGeometry(SKY_R * 0.995, 64, 16, 0, Math.PI * 2, th0, Math.PI / 2 - th0);
    this.band = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.45, side: THREE.BackSide, depthWrite: false }));
    this.s.scene.add(this.band);
  }

  // positions and brightness at time t; minAlt: lowest altitude all robots can reach
  update(t, minAlt) {
    this.t = t;
    for (let i = 0; i < this.n; i++) {
      const s = this.stars[i];
      const [alt, az] = altaz(s.ra, s.dec, t);
      this.altaz[2 * i] = alt; this.altaz[2 * i + 1] = az;
      const d = dir3(az, alt);
      this.pos[3 * i] = d[0] * SKY_R; this.pos[3 * i + 1] = d[1] * SKY_R; this.pos[3 * i + 2] = d[2] * SKY_R;
      const base = Math.max(0.25, Math.min(1, 1.15 - 0.15 * s.mag));
      this.alpha[i] = alt < 0 ? 0 : (alt < minAlt ? base * 0.35 : base);
    }
    this.geom.attributes.position.needsUpdate = true;
    this.geom.attributes.alpha.needsUpdate = true;
    if (this.lines.visible) {
      for (let k = 0; k < this.lineData.length; k++) {
        const [r1, d1, r2, d2] = this.lineData[k];
        const a = altaz(r1, d1, t), b = altaz(r2, d2, t);
        const p = dir3(a[1], a[0]), q = dir3(b[1], b[0]);
        const vis = a[0] > -2 && b[0] > -2 ? 0.995 : 0;
        this.linePos.set([p[0] * SKY_R * vis, p[1] * SKY_R * vis, p[2] * SKY_R * vis, q[0] * SKY_R * vis, q[1] * SKY_R * vis, q[2] * SKY_R * vis], k * 6);
      }
      this.lineGeom.attributes.position.needsUpdate = true;
    }
  }

  // "leaving soon" rings: an open ring whose gap grows as time runs out (plan 6.3)
  leavingRings(list, t, limit, leavingMin) {
    while (this.rings.children.length) {
      const c = this.rings.children.pop();
      c.geometry && c.geometry.dispose();
      if (c.element) c.element.remove();
    }
    for (const s of list) {
      const left = minutesLeft(s.ra, s.dec, t, limit);
      if (left === null || left <= 0 || left >= leavingMin) continue;
      const [alt, az] = altaz(s.ra, s.dec, t);
      const d = dir3(az, alt);
      const frac = Math.max(0.05, left / leavingMin);
      const ring = new THREE.Mesh(new THREE.RingGeometry(0.75, 0.9, 32, 1, 0, Math.PI * 2 * frac),
        new THREE.MeshBasicMaterial({ color: 0xffcc33, side: THREE.DoubleSide, transparent: true, opacity: 0.9 }));
      ring.position.set(d[0] * SKY_R * 0.99, d[1] * SKY_R * 0.99, d[2] * SKY_R * 0.99);
      ring.lookAt(0, 0, 0);
      this.rings.add(ring);
      const l = label(T('', '还剩 ') + Math.round(left) + T(' min left', ' 分钟'), 'label small');
      l.position.copy(ring.position).multiplyScalar(0.985);
      this.rings.add(l);
    }
  }

  // the star nearest to a screen point (pixels), within maxPx
  pick(camera, x, y, w, h, maxPx = 9) {
    let best = -1, bd = maxPx * maxPx;
    const v = new THREE.Vector3();
    for (let i = 0; i < this.n; i++) {
      if (this.altaz[2 * i] < 0) continue;
      v.set(this.pos[3 * i], this.pos[3 * i + 1], this.pos[3 * i + 2]).project(camera);
      if (v.z > 1 || v.z < -1) continue;
      const sx = (v.x + 1) / 2 * w, sy = (1 - v.y) / 2 * h;
      const d = (sx - x) ** 2 + (sy - y) ** 2;
      if (d < bd) { bd = d; best = i; }
    }
    return best;
  }
}
