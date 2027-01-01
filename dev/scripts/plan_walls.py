#!/usr/bin/env python3
"""The plan as PDF, 2 of 4: sections with the elevations of all walls.   python3 plan_walls.py work_folder

Adds them to work_folder/plan.json of plan_floor.py. Then run plan_list.py and plan_pdf.py.
"""
import sys

from planlib import FIRST, MARGIN, NEAR, PAPER, SCALES, STEP, STRIP, WALL, Drawing, hull, merge
from roomlib import inside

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
