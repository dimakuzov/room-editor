#!/usr/bin/env python3
"""Step 5: writes room.blend with Blender.   python3 build_blend.py work_folder

One collection per thing, so that everything can be switched on and off in the outliner. Needs an installed Blender (or the Python package bpy);
the script starts itself once more inside of it. The environment variable BLENDER names a Blender in an unusual place.
Exit code 4: Blender must be run outside of the sandbox, see SANDBOX.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import shutil
import subprocess
import sys

import numpy as np


def rgb(color):
    return [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def linear(color):
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb(color)]


class Wall:
    def __init__(self, name, a, b, height):
        self.id, self.a, self.b, self.height = name, np.array(a, float), np.array(b, float), height
        d = self.b - self.a
        self.length = float(np.hypot(*d))
        self.dir = d / max(self.length, 1e-9)
        self.normal = np.array([-self.dir[1], self.dir[0]])     # into the room
        self.openings = []

    def locate(self, p):
        """(along, height, distance from the wall into the room) of points (n, 3)."""
        x, z = p[:, 0] - self.a[0], p[:, 2] - self.a[1]
        return x * self.dir[0] + z * self.dir[1], p[:, 1], x * self.normal[0] + z * self.normal[1]

    def at(self, along, height, out=0.0):
        q = self.a + self.dir * along + self.normal * out
        return [float(q[0]), float(height), float(q[1])]


def area(poly):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) / 2


def inside(poly, x, z):
    """Works for arrays too."""
    r = np.zeros(np.shape(x), bool)
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if a[1] != b[1]:
            r ^= ((a[1] > z) != (b[1] > z)) & (x < (b[0] - a[0]) * (z - a[1]) / (b[1] - a[1]) + a[0])
    return r


class Room:
    def __init__(self, d, folder='.'):
        self.d, self.folder, self.height, self.outline = d, folder, d['height'], [list(map(float, p)) for p in d['outline']]
        n = len(self.outline)
        self.walls = [Wall('wall-%d' % (i + 1), self.outline[i], self.outline[(i + 1) % n], self.height) for i in range(n)]
        self.by_id = {w.id: w for w in self.walls}
        for o in d.get('openings', []):
            if o.get('wall') in self.by_id:
                self.by_id[o['wall']].openings.append(o)
        self.objects = d.get('objects', [])

    def frame(self, anchor):
        """Origin and x, z axes (each as [x, z]) of an object."""
        if anchor['to'] == 'wall':
            w = self.by_id[anchor['wall']]
            return np.array(w.at(anchor['along'], anchor['height'])), w.dir, w.normal
        a = math.radians(anchor.get('yaw', 0))
        return np.array([anchor['x'], self.height if anchor['to'] == 'ceiling' else 0.0, anchor['z']], float), np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])

    def corners(self, o):
        """The four corners [x, z] of the footprint."""
        lo, hi = bounds(o['parts'])
        p, x, z = self.frame(o['anchor'])
        return [[float(p[0] + x[0] * u + z[0] * v), float(p[2] + x[1] * u + z[1] * v)] for u, v in ((lo[0], lo[2]), (hi[0], lo[2]), (hi[0], hi[2]), (lo[0], hi[2]))]


def open_room(path):
    """Without the checks: for scripts that run after check.py."""
    try:
        with open(path, encoding='utf-8') as f:
            return Room(json.load(f), os.path.dirname(os.path.abspath(path)))
    except (ValueError, KeyError, TypeError, IndexError) as e:
        raise SystemExit('%s cannot be used (%s: %s). Run check.py, it says what is wrong.' % (path, type(e).__name__, e))


def half(p):
    if p['shape'] == 'box':
        return [v / 2 for v in p['size']]
    r, h = p['radius'], p['length'] / 2
    return {'x': [h, r, r], 'y': [r, h, r], 'z': [r, r, h]}[p.get('axis', 'y')]


def bounds(parts):
    c, h = np.array([p['offset'] for p in parts], float), np.array([half(p) for p in parts])
    return (c - h).min(0), (c + h).max(0)


def cells(w):
    """Rectangles (u0, u1, y0, y1) of a wall without its openings."""
    h = [(o['along'][0], o['along'][1], o['bottom'], o['top']) for o in w.openings]
    us, ys = [sorted({0.0, top, *[min(top, max(0.0, v)) for q in h for v in q[k:k + 2]]}) for k, top in ((0, w.length), (2, w.height))]
    return [(a, b, c, d) for a, b in zip(us, us[1:]) for c, d in zip(ys, ys[1:]) if b - a > 1e-6 and d - c > 1e-6
            and not any(q[0] < (a + b) / 2 < q[1] and q[2] < (c + d) / 2 < q[3] for q in h)]


def triangles(poly):
    """Ear clipping of the outline; index triples."""
    k, out = list(range(len(poly))), []
    while len(k) > 3:
        for j in range(len(k)):
            a, b, c = k[j - 1], k[j], k[(j + 1) % len(k)]
            t = [poly[a], poly[b], poly[c]]
            if area(t) > 1e-9 and not any(area([t[m], t[(m + 1) % 3], poly[i]]) >= 0 and area([t[(m + 1) % 3], t[(m + 2) % 3], poly[i]]) >= 0 and area([t[(m + 2) % 3], t[m], poly[i]]) >= 0
                                          for i in k if i not in (a, b, c) for m in (0,)):
                out.append((a, b, c))
                k.pop(j)
                break
        else:
            k.pop(min(range(len(k)), key=lambda j: abs(area([poly[k[j - 1]], poly[k[j]], poly[k[(j + 1) % len(k)]]]))))       # three corners in a line
    return out + [tuple(k)]


def box_faces(size, offset, look):
    out = []
    for k in range(3):
        i, j = (k + 1) % 3, (k + 2) % 3
        for s in (1, -1):
            ring = []
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))[::s]:
                p = list(map(float, offset))
                p[k] += s * size[k] / 2
                p[i] += a * size[i] / 2
                p[j] += b * size[j] / 2
                ring.append(p)
            uv = [(p[2] if k == 0 else p[0], p[2] if k == 1 else p[1]) for p in ring]
            out.append((ring, look, uv))
    return out


def part_faces(p):
    if p['shape'] == 'box':
        return box_faces(p['size'], p['offset'], p)
    k, n, h, r = 'xyz'.index(p.get('axis', 'y')), 24, p['length'] / 2, p['radius']

    def at(t, side):
        q = list(map(float, p['offset']))
        q[k] += side * h
        q[(k + 1) % 3] += r * math.cos(2 * math.pi * t / n)
        q[(k + 2) % 3] += r * math.sin(2 * math.pi * t / n)
        return q
    out = [([at(t, -1), at(t + 1, -1), at(t + 1, 1), at(t, 1)], p, [(0, 0)] * 4) for t in range(n)]
    return out + [([at(t, 1) for t in range(n)], p, [(0, 0)] * n), ([at(t, -1) for t in range(n)][::-1], p, [(0, 0)] * n)]


def opening_parts(o, room):
    """A simple door leaf or window; origin at the lower middle of the opening on the wall."""
    w, h, frame = o['along'][1] - o['along'][0], o['top'] - o['bottom'], o.get('frame', '#F1EFEA')

    def box(sx, sy, sz, x, y, z, color):
        return dict(shape='box', size=[max(.001, sx), max(.001, sy), sz], offset=[x, y, z], color=color)
    if o['kind'] == 'passage':
        return []
    t = min(.05, w / 5)
    parts = [box(t, h, .06, -w / 2 + t / 2, h / 2, -.01, frame), box(t, h, .06, w / 2 - t / 2, h / 2, -.01, frame), box(w - 2 * t, t, .06, 0, h - t / 2, -.01, frame)]
    if o['kind'] == 'door':
        side = -1 if o.get('handle') == 'left' else 1
        return parts + [box(w - 2 * t, h - t, .04, 0, (h - t) / 2, -.02, o.get('color', '#D9CDBB')), box(.12, .02, .04, side * (w / 2 - t - .1), 1.02 - o['bottom'], .02, '#8C8C88')]
    n = max(1, round(w / .9))
    return parts + [box(w - 2 * t, t, .06, 0, t / 2, -.01, frame)] + [box(t, h - 2 * t, .06, -w / 2 + t / 2 + (w - t) * i / n, h / 2, -.01, frame) for i in range(1, n)] \
        + [box(w - 2 * t, h - 2 * t, .01, 0, h / 2, -.03, o.get('color', '#CFE0EA'))]


def scene(room):
    """List of nodes: dict(group, id, name, enabled, origin, x, z, faces=[(points, look, uv in metres)], extras). Faces are counter-clockwise."""
    nodes, s = [], room.d.get('surfaces', {})

    def add(group, name, title, faces, origin=(0, 0, 0), x=(1, 0), z=(0, 1), enabled=True, **extras):
        nodes.append(dict(group=group, id=name, name=title, enabled=enabled, origin=np.array(origin, float), x=np.array(x, float), z=np.array(z, float), faces=faces, extras=extras))
    p, t = room.outline, triangles(room.outline)
    floor, ceiling = s.get('floor', dict(color='#B79F82')), s.get('ceiling', dict(color='#F1EFEA'))
    add('Room', 'floor', 'Floor', [([[p[i][0], 0.0, p[i][1]] for i in k[::-1]], floor, [(p[i][0], -p[i][1]) for i in k[::-1]]) for k in t])
    add('Room', 'ceiling', 'Ceiling', [([[p[i][0], room.height, p[i][1]] for i in k], ceiling, [(p[i][0], p[i][1]) for i in k]) for k in t])
    for w in room.walls:
        look = s.get(w.id, dict(color='#E4E0D8'))
        add('Room', w.id, 'Wall ' + w.id[5:], [([w.at(a, c), w.at(b, c), w.at(b, d), w.at(a, d)], look, [(a, c), (b, c), (b, d), (a, d)]) for a, b, c, d in cells(w)])
        for o in w.openings:
            faces = [f for q in opening_parts(o, room) for f in part_faces(q)]
            if faces:
                add('Doors and windows', o['id'], o.get('name', o['id']), faces, w.at(sum(o['along']) / 2, o['bottom']), w.dir, w.normal, kind=o['kind'])
    for o in room.objects:
        origin, x, z = room.frame(o['anchor'])
        lo, hi = bounds(o['parts'])
        extras = dict(size=[round(float(v), 3) for v in hi - lo], **{k: o[k] for k in ('product', 'note') if o.get(k)})
        add('Built in' if o.get('fixed') else 'Furniture', o['id'], o['name'], [f for q in o['parts'] for f in part_faces(q)], origin, x, z, o.get('enabled', True), **extras)
    return nodes


def sandboxed():
    """Without a graphics card Blender crashes at the start on a Mac, and the sandbox of Codex has none. Codex sets this variable for what runs in it."""
    return sys.platform == 'darwin' and os.environ.get('CODEX_SANDBOX') == 'seatbelt'


def installed_blender():
    """Path of Blender, or None."""
    app = 'Blender.app/Contents/MacOS/Blender'
    for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + app, os.path.expanduser('~/Applications/' + app)):
        if p and os.path.exists(p):
            return p
    return None


class Camera:
    def __init__(self, eye, target, fov, w, h):
        self.eye, f = np.array(eye, float), np.array(target, float) - np.array(eye, float)
        self.f = f / np.linalg.norm(f)
        r = np.cross(self.f, [0, 1, 0])
        self.r = r / np.linalg.norm(r)
        self.u, self.k, self.w, self.h = np.cross(self.r, self.f), h / 2 / math.tan(math.radians(fov) / 2), w, h

    def project(self, p):
        q = p - self.eye
        z = q @ self.f
        s = self.k / np.where(z > 1e-6, z, 1)
        return self.w / 2 + (q @ self.r) * s, self.h / 2 - (q @ self.u) * s, z


def cameras(room, w=900, h=640):
    """(name, camera, doll) for the usual pictures: from above and outside, and from two corners."""
    p = np.array(room.outline)
    lo, hi = p.min(0), p.max(0)
    c, s = (lo + hi) / 2, float(max(hi - lo))
    out = [('from above', Camera([c[0] + .35 * s, room.height + 1.25 * s, c[1] + .95 * s], [c[0], 0.3, c[1]], 45, w, h), True)]
    seen = []
    for q in p:                 # corners from which one sees far
        d = c - q
        e = q + d / max(np.hypot(*d), 1e-9) * .45
        if inside(room.outline, e[0], e[1]):
            seen.append((float(np.hypot(*d)), e))
    seen.sort(key=lambda v: -v[0])
    for i, (_, e) in enumerate(seen[:1] + [v for v in seen[1:] if np.hypot(*(v[1] - seen[0][1])) > .5 * s][:1]):
        out.append(('inside %d' % (i + 1), Camera([e[0], 1.6, e[1]], [c[0] + (c[0] - e[0]) * .4, .95, c[1] + (c[1] - e[1]) * .4], 75, w, h), False))
    return out


SANDBOX = ('ROOM.BLEND WAS NOT WRITTEN: Blender was not started, because on a Mac it crashes in the sandbox of Codex and ChatGPT.\n'
           'Run the same command again outside of the sandbox, with the approval of the user. Nothing is wrong with the room.')
INSIDE = '--inside-blender'


def blender():
    """Command that runs this file inside of Blender, or None."""
    me = os.path.abspath(__file__)
    p = installed_blender()
    if p:
        return [p, '-b', '--factory-startup', '--python-exit-code', '3', '-P', me, '--', INSIDE]
    try:
        if subprocess.run([sys.executable, '-c', 'import bpy'], capture_output=True, timeout=120).returncode == 0:
            return [sys.executable, me, INSIDE]
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def blender_point(p):
    return float(p[0]), -float(p[2]), float(p[1])


def material(bpy, look, room, cache):
    t = look.get('texture')
    key = (look['color'], t and t['image'])
    if key in cache:
        return cache[key]
    m = bpy.data.materials.new(t['image'] if t else look['color'])
    m.use_nodes = True
    b = m.node_tree.nodes['Principled BSDF']
    b.inputs['Base Color'].default_value = m.diffuse_color = linear(look['color']) + [1]
    b.inputs['Roughness'].default_value = .7
    if t:
        n = m.node_tree.nodes.new('ShaderNodeTexImage')
        n.image = bpy.data.images.load(os.path.join(room.folder, t['image']))
        n.image.pack()
        m.node_tree.links.new(n.outputs['Color'], b.inputs['Base Color'])
    cache[key] = m
    return m


def write(folder, target):
    """Runs inside of Blender."""
    import bpy
    from mathutils import Vector
    room, cache, groups, off = open_room(os.path.join(folder, 'room.json')), {}, {}, []
    bpy.ops.wm.read_factory_settings(use_empty=True)
    stage = bpy.context.scene
    stage.unit_settings.system = 'METRIC'
    layers = bpy.context.view_layer
    for n in scene(room):
        if n['group'] not in groups:
            groups[n['group']] = bpy.data.collections.new(n['group'])
            stage.collection.children.link(groups[n['group']])
        c = groups[n['group']]
        if n['group'] != 'Room':
            c = bpy.data.collections.new(n['name'])
            groups[n['group']].children.link(c)
        verts, polys, slots, index, uvs = [], [], [], [], []
        for points, look, uv in n['faces']:
            m = material(bpy, look, room, cache)
            if m not in slots:
                slots.append(m)
            index.append(slots.index(m))
            polys.append(tuple(range(len(verts), len(verts) + len(points))))
            verts += [blender_point(p) for p in points]
            size = (look.get('texture') or {}).get('size', (1, 1))
            uvs += [v for q in uv for v in (q[0] / size[0], q[1] / size[1])]
        me = bpy.data.meshes.new(n['name'])
        me.from_pydata(verts, [], polys)
        for m in slots:
            me.materials.append(m)
        me.polygons.foreach_set('material_index', index)
        me.uv_layers.new(name='UV').data.foreach_set('uv', uvs)
        me.update()
        o = bpy.data.objects.new(n['name'], me)
        o.location, o.rotation_euler = blender_point(n['origin']), (0, 0, math.atan2(-n['x'][1], n['x'][0]))
        c.objects.link(o)
        for k, v in dict(id=n['id'], **n['extras']).items():
            o[k] = v
        if not n['enabled']:
            off.append((n['group'], c.name))
    for group, name in off:
        layers.layer_collection.children[group].children[name].exclude = True
    p = room.outline
    cx, cz = [(min(q[k] for q in p) + max(q[k] for q in p)) / 2 for k in (0, 1)]
    lights = bpy.data.collections.new('Light and camera')
    stage.collection.children.link(lights)
    d = bpy.data.lights.new('Ceiling light', 'AREA')
    d.shape, d.size, d.size_y, d.energy = 'RECTANGLE', max(q[0] for q in p) - min(q[0] for q in p), max(q[1] for q in p) - min(q[1] for q in p), 6 * abs(area(p))
    o = bpy.data.objects.new('Ceiling light', d)
    o.location = blender_point((cx, room.height - .03, cz))
    lights.objects.link(o)
    _, cam, _ = cameras(room)[-1]
    o = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    o.location, o.rotation_euler = blender_point(cam.eye), Vector(blender_point(cam.f)).to_track_quat('-Z', 'Y').to_euler()
    o.data.angle, o.data.clip_start = math.radians(80), .05
    lights.objects.link(o)
    stage.camera = o
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=target, compress=True)
    print('RESULT: Blender %s, %d collections, switched off: %s' % (bpy.app.version_string, len(bpy.data.collections), ', '.join(n for _, n in off) or 'none'))


def main():
    if INSIDE in sys.argv:
        return write(*sys.argv[sys.argv.index(INSIDE) + 1:])
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    folder = os.path.abspath(sys.argv[1])
    out = os.path.join(folder, 'room.blend')
    if sandboxed():
        print(SANDBOX)
        raise SystemExit(4)
    command = blender()
    if not command:
        raise SystemExit('NO BLENDER HERE, room.blend was not written. Install Blender, or if it is there, name it in the environment variable BLENDER.')
    made = os.path.join(folder, 'room.new.blend')
    r = subprocess.run(command + [folder, made], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=900)
    if r.returncode or not os.path.exists(made):
        raise SystemExit('Blender failed (%s, exit code %s):\n%s' % (command[0], r.returncode, (r.stdout + r.stderr)[-3000:]))
    os.replace(made, out)
    print('%s: %d KB. %s' % (out, os.path.getsize(out) // 1024, next((l[8:] for l in r.stdout.splitlines() if l.startswith('RESULT: ')), '')))


if __name__ == '__main__':
    main()
