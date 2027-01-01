#!/usr/bin/env python3
"""Draws the scan and the model side by side from the same places: from above and from eye level.   python3 compare.py work_folder

Writes work_folder/pictures/compare.png. Works without a scan too, then only the model is drawn.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import sys

import numpy as np


def rgb(color):
    return [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]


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


def inside(poly, x, z):
    """Works for arrays too."""
    r = np.zeros(np.shape(x), bool)
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if a[1] != b[1]:
            r ^= ((a[1] > z) != (b[1] > z)) & (x < (b[0] - a[0]) * (z - a[1]) / (b[1] - a[1]) + a[0])
    return r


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


def cells(w):
    """Rectangles (u0, u1, y0, y1) of a wall without its openings."""
    h = [(o['along'][0], o['along'][1], o['bottom'], o['top']) for o in w.openings]
    us, ys = [sorted({0.0, top, *[min(top, max(0.0, v)) for q in h for v in q[k:k + 2]]}) for k, top in ((0, w.length), (2, w.height))]
    return [(a, b, c, d) for a, b in zip(us, us[1:]) for c, d in zip(ys, ys[1:]) if b - a > 1e-6 and d - c > 1e-6
            and not any(q[0] < (a + b) / 2 < q[1] and q[2] < (c + d) / 2 < q[3] for q in h)]


def triangles(poly):
    """Ear clipping of the outline; index triples."""
    k, out = list(range(len(poly))), []
    while len(k) > 3:
        for j in range(len(k)):
            a, b, c = k[j - 1], k[j], k[(j + 1) % len(k)]
            t = [poly[a], poly[b], poly[c]]
            if area(t) > 1e-9 and not any(area([t[m], t[(m + 1) % 3], poly[i]]) >= 0 and area([t[(m + 1) % 3], t[(m + 2) % 3], poly[i]]) >= 0 and area([t[(m + 2) % 3], t[m], poly[i]]) >= 0
                                          for i in k if i not in (a, b, c) for m in (0,)):
                out.append((a, b, c))
                k.pop(j)
                break
        else:
            k.pop(min(range(len(k)), key=lambda j: abs(area([poly[k[j - 1]], poly[k[j]], poly[k[(j + 1) % len(k)]]]))))       # three corners in a line
    return out + [tuple(k)]


def box_faces(size, offset, look):
    out = []
    for k in range(3):
        i, j = (k + 1) % 3, (k + 2) % 3
        for s in (1, -1):
            ring = []
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))[::s]:
                p = list(map(float, offset))
                p[k] += s * size[k] / 2
                p[i] += a * size[i] / 2
                p[j] += b * size[j] / 2
                ring.append(p)
            uv = [(p[2] if k == 0 else p[0], p[2] if k == 1 else p[1]) for p in ring]
            out.append((ring, look, uv))
    return out


def part_faces(p):
    if p['shape'] == 'box':
        return box_faces(p['size'], p['offset'], p)
    k, n, h, r = 'xyz'.index(p.get('axis', 'y')), 24, p['length'] / 2, p['radius']

    def at(t, side):
        q = list(map(float, p['offset']))
        q[k] += side * h
        q[(k + 1) % 3] += r * math.cos(2 * math.pi * t / n)
        q[(k + 2) % 3] += r * math.sin(2 * math.pi * t / n)
        return q
    out = [([at(t, -1), at(t + 1, -1), at(t + 1, 1), at(t, 1)], p, [(0, 0)] * 4) for t in range(n)]
    return out + [([at(t, 1) for t in range(n)], p, [(0, 0)] * n), ([at(t, -1) for t in range(n)][::-1], p, [(0, 0)] * n)]


def opening_parts(o, room):
    """A simple door leaf or window; origin at the lower middle of the opening on the wall."""
    w, h, frame = o['along'][1] - o['along'][0], o['top'] - o['bottom'], o.get('frame', '#F1EFEA')

    def box(sx, sy, sz, x, y, z, color):
        return dict(shape='box', size=[max(.001, sx), max(.001, sy), sz], offset=[x, y, z], color=color)
    if o['kind'] == 'passage':
        return []
    t = min(.05, w / 5)
    parts = [box(t, h, .06, -w / 2 + t / 2, h / 2, -.01, frame), box(t, h, .06, w / 2 - t / 2, h / 2, -.01, frame), box(w - 2 * t, t, .06, 0, h - t / 2, -.01, frame)]
    if o['kind'] == 'door':
        side = -1 if o.get('handle') == 'left' else 1
        return parts + [box(w - 2 * t, h - t, .04, 0, (h - t) / 2, -.02, o.get('color', '#D9CDBB')), box(.12, .02, .04, side * (w / 2 - t - .1), 1.02 - o['bottom'], .02, '#8C8C88')]
    n = max(1, round(w / .9))
    return parts + [box(w - 2 * t, t, .06, 0, t / 2, -.01, frame)] + [box(t, h - 2 * t, .06, -w / 2 + t / 2 + (w - t) * i / n, h / 2, -.01, frame) for i in range(1, n)] \
        + [box(w - 2 * t, h - 2 * t, .01, 0, h / 2, -.03, o.get('color', '#CFE0EA'))]


def scene(room):
    """List of nodes: dict(group, id, name, enabled, origin, x, z, faces=[(points, look, uv in metres)], extras). Faces are counter-clockwise."""
    nodes, s = [], room.d.get('surfaces', {})

    def add(group, name, title, faces, origin=(0, 0, 0), x=(1, 0), z=(0, 1), enabled=True, **extras):
        nodes.append(dict(group=group, id=name, name=title, enabled=enabled, origin=np.array(origin, float), x=np.array(x, float), z=np.array(z, float), faces=faces, extras=extras))
    p, t = room.outline, triangles(room.outline)
    floor, ceiling = s.get('floor', dict(color='#B79F82')), s.get('ceiling', dict(color='#F1EFEA'))
    add('Room', 'floor', 'Floor', [([[p[i][0], 0.0, p[i][1]] for i in k[::-1]], floor, [(p[i][0], -p[i][1]) for i in k[::-1]]) for k in t])
    add('Room', 'ceiling', 'Ceiling', [([[p[i][0], room.height, p[i][1]] for i in k], ceiling, [(p[i][0], p[i][1]) for i in k]) for k in t])
    for w in room.walls:
        look = s.get(w.id, dict(color='#E4E0D8'))
        add('Room', w.id, 'Wall ' + w.id[5:], [([w.at(a, c), w.at(b, c), w.at(b, d), w.at(a, d)], look, [(a, c), (b, c), (b, d), (a, d)]) for a, b, c, d in cells(w)])
        for o in w.openings:
            faces = [f for q in opening_parts(o, room) for f in part_faces(q)]
            if faces:
                add('Doors and windows', o['id'], o.get('name', o['id']), faces, w.at(sum(o['along']) / 2, o['bottom']), w.dir, w.normal, kind=o['kind'])
    for o in room.objects:
        origin, x, z = room.frame(o['anchor'])
        lo, hi = bounds(o['parts'])
        extras = dict(size=[round(float(v), 3) for v in hi - lo], **{k: o[k] for k in ('product', 'note') if o.get(k)})
        add('Built in' if o.get('fixed') else 'Furniture', o['id'], o['name'], [f for q in o['parts'] for f in part_faces(q)], origin, x, z, o.get('enabled', True), **extras)
    return nodes


def to_world(node, points):
    p = np.asarray(points, float)
    o, x, z = node['origin'], node['x'], node['z']
    return np.stack([o[0] + p[:, 0] * x[0] + p[:, 2] * z[0], o[1] + p[:, 1], o[2] + p[:, 0] * x[1] + p[:, 2] * z[1]], 1)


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


class Camera:
    def __init__(self, eye, target, fov, w, h):
        self.eye, f = np.array(eye, float), np.array(target, float) - np.array(eye, float)
        self.f = f / np.linalg.norm(f)
        r = np.cross(self.f, [0, 1, 0])
        self.r = r / np.linalg.norm(r)
        self.u, self.k, self.w, self.h = np.cross(self.r, self.f), h / 2 / math.tan(math.radians(fov) / 2), w, h

    def project(self, p):
        q = p - self.eye
        z = q @ self.f
        s = self.k / np.where(z > 1e-6, z, 1)
        return self.w / 2 + (q @ self.r) * s, self.h / 2 - (q @ self.u) * s, z


def render(room, cam, doll=False):
    """Simple shaded picture of the model. doll: sides that face away from the camera are left out, so one looks into the room from outside."""
    a, depth, images = np.full((cam.h, cam.w, 3), 235, np.uint8), np.full((cam.h, cam.w), np.inf), {}
    for n in scene(room):
        if not n['enabled'] or (doll and n['id'] == 'ceiling'):
            continue
        for points, look, uv in n['faces']:
            p = to_world(n, points)
            c = np.cross(p[1] - p[0], p[2] - p[0])
            normal = c / max(np.linalg.norm(c), 1e-12)
            if (p[0] - cam.eye) @ normal > 0:
                continue
            shade = 1.0 if normal[1] > .7 else .62 if normal[1] < -.7 else .78 + .14 * abs(normal[2])
            color, t = np.array(rgb(look['color'])) * 255, look.get('texture')
            if t and t['image'] not in images:
                from PIL import Image
                images[t['image']] = np.asarray(Image.open(os.path.join(room.folder, t['image'])).convert('RGB'))
            p, uv = clip(p, np.array(uv, float), cam)
            x, y, z = cam.project(p) if len(p) else (None, None, None)
            for i in range(1, len(p) - 1):
                k = [0, i, i + 1]
                fill(a, depth, x[k], y[k], z[k], uv[k], color * shade, images.get(t['image']) if t else None, t and t['size'], shade)
    return a


def clip(p, uv, cam, near=.05):
    """Cuts a face at a plane in front of the camera."""
    z, out = (p - cam.eye) @ cam.f - near, []
    for i in range(len(p)):
        j = (i + 1) % len(p)
        if z[i] >= 0:
            out.append((p[i], uv[i]))
        if (z[i] >= 0) != (z[j] >= 0):
            t = z[i] / (z[i] - z[j])
            out.append((p[i] + (p[j] - p[i]) * t, uv[i] + (uv[j] - uv[i]) * t))
    return (np.array([q[0] for q in out]), np.array([q[1] for q in out])) if len(out) >= 3 else (np.zeros((0, 3)), np.zeros((0, 2)))


def fill(a, depth, x, y, z, uv, color, image, size, shade):
    h, w = depth.shape
    x0, x1, y0, y1 = max(0, math.floor(x.min())), min(w, math.ceil(x.max()) + 1), max(0, math.floor(y.min())), min(h, math.ceil(y.max()) + 1)
    d = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
    if x0 >= x1 or y0 >= y1 or abs(d) < 1e-9:
        return
    px, py = np.meshgrid(np.arange(x0, x1) + .5, np.arange(y0, y1) + .5)
    b0 = ((y[1] - y[2]) * (px - x[2]) + (x[2] - x[1]) * (py - y[2])) / d
    b1 = ((y[2] - y[0]) * (px - x[2]) + (x[0] - x[2]) * (py - y[2])) / d
    b2 = 1 - b0 - b1
    inv = b0 / z[0] + b1 / z[1] + b2 / z[2]
    t = 1 / np.where(inv > 1e-9, inv, 1e-9)
    hit = (b0 >= -1e-4) & (b1 >= -1e-4) & (b2 >= -1e-4) & (t < depth[y0:y1, x0:x1])
    depth[y0:y1, x0:x1][hit] = t[hit]
    if image is not None:
        s, v = [((b0 * uv[0, k] / z[0] + b1 * uv[1, k] / z[1] + b2 * uv[2, k] / z[2]) * t)[hit] / size[k] % 1.0 for k in (0, 1)]
        color = image[np.minimum(image.shape[0] - 1, ((1 - v) * image.shape[0]).astype(int) % image.shape[0]), np.minimum(image.shape[1] - 1, (s * image.shape[1]).astype(int))] * shade
    a[y0:y1, x0:x1][hit] = np.clip(color, 0, 255)


def splat_view(points, normals, colors, cam, doll=False, size=2):
    """The scan from the same camera."""
    a = np.full((cam.h, cam.w, 3), 235, np.uint8)
    keep = ((points - cam.eye) * normals).sum(1) < 0 if doll else np.ones(len(points), bool)
    x, y, z = cam.project(points[keep])
    near = z > .15
    return spread(a, x[near].astype(int), y[near].astype(int), colors[keep][near], -z[near], size)[0]


def cameras(room, w=900, h=640):
    """(name, camera, doll) for the usual pictures: from above and outside, and from two corners."""
    p = np.array(room.outline)
    lo, hi = p.min(0), p.max(0)
    c, s = (lo + hi) / 2, float(max(hi - lo))
    out = [('from above', Camera([c[0] + .35 * s, room.height + 1.25 * s, c[1] + .95 * s], [c[0], 0.3, c[1]], 45, w, h), True)]
    seen = []
    for q in p:                 # corners from which one sees far
        d = c - q
        e = q + d / max(np.hypot(*d), 1e-9) * .45
        if inside(room.outline, e[0], e[1]):
            seen.append((float(np.hypot(*d)), e))
    seen.sort(key=lambda v: -v[0])
    for i, (_, e) in enumerate(seen[:1] + [v for v in seen[1:] if np.hypot(*(v[1] - seen[0][1])) > .5 * s][:1]):
        out.append(('inside %d' % (i + 1), Camera([e[0], 1.6, e[1]], [c[0] + (c[0] - e[0]) * .4, .95, c[1] + (c[1] - e[1]) * .4], 75, w, h), False))
    return out


def compare(room, points, normals, colors, folder):
    from PIL import Image, ImageDraw
    rows = []
    for name, cam, doll in cameras(room):
        row = [('model, ' + name, render(room, cam, doll))]
        if points is not None:
            k = np.arange(len(points)) if not doll else np.nonzero(points[:, 1] < room.height - .15)[0]
            row.insert(0, ('scan, ' + name, splat_view(points[k], normals[k], colors[k], cam, doll, 3)))
        rows.append(row)
    w, h = rows[0][0][1].shape[1], rows[0][0][1].shape[0]
    im = Image.new('RGB', (w * len(rows[0]), h * len(rows)))
    d = ImageDraw.Draw(im, 'RGBA')
    for j, row in enumerate(rows):
        for i, (name, a) in enumerate(row):
            im.paste(Image.fromarray(a), (i * w, j * h))
            label(d, (i * w + 110, j * h + 18), name)
    im.save(os.path.join(folder, 'compare.png'))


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
    compare(room, points, normals, colors, out)
    print('Written: ' + os.path.join(out, 'compare.png'))


if __name__ == '__main__':
    main()
