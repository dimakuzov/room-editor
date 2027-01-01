#!/usr/bin/env python3
"""Writes the page of the 3D viewer into the folder of the user.   python3 write_page.py home

home: the folder with models/. Run write_page.py, write_scene.py, write_rooms.py and write_server.py, then
open_viewer.py, which checks and starts it all.
"""
# Complete by itself: run it from anywhere, unchanged.
import os
import sys

FILES = {}

FILES['page/index.html'] = r'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Room Viewer</title><link rel="icon" href="data:,">
<style>
:root{color-scheme:dark;font:14px system-ui;color:#eef1f7;background:#14171c}
*{box-sizing:border-box}
body{margin:0;height:100vh;overflow:hidden;display:grid;grid-template-columns:270px 1fr}
aside{padding:16px;background:#1c2027;overflow:auto;border-right:1px solid #363d48}
main{min-width:0;min-height:0;position:relative;display:flex;flex-direction:column;padding:58px 0 34px}
h1{font-size:19px;margin:0 0 10px}
h2{font-size:13px;color:#b9c2d0;margin:20px 0 9px}
button{background:#303946;color:#fff;border:1px solid #465363;border-radius:7px;padding:8px 11px;cursor:pointer;font:inherit}
button.active{background:#466a93}button:hover{background:#425369}button:disabled{opacity:.5;cursor:default}
button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid #7fb9ff}
input:not([type=checkbox]),select{width:100%;min-width:0;background:#12151a;color:#fff;border:1px solid #485567;border-radius:5px;padding:7px;font:inherit}
.toolbar{position:absolute;z-index:1;display:flex;flex-wrap:wrap;gap:6px;top:8px;left:12px;right:12px;pointer-events:none}.toolbar>*{pointer-events:auto}
.list{display:flex;flex-direction:column;gap:3px}
.list label{display:flex;gap:7px;align-items:center;line-height:1.3;padding:5px 3px;cursor:pointer;overflow-wrap:anywhere}
.list label:hover{background:#2c3440}.list label.selected{background:#36516e}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:7px}.grid label{display:grid;gap:4px;font-size:12px;color:#b9c2d0}
.row{display:flex;gap:6px;margin-top:8px}.row>*{flex:1;min-width:0}
.info{padding:10px;background:#11161c;border:1px solid #343d49;border-radius:7px;min-height:64px;line-height:1.5;overflow-wrap:anywhere}
.muted{font-size:12px;color:#a9b2c0;white-space:pre-wrap;margin-top:6px}
#stage{position:relative;flex:1;min-height:0;display:grid;place-items:center;background:#0d1117;overflow:hidden}
canvas{display:block;max-width:100%;max-height:100%;touch-action:none;outline:none}
.help{position:absolute;bottom:10px;left:14px;right:14px;pointer-events:none;color:#d1d8e3;font-size:12px}
#note{position:absolute;top:12px;left:0;right:0;margin:auto;width:max-content;max-width:80%;padding:6px 12px;border-radius:7px;background:#1c2027dd;pointer-events:none}#note:empty{display:none}#note.bad{color:#fba8a8}
#walkpad{position:absolute;bottom:8px;right:8px;display:grid;grid-template-columns:repeat(3,36px);gap:3px}#walkpad[hidden]{display:none}#walkpad button{padding:8px;touch-action:none}
#result{width:100%;display:none;margin-top:8px;border-radius:5px}
</style>
<script type="importmap">{"imports":{"three":"./libraries/three-0.182.0/build/three.module.min.js","three/addons/":"./libraries/three-0.182.0/examples/jsm/"}}</script></head><body>
<aside>
<h1>Room</h1><select id="room" aria-label="Room"></select><div class="muted" id="count">Loading…</div>
<h2>Camera</h2>
<div class="grid">
<label>Lens (mm)<input type="number" id="lens" min="12" max="120" step="1" value="24"></label>
<label>Height (m)<input type="number" id="height" min="-5" max="50" step=".05" value="1.55"></label>
<label>Frame<select id="ratio"><option>4:3</option><option>16:9</option><option>3:4</option></select></label>
<label>Projection<select id="projection"><option value="perspective">Perspective</option><option value="orthographic">Orthographic</option></select></label>
<label>Verticals<select id="vertical"><option value="0">Natural</option><option value="1">Corrected</option></select></label>
</div>
<div class="muted" id="fov"></div>
<select id="saved" aria-label="Saved views" style="margin-top:8px"></select>
<div class="row"><button id="saveView">Save view</button><button id="loadView">Restore</button><button id="deleteView">Delete</button></div>
<h2>Render</h2>
<div class="grid">
<label>Kind<select id="renderType"><option value="image">Photorealistic (AI)</option><option value="blender">Blender</option></select></label>
<label>Light<select id="light"><option value="day">Day</option><option value="evening">Evening</option><option value="night">Night</option></select></label>
</div>
<div class="row"><button id="renderRequest">Render</button></div><div id="status" class="muted" role="status"></div><a id="open" target="_blank" rel="noopener"><img id="result" alt="Rendered picture"></a>
<h2>Selected objects</h2><div class="info" id="selection">Click an object in the scene</div>
<div class="row"><button id="clearSelection">Clear selection</button></div><div class="muted" id="selectionStatus"></div>
<h2>Objects</h2><input type="search" id="search" placeholder="Search objects">
<div class="row" style="margin-bottom:8px"><button id="all">Show all</button><button id="none">Hide all</button></div><div id="objects" class="list"></div>
</aside>
<main>
<div class="toolbar"><button id="orbit" class="active">Orbit</button><button id="top">Top</button><button id="walk">Walk</button><button id="walls">Show walls</button><button id="ceiling">Show ceiling</button><button id="reset">Reset</button></div>
<div id="stage"><canvas id="view" tabindex="0"></canvas><div id="note"></div>
<div id="walkpad" hidden><span></span><button data-key="w">↑</button><span></span><button data-key="a">←</button><button data-key="s">↓</button><button data-key="d">→</button></div></div>
<div class="help" id="help"></div>
</main>
<script type="module" src="./viewer.js"></script></body></html>
'''

FILES['page/viewer.js'] = r'''// The page of the 3D viewer: rooms, lists, selection, saved views and pictures. The server has the rooms, see /api/ there.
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
