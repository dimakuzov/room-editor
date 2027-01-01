#!/usr/bin/env python3
"""Optional: cuts a flat piece of a wall, the floor or the ceiling out of the scan as a texture.

python3 texture.py work_folder wall-2 0.4 1.0 1.2 1.8 bricks.png       (along from-to, height from-to, in metres)
python3 texture.py work_folder floor -0.5 0.5 0.2 1.0 floor.png        (x from-to, z from-to)

Prints what to write into room.json. The piece is mirrored, so that it repeats without seams. Choose a clean place in the
picture of the wall: no holes, shadows, things. A phone scan is blurred, so this suits big patterns only.
"""
import os
import sys

import numpy as np

from roomlib import load_room


def main():
    if len(sys.argv) != 8:
        raise SystemExit(__doc__)
    folder, name, u0, u1, v0, v1, file = sys.argv[1], sys.argv[2], *map(float, sys.argv[3:7]), os.path.basename(sys.argv[7])
    room = load_room(os.path.join(folder, 'room.json'))
    with np.load(os.path.join(folder, 'aligned.npz')) as f:
        points, normals, colors = f['points'], f['normals'].astype(np.float32), f['colors'].astype(float)
    if name in room.by_id:
        w = room.by_id[name]
        u, v, out = w.locate(points)
        k = (np.abs(out) < .06) & (normals[:, 0] * w.normal[0] + normals[:, 2] * w.normal[1] > .7)
    elif name in ('floor', 'ceiling'):
        u, v, level = points[:, 0], -points[:, 2], 0 if name == 'floor' else room.height
        v0, v1 = -v1, -v0
        k = (np.abs(points[:, 1] - level) < .05) & (np.abs(normals[:, 1]) > .8)
    else:
        raise SystemExit('unknown surface ' + name)
    k &= (u >= u0) & (u < u1) & (v >= v0) & (v < v1)
    density = k.sum() / max((u1 - u0) * (v1 - v0), 1e-6)
    scale = min(300, max(30, np.sqrt(density / 3)))
    w, h = max(2, int((u1 - u0) * scale)), max(2, int((v1 - v0) * scale))
    i = ((v1 - v[k]) * scale).astype(int).clip(0, h - 1) * w + ((u[k] - u0) * scale).astype(int).clip(0, w - 1)
    n = np.bincount(i, minlength=w * h)
    if (n == 0).mean() > .25:
        raise SystemExit('%d %% of this piece was not scanned, choose another one.' % (100 * (n == 0).mean()))
    a = np.stack([np.bincount(i, colors[k, c], minlength=w * h) for c in range(3)], -1) / np.maximum(n, 1)[:, None]
    a, empty = a.reshape(h, w, 3), (n == 0).reshape(h, w)
    while empty.any():              # small gaps take the mean of their neighbours
        q = np.pad(np.dstack([a * ~empty[..., None], ~empty]), ((1, 1), (1, 1), (0, 0)))
        s = sum(np.roll(q, (dy, dx), (0, 1)) for dy in (-1, 0, 1) for dx in (-1, 0, 1))[1:-1, 1:-1]
        fill = empty & (s[..., 3] > 0)
        a[fill] = s[fill][:, :3] / s[fill][:, 3:]
        empty &= ~fill
    # Slow changes of brightness are light and are divided out.
    y, x = np.mgrid[-1:1:h * 1j, -1:1:w * 1j]
    b = np.stack([np.ones_like(x), x, y, x * x, y * y, x * y], -1).reshape(-1, 6)
    c = np.linalg.lstsq(b, np.log(a.mean(2).reshape(-1) + 1), rcond=None)[0]
    c[0] = 0
    light = np.exp(b @ c).reshape(h, w, 1)
    mean = np.median(a.reshape(-1, 3), 0)
    a = a / light
    a = np.clip(a * mean / np.maximum(np.median(a.reshape(-1, 3), 0), 1), 0, 255).astype(np.uint8)
    a = np.concatenate([a, a[:, ::-1]], 1)
    a = np.concatenate([a, a[::-1]], 0)
    from PIL import Image
    Image.fromarray(a).save(os.path.join(folder, file))
    print('"%s": {"color": "#%02X%02X%02X", "texture": {"image": "%s", "size": [%.3f, %.3f]}}' % (name, *a.reshape(-1, 3).mean(0).astype(int), file, 2 * (u1 - u0), 2 * (v1 - v0)))


if __name__ == '__main__':
    main()
