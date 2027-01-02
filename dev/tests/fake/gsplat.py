"""Stands in for gsplat on computers without a graphics card: opaque discs, the nearest one wins. Only for test_splat.py."""
import torch

LAST = {}               # one camera is often drawn several times with other colors


def owners(means, scales, m, k, width, height, ortho, near):
    """The nearest disc of every pixel, at half the size."""
    key = (len(means), width, height, tuple(m.flatten().tolist()), tuple(k.flatten().tolist()))
    if key in LAST:
        return LAST[key]
    w, h = (width + 1) // 2, (height + 1) // 2
    p = means @ m[:3, :3].T + m[:3, 3]
    z = p[:, 2]
    d = torch.ones_like(z) if ortho else z
    x, y = (p[:, 0] / d * k[0, 0] + k[0, 2]) / 2, (p[:, 1] / d * k[1, 1] + k[1, 2]) / 2
    r = (1.5 * scales.amax(1) * k[0, 0] / d / 2).clamp(.5, 9)
    ok = ((z > near) & (x > -9) & (x < w + 9) & (y > -9) & (y < h + 9)).nonzero()[:, 0]
    x, y, z, r = x[ok], y[ok], z[ok], r[ok]
    places = []
    for i in range(-9, 10):
        for j in range(-9, 10):
            q = (i * i + j * j <= r * r).nonzero()[:, 0]
            a, b = (x[q] + i).floor().long(), (y[q] + j).floor().long()
            o = (a >= 0) & (a < w) & (b >= 0) & (b < h)
            away = (x[q] - a - .5) ** 2 + (y[q] - b - .5) ** 2
            places.append((b[o] * w + a[o], q[o], away[o]))
    o, q, away = (torch.cat(n) for n in zip(*places))
    best = torch.full((w * h,), 1e9).scatter_reduce_(0, o, z[q], 'amin')
    same = z[q] < best[o] + .1                 # of one surface the disc whose middle is nearest to the pixel
    o, q, away = o[same], q[same], away[same]
    best = torch.full((w * h,), 1e9).scatter_reduce_(0, o, away, 'amin')
    own, first = torch.full((w * h,), -1), away <= best[o]
    own[o[first]] = ok[q[first]]
    own = own.view(h, w).repeat_interleave(2, 0).repeat_interleave(2, 1)[:height, :width].reshape(-1)
    LAST.clear()
    LAST[key] = own
    return own


def rasterization(means, quats, scales, opacities, colors, viewmats, Ks, width, height, sh_degree=None, camera_model='pinhole', near_plane=.05, **more):
    own = owners(means, scales, viewmats[0], Ks[0], width, height, camera_model == 'ortho', near_plane)
    c = colors if sh_degree is None else .5 + .28209479 * colors[:, 0]
    out, hit = torch.zeros(width * height, c.shape[1]), own >= 0
    out[hit] = c[own[hit]].float()
    return out.view(1, height, width, -1), hit.float().view(1, height, width, 1), {}
