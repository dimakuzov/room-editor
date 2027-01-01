"""Shared code of the scripts of room-from-glb: GLB files, room geometry, checks and pictures. Needs numpy; Pillow only for pictures.
make_scripts.py copies what a script uses into it, so names must not be defined twice, and nothing here may run at import.

Coordinates of a room: metres, Y up, floor at y = 0, positions on the plan are [x, z]. The outline is a list of corners; wall-1
runs from the first corner to the second and so on, from left to right as seen from inside. On a wall a position is `along`
(from its left end) and `height`. An object has its origin at its anchor: x to the right, y up, z towards its front.
"""
import io
import json
import math
import os
import re
import shutil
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


# --- reading a scan ---

TYPES = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}
WIDTH = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}


class Scan:
    """All triangles of a GLB in world coordinates: p (n, 3, 3), uv (n, 3, 2), material (n,)."""

    def __init__(self, path):
        with open(path, 'rb') as f:
            b = f.read()
        if b[:4] != b'glTF' or struct.unpack('<I', b[4:8])[0] != 2:
            raise SystemExit('%s is not a GLB file (binary glTF 2.0). Export the scan as GLB.' % path)
        at, chunks = 12, []
        while at + 8 <= len(b):
            n, kind = struct.unpack('<II', b[at:at + 8])
            chunks.append((kind, b[at + 8:at + 8 + n]))
            at += 8 + n
        d, self.bin = json.loads(chunks[0][1]), next((c for k, c in chunks if k == 0x004E4942), b'')
        bad = [e for e in d.get('extensionsRequired', []) if 'draco' in e or 'meshopt' in e or 'quantization' in e]
        if bad:
            raise SystemExit('The GLB is compressed (%s). Export it without compression, or open it in Blender and export it again.' % ', '.join(bad))
        self.d, self.images = d, {}
        parts, uvs, mats = [], [], []

        def visit(i, m):
            node = d['nodes'][i]
            m = m @ self.matrix(node)
            for prim in d['meshes'][node['mesh']]['primitives'] if 'mesh' in node else ():
                if prim.get('mode', 4) != 4 or 'POSITION' not in prim['attributes']:
                    continue
                v = self.accessor(prim['attributes']['POSITION']).astype(np.float64) @ m[:3, :3].T + m[:3, 3]
                k = self.accessor(prim['indices']).reshape(-1).astype(np.int64) if 'indices' in prim else np.arange(len(v))
                k = k[:len(k) // 3 * 3].reshape(-1, 3)
                if np.linalg.det(m[:3, :3]) < 0:
                    k = k[:, ::-1]
                uv = prim['attributes'].get('TEXCOORD_0')
                parts.append(v[k])
                uvs.append(self.accessor(uv).astype(np.float32)[k] if uv is not None else np.zeros((len(k), 3, 2), np.float32))
                mats.append(np.full(len(k), prim.get('material', -1)))
            for c in node.get('children', []):
                visit(c, m)
        for i in d['scenes'][d.get('scene', 0)]['nodes']:
            visit(i, np.eye(4))
        if not parts:
            raise SystemExit('There are no triangles in the file.')
        self.p, self.uv, self.material = np.concatenate(parts), np.concatenate(uvs), np.concatenate(mats)
        self.finish()

    def finish(self):
        """Normals, areas and centres; also after the triangles were moved."""
        n = np.cross(self.p[:, 1] - self.p[:, 0], self.p[:, 2] - self.p[:, 0])
        l = np.linalg.norm(n, axis=1)
        keep = l > 1e-10
        self.p, self.uv, self.material, n, l = self.p[keep], self.uv[keep], self.material[keep], n[keep], l[keep]
        self.n, self.area, self.c = n / l[:, None], l / 2, self.p.mean(1)

    @staticmethod
    def matrix(node):
        if 'matrix' in node:
            return np.array(node['matrix'], float).reshape(4, 4).T
        x, y, z, w = node.get('rotation', (0, 0, 0, 1))
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3], m[:3, 3] = r * np.array(node.get('scale', (1, 1, 1))), node.get('translation', (0, 0, 0))
        return m

    def accessor(self, i):
        a = self.d['accessors'][i]
        w, t = WIDTH[a['type']], np.dtype(TYPES[a['componentType']])
        if 'bufferView' not in a or 'sparse' in a:
            raise SystemExit('The GLB uses sparse data. Open it in Blender and export it again.')
        v = self.d['bufferViews'][a['bufferView']]
        start, step = v.get('byteOffset', 0) + a.get('byteOffset', 0), v.get('byteStride') or w * t.itemsize
        raw = np.frombuffer(self.bin, np.uint8, count=step * (a['count'] - 1) + w * t.itemsize, offset=start)
        out = np.ndarray((a['count'], w), t, raw, strides=(step, t.itemsize))
        return out / np.iinfo(t).max if a.get('normalized') and t.kind in 'iu' else out

    def sample(self, count, seed=1):
        """(points, normals, colours 0..255) spread evenly over the surface."""
        rng = np.random.default_rng(seed)
        k = np.searchsorted(np.cumsum(self.area), rng.random(count) * self.area.sum()).clip(0, len(self.area) - 1)
        a, b = np.sqrt(rng.random(count)), rng.random(count)
        w = np.stack([1 - a, a * (1 - b), a * b], 1)
        points = (self.p[k] * w[..., None]).sum(1).astype(np.float32)
        uv, color = (self.uv[k] * w[..., None]).sum(1), np.full((count, 3), 170, np.uint8)
        for m in np.unique(self.material):
            mine = self.material[k] == m
            pbr = self.d['materials'][m].get('pbrMetallicRoughness', {}) if m >= 0 else {}
            factor = np.array(pbr.get('baseColorFactor', (1, 1, 1, 1))[:3])
            image = self.image(pbr['baseColorTexture']['index']) if 'baseColorTexture' in pbr else None
            if image is not None:
                h, w_ = image.shape[:2]
                q = uv[mine] % 1.0
                color[mine] = (image[np.minimum(h - 1, (q[:, 1] * h).astype(int)), np.minimum(w_ - 1, (q[:, 0] * w_).astype(int))] * factor).astype(np.uint8)
            elif 'baseColorFactor' in pbr:
                color[mine] = [int(255 * (12.92 * v if v < .0031308 else 1.055 * v ** (1 / 2.4) - .055)) for v in factor]
        return points, self.n[k].astype(np.float32), color

    def image(self, texture):
        if texture not in self.images:
            from PIL import Image
            i = self.d['images'][self.d['textures'][texture]['source']] if 'source' in self.d['textures'][texture] else {}
            if 'bufferView' not in i:
                print('note: a texture is not stored in the file or has an unusual format, its surface stays grey')
                self.images[texture] = None
            else:
                v = self.d['bufferViews'][i['bufferView']]
                s = v.get('byteOffset', 0)
                self.images[texture] = np.asarray(Image.open(io.BytesIO(self.bin[s:s + v['byteLength']])).convert('RGB'))
        return self.images[texture]


