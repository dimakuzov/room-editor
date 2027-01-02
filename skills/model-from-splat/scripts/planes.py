#!/usr/bin/env python3
"""Measures flat surfaces on the coarse surface.

    planes.py WORK find          lists big flat areas parallel to the axes, as a first hint
    planes.py WORK               measures the "planes" of job.json and writes the position "at" into each of them

A plane in job.json:  "wall_west": {"axis": "x", "side": 1, "near": -3.1, "within": {"y": [-2, 2], "z": [0.3, 2.2]}}
axis: the direction it faces; side: 1 if the room lies at bigger values of that axis, -1 if at smaller ones; near: read off a slice;
within: a clean part of it, without furniture, edges and holes. The position is the heaviest layer and then the median: not pulled by things in front.
Read the numbers. noise: how rough the scan is on a small piece of the surface. bend: how far whole pieces of 30 cm lie off the plane, lean included.
How much bend still means "straight" depends on the scan: the limit is three times its usual noise, 10 to 50 mm, and is printed at the end.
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


def write_job(work, job):
    path = os.path.join(work, 'job.json')
    with open(path + '.new', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(job, f, indent=1, ensure_ascii=False)
    os.replace(path + '.new', path)


def part(work, *names):
    path = os.path.join(work, *names)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def face_normals(v, f):
    """Unit normals and areas."""
    c = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    a = np.linalg.norm(c, axis=1)
    return c / np.maximum(a, 1e-20)[:, None], a / 2


def surface(work):
    path = next(p for p in (part(work, 'mesh', 'coarse.npz'), part(work, 'mesh', 'kept.npz')) if os.path.exists(p))
    with np.load(path) as z:
        v, f = z['v'].astype(float), z['f'].astype(np.int64)
    n, a = face_normals(v, f)
    return v[f].mean(1), n, a


def heaviest(x, w, step=.01):
    h, e = np.histogram(x, np.arange(x.min() - step, x.max() + 2 * step, step), weights=w)
    p = e[np.convolve(h, np.ones(4), 'same').argmax()]
    for _ in range(4):
        q = np.abs(x - p) < .035
        o = np.argsort(x[q])
        t = np.cumsum(w[q][o])
        p = x[q][o][np.searchsorted(t, t[-1] / 2)]
    return float(p)


def find(c, n, a):
    for name, axis in AXES.items():
        for side in (1, -1):
            k = n[:, axis] * side > .9
            x, w, p, i = c[k][:, axis], a[k], c[k], 0
            while len(x) and i < 14:
                h, e = np.histogram(x, np.arange(x.min() - .02, x.max() + .04, .02), weights=w)
                h = h[:-1] + h[1:]
                if not len(h) or h.max() < .4:
                    break
                at = e[h.argmax() + 1]
                q = np.abs(x - at) < .05
                u, v = (np.percentile(p[q][:, o], (3, 97)) for o in OTHER[axis])
                print('axis %s side %2d  near %7.2f   %5.1f m2   %s %.2f to %.2f, %s %.2f to %.2f' % (name, side, at, w[q].sum(), 'xyz'[OTHER[axis][0]], *u, 'xyz'[OTHER[axis][1]], *v))
                q = np.abs(x - at) < .08
                x, w, p, i = x[~q], w[~q], p[~q], i + 1


def rough(p, d, w):
    """Noise inside of pieces of 30 cm, and how far these pieces lie off the plane (95 of 100 are nearer), metres."""
    _, i = np.unique(np.floor(p / .3).astype(int), axis=0, return_inverse=True)
    i = i.ravel()
    area = np.bincount(i, weights=w)
    middle = np.bincount(i, weights=w * d) / area
    full = area > .02
    if full.sum() < 4:
        return None
    k = full[i]
    return float(np.average((d - middle[i])[k] ** 2, weights=w[k]) ** .5), float(np.percentile(np.abs(middle[full]), 95))


def measure(work, job, c, n, a):
    bad, known = [], {}
    for name, q in job['planes'].items():
        axis = AXES[q['axis']]
        k = (np.abs(c[:, axis] - q['near']) < q.get('search', .1)) & (n[:, axis] * q['side'] > .75)
        size = 1.
        for o, (l, h) in q['within'].items():
            k &= (c[:, AXES[o]] > l) & (c[:, AXES[o]] < h)
            size *= h - l
        if a[k].sum() < .01:
            q.pop('at', None)
            bad.append(name)
            print('%-18s NOTHING FOUND near %.2f. The side may be wrong; "near" is used if you keep it' % (name, q['near']))
            continue
        x, w = c[k, axis], a[k]
        p = heaviest(x, w)
        d, l = np.abs(x - p), ''
        t = d < max(.06, .6 * q.get('search', .1))
        u = np.stack([np.ones(t.sum()), *(c[k][t][:, o] for o in OTHER[axis])], 1)
        if t.sum() > 50:
            s = np.linalg.lstsq(u * w[t][:, None] ** .5, x[t] * w[t] ** .5, rcond=None)[0]
            l = '  lean %.2f, turn %.2f degrees' % tuple(np.degrees(np.arctan(s[[2, 1]]))) if axis < 2 else '  tilt %.2f degrees' % np.degrees(np.arctan(np.hypot(*s[1:])))
        r = rough(c[k][t][:, OTHER[axis]], x[t] - p, w[t])
        if r:
            known[name] = r
            l = '  noise %.0f mm, bend %.0f mm' % (1000 * r[0], 1000 * r[1]) + l
        q['at'] = round(p, 4)
        print('%-18s near %7.2f -> %8.3f   rms %3.0f mm, within 3 cm %3.0f %%, scanned %3.0f %%%s' % (name, q['near'], p, 1000 * np.sqrt(np.average(np.minimum(d, .1) ** 2, weights=w)), 100 * w[d < .03].sum() / w.sum(), 100 * min(1, w.sum() / size), l))
    if known:
        usual = float(np.median([r[0] for r in known.values()]))
        limit = min(.05, max(.01, 3 * usual))
        job['straight_limit'] = round(limit, 4)
        print('usual noise of this scan: %.0f mm, so a bend up to %.0f mm still counts as straight' % (1000 * usual, 1000 * limit))
        print('bent more than that, LOOK HERE: %s' % (', '.join('%s (%.0f mm)' % (x, 1000 * r[1]) for x, r in known.items() if r[1] > limit) or 'none'))
    write_job(work, job)
    print('written: job.json' + ('; not found: ' + ', '.join(bad) if bad else ''))


def main():
    if len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ['find']):
        raise SystemExit(__doc__)
    c, n, a = surface(sys.argv[1])
    if sys.argv[2:]:
        find(c, n, a)
    else:
        measure(sys.argv[1], read_job(sys.argv[1]), c, n, a)


if __name__ == '__main__':
    main()
