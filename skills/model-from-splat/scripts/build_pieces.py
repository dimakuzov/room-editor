#!/usr/bin/env python3
"""Builds the clean architecture from "pieces" of job.json.   build_pieces.py WORK

Each piece: {"name": "Wall_west", "kind": "wall", "group": "Architecture", ...}. The same name twice = one object. A number may be the name of a plane
or [name, offset]; "+0.05" style sums do not exist. Kinds:
  wall     "at": plane, "u": [a, b], "v": [c, d]; u and v are the two other axes in the order x, y, z (floor and ceiling too).
           "holes": [{"u": [..], "v": [..], "deep": 0.1, "closed": "Door_1"}]: deep makes the sides of the opening, closed a leaf at the back of it.
           If "at" is a number, give "axis" and "side" (1 = the room lies at bigger values).
  box      "x": [..], "y": [..], "z": [..], "skip": ["z0", "z1"]: sides that touch something are left out (x0, x1, y0, y1, z0, z1)
  prism    "axis": "z", "points": [[..], ..] on the two other axes, "from", "to"; "open": true makes only the strip, without lids and last side (barrel vault, bent wall); "inward": true shows its inner side, "smooth": true rounds it
  tube     "points": [[x, y, z], ..], "radius": r
  lathe    "centre": [x, y], "profile": [[radius, z], ..] from bottom to top, "angles": [0, 360], "steps": 48 (columns, domes, apses); "inward": true for a dome from inside
  sweep    "path": [[x, y], ..] on the plan, the room on its left, "profile": [[out, z], ..], "closed": true (cornices, skirtings); corners are mitred
Writes WORK/mesh/architecture.npz and prints distances to the scan: median above 2 cm or a big p95 means look there.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import os
import sys

import numpy as np

AXES = {'x': 0, 'y': 1, 'z': 2}
OTHER = {0: (1, 2), 1: (0, 2), 2: (0, 1)}


def read_job(work):
    with open(os.path.join(work, 'job.json'), encoding='utf-8') as f:
        return json.load(f)


def part(work, *names):
    path = os.path.join(work, *names)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def face_normals(v, f):
    """Unit normals and areas."""
    c = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    a = np.linalg.norm(c, axis=1)
    return c / np.maximum(a, 1e-20)[:, None], a / 2


def ray_scene(v, f):
    """A mesh to measure against with open3d."""
    import open3d as o3d
    s = o3d.t.geometry.RaycastingScene()
    s.add_triangles(o3d.core.Tensor(np.array(v, np.float32)), o3d.core.Tensor(np.array(f, np.uint32)))
    return s


def nearest(scan, p):
    """Distance, nearest point and normal there, in pieces that fit into the memory."""
    import open3d as o3d
    q, n = [], []
    for i in range(0, len(p), 2_000_000):
        r = scan.compute_closest_points(o3d.core.Tensor(np.array(p[i:i + 2_000_000], np.float32)))
        q.append(r['points'].numpy())
        n.append(r['primitive_normals'].numpy())
    q, n = np.concatenate(q), np.concatenate(n)
    return np.linalg.norm(q - p, axis=1), q, n


class Builder:
    def __init__(self, planes):
        self.planes, self.v, self.f, self.uv, self.own, self.chart, self.smooth, self.names, self.count, self.charts = planes, [], [], [], [], [], [], [], 0, 0

    def value(self, x):
        if isinstance(x, (int, float)):
            return float(x)
        name, more = (x, 0) if isinstance(x, str) else x
        if name not in self.planes:
            raise SystemExit('There is no plane "%s" in job.json.' % name)
        return float(self.planes[name].get('at', self.planes[name]['near'])) + more

    def pair(self, x):
        a, b = self.value(x[0]), self.value(x[1])
        if a >= b:
            raise SystemExit('%s is not from small to big: %.3f, %.3f' % (x, a, b))
        return a, b

    def add(self, name, group, v, faces, uv, smooth=False):
        """One flat or unrolled patch. faces: polygons or triangles, already turned to the outside."""
        if name not in [n for n, _ in self.names]:
            self.names.append((name, group))
        number = [n for n, _ in self.names].index(name)
        uv = np.asarray(uv, float)
        for q in faces:
            for i in range(1, len(q) - 1):
                t = [q[0], q[i], q[i + 1]]
                self.f.append([self.count + k for k in t])
                self.uv.append(uv[t])
                self.own.append(number)
                self.chart.append(self.charts)
                self.smooth.append(smooth)
        self.v.append(np.asarray(v, float))
        self.count += len(v)
        self.charts += 1

    def flat(self, name, group, v, faces, uv, normal):
        v, out = np.asarray(v, float), []
        for q in faces:
            s = sum(np.cross(v[q[i]] - v[q[0]], v[q[i + 1]] - v[q[0]]) for i in range(1, len(q) - 1))
            out.append(q if s @ np.asarray(normal, float) > 0 else q[::-1])
        self.add(name, group, v, out, uv)

    def rect(self, name, group, axis, at, side, u, v, holes=()):
        """A rectangle with rectangular holes, as few squares as the holes allow."""
        us = sorted({*u, *[float(np.clip(x, *u)) for h in holes for x in h[:2]]})
        vs = sorted({*v, *[float(np.clip(x, *v)) for h in holes for x in h[2:]]})
        points, index, faces = [], {}, []

        def point(i, j):
            if (i, j) not in index:
                p = [0., 0., 0.]
                p[axis], p[OTHER[axis][0]], p[OTHER[axis][1]] = at, us[i], vs[j]
                index[i, j] = len(points)
                points.append(p)
            return index[i, j]
        for i in range(len(us) - 1):
            for j in range(len(vs) - 1):
                a, b = (us[i] + us[i + 1]) / 2, (vs[j] + vs[j + 1]) / 2
                if not any(h[0] < a < h[1] and h[2] < b < h[3] for h in holes):
                    faces.append([point(i, j), point(i + 1, j), point(i + 1, j + 1), point(i, j + 1)])
        if faces:
            normal = np.zeros(3)
            normal[axis] = side
            self.flat(name, group, points, faces, np.array(points)[:, OTHER[axis]], normal)

    def wall(self, q):
        plane = self.planes.get(q['at'] if isinstance(q['at'], str) else q['at'][0]) if not isinstance(q['at'], (int, float)) else q
        axis, side, at = AXES[plane['axis']], plane['side'], self.value(q['at'])
        u, v, holes = self.pair(q['u']), self.pair(q['v']), []
        ia, ib = OTHER[axis]
        for h in q.get('holes', []):
            hu, hv = self.pair(h['u']), self.pair(h['v'])
            holes.append((*hu, *hv))
            deep = h.get('deep', 0)
            if deep:
                back = at - side * deep
                for fixed, at2, s, along, edge in ((ia, hu[0], 1, hv, u[0]), (ia, hu[1], -1, hv, u[1]), (ib, hv[0], 1, hu, v[0]), (ib, hv[1], -1, hu, v[1])):
                    if fixed == ib and s == 1 and abs(at2 - edge) < .005 and not h.get('sill'):
                        continue                # a door stands on the floor
                    r = {axis: tuple(sorted((at, back))), (ib if fixed == ia else ia): along}
                    self.rect(q['name'], q['group'], fixed, at2, s, *(r[i] for i in OTHER[fixed]))
                if h.get('closed'):
                    self.rect(h['closed'], q['group'], axis, back, side, hu, hv)
        self.rect(q['name'], q['group'], axis, at, side, u, v, holes)

    def box(self, q):
        r = [self.pair(q[a]) for a in 'xyz']
        for axis in range(3):
            for end in (0, 1):
                if 'xyz'[axis] + str(end) not in q.get('skip', []):
                    self.rect(q['name'], q['group'], axis, r[axis][end], 2 * end - 1, *(r[i] for i in OTHER[axis]))

    def prism(self, q):
        axis = AXES[q['axis']]
        ia, ib = OTHER[axis]
        p, lo, hi = np.array([[self.value(x) for x in k] for k in q['points']]), *self.pair([q['from'], q['to']])
        n, is_open = len(p), q.get('open', False)
        area = .5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
        if area < 0:
            p = p[::-1]
        long = np.r_[0, np.cumsum(np.linalg.norm(np.roll(p, -1, 0) - p, axis=1))]
        turn = -1 if q.get('inward') else 1

        def point(a, h):
            r = np.zeros(3)
            r[ia], r[ib], r[axis] = a[0], a[1], h
            return r
        sides = [(i, p[i], p[(i + 1) % n]) for i in range(n - 1 if is_open else n)]
        smooth = q.get('smooth', False)
        if smooth:
            v = [point(x, h) for _, a, b in sides for x in (a, b) for h in (lo, hi)]
            uv = [[long[i + t], h] for i, _, _ in sides for t in (0, 1) for h in (lo, hi)]
            faces = [[4 * i, 4 * i + 2, 4 * i + 3, 4 * i + 1] for i in range(len(sides))]
            e = sides[0][2] - sides[0][1]
            w = np.cross(np.subtract(v[2], v[0]), np.subtract(v[3], v[0])) @ point((e[1], -e[0]), 0) * turn
            self.add(q['name'], q['group'], v, faces if w > 0 else [f[::-1] for f in faces], uv, True)
        else:
            for i, a, b in sides:
                e = b - a
                self.flat(q['name'], q['group'], [point(a, lo), point(b, lo), point(b, hi), point(a, hi)], [[0, 1, 2, 3]], [[long[i], lo], [long[i + 1], lo], [long[i + 1], hi], [long[i], hi]], point((e[1], -e[0]), 0) * turn)
        if not is_open:
            for h, s in ((lo, -1), (hi, 1)):
                self.flat(q['name'], q['group'], [point(a, h) for a in p], ears(p), p, point((0, 0), s) * turn)

    def strip(self, q, rings, lengths, across, outward, closed=False):
        """A skin over rings of points, smooth. outward: a direction at the first square that shows outside."""
        m, k = rings.shape[:2]
        uv = np.stack(np.broadcast_arrays(np.asarray(lengths)[:, None], np.asarray(across)[None]), -1).reshape(-1, 2)
        faces = [[i * k + j, (i + 1) * k + j, (i + 1) * k + j + 1, i * k + j + 1] for i in range(m - 1) for j in range(k - 1)]
        n, a = face_normals(rings.reshape(-1, 3), np.array([t for f in faces for t in (f[:3], [f[0], f[2], f[3]])]))
        middle = rings.reshape(-1, 3)[[f[0] for f in faces]]
        s = sum((n[2 * i] + n[2 * i + 1]) @ outward(middle[i]) * (a[2 * i] + a[2 * i + 1]) for i in range(len(faces)))
        faces = [f for f in faces if np.ptp(rings.reshape(-1, 3)[f], 0).max() > 1e-6]
        self.add(q['name'], q['group'], rings.reshape(-1, 3), faces if s > 0 else [f[::-1] for f in faces], uv, True)

    def tube(self, q):
        p, r, n = np.array(q['points'], float), q['radius'], q.get('steps', 16)
        for a, b in zip(p[:-1], p[1:]):
            d = (b - a) / np.linalg.norm(b - a)
            e = np.cross(d, [0, 0, 1.] if abs(d[2]) < .9 else [1., 0, 0])
            e /= np.linalg.norm(e)
            w = np.linspace(0, 2 * np.pi, n + 1)
            ring = r * (np.cos(w)[:, None] * e + np.sin(w)[:, None] * np.cross(d, e))
            self.strip(q, np.stack([a + ring, b + ring], 1), w * r, [0, np.linalg.norm(b - a)], lambda x, a=a, d=d: (x - a) - (x - a) @ d * d)

    def lathe(self, q):
        c, p, (a0, a1) = np.array(q['centre'], float), np.array(q['profile'], float), q.get('angles', (0, 360))
        w = np.radians(np.linspace(a0, a1, q.get('steps', 48) + 1))
        rings = np.stack([np.stack([c[0] + r * np.cos(w), c[1] + r * np.sin(w), np.full(len(w), z)], 1) for r, z in p], 1)
        long = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
        t = -1 if q.get('inward') else 1
        self.strip(q, rings, w * p[:, 0].max(), long, lambda x: t * np.r_[x[:2] - c, 0])

    def sweep(self, q):
        p, r, closed = np.array([[self.value(x) for x in k] for k in q['path']]), np.array([[self.value(x) for x in k] for k in q['profile']]), q.get('closed', False)
        d = np.diff(np.concatenate([p, p[:1]]) if closed else p, axis=0)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        left = np.stack([-d[:, 1], d[:, 0]], 1)
        long = np.r_[0, np.cumsum(np.linalg.norm(np.diff(r, axis=0), axis=1))]
        corner = []
        for i in range(len(p)):
            a = left[i - 1] if i or closed else left[0]
            b = left[i] if i < len(left) else left[-1]
            corner.append((a + b) / max(1 + a @ b, .2))            # the mitre
        for i in range(len(d)):
            j, rings = (i + 1) % len(p), []
            for k in (i, j):
                rings.append(np.concatenate([p[k] + r[:, :1] * corner[k], r[:, 1:]], 1))
            for s in range(len(r) - 1):
                e, n = r[s + 1] - r[s], np.zeros(3)
                n[:2], n[2] = left[i] * e[1], -e[0]
                self.flat(q['name'], q['group'], [rings[0][s], rings[1][s], rings[1][s + 1], rings[0][s + 1]], [[0, 1, 2, 3]], [[0, long[s]], [np.linalg.norm(p[j] - p[i]), long[s]], [np.linalg.norm(p[j] - p[i]), long[s + 1]], [0, long[s + 1]]], n)


def ears(p):
    """Cuts a simple polygon, counter-clockwise, into triangles, the best shaped first."""
    left, out = list(range(len(p))), []
    turn = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    while len(left) > 3:
        best = None
        for k in range(len(left)):
            a, b, c = left[k - 1], left[k], left[(k + 1) % len(left)]
            s = turn(p[a], p[b], p[c])
            if s <= 1e-12 or any(turn(p[a], p[b], p[t]) >= -1e-12 and turn(p[b], p[c], p[t]) >= -1e-12 and turn(p[c], p[a], p[t]) >= -1e-12 for t in left if t not in (a, b, c)):
                continue
            s /= max(np.sum((p[a] - p[b]) ** 2), np.sum((p[b] - p[c]) ** 2), np.sum((p[c] - p[a]) ** 2))
            if best is None or s > best[0]:
                best = s, k, [a, b, c]
        if best is None:
            raise SystemExit('A prism has points that cross each other.')
        out.append(best[2])
        left.pop(best[1])
    return out + [left]


def compare(work, v, f, own, names):
    """Distance of every object from the scan, only where the scan has a surface in the same direction within 12 cm."""
    path = part(work, 'mesh', 'coarse.npz')
    if not os.path.exists(path):
        return
    with np.load(path) as z:
        scan = ray_scene(z['v'], z['f'])
    n, a = face_normals(v, f)
    rng = np.random.default_rng(0)
    print('object                     m2  on the scan  median  p95 mm')
    for i, (name, _) in enumerate(names):
        k = np.flatnonzero(own == i)
        t = rng.choice(k, 3000, p=a[k] / a[k].sum())
        r = rng.random((3000, 2))
        r = np.where(r.sum(1, keepdims=True) > 1, 1 - r, r)
        p = v[f[t, 0]] + (v[f[t, 1]] - v[f[t, 0]]) * r[:, :1] + (v[f[t, 2]] - v[f[t, 0]]) * r[:, 1:]
        d, _, m = nearest(scan, p)
        ok = (d < .12) & (np.abs((m * n[t]).sum(1)) > .8)
        text = '%6.0f %6.0f' % tuple(1000 * np.percentile(d[ok], (50, 95))) if ok.sum() > 50 else '     -      -'
        print('%-24s %5.1f %8.0f %%   %s%s' % (name, a[k].sum(), 100 * ok.mean(), text, '   LOOK HERE' if ok.mean() < .4 or ok.sum() > 50 and np.median(d[ok]) > .02 else ''))


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    work = sys.argv[1]
    job = read_job(work)
    b = Builder(job['planes'])
    for q in job['pieces']:
        q = {'group': 'Architecture', **q}
        if q.get('kind') not in ('wall', 'box', 'prism', 'tube', 'lathe', 'sweep'):
            raise SystemExit('%s: unknown kind %s' % (q.get('name'), q.get('kind')))
        try:
            getattr(b, q['kind'])(q)
        except KeyError as e:
            raise SystemExit('%s: %s is missing' % (q.get('name'), e))
    if not b.f:
        raise SystemExit('"pieces" in job.json is empty.')
    v, f = np.concatenate(b.v), np.array(b.f)
    own = np.array(b.own)
    np.savez(part(work, 'mesh', 'architecture.npz'), v=v.astype(np.float32), f=f.astype(np.int32), uv=np.array(b.uv), own=own, chart=np.array(b.chart), smooth=np.array(b.smooth), names=np.array(b.names))
    print('%d objects, %d triangles' % (len(b.names), len(f)))
    compare(work, v, f, own, b.names)
    print('written: mesh/architecture.npz')


if __name__ == '__main__':
    main()
