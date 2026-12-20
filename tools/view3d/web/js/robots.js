// The robots in the scene, placed and turned as the state program says (plan 7.2, 7.4, 7.6, 7.8).
// Solid or see-through only from the *_from fields of the frame; the page judges nothing itself.
import * as THREE from 'three';
import { label } from './scene.js';
import { w3 } from './astro.js';
import { tr } from './i18n.js';
import * as navis from './robots/navis.js';
import * as sinistra from './robots/sinistra.js';
import * as dextra from './robots/dextra.js';

const MAKERS = { Navis: navis.make, Sinistra: sinistra.make, Dextra: dextra.make };
const OPACITY = { origin: 1, star: 1, led: 1, sim: 0.8, led_estimate: 0.45, steps: 0.45, hand: 0.45, none: 0.18 };   // led_estimate: distance measured, direction not
const D2R = Math.PI / 180;

function setOpacity(obj, a, grey) {
  obj.traverse(o => {
    if (o.material) {
      if (o.userData.color0 === undefined && o.material.color) o.userData.color0 = o.material.color.getHex();
      o.material.opacity = a;
      o.material.depthWrite = a > 0.6;
      if (o.material.color && o.userData.color0 !== undefined) {
        o.material.color.setHex(grey ? 0x6a6f78 : o.userData.color0);
      }
    }
  });
}

export class Robot {
  constructor(name, color, scene) {
    this.name = name;
    const parts = (MAKERS[name] || sinistra.make)(new THREE.Color(color).getHex());
    this.group = new THREE.Group();
    this.group.add(parts.body);
    this.group.add(parts.tube);
    this.group.add(parts.leds);
    this.body = parts.body; this.tube = parts.tube; this.leds = parts.leds;
    this.mouth = parts.tube.getObjectByName('mouth');
    this.fibreUnit = parts.body.getObjectByName('fibre_unit');
    this.label = label('<b>' + name + '</b>');
    this.label.position.set(0, 1.0, 0);
    this.group.add(this.label);
    scene.add(this.group);
    this.pos = null;            // shown position (east, north)
    this.from = null;           // slide: {from, to, t0}
    this.heading = 0; this.tau = 0;
    this.visible = true;
  }

  update(r, now) {
    if (!r) { this.group.visible = false; return; }
    this.group.visible = true;
    const grey = r.status === 'repair' || r.reply === 'no reply';
    const want = (r.east_m === null || r.east_m === undefined) ? null : [r.east_m, r.north_m];
    if (want) {
      if (!this.pos) this.pos = want.slice();
      const d = Math.hypot(want[0] - this.pos[0], want[1] - this.pos[1]);
      if (d > 0.05 && (!this.slide || this.slide.to[0] !== want[0] || this.slide.to[1] !== want[1])) {
        this.slide = { from: this.pos.slice(), to: want, t0: now };     // a big change slides in 1 s
      } else if (!this.slide) {
        this.pos = want;
      }
    }
    if (this.slide) {
      const k = Math.min(1, (now - this.slide.t0) / 1.0);
      const e = k * k * (3 - 2 * k);
      this.pos = [this.slide.from[0] + (this.slide.to[0] - this.slide.from[0]) * e, this.slide.from[1] + (this.slide.to[1] - this.slide.from[1]) * e];
      if (k >= 1) this.slide = null;
    }
    if (this.pos) {
      const p = w3(this.pos[0], this.pos[1]);
      this.group.position.set(p[0], p[1], p[2]);
    }
    if (r.heading_deg !== null && r.heading_deg !== undefined) this.heading = r.heading_deg;
    this.group.rotation.y = (90 - this.heading) * D2R;
    if (r.tau_deg !== null && r.tau_deg !== undefined) this.tau = r.tau_deg;
    this.tube.rotation.x = -this.tau * D2R;
    const posA = OPACITY[r.position_from] ?? 0.18;
    const headA = OPACITY[r.heading_from] ?? 0.18;
    setOpacity(this.body, Math.min(posA, Math.max(headA, 0.18)), grey);
    setOpacity(this.tube, OPACITY[r.pointing_from] ?? 0.18, grey);
    setOpacity(this.leds, r.led_on ? 1 : 0.35, false);
    let sub = r.status === 'repair' ? tr('In repair') : (r.reply === 'no reply' ? tr('No reply') : tr(r.label || ''));
    if (r.position_note) sub += '<br>' + tr(r.position_note);
    this.label.element.innerHTML = '<b>' + this.name + '</b><div class="sub">' + sub + '</div>';
    this.label.element.style.opacity = grey ? 0.6 : 1;
  }

  get sliding() { return !!this.slide; }

  // 2026-12-20: two arrows on the ground along the robot's own +x (the RC.translate forward direction) and +y (its
  // left), for the X/Y jog of the Robots panel. Children of the robot: they turn with it. Shown only while the panel
  // asks for them (pointer over the jog buttons, or a jog going on) and the heading is known.
  setJogArrows(show) {
    if (!this.arrows) {
      if (!show) return;
      this.arrows = new THREE.Group();
      this.arrows.name = 'jog_arrows';
      // body +x is the group's +x, body +y its -z (w3: north is -z; at heading 90° the robot faces east, its left north)
      for (const [name, dir, color] of [['X+', new THREE.Vector3(1, 0, 0), 0xffcc33], ['Y+', new THREE.Vector3(0, 0, -1), 0x7fb2ff]]) {
        const a = new THREE.ArrowHelper(dir, dir.clone().multiplyScalar(0.30).setY(0.02), 0.35, color, 0.09, 0.06);
        a.name = name;
        const l = label(name, 'label small');
        l.position.copy(dir.clone().multiplyScalar(0.72).setY(0.05));
        this.arrows.add(a, l);
      }
      this.group.add(this.arrows);
    }
    this.arrows.visible = show;          // the label renderer hides the X+ / Y+ words with it
  }

  // for the tests: the arrows' directions on the ground, as (east, north) unit vectors
  jogArrowDirs() {
    if (!this.arrows) return null;
    this.group.updateMatrixWorld(true);
    const out = {};
    for (const a of this.arrows.children) {
      if (!a.isObject3D || !a.name.endsWith('+') || a.element) continue;
      const q = new THREE.Quaternion();
      a.getWorldQuaternion(q);
      const v = new THREE.Vector3(0, 1, 0).applyQuaternion(q);       // an ArrowHelper points along its own +y
      out[a.name] = [v.x, -v.z];
    }
    return out;
  }

  mouthWorld() {
    const v = new THREE.Vector3();
    this.mouth.getWorldPosition(v);
    return v;
  }
}
