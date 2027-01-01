#!/usr/bin/env python3
"""Step 3, and after every change of room.json: finds mistakes and compares it with the scan, in numbers.   python3 check.py work_folder

Works without a scan too, then only the model is checked. After it draw: pictures.py and compare.py.
"""
import os
import sys

import numpy as np

from roomlib import area, bounds, load_room, warnings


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
