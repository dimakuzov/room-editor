#!/usr/bin/env python3
"""Unwraps the meshes and paints them with the colors of the splat.

    bake.py WORK architecture [size]      after build_pieces.py and objects.py; 8192 pixels if no size is given
    bake.py WORK objects [size]           after objects.py

Each texel takes the color of the views that really see it, straight and near ones count most. Views of "frames front" win on flat surfaces:
pictures on walls become sharp. What no view saw continues the color beside it; the share is printed for every object, tell the user.
The light of the scan stays in the texture. Writes WORK/mesh/<which>_uv.npz and WORK/mesh/<which>.jpg.
"""
# Complete by itself: run it from anywhere, unchanged.
from PIL import Image
import json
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


def gpu():
    import torch
    return 'cuda' if torch.cuda.is_available() else 'cpu'


def edge_list(f):
    return np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])


def parts_of(f, n):
    """A number for every vertex: which connected piece it belongs to."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = edge_list(f)
    return connected_components(coo_matrix((np.ones(len(e), np.int8), (e[:, 0], e[:, 1])), (n, n)), directed=False)[1]


def face_normals(v, f):
    """Unit normals and areas."""
    c = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    a = np.linalg.norm(c, axis=1)
    return c / np.maximum(a, 1e-20)[:, None], a / 2


def neighbours(f, n):
    """Pairs of triangles that share an edge, and how often each edge is used."""
    e = np.sort(edge_list(f), 1).astype(np.int64)
    _, i, c = np.unique(e[:, 0] * n + e[:, 1], return_inverse=True, return_counts=True)
    o = np.argsort(i, kind='stable')
    first = np.r_[0, np.cumsum(c)[:-1]][c == 2]
    t = np.tile(np.arange(len(f)), 3)[o]
    return np.stack([t[first], t[first + 1]], 1), c, e[o][np.r_[0, np.cumsum(c)[:-1]]]


def ray_scene(v, f):
    """A mesh to measure against with open3d."""
    import open3d as o3d
    s = o3d.t.geometry.RaycastingScene()
    s.add_triangles(o3d.core.Tensor(np.array(v, np.float32)), o3d.core.Tensor(np.array(f, np.uint32)))
    return s


def shoot(scan, m, k, w, h):
    """What a camera sees of a mesh: depth along the view (0 = nothing), triangle, place in it, normal, direction."""
    import open3d as o3d
    r = scan.create_rays_pinhole(o3d.core.Tensor(np.array(k, float)), o3d.core.Tensor(np.array(m, float)), w, h)
    a, d = scan.cast_rays(r), r.numpy()[..., 3:]
    t = a['t_hit'].numpy()
    z = np.where(np.isfinite(t), t * (d @ np.asarray(m)[2, :3]), 0).astype(np.float32)
    return z, a['primitive_ids'].numpy().astype(np.int64), a['primitive_uvs'].numpy(), a['primitive_normals'].numpy(), d / np.linalg.norm(d, axis=-1, keepdims=True)


def say(start, *what):
    print('%6.0f s ' % (time.time() - start), *what, flush=True)


def pack(wh, size, pad):
    """Scale and places of rectangles in a square, by rows."""
    order = np.argsort(-wh[:, 1], kind='stable')

    def rows(s):
        w = np.ceil(wh * s).astype(int) + 2 * pad
        if w[:, 0].max() > size:
            return None
        at, x, y, h = np.zeros((len(wh), 2), int), 0, 0, 0
        for i in order:
            if x + w[i, 0] > size:
                x, y, h = 0, y + h, 0
            h = h or w[i, 1]
            if y + h > size:
                return None
            at[i] = x, y
            x += w[i, 0]
        return at
    lo, hi, best = 0., 4000., None
    for _ in range(18):
        s = (lo + hi) / 2
        r = rows(s)
        if r is None:
            hi = s
        else:
            lo, best = s, r
    if best is None:
        raise SystemExit('Too many pieces for this texture, take a bigger size.')
    return lo, best


def atlas(uv, chart, size, pad):
    n = chart.max() + 1
    lo, hi = np.full((n, 2), 1e9), np.full((n, 2), -1e9)
    np.minimum.at(lo, chart, uv.min(1))
    np.maximum.at(hi, chart, uv.max(1))
    uv, wh = uv - lo[chart][:, None], hi - lo
    lie = wh[:, 1] > wh[:, 0]
    uv[lie[chart]] = uv[lie[chart]][..., ::-1]
    wh[lie] = wh[lie][:, ::-1]
    s, at = pack(wh, size, pad)
    print('%d charts, one texel is %.1f mm' % (n, 1000 / s))
    return (uv * s + at[chart][:, None] + pad) / size


def unwrap(v, f):
    """Charts by main direction, for free shapes: smoothed normals, then a vote of the neighbours."""
    n, a = face_normals(v, f)
    i, j = neighbours(f, len(v))[0].T
    s = n * a[:, None]
    for _ in range(14):
        q = s.copy()
        np.add.at(q, i, s[j])
        np.add.at(q, j, s[i])
        s = q / 4
    way = np.concatenate([np.eye(3), -np.eye(3)])[[0, 3, 1, 4, 2, 5]]
    own = n @ way.T
    label, rows = (s @ way.T).argmax(1), np.arange(len(f))
    bad = own[rows, label] < .25
    label[bad] = own[bad].argmax(1)
    for _ in range(6):
        votes = np.zeros((len(f), 6), np.int8)
        np.add.at(votes, (i, label[j]), 1)
        np.add.at(votes, (j, label[i]), 1)
        m = votes.argmax(1)
        label = np.where((votes[rows, m] >= 2) & (own[rows, m] > .3), m, label)
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    k = label[i] == label[j]
    chart = connected_components(coo_matrix((np.ones(k.sum(), np.int8), (i[k], j[k])), (len(f),) * 2), directed=False)[1]
    axes = np.array([[1, 2], [1, 2], [0, 2], [0, 2], [0, 1], [0, 1]])[label]
    return np.stack([np.take_along_axis(v[f], np.repeat(axes[:, None, t:t + 1], 3, 1), 2)[..., 0] for t in (0, 1)], -1), chart


def texels(uv, size, slack):
    """Triangle and place in it for every texel."""
    import torch
    u = torch.tensor(uv, dtype=torch.float32, device=gpu()) * size
    face, place = torch.full((size * size,), -1, dtype=torch.int32, device=u.device), torch.zeros(size * size, 2, device=u.device)
    lo, hi = (u.amin(1) - .5).floor().clamp(0, size - 1).long(), (u.amax(1) + .5).ceil().clamp(0, size - 1).long()
    a, b, c = u[:, 0], u[:, 1], u[:, 2]
    area = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])

    def fill(i, x, y):
        q, r, t, s = a[i][:, None], b[i][:, None], c[i][:, None], area[i][:, None]
        k = ((r[..., 1] - t[..., 1]) * (x + .5 - t[..., 0]) + (t[..., 0] - r[..., 0]) * (y + .5 - t[..., 1])) / s
        l = ((t[..., 1] - q[..., 1]) * (x + .5 - t[..., 0]) + (q[..., 0] - t[..., 0]) * (y + .5 - t[..., 1])) / s
        ok = (k > -slack) & (l > -slack) & (k + l < 1 + slack) & (x < size) & (y < size)
        o = (y * size + x)[ok]
        face[o] = i[:, None].expand_as(x)[ok].int()
        place[o] = torch.stack([k[ok], l[ok]], 1)
    m, before, usable = (hi - lo + 1).amax(1), 0, area.abs() > 1e-9
    for n in (4, 8, 16, 32, 64, 128, 256):
        g = torch.stack(torch.meshgrid(*[torch.arange(n, device=u.device)] * 2, indexing='ij'), -1).reshape(-1, 2)
        for i in ((m > before) & (m <= n) & usable).nonzero()[:, 0].split(max(1, 20_000_000 // (n * n))):
            p = lo[i][:, None] + g[None]
            fill(i, p[..., 0], p[..., 1])
        before = n
    for i in ((m > 256) & usable).nonzero()[:, 0].tolist():
        for y0 in range(int(lo[i, 1]), int(hi[i, 1]) + 1, 1024):
            y, x = torch.meshgrid(torch.arange(y0, min(y0 + 1024, int(hi[i, 1]) + 1), device=u.device), torch.arange(int(lo[i, 0]), int(hi[i, 0]) + 1, device=u.device), indexing='ij')
            fill(torch.tensor([i], device=u.device), x.reshape(1, -1), y.reshape(1, -1))
    return face, place


class Paint:
    def __init__(self, p, n, behind, flat):
        import torch
        self.p, self.n, self.behind, self.flat = p, n, behind, flat
        self.color, self.weight = torch.zeros(len(p), 3, device=p.device), torch.zeros(len(p), device=p.device)

    def view(self, m, k, picture, depth, strong=1.):
        """depth in metres, 0 = not clear. A solid plane is not hidden by a scan that lies behind it: behind."""
        import torch
        fn = torch.nn.functional
        dev, (h, w) = self.p.device, depth.shape
        m, depth = torch.tensor(m, dtype=torch.float32, device=dev), depth.to(dev)
        picture = picture.to(dev).float().permute(2, 0, 1)[None]
        r = 3 if self.flat else 2           # a texel right beside something nearer would get its color
        near = -fn.max_pool2d(-torch.where(depth > 0, depth, 99.)[None, None], 2 * r + 1, 1, r)[0, 0].view(-1)
        eye, line = -m[:3, :3].T @ m[:3, 3], depth.reshape(-1)
        for s in torch.arange(len(self.p), device=dev).split(16_000_000):
            q = self.p[s] @ m[:3, :3].T + m[:3, 3]
            d = q[:, 2]
            x, y = q[:, 0] / d * k[0][0] + w / 2, q[:, 1] / d * k[1][1] + h / 2
            j = ((d > .3) & (d < 32) & (x > 4) & (x < w - 4) & (y > 4) & (y < h - 4)).nonzero()[:, 0]
            if not len(j):
                continue
            d, o = d[j], y[j].long() * w + x[j].long()
            e = line[o]
            limit = .055 + .012 * d if self.flat else .02 + .008 * d
            free = near[o] > d - limit - .03 * d
            seen = (e > 0) & (d - e < limit) & (e - d < limit + self.behind[s][j]) & free
            weak = (e == 0) & (near[o] > d - limit)
            ok = seen | weak
            j, seen = j[ok], seen[ok]
            if not len(j):
                continue
            t = s[j]
            ray = self.p[t] - eye
            far = ray.norm(dim=1)
            u = (-(ray / far[:, None] * self.n[t]).sum(1)).clamp_min(0) / far.clamp_min(.6)
            u = u ** 6 * torch.where(seen, 1., 1e-4) * strong
            c = fn.grid_sample(picture, torch.stack([x[j] / w * 2 - 1, y[j] / h * 2 - 1], 1)[None, None], align_corners=False)[0, :, 0].T
            self.color.index_add_(0, t, c * u[:, None])
            self.weight.index_add_(0, t, u)


def spread(color, known, size):
    """Fills empty texels from coarser and coarser pictures."""
    import torch
    fn = torch.nn.functional
    a, w = color.view(size, size, 3).permute(2, 0, 1)[None], known.view(1, 1, size, size)
    level = [(a * w, w)]
    while level[-1][0].shape[-1] > 4:
        a, w = (fn.avg_pool2d(t, 2) * 4 for t in level[-1])
        level.append((a / w.clamp_min(1e-8) * w.clamp(max=1), w.clamp(max=1)))
    now = level[-1][0] / level[-1][1].clamp_min(1e-8)
    for a, w in level[-2::-1]:
        now = a + fn.interpolate(now, scale_factor=2, mode='bilinear', align_corners=False) * (1 - w)
    return now[0].permute(1, 2, 0).reshape(-1, 3)


def main():
    if len(sys.argv) not in (3, 4) or sys.argv[2] not in ('architecture', 'objects'):
        raise SystemExit(__doc__)
    import torch
    start, work, which = time.time(), sys.argv[1], sys.argv[2]
    size, flat = int(sys.argv[3]) if len(sys.argv) == 4 else 8192, which == 'architecture'
    if size & (size - 1):
        raise SystemExit('The size must be a power of two: 2048, 4096, 8192.')
    with np.load(part(work, 'mesh', which + '.npz')) as z:
        a = {k: z[k] for k in z.files}
    v, f = a['v'].astype(float), a['f'].astype(np.int64)
    uv, chart = (a['uv'], a['chart']) if flat else unwrap(v, f)
    uv = atlas(uv.astype(float), chart, size, 4 if flat else 2)
    np.savez(part(work, 'mesh', which + '_uv.npz'), v=a['v'], f=a['f'], uv=uv.astype(np.float32), own=a['own'], names=a['names'], smooth=a['smooth'] if flat else np.ones(len(f), bool))
    face, place = texels(uv, size, .001 if flat else .02)
    t = (face >= 0).nonzero()[:, 0]
    k, l = face[t].long(), place[t]
    tri = torch.tensor(v[f], dtype=torch.float32, device=t.device)
    p = tri[k, 0] * l[:, :1] + tri[k, 1] * l[:, 1:] + tri[k, 2] * (1 - l.sum(1, keepdim=True))
    del face, place, l, tri
    solid = .35 if flat else 0.
    paint = Paint(p, torch.tensor(face_normals(v, f)[0], dtype=torch.float32, device=t.device)[k], torch.full((len(t),), solid, device=t.device), flat)
    say(start, '%.0f %% of the texture is used' % (100 * len(t) / size ** 2))
    for name in ('room',) if flat else ('room', 'close'):
        path = part(work, 'frames', name + '.pt')
        if os.path.exists(path):
            fr = torch.load(path, weights_only=False, mmap=True)
            for i in range(len(fr['M'])):
                paint.view(fr['M'][i], fr['K'], fr['rgb'][i], fr['dep'][i].float() * DEPTH_UNIT)
            say(start, 'views of', name)
    path = part(work, 'frames', 'front.pt')
    if flat and os.path.exists(path):           # visibility from the finished model: the depth of splats is poor on even paint
        both_v, both_f = [v], [f]
        other = part(work, 'mesh', 'objects.npz')
        if os.path.exists(other):
            with np.load(other) as z:
                both_v.append(z['v']), both_f.append(z['f'] + len(v))
        rays = ray_scene(np.concatenate(both_v), np.concatenate(both_f))
        fr = torch.load(path, weights_only=False, mmap=True)
        for i in range(len(fr['M'])):
            paint.view(fr['M'][i], fr['K'], fr['rgb'][i], torch.tensor(shoot(rays, fr['M'][i], fr['K'], *fr['rgb'].shape[2:0:-1])[0]), 1e4)
        say(start, 'views of front')
    good = paint.weight > 1e-9
    own, piece = torch.tensor(a['own'], device=t.device).long()[k], torch.tensor(chart, device=t.device).long()[k]
    share = lambda g: torch.zeros(int(g.max()) + 1, device=t.device).index_add_(0, g, good.float()) / torch.bincount(g).clamp_min(1)
    by_object, by_chart = share(own), share(piece)
    print('texels that no view saw: %.1f %%' % (100 * float(1 - good.float().mean())))
    low = [(a['names'][i][0], float(s)) for i, s in enumerate(by_object.tolist()) if s < .7 and bool((own == i).any())]
    if low:
        print('mostly or partly invented color:', ', '.join('%s (%.0f %% seen)' % (n, 100 * s) for n, s in sorted(low, key=lambda x: x[1])[:30]))
    color, known = torch.zeros(size * size, 3, device=t.device), torch.zeros(size * size, device=t.device)
    color[t[good]], known[t[good]] = (paint.color / paint.weight.clamp_min(1e-20)[:, None])[good], 1
    average = lambda g, n: torch.zeros(n, 3, device=t.device).index_add_(0, g[good], color[t[good]]) / torch.bincount(g[good], minlength=n).clamp_min(1)[:, None]
    of_object = torch.zeros(len(by_chart), dtype=torch.long, device=t.device)
    of_object[piece] = own
    even = torch.where(by_chart[:, None] > .01, average(piece, len(by_chart)), average(own, len(by_object))[of_object])
    hidden = ~good & (by_chart[piece] < .35)        # a hardly seen piece gets one even color
    color = spread(color, known, size)
    color[t[hidden]] = even[piece[hidden]]
    path = part(work, 'mesh', which + '.jpg')
    Image.fromarray(color.clamp(0, 255).byte().view(size, size, 3).cpu().numpy()).save(path, quality=93, subsampling=0)
    say(start, 'written:', path)


if __name__ == '__main__':
    main()
