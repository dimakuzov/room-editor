#!/usr/bin/env python3
"""Photographs the splat from inside: color and depth. Needs the graphics card.

    frames.py WORK room                  the whole scene, from free places inside of the zones, 8 directions each
    frames.py WORK close                 low and near views of furniture, for the boxes in "objects" of job.json, or everywhere if there are none
    frames.py WORK front plane [plane]   straight at flat surfaces with a picture on them (murals, signs): color only, for bake.py

job.json may have  "cameras": {"heights": [0.3, 0.75, 1.6, 2.6], "step": 1.2, "free": 0.38, "close_step": 0.55}. In a high hall add heights up to the vault.
"reach" is the longest distance that is trusted, in metres: 7 in a normal interior, more in a big hall.
Writes WORK/frames/room.pt, close.pt, front.pt. About 4 MB per view: 1500 views are 6 GB.

The depth is not the mean along the ray: half transparent splats in front of a wall pull the mean away from it. Each ray is cut into
layers by distance and the heaviest layer wins. Unclear pixels and surfaces seen from a flat angle are thrown away.
"""
# Complete by itself: run it from anywhere, unchanged.
import json
import math
import os
import sys
import time

import numpy as np

DEPTH_UNIT = .001               # metres per step of the 16 bit depth pictures: up to 32 m
AXES = {'x': 0, 'y': 1, 'z': 2}
OTHER = {0: (1, 2), 1: (0, 2), 2: (0, 1)}


def read_job(work):
    with open(os.path.join(work, 'job.json'), encoding='utf-8') as f:
        return json.load(f)


def part(work, *names):
    path = os.path.join(work, *names)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def box_test(p, box, margin=0.):
    """Which points lie in [x0, x1, y0, y1, z0, z1], for numpy and torch."""
    k = p[:, 0] == p[:, 0]
    for a in range(3):
        k &= (p[:, a] > box[2 * a] + margin) & (p[:, a] < box[2 * a + 1] - margin)
    return k


def in_zones(p, job, margin=0.):
    """Inside of a zone and of no box of leave_out."""
    k = p[:, 0] != p[:, 0]
    for b in job['zones'].values():
        k |= box_test(p, b, margin)
    for b in job.get('leave_out', {}).values():
        k &= ~box_test(p, b, -margin)
    return k


def zone_bounds(job):
    b = np.array(list(job['zones'].values()), float)
    return b[:, ::2].min(0), b[:, 1::2].max(0)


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


def gpu():
    import torch
    return 'cuda' if torch.cuda.is_available() else 'cpu'


def load_splat(job, faint=.02):
    """The Gaussians on the graphics card. faint: those with less opacity are left out."""
    import torch
    names, rows = splat_rows(job['source'])
    at = lambda *n: [names.index(k) for k in n]
    rest = sorted((n for n in names if n.startswith('f_rest_')), key=lambda n: int(n[7:]))
    out = []
    for i in range(0, len(rows), 1_000_000):
        a = np.array(rows[i:i + 1_000_000])
        a = a[np.isfinite(a).all(1) & (a[:, names.index('opacity')] > math.log(faint / (1 - faint)))]
        out.append(torch.from_numpy(a).to(gpu()))
    a = torch.cat(out)
    del out
    sh = a[:, at('f_dc_0', 'f_dc_1', 'f_dc_2')][:, None]
    if rest:
        sh = torch.cat([sh, a[:, at(*rest)].reshape(len(a), 3, -1).transpose(1, 2)], 1)
    return dict(means=a[:, at('x', 'y', 'z')], quats=torch.nn.functional.normalize(a[:, at('rot_0', 'rot_1', 'rot_2', 'rot_3')], dim=1),
                scales=a[:, at('scale_0', 'scale_1', 'scale_2')].exp(), opacities=torch.sigmoid(a[:, names.index('opacity')]), colors=sh)


def room_scale(job):
    return float(np.linalg.det(np.array(job['to_room'])[:3, :3]) ** (1 / 3))


def to_room(p, job):
    """Points of the splat file in the frame of the model, for numpy and torch."""
    m = np.array(job['to_room'], float)
    if not isinstance(p, np.ndarray):
        import torch
        m = torch.tensor(m, dtype=p.dtype, device=p.device)
    return p @ m[:3, :3].T + m[:3, 3]


def solid_points(g, job):
    """Small opaque Gaussians inside of the zones, in the frame of the model: where real surfaces are."""
    p = to_room(g['means'], job)
    k = in_zones(p, job) & (g['opacities'] > .5) & (g['scales'].amax(1) * room_scale(job) < .1)
    return p[k].cpu().numpy()


def look(eye, yaw, pitch=0.):
    """Camera matrix, room to camera (x right, y down, z forward). yaw 0 looks along +y, 90 along +x; pitch above 0 looks up."""
    y, p = math.radians(yaw), math.radians(pitch)
    f = np.array([math.sin(y) * math.cos(p), math.cos(y) * math.cos(p), math.sin(p)])
    r = np.array([math.cos(y), -math.sin(y), 0.])
    m = np.eye(4)
    m[:3, :3] = np.stack([r, np.cross(f, r), f])
    m[:3, 3] = -m[:3, :3] @ np.asarray(eye, float)
    return m


