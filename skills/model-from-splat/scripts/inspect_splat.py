#!/usr/bin/env python3
"""Step 1: reads a splat file, finds floor, upright axis, walls and height, and starts job.json.

    python3 inspect_splat.py WORK scan.ply [--up -y] [--scale 1.0] [--floor 0.0] [--yaw degrees]

--up: which axis of the file points up: -y (usual for splats), z, y, ... If the heights or the pictures make no sense, try another one.
--scale: metres per unit of the file. Most splats have no true unit: measure one thing in views.py and give real size / measured size.
--floor: a height from the list that is printed, if the wrong one was taken for the floor. --yaw: turns by hand, when the building has no main direction.
Writes WORK/job.json (zones get a first guess) and WORK/pictures/map.png: seen from above and from two sides, bright = many solid splats.
"""
# Complete by itself: run it from anywhere, unchanged.
from PIL import Image
from PIL import ImageDraw
import argparse
import json
import os

import numpy as np

AXES = {'x': 0, 'y': 1, 'z': 2}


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


def splat_header(path):
    """(names of the values, bytes of the header, number of Gaussians). The order of the values differs between programs."""
    with open(path, 'rb') as f:
        head = b''
        while not head.endswith(b'end_header\n'):
            line = f.readline()
            if not line or len(head) > 100000:
                raise SystemExit('This is no PLY file: ' + path)
            head += line
    lines = head.decode('latin-1').split('\n')
    names = [l.split()[-1] for l in lines if l.startswith('property')]
    if 'format binary_little_endian 1.0' not in [l.strip() for l in lines] or any(l.split()[1] not in ('float', 'float32') for l in lines if l.startswith('property')):
        raise SystemExit('Only an uncompressed binary PLY with float values can be read. Export it again as plain PLY, for example with SuperSplat.')
    missing = {'x', 'y', 'z', 'opacity', 'scale_0', 'rot_0', 'f_dc_0'} - set(names)
    if missing:
        raise SystemExit('This PLY has no Gaussians, it lacks %s. A compressed splat must be exported as plain PLY first.' % ', '.join(sorted(missing)))
    count = int(next(l for l in lines if l.startswith('element vertex')).split()[-1])
    have = (os.path.getsize(path) - len(head)) // (4 * len(names))
    if have < count:
        raise SystemExit('The file is cut off: %d of %d Gaussians. Download or copy it again.' % (have, count))
    return names, len(head), count


def splat_rows(path):
    names, skip, count = splat_header(path)
    return names, np.memmap(path, '<f4', 'r', offset=skip, shape=(count, len(names)))


