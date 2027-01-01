#!/usr/bin/env python3
"""Step 1: reads a scan.   python3 read_scan.py scan.glb work_folder [--up z] [--scale 0.01] [--turn 90]

Writes work_folder/aligned.npz (the scan upright, with the floor at 0 and the walls along x and z) and measured.json (height, flat surfaces).
Then run draft_room.py.
"""
# Complete by itself: run it from anywhere, unchanged.
import argparse
import io
import json
import math
import os
import struct

import numpy as np

TYPES = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}
WIDTH = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}


class Scan:
    """All triangles of a GLB in world coordinates: p (n, 3, 3), uv (n, 3, 2), material (n,)."""

    def __init__(self, path):
        with open(path, 'rb') as f:
            b = f.read()
        if b[:4] != b'glTF' or struct.unpack('<I', b[4:8])[0] != 2:
            raise SystemExit('%s is not a GLB file (binary glTF 2.0). Export the scan as GLB.' % path)
        at, chunks = 12, []
        while at + 8 <= len(b):
            n, kind = struct.unpack('<II', b[at:at + 8])
            chunks.append((kind, b[at + 8:at + 8 + n]))
            at += 8 + n
        d, self.bin = json.loads(chunks[0][1]), next((c for k, c in chunks if k == 0x004E4942), b'')
        bad = [e for e in d.get('extensionsRequired', []) if 'draco' in e or 'meshopt' in e or 'quantization' in e]
        if bad:
            raise SystemExit('The GLB is compressed (%s). Export it without compression, or open it in Blender and export it again.' % ', '.join(bad))
        self.d, self.images = d, {}
        parts, uvs, mats = [], [], []

        def visit(i, m):
            node = d['nodes'][i]
            m = m @ self.matrix(node)
            for prim in d['meshes'][node['mesh']]['primitives'] if 'mesh' in node else ():
                if prim.get('mode', 4) != 4 or 'POSITION' not in prim['attributes']:
                    continue
                v = self.accessor(prim['attributes']['POSITION']).astype(np.float64) @ m[:3, :3].T + m[:3, 3]
                k = self.accessor(prim['indices']).reshape(-1).astype(np.int64) if 'indices' in prim else np.arange(len(v))
                k = k[:len(k) // 3 * 3].reshape(-1, 3)
                if np.linalg.det(m[:3, :3]) < 0:
                    k = k[:, ::-1]
                uv = prim['attributes'].get('TEXCOORD_0')
                parts.append(v[k])
                uvs.append(self.accessor(uv).astype(np.float32)[k] if uv is not None else np.zeros((len(k), 3, 2), np.float32))
                mats.append(np.full(len(k), prim.get('material', -1)))
            for c in node.get('children', []):
                visit(c, m)
        for i in d['scenes'][d.get('scene', 0)]['nodes']:
            visit(i, np.eye(4))
        if not parts:
            raise SystemExit('There are no triangles in the file.')
        self.p, self.uv, self.material = np.concatenate(parts), np.concatenate(uvs), np.concatenate(mats)
        self.finish()

    def finish(self):
        """Normals, areas and centres; also after the triangles were moved."""
        n = np.cross(self.p[:, 1] - self.p[:, 0], self.p[:, 2] - self.p[:, 0])
        l = np.linalg.norm(n, axis=1)
        keep = l > 1e-10
        self.p, self.uv, self.material, n, l = self.p[keep], self.uv[keep], self.material[keep], n[keep], l[keep]
        self.n, self.area, self.c = n / l[:, None], l / 2, self.p.mean(1)

    @staticmethod
    def matrix(node):
        if 'matrix' in node:
            return np.array(node['matrix'], float).reshape(4, 4).T
        x, y, z, w = node.get('rotation', (0, 0, 0, 1))
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3], m[:3, 3] = r * np.array(node.get('scale', (1, 1, 1))), node.get('translation', (0, 0, 0))
        return m

    def accessor(self, i):
        a = self.d['accessors'][i]
        w, t = WIDTH[a['type']], np.dtype(TYPES[a['componentType']])
        if 'bufferView' not in a or 'sparse' in a:
            raise SystemExit('The GLB uses sparse data. Open it in Blender and export it again.')
        v = self.d['bufferViews'][a['bufferView']]
        start, step = v.get('byteOffset', 0) + a.get('byteOffset', 0), v.get('byteStride') or w * t.itemsize
        raw = np.frombuffer(self.bin, np.uint8, count=step * (a['count'] - 1) + w * t.itemsize, offset=start)
        out = np.ndarray((a['count'], w), t, raw, strides=(step, t.itemsize))
        return out / np.iinfo(t).max if a.get('normalized') and t.kind in 'iu' else out

    def sample(self, count, seed=1):
        """(points, normals, colours 0..255) spread evenly over the surface."""
        rng = np.random.default_rng(seed)
        k = np.searchsorted(np.cumsum(self.area), rng.random(count) * self.area.sum()).clip(0, len(self.area) - 1)
        a, b = np.sqrt(rng.random(count)), rng.random(count)
        w = np.stack([1 - a, a * (1 - b), a * b], 1)
        points = (self.p[k] * w[..., None]).sum(1).astype(np.float32)
        uv, color = (self.uv[k] * w[..., None]).sum(1), np.full((count, 3), 170, np.uint8)
        for m in np.unique(self.material):
            mine = self.material[k] == m
            pbr = self.d['materials'][m].get('pbrMetallicRoughness', {}) if m >= 0 else {}
            factor = np.array(pbr.get('baseColorFactor', (1, 1, 1, 1))[:3])
            image = self.image(pbr['baseColorTexture']['index']) if 'baseColorTexture' in pbr else None
            if image is not None:
                h, w_ = image.shape[:2]
                q = uv[mine] % 1.0
                color[mine] = (image[np.minimum(h - 1, (q[:, 1] * h).astype(int)), np.minimum(w_ - 1, (q[:, 0] * w_).astype(int))] * factor).astype(np.uint8)
            elif 'baseColorFactor' in pbr:
                color[mine] = [int(255 * (12.92 * v if v < .0031308 else 1.055 * v ** (1 / 2.4) - .055)) for v in factor]
        return points, self.n[k].astype(np.float32), color

    def image(self, texture):
        if texture not in self.images:
            from PIL import Image
            i = self.d['images'][self.d['textures'][texture]['source']] if 'source' in self.d['textures'][texture] else {}
            if 'bufferView' not in i:
                print('note: a texture is not stored in the file or has an unusual format, its surface stays grey')
                self.images[texture] = None
            else:
                v = self.d['bufferViews'][i['bufferView']]
                s = v.get('byteOffset', 0)
                self.images[texture] = np.asarray(Image.open(io.BytesIO(self.bin[s:s + v['byteLength']])).convert('RGB'))
        return self.images[texture]


