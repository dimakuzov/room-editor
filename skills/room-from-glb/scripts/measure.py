#!/usr/bin/env python3
"""Step 1: measures a scan.   python3 measure.py scan.glb work_folder [--up z] [--scale 0.01] [--turn 90]

Writes work_folder/aligned.npz (the scan in room coordinates), measured.json (planes, steps, things in the room),
room.json (a DRAFT with outline and height, no doors, windows or furniture) and the pictures of check.py.
"""
import argparse
import json
import math
import os

import numpy as np

import roomlib as R


def align(s, up, scale, turn, say):
    """Turns the scan: Y up, floor at 0, main walls along x and z."""
    if up != 'y':
        k = {'z': [[1, 0, 0], [0, 0, 1], [0, -1, 0]], 'x': [[0, -1, 0], [1, 0, 0], [0, 0, 1]]}[up]
        s.p = s.p @ np.array(k, float).T
    s.p = s.p * scale
    s.finish()
    # A few degrees of tilt are corrected with the normals of floor, ceiling and table tops.
    near = np.abs(s.n[:, 1]) > .97
    v = (s.n[near] * np.sign(s.n[near, 1:2]) * s.area[near, None]).sum(0)
    v /= np.linalg.norm(v)
    tilt = math.degrees(math.acos(min(1, v[1])))
    if tilt > .15:
        a = np.cross(v, [0, 1, 0])
        k = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
        s.p = s.p @ (np.eye(3) + k + k @ k / (1 + v[1])).T
        s.finish()
        say('The scan was tilted by %.1f degrees, corrected.' % tilt)
    up_area, lowest = s.n[:, 1] > .9, np.percentile(s.c[:, 1], 25)
    a, b = [s.area[(q & (s.c[:, 1] < lowest))].sum() for q in (up_area, s.n[:, 1] < -.9)]
    if b > 2 * a:
        s.p = s.p[:, ::-1]
        s.uv = s.uv[:, ::-1]
        s.finish()
        say('The faces of the scan look outwards, turned round.')
    side = np.abs(s.n[:, 1]) < .15
    angle = np.arctan2(s.n[side, 2], s.n[side, 0])
    z = (s.area[side] * np.exp(4j * angle)).sum()
    main, strength = np.angle(z) / 4, abs(z) / s.area[side].sum()
    # The mean is pulled by round and slanted things, so it is repeated with the surfaces close to it.
    for _ in range(3):
        d = np.angle(np.exp(4j * (angle - main))) / 4
        close = np.abs(d) < math.radians(4)
        main += (s.area[side][close] * d[close]).sum() / max(s.area[side][close].sum(), 1e-9)
    c, n = math.cos(main - math.radians(turn)), math.sin(main - math.radians(turn))
    s.p = s.p @ np.array([[c, 0, n], [0, 1, 0], [-n, 0, c]]).T
    s.finish()
    say('Main direction of the walls found, %.0f %% of the upright surfaces follow it.' % (100 * strength))
    if strength < .5:
        say('ATTENTION: the walls hardly follow two directions. Slanted walls have to be drawn by hand in the outline.')


def heights(s, say):
    """(floor, ceiling or None) from areas of level surfaces."""
    step = .02
    lo = s.c[:, 1].min()

    def levels(mask):
        h = np.bincount(((s.c[mask, 1] - lo) / step).astype(int), s.area[mask], minlength=int((s.c[:, 1].max() - lo) / step) + 3)
        return np.convolve(h, np.ones(3), 'same')
    up, down = levels(s.n[:, 1] > .95), levels(s.n[:, 1] < -.95)
    y = lo + (np.arange(len(up)) + .5) * step

    def refine(at, mask):
        k = mask & (np.abs(s.c[:, 1] - at) < .06)
        o = np.argsort(s.c[k, 1])
        w = np.cumsum(s.area[k][o])
        return float(s.c[k, 1][o][np.searchsorted(w, w[-1] / 2)])
    half = (y.min() + y.max()) / 2
    low = np.where(y < half, up, 0)
    floor = refine(y[np.nonzero(low > .3 * low.max())[0][0]], s.n[:, 1] > .95)          # the lowest big one: a bed can be bigger than the visible floor
    high = np.where(y > floor + 1.9, down, 0)
    ceiling = refine(y[np.nonzero(high > .3 * high.max())[0][-1]], s.n[:, 1] < -.95) if high.max() > .5 else None
    say('Floor found with %.1f m2.' % up[np.abs(y - floor) < .05].max())
    if ceiling is None:
        top = float(np.percentile(s.c[np.abs(s.n[:, 1]) < .2, 1], 99.5))
        say('ATTENTION: no ceiling in the scan. The height %.2f m is only the top of what was scanned: ask for the real height.' % (top - floor))
        return floor, top, False
    say('Height %.2f m (ceiling with %.1f m2).' % (ceiling - floor, down[np.abs(y - ceiling) < .05].max()))
    if not 2.1 < ceiling - floor < 4.5:
        say('ATTENTION: this height is unusual for a room. The scale or the upright axis may be wrong (--scale, --up).')
    return floor, ceiling, True