def lens(w, h, fov):
    f = w / 2 / math.tan(math.radians(fov) / 2)
    return np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.]])


def splat_camera(m, job):
    """The same camera for the Gaussians in their own frame and unit."""
    m = m @ np.array(job['to_room'], float)
    m[:3] /= room_scale(job)
    return m


def raster(g, m, k, w, h, **more):
    """gsplat with one camera: picture and opacity."""
    import torch
    from gsplat import rasterization
    t = lambda a: torch.tensor(a, dtype=torch.float32, device=g['means'].device)[None]
    a = dict(near_plane=.05, packed=True)
    a.update(more)
    with torch.no_grad():
        out, alpha, _ = rasterization(g['means'], g['quats'], g['scales'], g['opacities'], a.pop('colors', g['colors']), t(m), t(k), w, h, **a)
    return out[0], alpha[0, ..., 0]


def draw_splat(g, m, k, w, h, job):
    """Color picture, uint8 on the card."""
    degree = int(math.sqrt(g['colors'].shape[1])) - 1
    return (raster(g, splat_camera(m, job), k, w, h, sh_degree=degree)[0].clamp(0, 1) * 255).byte()


def camera_spots(solid, job, heights, step, free, near=None, seed=0):
    """Places in free air inside of the zones, at least `free` metres from solid things and, with `near`, at most `near`."""
    from scipy.spatial import cKDTree
    tree, (lo, hi), out = cKDTree(solid), zone_bounds(job), []
    for n, h in enumerate(heights):
        x, y = np.meshgrid(np.arange(lo[0] + step / 2, hi[0], step), np.arange(lo[1] + step / 2, hi[1], step), indexing='ij')
        p = np.stack([x.ravel(), y.ravel(), np.full(x.size, float(h))], 1)
        p[:, :2] += np.random.default_rng(seed + n).uniform(-.2, .2, (len(p), 2)) * step
        p = p[in_zones(p, job, .9 * free)]
        if len(p):
            d = tree.query(p, k=min(8, len(solid)))[0][:, -1]
            out.append(p[(d > free) & (d < (near or 1e9))])
    return np.concatenate(out) if out else np.zeros((0, 3))


def say(start, *what):
    print('%6.0f s ' % (time.time() - start), *what, flush=True)


def for_depth(g, job):
    """Without the outside, dust and big veils. Opaque big ones stay: smooth painted walls are made of them."""
    big = g['scales'].amax(1) * room_scale(job)
    k = in_zones(to_room(g['means'], job), job) & (big < 1) & (g['opacities'] > .05) & ~((big > .15) & (g['opacities'] < .5))
    print('for the depth: %d of %d Gaussians' % (int(k.sum()), len(k)))
    return {n: v[k] for n, v in g.items()}


def layer_depth(g, m, k, w, h, job, reach):
    """Depth in metres, 0 where it is not clear."""
    import torch
    s, c = room_scale(job), splat_camera(m, job)
    ct = torch.tensor(c, dtype=torch.float32, device=g['means'].device)
    z = (g['means'] @ ct[2, :3] + ct[2, 3]) * s
    v = (z > .2) & (z < reach * 1.15)
    bins = max(16, math.ceil(32 * math.log(reach * 1.15 / .2) / math.log(40)))
    edge = torch.logspace(math.log10(.2), math.log10(reach * 1.15), bins + 1, device=z.device)
    zz = z[v]
    one = torch.nn.functional.one_hot((torch.bucketize(zz, edge) - 1).clamp(0, bins - 1), bins).float()
    part_g = {n: x[v] for n, x in g.items()}
    draw = lambda a: raster(part_g, c, k, w, h, colors=a, sh_degree=None)[0]
    pair = lambda a: a[..., 1:] + a[..., :-1]           # a surface may lie on the border of two layers
    weight = pair(draw(one))
    best = weight.argmax(-1, keepdim=True)
    full = weight.gather(-1, best)[..., 0].clamp_min(1e-6)
    e = pair(draw(one * zz[:, None])).gather(-1, best)[..., 0] / full
    spread = (pair(draw(one * (zz * zz)[:, None])).gather(-1, best)[..., 0] / full - e * e).clamp_min(0).sqrt()
    y, x = torch.meshgrid(torch.arange(h, device=e.device) + .5, torch.arange(w, device=e.device) + .5, indexing='ij')
    p = torch.stack([(x - w / 2) / k[0][0] * e, (y - h / 2) / k[1][1] * e, e], -1)
    dx, dy = torch.zeros_like(p), torch.zeros_like(p)
    dx[:, 1:-1], dy[1:-1] = p[:, 2:] - p[:, :-2], p[2:] - p[:-2]
    unit = torch.nn.functional.normalize
    steep = (unit(torch.cross(dx, dy, dim=-1), dim=-1) * unit(p, dim=-1)).sum(-1).abs()
    good = (full > .6) & (spread < .05 + .02 * e) & (e > .3) & (e < reach) & (steep > .12)
    return torch.where(good, e, 0.)