def align(s, up, scale, turn, say):
    """Turns the scan: Y up, floor at 0, main walls along x and z."""
    if up != 'y':
        k = {'z': [[1, 0, 0], [0, 0, 1], [0, -1, 0]], 'x': [[0, -1, 0], [1, 0, 0], [0, 0, 1]]}[up]
        s.p = s.p @ np.array(k, float).T
    s.p = s.p * scale
    s.finish()
    # A few degrees of tilt are corrected with the normals of floor, ceiling and table tops.
    near = np.abs(s.n[:, 1]) > .97
    v = (s.n[near] * np.sign(s.n[near, 1:2]) * s.area[near, None]).sum(0)
    v /= np.linalg.norm(v)
    tilt = math.degrees(math.acos(min(1, v[1])))
    if tilt > .15:
        a = np.cross(v, [0, 1, 0])
        k = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
        s.p = s.p @ (np.eye(3) + k + k @ k / (1 + v[1])).T
        s.finish()
        say('The scan was tilted by %.1f degrees, corrected.' % tilt)
    up_area, lowest = s.n[:, 1] > .9, np.percentile(s.c[:, 1], 25)
    a, b = [s.area[(q & (s.c[:, 1] < lowest))].sum() for q in (up_area, s.n[:, 1] < -.9)]
    if b > 2 * a:
        s.p = s.p[:, ::-1]
        s.uv = s.uv[:, ::-1]
        s.finish()
        say('The faces of the scan look outwards, turned round.')
    side = np.abs(s.n[:, 1]) < .15
    angle = np.arctan2(s.n[side, 2], s.n[side, 0])
    z = (s.area[side] * np.exp(4j * angle)).sum()
    main, strength = np.angle(z) / 4, abs(z) / s.area[side].sum()
    # The mean is pulled by round and slanted things, so it is repeated with the surfaces close to it.
    for _ in range(3):
        d = np.angle(np.exp(4j * (angle - main))) / 4
        close = np.abs(d) < math.radians(4)
        main += (s.area[side][close] * d[close]).sum() / max(s.area[side][close].sum(), 1e-9)
    c, n = math.cos(main - math.radians(turn)), math.sin(main - math.radians(turn))
    s.p = s.p @ np.array([[c, 0, n], [0, 1, 0], [-n, 0, c]]).T
    s.finish()
    say('Main direction of the walls found, %.0f %% of the upright surfaces follow it.' % (100 * strength))
    if strength < .5:
        say('ATTENTION: the walls hardly follow two directions. Slanted walls have to be drawn by hand in the outline.')