def planes(s, height):
    """Upright flat surfaces along the main directions, strongest first."""
    out = []
    for axis in (0, 2):
        for sign in (1, -1):
            m = s.n[:, axis] * sign > .94
            c, a, along, y = s.c[m, axis], s.area[m], s.c[m, 2 - axis], s.c[m, 1]
            if not len(c):
                continue
            left = np.ones(len(c), bool)
            for _ in range(12):
                h = np.bincount(((c[left] - c.min()) / .02).astype(int), a[left], minlength=1)
                h = np.convolve(h, np.ones(4), 'same')
                k = int(h.argmax())
                if h[k] < .2:
                    break
                q = left & (np.abs(c - (c.min() + (k + .5) * .02)) < .06)
                o = np.argsort(c[q])
                w = np.cumsum(a[q][o])
                at = float(c[q][o][np.searchsorted(w, w[-1] / 2)])
                q = left & (np.abs(c - at) < .05)
                left &= ~(np.abs(c - at) < .06)
                top = q & (y > height - .35) & (y < height + .05)
                used = np.unique((along[q] / .1).astype(int))
                e = np.percentile(along[q], [2, 98])
                out.append(dict(axis='xyz'[axis], at=round(at, 3), looks='+' if sign > 0 else '-', area=round(float(a[q].sum()), 2), from_=round(float(e[0]), 2), to=round(float(e[1]), 2),
                                length=round(.1 * len(used), 1), reaches_ceiling=round(.1 * len(np.unique((along[top] / .1).astype(int))), 1), spread_cm=round(100 * float(np.sqrt(np.average((c[q] - at) ** 2, weights=a[q]))), 1)))
    return sorted(out, key=lambda p: -p['area'])


