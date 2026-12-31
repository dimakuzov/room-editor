#!/usr/bin/env python3
"""Step 2, and after every change: compares room.json with the scan and draws both.   python3 check.py work_folder

Pictures in work_folder/pictures: plan.png, top.png, one wall_N.png per wall (seen from inside, in the coordinates of room.json)
and compare.png (the scan and the model from the same places). Works without a scan too, then only the model is drawn.
"""
import os
import sys

import numpy as np

import roomlib as R

LINE, OPENING, ITEM = (255, 40, 40, 255), (0, 200, 255, 255), (255, 210, 0, 255)


def dashed(d, p, q, color):
    n = max(1, int(np.hypot(q[0] - p[0], q[1] - p[1]) / 7))
    for i in range(0, n, 2):
        a, b = i / n, min(1, (i + 1) / n)
        d.line((p[0] + (q[0] - p[0]) * a, p[1] + (q[1] - p[1]) * a, p[0] + (q[0] - p[0]) * b, p[1] + (q[1] - p[1]) * b), fill=color, width=2)


def label(d, p, text, color=(255, 255, 255, 255)):
    f = R.font(15)
    b = d.textbbox(p, text, font=f, anchor='mm')
    d.rectangle((b[0] - 3, b[1] - 2, b[2] + 3, b[3] + 2), fill=(0, 0, 0, 170))
    d.text(p, text, fill=color, font=f, anchor='mm')


def plan(room, points, normals, colors, folder, items):
    p = np.array(room.outline)
    lo, hi = p.min(0) - .4, p.max(0) + .4
    for name, title in (('plan', 'Plan: upright surfaces of the scan, x to the right, z downwards. Blue = low, red = high'), ('top', 'From above, without the ceiling. x to the right, z downwards')):
        s = R.Sheet(lo[0], hi[0], lo[1], hi[1], title, flip=True)
        if points is not None:
            x, y, z = points.T
            if name == 'plan':
                k = (np.abs(normals[:, 1]) < .3) & (y > .05) & (y < room.height - .05)
                s.splat(x[k], z[k], R.heat(y[k] / room.height), y[k])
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
        s = R.Sheet(-.2, w.length + .2, -.1, room.height + .1, title, min(240, 1100 / (w.length + .4)))
        if points is not None:
            u, y, out = w.locate(points)
            k = (u > -.2) & (u < w.length + .2) & (out > -.4) & (out < .8) & (normals[:, 0] * w.normal[0] + normals[:, 2] * w.normal[1] > .2)
            s.splat(u[k], y[k], colors[k] if kind == 'color' else R.heat(.5 + np.where(out[k] > 0, out[k] / 1.6, out[k] / .8)), out[k], 4)
        im, d, at = s.finish()
        d.rectangle((*at(0, room.height), *at(w.length, 0)), outline=LINE, width=2)
        for o in w.openings:
            d.rectangle((*at(o['along'][0], o['top']), *at(o['along'][1], o['bottom'])), outline=OPENING, width=3)
            label(d, at(sum(o['along']) / 2, (o['bottom'] + o['top']) / 2), o['id'], OPENING)
        for o in room.objects:
            if o['anchor'].get('wall') == w.id and o.get('enabled', True):
                lo, hi = R.bounds(o['parts'])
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


def compare(room, points, normals, colors, folder):
    from PIL import Image, ImageDraw
    rows = []
    for name, cam, doll in R.cameras(room):
        row = [('model, ' + name, R.render(room, cam, doll))]
        if points is not None:
            k = np.arange(len(points)) if not doll else np.nonzero(points[:, 1] < room.height - .15)[0]
            row.insert(0, ('scan, ' + name, R.splat_view(points[k], normals[k], colors[k], cam, doll, 3)))
        rows.append(row)
    w, h = rows[0][0][1].shape[1], rows[0][0][1].shape[0]
    im = Image.new('RGB', (w * len(rows[0]), h * len(rows)))
    d = ImageDraw.Draw(im, 'RGBA')
    for j, row in enumerate(rows):
        for i, (name, a) in enumerate(row):
            im.paste(Image.fromarray(a), (i * w, j * h))
            label(d, (i * w + 110, j * h + 18), name)
    im.save(os.path.join(folder, 'compare.png'))


def pictures(room, points, normals, colors, folder, items=None):
    out = os.path.join(folder, 'pictures')
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):
        if f.startswith('wall_') and f.endswith('.png'):
            os.remove(os.path.join(out, f))
    plan(room, points, normals, colors, out, items)
    for w in room.walls:
        if w.length > .25:
            wall(room, w, points, normals, colors, out)
    compare(room, points, normals, colors, out)
    print('Pictures in %s: %s' % (out, ', '.join(sorted(os.listdir(out)))))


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
        lo, hi = R.bounds(o['parts'])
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
    room = R.load_room(os.path.join(folder, 'room.json'))
    file = os.path.join(folder, 'aligned.npz')
    points = normals = colors = None
    if os.path.exists(file):
        with np.load(file) as f:
            points, normals, colors = f['points'], f['normals'].astype(np.float32), f['colors']
        agreement(room, points, normals)
    for w in R.warnings(room):
        print('WARNING: ' + w)
    print('%d corners, %.1f m2, %d openings, %d things (%d switched off)' % (len(room.outline), R.area(room.outline), len(room.d.get('openings', [])), len(room.objects), sum(not o.get('enabled', True) for o in room.objects)))
    pictures(room, points, normals, colors, folder)


if __name__ == '__main__':
    main()
