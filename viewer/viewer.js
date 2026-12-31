// The page of the 3D viewer. bridge/viewer.py serves it and has the rooms. Coordinates are those of the model: metres, y up.
import * as THREE from 'three';
import { OrbitControls } from './vendor/three/examples/jsm/controls/OrbitControls.js';
import { GLTFLoader } from './vendor/three/examples/jsm/loaders/GLTFLoader.js';

const $ = id => document.getElementById(id), canvas = $('view'), stage = $('stage'), clamp = THREE.MathUtils.clamp;
const V = (...a) => new THREE.Vector3(...a);
const PICTURE = 1536;                                       // longer side of the picture for the chat
const FILM = 36;                                            // mm, for the lens

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setClearColor(0x292d36);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.15;
const scene = new THREE.Scene(), sun = new THREE.DirectionalLight(0xfff1df, 2), fill = new THREE.DirectionalLight(0xdceaff, .5);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow, { normalBias: .015, bias: -.00015, radius: 3 });
fill.position.set(5, 6, -4);
scene.add(new THREE.HemisphereLight(0xffffff, 0x9b9b92, 2.1), sun, sun.target, fill);
const pcam = new THREE.PerspectiveCamera(60, 4 / 3, .025, 200), ocam = new THREE.OrthographicCamera(-3, 3, 3, -3, .025, 200);

let camera = pcam, mode = 'orbit', lens = 24, aspect = 4 / 3, vertical = false, orthoWidth = 6, controls = null, yaw = -Math.PI / 2, pitch = 0;
let room = null, version = null, model = null, objects = [], selected = new Set(), center = V(), radius = 6, views = {}, dirty = true;
const redraw = () => { dirty = true; };
const say = (text, bad = false) => { $('note').textContent = text; $('note').classList.toggle('bad', bad); };