def outline(points, normals, found, height, say):
    """Outline from the grid that the wall planes form: a cell belongs to the room when floor or ceiling was seen in it."""
    step = .05
    flat = ((np.abs(points[:, 1]) < .06) & (normals[:, 1] > .8)) | ((np.abs(points[:, 1] - height) < .08) & (normals[:, 1] < -.8))
    q = points[flat][:, [0, 2]]
    lo, hi = q.min(0) - .2, q.max(0) + .2
    n = np.ceil((hi - lo) / step).astype(int)
    k = ((q - lo) / step).astype(int)
    seen = np.zeros(n, int)
    np.add.at(seen, (k[:, 0], k[:, 1]), 1)
    seen = seen >= max(1, np.percentile(seen[seen > 0], 50) * .15)
    lines = []
    for axis, d in (('x', 0), ('z', 1)):
        strong = [p for p in found if p['axis'] == axis and p['length'] >= .4 and (p['reaches_ceiling'] >= .4 or p['area'] > 1.5) or p['reaches_ceiling'] >= .1 and p['area'] > .1 * height]
        cuts = []
        for p in strong:
            if all(abs(p['at'] - c) > .12 for c in cuts):
                cuts.append(p['at'])
        edge = np.nonzero(seen.any(1 - d))[0]
        for e in (lo[d] + edge[0] * step, lo[d] + (edge[-1] + 1) * step):       # where a wall was not scanned, the edge of the floor
            if all(abs(e - c) > .3 for c in cuts):
                cuts.append(round(float(e), 2))
                say('ATTENTION: at %s = %.2f the floor or ceiling ends, but no wall was found there.' % (axis, e))
        lines.append(sorted(cuts))
    xs, zs = lines
    room = np.zeros((len(xs) + 1, len(zs) + 1), bool)
    for i in range(len(xs) - 1):
        for j in range(len(zs) - 1):
            a, b = [np.round((np.array(v) - lo[d]) / step).astype(int).clip(0) for d, v in ((0, xs[i:i + 2]), (1, zs[j:j + 2]))]
            part = seen[a[0]:max(a[1], a[0] + 1), b[0]:max(b[1], b[0] + 1)]
            room[i, j] = part.size > 0 and part.mean() > .5
    # The biggest connected group of cells.
    best, left = None, {(i, j) for i, j in zip(*np.nonzero(room))}
    while left:
        group, todo = set(), [next(iter(left))]
        while todo:
            c = todo.pop()
            if c in left:
                left.discard(c)
                group.add(c)
                todo += [(c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)]
        size = sum((xs[i + 1] - xs[i]) * (zs[j + 1] - zs[j]) for i, j in group)
        if best is None or size > best[0]:
            best = (size, group)
    if not best:
        raise SystemExit('No closed room was found. Look at the scan first: is it one room, is Y the upright axis (--up), is the unit metres (--scale)?')
    edges = {}
    for i, j in best[1]:
        ring = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            if edges.get(b) and a in edges[b]:
                edges[b].remove(a)
            else:
                edges.setdefault(a, []).append(b)
    loops = []
    while any(edges.values()):
        a = next(k for k, v in edges.items() if v)
        loop = [a]
        while edges.get(loop[-1]):
            loop.append(edges[loop[-1]].pop())
            if loop[-1] == a:
                break
        loops.append([[xs[i], zs[j]] for i, j in loop[:-1]])
    p = max(loops, key=lambda v: abs(R.area(v)))
    if len(loops) > 1:
        say('ATTENTION: there is an area without floor and ceiling in the middle of the room, for example a pillar. It is not in the outline.')
    return [b for a, b, c in zip(p[-1:] + p[:-1], p, p[1:] + p[:1]) if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > 1e-9]


def bend(a, b):
    """Positive at an ordinary corner of the room, negative at one that points into it."""
    return a.dir[0] * b.dir[1] - a.dir[1] * b.dir[0]


