#!/usr/bin/env python3
"""Optional: cuts a flat piece of a wall, the floor or the ceiling out of the scan as a texture.

python3 texture.py work_folder wall-2 0.4 1.0 1.2 1.8 bricks.png       (along from-to, height from-to, in metres)
python3 texture.py work_folder floor -0.5 0.5 0.2 1.0 floor.png        (x from-to, z from-to)

Prints what to write into room.json. The piece is mirrored, so that it repeats without seams. Choose a clean place in the
picture of the wall: no holes, shadows, things. A phone scan is blurred, so this suits big patterns only.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import re
import sys

import numpy as np

EPS = 0.005
COLOR = re.compile(r'#[0-9A-Fa-f]{6}')
ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')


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


def main():
    if len(sys.argv) != 8:
        raise SystemExit(__doc__)
    folder, name, u0, u1, v0, v1, file = sys.argv[1], sys.argv[2], *map(float, sys.argv[3:7]), os.path.basename(sys.argv[7])
    room = load_room(os.path.join(folder, 'room.json'))
    with np.load(os.path.join(folder, 'aligned.npz')) as f:
        points, normals, colors = f['points'], f['normals'].astype(np.float32), f['colors'].astype(float)
    if name in room.by_id:
        w = room.by_id[name]
        u, v, out = w.locate(points)
        k = (np.abs(out) < .06) & (normals[:, 0] * w.normal[0] + normals[:, 2] * w.normal[1] > .7)
    elif name in ('floor', 'ceiling'):
        u, v, level = points[:, 0], -points[:, 2], 0 if name == 'floor' else room.height
        v0, v1 = -v1, -v0
        k = (np.abs(points[:, 1] - level) < .05) & (np.abs(normals[:, 1]) > .8)
    else:
        raise SystemExit('unknown surface ' + name)
    k &= (u >= u0) & (u < u1) & (v >= v0) & (v < v1)
    density = k.sum() / max((u1 - u0) * (v1 - v0), 1e-6)
    scale = min(300, max(30, np.sqrt(density / 3)))
    w, h = max(2, int((u1 - u0) * scale)), max(2, int((v1 - v0) * scale))
    i = ((v1 - v[k]) * scale).astype(int).clip(0, h - 1) * w + ((u[k] - u0) * scale).astype(int).clip(0, w - 1)
    n = np.bincount(i, minlength=w * h)
    if (n == 0).mean() > .25:
        raise SystemExit('%d %% of this piece was not scanned, choose another one.' % (100 * (n == 0).mean()))
    a = np.stack([np.bincount(i, colors[k, c], minlength=w * h) for c in range(3)], -1) / np.maximum(n, 1)[:, None]
    a, empty = a.reshape(h, w, 3), (n == 0).reshape(h, w)
    while empty.any():              # small gaps take the mean of their neighbours
        q = np.pad(np.dstack([a * ~empty[..., None], ~empty]), ((1, 1), (1, 1), (0, 0)))
        s = sum(np.roll(q, (dy, dx), (0, 1)) for dy in (-1, 0, 1) for dx in (-1, 0, 1))[1:-1, 1:-1]
        fill = empty & (s[..., 3] > 0)
        a[fill] = s[fill][:, :3] / s[fill][:, 3:]
        empty &= ~fill
    # Slow changes of brightness are light and are divided out.
    y, x = np.mgrid[-1:1:h * 1j, -1:1:w * 1j]
    b = np.stack([np.ones_like(x), x, y, x * x, y * y, x * y], -1).reshape(-1, 6)
    c = np.linalg.lstsq(b, np.log(a.mean(2).reshape(-1) + 1), rcond=None)[0]
    c[0] = 0
    light = np.exp(b @ c).reshape(h, w, 1)
    mean = np.median(a.reshape(-1, 3), 0)
    a = a / light
    a = np.clip(a * mean / np.maximum(np.median(a.reshape(-1, 3), 0), 1), 0, 255).astype(np.uint8)
    a = np.concatenate([a, a[:, ::-1]], 1)
    a = np.concatenate([a, a[::-1]], 0)
    from PIL import Image
    Image.fromarray(a).save(os.path.join(folder, file))
    print('"%s": {"color": "#%02X%02X%02X", "texture": {"image": "%s", "size": [%.3f, %.3f]}}' % (name, *a.reshape(-1, 3).mean(0).astype(int), file, 2 * (u1 - u0), 2 * (v1 - v0)))


if __name__ == '__main__':
    main()
