#!/usr/bin/env python3
"""Pictures of the splat, to look and to read coordinates. Needs the graphics card.

    views.py WORK tour                                   a sheet: free places inside of the zones, four directions each
    views.py WORK eye x y z yaw pitch [fov]              one view. yaw 0 looks along +y, 90 along +x; pitch above 0 looks up
    views.py WORK slice top     z0 z1  x0 x1 y0 y1       seen from above, only what lies between the heights z0 and z1
    views.py WORK slice bottom  z0 z1  x0 x1 y0 y1       a ceiling or vault seen from below (x is mirrored back)
    views.py WORK slice +x      x0 x1  y0 y1 z0 z1       an elevation: looking along +x at what lies between x0 and x1; also -x, +y, -y

A slice has no perspective, its grid has the coordinates of job.json. Take thin slices: 0.1 to 0.3 m. Writes into WORK/pictures and prints the name.
"""
import sys

import numpy as np
from PIL import Image, ImageDraw

from splatlib import camera_spots, draw_splat, in_zones, lens, load_splat, look, part, raster, read_job, room_scale, solid_points, splat_camera, to_room, zone_bounds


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