async function api(path, body) {
  const r = await fetch('/api/' + path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' });
  const d = await r.json().catch(() => ({ message: 'The bridge gave no valid answer.' }));
  if (!r.ok) throw Error(d.message);
  return d;
}

// --- camera ---

function frameSize() {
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

function setMode(m) {
  keys.clear();
  mode = m;
  if (m === 'walk') {
    camera = pcam;
    pcam.position.set(center.x, 1.55, center.z);
    pcam.up.set(0, 1, 0);
    yaw = -Math.PI / 2; pitch = 0;
    setVisible(objects.filter(o => o.wall || o.ceiling), true);
    makeControls(pose().target);
  } else if (m === 'top') {
    camera = ocam;
    ocam.position.set(center.x, center.y + radius * 2, center.z);
    ocam.up.set(0, 0, -1);
    orthoWidth = radius; ocam.zoom = 1;
    setVisible(objects.filter(o => o.ceiling), false);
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
  list();
}

// The camera that draws. With corrected verticals it looks level and the picture is shifted, like a shift lens.
function drawing() {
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

function draw() {
  if (!controls) return;
  const c = drawing();
  renderer.render(scene, c.cam);
  if (document.activeElement !== $('height')) $('height').value = c.eye.y.toFixed(2);
  $('fov').textContent = camera === ocam ? `Frame width ${(orthoWidth / ocam.zoom).toFixed(2)} m` : `Horizontal FOV ${THREE.MathUtils.radToDeg(2 * Math.atan(FILM / 2 / lens)).toFixed(1)}°`;
}

// --- objects ---

const size = o => o.bounds.getSize(V()).toArray();
const picked = () => objects.filter(o => selected.has(o));

function setVisible(items, on) {
  for (const o of items) o.visible = o.node.visible = on;
  renderer.shadowMap.needsUpdate = true;
  redraw();
}

function list() {
  const q = $('search').value.toLowerCase(), groups = new Map();
  for (const o of objects) groups.set(o.group, [...groups.get(o.group) ?? [], o]);
  $('objects').replaceChildren();
  for (const items of groups.values()) {
    const name = items[0].title;
    if (![name, ...items.map(o => o.name)].some(n => n.toLowerCase().includes(q))) continue;
    const label = document.createElement('label'), box = document.createElement('input'), text = document.createElement('span');
    box.type = 'checkbox';
    box.checked = items.every(o => o.visible);
    box.indeterminate = !box.checked && items.some(o => o.visible);
    box.onchange = () => { setVisible(items, box.checked); list(); };
    text.textContent = name + (items.length > 1 ? ` · ${items.length} layers` : '');
    text.onclick = e => { e.preventDefault(); select(items, e.shiftKey || e.metaKey || e.ctrlKey); };
    label.classList.toggle('selected', items.some(o => selected.has(o)));
    label.append(box, text);
    $('objects').append(label);
  }
  $('walls').textContent = (objects.some(o => o.wall && o.visible) ? 'Hide' : 'Show') + ' walls';
  $('ceiling').textContent = (objects.some(o => o.ceiling && o.visible) ? 'Hide' : 'Show') + ' ceiling';
}

function highlight(on = true) {
  for (const o of objects) for (const [mesh, plain, marked] of o.meshes) mesh.material = on && selected.has(o) ? marked : plain;
  redraw();
}

function showSelection() {
  highlight();
  $('selection').replaceChildren();
  if (!selected.size) $('selection').textContent = 'Click an object in the scene';
  else {
    const title = document.createElement('strong');
    title.textContent = selected.size + ' selected';
    $('selection').append(title);
    for (const o of picked()) {
      const line = document.createElement('div');
      line.textContent = `${o.name} — ${size(o).map(x => x.toFixed(2)).join(' × ')} m`;
      $('selection').append(line);
    }
  }
  list();
}

// One after the other, so that an older selection never overwrites a newer one.
let writing = Promise.resolve(), serial = 0;
function saveSelection() {
  const n = ++serial, tell = text => { if (n === serial) $('selectionStatus').textContent = text; };
  const body = { room, objects: picked().map(o => ({ name: o.name, id: o.id, size: size(o), center: o.bounds.getCenter(V()).toArray() })) };
  tell('Saving selection…');
  writing = writing.then(() => n === serial ? api('selection', body) : null).then(() => tell('The chat knows the selection'), e => tell('Not saved: ' + e.message));
}

function select(items, extend = false) {
  const remove = extend && items.every(o => selected.has(o));
  if (!extend) selected.clear();
  for (const o of items) remove ? selected.delete(o) : selected.add(o);
  showSelection();
  saveSelection();
}

const ray = new THREE.Raycaster();
function pick(e) {
  const b = canvas.getBoundingClientRect(), extend = e.shiftKey || e.metaKey || e.ctrlKey;
  ray.setFromCamera(new THREE.Vector2((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2), drawing().cam);
  const owner = new Map(objects.filter(o => o.visible).flatMap(o => o.meshes.map(([m]) => [m, o])));
  const hit = ray.intersectObjects([...owner.keys()], false)[0];
  if (hit) select([owner.get(hit.object)], extend); else if (!extend && selected.size) select([]);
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
canvas.addEventListener('pointerup', e => { if (drag?.button === 0 && drag.moved < 6) pick(e); drag = null; });
canvas.addEventListener('pointercancel', () => { drag = null; });
window.addEventListener('keydown', e => {
  if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
  if (e.key === 'Escape') return select([]);
  if ((e.metaKey || e.ctrlKey) && e.code === 'KeyA') { e.preventDefault(); return select(objects); }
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

// --- views and pictures ---

function snapshot() {
  const c = drawing(), p = pose();
  return {
    view: { eye: c.eye.toArray(), target: c.target.toArray(), up: c.up.toArray(), shift: c.shift, projection: camera === ocam ? 'orthographic' : 'perspective',
      ortho_width: orthoWidth / ocam.zoom, mode, lens_mm: lens, aspect: $('ratio').value, hidden: objects.filter(o => !o.visible).map(o => o.name) },
    state: { eye: p.eye.toArray(), target: p.target.toArray(), up: p.up.toArray(), yaw, pitch, vertical },
  };
}

function restore({ view: v, state: s = {} }) {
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
  const hidden = new Set(v.hidden);
  for (const on of [true, false]) setVisible(objects.filter(o => hidden.has(o.name) !== on), on);
  setProjection(v.projection, false);
  showMode();
  frameSize();
  list();
}

const ratio = () => $('ratio').value.split(':').reduce((a, b) => a / b);
function listViews(chosen = '') {
  $('saved').replaceChildren(new Option(Object.keys(views).length ? 'Saved views' : 'No saved views yet', ''), ...Object.keys(views).map(k => new Option(k, k)));
  $('saved').value = chosen;
}
const attempt = (what, f) => async () => { try { await f(); } catch (e) { $('status').textContent = `${what}: ${e.message}`; } };
$('saveView').onclick = attempt('View not saved', async () => {
  let n = 1;
  while (`View ${n}` in views) n++;
  views = (await api('views', { room, name: `View ${n}`, ...snapshot() })).views;
  listViews(`View ${n}`);
  $('status').textContent = `View ${n} saved.`;
});
$('loadView').onclick = () => { const v = views[$('saved').value]; if (v) restore({ view: v, state: v.state }); };
$('deleteView').onclick = attempt('View not deleted', async () => {
  if ($('saved').value) { views = (await api('views', { room, name: $('saved').value })).views; listViews(); }
});

// The view without marks, always of the same size, however big the window is.
function photograph() {
  const old = renderer.getPixelRatio(), size = renderer.getSize(new THREE.Vector2());
  highlight(false);
  renderer.setPixelRatio(1);
  renderer.setSize(Math.round(aspect >= 1 ? PICTURE : PICTURE * aspect), Math.round(aspect >= 1 ? PICTURE / aspect : PICTURE), false);
  draw();
  const png = canvas.toDataURL('image/png').split(',')[1];
  renderer.setPixelRatio(old);
  renderer.setSize(size.x, size.y, false);
  highlight();
  return png;
}

let following = null;
async function follow(id) {
  if (following === id) return;
  following = id;
  while (following === id) {
    const j = await api('render').catch(e => ({ id, state: 'running', message: e.message }));
    if (j.id !== id) break;
    $('status').textContent = j.state === 'running' && j.progress ? `${j.message} ${Math.round(j.progress * 100)} %` : j.message;
    if (j.state === 'done') { $('open').href = $('result').src = `/picture.png?id=${id}`; $('result').style.display = 'block'; }
    if (j.state !== 'running') break;
    await new Promise(r => setTimeout(r, 1500));
  }
  if (following === id) following = null;
}
$('renderRequest').onclick = attempt('No picture', async () => {
  const kind = $('renderType').value, ai = kind === 'image';
  $('status').textContent = 'Sending the view…';
  $('renderRequest').disabled = true;
  try {
    const visible = objects.filter(o => o.visible).map(o => o.name);
    const d = await api('render', { room, kind, light: $('light').value, view: snapshot().view, ...(ai ? { png: photograph(), visible } : {}) });
    $('status').textContent = d.message;
    if (d.job) follow(d.job);
  } finally { $('renderRequest').disabled = false; }
});

// --- buttons ---

for (const m of ['orbit', 'top', 'walk']) $(m).onclick = () => setMode(m);
for (const [id, k] of [['walls', 'wall'], ['ceiling', 'ceiling']]) $(id).onclick = () => { const them = objects.filter(o => o[k]); setVisible(them, !them.some(o => o.visible)); list(); };
$('reset').onclick = () => { setVisible(objects, true); setVisible(objects.filter(o => o.wall || o.ceiling), false); if (selected.size) select([]); setMode('orbit'); };
$('clearSelection').onclick = () => select([]);
$('search').oninput = list;
$('all').onclick = () => { setVisible(objects, true); list(); };
$('none').onclick = () => { setVisible(objects, false); list(); };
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
$('room').onchange = () => open($('room').value);

// --- the model ---

// What a node of the GLB is. The bridge and the skill room-from-glb write it into the extras; without them the name decides.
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

function forget() {
  if (!model) return;
  scene.remove(model);
  const every = new Set();
  model.traverse(m => m.geometry && every.add(m.geometry));
  for (const o of objects) for (const [, plain, marked] of o.meshes) for (const m of [plain, marked].flat()) { every.add(m); for (const v of Object.values(m)) if (v?.isTexture) every.add(v); }
  for (const x of every) x.dispose();
  model = null; objects = []; selected.clear();
}

async function load(state) {
  const id = room, again = version !== null, before = again ? snapshot() : null, marked = new Set(picked().map(o => o.name));
  const gltf = await new GLTFLoader().loadAsync(`/model.glb?id=${encodeURIComponent(id)}&version=${encodeURIComponent(state.version)}`);
  if (room !== id) return;                                  // another room was chosen meanwhile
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
  const box = new THREE.Box3().setFromObject(model);
  box.getCenter(center);
  radius = Math.max(...box.getSize(V()).toArray()) * 1.5;
  sun.target.position.copy(center);
  sun.position.copy(center).add(V(-5, 10, 6).multiplyScalar(Math.max(1, radius / 10)));
  Object.assign(sun.shadow.camera, { left: -radius, right: radius, top: radius, bottom: -radius, near: .1, far: radius * 5 + 15 });
  sun.shadow.camera.updateProjectionMatrix();
  $('count').textContent = `${objects.length} objects · ${gltf.parser.json.materials?.length ?? 0} materials · ${gltf.parser.json.textures?.length ?? 0} textures`;
  version = state.version;
  if (before) {                                             // the same place, and what is new is visible
    restore(before);
    objects.filter(o => marked.has(o.name)).forEach(o => selected.add(o));
  } else {
    setVisible(objects.filter(o => o.wall || o.ceiling), false);
    setMode('orbit');
    frameSize();
    const s = await api('selection').catch(() => ({}));
    if (s.room === id) { const names = new Set(s.objects.map(o => o.name)); objects.filter(o => names.has(o.name)).forEach(o => selected.add(o)); }
  }
  showSelection();
  console.info(`model of ${id}, version ${version}: ${objects.length} objects`);
}

let looking = false;
async function look() {                                     // is there a newer model?
  if (looking || !room || document.hidden) return;
  looking = true;
  const id = room;
  try {
    const s = await api('room?id=' + encodeURIComponent(id));
    if (room !== id) return;
    if (s.version && s.version !== version) await load(s);
    if (room !== id) return;
    say(s.state === 'error' ? s.message + (version ? ' This is an older version of the model.' : '') : s.state === 'building' ? s.message : '', s.state === 'error');
  } catch (e) {
    if (room === id) say(e.message === 'Failed to fetch' ? 'The bridge does not answer. The page goes on by itself when it runs again.' : 'The model cannot be shown: ' + e.message, true);
    console.warn(e);
  } finally { looking = false; }
}

async function open(id) {
  room = id; version = null; views = {};
  forget();
  $('selection').textContent = 'Click an object in the scene';
  $('selectionStatus').textContent = $('status').textContent = '';
  $('result').style.display = 'none';
  $('count').textContent = 'Loading model…';
  $('objects').replaceChildren();
  redraw();
  history.replaceState(null, '', '#' + encodeURIComponent(id));
  listViews();
  api('views?id=' + encodeURIComponent(id)).then(d => { if (room === id) { views = d.views; listViews(); } }).catch(console.warn);
  look();
}

async function rooms() {
  if (document.hidden) return;
  const d = await api('rooms').catch(() => null);
  if (!d) return room ? null : say('The bridge does not answer.', true);
  const wanted = JSON.stringify(d.rooms), wish = decodeURIComponent(location.hash.slice(1));
  if ($('room').dataset.list !== wanted) {
    $('room').dataset.list = wanted;
    $('room').replaceChildren(...d.rooms.map(r => new Option(r.title + (r.kind === 'chat' ? ' (made in a chat)' : ''), r.id)));
  }
  const has = i => d.rooms.some(r => r.id === i);
  if (!d.rooms.length) { $('count').textContent = ''; return say('No rooms yet. Scan one with the iPhone app, or let the chat make a model.'); }
  if (!has(room)) open(has(wish) ? wish : d.now ?? d.rooms[0].id);
  $('room').value = room;
}
window.addEventListener('hashchange', () => { const i = decodeURIComponent(location.hash.slice(1)); if (i !== room && [...$('room').options].some(o => o.value === i)) { $('room').value = i; open(i); } });

new ResizeObserver(frameSize).observe(stage);
showMode();
listViews();
rooms();
setInterval(rooms, 5000);
setInterval(look, 2000);
requestAnimationFrame(tick);
