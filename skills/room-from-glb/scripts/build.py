#!/usr/bin/env python3
"""Step 4: writes the clean model.   python3 build.py work_folder

room.glb, for the 3D viewer and every other 3D program. It needs no Blender; room.blend is made by build_blend.py.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import re
import struct
import sys

import numpy as np

EPS = 0.005
COLOR = re.compile(r'#[0-9A-Fa-f]{6}')
ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')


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


def load_room(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    errors = room_errors(d)
    if errors:
        raise SystemExit('room.json has errors:\n- ' + '\n- '.join(errors))
    return Room(d, os.path.dirname(os.path.abspath(path)))


def half(p):
    if p['shape'] == 'box':
        return [v / 2 for v in p['size']]
    r, h = p['radius'], p['length'] / 2
    return {'x': [h, r, r], 'y': [r, h, r], 'z': [r, r, h]}[p.get('axis', 'y')]


def bounds(parts):
    c, h = np.array([p['offset'] for p in parts], float), np.array([half(p) for p in parts])
    return (c - h).min(0), (c + h).max(0)


def is_number(v, low, high):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high


def look_errors(s, where):
    if not isinstance(s, dict) or not isinstance(s.get('color'), str) or not COLOR.fullmatch(s['color']):
        return [where + ' needs a "color" like "#A0522D"']
    t = s.get('texture')
    if t is not None and not (isinstance(t, dict) and isinstance(t.get('image'), str) and isinstance(t.get('size'), list) and len(t['size']) == 2 and all(is_number(v, .02, 50) for v in t['size'])):
        return [where + ': texture must be {"image": file next to room.json, "size": [width, height] in metres}']
    return []


def room_errors(d):
    """Mistakes that make it impossible to build the room."""
    if not isinstance(d, dict) or not is_number(d.get('height'), 1.5, 20):
        return ['"height" must be a number of metres']
    p = d.get('outline')
    if not isinstance(p, list) or not 3 <= len(p) <= 100 or not all(isinstance(q, list) and len(q) == 2 and all(is_number(v, -100, 100) for v in q) for q in p):
        return ['"outline" must be a list of 3 or more corners [x, z]']
    e = []
    if area(p) <= 0:
        e.append('the outline runs the wrong way round: reverse the list of corners')
    if any(math.dist(a, b) < .02 for a, b in zip(p, p[1:] + p[:1])):
        e.append('two neighbouring corners of the outline are the same')
    r, ids = Room(dict(d, openings=[], objects=[])), set()
    for o in d.get('openings', []):
        where = 'opening "%s"' % o.get('id')
        w, a = r.by_id.get(o.get('wall')), o.get('along')
        if o.get('kind') not in ('door', 'window', 'passage') or not w or not isinstance(a, list) or len(a) != 2 or not all(is_number(v, -1, 100) for v in a + [o.get('bottom'), o.get('top')]):
            e.append(where + ' needs id, kind (door, window or passage), wall (wall-1 to wall-%d), along [from, to], bottom and top' % len(p))
        elif a[0] >= a[1] or o['bottom'] >= o['top'] or a[0] < -EPS or a[1] > w.length + EPS or o['bottom'] < -EPS or o['top'] > r.height + EPS:
            e.append('%s: along %s, height %s..%s does not fit on %s (%.2f long, %.2f high)' % (where, a, o['bottom'], o['top'], w.id, w.length, r.height))
    for k, s in d.get('surfaces', {}).items():
        e += look_errors(s, 'surface "%s"' % k) if k in r.by_id or k in ('floor', 'ceiling') else ['surface "%s" does not exist' % k]
    for o in d.get('objects', []):
        where = 'object "%s"' % o.get('id')
        if not isinstance(o.get('id'), str) or not ID.fullmatch(o['id']) or o['id'] in ids or not isinstance(o.get('name'), str):
            e.append(where + ' needs a name and its own id of lower-case letters, digits and dashes')
        ids.add(o.get('id'))
        a = o.get('anchor') or {}
        need = dict(wall=('along', 'height'), floor=('x', 'z'), ceiling=('x', 'z')).get(a.get('to'))
        if not need or not all(is_number(a.get(k), -100, 100) for k in need) or (a['to'] == 'wall' and a.get('wall') not in r.by_id):
            e.append(where + ': anchor must be {"to": "floor" or "ceiling", "x", "z", "yaw"} or {"to": "wall", "wall", "along", "height"}')
        if not isinstance(o.get('parts'), list) or not o['parts']:
            e.append(where + ' has no parts')
        for i, q in enumerate(o.get('parts') or []):
            good = isinstance(q, dict) and isinstance(q.get('offset'), list) and len(q['offset']) == 3 and all(is_number(v, -20, 20) for v in q['offset'])
            if good and q.get('shape') == 'box':
                good = isinstance(q.get('size'), list) and len(q['size']) == 3 and all(is_number(v, .0005, 20) for v in q['size'])
            else:
                good = good and q.get('shape') == 'cylinder' and is_number(q.get('radius'), .0005, 10) and is_number(q.get('length'), .0005, 20) and q.get('axis', 'y') in ('x', 'y', 'z')
            e += look_errors(q, '%s part %d' % (where, i)) if good else ['%s part %d must be a box (size, offset, color) or a cylinder (radius, length, axis, offset, color)' % (where, i)]
    return e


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


def write_glb(room, path):
    """One node per item below a node per group. Items that are switched off are left out, because GLB cannot hide a node."""
    d = dict(asset=dict(version='2.0', generator='room-from-glb'), scene=0, scenes=[dict(nodes=[0])], nodes=[dict(name=room.d.get('name', 'Room'), children=[])], meshes=[], materials=[], accessors=[], bufferViews=[], buffers=[])
    data, groups, materials, textures = bytearray(), {}, {}, {}

    def view(raw, target=None):
        while len(data) % 4:
            data.append(0)
        d['bufferViews'].append(dict(dict(buffer=0, byteOffset=len(data), byteLength=len(raw)), **(dict(target=target) if target else {})))
        data.extend(raw)
        return len(d['bufferViews']) - 1

    def accessor(a, kind, target, **more):
        d['accessors'].append(dict(bufferView=view(a.tobytes(), target), componentType=5126 if a.dtype == np.float32 else 5125, count=len(a), type=kind, **more))
        return len(d['accessors']) - 1

    def material(look):
        t = look.get('texture')
        key = (look['color'], t and t['image'])
        if key not in materials:
            m = dict(name=look['color'], pbrMetallicRoughness=dict(baseColorFactor=[round(v, 4) for v in linear(look['color'])] + [1], metallicFactor=0, roughnessFactor=.8))
            if t:
                file = os.path.join(room.folder, t['image'])
                if t['image'] not in textures:
                    with open(file, 'rb') as f:
                        raw = f.read()
                    d.setdefault('images', []).append(dict(bufferView=view(raw), mimeType='image/png' if raw[:4] == b'\x89PNG' else 'image/jpeg'))
                    d['samplers'] = [dict(wrapS=10497, wrapT=10497)]
                    d.setdefault('textures', []).append(dict(source=len(d['images']) - 1, sampler=0))
                    textures[t['image']] = len(d['textures']) - 1
                m['name'], m['pbrMetallicRoughness'] = t['image'], dict(baseColorTexture=dict(index=textures[t['image']]), metallicFactor=0, roughnessFactor=.8)
            d['materials'].append(m)
            materials[key] = len(d['materials']) - 1
        return materials[key]
    skipped = []
    for n in scene(room):
        if not n['enabled']:
            skipped.append(n['id'])
            continue
        if n['group'] not in groups:
            d['nodes'].append(dict(name=n['group'], children=[]))
            groups[n['group']] = len(d['nodes']) - 1
            d['nodes'][0]['children'].append(groups[n['group']])
        by = {}
        for f in n['faces']:
            by.setdefault(material(f[1]), []).append(f)
        prims = []
        for m, faces in by.items():
            v, normal, uv, k = [], [], [], []
            for p, look, q in faces:
                p = np.array(p, float)
                c = np.cross(p[1] - p[0], p[2] - p[0])
                size = (look.get('texture') or {}).get('size', (1, 1))
                k += [(len(v), len(v) + i, len(v) + i + 1) for i in range(1, len(p) - 1)]
                v += list(p)
                normal += [c / max(np.linalg.norm(c), 1e-12)] * len(p)
                uv += [(a / size[0], -b / size[1]) for a, b in q]
            v = np.array(v, np.float32)
            prims.append(dict(material=m, indices=accessor(np.array(k, np.uint32).reshape(-1), 'SCALAR', 34963), attributes=dict(
                POSITION=accessor(v, 'VEC3', 34962, min=[float(x) for x in v.min(0)], max=[float(x) for x in v.max(0)]), NORMAL=accessor(np.array(normal, np.float32), 'VEC3', 34962), TEXCOORD_0=accessor(np.array(uv, np.float32), 'VEC2', 34962))))
        d['meshes'].append(dict(name=n['name'], primitives=prims))
        a = math.atan2(-n['x'][1], n['x'][0])
        d['nodes'].append(dict(name=n['name'], mesh=len(d['meshes']) - 1, translation=[round(float(v), 5) for v in n['origin']], rotation=[0, math.sin(a / 2), 0, math.cos(a / 2)], extras=dict(id=n['id'], **n['extras'])))
        d['nodes'][groups[n['group']]]['children'].append(len(d['nodes']) - 1)
    d['buffers'] = [dict(byteLength=len(data))]
    s = json.dumps(d, separators=(',', ':'), ensure_ascii=False).encode()
    s += b' ' * (-len(s) % 4)
    data += b'\0' * (-len(data) % 4)
    d['buffers'][0]['byteLength'] = len(data)
    with open(path + '.new', 'wb') as f:        # the viewer may be reading the old one
        f.write(struct.pack('<III', 0x46546C67, 2, 28 + len(s) + len(data)) + struct.pack('<II', len(s), 0x4E4F534A) + s + struct.pack('<II', len(data), 0x004E4942) + bytes(data))
    os.replace(path + '.new', path)
    return skipped


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    room, glb = load_room(os.path.join(sys.argv[1], 'room.json')), os.path.join(sys.argv[1], 'room.glb')
    off = write_glb(room, glb)
    print('%s: %d KB, %d things%s' % (glb, os.path.getsize(glb) // 1024, len(room.objects) - len(off), ', switched off and left out: ' + ', '.join(off) if off else ''))


if __name__ == '__main__':
    main()
