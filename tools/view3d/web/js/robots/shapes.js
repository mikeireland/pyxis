// Simple shapes for a robot (plan 7.2). Local axes of the returned groups: +X forward (the RC.translate +x),
// +Y up, +Z to the robot's right. Sizes from pyxis_params.py (inferred there) and the Pyxis paper (tube 94 mm).
// To use a glTF model later, change only the robot's own file (navis.js, sinistra.js, dextra.js).
import * as THREE from 'three';

export const SIZE = { chassisR: 0.28, chassisY0: 0.14, chassisY1: 0.30, platformR: 0.24, platformY: 0.44,
                      pivotY: 0.62, tubeD: 0.094, tubeL: 0.20, ledGap: 0.090 };

function mat(color, opts = {}) {
  return new THREE.MeshStandardMaterial(Object.assign({ color, roughness: 0.7, metalness: 0.1, transparent: true }, opts));
}

export function base(color) {
  const body = new THREE.Group();
  const c = new THREE.Mesh(new THREE.CylinderGeometry(SIZE.chassisR, SIZE.chassisR, SIZE.chassisY1 - SIZE.chassisY0, 6), mat(color));
  c.position.y = (SIZE.chassisY0 + SIZE.chassisY1) / 2;
  c.rotation.y = Math.PI / 6;
  body.add(c);
  for (let k = 0; k < 3; k++) {                       // three wheels
    const a = Math.PI / 2 + k * 2 * Math.PI / 3;
    const w = new THREE.Mesh(new THREE.CylinderGeometry(0.07, 0.07, 0.04, 16), mat(0x333842));
    w.rotation.z = Math.PI / 2;
    w.rotation.y = a;
    w.position.set(Math.cos(a) * 0.22, 0.07, -Math.sin(a) * 0.22);
    body.add(w);
  }
  for (let k = 0; k < 3; k++) {                       // three legs up to the platform
    const a = k * 2 * Math.PI / 3 + Math.PI / 3;
    const l = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.012, SIZE.platformY - SIZE.chassisY1, 8), mat(0x8a93a6));
    l.position.set(Math.cos(a) * 0.17, (SIZE.platformY + SIZE.chassisY1) / 2, -Math.sin(a) * 0.17);
    body.add(l);
  }
  const p = new THREE.Mesh(new THREE.CylinderGeometry(SIZE.platformR, SIZE.platformR, 0.02, 32), mat(color));
  p.position.y = SIZE.platformY;
  body.add(p);
  const post = new THREE.Mesh(new THREE.BoxGeometry(0.05, SIZE.pivotY - SIZE.platformY, 0.14), mat(0x8a93a6));
  post.position.y = (SIZE.pivotY + SIZE.platformY) / 2;
  body.add(post);
  // heading arrow at the front edge
  const arrow = new THREE.Mesh(new THREE.ConeGeometry(0.035, 0.09, 3), mat(0xffd34d, { emissive: 0x332200 }));
  arrow.rotation.z = -Math.PI / 2;
  arrow.position.set(SIZE.platformR + 0.03, SIZE.platformY + 0.012, 0);
  body.add(arrow);
  return body;
}

export function tube(color) {
  // pivot at the goniometer axis; the tube along +Y when vertical; rotation.x = -tau tilts it to the left (-Z)
  const t = new THREE.Group();
  t.position.y = SIZE.pivotY;
  const m = new THREE.Mesh(new THREE.CylinderGeometry(SIZE.tubeD / 2, SIZE.tubeD / 2, SIZE.tubeL, 24), mat(color, { metalness: 0.3 }));
  m.position.y = SIZE.tubeL / 2 - 0.03;
  t.add(m);
  const mouth = new THREE.Object3D();
  mouth.position.y = SIZE.tubeL - 0.03;
  mouth.name = 'mouth';
  t.add(mouth);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(SIZE.tubeD / 2, 0.006, 6, 24), mat(0x111111));
  ring.rotation.x = Math.PI / 2;
  ring.position.y = SIZE.tubeL - 0.03;
  t.add(ring);
  return t;
}

export function leds() {
  // two LEDs 90 mm apart one above the other, on the face that looks at Navis (+X, the deputy's forward)
  const g = new THREE.Group();
  for (const y of [SIZE.platformY - 0.10, SIZE.platformY - 0.10 + SIZE.ledGap]) {
    const l = new THREE.Mesh(new THREE.SphereGeometry(0.012, 12, 8), new THREE.MeshBasicMaterial({ color: 0xff3030, transparent: true }));
    l.position.set(SIZE.chassisR * 0.9, y, 0);
    g.add(l);
  }
  return g;
}
