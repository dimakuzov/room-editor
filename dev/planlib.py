"""Shared code of plan_floor.py, plan_walls.py and plan_list.py: a drawing on A3 sheets in millimetres, kept as a list of lines and texts in plan.json until plan_pdf.py
writes the PDF. make_scripts.py copies what they use into them, as with roomlib.py.

The bridge of the iPhone app draws the same sheets from its own rooms (bridge/plan.py there): what is corrected in one of them belongs into the other too.
"""
import json
import math
import os
import re

from roomlib import half, open_room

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
