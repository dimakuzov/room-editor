#!/usr/bin/env python3
"""Writes the camera and the model on the page of the 3D viewer into the folder of the user.   python3 write_scene.py home

home: the folder with models/. Run write_page.py, write_scene.py, write_rooms.py and write_server.py, then
open_viewer.py, which checks and starts it all.
"""
# Complete by itself: run it from anywhere, unchanged.
import os
import sys

FILES = {}

FILES['page/scene.js'] = r'''// The camera, the light and the drawing of the page. Nothing here knows of rooms or of the server. Coordinates are those of the model: metres, y up.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

export const $ = id => document.getElementById(id), canvas = $('view'), stage = $('stage'), clamp = THREE.MathUtils.clamp;
export const V = (...a) => new THREE.Vector3(...a);
const FILM = 36;                                            // mm, for the lens

export const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setClearColor(0x292d36);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.15;
export const scene = new THREE.Scene(), sun = new THREE.DirectionalLight(0xfff1df, 2), fill = new THREE.DirectionalLight(0xdceaff, .5);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow, { normalBias: .015, bias: -.00015, radius: 3 });
fill.position.set(5, 6, -4);
scene.add(new THREE.HemisphereLight(0xffffff, 0x9b9b92, 2.1), sun, sun.target, fill);
const pcam = new THREE.PerspectiveCamera(60, 4 / 3, .025, 200), ocam = new THREE.OrthographicCamera(-3, 3, 3, -3, .025, 200);

let camera = pcam, mode = 'orbit', lens = 24, aspect = 4 / 3, vertical = false, orthoWidth = 6, controls = null, yaw = -Math.PI / 2, pitch = 0, dirty = true;
export const place = { center: V(), radius: 6 };            // of the model
export const on = { mode() {}, pick() {}, escape() {}, all() {} };          // set by viewer.js: the mode changes, a click, Escape, Cmd/Ctrl+A
export const redraw = () => { dirty = true; };

// --- camera ---

export function frameSize() {
  let w = stage.clientWidth, h = stage.clientHeight;
  if (!w || !h) return;
  if (w / h > aspect) w = h * aspect; else h = w / aspect;
  renderer.setSize(Math.floor(w), Math.floor(h));
  redraw();
}

function updateProjection() {
  pcam.aspect = aspect;
  pcam.fov = THREE.MathUtils.radToDeg(2 * Math.atan(FILM / (2 * lens * aspect)));
  pcam.updateProjectionMatrix();
  Object.assign(ocam, { left: -orthoWidth / 2, right: orthoWidth / 2, top: orthoWidth / (2 * aspect), bottom: -orthoWidth / (2 * aspect) });
  ocam.updateProjectionMatrix();
  redraw();
}

function makeControls(target) {
  controls?.dispose();
  controls = new OrbitControls(camera, canvas);
  controls.target.copy(target);
  const free = mode !== 'walk';
  Object.assign(controls, { enableDamping: true, dampingFactor: .12, enableRotate: mode === 'orbit', enablePan: free, enableZoom: free, enabled: free,
    minDistance: .15, maxDistance: 60, minZoom: .05, maxZoom: 40, maxPolarAngle: Math.PI - .0001 });
  if (mode === 'orbit') controls.listenToKeyEvents(orbitKeyboard);
  controls.addEventListener('change', redraw);
  controls.update();
}

function pose() {
  const eye = camera.position.clone();
  const look = V(Math.cos(yaw) * Math.cos(pitch), Math.sin(pitch), Math.sin(yaw) * Math.cos(pitch));
  return { eye, target: mode === 'walk' ? eye.clone().add(look) : controls.target.clone(), up: camera.up.clone() };
}

function setProjection(type, preserve = true) {
  const p = controls ? pose() : null;
  if (mode === 'top') type = 'orthographic';
  if (mode === 'walk') type = 'perspective';
  const next = type === 'orthographic' ? ocam : pcam;
  if (next !== camera && p && preserve) {           // what is at the target keeps its size
    if (next === ocam) { orthoWidth = p.eye.distanceTo(p.target) * FILM / lens; ocam.zoom = 1; }
    else p.eye.copy(p.target).add(camera.position.clone().sub(p.target).setLength(orthoWidth / ocam.zoom * lens / FILM));
    next.position.copy(p.eye);
    next.up.copy(p.up);
    camera = next;
    makeControls(p.target);
  } else camera = next;
  $('projection').value = type;
  $('projection').disabled = mode !== 'orbit';
  $('lens').disabled = $('vertical').disabled = type === 'orthographic';
  updateProjection();
}

function showMode() {
  $('walkpad').hidden = mode !== 'walk';
  for (const m of ['orbit', 'top', 'walk']) $(m).classList.toggle('active', m === mode);
  $('help').textContent = { walk: 'WASD / arrows to move · Drag to look', top: 'Orthographic top · Right / modifier drag to pan · Scroll to zoom',
    orbit: 'Left drag: orbit · Right or Shift/Cmd/Ctrl drag: pan · Scroll: zoom · WASD / arrows: pan' }[mode];
}

export function setMode(m) {
  keys.clear();
  mode = m;
  const { center, radius } = place;
  on.mode(m);
  if (m === 'walk') {
    camera = pcam;
    pcam.position.set(center.x, 1.55, center.z);
    pcam.up.set(0, 1, 0);
    yaw = -Math.PI / 2; pitch = 0;
    makeControls(pose().target);
  } else if (m === 'top') {
    camera = ocam;
    ocam.position.set(center.x, center.y + radius * 2, center.z);
    ocam.up.set(0, 0, -1);
    orthoWidth = radius; ocam.zoom = 1;
    makeControls(center);
  } else {
    camera = pcam;
    const t = V(center.x, .65, center.z);
    pcam.position.copy(t).add(V(radius * .55, radius * .65, radius * .55));
    pcam.up.set(0, 1, 0);
    makeControls(t);
  }
  setProjection(m === 'top' ? 'orthographic' : 'perspective', false);
  showMode();
}

// The camera that draws. With corrected verticals it looks level and the picture is shifted, like a shift lens.
export function drawing() {
  const p = pose();
  if (camera === pcam && vertical) {
    const d = p.target.clone().sub(p.eye), h = Math.hypot(d.x, d.z);
    if (h > .0001) {
      const c = pcam.clone(), target = p.eye.clone().add(V(d.x, 0, d.z)), shift = 2 * lens * aspect / FILM * d.y / h;
      c.up.set(0, 1, 0);
      c.lookAt(target);
      c.updateMatrixWorld(true);
      c.projectionMatrix.elements[9] = shift;
      c.projectionMatrixInverse.copy(c.projectionMatrix).invert();
      return { cam: c, eye: p.eye, target, up: c.up, shift };
    }
  }
  if (mode === 'walk') { camera.lookAt(p.target); camera.updateMatrixWorld(true); }
  return { cam: camera, ...p, shift: 0 };
}

export function draw() {
  if (!controls) return;
  const c = drawing();
  renderer.render(scene, c.cam);
  if (document.activeElement !== $('height')) $('height').value = c.eye.y.toFixed(2);
  $('fov').textContent = camera === ocam ? `Frame width ${(orthoWidth / ocam.zoom).toFixed(2)} m` : `Horizontal FOV ${THREE.MathUtils.radToDeg(2 * Math.atan(FILM / 2 / lens)).toFixed(1)}°`;
}

// --- mouse and keys ---

const orbitKeyboard = new EventTarget(), keys = new Map();
const ARROW = { KeyW: 'ArrowUp', KeyA: 'ArrowLeft', KeyS: 'ArrowDown', KeyD: 'ArrowRight' }, MOVE = { ArrowUp: 'w', ArrowLeft: 'a', ArrowDown: 's', ArrowRight: 'd' };
let drag = null, last = performance.now();
canvas.addEventListener('contextmenu', e => e.preventDefault());
canvas.addEventListener('pointerdown', e => {
  canvas.focus();
  drag = { x: e.clientX, y: e.clientY, moved: 0, button: e.button };
  if (mode === 'walk') canvas.setPointerCapture(e.pointerId);
});
canvas.addEventListener('pointermove', e => {
  if (!drag) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
  drag.moved += Math.abs(dx) + Math.abs(dy);
  drag.x = e.clientX; drag.y = e.clientY;
  if (mode === 'walk' && drag.button === 0) { yaw += dx * .005; pitch = clamp(pitch - dy * .005, -1.45, 1.45); redraw(); }
});
canvas.addEventListener('pointerup', e => { if (drag?.button === 0 && drag.moved < 6) on.pick(e); drag = null; });
canvas.addEventListener('pointercancel', () => { drag = null; });
window.addEventListener('keydown', e => {
  if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
  if (e.key === 'Escape') return on.escape();
  if ((e.metaKey || e.ctrlKey) && e.code === 'KeyA') { e.preventDefault(); return on.all(); }
  const code = ARROW[e.code] || e.code;
  if (!MOVE[code] || e.metaKey || e.ctrlKey || e.altKey) return;
  if (mode === 'orbit') { e.preventDefault(); orbitKeyboard.dispatchEvent(new KeyboardEvent('keydown', { code, key: code, shiftKey: e.shiftKey, repeat: e.repeat, cancelable: true })); }
  if (mode === 'walk') { e.preventDefault(); keys.set(MOVE[code], performance.now() + 750); }         // ends by itself if the keyup is lost
}, true);
window.addEventListener('keyup', e => keys.delete(MOVE[ARROW[e.code] || e.code]), true);
window.addEventListener('blur', () => keys.clear());
for (const b of document.querySelectorAll('[data-key]')) {
  b.onpointerdown = e => { e.preventDefault(); b.setPointerCapture(e.pointerId); keys.set(b.dataset.key, Infinity); };
  b.onpointerup = b.onpointercancel = () => keys.delete(b.dataset.key);
}

function tick(t) {
  const dt = Math.min(.04, (t - last) / 1000);
  last = t;
  if (mode === 'walk') {
    for (const [k, end] of keys) if (t > end) keys.delete(k);
    const f = V(Math.cos(yaw), 0, Math.sin(yaw)), r = V(-Math.sin(yaw), 0, Math.cos(yaw)), d = V();
    if (keys.has('w')) d.add(f);
    if (keys.has('s')) d.sub(f);
    if (keys.has('a')) d.sub(r);
    if (keys.has('d')) d.add(r);
    if (d.lengthSq()) { camera.position.addScaledVector(d.normalize(), dt * 1.5); redraw(); }
  } else controls?.update();
  if (dirty) { dirty = false; draw(); }                     // nothing moves: nothing to draw, the battery lasts longer
  requestAnimationFrame(tick);
}

// --- the camera as data, for saved views and pictures ---

const ratio = () => $('ratio').value.split(':').reduce((a, b) => a / b);

export function cameraData() {
  const c = drawing(), p = pose();
  return {
    view: { eye: c.eye.toArray(), target: c.target.toArray(), up: c.up.toArray(), shift: c.shift, projection: camera === ocam ? 'orthographic' : 'perspective',
      ortho_width: orthoWidth / ocam.zoom, mode, lens_mm: lens, aspect: $('ratio').value },
    state: { eye: p.eye.toArray(), target: p.target.toArray(), up: p.up.toArray(), yaw, pitch, vertical },
  };
}

export function useCamera(v, s = {}) {
  keys.clear();
  mode = v.mode; lens = v.lens_mm; vertical = !!s.vertical;
  $('lens').value = lens; $('ratio').value = v.aspect; $('vertical').value = vertical ? '1' : '0';
  aspect = ratio();
  camera = v.projection === 'orthographic' ? ocam : pcam;
  camera.position.fromArray(s.eye ?? v.eye);
  camera.up.fromArray(s.up ?? v.up);
  orthoWidth = v.ortho_width; ocam.zoom = 1;
  yaw = s.yaw ?? -Math.PI / 2; pitch = s.pitch ?? 0;
  makeControls(V().fromArray(s.target ?? v.target));
  setProjection(v.projection, false);
  showMode();
  frameSize();
}

// The view, always of the same size, however big the window is. PNG as base64.
export function photograph(longer = 1536) {
  const old = renderer.getPixelRatio(), size = renderer.getSize(new THREE.Vector2());
  renderer.setPixelRatio(1);
  renderer.setSize(Math.round(aspect >= 1 ? longer : longer * aspect), Math.round(aspect >= 1 ? longer / aspect : longer), false);
  draw();
  const png = canvas.toDataURL('image/png').split(',')[1];
  renderer.setPixelRatio(old);
  renderer.setSize(size.x, size.y, false);
  redraw();
  return png;
}

// Light and shadow for a model of this size.
export function fit(box) {
  box.getCenter(place.center);
  place.radius = Math.max(...box.getSize(V()).toArray()) * 1.5;
  const { center, radius } = place;
  sun.target.position.copy(center);
  sun.position.copy(center).add(V(-5, 10, 6).multiplyScalar(Math.max(1, radius / 10)));
  Object.assign(sun.shadow.camera, { left: -radius, right: radius, top: radius, bottom: -radius, near: .1, far: radius * 5 + 15 });
  sun.shadow.camera.updateProjectionMatrix();
}

// --- buttons of the camera ---

for (const m of ['orbit', 'top', 'walk']) $(m).onclick = () => setMode(m);
$('lens').onchange = () => { lens = clamp(+$('lens').value || 24, 12, 120); $('lens').value = lens; updateProjection(); };
$('height').onchange = () => {
  const h = parseFloat($('height').value);
  if (!Number.isFinite(h)) return;
  if (mode !== 'walk') controls.target.y += h - camera.position.y;
  camera.position.y = h;
  redraw();
};
$('ratio').onchange = () => { aspect = ratio(); updateProjection(); frameSize(); };
$('vertical').onchange = () => { vertical = $('vertical').value === '1'; redraw(); };
$('projection').onchange = () => setProjection($('projection').value);

new ResizeObserver(frameSize).observe(stage);
showMode();
requestAnimationFrame(tick);
'''

