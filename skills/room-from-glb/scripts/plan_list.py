#!/usr/bin/env python3
"""The plan as PDF, 3 of 4: the numbered list of the things, and title, notes and scale on every sheet.   python3 plan_list.py work_folder

Completes work_folder/plan.json of plan_floor.py and plan_walls.py. Then run plan_pdf.py.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import re
import sys
import time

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


def mm(metres):
    """A size of the room, rounded to 10 mm."""
    return round(metres * 100) * 10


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


NOTES = ('Dimensions come from a phone scan, in millimetres, the room rounded to 10. They can be off by some centimetres: check them on site before you order or build.',
         'Wall thickness was not measured, walls are drawn 150 mm thick by convention. How doors and windows open was not measured either.')


class Lists(Drawing):
    def view_of(self, wall):
        return next((v['name'] for v in self.groups if wall.id in v['walls']), '')

    def lists(self):
        """The column on the right, and sheets of its own when it is full."""
        (w, h), r = PAPER, self.room
        x, y, size = w - MARGIN - SIDE + 4, h - MARGIN - 7, area(r.outline)
        self.text(x, y, 'Room', 2.8)
        facts = ['Area %.1f m²' % size, 'Height %d' % mm(r.height), 'Perimeter %.1f m, volume %.1f m³' % (sum(w.length for w in r.walls), size * r.height)]
        for kind in ('door', 'passage', 'window'):
            facts += ['%s %s, %d wide, %d high%s' % (kind.capitalize(), self.view_of(w), mm(o['along'][1] - o['along'][0]), mm(o['top'] - o['bottom']), ', sill at %d' % mm(o['bottom']) if kind == 'window' else '')
                      for w in r.walls for o in w.openings if o['kind'] == kind]
        for t in facts[:14]:
            y -= 4.6
            self.text(x, y, t, 2.1, width=SIDE - 8)
        y -= 9
        rows, column = list(self.items), 3
        while rows:
            self.table(x, y, rows)
            if rows and column == 3:
                self.sheet('List of things', None)
            column = column % 3 + 1
            x, y = MARGIN + 6 + (column - 1) * (SIDE + 26), h - MARGIN - 7

    def table(self, x, y, rows):
        self.text(x, y, 'Things in the room', 2.8)
        y -= 5.5
        for c, t in ((0, 'No.'), (8, 'Name'), (54, 'W × D × H'), (84, 'Bottom')):
            self.text(x + c, y, t, 1.8, color=.3)
        y -= 1.5
        self.line((x, y), (x + SIDE - 8, y))
        while rows and y - 4.6 > MARGIN + STRIP + 4:
            n, o = rows.pop(0)
            lo, hi = bounds(o['parts'])
            y -= 4.4
            self.text(x, y, n, 2)
            self.text(x + 8, y, o['name'], 2, width=44, other=o['id'])
            self.text(x + 54, y, '%d × %d × %d' % tuple(round((hi[k] - lo[k]) * 1000) for k in (0, 2, 1)), 2)
            if o['anchor']['to'] != 'floor':
                wall = self.room.by_id.get(o['anchor'].get('wall'))
                self.text(x + 84, y, '%d%s' % (round((self.room.frame(o['anchor'])[0][1] + lo[1]) * 1000), ', ' + self.view_of(wall) if wall else ''), 2)
            self.line((x, y - 1.3), (x + SIDE - 8, y - 1.3), line=.06, color=.6)

    def strips(self):
        """Title, notes and scale on every sheet, now that their number is known."""
        every, top, right = self.sheets, MARGIN + STRIP, PAPER[0] - MARGIN
        x = right - 120
        for n, s in enumerate(every, 1):
            self.sheets = [s]
            self.line((MARGIN, top), (right, top), line=.35)
            self.line((x, MARGIN), (x, top), line=.35)
            self.text(x + 4, top - 7, self.room.d.get('name', 'Room'), 3.4, width=112, other='Room')
            self.text(x + 4, top - 12.5, s['name'], 2.4)
            self.text(x + 4, top - 17.2, '%s   Sheet %d of %d   Made with Room Editor' % (time.strftime('%d.%m.%Y'), n, len(every)), 1.9, color=.3)
            for i, t in enumerate(NOTES):
                self.text(MARGIN + 4, top - 5 - 4 * i, t, 1.75, color=.15)
            if s['scale']:
                self.bar(MARGIN + 4, MARGIN + 3.2, s['scale'])
        self.sheets = every

    def bar(self, x, y, scale):
        """Scale bar, 1 m per field with the first one divided."""
        k = 1000 / scale
        n = max(1, min(5, int(90 / k)))
        for a, b, dark in [(i * k / 5, (i + 1) * k / 5, i % 2 == 0) for i in range(5)] + [(i * k, (i + 1) * k, i % 2 == 0) for i in range(1, n)]:
            self.path([(x + a, y), (x + b, y), (x + b, y + 1.4), (x + a, y + 1.4)], line=.13, fill=0 if dark else 1)
        for i in range(n + 1):
            self.text(x + i * k, y + 2.1, i, 1.7, 'center')
        self.text(x + n * k + 3, y, 'm      1:%d on A3, print at 100 %%' % scale, 1.9)


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    d = Lists(sys.argv[1])
    old = d.last(2, 'plan_floor.py and plan_walls.py')
    d.groups, d.sheets = old['views'], old['sheets'][:1]
    d.lists()
    d.sheets += old['sheets'][1:]
    d.strips()
    d.keep(**dict(old, step=3))
    print('Next: plan_pdf.py')


if __name__ == '__main__':
    main()
