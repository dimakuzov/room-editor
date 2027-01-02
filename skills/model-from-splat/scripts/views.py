#!/usr/bin/env python3
"""Pictures of the splat, to look and to read coordinates. Needs the graphics card.

    views.py WORK tour                                   a sheet: free places inside of the zones, four directions each
    views.py WORK eye x y z yaw pitch [fov]              one view. yaw 0 looks along +y, 90 along +x; pitch above 0 looks up
    views.py WORK slice top     z0 z1  x0 x1 y0 y1       seen from above, only what lies between the heights z0 and z1
    views.py WORK slice bottom  z0 z1  x0 x1 y0 y1       a ceiling or vault seen from below (x is mirrored back)
    views.py WORK slice +x      x0 x1  y0 y1 z0 z1       an elevation: looking along +x at what lies between x0 and x1; also -x, +y, -y

A slice has no perspective, its grid has the coordinates of job.json. Take thin slices: 0.1 to 0.3 m. Writes into WORK/pictures and prints the name.
"""
# Complete by itself: run it from anywhere, unchanged.
from PIL import Image
from PIL import ImageDraw
import json
import math
import os
import sys

import numpy as np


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


def tour(work, job, g):
    solid = solid_points(g, job)
    lo, hi = zone_bounds(job)
    spots = camera_spots(solid, job, [min(1.6, (lo[2] + hi[2]) / 2 + .2)], max(1., float(max(hi[:2] - lo[:2])) / 12), .4)
    if not len(spots):
        raise SystemExit('No free place was found. Check zones in job.json: [x0, x1, y0, y1, z0, z1].')
    chosen = [int(np.linalg.norm(spots - spots.mean(0), axis=1).argmin())]
    while len(chosen) < min(10, len(spots)):        # far from each other
        chosen.append(int(np.min([np.linalg.norm(spots - spots[i], axis=1) for i in chosen], 0).argmax()))
    for s in range(0, len(chosen), 5):
        rows = chosen[s:s + 5]
        sheet = Image.new('RGB', (4 * 480, len(rows) * 320))
        d = ImageDraw.Draw(sheet)
        for r, i in enumerate(rows):
            for c in range(4):
                sheet.paste(Image.fromarray(draw_splat(g, look(spots[i], 90 * c, -5), lens(480, 320, 95), 480, 320, job).cpu().numpy()), (c * 480, r * 320))
                d.text((c * 480 + 5, r * 320 + 4), 'eye %.1f %.1f %.1f  yaw %d' % (*spots[i], 90 * c), fill=(255, 60, 0))
        path = part(work, 'pictures', 'tour_%d.png' % (s // 5))
        sheet.save(path)
        print('written:', path)


def cut(work, job, g, side, v):
    import torch
    a0, a1, u0, u1, v0, v1 = v
    axis = 2 if side in ('top', 'bottom') else 'xy'.index(side[1])
    sign = {'top': -1, 'bottom': 1}.get(side, 1 if side[0] == '+' else -1)
    f = np.zeros(3)
    f[axis] = sign
    down = np.array([0, -1, 0.]) if axis == 2 else np.array([0, 0, -1.])
    right = np.cross(down, f)
    m = np.eye(4)
    m[:3, :3] = np.stack([right, down, f])
    far = 100.
    m[:3, 3] = -m[:3, :3] @ (f * ((a0 if sign > 0 else a1) * sign - 1))
    p = to_room(g['means'], job)
    other = [i for i in range(3) if i != axis]
    k = (p[:, axis] > a0) & (p[:, axis] < a1) & (p[:, other[0]] > u0 - 1) & (p[:, other[0]] < u1 + 1) & (p[:, other[1]] > v0 - 1) & (p[:, other[1]] < v1 + 1)
    if not k.any():
        raise SystemExit('There is nothing in this slice.')
    ppm = min(300., 1700 / (u1 - u0), 1300 / (v1 - v0))
    w, h, flip = int((u1 - u0) * ppm), int((v1 - v0) * ppm), right[other[0]] < 0
    start = -u1 if flip else u0
    s = room_scale(job)             # an orthographic camera does not shrink by distance, so the scale goes into the lens
    part_g = {n: x[k] for n, x in g.items()}
    picture, _ = raster(part_g, splat_camera(m, job), [[ppm * s, 0, -start * ppm], [0, ppm * s, v1 * ppm], [0, 0, 1]], w, h, colors=part_g['colors'][:, :1], sh_degree=0, camera_model='ortho', near_plane=.01, far_plane=far / s)
    a = (picture.clamp(0, 1) * 255).byte().cpu().numpy()
    im = Image.fromarray(a[:, ::-1].copy() if flip else a)          # the coordinate always grows to the right
    d = ImageDraw.Draw(im)
    step = next(t for t in (.1, .25, .5, 1, 2, 5) if t * ppm > 45)
    for t in np.arange(np.ceil(u0 / step) * step, u1, step):
        d.line(((t - u0) * ppm, 0, (t - u0) * ppm, h), fill=(0, 170, 190))
        d.text(((t - u0) * ppm + 2, h - 12), '%g' % round(t, 2), fill=(255, 0, 80))
    for t in np.arange(np.ceil(v0 / step) * step, v1, step):
        d.line((0, (v1 - t) * ppm, w, (v1 - t) * ppm), fill=(0, 170, 190))
        d.text((2, (v1 - t) * ppm + 1), '%g' % round(t, 2), fill=(255, 0, 80))
    d.text((60, 2), '%s %g to %g%s' % (side, a0, a1, '   MIRRORED left to right' if flip else ''), fill=(255, 120, 0))
    path = part(work, 'pictures', 'slice_%s_%g_%g.png' % (side.replace('+', 'plus_').replace('-', 'minus_'), a0, a1))
    im.save(path)
    print('written:', path)


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    work, what, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
    job = read_job(work)
    if what == 'tour':
        tour(work, job, load_splat(job))
    elif what == 'eye' and len(rest) in (5, 6):
        v = [float(x) for x in rest] + [80.][:6 - len(rest)]
        path = part(work, 'pictures', 'eye_%s.png' % '_'.join('%g' % x for x in v[:5]))
        Image.fromarray(draw_splat(load_splat(job), look(v[:3], v[3], v[4]), lens(1400, 1000, v[5]), 1400, 1000, job).cpu().numpy()).save(path)
        print('written:', path, '' if in_zones(np.array([v[:3]]), job)[0] else '   (the eye is outside of the zones)')
    elif what == 'slice' and len(rest) == 7 and rest[0] in ('top', 'bottom', '+x', '-x', '+y', '-y'):
        cut(work, job, load_splat(job), rest[0], [float(x) for x in rest[1:]])
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
