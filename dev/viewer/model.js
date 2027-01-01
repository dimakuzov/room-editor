// The model on the page: loads a GLB, knows its things, hides, marks and finds them.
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
