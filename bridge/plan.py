"""Floor plan and elevations of a room as a vector PDF to scale, from the same numbers as everything else. No Blender, no assistant.

Sheets are A3 across. Sheet 1: the plan with chains of dimensions and a list of the things in the room. Then one elevation per
direction, with everything that hangs on or stands at the walls. Numbers are in millimetres. Walls have no thickness in a scan,
they are drawn 150 mm thick and the sheet says so.
"""
import json
import logging
import math
import os
import re
import secrets
import time

import geometry
from objects import write_atomic
from pdf import Pdf

SHEET, MARGIN, STRIP, SIDE = (420, 297), 10, 20, 104            # mm: size, frame, strip with title and notes, column with the list
SCALES = (25, 50, 100, 200)
WALL, NEAR, HIGH = 0.15, 0.35, 1.4           # metres: drawn thickness; furniture this near to a wall is on its elevation; above this it is dashed on the plan
STEP, FIRST = 7, 7                           # mm between chains of dimensions, and from the wall to the first one
NOTES = ('Dimensions come from a phone scan, in millimetres, the room rounded to 10. They can be off by some centimetres: check them on site before you order or build.',
         'Wall thickness was not measured, walls are drawn 150 mm thick by convention. How doors and windows open was not measured either.')
BY = 'Room Viewer'
log = logging.getLogger('bridge')


def add(p, *steps):
    """p + factor * vector + ..."""
    x, y = p
    for factor, v in steps:
        x, y = x + factor * v[0], y + factor * v[1]
    return x, y


def merge(values, near=0.012):
    """Sorted, without values that are almost the same."""
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > near:
            out.append(v)
    return out


def hull(points):
    p = sorted(set((round(x, 5), round(y, 5)) for x, y in points))
    if len(p) < 3:
        return p

    def half(points):
        h = []
        for q in points:
            while len(h) > 1 and (h[-1][0] - h[-2][0]) * (q[1] - h[-2][1]) - (h[-1][1] - h[-2][1]) * (q[0] - h[-2][0]) <= 0:
                h.pop()
            h.append(q)
        return h[:-1]
    return half(p) + half(p[::-1])


def corners(part):
    """Points in the frame of the object whose outline is the outline of the part."""
    c, h = part['offset'], geometry.part_half(part)
    if part['shape'] == 'box':
        return [[c[k] + s[k] * h[k] for k in range(3)] for s in [(a, b, d) for a in (-1, 1) for b in (-1, 1) for d in (-1, 1)]]
    k = 'xyz'.index(part.get('axis', 'y'))
    i, j = (k + 1) % 3, (k + 2) % 3
    out = []
    for n in range(24):
        for s in (-1, 1):
            p = list(c)
            p[k] += s * h[k]
            p[i] += part['radius'] * math.cos(math.pi * n / 12)
            p[j] += part['radius'] * math.sin(math.pi * n / 12)
            out.append(p)
    return out


