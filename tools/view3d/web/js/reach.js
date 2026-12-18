// What each robot can reach (plan 6.2). Without turning the body: an arc from the zenith towards heading - 90 (its left)
// down to its largest tilt; a deputy can also lean to the other side (dashed: el_dir has to be changed first).
// After turning the body: a circle around the zenith; the common one (Navis's) is drawn, the sky below it is dimmed by sky.js.
import * as THREE from 'three';
import { dir3 } from './astro.js';
import { SKY_R } from './scene.js';

function arcPoints(az, fromAlt, toAlt) {
  const pts = [];
  for (let a = fromAlt; a >= toAlt - 1e-6; a -= 1) {
    const d = dir3(az, a);
    pts.push(new THREE.Vector3(d[0] * SKY_R * 0.99, d[1] * SKY_R * 0.99, d[2] * SKY_R * 0.99));
  }
  return pts;
}

export class Reach {
  constructor(scene3) {
    this.group = new THREE.Group();
    scene3.scene.add(this.group);
    this.key = null;
  }

  update(frame) {
    const parts = [frame.reach.common_min_alt_deg];
    for (const n of frame.order) {
      const r = frame.robots[n];
      if (r.status !== 'active') continue;
      parts.push(n, r.heading_deg === null ? 'x' : Math.round(r.heading_deg * 2) / 2, r.max_tilt_deg, (r.sides || []).join(''), r.side);
    }
    const key = parts.join('|');
    if (key === this.key) return;
    this.key = key;
    while (this.group.children.length) { const c = this.group.children.pop(); c.geometry.dispose(); }
    // the common circle
    const circ = [];
    for (let a = 0; a <= 360; a += 2) {
      const d = dir3(a, frame.reach.common_min_alt_deg);
      circ.push(new THREE.Vector3(d[0] * SKY_R * 0.99, d[1] * SKY_R * 0.99, d[2] * SKY_R * 0.99));
    }
    this.group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(circ), new THREE.LineBasicMaterial({ color: 0x9fb0cc, transparent: true, opacity: 0.6 })));
    for (const n of frame.order) {
      const r = frame.robots[n];
      if (r.status !== 'active' || r.heading_deg === null || r.heading_deg === undefined) continue;
      const color = new THREE.Color(r.color);
      const left = r.heading_deg - 90, right = r.heading_deg + 90;
      const sides = r.sides || ['+'];
      const mine = r.side === '-' ? right : left;
      const other = r.side === '-' ? left : right;
      const g1 = new THREE.BufferGeometry().setFromPoints(arcPoints(mine, 90, 90 - r.max_tilt_deg));
      this.group.add(new THREE.Line(g1, new THREE.LineBasicMaterial({ color, linewidth: 2 })));
      if (sides.length > 1) {
        const g2 = new THREE.BufferGeometry().setFromPoints(arcPoints(other, 90, 90 - r.max_tilt_deg));
        const l2 = new THREE.Line(g2, new THREE.LineDashedMaterial({ color, dashSize: 1.0, gapSize: 0.8, transparent: true, opacity: 0.7 }));
        l2.computeLineDistances();
        this.group.add(l2);
      }
    }
  }
}