def heights(s, say):
    """(floor, ceiling or None) from areas of level surfaces."""
    step = .02
    lo = s.c[:, 1].min()

    def levels(mask):
        h = np.bincount(((s.c[mask, 1] - lo) / step).astype(int), s.area[mask], minlength=int((s.c[:, 1].max() - lo) / step) + 3)
        return np.convolve(h, np.ones(3), 'same')
    up, down = levels(s.n[:, 1] > .95), levels(s.n[:, 1] < -.95)
    y = lo + (np.arange(len(up)) + .5) * step

    def refine(at, mask):
        k = mask & (np.abs(s.c[:, 1] - at) < .06)
        o = np.argsort(s.c[k, 1])
        w = np.cumsum(s.area[k][o])
        return float(s.c[k, 1][o][np.searchsorted(w, w[-1] / 2)])
    half = (y.min() + y.max()) / 2
    low = np.where(y < half, up, 0)
    floor = refine(y[np.nonzero(low > .3 * low.max())[0][0]], s.n[:, 1] > .95)          # the lowest big one: a bed can be bigger than the visible floor
    high = np.where(y > floor + 1.9, down, 0)
    ceiling = refine(y[np.nonzero(high > .3 * high.max())[0][-1]], s.n[:, 1] < -.95) if high.max() > .5 else None
    say('Floor found with %.1f m2.' % up[np.abs(y - floor) < .05].max())
    if ceiling is None:
        top = float(np.percentile(s.c[np.abs(s.n[:, 1]) < .2, 1], 99.5))
        say('ATTENTION: no ceiling in the scan. The height %.2f m is only the top of what was scanned: ask for the real height.' % (top - floor))
        return floor, top, False
    say('Height %.2f m (ceiling with %.1f m2).' % (ceiling - floor, down[np.abs(y - ceiling) < .05].max()))
    if not 2.1 < ceiling - floor < 4.5:
        say('ATTENTION: this height is unusual for a room. The scale or the upright axis may be wrong (--scale, --up).')
    return floor, ceiling, True


def planes(s, height):
    """Upright flat surfaces along the main directions, strongest first."""
    out = []
    for axis in (0, 2):
        for sign in (1, -1):
            m = s.n[:, axis] * sign > .94
            c, a, along, y = s.c[m, axis], s.area[m], s.c[m, 2 - axis], s.c[m, 1]
            if not len(c):
                continue
            left = np.ones(len(c), bool)
            for _ in range(12):
                h = np.bincount(((c[left] - c.min()) / .02).astype(int), a[left], minlength=1)
                h = np.convolve(h, np.ones(4), 'same')
                k = int(h.argmax())
                if h[k] < .2:
                    break
                q = left & (np.abs(c - (c.min() + (k + .5) * .02)) < .06)
                o = np.argsort(c[q])
                w = np.cumsum(a[q][o])
                at = float(c[q][o][np.searchsorted(w, w[-1] / 2)])
                q = left & (np.abs(c - at) < .05)
                left &= ~(np.abs(c - at) < .06)
                top = q & (y > height - .35) & (y < height + .05)
                used = np.unique((along[q] / .1).astype(int))
                e = np.percentile(along[q], [2, 98])
                out.append(dict(axis='xyz'[axis], at=round(at, 3), looks='+' if sign > 0 else '-', area=round(float(a[q].sum()), 2), from_=round(float(e[0]), 2), to=round(float(e[1]), 2),
                                length=round(.1 * len(used), 1), reaches_ceiling=round(.1 * len(np.unique((along[top] / .1).astype(int))), 1), spread_cm=round(100 * float(np.sqrt(np.average((c[q] - at) ** 2, weights=a[q]))), 1)))
    return sorted(out, key=lambda p: -p['area'])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('scan')
    p.add_argument('folder')
    p.add_argument('--up', choices='xyz', default='y', help='upright axis of the file')
    p.add_argument('--scale', type=float, default=1, help='factor to metres, for example 0.01 for a file in centimetres')
    p.add_argument('--turn', type=float, default=0, help='turns the room by these degrees, normally a multiple of 90')
    p.add_argument('--force', action='store_true', help='also if the folder has a room.json already; draft_room.py --force then replaces it')
    a = p.parse_args()
    os.makedirs(a.folder, exist_ok=True)
    if os.path.exists(os.path.join(a.folder, 'room.json')) and not a.force:
        raise SystemExit('%s has a room.json already and is not replaced. Use another folder, or --force.' % a.folder)
    notes = []

    def say(text):
        notes.append(text)
        print(text)
    s = Scan(a.scan)
    size = s.p.reshape(-1, 3).max(0) - s.p.reshape(-1, 3).min(0)
    print('%d triangles, %.1f m2, box %.2f x %.2f x %.2f' % (len(s.p), s.area.sum(), *size))
    align(s, a.up, a.scale, a.turn, say)
    floor, ceiling, sure = heights(s, say)
    s.p[..., 1] -= floor
    s.finish()
    found = planes(s, ceiling - floor)
    points, normals, colors = s.sample(int(min(3000000, max(400000, s.area.sum() * 25000))))
    np.savez(os.path.join(a.folder, 'aligned.npz'), points=points, normals=normals.astype(np.float16), colors=colors)
    with open(os.path.join(a.folder, 'measured.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(scan=os.path.basename(a.scan), height=ceiling - floor, ceiling_seen=sure, notes=notes, surfaces=found), f, indent=1)
    print('%d points and %d flat upright surfaces written. Next: draft_room.py' % (len(points), len(found)))


if __name__ == '__main__':
    main()
