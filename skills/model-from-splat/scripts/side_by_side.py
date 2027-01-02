#!/usr/bin/env python3
"""The same camera three times: the splat, the model with its texture, the model in grey with its triangles.

    side_by_side.py WORK                            8 views taken from "frames room", spread over the scene
    side_by_side.py WORK x y z yaw pitch [fov]      one view of your choice, needs the graphics card for the splat

Look at every picture yourself. Grey shows burrs, waves and double walls that the texture hides. Writes WORK/pictures/compare_*.png.
"""
# Complete by itself: run it from anywhere, unchanged.
from PIL import Image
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


def grey_view(hit, wire=False):
    z, _, uv, n, d = hit
    a = np.where(z > 0, np.abs((n * d).sum(-1)) * 140 + 60 + 35 * np.abs(n[..., 0]), 0)
    a = np.repeat(a[..., None], 3, -1)
    if wire:
        a[(z > 0) & (np.minimum(np.minimum(uv[..., 0], uv[..., 1]), 1 - uv.sum(-1)) < .04)] *= .45
    a[z <= 0] = 40, 20, 90
    return a.clip(0, 255).astype(np.uint8)


def main():
    if len(sys.argv) not in (2, 7, 8):
        raise SystemExit(__doc__)
    work = sys.argv[1]
    v, f, uv, which, texture, n = [], [], [], [], [], 0
    for name in ('architecture', 'objects'):
        path = part(work, 'mesh', name + '_uv.npz')
        if os.path.exists(path):
            with np.load(path) as z:
                v.append(z['v']), f.append(z['f'] + n), uv.append(z['uv']), which.append(np.full(len(z['f']), len(texture)))
                n += len(z['v'])
            texture.append(np.asarray(Image.open(part(work, 'mesh', name + '.jpg')).convert('RGB')))
    if not v:
        raise SystemExit('Nothing is baked yet: run bake.py first.')
    rays, uv, which = ray_scene(np.concatenate(v), np.concatenate(f)), np.concatenate(uv), np.concatenate(which)

    def show(m, k, splat, name):
        h, w = splat.shape[:2]
        hit = shoot(rays, m, k, w, h)
        z, t, b = hit[:3]
        ok = z > 0
        t, b = t[ok], b[ok]
        p = uv[t, 0] * (1 - b.sum(1, keepdims=True)) + uv[t, 1] * b[:, :1] + uv[t, 2] * b[:, 1:]
        color = np.full((h, w, 3), 30, np.uint8)
        c = np.zeros((len(t), 3), np.uint8)
        for i, a in enumerate(texture):
            s = which[t] == i
            x, y = (p[s] * a.shape[0]).astype(int).clip(0, a.shape[0] - 1).T
            c[s] = a[y, x]
        color[ok] = c
        path = part(work, 'pictures', 'compare_%s.png' % name)
        Image.fromarray(np.hstack([splat, color, grey_view(hit, True)])).save(path)
        print('written:', path)
    if len(sys.argv) > 2:
        a = [float(x) for x in sys.argv[2:]] + [80.][:8 - len(sys.argv)]
        job, m, k = read_job(work), look(a[:3], a[3], a[4]), lens(1000, 750, a[5])
        show(m, k, draw_splat(load_splat(job), m, k, 1000, 750, job).cpu().numpy(), '_'.join('%g' % x for x in a[:5]))
        return
    import torch
    fr = torch.load(part(work, 'frames', 'room.pt'), weights_only=False, mmap=True)
    flat = np.flatnonzero(np.abs(fr['M'][:, 2, 2]) < .5)
    for i, j in enumerate(flat[np.linspace(0, len(flat) - 1, min(8, len(flat))).astype(int)]):
        show(fr['M'][j], fr['K'], fr['rgb'][j].numpy(), str(i))


if __name__ == '__main__':
    main()
