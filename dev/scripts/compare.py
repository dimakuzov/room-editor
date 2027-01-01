#!/usr/bin/env python3
"""Draws the scan and the model side by side from the same places: from above and from eye level.   python3 compare.py work_folder

Writes work_folder/pictures/compare.png. Works without a scan too, then only the model is drawn.
"""
import os
import sys

import numpy as np

from roomlib import cameras, label, open_room, render, splat_view


def compare(room, points, normals, colors, folder):
    from PIL import Image, ImageDraw
    rows = []
    for name, cam, doll in cameras(room):
        row = [('model, ' + name, render(room, cam, doll))]
        if points is not None:
            k = np.arange(len(points)) if not doll else np.nonzero(points[:, 1] < room.height - .15)[0]
            row.insert(0, ('scan, ' + name, splat_view(points[k], normals[k], colors[k], cam, doll, 3)))
        rows.append(row)
    w, h = rows[0][0][1].shape[1], rows[0][0][1].shape[0]
    im = Image.new('RGB', (w * len(rows[0]), h * len(rows)))
    d = ImageDraw.Draw(im, 'RGBA')
    for j, row in enumerate(rows):
        for i, (name, a) in enumerate(row):
            im.paste(Image.fromarray(a), (i * w, j * h))
            label(d, (i * w + 110, j * h + 18), name)
    im.save(os.path.join(folder, 'compare.png'))


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    folder = sys.argv[1]
    room = open_room(os.path.join(folder, 'room.json'))
    file = os.path.join(folder, 'aligned.npz')
    points = normals = colors = None
    if os.path.exists(file):
        with np.load(file) as f:
            points, normals, colors = f['points'], f['normals'].astype(np.float32), f['colors']
    out = os.path.join(folder, 'pictures')
    os.makedirs(out, exist_ok=True)
    compare(room, points, normals, colors, out)
    print('Written: ' + os.path.join(out, 'compare.png'))


if __name__ == '__main__':
    main()
