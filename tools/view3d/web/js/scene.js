// The 3-D scene: ground, compass, the four views (plan 7.1): Free, Top, Side, Sky.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { dir3 } from './astro.js';
import { T } from './i18n.js';

export const SKY_R = 50;

export function label(text, cls = 'label') {
  const div = document.createElement('div');
  div.className = cls;
  div.innerHTML = text;
  const o = new CSS2DObject(div);
  o.center.set(0.5, 1.0);
  return o;
}

export class Scene {
  constructor(host) {
    this.host = host;
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    host.appendChild(this.renderer.domElement);
    this.labels = new CSS2DRenderer();
    this.labels.domElement.style.position = 'absolute';
    this.labels.domElement.style.top = '0';
    this.labels.domElement.style.pointerEvents = 'none';
    host.appendChild(this.labels.domElement);
    this.scene = new THREE.Scene();
    this.night = new THREE.Color(0x070b18);
    this.day = new THREE.Color(0x4a6b96);
    this.scene.background = this.night.clone();
    this.scene.add(new THREE.HemisphereLight(0xcfd8ff, 0x202430, 1.3));
    const sun = new THREE.DirectionalLight(0xffffff, 1.2);
    sun.position.set(3, 6, 2);
    this.scene.add(sun);
    this.world = new THREE.Group();
    this.scene.add(this.world);
    this._ground();
    this.persp = new THREE.PerspectiveCamera(50, 1, 0.05, 200);
    this.persp.position.set(-2.2, 2.4, 3.0);
    this.ortho = new THREE.OrthographicCamera(-3, 3, 2, -2, -100, 200);
    this.camera = this.persp;
    this.controls = new OrbitControls(this.persp, this.renderer.domElement);
    this.controls.target.set(0.6, 0.4, 0);
    this.controls.enableDamping = true;
    this.controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
    this.ocontrols = new OrbitControls(this.ortho, this.renderer.domElement);
    this.ocontrols.enableRotate = false;
    this.ocontrols.enabled = false;
    this.ocontrols.screenSpacePanning = true;
    this.view = 'free';
    this.sideAz = 180;
    this.across = false;           // Side view: false = looking along the star's azimuth, true = along the baseline
    window.addEventListener('resize', () => this.resize());
    this.resize();
  }

  _ground() {
    const g = new THREE.Mesh(new THREE.CircleGeometry(8, 64), new THREE.MeshStandardMaterial({ color: 0x1a2230, roughness: 1 }));
    g.rotation.x = -Math.PI / 2;
    g.position.y = -0.002;
    this.world.add(g);
    const grid = new THREE.GridHelper(8, 16, 0x3a4766, 0x26314a);       // 0.5 m
    this.world.add(grid);
    this.grid = grid;
    this.words = [];                                              // labels with words: made again when the language changes
    for (const [t, az] of [['N', 0], ['E', 90], ['S', 180], ['W', 270]]) {
      const l = label(T(t, { N: '北', E: '东', S: '南', W: '西' }[t]), 'label compass');
      this.words.push([l, () => T(t, { N: '北', E: '东', S: '南', W: '西' }[t])]);
      const d = dir3(az, 0);
      l.position.set(d[0] * 4.4, 0.02, d[2] * 4.4);
      this.world.add(l);
    }
    // distance rings every metre around Navis
    for (const r of [1, 2, 3]) {
      const ring = new THREE.Mesh(new THREE.RingGeometry(r - 0.004, r + 0.004, 96), new THREE.MeshBasicMaterial({ color: 0x3a4766, side: THREE.DoubleSide }));
      ring.rotation.x = -Math.PI / 2;
      ring.position.y = 0.001;
      this.world.add(ring);
      const l = label(r + T(' m', ' 米'), 'label small');
      this.words.push([l, () => r + T(' m', ' 米')]);
      l.position.set(r + 0.05, 0.01, 0.05);
      this.world.add(l);
    }
  }

  relabel() { for (const [l, f] of this.words || []) l.element.innerHTML = f(); }

  setDaylight(f) {
    this.scene.background.copy(this.night).lerp(this.day, Math.max(0, Math.min(1, f)));
  }

  resize() {
    const w = this.host.clientWidth || window.innerWidth, h = this.host.clientHeight || window.innerHeight;
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
    this.persp.aspect = w / h;
    this.persp.updateProjectionMatrix();
    const k = w / h, s = this.orthoHalf || 2.2;
    this.ortho.left = -s * k; this.ortho.right = s * k; this.ortho.top = s; this.ortho.bottom = -s;
    this.ortho.updateProjectionMatrix();
  }

  setView(v, sideAz) {
    this.view = v;
    if (sideAz !== undefined) this.sideAz = sideAz;
    const free = v === 'free' || v === 'sky';
    this.controls.enabled = free;
    this.ocontrols.enabled = !free;
    if (v === 'free') {
      this.camera = this.persp;
      this.persp.fov = 50; this.persp.updateProjectionMatrix();
      this.persp.position.set(-2.2, 2.4, 3.0);
      this.controls.target.set(0.6, 0.4, 0);
      this.controls.minDistance = 0.3; this.controls.maxDistance = 30;
      this.controls.rotateSpeed = 1.0;
    } else if (v === 'sky') {
      // stand beside Navis and look up; dragging turns the head (the target is just in front of the eye)
      this.camera = this.persp;
      this.persp.fov = 75; this.persp.updateProjectionMatrix();
      const d = dir3(this.sideAz, 55);
      this.persp.position.set(-0.6, 1.6, 0.6);
      this.controls.target.set(-0.6 + d[0] * 0.01, 1.6 + d[1] * 0.01, 0.6 + d[2] * 0.01);
      this.controls.minDistance = 0.01; this.controls.maxDistance = 0.01;
      this.controls.rotateSpeed = -0.35;
    } else if (v === 'top') {
      this.camera = this.ortho;
      this.orthoHalf = 2.2; this.resize();
      this.ortho.position.set(0.5, 40, 0);
      this.ortho.up.set(0, 0, -1);                     // north up
      this.ortho.lookAt(0.5, 0, 0);
      this.ocontrols.target.set(0.5, 0, 0);
      this.ortho.zoom = 1; this.ortho.updateProjectionMatrix();
    } else if (v === 'side') {
      // looking horizontally along the star's azimuth: the baseline spreads left to right and the heights compare.
      // The tubes lean towards the star, so their tilt is edge-on here; 'across' looks along the baseline instead
      // (from the east side of it), where the tilt shows but the robots stand behind one another.
      this.camera = this.ortho;
      this.orthoHalf = 1.4; this.resize();
      const d = dir3(this.sideAz + (this.across ? 90 : 0), 0);
      this.ortho.up.set(0, 1, 0);
      this.ortho.position.set(-d[0] * 40, 0.6, -d[2] * 40);
      this.ortho.lookAt(0, 0.6, 0);
      this.ocontrols.target.set(0, 0.6, 0);
      this.ortho.zoom = 1; this.ortho.updateProjectionMatrix();
    }
  }

  render() {
    if (this.controls.enabled) this.controls.update();
    if (this.ocontrols.enabled) this.ocontrols.update();
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
  }
}
