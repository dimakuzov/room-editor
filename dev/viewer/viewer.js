// The page of the 3D viewer: rooms, lists, selection, saved views and pictures. The server has the rooms, see /api/ there.
import { $, V, cameraData, frameSize, on, photograph, redraw, setMode, useCamera } from './scene.js';
import { forget, highlight, load, objects, picked, selected, setVisible, size, under } from './model.js';

let room = null, version = null, views = {};
const say = (text, bad = false) => { $('note').textContent = text; $('note').classList.toggle('bad', bad); };
const LOST = 'The viewer has ended or does not answer. Ask for it in the chat: “Open the viewer”. The page goes on by itself then.';

async function api(path, body) {
  const r = await fetch('/api/' + path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' });
  const d = await r.json().catch(() => ({ message: 'The viewer gave no valid answer.' }));
  if (!r.ok) throw Error(d.message);
  return d;
}

// --- objects ---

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

on.pick = e => {
  const o = under(e), extend = e.shiftKey || e.metaKey || e.ctrlKey;
  if (o) select([o], extend); else if (!extend && selected.size) select([]);
};
on.escape = () => select([]);
on.all = () => select([...objects]);
on.mode = m => {
  if (m === 'walk') setVisible(objects.filter(o => o.wall || o.ceiling), true);
  if (m === 'top') setVisible(objects.filter(o => o.ceiling), false);
  list();
};

// --- views and pictures ---

function snapshot() {
  const c = cameraData(), hidden = objects.filter(o => !o.visible);
  return { view: { ...c.view, hidden: hidden.map(o => o.name), hidden_ids: [...new Set(hidden.map(o => o.id).filter(Boolean))] }, state: c.state };
}

function restore({ view, state }) {
  const hidden = new Set(view.hidden);
  for (const show of [true, false]) setVisible(objects.filter(o => hidden.has(o.name) !== show), show);
  useCamera(view, state);
  list();
}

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

// Without the marks of the selection.
function unmarked() {
  highlight(false);
  const png = photograph();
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
    const d = await api('render', { room, kind, light: $('light').value, view: snapshot().view, ...(ai ? { png: unmarked(), visible } : {}) });
    $('status').textContent = d.message;
    if (d.job) follow(d.job);
  } finally { $('renderRequest').disabled = false; }
});

// --- buttons ---

for (const [id, k] of [['walls', 'wall'], ['ceiling', 'ceiling']]) $(id).onclick = () => { const them = objects.filter(o => o[k]); setVisible(them, !them.some(o => o.visible)); list(); };
$('reset').onclick = () => { setVisible(objects, true); setVisible(objects.filter(o => o.wall || o.ceiling), false); if (selected.size) select([]); setMode('orbit'); };
$('clearSelection').onclick = () => select([]);
$('search').oninput = list;
$('all').onclick = () => { setVisible(objects, true); list(); };
$('none').onclick = () => { setVisible(objects, false); list(); };
$('room').onchange = () => open($('room').value);

// --- the rooms ---

async function show(state) {
  const id = room, again = version !== null, before = again ? snapshot() : null, marked = new Set(picked().map(o => o.name));
  const count = await load(`/model.glb?id=${encodeURIComponent(id)}&version=${encodeURIComponent(state.version)}`, () => room === id);
  if (!count) return;
  $('count').textContent = count;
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
    if (s.version && s.version !== version) await show(s);
    if (room !== id) return;
    say(s.state === 'error' ? s.message + (version ? ' This is an older version of the model.' : '') : s.state === 'building' ? s.message : '', s.state === 'error');
  } catch (e) {
    if (room === id) say(e.message === 'Failed to fetch' ? LOST : 'The model cannot be shown: ' + e.message, true);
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
  if (!d) return room ? null : say(LOST, true);
  const wanted = JSON.stringify(d.rooms), wish = decodeURIComponent(location.hash.slice(1));
  if ($('room').dataset.list !== wanted) {
    $('room').dataset.list = wanted;
    $('room').replaceChildren(...d.rooms.map(r => new Option(r.title + (r.kind === 'chat' && d.rooms.some(x => x.kind !== 'chat') ? ' (made in a chat)' : ''), r.id)));
  }
  const has = i => d.rooms.some(r => r.id === i);
  if (!d.rooms.length) { $('count').textContent = ''; return say('No rooms yet. They appear here as soon as there is one.'); }
  if (!has(room)) open(has(wish) ? wish : d.now ?? d.rooms[0].id);
  $('room').value = room;
}
window.addEventListener('hashchange', () => { const i = decodeURIComponent(location.hash.slice(1)); if (i !== room && [...$('room').options].some(o => o.value === i)) { $('room').value = i; open(i); } });

listViews();
rooms();
setInterval(rooms, 5000);
setInterval(look, 2000);