class Drawing:
    def __init__(self, title, room, objects, trims, doors, day):
        self.title, self.room, self.trims, self.day = title, room, trims, day
        self.pdf = Pdf('%s, plan' % title)
        order = sorted(objects, key=lambda o: (o['anchor']['to'] == 'wall', re.sub(r'\d+', lambda m: m.group().zfill(6), o['name'].lower()), o['id']))
        self.items = [(n, o) for n, o in enumerate(order, 1)]
        # The longest wall is drawn level.
        p = room.interior
        a, b = max(zip(p, p[1:] + p[:1]), key=lambda e: math.dist(*e))
        turn = math.atan2(b[1] - a[1], b[0] - a[0])
        turn -= round(turn / (math.pi / 2)) * math.pi / 2
        self.cos, self.sin = (math.cos(turn), math.sin(turn)) if abs(turn) > math.radians(0.3) else (1.0, 0.0)
        self.outline = [self.up(*q) for q in p]
        if self.signed(self.outline) < 0:           # counter-clockwise on paper
            self.outline.reverse()
        self.groups = self.views()
        self.sheets = []                            # titles, the number of sheets is known only at the end

    def up(self, x, z):
        """Plan coordinates in metres: seen from above, with y upwards on the paper."""
        return x * self.cos + z * self.sin, x * self.sin - z * self.cos

    @staticmethod
    def signed(p):
        return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])) / 2

    # --- signs ---

    def chain(self, base, d, n, marks, k, offset, start=0.0, step=10):
        """One chain of dimensions. `base`: paper point of mark 0; d along, n away from the drawing; marks in metres; k: mm of paper per metre.
        `start`: where the thin lines begin, in mm away from the base. Positions are rounded, not lengths: so the parts always add up to the whole."""
        marks = merge(marks)
        if len(marks) < 2:
            return
        p, size = self.pdf, 2.3
        r = d if d[0] > 0.01 or abs(d[0]) <= 0.01 and d[1] > 0 else (-d[0], -d[1])          # numbers are read from below or from the right
        up = (-r[1], r[0])
        places = [add(base, (m * k, d), (offset, n)) for m in marks]
        p.line(add(places[0], (-1.5, d)), add(places[-1], (1.5, d)), line=0.13)
        for m, q in zip(marks, places):
            p.line(add(base, (m * k, d), (start + 1, n)), add(q, (1.5, n)), line=0.09, color=0.35)
            t = ((r[0] + up[0]) * 0.75, (r[1] + up[1]) * 0.75)
            p.line(add(q, (-1, t)), add(q, (1, t)), line=0.35)
        rounded, small = [int((m - marks[0]) * 1000 / step + 0.5) * step for m in marks], 0
        for i in range(len(marks) - 1):
            text = str(rounded[i + 1] - rounded[i])
            middle = add(places[i], (0.5, (places[i + 1][0] - places[i][0], places[i + 1][1] - places[i][1])))
            if p.text_width(text, size) + 1.2 < math.dist(places[i], places[i + 1]):
                p.text(*add(middle, (0.7, up)), text, size, 'center', r)
                small = 0
            else:               # no room between the ticks: in turns below and above the line
                p.text(*add(middle, (-size - 0.7 if small % 2 == 0 else size + 1.4, up)), text, size * 0.85, 'center', r, back=True)
                small += 1

    def tag(self, x, y, text):
        self.pdf.circle(x, y, 2.4, line=0.2, fill=1.0)
        self.pdf.text(x, y - 0.95, str(text), 1.9, 'center')

    def free_place(self, wanted, taken, k=5.2):
        """The nearest place where a tag covers no other one."""
        for r in (0, 5.5, 8, 11):
            for i in range(1 if r == 0 else 8):
                q = (wanted[0] + r * math.cos(math.pi * i / 4), wanted[1] + r * math.sin(math.pi * i / 4))
                if all(math.dist(q, t) > k for t in taken):
                    taken.append(q)
                    return q
        taken.append(wanted)
        return wanted

    def level(self, x, y, text):
        """Height mark: a small triangle on the level."""
        p = self.pdf
        p.path([(x, y), (x - 1.3, y + 1.8), (x + 1.3, y + 1.8)], line=0.18)
        p.line((x - 3, y), (x + 13, y), line=0.13)
        p.text(x + 2, y + 0.7, text, 2.1)

    def sheet(self, name):
        p, (w, h) = self.pdf, SHEET
        p.page(w, h)
        self.sheets.append(name)
        p.path([(MARGIN, MARGIN), (w - MARGIN, MARGIN), (w - MARGIN, h - MARGIN), (MARGIN, h - MARGIN)], line=0.5)

    def strips(self):
        """Title, notes and scale on every sheet, when their number is known."""
        p, (w, _) = self.pdf, SHEET
        pages = p.pages
        for n, (name, page) in enumerate(zip(self.sheets, pages[:]), 1):
            p.pages = [page]
            top, right = MARGIN + STRIP, w - MARGIN
            p.line((MARGIN, top), (right, top), line=0.35)
            x = right - 120
            p.line((x, MARGIN), (x, top), line=0.35)
            p.text(x + 4, top - 7, self.fit(self.title, 3.4, 112), 3.4)
            p.text(x + 4, top - 12.5, name[0], 2.4)
            p.text(x + 4, top - 17.2, '%s   Sheet %d of %d   Made with %s' % (self.day, n, len(self.sheets), BY), 1.9, color=0.3)
            for i, t in enumerate(NOTES):
                p.text(MARGIN + 4, top - 5 - 4 * i, t, 1.75, color=0.15)
            self.bar(MARGIN + 4, MARGIN + 3.2, name[1])
        p.pages = pages

    def bar(self, x, y, scale):
        """Scale bar, 1 m per field with the first one divided."""
        if not scale:
            return
        p, k = self.pdf, 1000 / scale
        n = max(1, min(5, int(90 / k)))
        for i in range(5):
            p.path([(x + i * k / 5, y), (x + (i + 1) * k / 5, y), (x + (i + 1) * k / 5, y + 1.4), (x + i * k / 5, y + 1.4)], line=0.13, fill=0.0 if i % 2 == 0 else 1.0)
        for i in range(1, n):
            p.path([(x + i * k, y), (x + (i + 1) * k, y), (x + (i + 1) * k, y + 1.4), (x + i * k, y + 1.4)], line=0.13, fill=1.0 if i % 2 else 0.0)
        for i in range(n + 1):
            p.text(x + i * k, y + 2.1, str(i), 1.7, 'center')
        p.text(x + n * k + 3, y, 'm      1:%d on A3, print at 100 %%' % scale, 1.9)

    def fit(self, text, size, width):
        text = ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())
        while text and self.pdf.text_width(text, size) > width:
            text = text[:-2] + '…' if len(text) > 2 else ''
        return text

    # --- plan ---

    def floor_plan(self):
        p, (w, h) = self.pdf, SHEET
        xs, ys = [q[0] for q in self.outline], [q[1] for q in self.outline]
        size = max(xs) - min(xs), max(ys) - min(ys)
        area = w - 2 * MARGIN - SIDE, h - 2 * MARGIN - STRIP

        slanted = any(self.slanted(a, b) for a, b in zip(self.outline, self.outline[1:] + self.outline[:1]))

        def edge(s):            # wall and three chains around the drawing
            return WALL * 1000 / s + FIRST + (3 if slanted else 2) * STEP + 3
        scale = next((s for s in SCALES if all(size[k] * 1000 / s + 2 * edge(s) <= area[k] for k in (0, 1))), SCALES[-1])
        k = 1000 / scale
        self.scale = scale
        self.sheet(('Floor plan 1:%d' % scale, scale))
        ox = MARGIN + area[0] / 2 - (max(xs) + min(xs)) / 2 * k
        oy = MARGIN + STRIP + area[1] / 2 - (max(ys) + min(ys)) / 2 * k

        def at(q):
            return ox + q[0] * k, oy + q[1] * k
        p.line((w - MARGIN - SIDE, MARGIN + STRIP), (w - MARGIN - SIDE, h - MARGIN), line=0.35)
        line, band = [at(q) for q in self.outline], WALL * k
        p.path(line, line=2 * band + 0.5)
        p.path(line, line=2 * band - 0.2, color=0.78)
        p.path(line, line=0.5, fill=1.0)
        self.built_in(at, k)
        self.plan_objects(at)
        for wall in self.room.mountable:
            for o in wall.openings:
                self.plan_opening(wall, o, at, band)
        self.plan_chains(at, k, (min(xs), min(ys), max(xs), max(ys)), band)
        taken = []
        self.view_mark(at, taken)
        for n, o in self.items:
            (x, _, z), ax, az = geometry.object_frame(self.room, o['anchor'])
            lo, hi = geometry.bounds(o['parts'])
            u, v = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
            if o['anchor']['to'] == 'wall':
                v = max(v, hi[2] + 4 / k)               # beside a thin thing, not on it
            self.tag(*self.free_place(at(self.up(x + ax[0] * u + az[0] * v, z + ax[1] * u + az[1] * v)), taken), n)
        self.lists()

    def built_in(self, at, k):
        built = [w for w in self.room.walls.values() if not w.mount]
        for w in built:
            a, b = at(self.up(*w.a)), at(self.up(*w.b))
            self.pdf.line(a, b, line=0.3)
            # One label per block: on its longest side.
            if w.length * k > 25 and not any(o.length > w.length and min(math.dist(p, q) for p in (w.a, w.b) for q in (o.a, o.b)) < 0.05 for o in built):
                n = self.up(w.a[0] - w.normal[0], w.a[1] - w.normal[1])
                o = self.up(*w.a)
                middle = add(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), (3.5, (n[0] - o[0], n[1] - o[1])))
                d = ((b[0] - a[0]) / math.dist(a, b), (b[1] - a[1]) / math.dist(a, b))
                d = d if d[0] > 0.01 or abs(d[0]) <= 0.01 and d[1] > 0 else (-d[0], -d[1])
                self.pdf.text(*add(middle, (-0.9, (-d[1], d[0]))), 'built-in, %d high' % (round(w.top * 100) * 10), 1.9, 'center', d, color=0.3)

    def plan_objects(self, at):
        shapes = []
        for _, o in self.items:
            (x, y, z), ax, az = geometry.object_frame(self.room, o['anchor'])
            lo, _ = geometry.bounds(o['parts'])
            high = y + lo[1] > HIGH
            for part in o['parts']:
                points = [at(self.up(x + ax[0] * c[0] + az[0] * c[2], z + ax[1] * c[0] + az[1] * c[2])) for c in corners(part)]
                shapes.append((high, y + part['offset'][1] + geometry.part_half(part)[1], hull(points)))
        for high, _, points in sorted(shapes, key=lambda s: s[:2]):
            self.pdf.path(points, line=0.13, color=0.35 if high else 0.1, fill=None if high else 1.0, dash=(1.2, 0.8) if high else None, miter=False)

    def plan_opening(self, w, o, at, band):
        kind, u0, u1 = o[0], max(0, o[1]), min(w.length, o[2])
        a, b = (at(self.up(*(w.point(u, 0)[0], w.point(u, 0)[2]))) for u in (u0, u1))
        length = math.dist(a, b)
        if length < 0.1:
            return
        d = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        inner, outer = self.up(*w.a), self.up(w.a[0] - w.normal[0], w.a[1] - w.normal[1])
        n = (outer[0] - inner[0], outer[1] - inner[1])

        def q(u, v):
            return add(a, (u, d), (v, n))
        p = self.pdf
        p.path([q(0, -0.4), q(length, -0.4), q(length, band + 0.4), q(0, band + 0.4)], line=0, fill=1.0)
        for u in (0, length):
            p.line(q(u, -0.25), q(u, band + 0.25), line=0.5)
        if kind == 'window':
            for v in (0, band):
                p.line(q(0, v), q(length, v), line=0.18)
            for v in (0.42, 0.58):
                p.line(q(0, v * band), q(length, v * band), line=0.18)
        elif o[5] in self.passages:
            for v in (0, band):
                p.line(q(0, v), q(length, v), line=0.13, dash=(1.5, 1))
        else:
            p.path([q(0, 0.35 * band), q(length, 0.35 * band), q(length, 0.65 * band), q(0, 0.65 * band)], line=0.18, fill=1.0)

    passages = ()

    def plan_chains(self, at, k, box, band):
        """Chains on the four sides: openings and corners, corners, everything. Slanted walls get their own beside them."""
        x0, y0, x1, y1 = box
        edges = list(zip(self.outline, self.outline[1:] + self.outline[:1]))
        openings = []               # (ends on paper in metres, outward direction)
        for w in self.room.mountable:
            i, j = self.up(*w.a), self.up(w.a[0] - w.normal[0], w.a[1] - w.normal[1])
            for o in w.openings:
                openings.append(([self.up(w.point(u, 0)[0], w.point(u, 0)[2]) for u in (max(0, o[1]), min(w.length, o[2]))], (j[0] - i[0], j[1] - i[1])))
        # Beside the slanted walls first: the straight chains go around these.
        reach = []
        for a, b in edges:
            if not self.slanted(a, b):
                continue
            l = math.dist(a, b)
            d = ((b[0] - a[0]) / l, (b[1] - a[1]) / l)
            n = (d[1], -d[0])
            holes = [(e[0] - a[0]) * d[0] + (e[1] - a[1]) * d[1] for ends, out in openings if out[0] * n[0] + out[1] * n[1] > 0.999 and abs((ends[0][0] - a[0]) * n[0] + (ends[0][1] - a[1]) * n[1]) < 0.1 for e in ends]
            if holes:
                self.chain(at(a), d, n, [0, l] + holes, k, band + FIRST, band)
            last = band + FIRST + (STEP if holes else 0)
            self.chain(at(a), d, n, [0, l], k, last, band)
            reach += [add(at(q), (last + 4, n)) for q in (a, b)]
        for side, corner in (((0, -1), (x0, y0)), ((0, 1), (x0, y1)), ((-1, 0), (x0, y0)), ((1, 0), (x1, y0))):
            axis = 0 if side[0] == 0 else 1
            d, low, high = ((1, 0), x0, x1) if axis == 0 else ((0, 1), y0, y1)
            turns, holes = [low, high], []
            for a, b in edges:
                l = math.dist(a, b)
                if l > 1e-6 and ((b[1] - a[1]) * side[0] - (b[0] - a[0]) * side[1]) / l > 0.999:
                    turns += [a[axis], b[axis]]
            for ends, out in openings:
                if out[0] * side[0] + out[1] * side[1] > 0.999:
                    holes += [e[axis] for e in ends]
            chains = [merge(turns + holes)] if holes else []
            if len(merge(turns)) > 2:
                chains.append(merge(turns))
            chains.append([low, high])
            c0 = at(corner)
            first = max([band + FIRST] + [(q[0] - c0[0]) * side[0] + (q[1] - c0[1]) * side[1] + 2 for q in reach])
            for i, c in enumerate(chains):
                self.chain(c0, d, side, [m - low for m in c], k, first + STEP * i, band)

    @staticmethod
    def slanted(a, b):
        l = math.dist(a, b)
        return l > 0.05 and min(abs(a[0] - b[0]), abs(a[1] - b[1])) > 0.045 * l

    def view_mark(self, at, taken):
        """Where the elevations look at, in the emptiest place of the floor."""
        r, best = self.room, None
        things = []
        for _, o in self.items:
            if o['anchor']['to'] == 'floor':
                (x, _, z), ax, az = geometry.object_frame(r, o['anchor'])
                lo, hi = geometry.bounds(o['parts'])
                things += [(x + ax[0] * a + az[0] * b, z + ax[1] * a + az[1] * b) for a in (lo[0], 0, hi[0]) for b in (lo[2], 0, hi[2])]
        xs, zs = [p[0] for p in r.floor], [p[1] for p in r.floor]
        middle = ((min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2)
        for i in range(1, 24):
            for j in range(1, 24):
                x, z = min(xs) + (max(xs) - min(xs)) * i / 24, min(zs) + (max(zs) - min(zs)) * j / 24
                if not geometry.inside(r.floor, x, z, 0.1):
                    continue
                near = min([1.2] + [math.dist((x, z), t) for t in things] + [abs(w.out(x, z)) for w in r.walls.values() if -0.1 < w.along(x, z) < w.length + 0.1])
                near -= 0.05 * math.dist((x, z), middle)
                if best is None or near > best[0]:
                    best = (near, x, z)
        x, y = at(self.up(best[1], best[2])) if best else at(self.outline[0])
        taken += [(x, y)] + [(x + 7 * g['look'][0], y + 7 * g['look'][1]) for g in self.groups]
        self.pdf.circle(x, y, 3, line=0.25, fill=1.0)
        for g in self.groups:
            d = g['look']
            n = (-d[1], d[0])
            self.pdf.path([add((x, y), (5, d)), add((x, y), (2.2, d), (2.2, n)), add((x, y), (2.2, d), (-2.2, n))], line=0.1, fill=0.0)
            self.pdf.text(*add((x, y), (7.3, d), (-1.1, (0, 1))), g['name'], 2.2, 'center')

    # --- the column on the right ---

    def lists(self):
        p, (w, h), r = self.pdf, SHEET, self.room
        x, y = w - MARGIN - SIDE + 4, h - MARGIN - 7
        inner, floor = abs(self.signed(self.outline)), abs(self.signed([tuple(q) for q in r.floor]))
        around = sum(math.dist(a, b) for a, b in zip(self.outline, self.outline[1:] + self.outline[:1]))
        p.text(x, y, 'Room', 2.8)
        facts = ['Area %.1f m²%s' % (inner, ', of it %.1f m² free floor' % floor if inner - floor > 0.1 else ''), 'Height %d' % (round(r.height * 100) * 10), 'Perimeter %.1f m, volume %.1f m³' % (around, inner * r.height)]
        for word, kind in (('Door', 'door'), ('Window', 'window')):
            for wall in r.mountable:
                for o in wall.openings:
                    if o[0] == kind:
                        name = 'Passage' if o[5] in self.passages else word
                        facts.append('%s %s, %d wide, %d high%s' % (name, self.view_of(wall), round((o[2] - o[1]) * 100) * 10, round((o[4] - o[3]) * 100) * 10, ', sill at %d' % (round(o[3] * 100) * 10) if kind == 'window' else ''))
        for t in facts[:14]:
            y -= 4.6
            p.text(x, y, self.fit(t, 2.1, SIDE - 8), 2.1)
        y -= 9
        rows, column = list(self.items), 3
        while rows:
            self.table(x, y, rows, MARGIN + STRIP + 4)
            if rows and column == 3:            # further columns on sheets of their own
                self.sheet(('List of things', None))
            column = column % 3 + 1
            x, y = MARGIN + 6 + (column - 1) * (SIDE + 26), h - MARGIN - 7

    def view_of(self, wall):
        g = next((g for g in self.groups if any(p['wall'] is wall for p in g['pieces'])), None)
        return g['name'] if g else ''

    def table(self, x, y, rows, bottom):
        p = self.pdf
        columns = ((0, 'No.'), (8, 'Name'), (54, 'W × D × H'), (84, 'Bottom'))
        p.text(x, y, 'Things in the room', 2.8)
        y -= 5.5
        for c, t in columns:
            p.text(x + c, y, t, 1.8, color=0.3)
        y -= 1.5
        p.line((x, y), (x + SIDE - 8, y), line=0.18)
        while rows and y - 4.6 > bottom:
            n, o = rows.pop(0)
            lo, hi = geometry.bounds(o['parts'])
            y -= 4.4
            p.text(x, y, str(n), 2.0)
            p.text(x + 8, y, self.fit(o['name'], 2.0, 44), 2.0)
            p.text(x + 54, y, '%d × %d × %d' % tuple(round((hi[k] - lo[k]) * 1000) for k in (0, 2, 1)), 2.0)
            if o['anchor']['to'] == 'wall':
                p.text(x + 84, y, '%d, %s' % (round((o['anchor']['height'] + lo[1]) * 1000), self.view_of(self.room.walls[o['anchor']['wall']])), 2.0)
            p.line((x, y - 1.3), (x + SIDE - 8, y - 1.3), line=0.06, color=0.6)

    # --- elevations ---

    def views(self):
        """Walls that look the same way are drawn together as long as they do not hide each other."""
        pieces = []
        for w in self.room.walls.values():
            pieces += [dict(wall=w, face=f) for f in [w] + w.strips]
        groups = []
        for p in sorted(pieces, key=lambda p: -p['face'].length):
            f = p['face']
            for g in groups:
                if f.normal[0] * g['normal'][0] + f.normal[1] * g['normal'][1] > 0.999:
                    u = sorted(q[0] * g['dir'][0] + q[1] * g['dir'][1] for q in (f.a, f.b))
                    if all(min(u[1], q['u'][1]) - max(u[0], q['u'][0]) < 0.05 or min(f.top, q['face'].top) - max(f.bottom, q['face'].bottom) < 0.05 for q in g['pieces']):
                        g['pieces'].append(dict(p, u=u))
                        break
            else:
                u = sorted(q[0] * f.dir[0] + q[1] * f.dir[1] for q in (f.a, f.b))
                groups.append(dict(normal=f.normal, dir=f.dir, pieces=[dict(p, u=u)]))
        groups = [g for g in groups if max(p['u'][1] - p['u'][0] for p in g['pieces']) > 0.3] or groups
        for g in groups:
            a, b = self.up(0, 0), self.up(-g['normal'][0], -g['normal'][1])
            g['look'] = (b[0] - a[0], b[1] - a[1])
        # A looks up on the plan, then clockwise.
        groups.sort(key=lambda g: (round(math.atan2(g['look'][0], g['look'][1]) % (2 * math.pi), 2) % 6.28, -g['pieces'][0]['u'][1]))
        for i, g in enumerate(groups):
            g['name'] = chr(65 + i) if i < 26 else 'A%d' % (i - 25)
        return groups

    def elevations(self):
        (w, h), left, right = SHEET, 26, 34
        x, y, row = None, None, 0
        for g in self.groups:
            u0, u1 = min(p['u'][0] for p in g['pieces']), max(p['u'][1] for p in g['pieces'])
            scale = next((s for s in SCALES if s >= max(50, self.scale) and (u1 - u0) * 1000 / s + left + right <= w - 2 * MARGIN), SCALES[-1])
            k = 1000 / scale
            wide, high = (u1 - u0) * k + left + right, self.room.height * k + 2 * WALL * k + 48
            if x is not None and x + wide > w - MARGIN:
                x, y = MARGIN, y - row
                row = 0
            if x is None or y - high < MARGIN + STRIP or scale != sheet:
                sheet = scale
                self.sheet(('Sections with wall elevations 1:%d' % scale, scale))
                x, y, row = MARGIN, h - MARGIN - 1, 0
            self.elevation(g, u0, u1, k, x + left, y - 25 - WALL * k - self.room.height * k, scale)
            x, row = x + wide, max(row, high)

    def elevation(self, g, u0, u1, k, x, y, scale):
        """(x, y): lower left corner of the wall on paper."""
        p, high, band = self.pdf, self.room.height, WALL * k

        def at(u, v):
            return x + (u - u0) * k, y + v * k
        length = (u1 - u0) * k

        def rectangle(a, b, c, d, **more):
            p.path([at(a, b), at(c, b), at(c, d), at(a, d)], **more)
        # Cut floor, ceiling and the walls at both ends. At an outer corner of the room there is no wall to cut.
        ends = []
        for u, sign in ((u0, -1), (u1, 1)):
            face = min(g['pieces'], key=lambda q: abs(q['u'][0 if sign < 0 else 1] - u))['face']
            q = min((face.a, face.b), key=lambda q: abs(q[0] * g['dir'][0] + q[1] * g['dir'][1] - u))
            s = [q[i] + sign * 0.08 * g['dir'][i] + 0.08 * g['normal'][i] for i in (0, 1)]
            ends.append(0 if geometry.inside(self.room.interior, s[0], s[1], 0.01) else band)
        a, b = x - ends[0], x + length + ends[1]
        for v0, v1 in ((y - band, y), (y + high * k, y + high * k + band)):
            p.path([(a, v0), (b, v0), (b, v1), (a, v1)], line=0, fill=0.78)
        for v0, v1, e in ((x - ends[0], x, ends[0]), (x + length, x + length + ends[1], ends[1])):
            if e:
                p.path([(v0, y), (v1, y), (v1, y + high * k), (v0, y + high * k)], line=0, fill=0.78)
        rectangle(u0, 0, u1, high, line=0.5, fill=1.0)
        for q in g['pieces']:
            rectangle(q['u'][0], q['face'].bottom, q['u'][1], q['face'].top, line=0.13, color=0.3)
            t = self.trims.get(q['wall'].id) or {}
            for name, v in (('cornice', lambda t: high - t['height']), ('baseboard', lambda t: t['height'])):
                if t.get(name) and q['face'].bottom - 0.01 <= v(t[name]) <= q['face'].top + 0.01:
                    p.line(at(q['u'][0], v(t[name])), at(q['u'][1], v(t[name])), line=0.13, color=0.3)
        breaks, holes, levels = [q for x_ in g['pieces'] for q in x_['u']], [], [0, high]
        levels += [v for q in g['pieces'] for v in (q['face'].bottom, q['face'].top)]
        for q in g['pieces']:
            if q['face'] is not q['wall']:
                continue
            for o in q['wall'].openings:
                s = sorted(q['wall'].point(u, 0)[0] * g['dir'][0] + q['wall'].point(u, 0)[2] * g['dir'][1] for u in (max(0, o[1]), min(q['wall'].length, o[2])))
                holes += s
                levels += [o[3], o[4]]
                self.opening(rectangle, p, at, o, s, k)
        hung = self.elevation_objects(g, at, u0, u1)
        p.path([at(u0, 0), at(u1, 0), at(u1, high), at(u0, high)], line=0.5)
        turns = merge(breaks)
        chains = ([turns + holes] if holes else []) + ([turns] if len(turns) > 2 else []) + [[u0, u1]]
        for i, c in enumerate(chains):
            self.chain((x, y), (1, 0), (0, -1), [m - u0 for m in c], k, band + FIRST - 1 + (STEP - 0.5) * i, band)
        levels = merge(levels)
        for i, c in enumerate(([levels] if len(levels) > 2 else []) + [[0, high]]):
            self.chain((x, y), (0, 1), (-1, 0), c, k, ends[0] + FIRST - 1 + STEP * i, ends[0])
        if hung:
            self.chain((x, y + high * k), (1, 0), (0, 1), [0, u1 - u0] + [m - u0 for s in hung for m in s[:2]], k, band + FIRST - 1, band, 5)
            self.chain((x + length, y), (0, 1), (1, 0), [0, high] + [v for s in hung for v in s[2:]], k, ends[1] + FIRST - 1, ends[1], 5)
        p.text(x, y + high * k + band + (15 if hung else 4), 'View %s' % g['name'], 3.2)
        mark = x + length + ends[1] + (13 if hung else 6)
        self.level(mark, y, '±0.000')
        self.level(mark, y + high * k, '+%.3f' % (round(high, 2)))

    def opening(self, rectangle, p, at, o, s, k):
        rectangle(s[0], o[3], s[1], o[4], line=0.3, fill=1.0)
        if o[0] == 'window':
            f = min(0.06, (s[1] - s[0]) / 6)
            rectangle(s[0] + f, o[3] + f, s[1] - f, o[4] - f, line=0.13)
            for a in (0.42, 0.5, 0.58):               # glass
                u, v, r = s[0] + (s[1] - s[0]) * a, (o[3] + o[4]) / 2, min(s[1] - s[0], o[4] - o[3]) * 0.12
                p.line(at(u - r, v - r), at(u + r, v + r), line=0.09, color=0.4)
        elif o[5] not in self.passages:
            f = min(0.06, (s[1] - s[0]) / 6)
            p.path([at(s[0] + f, o[3]), at(s[0] + f, o[4] - f), at(s[1] - f, o[4] - f), at(s[1] - f, o[3])], close=False, line=0.13)
        else:
            p.line(at(s[0], o[3]), at(s[1], o[4]), line=0.09, color=0.4, dash=(2, 1.5))
            p.line(at(s[0], o[4]), at(s[1], o[3]), line=0.09, color=0.4, dash=(2, 1.5))

    def elevation_objects(self, g, at, u0, u1):
        """Draws what hangs on or stands at these walls. Returns (left, right, bottom, top) of the hanging things."""
        shapes, hung, tags = [], [], []
        walls = [q['wall'] for q in g['pieces'] if q['face'] is q['wall']]
        for n, o in self.items:
            (x, y, z), ax, az = geometry.object_frame(self.room, o['anchor'])
            on_wall = o['anchor']['to'] == 'wall'

            def world(c):
                return x + ax[0] * c[0] + az[0] * c[2], y + c[1], z + ax[1] * c[0] + az[1] * c[2]
            points = [world(c) for part in o['parts'] for c in corners(part)]
            u = [q[0] * g['dir'][0] + q[2] * g['dir'][1] for q in points]
            v = [q[1] for q in points]
            if on_wall:
                if not any(w.id == o['anchor']['wall'] for w in walls):
                    continue
                hung.append((max(u0, min(u)), min(u1, max(u)), min(v), max(v)))
            else:
                near = [f for f in (q['face'] for q in g['pieces']) if abs(min(f.out(q[0], q[2]) for q in points)) < NEAR
                        and f.bottom < 0.1 and f.along(x, z) > -0.05 and f.along(x, z) < f.length + 0.05]
                if not near:
                    continue
            for part in o['parts']:
                q = [world(c) for c in corners(part)]
                away = max(c[0] * g['normal'][0] + c[2] * g['normal'][1] for c in q)
                shapes.append((bool(o.get('covers')), away, hull([at(c[0] * g['dir'][0] + c[2] * g['dir'][1], c[1]) for c in q])))
            tags.append((n, at((min(u) + max(u)) / 2, (min(v) + max(v)) / 2)))
        for covers, _, points in sorted(shapes, key=lambda s: s[:2]):
            self.pdf.path(points, line=0.13, color=0.35 if covers else 0.1, fill=None if covers else 1.0, dash=(1.2, 0.8) if covers else None, miter=False)
        taken = []
        for n, q in tags:
            self.tag(*self.free_place(q, taken), n)
        return hung

    def make(self):
        self.floor_plan()
        self.elevations()
        self.strips()
        return self.pdf.save()


def draw(space):
    """The PDF of a room as bytes."""
    d = Drawing(space.meta.get('title') or space.id, space.room, list(space.store.objects.values()), space.store.trims, space.store.doors, time.strftime('%d.%m.%Y'))
    d.passages = [x['id'] for x in space.data['doors'] if x.get('open')]
    return d.make()


def save(space):
    """Draws the plan into the gallery of the room and returns the name of the file."""
    started, name = time.time(), '%s_%s.pdf' % (time.strftime('%Y%m%d_%H%M%S'), secrets.token_hex(2))
    data = draw(space)
    folder = os.path.join(space.path, 'renders')
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, name)
    write_atomic(path[:-4] + '.json', json.dumps(dict(by=BY)))
    with open(path + '.tmp', 'wb') as f:
        f.write(data)
    os.replace(path + '.tmp', path)
    log.info('PLAN of "%s": %d objects, %d KB in %.1f s, %s', space.id, len(space.store.objects), len(data) // 1024, time.time() - started, name)
    return name
