#!/usr/bin/env python3
"""Judges the coarse surface place by place and draws a map: what is good enough to model.   quality.py WORK

Measured in cells of 10 cm: how many cameras agree with the surface, how many look through it, how many small solid Gaussians lie there
compared with the BEST part of the same scan, and the share of junk (big faint ones). Low density alone is only a hint, because smooth walls need few
Gaussians; a place is dropped when a second sign comes with it.
Writes WORK/mesh/kept.npz and WORK/pictures/quality.png: green = keep, orange = doubtful, red = drop. Show the picture to the user.
"""
# Complete by itself: run it from anywhere, unchanged.
from PIL import Image
from PIL import ImageDraw
import json
import math
import os
import sys
import time

import numpy as np

DEPTH_UNIT = .001               # metres per step of the 16 bit depth pictures: up to 32 m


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


def edge_list(f):
    return np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])


def parts_of(f, n):
    """A number for every vertex: which connected piece it belongs to."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = edge_list(f)
    return connected_components(coo_matrix((np.ones(len(e), np.int8), (e[:, 0], e[:, 1])), (n, n)), directed=False)[1]


def compact(v, f):
    u, i = np.unique(f, return_inverse=True)
    return v[u], i.reshape(-1, 3).astype(np.int64)


def say(start, *what):
    print('%6.0f s ' % (time.time() - start), *what, flush=True)


WHY = ('good', 'seen by few cameras', 'few Gaussians and a second sign', 'much junk', 'cameras disagree')


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    import torch
    from scipy.ndimage import gaussian_filter
    start, work = time.time(), sys.argv[1]
    job, dev = read_job(work), gpu()
    with np.load(part(work, 'mesh', 'coarse.npz')) as z:
        v, f = z['v'], z['f']
    fr = torch.load(part(work, 'frames', 'room.pt'), weights_only=False, mmap=True)
    p, k, dep = torch.tensor(v, device=dev), fr['K'], fr['dep']
    agree, through = torch.zeros(len(v), device=dev), torch.zeros(len(v), device=dev)
    h, w = dep.shape[1:]
    for i in range(len(dep)):
        m = torch.tensor(fr['M'][i], dtype=torch.float32, device=dev)
        q = p @ m[:3, :3].T + m[:3, 3]
        d = q[:, 2]
        x, y = (q[:, 0] / d * k[0, 0] + w / 2).long(), (q[:, 1] / d * k[1, 1] + h / 2).long()
        ok = (d > .3) & (d < job.get('reach', 7)) & (x >= 0) & (x < w) & (y >= 0) & (y < h)
        e = dep[i].to(dev).view(-1)[y.clamp(0, h - 1) * w + x.clamp(0, w - 1)].float() * DEPTH_UNIT
        ok &= e > 0
        agree += ok & ((e - d).abs() < .025 + .005 * d)
        through += ok & (e - d > .08 + .02 * d)
    agree, through = agree.cpu().numpy(), through.cpu().numpy()
    say(start, 'cameras compared')
    g = load_splat(job)
    x = to_room(g['means'], job)
    k = in_zones(x, job)
    x, o, s = x[k].cpu().numpy(), g['opacities'][k].cpu().numpy(), (g['scales'][k].sort(1).values * room_scale(job)).cpu().numpy()
    del g
    lo, hi = zone_bounds(job)
    lo, n = lo - .3, np.ceil((hi - lo + .6) / .05).astype(int)

    def grid(mask, weight=None):
        a = np.histogramdd(x[mask], [lo[i] + .05 * np.arange(n[i] + 1) for i in range(3)], weights=None if weight is None else weight[mask])[0]
        return gaussian_filter(a.astype(np.float32), 1.5)
    plate = (o > .5) & (s[:, 0] < .012) & (s[:, 2] >= .06) & (s[:, 2] < .35)        # opaque flat discs are smooth painted walls: they count by area
    junk = (((s[:, 2] > .12) & (o < .6)) | ((o < .15) & (s[:, 2] > .04))) & ~plate
    good = ((o > .4) & (s[:, 2] < .06)) | plate
    cell = tuple(((v - lo) / .05).astype(int).clip(0, n - 1).T)
    dense, dirt = grid(good, np.where(plate, np.clip(s[:, 1] * s[:, 2] / .0025, 1, 12), 1).astype(np.float32))[cell], grid(junk)[cell]
    dirt = dirt / (dirt + dense + 1e-3)
    c = ((v - lo) / .1).astype(np.int64)
    _, j = np.unique(c[:, 0] * 10 ** 8 + c[:, 1] * 10 ** 4 + c[:, 2], return_inverse=True)
    mean = lambda a: (np.bincount(j, weights=a) / np.bincount(j))[j]
    views, same, dense, dirt = mean(agree), mean(agree / (agree + through + 1e-3)), mean(dense), mean(dirt)
    best = np.percentile(dense, 90)
    thin = dense < max(1., .08 * best)
    r = np.zeros(len(v), np.int8)
    r[dirt > .15] = 3
    r[thin & ((views < 6) | (same < .9) | (dirt > .06))] = 2
    r[same < .5] = 4
    r[views < 4] = 1
    doubt = (r == 0) & (thin | (views < 10) | (same < .8) | (dirt > .1))
    for i, t in enumerate(WHY):
        print('%5.1f %%  %s' % (100 * (r == i).mean(), t))
    print('%5.1f %%  kept, but doubtful' % (100 * doubt.mean()))
    f = f[(r == 0)[f].all(1)]
    size = np.bincount(parts_of(f, len(v))[f[:, 0]], minlength=len(v))
    label = parts_of(f, len(v))
    f = f[size[label[f[:, 0]]] >= 700]
    np.savez(part(work, 'mesh', 'kept.npz'), **dict(zip(('v', 'f'), compact(v, f.astype(np.int64)))))
    for name, b in job['zones'].items():
        q = (v[:, 0] > b[0]) & (v[:, 0] < b[1]) & (v[:, 1] > b[2]) & (v[:, 1] < b[3]) & (v[:, 2] > b[4]) & (v[:, 2] < b[5])
        if q.any():
            print('zone %-16s keep %3.0f %%, doubtful %3.0f %%, density %3.0f %% of the best part' % (name, 100 * (r[q] == 0).mean(), 100 * doubt[q].mean(), 100 * np.median(dense[q]) / best))
    step = max(.05, float(max(hi[:2] - lo[:2])) / 1400)
    W, H = (np.ceil((hi[:2] - lo[:2] + .6) / step)).astype(int)
    pictures, middle = [], (lo[2] + hi[2]) / 2
    for name, q in (('lower half', v[:, 2] < middle), ('upper half', v[:, 2] >= middle)):
        o = ((hi[1] + .3 - v[q, 1]) / step).astype(int).clip(0, H - 1) * W + ((v[q, 0] - lo[0]) / step).astype(int).clip(0, W - 1)
        a = np.zeros((H * W, 3))
        count = np.bincount(o, minlength=H * W)
        color = np.where((r[q] > 0)[:, None], (215, 40, 40), np.where(doubt[q][:, None], (240, 160, 30), (60, 170, 80)))
        for t in range(3):
            a[:, t] = np.bincount(o, weights=color[:, t], minlength=H * W) / np.maximum(count, 1)
        im = Image.fromarray(a.reshape(H, W, 3).astype(np.uint8))
        scale = max(1, 900 // max(W, H))
        im = im.resize((W * scale, H * scale), 0)
        d = ImageDraw.Draw(im)
        for zone, b in job['zones'].items():
            d.rectangle([(b[0] - lo[0]) / step * scale, (hi[1] + .3 - b[3]) / step * scale, (b[1] - lo[0]) / step * scale, (hi[1] + .3 - b[2]) / step * scale], outline=(255, 255, 255))
            d.text(((b[0] - lo[0]) / step * scale + 4, (hi[1] + .3 - b[3]) / step * scale + 3), zone, fill=(255, 255, 255))
        d.text((6, im.height - 14), name + ', from above. green keep, orange doubtful, red drop', fill=(255, 255, 255))
        pictures.append(im)
    sheet = Image.new('RGB', (pictures[0].width, sum(i.height + 8 for i in pictures)))
    for i, im in enumerate(pictures):
        sheet.paste(im, (0, i * (im.height + 8)))
    sheet.save(part(work, 'pictures', 'quality.png'))
    say(start, 'written: mesh/kept.npz, pictures/quality.png')


if __name__ == '__main__':
    main()
