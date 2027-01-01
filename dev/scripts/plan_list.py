#!/usr/bin/env python3
"""The plan as PDF, 3 of 4: the numbered list of the things, and title, notes and scale on every sheet.   python3 plan_list.py work_folder

Completes work_folder/plan.json of plan_floor.py and plan_walls.py. Then run plan_pdf.py.
"""
import sys
import time

from planlib import MARGIN, PAPER, SIDE, STRIP, Drawing, mm
from roomlib import area, bounds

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