FILES['page/model.js'] = r'''// The model on the page: loads a GLB, knows its things, hides, marks and finds them.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { V, canvas, drawing, fit, redraw, renderer, scene } from './scene.js';

export const objects = [], selected = new Set();            // {name, title, group, id, wall, ceiling, node, meshes, bounds, visible}
let model = null;

export const size = o => o.bounds.getSize(V()).toArray();
export const picked = () => objects.filter(o => selected.has(o));

export function setVisible(items, on) {
  for (const o of items) o.visible = o.node.visible = on;
  renderer.shadowMap.needsUpdate = true;
  redraw();
}

export function highlight(on = true) {
  for (const o of objects) for (const [mesh, plain, marked] of o.meshes) mesh.material = on && selected.has(o) ? marked : plain;
  redraw();
}

const ray = new THREE.Raycaster();
// The thing below the mouse.
export function under(e) {
  const b = canvas.getBoundingClientRect();
  ray.setFromCamera(new THREE.Vector2((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2), drawing().cam);
  const owner = new Map(objects.filter(o => o.visible).flatMap(o => o.meshes.map(([m]) => [m, o])));
  const hit = ray.intersectObjects([...owner.keys()], false)[0];
  return hit && owner.get(hit.object);
}

// What a node of the GLB is. The skill room-from-glb writes it into the extras; without them the name decides.
function describe(def, i) {
  const x = def.extras ?? {}, name = def.name || `Object ${i}`;
  let part = x.room_viewer_part, of = x.room_viewer_of;
  if (!part && /^wall-/.test(x.id ?? '')) [part, of] = ['wall', x.id];
  if (!part && ['floor', 'ceiling'].includes(x.id)) part = of = x.id;
  if (!part && !x.room_viewer_id && !x.id) part = /^wall\b/i.test(name) ? 'wall' : /^ceiling$/i.test(name) ? 'ceiling' : undefined;
  const words = s => s.charAt(0).toUpperCase() + s.slice(1).replace(/[-_]/g, ' ');
  const title = !part || !of ? name : part === of || of.startsWith(part) ? words(of) : words(part) + ' ' + of.replace(/[-_]/g, ' ');
  return { name, title, group: part ? `${part}:${of ?? name}` : `#${i}`, id: x.room_viewer_id ?? of ?? x.id ?? '', wall: part === 'wall', ceiling: part === 'ceiling' };
}

export function forget() {
  if (!model) return;
  scene.remove(model);
  const every = new Set();
  model.traverse(m => m.geometry && every.add(m.geometry));
  for (const o of objects) for (const [, plain, marked] of o.meshes) for (const m of [plain, marked].flat()) { every.add(m); for (const v of Object.values(m)) if (v?.isTexture) every.add(v); }
  for (const x of every) x.dispose();
  model = null; objects.length = 0; selected.clear();
}

// Loads a model in place of the last one. `wanted` is asked when it has arrived: false if another room was chosen meanwhile.
export async function load(url, wanted) {
  const gltf = await new GLTFLoader().loadAsync(url);
  if (!wanted()) return null;
  const nodes = await gltf.parser.getDependencies('node'), defs = gltf.parser.json.nodes;
  forget();
  model = gltf.scene;
  scene.add(model);
  model.updateMatrixWorld(true);
  const mark = m => { const c = m.clone(); c.color?.lerp(new THREE.Color(0x44aaff), .52); if (c.emissive) { c.emissive.set(0x123a66); c.emissiveIntensity = .35; } return c; };
  defs.forEach((def, i) => {
    if (def.mesh === undefined) return;
    const o = { ...describe(def, i), node: nodes[i], meshes: [], bounds: new THREE.Box3().setFromObject(nodes[i]), visible: true };
    nodes[i].traverse(m => {
      if (!m.isMesh) return;
      m.castShadow = !(o.wall || o.ceiling);
      m.receiveShadow = true;
      o.meshes.push([m, m.material, Array.isArray(m.material) ? m.material.map(mark) : mark(m.material)]);
    });
    objects.push(o);
  });
  fit(new THREE.Box3().setFromObject(model));
  return `${objects.length} objects · ${gltf.parser.json.materials?.length ?? 0} materials · ${gltf.parser.json.textures?.length ?? 0} textures`;
}
'''


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    for name, text in FILES.items():
        path = os.path.join(os.path.abspath(sys.argv[1]), 'viewer', *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.new', 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        os.replace(path + '.new', path)
        print('written: %s, %d bytes' % (path, len(text.encode())))


if __name__ == '__main__':
    main()
