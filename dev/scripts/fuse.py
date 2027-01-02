#!/usr/bin/env python3
"""Joins the depth pictures into one surface.

    fuse.py WORK coarse [voxel]      everything, 0.0125 m: for finding planes and judging zones. Needs frames room
    fuse.py WORK fine [voxel]        only what is not clean architecture, 0.008 m: furniture, plants, ornament. Needs frames room and close, and build_pieces.py

Every voxel near something solid gets the mean distance to the surface over all views (TSDF). A light blur of these distances removes the
bumps of the Gaussians, and surface nets make one vertex per cell: even triangles, no slivers. Marching cubes made slivers, and they became
burrs as soon as the mesh was smoothed and reduced. Where no camera saw anything there is a hole; nothing is invented.
Writes WORK/mesh/coarse.npz or fine.npz. Out of memory: a bigger voxel, or fewer views.
"""
import math
import os
import sys
import time

import numpy as np

from splatlib import DEPTH_UNIT, gpu, in_zones, load_pieces, load_splat, mesh_health, nearest, part, ray_scene, read_job, room_scale, say, to_room, zone_bounds

B = 80                  # cells of a block
R = 2                   # reach of the blur


def nets(x, w, first, size):
    """Surface nets of a block. x: distance, w: seen, both with R + 1 points more on each side. Returns ids of the cells, vertices (in voxels), four cells per quad."""
    import torch
    corner = [(i, j, k) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    n = x.shape[0] - 1
    at = lambda t, c: t[c[0]:n + c[0], c[1]:n + c[1], c[2]:n + c[2]]
    v = torch.stack([at(x, c) for c in corner])
    neg = v < 0
    cell = neg.any(0) & ~neg.all(0) & torch.stack([at(w, c) for c in corner]).all(0)
    p = cell.nonzero()
    if not len(p):
        return None
    v, c = v[:, p[:, 0], p[:, 1], p[:, 2]].T, torch.tensor(corner, device=x.device).float()
    total, count = torch.zeros(len(p), 3, device=x.device), torch.zeros(len(p), 1, device=x.device)
    for a in range(8):
        for b in range(a + 1, 8):
            if sum(abs(i - j) for i, j in zip(corner[a], corner[b])) == 1:
                q = (v[:, a] < 0) != (v[:, b] < 0)
                t = (v[:, a] / (v[:, a] - v[:, b] + 1e-12)).clamp(0, 1)
                total += q[:, None] * (c[a] + (c[b] - c[a]) * t[:, None])
                count += q[:, None]
    number = torch.full(cell.shape, -1, dtype=torch.long, device=x.device)
    number[p[:, 0], p[:, 1], p[:, 2]] = torch.arange(len(p), device=x.device)
    minus, quads = x < 0, []
    for a in range(3):
        b, d = (a + 1) % 3, (a + 2) % 3
        mine = [slice(1, 1 + B)] * 3                # the grid points that belong to this block
        far = list(mine)
        far[a] = slice(2, 2 + B)
        s = minus[tuple(mine)]
        q = (s != minus[tuple(far)]).nonzero() + 1
        if not len(q):
            continue
        inside = minus[q[:, 0], q[:, 1], q[:, 2]]
        four = []
        for u, t in ((0, 0), (1, 0), (1, 1), (0, 1)):
            r = q.clone()
            r[:, b] -= u
            r[:, d] -= t
            four.append(number[r[:, 0], r[:, 1], r[:, 2]])
        four = torch.stack(four, 1)
        four[~inside] = four[~inside].flip(1)
        quads.append(four[(four >= 0).all(1)])
    place = p + first
    key = (place[:, 0] * size[1] + place[:, 1]) * size[2] + place[:, 2]
    quads = torch.cat(quads) if quads else torch.zeros((0, 4), dtype=torch.long, device=x.device)
    return key.cpu().numpy(), (place + total / count).cpu().numpy(), key[quads].cpu().numpy()


def distances(points, views, cut):
    """Mean distance to the surface and weight at points of the room."""
    import torch
    total, weight = torch.zeros(len(points), device=points.device), torch.zeros(len(points), device=points.device)
    middle = (points.amin(0) + points.amax(0)) / 2
    r = float((points.amax(0) - middle).norm())
    for m, k, dep, reach in views:
        h, w = dep.shape[1:]
        c = m[:, :3, :3] @ middle + m[:, :3, 3]
        fw, fh = math.atan(w / 2 / k[0, 0]), math.atan(h / 2 / k[1, 1])
        near = (c[:, 2] > -r) & (c[:, 2] < reach + r) & (c[:, 0].abs() * math.cos(fw) - c[:, 2] * math.sin(fw) < r) & (c[:, 1].abs() * math.cos(fh) - c[:, 2] * math.sin(fh) < r)
        for i in near.nonzero()[:, 0].tolist():
            q = points @ m[i, :3, :3].T + m[i, :3, 3]
            z = q[:, 2]
            x, y = q[:, 0] / z * k[0, 0] + w / 2 - .5, q[:, 1] / z * k[1, 1] + h / 2 - .5
            j = ((z > .1) & (x >= 0) & (x < w - 1) & (y >= 0) & (y < h - 1)).nonzero()[:, 0]
            if not len(j):
                continue
            z, x, y = z[j], x[j], y[j]
            x0, y0 = x.long(), y.long()
            a, b, d, o = x - x0, y - y0, dep[i].view(-1), y0 * w + x0
            four = torch.stack([d[o], d[o + 1], d[o + w], d[o + w + 1]]).float() * DEPTH_UNIT
            share = torch.stack([(1 - a) * (1 - b), a * (1 - b), (1 - a) * b, a * b])
            lo, hi = four.amin(0), four.amax(0)         # over an edge nothing is mixed
            e = torch.where((lo > 0) & (hi - lo < .03 + .015 * lo), (four * share).sum(0), four.gather(0, share.argmax(0)[None])[0])
            far = e - z
            u = ((e > 0) & (far > -cut)) / z.clamp_min(.4) ** 2
            total.index_add_(0, j, u * (far / cut).clamp(max=1))
            weight.index_add_(0, j, u)
    return total / weight.clamp_min(1e-6), weight


def main():
    if len(sys.argv) not in (3, 4) or sys.argv[2] not in ('coarse', 'fine'):
        raise SystemExit(__doc__)
    import torch
    from scipy.ndimage import binary_dilation
    start, work, fine = time.time(), sys.argv[1], sys.argv[2] == 'fine'
    voxel = float(sys.argv[3]) if len(sys.argv) == 4 else .008 if fine else .0125
    job, dev = read_job(work), gpu()
    cut = max(4 * voxel, .03)
    g = load_splat(job, .3)
    p = to_room(g['means'], job)
    p = p[in_zones(p, job) & (g['scales'].amax(1) * room_scale(job) < (.25 if fine else .6))].cpu().numpy()
    del g
    if fine:
        v, f, _ = load_pieces(work)
        p = p[nearest(ray_scene(v, f), p)[0] > .03]
    lo, hi = zone_bounds(job)
    lo, block = lo - .1, B * voxel
    size = np.ceil((hi + .1 - lo) / voxel).astype(int) + 2 * B
    wide = 5 * voxel                                   # only the neighbourhood of something solid is computed
    shape = np.ceil((hi + .1 - lo) / wide).astype(int) + 1
    full = np.zeros(shape, np.int32)
    np.add.at(full, tuple(((p - lo) / wide).astype(int).clip(0, shape - 1).T), 1)
    full = torch.tensor(binary_dilation(full >= 2, np.ones((3, 3, 3))), device=dev)
    say(start, '%d solid Gaussians, %.1f %% of the space is computed' % (len(p), 100 * float(full.float().mean())))
    views = []
    for name in ('room', 'close') if fine else ('room',):
        path = part(work, 'frames', name + '.pt')
        if not os.path.exists(path):
            raise SystemExit('%s is missing: run frames.py WORK %s first.' % (path, name))
        z = torch.load(path, weights_only=False, mmap=True)
        views.append((torch.tensor(z['M'], dtype=torch.float32, device=dev), z['K'], z['dep'].clone().to(dev), min(job.get('reach', 7), 3.5 if name == 'close' else 5 if fine else 1e9)))
    kernel = torch.exp(-torch.arange(-R, R + 1, device=dev).float() ** 2 / 2 / .8 ** 2)

    def blur(t):
        for a in range(3):
            s, pad = [1] * 5, [0] * 3
            s[2 + a], pad[a] = 2 * R + 1, R
            t = torch.nn.functional.conv3d(t, kernel.view(s), padding=pad)
        return t
    lot, edge = torch.tensor(lo, dtype=torch.float32, device=dev), R + 1
    line = torch.arange(B + 2 * edge, device=dev) - edge
    keys, places, quads, blocks = [], [], [], np.ceil((hi + .1 - lo) / block).astype(int)
    for number, (i, j, k) in enumerate(np.ndindex(*blocks)):
        first = torch.tensor([i, j, k], device=dev) * B
        ix = torch.stack(torch.meshgrid(*[line + o for o in first.tolist()], indexing='ij'), -1).reshape(-1, 3)
        c = (ix / 5).floor().long()
        ok = ((c >= 0) & (c < torch.tensor(shape, device=dev))).all(1)
        ok[ok.clone()] = full[c[ok][:, 0], c[ok][:, 1], c[ok][:, 2]]
        if not ok.any():
            continue
        d, w = distances(ix[ok] * voxel + lot, views, cut)
        x, u = torch.ones(len(ix), device=dev), torch.zeros(len(ix), device=dev)
        x[ok], u[ok] = d, (w > .3).float()
        x, u = x.view(1, 1, *[len(line)] * 3), u.view(1, 1, *[len(line)] * 3)
        x = blur(x * u) / blur(u).clamp_min(1e-6)
        r = nets(x[0, 0][(slice(R, -R),) * 3], u[0, 0][(slice(R, -R),) * 3] > 0, first - 1, size.tolist())
        if r:
            keys.append(r[0]), places.append(r[1]), quads.append(r[2])
        if number % 40 == 39:
            say(start, 'block %d of %d' % (number + 1, np.prod(blocks)))
    if not keys:
        raise SystemExit('No surface was found. Look at the share of clear pixels that frames.py printed.')
    key, one = np.unique(np.concatenate(keys), return_index=True)           # neighbouring blocks computed the same cells at their border
    v = np.concatenate(places)[one] * voxel + lo
    q = np.searchsorted(key, np.concatenate(quads))
    short = np.linalg.norm(v[q[:, 0]] - v[q[:, 2]], axis=1) <= np.linalg.norm(v[q[:, 1]] - v[q[:, 3]], axis=1)
    f = np.where(np.repeat(short[:, None], 6, 1), q[:, [0, 1, 2, 0, 2, 3]], q[:, [0, 1, 3, 1, 2, 3]]).reshape(-1, 3)
    path = part(work, 'mesh', sys.argv[2] + '.npz')
    np.savez(path, v=v.astype(np.float32), f=f.astype(np.int32))
    say(start, 'written:', path, mesh_health(v, f) if len(f) < 8_000_000 else '%d triangles' % len(f))


if __name__ == '__main__':
    main()
