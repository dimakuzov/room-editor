#!/usr/bin/env python3
"""Step 3, and after every change of room.json: finds mistakes and compares it with the scan, in numbers.   python3 check.py work_folder

Works without a scan too, then only the model is checked. After it draw: pictures.py and compare.py.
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


def agreement(room, points, normals):
    """How well walls and things lie on the scan."""
    print('Walls: how much of each was scanned, and how far the scan lies in front of (+) or behind (-) it')
    for w in room.walls:
        u, y, out = w.locate(points)
        k = (u > .03) & (u < w.length - .03) & (y > .05) & (y < room.height - .05) & (np.abs(out) < .15) & (normals[:, 0] * w.normal[0] + normals[:, 2] * w.normal[1] > .8)
        total = w.length * room.height - sum((o['along'][1] - o['along'][0]) * (o['top'] - o['bottom']) for o in w.openings)
        seen = len(np.unique((u[k] / .1).astype(int) * 1000 + (y[k] / .1).astype(int))) * .01 / max(total, .01)
        text = '  %-8s %.2f m: %3.0f %% scanned' % (w.id, w.length, min(100, 100 * seen))
        if k.sum() > 200:
            m, s = np.median(out[k]), np.subtract(*np.percentile(out[k], [84, 16])) / 2
            text += ', %+.1f cm, spread %.1f cm' % (100 * m, 100 * s) + ('   MOVE IT?' if abs(m) > .03 else '') + ('   uneven or several layers, look at its picture' if s > .035 else '')
        else:
            text += '   HARDLY SCANNED, its place is a guess'
        print(text)
    q = [o for o in room.objects if o.get('enabled', True)]
    free = (points[:, 1] > .04) & (points[:, 1] < room.height - .05)
    for w in room.walls:
        free &= np.abs(w.locate(points)[2]) > .06
    points = points[free]
    if q:
        print('Things: scanned points within 5 cm of the surface of the box around each (low = wrong place or size)')
    for o in q:
        lo, hi = bounds(o['parts'])
        p, x, z = room.frame(o['anchor'])
        d = points - p
        local = np.stack([d[:, 0] * x[0] + d[:, 2] * x[1], d[:, 1], d[:, 0] * z[0] + d[:, 2] * z[1]], 1)
        near = local[((local > lo - .3) & (local < hi + .3)).all(1)]
        if len(near) < 100:
            print('  %-16s nothing was scanned there' % o['id'])
            continue
        inside = ((near > lo - .05) & (near < hi + .05)).all(1)
        a, b = np.percentile(near[inside], [2, 98], axis=0) if inside.sum() > 50 else (lo * 0, lo * 0)
        print('  %-16s %3.0f %% of the scan around it is inside; box %.2f x %.2f x %.2f m, scan inside it %.2f x %.2f x %.2f m' % (o['id'], 100 * inside.mean(), *(hi - lo), *(b - a)))


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    folder = sys.argv[1]
    room = load_room(os.path.join(folder, 'room.json'))
    file = os.path.join(folder, 'aligned.npz')
    points = normals = None
    if os.path.exists(file):
        with np.load(file) as f:
            points, normals = f['points'], f['normals'].astype(np.float32)
        agreement(room, points, normals)
    for w in warnings(room):
        print('WARNING: ' + w)
    print('%d corners, %.1f m2, %d openings, %d things (%d switched off)' % (len(room.outline), area(room.outline), len(room.d.get('openings', [])), len(room.objects), sum(not o.get('enabled', True) for o in room.objects)))


if __name__ == '__main__':
    main()
