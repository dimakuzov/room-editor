#!/usr/bin/env python3
"""The plan as PDF, 1 of 4: the floor plan to scale, with dimensions.   python3 plan_floor.py work_folder

Draws room.json into work_folder/plan.json. Then run plan_walls.py, plan_list.py and plan_pdf.py.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import re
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

PAPER, MARGIN, STRIP, SIDE = (420, 297), 10, 20, 104      # mm: size, frame, strip with title and notes, column with the list

SCALES = (25, 50, 100, 200)

WALL, NEAR, HIGH = .15, .35, 1.4        # metres: drawn thickness; furniture this near to a wall is on its elevation; above this it is dashed on the plan

STEP, FIRST = 7, 7                      # mm between chains of dimensions, and from the wall to the first one


def add(p, *steps):
    """p + factor * vector + ..."""
    x, y = p
    for factor, v in steps:
        x, y = x + factor * v[0], y + factor * v[1]
    return x, y


def merge(values, near=.012):
    """Sorted, without values that are almost the same."""
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > near:
            out.append(v)
    return out


def hull(points):
    p, out = sorted({(round(x, 5), round(y, 5)) for x, y in points}), []
    for way in (p, p[::-1]):
        h = []
        for q in way:
            while len(h) > 1 and (h[-1][0] - h[-2][0]) * (q[1] - h[-2][1]) - (h[-1][1] - h[-2][1]) * (q[0] - h[-2][0]) <= 0:
                h.pop()
            h.append(q)
        out += h[:-1]
    return out or p


def part_corners(part):
    """Points in the frame of the thing whose outline is the outline of the part."""
    c, h = part['offset'], half(part)
    if part['shape'] == 'box':
        return [[c[0] + a * h[0], c[1] + b * h[1], c[2] + d * h[2]] for a in (-1, 1) for b in (-1, 1) for d in (-1, 1)]
    k, out = 'xyz'.index(part.get('axis', 'y')), []
    for n in range(24):
        for s in (-1, 1):
            p = list(c)
            p[k] += s * h[k]
            p[(k + 1) % 3] += part['radius'] * math.cos(math.pi * n / 12)
            p[(k + 2) % 3] += part['radius'] * math.sin(math.pi * n / 12)
            out.append(p)
    return out


class Drawing:
    def __init__(self, folder):
        self.folder, self.room, self.sheets = folder, open_room(os.path.join(folder, 'room.json')), []
        things = [o for o in self.room.objects if o.get('enabled', True)]
        self.items = list(enumerate(sorted(things, key=lambda o: (o['anchor']['to'] == 'wall', re.sub(r'\d+', lambda m: m.group().zfill(6), o['name'].lower()), o['id'])), 1))
        # The longest wall is drawn level.
        d = max(self.room.walls, key=lambda w: w.length).dir
        turn = math.atan2(d[1], d[0])
        turn -= round(turn / (math.pi / 2)) * math.pi / 2
        self.cos, self.sin = (math.cos(turn), math.sin(turn)) if abs(turn) > math.radians(.3) else (1.0, 0.0)
        self.outline = [self.up(*q) for q in self.room.outline][::-1]           # counter-clockwise on paper

    def up(self, x, z):
        """Plan coordinates in metres: seen from above, with y upwards on the paper."""
        return float(x * self.cos + z * self.sin), float(x * self.sin - z * self.cos)

    def world(self, o, part):
        """Corners of a part in the room."""
        p, x, z = self.room.frame(o['anchor'])
        return [(p[0] + x[0] * c[0] + z[0] * c[2], p[1] + c[1], p[2] + x[1] * c[0] + z[1] * c[2]) for c in part_corners(part)]

    # --- lines and texts of the last sheet ---

    def sheet(self, name, scale):
        self.sheets.append(dict(name=name, scale=scale, draw=[]))
        (w, h), m = PAPER, MARGIN
        self.path([(m, m), (w - m, m), (w - m, h - m), (m, h - m)], line=.5)

    def path(self, points, **more):
        self.sheets[-1]['draw'].append(dict(more, points=[[round(float(v), 3) for v in p] for p in points]))

    def line(self, a, b, line=.18, **more):
        self.path([a, b], close=False, line=line, **more)

    def text(self, x, y, text, size=2.5, align='left', angle=(1, 0), **more):
        """more: color, back (on a white ground), width (is shortened to it), other (if no font has its letters)."""
        self.sheets[-1]['draw'].append(dict(more, text=str(text), at=[round(float(x), 3), round(float(y), 3)], size=size, align=align, angle=[round(float(v), 5) for v in angle]))

    def tag(self, x, y, text):
        self.sheets[-1]['draw'].append(dict(circle=[float(x), float(y), 2.4], line=.2, fill=1))
        self.text(x, y - .95, text, 1.9, 'center')

    def free_place(self, wanted, taken):
        """The nearest place where a tag covers no other one."""
        for r in (0, 5.5, 8, 11):
            for i in range(8 if r else 1):
                q = add(wanted, (r, (math.cos(math.pi * i / 4), math.sin(math.pi * i / 4))))
                if all(math.dist(q, t) > 5.2 for t in taken):
                    taken.append(q)
                    return q
        taken.append(wanted)
        return wanted

    def chain(self, base, d, n, marks, k, offset, start=0.0, step=10):
        """One chain of dimensions. `base`: paper point of mark 0; d along, n away from the drawing; marks in metres; k: mm of paper per metre.
        `start`: where the thin lines begin, in mm away from the base. Positions are rounded, not lengths: so the parts always add up to the whole."""
        marks, size, small = merge(marks), 2.3, 0
        if len(marks) < 2:
            return
        r = d if d[0] > .01 or abs(d[0]) <= .01 and d[1] > 0 else (-d[0], -d[1])          # numbers are read from below or from the right
        up = (-r[1], r[0])
        places = [add(base, (m * k, d), (offset, n)) for m in marks]
        self.line(add(places[0], (-1.5, d)), add(places[-1], (1.5, d)), line=.13)
        for m, q in zip(marks, places):
            self.line(add(base, (m * k, d), (start + 1, n)), add(q, (1.5, n)), line=.09, color=.35)
            t = ((r[0] + up[0]) * .75, (r[1] + up[1]) * .75)
            self.line(add(q, (-1, t)), add(q, (1, t)), line=.35)
        rounded = [int((m - marks[0]) * 1000 / step + .5) * step for m in marks]
        for i, (a, b) in enumerate(zip(places, places[1:])):
            text, middle = str(rounded[i + 1] - rounded[i]), ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if len(text) * .62 * size / .73 + 1.2 < math.dist(a, b):
                self.text(*add(middle, (.7, up)), text, size, 'center', r)
                small = 0
            else:               # no room between the ticks: in turns below and above the line
                self.text(*add(middle, (size + 1.4 if small % 2 else -size - .7, up)), text, size * .85, 'center', r, back=True)
                small += 1

    def last(self, step, script):
        """What the script before this one has drawn. It must belong to room.json as it is now."""
        try:
            with open(os.path.join(self.folder, 'plan.json'), encoding='utf-8') as f:
                old = json.load(f)
            if old['step'] == step and old['model'] == os.path.getmtime(os.path.join(self.folder, 'room.json')):
                return old
        except (OSError, ValueError, KeyError):
            pass
        raise SystemExit('Run %s first: the drawing is missing, or room.json has changed since.' % script)

    def keep(self, **more):
        """step: how far the drawing is; 3 is complete."""
        path = os.path.join(self.folder, 'plan.json')
        with open(path + '.new', 'w', encoding='utf-8') as f:
            json.dump(dict(more, title=self.room.d.get('name', 'Room'), paper=PAPER, model=os.path.getmtime(os.path.join(self.folder, 'room.json')), sheets=self.sheets), f, ensure_ascii=False)
        os.replace(path + '.new', path)
        print('%s: %s' % (path, ', '.join(s['name'] for s in self.sheets)))


def slanted(a, b):
    l = math.dist(a, b)
    return l > .05 and min(abs(a[0] - b[0]), abs(a[1] - b[1])) > .045 * l


class Floor(Drawing):
    def views(self):
        """Walls that look the same way are drawn together as long as they do not hide each other. A looks up on the plan, then clockwise."""
        groups = []
        for w in sorted(self.room.walls, key=lambda w: -w.length):
            for g in groups + [None]:
                if g is None:
                    g = dict(normal=w.normal, dir=w.dir, pieces=[])
                    groups.append(g)
                u = sorted(float(q @ g['dir']) for q in (w.a, w.b))
                if w.normal @ g['normal'] > .999 and all(min(u[1], q['u'][1]) - max(u[0], q['u'][0]) < .05 for q in g['pieces']):
                    g['pieces'].append(dict(wall=w, u=u))
                    break
        groups = [g for g in groups if max(p['u'][1] - p['u'][0] for p in g['pieces']) > .3] or groups
        for g in groups:
            g['look'] = self.up(*-g['normal'])
        groups.sort(key=lambda g: (round(math.atan2(*g['look']) % (2 * math.pi), 2) % 6.28, -g['pieces'][0]['u'][1]))
        for i, g in enumerate(groups):
            g['name'] = chr(65 + i) if i < 26 else 'A%d' % (i - 25)
        self.groups = groups

    def holes(self):
        """(wall, opening, its ends on paper in metres)"""
        for w in self.room.walls:
            for o in w.openings:
                yield w, o, [self.up(*(w.a + w.dir * min(w.length, max(0, u)))) for u in o['along']]

    def draw(self):
        self.views()
        (w, h), xs, ys = PAPER, *zip(*self.outline)
        box, free = (min(xs), min(ys), max(xs), max(ys)), (w - 2 * MARGIN - SIDE, h - 2 * MARGIN - STRIP)
        self.edges = list(zip(self.outline, self.outline[1:] + self.outline[:1]))
        around = FIRST + 3 + STEP * (3 if any(slanted(*e) for e in self.edges) else 2)         # mm for the chains
        scale = self.scale = next((s for s in SCALES if all((box[k + 2] - box[k] + 2 * WALL) * 1000 / s + 2 * around <= free[k] for k in (0, 1))), SCALES[-1])
        k = 1000 / scale
        self.sheet('Floor plan 1:%d' % scale, scale)
        ox, oy = MARGIN + free[0] / 2 - (box[0] + box[2]) / 2 * k, MARGIN + STRIP + free[1] / 2 - (box[1] + box[3]) / 2 * k

        def at(q):
            return ox + q[0] * k, oy + q[1] * k
        self.line((w - MARGIN - SIDE, MARGIN + STRIP), (w - MARGIN - SIDE, h - MARGIN), line=.35)
        line, band = [at(q) for q in self.outline], WALL * k
        self.path(line, line=2 * band + .5)
        self.path(line, line=2 * band - .2, color=.78)
        self.path(line, line=.5, fill=1)
        self.things(at)
        for wall, o, ends in self.holes():
            self.opening(wall, o['kind'], *map(at, ends), band)
        self.chains(at, k, box, band)
        taken = []
        self.view_mark(at, taken)
        for n, o in self.items:
            p, x, z = self.room.frame(o['anchor'])
            lo, hi = bounds(o['parts'])
            u, v = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
            if o['anchor']['to'] == 'wall':
                v = max(v, hi[2] + 4 / k)               # beside a thin thing, not on it
            self.tag(*self.free_place(at(self.up(p[0] + x[0] * u + z[0] * v, p[2] + x[1] * u + z[1] * v)), taken), n)

    def things(self, at):
        shapes = []
        for _, o in self.items:
            y = self.room.frame(o['anchor'])[0][1]
            high = bool(y + bounds(o['parts'])[0][1] > HIGH)
            for part in o['parts']:
                shapes.append((high, float(y + part['offset'][1] + half(part)[1]), hull([at(self.up(c[0], c[2])) for c in self.world(o, part)])))
        for high, _, points in sorted(shapes, key=lambda s: s[:2]):
            self.path(points, line=.13, color=.35 if high else .1, fill=None if high else 1, dash=(1.2, .8) if high else None, miter=False)

    def opening(self, w, kind, a, b, band):
        length, n = math.dist(a, b), self.up(*-w.normal)
        if length < .1:
            return
        d = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)

        def box(v0, v1):
            return [add(a, (u, d), (v, n)) for u, v in ((0, v0), (length, v0), (length, v1), (0, v1))]
        edge = box(-.25, band + .25)
        self.path(box(-.4, band + .4), line=0, fill=1)
        self.line(edge[0], edge[3], line=.5)
        self.line(edge[1], edge[2], line=.5)
        if kind == 'door':
            self.path(box(.35 * band, .65 * band), line=.18, fill=1)
        for v in dict(window=(0, .42, .58, 1), passage=(0, 1)).get(kind, ()):
            self.line(*box(v * band, 0)[:2], line=.18 if kind == 'window' else .13, dash=None if kind == 'window' else (1.5, 1))

    def chains(self, at, k, box, band):
        """Chains on the four sides: openings and corners, corners, everything. Slanted walls get their own beside them."""
        x0, y0, x1, y1 = box
        reach, openings = [], [(ends, w, self.up(*-w.normal)) for w, _, ends in self.holes()]
        # Beside the slanted walls first: the straight chains go around these.
        for w in self.room.walls:
            a, b = self.up(*w.b), self.up(*w.a)
            if not slanted(a, b):
                continue
            d, n = ((b[0] - a[0]) / w.length, (b[1] - a[1]) / w.length), self.up(*-w.normal)
            holes = [math.dist(a, e) for ends, x, _ in openings if x is w for e in ends]
            if holes:
                self.chain(at(a), d, n, [0, w.length] + holes, k, band + FIRST, band)
            last = band + FIRST + (STEP if holes else 0)
            self.chain(at(a), d, n, [0, w.length], k, last, band)
            reach += [add(at(q), (last + 4, n)) for q in (a, b)]
        for side, corner in (((0, -1), (x0, y0)), ((0, 1), (x0, y1)), ((-1, 0), (x0, y0)), ((1, 0), (x1, y0))):
            axis, d, low, high = (1, (0, 1), y0, y1) if side[0] else (0, (1, 0), x0, x1)
            turns = [low, high]
            for a, b in self.edges:
                if (b[1] - a[1]) * side[0] - (b[0] - a[0]) * side[1] > .999 * math.dist(a, b) > 0:
                    turns += [a[axis], b[axis]]
            holes = [e[axis] for ends, _, out in openings if out[0] * side[0] + out[1] * side[1] > .999 for e in ends]
            rows = ([merge(turns + holes)] if holes else []) + ([merge(turns)] if len(merge(turns)) > 2 else []) + [[low, high]]
            c0 = at(corner)
            first = max([band + FIRST] + [(q[0] - c0[0]) * side[0] + (q[1] - c0[1]) * side[1] + 2 for q in reach])
            for i, c in enumerate(rows):
                self.chain(c0, d, side, [m - low for m in c], k, first + STEP * i, band)

    def view_mark(self, at, taken):
        """Where the elevations look at, in the emptiest place of the floor."""
        r, grid = self.room, [i / 24 for i in range(1, 24)]
        busy = [w.a + w.dir * i / 5 for w in r.walls for i in range(int(w.length * 5) + 1)]
        for o in (o for _, o in self.items if o['anchor']['to'] == 'floor'):
            q = r.corners(o)
            busy += [[(a[i] + b[i]) / 2 for i in (0, 1)] for a in q for b in q]          # corners, middles of the edges, middle
        lo, hi = ([f(p[i] for p in r.outline) for i in (0, 1)] for f in (min, max))
        places = [q for q in ((lo[0] + (hi[0] - lo[0]) * i, lo[1] + (hi[1] - lo[1]) * j) for i in grid for j in grid) if inside(r.outline, *q)]
        middle = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
        x, y = at(self.up(*max(places or r.outline, key=lambda q: min(1.2, *(math.dist(q, b) for b in busy)) - .05 * math.dist(q, middle))))
        taken += [(x, y)] + [add((x, y), (7, g['look'])) for g in self.groups]
        self.sheets[-1]['draw'].append(dict(circle=[float(x), float(y), 3], line=.25, fill=1))
        for g in self.groups:
            d = g['look']
            n = (-d[1], d[0])
            self.path([add((x, y), (5, d)), add((x, y), (2.2, d), (2.2, n)), add((x, y), (2.2, d), (-2.2, n))], line=.1, fill=0)
            self.text(*add((x, y), (7.3, d), (-1.1, (0, 1))), g['name'], 2.2, 'center')


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    d = Floor(sys.argv[1])
    d.draw()
    d.keep(scale=d.scale, step=1, views=[dict(name=g['name'], walls=[p['wall'].id for p in g['pieces']]) for g in d.groups])
    print('Next: plan_walls.py')


if __name__ == '__main__':
    main()
