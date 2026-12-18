// Navis (the chief): white, with a box on top for the fibre injection unit. Returns body, tube, leds (none).
import * as THREE from 'three';
import { base, tube, SIZE } from './shapes.js';

export function make(color = 0xf2f2f2) {
  const body = base(color);
  const fi = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.09, 0.16),
    new THREE.MeshStandardMaterial({ color: 0x2b2f38, roughness: 0.6, transparent: true }));
  fi.position.set(-0.06, SIZE.platformY + 0.055, 0.10);
  fi.name = 'fibre_unit';
  body.add(fi);
  return { body, tube: tube(color), leds: new THREE.Group() };
}
