#!/usr/bin/env python3
"""Draws room.json over the scan.   python3 pictures.py work_folder

Into work_folder/pictures: plan.png, top.png and one wall_N.png per wall, seen from inside. The grid has the coordinates of room.json.
Works without a scan too. The same from eye level: compare.py.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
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


def font(size):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size)
    except TypeError:               # old Pillow
        return ImageFont.load_default()


def label(d, p, text, color=(255, 255, 255, 255)):
    f = font(15)
    b = d.textbbox(p, text, font=f, anchor='mm')
    d.rectangle((b[0] - 3, b[1] - 2, b[2] + 3, b[3] + 2), fill=(0, 0, 0, 170))
    d.text(p, text, fill=color, font=f, anchor='mm')


def spread(a, x, y, color, order, size):
    """Draws points as squares of `size` pixels, the one with the highest order on top."""
    h, w = a.shape[:2]
    k = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    flat, color, order = y[k] * w + x[k], color[k], order[k].astype(np.float32)
    top = np.full(h * w, -np.inf, np.float32)
    np.maximum.at(top, flat, order)
    best = order >= top[flat]
    pixels = np.zeros((h * w, 3), np.uint8)
    pixels[flat[best]] = color[best]
    top, pixels = top.reshape(h, w), pixels.reshape(h, w, 3)
    out, high = pixels.copy(), top.copy()
    for dy in range(size):
        for dx in range(size):
            if dx or dy:
                t = top[:h - dy, :w - dx]
                k = t > high[dy:, dx:]
                high[dy:, dx:][k], out[dy:, dx:][k] = t[k], pixels[:h - dy, :w - dx][k]
    return np.where(np.isfinite(high)[..., None], out, a), high


class Sheet:
    """Orthographic picture with a grid in metres. u to the right, v upwards."""

    def __init__(self, u0, u1, v0, v1, title, scale=None, flip=False):
        self.u0, self.u1, self.v0, self.v1, self.flip, self.title = u0, u1, v0, v1, flip, title      # flip: v grows downwards (plans)
        self.scale = scale or min(260, 1500 / max(u1 - u0, v1 - v0, .1))
        self.w, self.h = int((u1 - u0) * self.scale) + 1, int((v1 - v0) * self.scale) + 1
        self.a = np.full((self.h, self.w, 3), 60, np.uint8)
        self.a[(np.add.outer(np.arange(self.h), np.arange(self.w)) // 6) % 2 == 0] = 48           # nothing was scanned here

    def px(self, u, v):
        return (u - self.u0) * self.scale, ((v - self.v0) if self.flip else (self.v1 - v)) * self.scale

    def splat(self, u, v, color, order, size=2):
        """Points with the highest order end up on top."""
        x, y = self.px(u, v)
        x, y = x.astype(int), y.astype(int)
        self.a[:] = spread(self.a, x, y, color, order, size)[0]

    def finish(self, step=.5):
        """Adds the grid with numbers; returns (image, draw, function from metres to pixels)."""
        from PIL import Image, ImageDraw
        m, top, f = 56, 34, font(15)
        im = Image.new('RGB', (self.w + m + 10, self.h + m + top - 20), 'white')
        im.paste(Image.fromarray(self.a), (m, top))
        d = ImageDraw.Draw(im, 'RGBA')

        def at(u, v):
            x, y = self.px(u, v)
            return m + x, top + y
        for k in range(math.ceil(self.u0 / step - 1e-6), math.floor(self.u1 / step + 1e-6) + 1):
            x = at(k * step, self.v0)[0]
            d.line((x, top, x, top + self.h), fill=(255, 255, 255, 110 if k % 2 == 0 else 45))
            d.text((x, top + self.h + 4), '%.4g' % (k * step), fill='black', font=f, anchor='ma')
        for k in range(math.ceil(self.v0 / step - 1e-6), math.floor(self.v1 / step + 1e-6) + 1):
            y = at(self.u0, k * step)[1]
            d.line((m, y, m + self.w, y), fill=(255, 255, 255, 110 if k % 2 == 0 else 45))
            d.text((m - 6, y), '%.4g' % (k * step), fill='black', font=f, anchor='rm')
        d.text((6, 8), self.title, fill='black', font=font(17))
        return im, d, at


def heat(t):
    """0..1 to a colour scale from blue over green to red."""
    t = np.clip(t, 0, 1)
    return (255 * np.stack([np.clip(1.5 - abs(4 * t - 3), 0, 1), np.clip(1.5 - abs(4 * t - 2), 0, 1), np.clip(1.5 - abs(4 * t - 1), 0, 1)], -1)).astype(np.uint8)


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
