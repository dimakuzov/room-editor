#!/usr/bin/env python3
"""The plan as PDF, 2 of 4: sections with the elevations of all walls.   python3 plan_walls.py work_folder

Adds them to work_folder/plan.json of plan_floor.py. Then run plan_list.py and plan_pdf.py.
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


class Walls(Drawing):
    def draw(self, least, views):
        """least: scale of the floor plan; the elevations are not bigger than it. views: of plan_floor.py, walls that look the same way."""
        (w, h), left, right = PAPER, 26, 34
        x, y, row, sheet = None, None, 0, None
        for g in map(dict, views):
            pieces = [self.room.by_id[i] for i in g['walls']]
            g.update(dir=pieces[0].dir, normal=pieces[0].normal)
            g['pieces'] = [dict(wall=q, u=sorted(float(e @ g['dir']) for e in (q.a, q.b))) for q in pieces]
            u0, u1 = min(p['u'][0] for p in g['pieces']), max(p['u'][1] for p in g['pieces'])
            scale = next((s for s in SCALES if s >= max(50, least) and (u1 - u0) * 1000 / s + left + right <= w - 2 * MARGIN), SCALES[-1])
            k = 1000 / scale
            wide, high = (u1 - u0) * k + left + right, self.room.height * k + 2 * WALL * k + 48
            if x is not None and x + wide > w - MARGIN:
                x, y, row = MARGIN, y - row, 0
            if x is None or y - high < MARGIN + STRIP or scale != sheet:
                sheet = scale
                self.sheet('Sections with wall elevations 1:%d' % scale, scale)
                x, y, row = MARGIN, h - MARGIN - 1, 0
            self.elevation(g, u0, u1, k, x + left, y - 25 - WALL * k - self.room.height * k)
            x, row = x + wide, max(row, high)

    def elevation(self, g, u0, u1, k, x, y):
        """(x, y): lower left corner of the wall on paper."""
        high, band, length = self.room.height, WALL * k, (u1 - u0) * k

        def at(u, v):
            return x + (u - u0) * k, y + v * k

        def rectangle(a, b, c, d, **more):
            self.path([at(a, b), at(c, b), at(c, d), at(a, d)], **more)
        # Cut floor, ceiling and the walls at both ends. At an outer corner of the room there is no wall to cut.
        ends = []
        for i, sign in ((0, -1), (1, 1)):
            piece = (min if i == 0 else max)(g['pieces'], key=lambda q: q['u'][i])
            w = piece['wall']
            s = (w.a if i == 0 else w.b) + sign * .08 * w.dir + .08 * w.normal
            ends.append(0 if inside(self.room.outline, *s) else WALL)
        for a, b, c, d in ((u0 - ends[0], -WALL, u1 + ends[1], 0), (u0 - ends[0], high, u1 + ends[1], high + WALL), (u0 - ends[0], 0, u0, high), (u1, 0, u1 + ends[1], high)):
            if c > a:
                rectangle(a, b, c, d, line=0, fill=.78)
        rectangle(u0, 0, u1, high, line=.5, fill=1)
        breaks, holes, levels = [], [], [0, high]
        for q in g['pieces']:
            rectangle(q['u'][0], 0, q['u'][1], high, line=.13, color=.3)
            breaks += q['u']
            for o in q['wall'].openings:
                s = sorted(float((q['wall'].a + q['wall'].dir * min(q['wall'].length, max(0, u))) @ g['dir']) for u in o['along'])
                holes += s
                levels += [o['bottom'], o['top']]
                self.opening(rectangle, at, o, s)
        hung = self.things(g, at, u0, u1)
        rectangle(u0, 0, u1, high, line=.5)
        turns = merge(breaks)
        for i, c in enumerate(([turns + holes] if holes else []) + ([turns] if len(turns) > 2 else []) + [[u0, u1]]):
            self.chain((x, y), (1, 0), (0, -1), [m - u0 for m in c], k, band + FIRST - 1 + (STEP - .5) * i, band)
        for i, c in enumerate(([levels] if len(merge(levels)) > 2 else []) + [[0, high]]):
            self.chain((x, y), (0, 1), (-1, 0), c, k, ends[0] * k + FIRST - 1 + STEP * i, ends[0] * k)
        if hung:
            self.chain((x, y + high * k), (1, 0), (0, 1), [0, u1 - u0] + [m - u0 for s in hung for m in s[:2]], k, band + FIRST - 1, band, 5)
            self.chain((x + length, y), (0, 1), (1, 0), [0, high] + [v for s in hung for v in s[2:]], k, ends[1] * k + FIRST - 1, ends[1] * k, 5)
        self.text(x, y + high * k + band + (15 if hung else 4), 'View %s' % g['name'], 3.2)
        for v, text in ((0, '±0.000'), (high, '+%.3f' % round(high, 2))):           # marks of the height: a small triangle on the level
            a, b = x + length + ends[1] * k + (13 if hung else 6), y + v * k
            self.path([(a, b), (a - 1.3, b + 1.8), (a + 1.3, b + 1.8)], line=.18)
            self.line((a - 3, b), (a + 13, b), line=.13)
            self.text(a + 2, b + .7, text, 2.1)

    def opening(self, rectangle, at, o, s):
        low, top, f = o['bottom'], o['top'], min(.06, (s[1] - s[0]) / 6)
        rectangle(s[0], low, s[1], top, line=.3, fill=1)
        if o['kind'] == 'window':
            rectangle(s[0] + f, low + f, s[1] - f, top - f, line=.13)
            for a in (.42, .5, .58):               # glass
                u, v, r = s[0] + (s[1] - s[0]) * a, (low + top) / 2, min(s[1] - s[0], top - low) * .12
                self.line(at(u - r, v - r), at(u + r, v + r), line=.09, color=.4)
        elif o['kind'] == 'door':
            self.path([at(s[0] + f, low), at(s[0] + f, top - f), at(s[1] - f, top - f), at(s[1] - f, low)], close=False, line=.13)
        else:
            self.line(at(s[0], low), at(s[1], top), line=.09, color=.4, dash=(2, 1.5))
            self.line(at(s[0], top), at(s[1], low), line=.09, color=.4, dash=(2, 1.5))

    def things(self, g, at, u0, u1):
        """Draws what hangs on or stands at these walls. Returns (left, right, bottom, top) of the hanging things."""
        shapes, hung, tags, taken = [], [], [], []
        walls = [q['wall'] for q in g['pieces']]
        for n, o in self.items:
            p = self.room.frame(o['anchor'])[0]
            parts = [[(float(c[0] * g['dir'][0] + c[2] * g['dir'][1]), float(c[1]), c) for c in self.world(o, part)] for part in o['parts']]
            u, v = [c[0] for q in parts for c in q], [c[1] for q in parts for c in q]
            if o['anchor']['to'] == 'wall':
                if not any(w.id == o['anchor']['wall'] for w in walls):
                    continue
                hung.append((max(u0, min(u)), min(u1, max(u)), min(v), max(v)))
            elif not any(abs(min((c[2][0] - w.a[0]) * w.normal[0] + (c[2][2] - w.a[1]) * w.normal[1] for q in parts for c in q)) < NEAR
                         and -.05 < (p[0] - w.a[0]) * w.dir[0] + (p[2] - w.a[1]) * w.dir[1] < w.length + .05 for w in walls):
                continue
            shapes += [(float(max(c[2][0] * g['normal'][0] + c[2][2] * g['normal'][1] for c in q)), hull([at(*c[:2]) for c in q])) for q in parts]
            tags.append((n, at((min(u) + max(u)) / 2, (min(v) + max(v)) / 2)))
        for _, points in sorted(shapes, key=lambda s: s[0]):
            self.path(points, line=.13, color=.1, fill=1, miter=False)
        for n, q in tags:
            self.tag(*self.free_place(q, taken), n)
        return hung


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    d = Walls(sys.argv[1])
    old = d.last(1, 'plan_floor.py')
    d.draw(old['scale'], old['views'])
    d.sheets = old['sheets'] + d.sheets
    d.keep(**dict(old, step=2))
    print('Next: plan_list.py')


if __name__ == '__main__':
    main()