# --- the room ---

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


def load_room(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    errors = room_errors(d)
    if errors:
        raise SystemExit('room.json has errors:\n- ' + '\n- '.join(errors))
    return Room(d, os.path.dirname(os.path.abspath(path)))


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


def warnings(room):
    """Things that can be built but are probably wrong."""
    out, boxes = [], []
    for o in room.objects:
        if not o.get('enabled', True):
            continue
        lo, hi = bounds(o['parts'])
        p, x, z = room.frame(o['anchor'])
        size, q = '%.2f x %.2f x %.2f m' % tuple(hi - lo), room.corners(o)
        middle = [sum(c[k] for c in q) / 4 for k in (0, 1)]
        for c in q:         # a millimetre inwards
            if not inside(room.outline, c[0] + (middle[0] - c[0]) * .02, c[1] + (middle[1] - c[1]) * .02):
                out.append('%s (%s) stands through a wall or outside of the room' % (o['id'], size))
                break
        low, high = p[1] + lo[1], p[1] + hi[1]
        if low < -EPS or high > room.height + EPS:
            out.append('%s reaches from %.2f to %.2f m, the room is %.2f m high' % (o['id'], low, high, room.height))
        if o['anchor']['to'] == 'wall':
            if abs(lo[2]) > .02:
                out.append('%s: its back is %.2f m away from the wall' % (o['id'], lo[2]))
            for n in room.by_id[o['anchor']['wall']].openings:
                a = o['anchor']
                if a['along'] + lo[0] < n['along'][1] - .02 and a['along'] + hi[0] > n['along'][0] + .02 and low < n['top'] - .02 and high > n['bottom'] + .02:
                    out.append('%s covers %s' % (o['id'], n['id']))
        boxes.append((o['id'], q, low, high, o['anchor']['to']))
    for a, p, low, _, to in boxes:
        if to == 'floor' and low > .02 and not any(a != b and abs(high - low) < .08 and overlap(p, q) > 0 for b, q, _, high, _ in boxes):
            out.append('%s hangs in the air, %.2f m above the floor' % (a, low))
    for i, (a, p, l0, h0, _) in enumerate(boxes):
        for b, q, l1, h1, _ in boxes[i + 1:]:
            if min(h0, h1) - max(l0, l1) > .03 and overlap(p, q) > .03:
                out.append('%s and %s stand in each other by %.2f m' % (a, b, overlap(p, q)))
    for w in room.walls:
        s = sorted(w.openings, key=lambda o: o['along'][0])
        out += ['%s and %s overlap' % (a['id'], b['id']) for a, b in zip(s, s[1:]) if a['along'][1] > b['along'][0] + EPS and min(a['top'], b['top']) > max(a['bottom'], b['bottom'])]
    return out


def overlap(p, q):
    """How far two rectangles would have to move apart."""
    best, p, q = math.inf, np.array(p), np.array(q)
    for poly in (p, q):
        for i in (0, 1):
            d = poly[i + 1] - poly[i]
            d = d / max(np.hypot(*d), 1e-9)
            a, b = p @ d, q @ d
            best = min(best, min(a.max(), b.max()) - max(a.min(), b.min()))
    return best


# --- the model: nodes with faces, used for GLB, Blender and pictures ---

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


def to_world(node, points):
    p = np.asarray(points, float)
    o, x, z = node['origin'], node['x'], node['z']
    return np.stack([o[0] + p[:, 0] * x[0] + p[:, 2] * z[0], o[1] + p[:, 1], o[2] + p[:, 0] * x[1] + p[:, 2] * z[1]], 1)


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


# --- Blender ---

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


# --- pictures ---

def font(size):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size)
    except TypeError:               # old Pillow
        return ImageFont.load_default()