def things(points, room, height):
    """Boxes around what stands or hangs in the room, apart from the walls. Rough: things that touch become one."""
    x, y, z = points.T
    step, out = .04, []
    keep = R.inside(room.outline, x, z)
    for w in room.walls:
        u, _, d = w.locate(points)
        keep &= ~((np.abs(d) < .05) & (u > -.05) & (u < w.length + .05))
    for name, m in (('on the floor', keep & (y > .06) & (y < height - .25)),):
        q = points[m]
        if not len(q):
            continue
        lo = q[:, [0, 2]].min(0)
        k = ((q[:, [0, 2]] - lo) / step).astype(int)
        grid = np.zeros(k.max(0) + 1, int)
        np.add.at(grid, (k[:, 0], k[:, 1]), 1)
        solid = grid > max(2, np.percentile(grid[grid > 0], 30) * .5)
        label = np.zeros(grid.shape, int)
        n = 0
        for i, j in zip(*np.nonzero(solid)):
            if label[i, j]:
                continue
            n += 1
            todo = [(i, j)]
            while todo:
                a, b = todo.pop()
                if 0 <= a < grid.shape[0] and 0 <= b < grid.shape[1] and solid[a, b] and not label[a, b]:
                    label[a, b] = n
                    todo += [(a + da, b + db) for da in (-1, 0, 1) for db in (-1, 0, 1)]
        of = label[k[:, 0], k[:, 1]]
        for i in range(1, n + 1):
            p = q[of == i]
            if (label == i).sum() * step ** 2 < .04 or len(p) < 150:
                continue
            a, b = np.percentile(p, 1, axis=0), np.percentile(p, 99, axis=0)
            if b[1] - a[1] < .08:
                continue
            level = np.bincount((p[:, 1] / .03).astype(int))
            out.append(dict(x=[round(float(a[0]), 2), round(float(b[0]), 2)], z=[round(float(a[2]), 2), round(float(b[2]), 2)], height=[round(float(a[1]), 2), round(float(b[1]), 2)],
                            size=[round(float(v), 2) for v in (b[0] - a[0], b[1] - a[1], b[2] - a[2])], main_level=round(.03 * float(level.argmax()) + .015, 2)))
    return sorted(out, key=lambda t: -t['size'][0] * t['size'][1] * t['size'][2])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scan')
    p.add_argument('folder')
    p.add_argument('--up', choices='xyz', default='y', help='upright axis of the file')
    p.add_argument('--scale', type=float, default=1, help='factor to metres, for example 0.01 for a file in centimetres')
    p.add_argument('--turn', type=float, default=0, help='turns the room by these degrees, normally a multiple of 90')
    p.add_argument('--force', action='store_true', help='replaces an existing room.json')
    a = p.parse_args()
    os.makedirs(a.folder, exist_ok=True)
    draft = os.path.join(a.folder, 'room.json')
    if os.path.exists(draft) and not a.force:
        raise SystemExit('%s exists already and is not replaced. Use another folder, or --force.' % draft)
    notes = []

    def say(text):
        notes.append(text)
        print(text)
    s = R.Scan(a.scan)
    size = s.p.reshape(-1, 3).max(0) - s.p.reshape(-1, 3).min(0)
    print('%d triangles, %.1f m2, box %.2f x %.2f x %.2f' % (len(s.p), s.area.sum(), *size))
    align(s, a.up, a.scale, a.turn, say)
    floor, ceiling, sure = heights(s, say)
    height = ceiling - floor
    s.p[..., 1] -= floor
    s.finish()
    found = planes(s, height)
    points, normals, colors = s.sample(int(min(3000000, max(400000, s.area.sum() * 25000))))
    corners = outline(points, normals, found, height, say)
    middle = (np.max(corners, 0) + np.min(corners, 0)) / 2
    corners = [[round(float(x - middle[0]), 3), round(float(z - middle[1]), 3)] for x, z in corners]
    points -= np.array([middle[0], 0, middle[1]], np.float32)
    for q in found:
        shift, other = (middle[0], middle[1]) if q['axis'] == 'x' else (middle[1], middle[0])
        q['at'], q['from_'], q['to'] = round(q['at'] - shift, 3), round(q['from_'] - other, 2), round(q['to'] - other, 2)
    first = max(range(len(corners)), key=lambda i: math.dist(corners[i], corners[(i + 1) % len(corners)]))
    corners = corners[first:] + corners[:first]         # wall-1 is the longest
    room = dict(name=os.path.splitext(os.path.basename(a.scan))[0], height=round(height, 3), outline=corners, openings=[], surfaces={}, objects=[])
    model = R.Room(room, a.folder)
    asks = []
    if not sure:
        asks.append('How high is the room? The scan has no ceiling.')
    for i, w in enumerate(model.walls):
        before = model.walls[i - 1]
        if bend(before, w) < 0:
            step = min(before.length, w.length)
            asks.append('Between %s and %s there is a step of %.2f m. Is one side a niche, is the wall really like that, or is something built in there, such as a wardrobe up to the ceiling?' % (before.id, w.id, step))
    for q in found:
        if q['area'] > 1.2 and q['reaches_ceiling'] < .4 * q['length'] and q['length'] > .8:
            asks.append('There is a big upright surface at %s = %.2f from %.2f to %.2f that does not reach the ceiling: a wardrobe, a door or a curtain?' % (q['axis'], q['at'], q['from_'], q['to']))
    items = things(points, model, height)
    with open(draft, 'w', encoding='utf-8') as f:
        json.dump(room, f, indent=1)
    with open(os.path.join(a.folder, 'measured.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(scan=os.path.basename(a.scan), notes=notes, to_ask=asks, surfaces=found[:30], things=items), f, indent=1)
    np.savez_compressed(os.path.join(a.folder, 'aligned.npz'), points=points, normals=normals.astype(np.float16), colors=colors)
    print('Outline with %d corners, %.1f m2, %.2f m high' % (len(corners), R.area(corners), height))
    for w in model.walls:
        print('  %s: %.2f m' % (w.id, w.length))
    for i, t in enumerate(items):
        print('  thing %d: %.2f x %.2f x %.2f m (x, height, z), x %s, z %s, from %.2f to %.2f m, most of it at %.2f m' % (i + 1, *t['size'], t['x'], t['z'], *t['height'], t['main_level']))
    for q in asks:
        print('ASK: ' + q)
    import check
    check.pictures(model, points, normals, colors, a.folder, items)


if __name__ == '__main__':
    main()
