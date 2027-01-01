#!/usr/bin/env python3
"""The plan as PDF, 1 of 4: the floor plan to scale, with dimensions.   python3 plan_floor.py work_folder

Draws room.json into work_folder/plan.json. Then run plan_walls.py, plan_list.py and plan_pdf.py.
"""
import math
import sys

from planlib import FIRST, HIGH, MARGIN, PAPER, SCALES, SIDE, STEP, STRIP, WALL, Drawing, add, hull, merge
from roomlib import bounds, half, inside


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