def label(d, p, text, color=(255, 255, 255, 255)):
    f = font(15)
    b = d.textbbox(p, text, font=f, anchor='mm')
    d.rectangle((b[0] - 3, b[1] - 2, b[2] + 3, b[3] + 2), fill=(0, 0, 0, 170))
    d.text(p, text, fill=color, font=f, anchor='mm')


def spread(a, x, y, color, order, size):
    """Draws points as squares of `size` pixels, the one with the highest order on top."""
    h, w = a.shape[:2]
    k = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    flat, color, order = y[k] * w + x[k], color[k], order[k].astype(np.float32)
    top = np.full(h * w, -np.inf, np.float32)
    np.maximum.at(top, flat, order)
    best = order >= top[flat]
    pixels = np.zeros((h * w, 3), np.uint8)
    pixels[flat[best]] = color[best]
    top, pixels = top.reshape(h, w), pixels.reshape(h, w, 3)
    out, high = pixels.copy(), top.copy()
    for dy in range(size):
        for dx in range(size):
            if dx or dy:
                t = top[:h - dy, :w - dx]
                k = t > high[dy:, dx:]
                high[dy:, dx:][k], out[dy:, dx:][k] = t[k], pixels[:h - dy, :w - dx][k]
    return np.where(np.isfinite(high)[..., None], out, a), high


