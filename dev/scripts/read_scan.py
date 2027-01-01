#!/usr/bin/env python3
"""Step 1: reads a scan.   python3 read_scan.py scan.glb work_folder [--up z] [--scale 0.01] [--turn 90]

Writes work_folder/aligned.npz (the scan upright, with the floor at 0 and the walls along x and z) and measured.json (height, flat surfaces).
Then run draft_room.py.
"""
import argparse
import json
import math
import os

import numpy as np

from roomlib import Scan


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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scan')
    p.add_argument('folder')
    p.add_argument('--up', choices='xyz', default='y', help='upright axis of the file')
    p.add_argument('--scale', type=float, default=1, help='factor to metres, for example 0.01 for a file in centimetres')
    p.add_argument('--turn', type=float, default=0, help='turns the room by these degrees, normally a multiple of 90')
    p.add_argument('--force', action='store_true', help='also if the folder has a room.json already; draft_room.py --force then replaces it')
    a = p.parse_args()
    os.makedirs(a.folder, exist_ok=True)
    if os.path.exists(os.path.join(a.folder, 'room.json')) and not a.force:
        raise SystemExit('%s has a room.json already and is not replaced. Use another folder, or --force.' % a.folder)
    notes = []

    def say(text):
        notes.append(text)
        print(text)
    s = Scan(a.scan)
    size = s.p.reshape(-1, 3).max(0) - s.p.reshape(-1, 3).min(0)
    print('%d triangles, %.1f m2, box %.2f x %.2f x %.2f' % (len(s.p), s.area.sum(), *size))
    align(s, a.up, a.scale, a.turn, say)
    floor, ceiling, sure = heights(s, say)
    s.p[..., 1] -= floor
    s.finish()
    found = planes(s, ceiling - floor)
    points, normals, colors = s.sample(int(min(3000000, max(400000, s.area.sum() * 25000))))
    np.savez(os.path.join(a.folder, 'aligned.npz'), points=points, normals=normals.astype(np.float16), colors=colors)
    with open(os.path.join(a.folder, 'measured.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(scan=os.path.basename(a.scan), height=ceiling - floor, ceiling_seen=sure, notes=notes, surfaces=found), f, indent=1)
    print('%d points and %d flat upright surfaces written. Next: draft_room.py' % (len(points), len(found)))


if __name__ == '__main__':
    main()