def splat_basic(path):
    """Positions, opacity, sorted scales and the normal (the thinnest direction) of every Gaussian."""
    names, rows = splat_rows(path)
    at = [names.index(n) for n in ('x', 'y', 'z', 'opacity', 'scale_0', 'scale_1', 'scale_2', 'rot_0', 'rot_1', 'rot_2', 'rot_3')]
    a = np.concatenate([np.array(rows[i:i + 1_000_000][:, at]) for i in range(0, len(rows), 1_000_000)])
    a = a[np.isfinite(a).all(1)]
    w, x, y, z = (a[:, 7:] / np.maximum(np.linalg.norm(a[:, 7:], axis=1, keepdims=True), 1e-9)).T
    turn = np.stack([1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y), 2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x),
                     2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)], 1).reshape(-1, 3, 3)      # [i, axis, xyz]
    scale = np.exp(a[:, 4:7])
    return a[:, :3], 1 / (1 + np.exp(-a[:, 3])), np.sort(scale, 1), turn[np.arange(len(a)), scale.argmin(1)]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('work')
    p.add_argument('scan')
    p.add_argument('--up', default='-y')
    p.add_argument('--scale', type=float, default=1.)
    p.add_argument('--floor', type=float)
    p.add_argument('--yaw', type=float)
    a = p.parse_args()
    a.up = a.up.lstrip('+')
    names, _, count = splat_header(a.scan)
    pos, opacity, size, normal = splat_basic(a.scan)
    print('Gaussians: %d, color detail (SH degree): %d' % (count, {0: 0, 9: 1, 24: 2, 45: 3}.get(sum(n.startswith('f_rest_') for n in names), -1)))
    solid = (opacity > .5) & (size[:, 2] * a.scale < .1)
    print('solid and small: %.0f %%, faint (below 0.1): %.0f %%, bigger than 0.5 m: %.1f %%' % (100 * solid.mean(), 100 * (opacity < .1).mean(), 100 * (size[:, 2] * a.scale > .5).mean()))
    if solid.sum() < 1000:
        raise SystemExit('Hardly any solid splats. The unit is probably wrong: try --scale.')
    flat = (opacity > .5) & (size[:, 0] < .25 * size[:, 1])
    w = np.minimum(size[:, 1] * size[:, 2], np.percentile(size[flat, 1] * size[flat, 2], 99))[flat]
    n = normal[flat]
    up = np.zeros(3)
    up[AXES[a.up[-1]]] = -1 if a.up[0] == '-' else 1
    first = up.copy()
    for limit in (.94, .97, .985, .985, .985):          # the mean of all flat splats that lie like a floor
        d = n @ up
        k = np.abs(d) > limit
        up = (n[k] * (w[k] * np.sign(d[k]))[:, None]).sum(0)
        up /= np.linalg.norm(up)
    print('tilt against the axis of the file: %.2f degrees' % np.degrees(np.arccos(np.clip(up @ first, -1, 1))))
    x = np.cross([0, 1, 0] if abs(up[1]) < .9 else [0, 0, 1], up)
    x /= np.linalg.norm(x)
    y = np.cross(up, x)
    k = np.abs(n @ up) < .1
    angle = np.degrees(np.arctan2(n[k] @ y, n[k] @ x)) % 90
    h = np.bincount((angle * 2).astype(int) % 180, weights=w[k], minlength=180)
    h = sum(np.roll(h, i) for i in (-1, 0, 1))
    best = (h.argmax() + .5) / 2
    near = (angle - best + 45) % 90 - 45
    k2 = np.abs(near) < 1.5
    yaw = best + float((near[k2] * w[k][k2]).sum() / w[k][k2].sum()) if a.yaw is None else a.yaw
    strong = h.max() / max(h.mean(), 1e-12)
    print('walls: main direction %.2f degrees, %.1f times the mean%s' % (yaw, strong, '' if strong > 4 or a.yaw is not None else '   ATTENTION: no clear main direction, look at map.png and use --yaw'))
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    turn = np.stack([c * x + s * y, -s * x + c * y, up])
    q = pos @ turn.T * a.scale
    level = np.abs(n @ up) > .97
    z = q[flat][level, 2]
    lo, hi = np.percentile(q[solid], .5, 0), np.percentile(q[solid], 99.5, 0)
    e = np.arange(lo[2] - .1, hi[2] + .1, .02)
    h, _ = np.histogram(z, e, weights=w[level])
    h = np.convolve(h, np.ones(3), 'same')
    peaks = [i for i in range(1, len(h) - 1) if h[i] >= h[max(0, i - 8):i + 9].max() and h[i] > .08 * h.max()]
    floor = a.floor if a.floor is not None else next(e[i] + .01 for i in peaks if h[i] > .3 * h.max())
    print('big horizontal surfaces, height in the unit of --floor -> above the floor (share):')
    for i in peaks:
        print('   %8.2f -> %6.2f m   %3.0f %%' % (e[i] + .01, e[i] + .01 - floor, 100 * h[i] / h.max()))
    shift = np.array([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -floor])
    m = np.eye(4)
    m[:3, :3], m[:3, 3] = turn * a.scale, shift
    lo, hi, q = lo + shift, hi + shift, q[solid] + shift
    print('solid part, metres: x %.2f to %.2f, y %.2f to %.2f, z %.2f to %.2f' % (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
    try:
        job = read_job(a.work)
        print('ATTENTION: job.json was there. Only source and to_room are new; numbers of zones, planes and objects belong to the old frame.')
    except FileNotFoundError:
        job = {'zones': {'all': [round(float(t), 2) for i in range(3) for t in (lo[i], hi[i])]}, 'leave_out': {}, 'reach': 7, 'answers': {}, 'planes': {}, 'pieces': [], 'objects': []}
    job.update(source=os.path.abspath(a.scan), to_room=m.tolist())
    write_job(a.work, job) if os.path.isdir(a.work) else (os.makedirs(a.work), write_job(a.work, job))
    sheets = []
    for u, v, name in ((0, 1, 'from above: x to the right, y up'), (0, 2, 'from the front: x, z'), (1, 2, 'from the side: y, z')):
        s = min(1100 / (hi[u] - lo[u]), 1100 / (hi[v] - lo[v]))
        W, H = int((hi[u] - lo[u]) * s) + 1, int((hi[v] - lo[v]) * s) + 1
        g = np.histogram2d(hi[v] - q[:, v], q[:, u] - lo[u], (H, W), ((0, hi[v] - lo[v]), (0, hi[u] - lo[u])))[0]
        g = np.log1p(g)
        im = Image.fromarray((g / max(g.max(), 1e-9) * 255).astype(np.uint8)).convert('RGB')
        d = ImageDraw.Draw(im)
        step = max(1, int(np.ceil(max(hi - lo) / 20)))
        for t in range(int(np.ceil(lo[u])), int(hi[u]) + 1, step):
            d.line(((t - lo[u]) * s, 0, (t - lo[u]) * s, H), fill=(0, 90, 110))
            d.text(((t - lo[u]) * s + 2, H - 12), str(t), fill=(90, 255, 255))
        for t in range(int(np.ceil(lo[v])), int(hi[v]) + 1, step):
            d.line((0, (hi[v] - t) * s, W, (hi[v] - t) * s), fill=(0, 90, 110))
            d.text((2, (hi[v] - t) * s + 1), str(t), fill=(90, 255, 255))
        d.text((40, 2), name, fill=(255, 200, 0))
        sheets.append(im)
    sheet = Image.new('RGB', (max(i.width for i in sheets), sum(i.height + 10 for i in sheets)))
    y0 = 0
    for im in sheets:
        sheet.paste(im, (0, y0))
        y0 += im.height + 10
    sheet.save(part(a.work, 'pictures', 'map.png'))
    print('written: job.json, pictures/map.png')


if __name__ == '__main__':
    main()
