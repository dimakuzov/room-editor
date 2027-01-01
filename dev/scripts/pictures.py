#!/usr/bin/env python3
"""Draws room.json over the scan.   python3 pictures.py work_folder

Into work_folder/pictures: plan.png, top.png and one wall_N.png per wall, seen from inside. The grid has the coordinates of room.json.
Works without a scan too. The same from eye level: compare.py.
"""
import json
import os
import sys

import numpy as np

from roomlib import Sheet, bounds, heat, label, open_room

LINE, OPENING, ITEM = (255, 40, 40, 255), (0, 200, 255, 255), (255, 210, 0, 255)


def dashed(d, p, q, color):
    n = max(1, int(np.hypot(q[0] - p[0], q[1] - p[1]) / 7))
    for i in range(0, n, 2):
        a, b = i / n, min(1, (i + 1) / n)
        d.line((p[0] + (q[0] - p[0]) * a, p[1] + (q[1] - p[1]) * a, p[0] + (q[0] - p[0]) * b, p[1] + (q[1] - p[1]) * b), fill=color, width=2)


def plan(room, points, normals, colors, folder, items):
    p = np.array(room.outline)
    lo, hi = p.min(0) - .4, p.max(0) + .4
    for name, title in (('plan', 'Plan: upright surfaces of the scan, x to the right, z downwards. Blue = low, red = high'), ('top', 'From above, without the ceiling. x to the right, z downwards')):
        s = Sheet(lo[0], hi[0], lo[1], hi[1], title, flip=True)
        if points is not None:
            x, y, z = points.T
            if name == 'plan':
                k = (np.abs(normals[:, 1]) < .3) & (y > .05) & (y < room.height - .05)
                s.splat(x[k], z[k], heat(y[k] / room.height), y[k])
            else:
                k = (y < room.height - .2) & (normals[:, 1] > -.3)
                s.splat(x[k], z[k], colors[k], y[k], 4)
        im, d, at = s.finish()
        for w in room.walls:
            a, b = at(*w.a), at(*w.b)
            d.line((*a, *b), fill=LINE, width=3)
            m = (w.a + w.b) / 2 - w.normal * .2
            label(d, at(*m), w.id[5:] if w.length < .7 else w.id)
            for o in w.openings:
                q = [at(*(w.a + w.dir * u)) for u in o['along']]
                d.line((*q[0], *q[1]), fill=OPENING, width=6)
        for o in room.objects:
            if o.get('enabled', True):
                q = [at(*c) for c in room.corners(o)]
                d.line([*q, q[0]], fill=ITEM, width=2)
                label(d, tuple(np.mean(q, 0)), o['id'])
        for i, t in enumerate(items or []):
            q = [at(x, z) for x, z in ((t['x'][0], t['z'][0]), (t['x'][1], t['z'][0]), (t['x'][1], t['z'][1]), (t['x'][0], t['z'][1]))]
            for a, b in zip(q, q[1:] + q[:1]):
                dashed(d, a, b, (255, 255, 255, 255))
            label(d, tuple(np.mean(q, 0)), 'thing %d' % (i + 1))
        im.save(os.path.join(folder, name + '.png'))


def wall(room, w, points, normals, colors, folder):
    from PIL import Image
    sheets = []
    for kind in ('color', 'depth') if points is not None else ('color',):
        title = '%s from inside, along to the right, height upwards' % w.id if kind == 'color' else 'Distance from the wall: green = on it, red = up to 0.8 m in front of it, blue = behind it'
        s = Sheet(-.2, w.length + .2, -.1, room.height + .1, title, min(240, 1100 / (w.length + .4)))
        if points is not None:
            u, y, out = w.locate(points)
            k = (u > -.2) & (u < w.length + .2) & (out > -.4) & (out < .8) & (normals[:, 0] * w.normal[0] + normals[:, 2] * w.normal[1] > .2)
            s.splat(u[k], y[k], colors[k] if kind == 'color' else heat(.5 + np.where(out[k] > 0, out[k] / 1.6, out[k] / .8)), out[k], 4)
        im, d, at = s.finish()
        d.rectangle((*at(0, room.height), *at(w.length, 0)), outline=LINE, width=2)
        for o in w.openings:
            d.rectangle((*at(o['along'][0], o['top']), *at(o['along'][1], o['bottom'])), outline=OPENING, width=3)
            label(d, at(sum(o['along']) / 2, (o['bottom'] + o['top']) / 2), o['id'], OPENING)
        for o in room.objects:
            if o['anchor'].get('wall') == w.id and o.get('enabled', True):
                lo, hi = bounds(o['parts'])
                a = o['anchor']
                d.rectangle((*at(a['along'] + lo[0], a['height'] + hi[1]), *at(a['along'] + hi[0], a['height'] + lo[1])), outline=ITEM, width=2)
                label(d, at(a['along'], a['height']), o['id'], ITEM)
        sheets.append(im)
    out = Image.new('RGB', (max(i.width for i in sheets), sum(i.height for i in sheets)), 'white')
    y = 0
    for i in sheets:
        out.paste(i, (0, y))
        y += i.height
    out.save(os.path.join(folder, 'wall_%s.png' % w.id[5:]))


def things(room, folder):
    """What draft_room.py has found, as long as nothing is in the room yet."""
    try:
        with open(os.path.join(folder, 'measured.json'), encoding='utf-8') as f:
            return [] if room.objects else json.load(f).get('things', [])
    except (OSError, ValueError):
        return []


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    folder = sys.argv[1]
    room = open_room(os.path.join(folder, 'room.json'))
    file = os.path.join(folder, 'aligned.npz')
    points = normals = colors = None
    if os.path.exists(file):
        with np.load(file) as f:
            points, normals, colors = f['points'], f['normals'].astype(np.float32), f['colors']
    out = os.path.join(folder, 'pictures')
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):
        if f.startswith('wall_') and f.endswith('.png'):
            os.remove(os.path.join(out, f))
    plan(room, points, normals, colors, out, things(room, folder))
    for w in room.walls:
        if w.length > .25:
            wall(room, w, points, normals, colors, out)
    print('Pictures in %s: %s' % (out, ', '.join(sorted(os.listdir(out)))))


if __name__ == '__main__':
    main()
