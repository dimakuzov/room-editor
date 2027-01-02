#!/usr/bin/env python3
"""The same camera three times: the splat, the model with its texture, the model in grey with its triangles.

    side_by_side.py WORK                            8 views taken from "frames room", spread over the scene
    side_by_side.py WORK x y z yaw pitch [fov]      one view of your choice, needs the graphics card for the splat

Look at every picture yourself. Grey shows burrs, waves and double walls that the texture hides. Writes WORK/pictures/compare_*.png.
"""
import os
import sys

import numpy as np
from PIL import Image

from splatlib import draw_splat, grey_view, lens, load_splat, look, part, ray_scene, read_job, shoot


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
