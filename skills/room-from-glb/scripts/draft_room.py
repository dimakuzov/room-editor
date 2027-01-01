#!/usr/bin/env python3
"""Step 2, after read_scan.py: finds the walls.   python3 draft_room.py work_folder [--force]

Writes room.json (a DRAFT with outline and height, no doors, windows or furniture), and into measured.json what stands in the room and what to ask.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import sys

import numpy as np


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


def half(p):
    if p['shape'] == 'box':
        return [v / 2 for v in p['size']]
    r, h = p['radius'], p['length'] / 2
    return {'x': [h, r, r], 'y': [r, h, r], 'z': [r, r, h]}[p.get('axis', 'y')]


def bounds(parts):
    c, h = np.array([p['offset'] for p in parts], float), np.array([half(p) for p in parts])
    return (c - h).min(0), (c + h).max(0)


def outline(points, normals, found, height, say):
    """Outline from the grid that the wall planes form: a cell belongs to the room when floor or ceiling was seen in it."""
    step = .05
    flat = ((np.abs(points[:, 1]) < .06) & (normals[:, 1] > .8)) | ((np.abs(points[:, 1] - height) < .08) & (normals[:, 1] < -.8))
    q = points[flat][:, [0, 2]]
    lo, hi = q.min(0) - .2, q.max(0) + .2
    n = np.ceil((hi - lo) / step).astype(int)
    k = ((q - lo) / step).astype(int)
    seen = np.zeros(n, int)
    np.add.at(seen, (k[:, 0], k[:, 1]), 1)
    seen = seen >= max(1, np.percentile(seen[seen > 0], 50) * .15)
    lines = []
    for axis, d in (('x', 0), ('z', 1)):
        strong = [p for p in found if p['axis'] == axis and p['length'] >= .4 and (p['reaches_ceiling'] >= .4 or p['area'] > 1.5) or p['reaches_ceiling'] >= .1 and p['area'] > .1 * height]
        cuts = []
        for p in strong:
            if all(abs(p['at'] - c) > .12 for c in cuts):
                cuts.append(p['at'])
        edge = np.nonzero(seen.any(1 - d))[0]
        for e in (lo[d] + edge[0] * step, lo[d] + (edge[-1] + 1) * step):       # where a wall was not scanned, the edge of the floor
            if all(abs(e - c) > .3 for c in cuts):
                cuts.append(round(float(e), 2))
                say('ATTENTION: at %s = %.2f the floor or ceiling ends, but no wall was found there.' % (axis, e))
        lines.append(sorted(cuts))
    xs, zs = lines
    room = np.zeros((len(xs) + 1, len(zs) + 1), bool)
    for i in range(len(xs) - 1):
        for j in range(len(zs) - 1):
            a, b = [np.round((np.array(v) - lo[d]) / step).astype(int).clip(0) for d, v in ((0, xs[i:i + 2]), (1, zs[j:j + 2]))]
            part = seen[a[0]:max(a[1], a[0] + 1), b[0]:max(b[1], b[0] + 1)]
            room[i, j] = part.size > 0 and part.mean() > .5
    # The biggest connected group of cells.
    best, left = None, {(i, j) for i, j in zip(*np.nonzero(room))}
    while left:
        group, todo = set(), [next(iter(left))]
        while todo:
            c = todo.pop()
            if c in left:
                left.discard(c)
                group.add(c)
                todo += [(c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)]
        size = sum((xs[i + 1] - xs[i]) * (zs[j + 1] - zs[j]) for i, j in group)
        if best is None or size > best[0]:
            best = (size, group)
    if not best:
        raise SystemExit('No closed room was found. Look at the scan first: is it one room, is Y the upright axis (--up), is the unit metres (--scale)?')
    edges = {}
    for i, j in best[1]:
        ring = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            if edges.get(b) and a in edges[b]:
                edges[b].remove(a)
            else:
                edges.setdefault(a, []).append(b)
    loops = []
    while any(edges.values()):
        a = next(k for k, v in edges.items() if v)
        loop = [a]
        while edges.get(loop[-1]):
            loop.append(edges[loop[-1]].pop())
            if loop[-1] == a:
                break
        loops.append([[xs[i], zs[j]] for i, j in loop[:-1]])
    p = max(loops, key=lambda v: abs(area(v)))
    if len(loops) > 1:
        say('ATTENTION: there is an area without floor and ceiling in the middle of the room, for example a pillar. It is not in the outline.')
    return [b for a, b, c in zip(p[-1:] + p[:-1], p, p[1:] + p[:1]) if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > 1e-9]


def bend(a, b):
    """Positive at an ordinary corner of the room, negative at one that points into it."""
    return a.dir[0] * b.dir[1] - a.dir[1] * b.dir[0]


def things(points, room, height):
    """Boxes around what stands or hangs in the room, apart from the walls. Rough: things that touch become one."""
    x, y, z = points.T
    step, out = .04, []
    keep = inside(room.outline, x, z)
    for w in room.walls:
        u, _, d = w.locate(points)
        keep &= ~((np.abs(d) < .05) & (u > -.05) & (u < w.length + .05))
    for name, m in (('on the floor', keep & (y > .06) & (y < height - .25)),):
        q = points[m]
        if not len(q):
            continue
        lo = q[:, [0, 2]].min(0)
        k = ((q[:, [0, 2]] - lo) / step).astype(int)
        grid = np.zeros(k.max(0) + 1, int)
        np.add.at(grid, (k[:, 0], k[:, 1]), 1)
        solid = grid > max(2, np.percentile(grid[grid > 0], 30) * .5)
        label = np.zeros(grid.shape, int)
        n = 0
        for i, j in zip(*np.nonzero(solid)):
            if label[i, j]:
                continue
            n += 1
            todo = [(i, j)]
            while todo:
                a, b = todo.pop()
                if 0 <= a < grid.shape[0] and 0 <= b < grid.shape[1] and solid[a, b] and not label[a, b]:
                    label[a, b] = n
                    todo += [(a + da, b + db) for da in (-1, 0, 1) for db in (-1, 0, 1)]
        of = label[k[:, 0], k[:, 1]]
        for i in range(1, n + 1):
            p = q[of == i]
            if (label == i).sum() * step ** 2 < .04 or len(p) < 150:
                continue
            a, b = np.percentile(p, 1, axis=0), np.percentile(p, 99, axis=0)
            if b[1] - a[1] < .08:
                continue
            level = np.bincount((p[:, 1] / .03).astype(int))
            out.append(dict(x=[round(float(a[0]), 2), round(float(b[0]), 2)], z=[round(float(a[2]), 2), round(float(b[2]), 2)], height=[round(float(a[1]), 2), round(float(b[1]), 2)],
                            size=[round(float(v), 2) for v in (b[0] - a[0], b[1] - a[1], b[2] - a[2])], main_level=round(.03 * float(level.argmax()) + .015, 2)))
    return sorted(out, key=lambda t: -t['size'][0] * t['size'][1] * t['size'][2])


def main():
    arguments = [a for a in sys.argv[1:] if a != '--force']
    if len(arguments) != 1:
        raise SystemExit(__doc__)
    folder = arguments[0]
    draft, scan, measured = (os.path.join(folder, n) for n in ('room.json', 'aligned.npz', 'measured.json'))
    if os.path.exists(draft) and '--force' not in sys.argv:
        raise SystemExit('%s exists already and is not replaced. Use another folder, or --force.' % draft)
    if not os.path.exists(scan) or not os.path.exists(measured):
        raise SystemExit('%s has no measured scan. Run read_scan.py first.' % folder)
    with open(measured, encoding='utf-8') as f:
        m = json.load(f)
    with np.load(scan) as f:
        points, normals, colors = f['points'], f['normals'].astype(np.float32), f['colors']
    notes, found, height = m['notes'], m['surfaces'], m['height']

    def say(text):
        notes.append(text)
        print(text)
    corners = outline(points, normals, found, height, say)
    middle = (np.max(corners, 0) + np.min(corners, 0)) / 2
    corners = [[round(float(x - middle[0]), 3), round(float(z - middle[1]), 3)] for x, z in corners]
    points -= np.array([middle[0], 0, middle[1]], np.float32)
    for q in found:
        shift, other = (middle[0], middle[1]) if q['axis'] == 'x' else (middle[1], middle[0])
        q['at'], q['from_'], q['to'] = round(q['at'] - shift, 3), round(q['from_'] - other, 2), round(q['to'] - other, 2)
    first = max(range(len(corners)), key=lambda i: math.dist(corners[i], corners[(i + 1) % len(corners)]))
    corners = corners[first:] + corners[:first]         # wall-1 is the longest
    room = dict(name=os.path.splitext(m['scan'])[0], height=round(height, 3), outline=corners, openings=[], surfaces={}, objects=[])
    model = Room(room, folder)
    asks = []
    if not m['ceiling_seen']:
        asks.append('How high is the room? The scan has no ceiling.')
    for i, w in enumerate(model.walls):
        before = model.walls[i - 1]
        if bend(before, w) < 0:
            step = min(before.length, w.length)
            asks.append('Between %s and %s there is a step of %.2f m. Is one side a niche, is the wall really like that, or is something built in there, such as a wardrobe up to the ceiling?' % (before.id, w.id, step))
    for q in found:
        if q['area'] > 1.2 and q['reaches_ceiling'] < .4 * q['length'] and q['length'] > .8:
            asks.append('There is a big upright surface at %s = %.2f from %.2f to %.2f that does not reach the ceiling: a wardrobe, a door or a curtain?' % (q['axis'], q['at'], q['from_'], q['to']))
    items = things(points, model, height)
    with open(draft, 'w', encoding='utf-8') as f:
        json.dump(room, f, indent=1)
    np.savez_compressed(scan, points=points, normals=normals.astype(np.float16), colors=colors)         # moved: the middle of the room is 0, 0 now
    with open(measured, 'w', encoding='utf-8') as f:
        json.dump(dict(m, notes=notes, to_ask=asks, surfaces=found, things=items), f, indent=1)
    print('Outline with %d corners, %.1f m2, %.2f m high' % (len(corners), area(corners), height))
    for w in model.walls:
        print('  %s: %.2f m' % (w.id, w.length))
    for i, t in enumerate(items):
        print('  thing %d: %.2f x %.2f x %.2f m (x, height, z), x %s, z %s, from %.2f to %.2f m, most of it at %.2f m' % (i + 1, *t['size'], t['x'], t['z'], *t['height'], t['main_level']))
    for q in asks:
        print('ASK: ' + q)
    print('Next: pictures.py and compare.py')


if __name__ == '__main__':
    main()