class Sheet:
    """Orthographic picture with a grid in metres. u to the right, v upwards."""

    def __init__(self, u0, u1, v0, v1, title, scale=None, flip=False):
        self.u0, self.u1, self.v0, self.v1, self.flip, self.title = u0, u1, v0, v1, flip, title      # flip: v grows downwards (plans)
        self.scale = scale or min(260, 1500 / max(u1 - u0, v1 - v0, .1))
        self.w, self.h = int((u1 - u0) * self.scale) + 1, int((v1 - v0) * self.scale) + 1
        self.a = np.full((self.h, self.w, 3), 60, np.uint8)
        self.a[(np.add.outer(np.arange(self.h), np.arange(self.w)) // 6) % 2 == 0] = 48           # nothing was scanned here

    def px(self, u, v):
        return (u - self.u0) * self.scale, ((v - self.v0) if self.flip else (self.v1 - v)) * self.scale

    def splat(self, u, v, color, order, size=2):
        """Points with the highest order end up on top."""
        x, y = self.px(u, v)
        x, y = x.astype(int), y.astype(int)
        self.a[:] = spread(self.a, x, y, color, order, size)[0]

    def finish(self, step=.5):
        """Adds the grid with numbers; returns (image, draw, function from metres to pixels)."""
        from PIL import Image, ImageDraw
        m, top, f = 56, 34, font(15)
        im = Image.new('RGB', (self.w + m + 10, self.h + m + top - 20), 'white')
        im.paste(Image.fromarray(self.a), (m, top))
        d = ImageDraw.Draw(im, 'RGBA')

        def at(u, v):
            x, y = self.px(u, v)
            return m + x, top + y
        for k in range(math.ceil(self.u0 / step - 1e-6), math.floor(self.u1 / step + 1e-6) + 1):
            x = at(k * step, self.v0)[0]
            d.line((x, top, x, top + self.h), fill=(255, 255, 255, 110 if k % 2 == 0 else 45))
            d.text((x, top + self.h + 4), '%.4g' % (k * step), fill='black', font=f, anchor='ma')
        for k in range(math.ceil(self.v0 / step - 1e-6), math.floor(self.v1 / step + 1e-6) + 1):
            y = at(self.u0, k * step)[1]
            d.line((m, y, m + self.w, y), fill=(255, 255, 255, 110 if k % 2 == 0 else 45))
            d.text((m - 6, y), '%.4g' % (k * step), fill='black', font=f, anchor='rm')
        d.text((6, 8), self.title, fill='black', font=font(17))
        return im, d, at


def heat(t):
    """0..1 to a colour scale from blue over green to red."""
    t = np.clip(t, 0, 1)
    return (255 * np.stack([np.clip(1.5 - abs(4 * t - 3), 0, 1), np.clip(1.5 - abs(4 * t - 2), 0, 1), np.clip(1.5 - abs(4 * t - 1), 0, 1)], -1)).astype(np.uint8)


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


def render(room, cam, doll=False):
    """Simple shaded picture of the model. doll: sides that face away from the camera are left out, so one looks into the room from outside."""
    a, depth, images = np.full((cam.h, cam.w, 3), 235, np.uint8), np.full((cam.h, cam.w), np.inf), {}
    for n in scene(room):
        if not n['enabled'] or (doll and n['id'] == 'ceiling'):
            continue
        for points, look, uv in n['faces']:
            p = to_world(n, points)
            c = np.cross(p[1] - p[0], p[2] - p[0])
            normal = c / max(np.linalg.norm(c), 1e-12)
            if (p[0] - cam.eye) @ normal > 0:
                continue
            shade = 1.0 if normal[1] > .7 else .62 if normal[1] < -.7 else .78 + .14 * abs(normal[2])
            color, t = np.array(rgb(look['color'])) * 255, look.get('texture')
            if t and t['image'] not in images:
                from PIL import Image
                images[t['image']] = np.asarray(Image.open(os.path.join(room.folder, t['image'])).convert('RGB'))
            p, uv = clip(p, np.array(uv, float), cam)
            x, y, z = cam.project(p) if len(p) else (None, None, None)
            for i in range(1, len(p) - 1):
                k = [0, i, i + 1]
                fill(a, depth, x[k], y[k], z[k], uv[k], color * shade, images.get(t['image']) if t else None, t and t['size'], shade)
    return a


def clip(p, uv, cam, near=.05):
    """Cuts a face at a plane in front of the camera."""
    z, out = (p - cam.eye) @ cam.f - near, []
    for i in range(len(p)):
        j = (i + 1) % len(p)
        if z[i] >= 0:
            out.append((p[i], uv[i]))
        if (z[i] >= 0) != (z[j] >= 0):
            t = z[i] / (z[i] - z[j])
            out.append((p[i] + (p[j] - p[i]) * t, uv[i] + (uv[j] - uv[i]) * t))
    return (np.array([q[0] for q in out]), np.array([q[1] for q in out])) if len(out) >= 3 else (np.zeros((0, 3)), np.zeros((0, 2)))


def fill(a, depth, x, y, z, uv, color, image, size, shade):
    h, w = depth.shape
    x0, x1, y0, y1 = max(0, math.floor(x.min())), min(w, math.ceil(x.max()) + 1), max(0, math.floor(y.min())), min(h, math.ceil(y.max()) + 1)
    d = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
    if x0 >= x1 or y0 >= y1 or abs(d) < 1e-9:
        return
    px, py = np.meshgrid(np.arange(x0, x1) + .5, np.arange(y0, y1) + .5)
    b0 = ((y[1] - y[2]) * (px - x[2]) + (x[2] - x[1]) * (py - y[2])) / d
    b1 = ((y[2] - y[0]) * (px - x[2]) + (x[0] - x[2]) * (py - y[2])) / d
    b2 = 1 - b0 - b1
    inv = b0 / z[0] + b1 / z[1] + b2 / z[2]
    t = 1 / np.where(inv > 1e-9, inv, 1e-9)
    hit = (b0 >= -1e-4) & (b1 >= -1e-4) & (b2 >= -1e-4) & (t < depth[y0:y1, x0:x1])
    depth[y0:y1, x0:x1][hit] = t[hit]
    if image is not None:
        s, v = [((b0 * uv[0, k] / z[0] + b1 * uv[1, k] / z[1] + b2 * uv[2, k] / z[2]) * t)[hit] / size[k] % 1.0 for k in (0, 1)]
        color = image[np.minimum(image.shape[0] - 1, ((1 - v) * image.shape[0]).astype(int) % image.shape[0]), np.minimum(image.shape[1] - 1, (s * image.shape[1]).astype(int))] * shade
    a[y0:y1, x0:x1][hit] = np.clip(color, 0, 255)


def splat_view(points, normals, colors, cam, doll=False, size=2):
    """The scan from the same camera."""
    a = np.full((cam.h, cam.w, 3), 235, np.uint8)
    keep = ((points - cam.eye) * normals).sum(1) < 0 if doll else np.ones(len(points), bool)
    x, y, z = cam.project(points[keep])
    near = z > .15
    return spread(a, x[near].astype(int), y[near].astype(int), colors[keep][near], -z[near], size)[0]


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