def room_cameras(solid, job):
    lo, hi = zone_bounds(job)
    c = job.get('cameras', {})
    heights = c.get('heights') or [h for h in [.3, .75, 1.6, 2.6, *np.arange(4.5, 60, 2)] if lo[2] < h < hi[2] - .5]
    step = c.get('step', 1.2)
    spots = camera_spots(solid, job, heights, step, c.get('free', .38))
    tilt, out = (-22, 8, 28), []
    for i, p in enumerate(spots):
        off = (i * 37) % 60
        out += [(p, off + 60 * j, tilt[(j + i) % 3]) for j in range(6)] + [(p, off, -65), (p, off + 180, 62)]
    return out


def close_cameras(solid, job):
    boxes = [o['box'] for o in job.get('objects', [])]
    seen = solid[np.any([box_test(solid, b, -.1) for b in boxes], 0)] if boxes else solid[solid[:, 2] < 1.6]
    seen = seen[seen[:, 2] > .05]
    if not len(seen):
        raise SystemExit('There is nothing solid in the boxes of "objects".')
    top, out = min(float(seen[:, 2].max()), 4.), []
    seen = seen[::max(1, len(seen) // 60000)]
    for h, tilt in ((.4, 4), (.85, -12), (1.35, -30), *(((t, -20) for t in np.arange(2.2, top + .5, .9)))):
        spots = camera_spots(solid, job, [h], job.get('cameras', {}).get('close_step', .55), .28, .9 if not boxes else 2., seed=7)
        for p in spots:
            d = seen - p
            near = np.linalg.norm(d, axis=1) < 2.2
            if near.sum() < 20:
                continue
            count = np.histogram(np.degrees(np.arctan2(d[near, 0], d[near, 1])), 8, (-180, 180))[0]
            out += [(p, -157.5 + 45 * b, tilt) for b in np.argsort(-count)[:4] if count[b] > 5]
    return out


def front_cameras(job, names):
    out = []
    for n in names:
        q = job['planes'][n]
        axis, side = AXES[q['axis']], q['side']
        (u0, u1), (v0, v1) = [q['within']['xyz'[i]] for i in OTHER[axis]]
        for far in (1.6, 2.5):
            for u in np.arange(u0 + .2, u1, .5):
                for v in np.arange(v0 + .3, v1, .65):
                    p = np.zeros(3)
                    p[axis], p[OTHER[axis][0]], p[OTHER[axis][1]] = q.get('at', q['near']) + side * far, u, v
                    if in_zones(p[None], job, .15)[0]:
                        out.append((p, {(0, 1): 270, (0, -1): 90, (1, 1): 180, (1, -1): 0}.get((axis, side), 0), 0 if axis < 2 else -89.9 * side))
    return out


def main():
    if len(sys.argv) < 3 or sys.argv[2] not in ('room', 'close', 'front'):
        raise SystemExit(__doc__)
    import torch
    start, work, kind = time.time(), sys.argv[1], sys.argv[2]
    job = read_job(work)
    g = load_splat(job)
    inner = for_depth(g, job)
    solid = solid_points(g, job)
    cams = room_cameras(solid, job) if kind == 'room' else close_cameras(solid, job) if kind == 'close' else front_cameras(job, sys.argv[3:])
    if not cams:
        raise SystemExit('No place for a camera was found: the zones are too small, or "free" in "cameras" is too big.')
    w, h = 1024, 768
    k = lens(w, h, {'room': 88, 'close': 75, 'front': 60}[kind])
    reach = min(job.get('reach', 7), 3.5) if kind == 'close' else job.get('reach', 7)
    say(start, len(cams), 'views, reach', reach, 'm')
    ms, color, depth = [], torch.empty((len(cams), h, w, 3), dtype=torch.uint8), torch.zeros((len(cams) if kind != 'front' else 0, h, w), dtype=torch.int32).short()
    for i, (p, yaw, pitch) in enumerate(cams):
        m = look(p, yaw, pitch)
        ms.append(m)
        color[i] = draw_splat(g, m, k, w, h, job).cpu()
        if kind != 'front':
            depth[i] = (layer_depth(inner, m, k, w, h, job, reach) / DEPTH_UNIT).round().clamp(0, 32767).short().cpu()
        if i % 200 == 199:
            say(start, i + 1, 'views')
    path = part(work, 'frames', kind + '.pt')
    torch.save(dict(M=np.stack(ms), K=k, rgb=color, dep=depth), path)
    if kind != 'front':
        share = float((depth[::max(1, len(depth) // 60)] > 0).float().mean())
        say(start, 'pixels with a clear depth: %.0f %%%s' % (100 * share, '' if share > .5 else '   ATTENTION: low. Junk in the zones, wrong scale, or "reach" too short'))
    say(start, 'written:', path)


if __name__ == '__main__':
    main()
