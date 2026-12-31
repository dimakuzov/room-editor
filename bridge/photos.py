"""Photos of a new room: strict checks, the geometry behind a pixel, textures and fixtures. Standard library only.

A photo comes with the position of the camera in model coordinates, its intrinsics and the LiDAR depth. The model only
says WHERE something is in a photo and which colour and material it has. This file turns that into measured sizes and
flat textures, and refuses everything that does not agree with the depth.
"""
import array
import base64
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib

import geometry
from objects import is_color, is_number

MAX_PHOTOS, MAX_JPEG, MAX_DEPTH = 24, 1300000, 90000        # depth: number of values
MAX_PHOTO_BODY = 2200000
MATERIALS = ('paint', 'wallpaper', 'plaster', 'wood', 'laminate', 'tile', 'stone', 'concrete', 'brick', 'carpet', 'fabric', 'leather', 'metal', 'plastic', 'glass', 'other')
# smallest and largest width, height and depth in metres, and the depth used when the LiDAR does not show one
FIXTURES = {'radiator': ((.2, 3), (.15, 2.4), (.04, .3), .1), 'pipe': ((.01, 8), (.01, 8), (.01, .3), .05), 'air_conditioner': ((.4, 1.6), (.15, .6), (.1, .45), .22),
            'vent': ((.05, 1), (.05, 1), (.01, .1), .02), 'boiler': ((.2, 1), (.3, 1.6), (.15, .7), .35), 'electric_panel': ((.1, 1), (.1, 1.2), (.01, .3), .05), 'other': ((.05, 2), (.05, 2.4), (.01, .5), .05)}
TEXTURE_PIXELS, TEXTURE_METRES = 384, 1.5                   # largest side of a region
MIN_REGION = 0.12


def jpeg_size(b):
    """(width, height) from the frame header, None when this is no JPEG."""
    if b[:3] != b'\xff\xd8\xff':
        return None
    i = 2
    while i + 9 < len(b) and b[i] == 0xFF:
        kind, n = b[i + 1], struct.unpack('>H', b[i + 2:i + 4])[0]
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack('>HH', b[i + 5:i + 9])
            return w, h
        i += 2 + n
    return None


CAMERA = ('width', 'height', 'fx', 'fy', 'cx', 'cy', 'position', 'right', 'up', 'forward')


def check_camera(d, what='photo'):
    """Size, intrinsics and position in the message of the phone. Raises ValueError."""
    for k in CAMERA:
        if k not in d:
            raise ValueError('%s: missing "%s"' % (what, k))
    if not all(is_number(d[k], 32, 4100) and isinstance(d[k], int) for k in ('width', 'height')) or not all(is_number(d[k], 10, 10000) for k in ('fx', 'fy', 'cx', 'cy')):
        raise ValueError(what + ': bad intrinsics')
    vectors = [d[k] for k in ('position', 'right', 'up', 'forward')]
    if not all(isinstance(v, list) and len(v) == 3 and all(is_number(x, -100, 100) for x in v) for v in vectors):
        raise ValueError(what + ': bad position')
    dot = [abs(sum(a * b for a, b in zip(vectors[i], vectors[j])) - (i == j)) for i in (1, 2, 3) for j in (1, 2, 3)]
    if max(dot) > 0.02:
        raise ValueError(what + ': the axes of the camera are not perpendicular')


def parse(d):
    """(photo without pixels, JPEG bytes) from the message of the phone. Raises ValueError."""
    need = CAMERA + ('depthWidth', 'depthHeight', 'depth', 'jpeg', 'exposure')
    for k in need:
        if k not in d:
            raise ValueError('photo: missing "%s"' % k)
    check_camera(d)
    if not is_number(d['exposure'], 0, 10):
        raise ValueError('photo: bad exposure')
    dw, dh = d['depthWidth'], d['depthHeight']
    if not all(isinstance(v, int) and not isinstance(v, bool) and 16 <= v <= 1000 for v in (dw, dh)) or dw * dh > MAX_DEPTH or not isinstance(d['depth'], str) or not isinstance(d['jpeg'], str):
        raise ValueError('photo: bad depth')
    depth, jpeg = base64.b64decode(d['depth'], validate=True), base64.b64decode(d['jpeg'], validate=True)
    if len(depth) != 2 * dw * dh:
        raise ValueError('photo: the depth has the wrong size')
    if len(jpeg) > MAX_JPEG or jpeg_size(jpeg) != (d['width'], d['height']):
        raise ValueError('photo: no JPEG of the stated size, or too big')
    return Photo({k: d[k] for k in need if k not in ('jpeg', 'depth')}, depth), jpeg


class Photo:
    def __init__(self, d, depth):
        self.d, self.width, self.height = d, d['width'], d['height']
        self.position, self.right, self.up, self.forward = d['position'], d['right'], d['up'], d['forward']
        self.depths = array.array('H')
        self.depths.frombytes(depth)
        if struct.pack('=H', 1) != struct.pack('<H', 1):
            self.depths.byteswap()

    def ray(self, u, v):
        """Direction through a pixel; its component along the view axis is 1."""
        a, b = (u - self.d['cx']) / self.d['fx'], -(v - self.d['cy']) / self.d['fy']
        return [self.forward[k] + self.right[k] * a + self.up[k] * b for k in range(3)]

    def project(self, p):
        """(u, v, distance along the view axis) or None behind the camera."""
        q = [p[k] - self.position[k] for k in range(3)]
        z = sum(a * b for a, b in zip(q, self.forward))
        if z < 0.1:
            return None
        return (self.d['cx'] + self.d['fx'] * sum(a * b for a, b in zip(q, self.right)) / z, self.d['cy'] - self.d['fy'] * sum(a * b for a, b in zip(q, self.up)) / z, z)

    def inside(self, u, v):
        return 0 <= u < self.width and 0 <= v < self.height

    def depth(self, u, v):
        """Metres along the view axis, None where the LiDAR is not sure."""
        w, h = self.d['depthWidth'], self.d['depthHeight']
        i, j = int(u * w / self.width), int(v * h / self.height)
        mm = self.depths[j * w + i] if 0 <= i < w and 0 <= j < h else 0
        return mm / 1000 if mm else None

    def point(self, u, v):
        z = self.depth(u, v)
        r = self.ray(u, v)
        return z and [self.position[k] + r[k] * z for k in range(3)]

    def grid(self, box, n=15, margin=0.15):
        """Measured points within a box (x0, y0, x1, y1) in pixels, without its outer margin."""
        x0, y0, x1, y1 = box
        out = []
        for i in range(n):
            for j in range(n):
                a, b = margin + (1 - 2 * margin) * (i + .5) / n, margin + (1 - 2 * margin) * (j + .5) / n
                p = self.point(x0 + (x1 - x0) * a, y0 + (y1 - y0) * b)
                if p:
                    out.append(p)
        return out


# --- what is in a photo ---

class Plane:
    """A flat side with coordinates in metres: s to the right and t up as seen from the side of the normal."""

    def __init__(self, origin, s, t, normal, width, height, tolerance):
        self.origin, self.s, self.t, self.normal, self.width, self.height, self.tolerance = origin, s, t, normal, width, height, tolerance

    def at(self, s, t, out=0.0):
        return [self.origin[k] + self.s[k] * s + self.t[k] * t + self.normal[k] * out for k in range(3)]

    def locate(self, p):
        q = [p[k] - self.origin[k] for k in range(3)]
        return [sum(a * b for a, b in zip(q, v)) for v in (self.s, self.t, self.normal)]

    def hit(self, photo, u, v, out=0.0):
        """(s, t) where the ray through a pixel meets the plane moved outwards, None when seen from behind."""
        r = photo.ray(u, v)
        d = sum(a * b for a, b in zip(r, self.normal))
        if d > -0.05:
            return None
        k = (out - self.locate(photo.position)[2]) / d
        return self.locate([photo.position[i] + r[i] * k for i in range(3)])[:2] if k > 0 else None


def wall_plane(w):
    return Plane([w.a[0], 0, w.a[1]], [w.dir[0], 0, w.dir[1]], [0, 1, 0], [w.normal[0], 0, w.normal[1]], w.length, w.top, 0.04)


def floor_plane(room):
    xs, zs = [p[0] for p in room.free], [p[1] for p in room.free]
    return Plane([min(xs), 0, max(zs)], [1, 0, 0], [0, 0, -1], [0, 1, 0], max(xs) - min(xs), max(zs) - min(zs), 0.04)


def object_planes(room, o):
    """The five visible sides of the bounding box."""
    lo, hi = geometry.bounds(o['parts'])
    origin, ax, az = geometry.object_frame(room, o['anchor'])

    def world(p):
        return [origin[0] + ax[0] * p[0] + az[0] * p[2], origin[1] + p[1], origin[2] + ax[1] * p[0] + az[1] * p[2]]

    def turn(v):
        return [ax[0] * v[0] + az[0] * v[2], v[1], ax[1] * v[0] + az[1] * v[2]]
    w, h, d = [hi[k] - lo[k] for k in range(3)]
    sides = [((lo[0], lo[1], hi[2]), (1, 0, 0), (0, 1, 0), (0, 0, 1), w, h), ((hi[0], lo[1], lo[2]), (-1, 0, 0), (0, 1, 0), (0, 0, -1), w, h), ((hi[0], lo[1], hi[2]), (0, 0, -1), (0, 1, 0), (1, 0, 0), d, h),
             ((lo[0], lo[1], lo[2]), (0, 0, 1), (0, 1, 0), (-1, 0, 0), d, h), ((lo[0], hi[1], hi[2]), (1, 0, 0), (0, 0, -1), (0, 1, 0), w, d)]
    return [Plane(world(p), turn(s), turn(t), turn(n), a, b, 0.15) for p, s, t, n, a, b in sides]


def visible(photo, planes, holes=()):
    """Box in 0..1000 around the really visible points of some planes, and their share, or None."""
    us, vs, n = [], [], 0
    for p in planes:
        for i in range(12):
            for j in range(12):
                s, t = p.width * (i + .5) / 12, p.height * (j + .5) / 12
                if any(a < s < b and c < t < d for a, b, c, d in holes):
                    continue
                n += 1
                q = photo.project(p.at(s, t))
                if not q or not photo.inside(q[0], q[1]) or sum((photo.position[k] - p.at(s, t)[k]) * p.normal[k] for k in range(3)) <= 0:
                    continue
                z = photo.depth(q[0], q[1])
                if z is None or z < q[2] - 0.12 - p.tolerance:        # something stands in front of it
                    continue
                us.append(q[0])
                vs.append(q[1])
    if len(us) < 4:
        return None
    box = [min(us) / photo.width, min(vs) / photo.height, max(us) / photo.width, max(vs) / photo.height]
    return [round(1000 * v) for v in box], len(us) / n


# --- textures ---

def decode(path):
    """(width, height, BGR bytes per pixel, rows from the top) of a JPEG. macOS brings `sips`; elsewhere ImageMagick is used."""
    folder = tempfile.mkdtemp(prefix='roomviewer')
    out = os.path.join(folder, 'photo.bmp')
    try:
        sips, magick = '/usr/bin/sips', shutil.which('convert')
        if os.path.exists(sips):
            command = [sips, '-s', 'format', 'bmp', path, '--out', out]
        elif magick:
            command = [magick, path, 'BMP3:' + out]
        else:
            raise ValueError('no program to open a JPEG')
        r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        if not os.path.exists(out):
            raise ValueError('the photo cannot be opened: %s' % (r.stderr or r.stdout).strip()[-200:])
        with open(out, 'rb') as f:
            return bmp(f.read())
    finally:
        shutil.rmtree(folder, True)


def shrink(source, target, side):
    """Small JPEG of a picture, True if it worked."""
    sips, magick = '/usr/bin/sips', shutil.which('convert')
    command = [sips, '-Z', str(side), '-s', 'format', 'jpeg', '-s', 'formatOptions', '70', source, '--out', target] if os.path.exists(sips) else [magick, source, '-resize', '%dx%d' % (side, side), '-quality', '70', target] if magick else None
    try:
        return bool(command) and subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode == 0 and os.path.exists(target)
    except (OSError, subprocess.SubprocessError):
        return False


def bmp(b):
    if b[:2] != b'BM':
        raise ValueError('no BMP')
    start, _, w, h, _, bits, kind = struct.unpack('<IIiiHHI', b[10:34])
    if bits not in (24, 32) or kind not in (0, 3) or w <= 0 or h == 0:
        raise ValueError('BMP with %d bits and compression %d' % (bits, kind))
    if kind == 3 and struct.unpack('<III', b[54:66]) != (0xFF0000, 0xFF00, 0xFF):
        raise ValueError('BMP with unusual masks')
    step, row = bits // 8, (w * bits + 31) // 32 * 4
    order = range(abs(h) - 1, -1, -1) if h > 0 else range(-h)
    rows = [b[start + y * row:start + y * row + w * step] for y in order]
    if len(rows[-1]) != w * step or len(rows[0]) != w * step:
        raise ValueError('BMP is cut off')
    return w, abs(h), step, rows


def png(w, h, rgb):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    raw = b''.join(b'\0' + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'sRGB', b'\0') + chunk(b'IDAT', zlib.compress(raw, 7)) + chunk(b'IEND', b'')


LINEAR = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (i / 255 for i in range(256))]


def srgb(v):
    v = min(1.0, max(0.0, v))
    return int(255 * (v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055) + 0.5)


def solve(m, y):
    """Small linear system, Gauss with pivoting."""
    n = len(y)
    a = [row[:] + [v] for row, v in zip(m, y)]
    for i in range(n):
        p = max(range(i, n), key=lambda k: abs(a[k][i]))
        if abs(a[p][i]) < 1e-12:
            return None
        a[i], a[p] = a[p], a[i]
        for k in range(n):
            if k != i:
                f = a[k][i] / a[i][i]
                a[k] = [x - f * z for x, z in zip(a[k], a[i])]
    return [a[i][n] / a[i][i] for i in range(n)]


def region(photo, corners, planes, holes=()):
    """(plane, s0, t0, s1, t1) of the largest upright rectangle within four marked corners (pixels). Raises ValueError."""
    best, why = None, 'the marked corners do not lie on this item'
    for plane in planes:
        q = [plane.hit(photo, *c) for c in corners]
        if None in q:
            continue
        s, t = sorted(p[0] for p in q), sorted(p[1] for p in q)
        s0, s1, t0, t1 = max(0, s[1]), min(plane.width, s[2]), max(0, t[1]), min(plane.height, t[2])
        for a, b, c, d in holes:
            if a < s1 and b > s0 and c < t1 and d > t0:
                raise ValueError('a door or a window is within the marked region')
        if s1 - s0 < MIN_REGION or t1 - t0 < MIN_REGION:
            why = 'the marked region is smaller than %d cm on this item' % (MIN_REGION * 100)
            continue
        good = total = 0
        for i in range(12):
            for j in range(12):
                p = photo.project(plane.at(s0 + (s1 - s0) * (i + .5) / 12, t0 + (t1 - t0) * (j + .5) / 12))
                z = p and photo.inside(p[0], p[1]) and photo.depth(p[0], p[1])
                if z:
                    r = photo.ray(p[0], p[1])
                    out = plane.locate([photo.position[k] + r[k] * z for k in range(3)])[2]
                    total += 1
                    good += abs(out) < plane.tolerance + 0.01 * z
        if total < 30:
            why = 'the depth is not known there'
        elif good < 0.85 * total:
            why = 'something else is in front of it (only %d %% lie on the item)' % (100 * good / total)
        elif not best or (s1 - s0) * (t1 - t0) > (best[3] - best[1]) * (best[4] - best[2]):
            best = (plane, s0, t0, s1, t1)
    if not best:
        raise ValueError(why)
    return best


def texture(photo, pixels, area, color):
    """Flat, evenly lit, seamless PNG with the average `color`. Returns (PNG, width in metres, height in metres, text for the log)."""
    plane, s0, t0, s1, t1 = area
    def limit(a, b):
        m, half = (a + b) / 2, min(b - a, TEXTURE_METRES) / 2
        return m - half, m + half
    (s0, s1), (t0, t1) = limit(s0, s1), limit(t0, t1)
    width, height, step, rows = pixels
    a, b = photo.project(plane.at(s0, (t0 + t1) / 2)), photo.project(plane.at(s1, (t0 + t1) / 2))
    density = math.dist(a[:2], b[:2]) / (s1 - s0)           # pixels of the photo per metre
    scale = min(density, TEXTURE_PIXELS / max(s1 - s0, t1 - t0))
    w, h, fine = max(16, round((s1 - s0) * scale)), max(16, round((t1 - t0) * scale)), min(3, max(1, round(density / scale)))
    sx, sy = width / photo.width, height / photo.height
    o, right, up, forward = plane.at(s0, t1), photo.right, photo.up, photo.forward
    ds, dt = [plane.s[k] * (s1 - s0) / (w * fine) for k in range(3)], [-plane.t[k] * (t1 - t0) / (h * fine) for k in range(3)]

    def along(v, d):
        return sum(p * q for p, q in zip(v, d))
    start = [o[k] - photo.position[k] + (ds[k] + dt[k]) / 2 for k in range(3)]
    x0, y0, z0 = along(start, right), along(start, up), along(start, forward)
    xs, ys, zs = along(ds, right), along(ds, up), along(ds, forward)
    xt, yt, zt = along(dt, right), along(dt, up), along(dt, forward)
    fx, fy, cx, cy = photo.d['fx'], photo.d['fy'], photo.d['cx'], photo.d['cy']
    out, blown, black = [], 0, 0
    for j in range(h):
        line = [[0.0, 0.0, 0.0] for _ in range(w)]
        for q in range(j * fine, (j + 1) * fine):
            for i in range(w * fine):
                z = z0 + zs * i + zt * q
                u, v = int((cx + fx * (x0 + xs * i + xt * q) / z) * sx), int((cy - fy * (y0 + ys * i + yt * q) / z) * sy)
                u, v = min(width - 1, max(0, u)) * step, min(height - 1, max(0, v))
                r = rows[v]
                blue, green, red = r[u], r[u + 1], r[u + 2]
                blown += red > 250 and green > 250 or blue > 250 and green > 250
                black += red < 8 and green < 8 and blue < 8
                c = line[i // fine]
                c[0] += LINEAR[red]
                c[1] += LINEAR[green]
                c[2] += LINEAR[blue]
        out += line
    n = w * h * fine * fine
    if blown > 0.04 * n or black > 0.2 * n:
        raise ValueError('the region is %s (%d %%)' % (('overexposed', 100 * blown / n) if blown > 0.04 * n else ('black', 100 * black / n)))
    # Slow changes of brightness are light, not pattern: a quadratic surface is fitted to the logarithm and divided out.
    m, y = [[0.0] * 6 for _ in range(6)], [0.0] * 6
    for j in range(0, h, 3):
        for i in range(0, w, 3):
            e = math.log(sum(out[j * w + i]) + 1e-3)
            a, b = 2 * i / w - 1, 2 * j / h - 1
            f = (1, a, b, a * a, a * b, b * b)
            for p in range(6):
                y[p] += f[p] * e
                for q in range(6):
                    m[p][q] += f[p] * f[q]
    c = solve(m, y) or [0] * 6
    light = [math.exp(c[1] * a + c[2] * b + c[3] * a * a + c[4] * a * b + c[5] * b * b) for b in (2 * j / h - 1 for j in range(h)) for a in (2 * i / w - 1 for i in range(w))]
    for p, k in zip(out, light):
        p[0], p[1], p[2] = p[0] / k, p[1] / k, p[2] / k
    mean = [sum(p[k] for p in out) / len(out) for k in range(3)]
    want = [LINEAR[int(color[i:i + 2], 16)] for i in (1, 3, 5)]
    gain = [v / max(x, 1e-4) for v, x in zip(want, mean)]
    flat = [bytes(srgb(p[k] * gain[k]) for k in range(3)) for p in out]
    # Mirrored in both directions, so that it can be repeated without seams.
    lines = []
    for j in range(h):
        line = flat[j * w:(j + 1) * w]
        lines.append(b''.join(line + line[::-1]))
    data = png(2 * w, 2 * h, b''.join(lines + lines[::-1]))
    measured = '#%02X%02X%02X' % tuple(srgb(v / (fine * fine)) for v in mean)
    return data, 2 * (s1 - s0), 2 * (t1 - t0), '%.2f x %.2f m, %d x %d pixels, light varied by a factor of %.2f, colour in the photo %s' % (s1 - s0, t1 - t0, w, h, max(light) / min(light), measured)


# --- fixtures ---

def limit_low(kind):
    return FIXTURES[kind][0][0]


def median(v):
    v = sorted(v)
    return v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def fit(photo, plane, box, size, depth):
    """Changes left, right, low and high until the outline of the whole thing in the photo is the marked box."""
    size = list(size)
    for _ in range(25):
        q = [photo.project(plane.at(s, t, out)) for s in size[:2] for t in size[2:] for out in (0, depth)]
        if None in q:
            return None
        metres = median([p[2] for p in q]) / photo.d['fx']
        off = (box[0] - min(p[0] for p in q), box[2] - max(p[0] for p in q), max(p[1] for p in q) - box[3], min(p[1] for p in q) - box[1])
        size = [a + 0.8 * metres * b for a, b in zip(size, off)]
        if size[1] - size[0] < 0.01 or size[3] - size[2] < 0.01:
            return None
        if max(map(abs, off)) < 0.2:
            return size
    return None


def measure(room, photos, kind, marks):
    """(wall, along0, along1, low, high, depth, text) of a fixture from its boxes (photo index, pixels). Raises ValueError."""
    found, why = [], 'no usable mark'
    for i, box in marks:
        photo = photos[i]
        points = photo.grid(box, margin=0.05 if kind == 'pipe' else 0.15)
        if len(points) < 12:
            why = 'the depth is not known there'
            continue
        options = []
        for w in room.mountable:
            plane = wall_plane(w)
            near = [q for q in map(plane.locate, points) if -0.15 < q[0] < w.length + 0.15 and -0.1 < q[2] < FIXTURES[kind][2][1] + 0.12]
            centre = plane.hit(photo, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            if centre and len(near) > 0.5 * len(points):
                options.append((-len(near), median([abs(q[2]) for q in near]), w, plane, near))
        if not options:
            why = 'it is not at a wall of this room'
            continue
        _, _, w, plane, near = min(options, key=lambda x: x[:2])
        outs = sorted(q[2] for q in near)
        depth = outs[int(0.8 * len(outs))]
        low, high = FIXTURES[kind][2]
        measured = low <= depth <= high
        depth = depth if measured else FIXTURES[kind][3]
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        lines = ((box[0], y), (box[2], y), (x, box[1]), (x, box[3]))
        q = [plane.hit(photo, *c, out=depth) for c in lines]
        r = [plane.hit(photo, *c, out=depth) for c in ((box[0], box[1]), (box[2], box[3]), (box[2], box[1]), (box[0], box[3]))]
        if None in q + r:
            why = 'the wall is seen from the side'
            continue
        if kind == 'pipe':
            # A straight pipe is often tilted in the photo, and then its box is wider than the pipe. The pipe lies on one of the
            # diagonals. On the wall the two corners of the right one differ, across the pipe, only by its thickness.
            across = 0 if box[3] - box[1] > box[2] - box[0] else 1
            a, b = min(((r[0], r[1]), (r[2], r[3])), key=lambda p: abs(p[0][across] - p[1][across]))
            q = [a, b, a, b]
            if abs(a[across] - b[across]) < limit_low(kind):
                m = (a[across] + b[across]) / 2
                q = [[m - depth / 2, a[1]], [m + depth / 2, b[1]], a, b] if across == 0 else [a, b, [a[0], m - depth / 2], [b[0], m + depth / 2]]
        size = [min(q[0][0], q[1][0]), max(q[0][0], q[1][0]), min(q[2][1], q[3][1]), max(q[2][1], q[3][1])]
        if kind != 'pipe':
            size = fit(photo, plane, box, size, depth)
            if not size:
                why = 'its box does not fit any size'
                continue
        found.append((w, *size, depth, measured))
    if not found:
        raise ValueError(why)
    w = max((f[0] for f in found), key=lambda w: sum(f[0] is w for f in found))
    same = [f for f in found if f[0] is w]
    middle = [median([(f[1] + f[2]) / 2 for f in same]), median([(f[3] + f[4]) / 2 for f in same])]
    same = [f for f in same if abs((f[1] + f[2]) / 2 - middle[0]) < 0.4 and abs((f[3] + f[4]) / 2 - middle[1]) < 0.4]
    if not same:
        raise ValueError('its marks in different photos do not agree')
    values = [median([f[k] for f in same]) for k in (1, 2, 3, 4)]
    spread = max(max(f[k] for f in same) - min(f[k] for f in same) for k in (1, 2, 3, 4))
    depths = [f[5] for f in same if f[6]] or [f[5] for f in same]
    return (w, *values, median(depths), '%d of %d marks used, they differ by up to %.0f cm, depth %s' % (len(same), len(marks), 100 * spread, 'measured' if any(f[6] for f in same) else 'assumed'))


def shade(color, k):
    return '#%02X%02X%02X' % tuple(min(255, int(int(color[i:i + 2], 16) * k + .5)) for i in (1, 3, 5))


def fixture_parts(kind, w, h, d, color):
    """A simple recognisable shape. Origin: the middle of the back."""
    dark, r = shade(color, .55), (lambda *v: [round(x, 4) for x in v])

    def box(sx, sy, sz, x, y, z, c=color):
        return dict(shape='box', size=r(sx, sy, sz), offset=r(x, y, z), color=c)

    def rod(radius, length, axis, x, y, z, c=color):
        return dict(shape='cylinder', radius=round(radius, 4), length=round(length, 4), axis=axis, offset=r(x, y, z), color=c)
    if kind == 'pipe':
        radius = max(.005, min(w, h, d) / 2)
        return [rod(radius, max(w, h), 'x' if w > h else 'y', 0, 0, radius)]
    if kind == 'radiator' and w > .25 and h > .2:
        n = max(3, min(24, round(w / .08)))
        rib = w / n
        p = [box(w, h * .12, d * .5, 0, h * .4, d * .45), box(w, h * .12, d * .5, 0, -h * .4, d * .45)]
        p += [box(rib * .72, h, d * .8, -w / 2 + rib * (i + .5) if 0 < i < n - 1 else (-1 if i == 0 else 1) * (w / 2 - rib * .36), 0, d * .6) for i in range(n)]
        return p + [box(w * .5, .03, d * .2, 0, h * .3, d * .1, dark)]
    if kind == 'air_conditioner':
        return [box(w, h, d * .94, 0, 0, d * .47), box(w * .96, h * .1, d * .06, 0, -h * .34, d * .97, dark), box(w * .96, h * .04, d * .05, 0, -h * .2, d * .965, shade(color, .85))]
    if kind == 'vent' and h > .08:
        n = max(2, min(12, round(h / .025)))
        return [box(w, h, d * .5, 0, 0, d * .25, dark)] + [box(w, h / n * .6, d * .5, 0, -h / 2 + h / n * (i + .5), d * .75) for i in range(n)] + [box(w * .04, h, d * .5, s * w * .48, 0, d * .75) for s in (-1, 1)]
    if kind == 'electric_panel':
        return [box(w, h, d * .85, 0, 0, d * .425), box(w * .92, h * .94, d * .1, 0, 0, d * .9, shade(color, .93)), box(w * .04, h * .1, d * .05, w * .4, 0, d * .975, dark)]
    return [box(w, h, d, 0, 0, d / 2)]


def fixture(room, photos, kind, marks, color):
    """(anchor, parts, text). Raises ValueError with the reason when it cannot be placed."""
    w, u0, u1, low, high, depth, text = measure(room, photos, kind, marks)
    limits = FIXTURES[kind]
    u0, u1, low, high = max(0, u0), min(w.length, u1), max(0, low), min(w.top, high)
    if high > w.top - 0.12 and kind == 'pipe' and high - low > u1 - u0:
        high = w.top                    # a pipe that goes up to the ceiling
    if low < 0.12 and kind == 'pipe' and high - low > u1 - u0:
        low = 0
    if u1 - u0 < limits[0][0] or high - low < limits[1][0] or u1 - u0 > limits[0][1] or high - low > limits[1][1]:
        raise ValueError('its size %.2f x %.2f m is not possible for this kind' % (u1 - u0, high - low))
    # Marks are a few centimetres wrong. A door or window next to it cuts it a little instead of refusing it.
    for _, a, b, bottom, top, name in w.openings:
        if u0 < b and u1 > a and low < top and high > bottom:
            cuts = sorted([(b - u0, 'left'), (u1 - a, 'right'), (top - low, 'low'), (high - bottom, 'high')])
            size, side = cuts[0]
            if size > 0.12:
                raise ValueError('it would cover "%s" by %.0f cm' % (name, 100 * size))
            u0, u1, low, high = (b if side == 'left' else u0), (a if side == 'right' else u1), (top if side == 'low' else low), (bottom if side == 'high' else high)
            text += ', %.0f cm cut at %s' % (100 * size, name)
    width, height = u1 - u0, high - low
    parts = fixture_parts(kind, width, height, depth, color)
    lo, hi = geometry.bounds(parts)
    anchor = dict(to='wall', wall=w.id, along=round((u0 + u1) / 2, 4), height=round((low + high) / 2, 4))
    anchor['along'], anchor['height'] = round(min(max(anchor['along'], -lo[0]), w.length - hi[0]), 4), round(min(max(anchor['height'], -lo[1]), w.top - hi[1]), 4)
    errors = geometry.placement_errors(room, anchor, parts)
    if errors:
        raise ValueError(errors[0])
    return anchor, parts, '%s: along %.2f..%.2f, height %.2f..%.2f, %.2f deep; %s' % (w.id, u0, u1, low, high, depth, text)


# --- the answer of the model ---

def colors_of(o):
    """Letter -> (color, share of the visible size, lowest and highest point) for every color of an object."""
    sizes = {}
    for p in o['parts']:
        x, y, z = [2 * v for v in geometry.part_half(p)]
        a, lo, hi = sizes.get(p['color'], (0, math.inf, -math.inf))
        sizes[p['color']] = (a + x * y + y * z + x * z, min(lo, p['offset'][1] - y / 2), max(hi, p['offset'][1] + y / 2))
    total = sum(v[0] for v in sizes.values())
    ranked = sorted(sizes.items(), key=lambda x: -x[1][0])[:8]
    return {'ABCDEFGH'[i]: (c, a / total, lo, hi) for i, (c, (a, lo, hi)) in enumerate(ranked)}


def result_errors(d, room, objects, count):
    """Strict check of result.json."""
    if not isinstance(d, dict):
        return ['result.json must contain a JSON object']
    e = ['unknown key "%s"' % str(k)[:40] for k in d if k not in ('surfaces', 'objects', 'fixtures', 'light')]

    def pairs(v, n, where):
        if not (isinstance(v, list) and len(v) == n and all(is_number(x, 0, 1000) for x in v)):
            e.append('%s must be %d numbers from 0 to 1000' % (where, n))
            return False
        return True

    def photo(v, where):
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= count:
            e.append('%s: photo must be 1..%d' % (where, count))

    def look(v, where, keys):
        if not isinstance(v, dict):
            e.append(where + ' must be an object')
            return False
        e.extend('%s: missing "%s"' % (where, k) for k in keys if k not in v)
        e.extend('%s: unknown key "%s"' % (where, str(k)[:40]) for k in v if k not in keys + ('texture',))
        if v.get('material') not in MATERIALS:
            e.append('%s: material must be one of %s' % (where, ', '.join(MATERIALS)))
        t = v.get('texture')
        if t is not None:
            if not isinstance(t, dict) or set(t) != {'photo', 'corners'} or not isinstance(t['corners'], list) or len(t['corners']) != 4:
                e.append(where + ': texture must be null or {"photo", "corners": 4 points}')
            else:
                photo(t['photo'], where + ' texture')
                for c in t['corners']:
                    pairs(c, 2, where + ' texture corner')
        return True
    groups = [d.get(k, {} if k != 'fixtures' else []) for k in ('surfaces', 'objects', 'fixtures')]
    if not isinstance(groups[0], dict) or not isinstance(groups[1], dict) or not isinstance(groups[2], list):
        return e + ['"surfaces" and "objects" must be objects, "fixtures" must be a list']
    ids = [w.id for w in room.mountable] + ['floor']
    for k, v in groups[0].items():
        where = 'surface "%s"' % str(k)[:40]
        if k not in ids:
            e.append('%s: the id must be one of %s' % (where, ', '.join(ids)))
        elif look(v, where, ('color', 'material')) and not is_color(v.get('color')):
            e.append(where + ': color must look like "#A0522D"')
    for k, v in groups[1].items():
        where = 'object "%s"' % str(k)[:40]
        if k not in objects:
            e.append(where + ': there is no such object')
        elif look(v, where, ('colors', 'material')):
            letters, c = colors_of(objects[k]), v.get('colors')
            if not isinstance(c, dict) or not all(is_color(x) for x in c.values()) or not set(c) <= set(letters):
                e.append('%s: colors must give new colors for the letters %s' % (where, ', '.join(letters)))
    if len(groups[2]) > 20:
        e.append('more than 20 fixtures')
    for i, f in enumerate(groups[2][:20]):
        where = 'fixture %d' % (i + 1)
        if not isinstance(f, dict) or set(f) != {'type', 'name', 'color', 'marks'}:
            e.append(where + ' must have exactly type, name, color and marks')
            continue
        if f['type'] not in FIXTURES:
            e.append('%s: type must be one of %s' % (where, ', '.join(FIXTURES)))
        if not (isinstance(f['name'], str) and 0 < len(f['name']) <= 40 and f['name'].isprintable()):
            e.append(where + ': name must be 1..40 characters')
        if not is_color(f['color']):
            e.append(where + ': color must look like "#A0522D"')
        if not isinstance(f['marks'], list) or not 1 <= len(f['marks']) <= 4:
            e.append(where + ': marks must be a list of 1 to 4')
            continue
        for m in f['marks']:
            if not isinstance(m, dict) or set(m) != {'photo', 'box'}:
                e.append(where + ': a mark must have photo and box')
                continue
            photo(m['photo'], where)
            if pairs(m['box'], 4, where + ' box') and (m['box'][0] >= m['box'][2] or m['box'][1] >= m['box'][3]):
                e.append(where + ': box must be [left, top, right, bottom]')
    if 'light' in d and not (isinstance(d['light'], str) and len(d['light']) <= 500):
        e.append('light must be a short text')
    return e[:20]


def holes(w):
    return [(o[1] - .03, o[2] + .03, o[3] - .03, o[4] + .03) for o in w.openings]


def describe(room, objects, photos):
    """The message for the model: the items with ids and where they are in every photo."""
    t = ['Room: %.2f m high. Items whose look is wanted:' % room.height, '- floor']
    t += ['- %s: wall, %.2f m long' % (w.id, w.length) for w in room.mountable]
    for i, o in objects.items():
        lo, hi = geometry.bounds(o['parts'])
        t.append('- %s: "%s", %.2f wide, %.2f high, %.2f deep; colors now: %s' % (i, o['name'], *(hi[k] - lo[k] for k in range(3)), '; '.join(
            '%s %s (%d %% of it, from %.2f to %.2f m of its height)' % (k, c, 100 * a, b - lo[1], d - lo[1]) for k, (c, a, b, d) in colors_of(o).items())))
    for n, p in enumerate(photos, 1):
        seen = {'floor': visible(p, [floor_plane(room)])}
        seen.update({w.id: visible(p, [wall_plane(w)], holes(w)) for w in room.mountable})
        seen.update({i: visible(p, object_planes(room, o)) for i, o in objects.items()})
        t += ['', 'photo_%02d.jpg, exposure %.4f s, shows:' % (n, p.d['exposure'])] + ['- %s in [%d, %d, %d, %d]' % (i, *v[0]) for i, v in seen.items() if v]
    return '\n'.join(t)


def interpret(d, room, objects, photos, files):
    """Turns a checked result into looks, changed objects, fixtures and texture files.
    Returns (looks, objects, fixtures, textures: id -> PNG, notes for the log)."""
    looks, changed, new, textures, notes, opened = {}, {}, {}, {}, [], {}

    def cut(t, planes, color, blocked=()):
        i = t['photo'] - 1
        photo = photos[i]
        area = region(photo, [(c[0] * photo.width / 1000, c[1] * photo.height / 1000) for c in t['corners']], planes, blocked)
        if i not in opened:
            if len(opened) > 3:
                opened.pop(next(iter(opened)))
            opened[i] = decode(files[i])
        data, w, h, text = texture(photo, opened[i], area, color)
        name = hashlib.sha256(data).hexdigest()[:16]
        textures[name] = data
        return name, round(w, 4), round(h, 4), 'texture %s from photo %d: %s' % (name, i + 1, text)

    for sid, v in d.get('surfaces', {}).items():
        looks[sid] = dict(pattern='paint', color=v['color'], material=v['material'])
        text = 'no texture'
        if v.get('texture'):
            w = room.walls.get(sid)
            try:
                name, a, b, text = cut(v['texture'], [wall_plane(w) if w else floor_plane(room)], v['color'], holes(w) if w else ())
                looks[sid] = dict(pattern='photo', color=v['color'], material=v['material'], texture=name, length=a, width=b)
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                text = 'TEXTURE REFUSED: %s' % e
        notes.append('%s: %s %s, %s' % (sid, v['material'], v['color'], text))
    for oid, v in d.get('objects', {}).items():
        o = json.loads(json.dumps(objects[oid]))
        letters = colors_of(o)
        new_colors, tex, text = {letters[k][0]: c for k, c in v['colors'].items()}, None, 'no texture'
        main = letters['A'][0]
        if v.get('texture'):
            try:
                name, a, b, text = cut(v['texture'], object_planes(room, o), new_colors.get(main, main))
                tex = dict(id=name, size=[a, b])
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                text = 'TEXTURE REFUSED: %s' % e
        for p in o['parts']:
            if tex and p['color'] == main and p['shape'] == 'box':
                p['texture'] = tex
            p['color'] = new_colors.get(p['color'], p['color'])
        o['material'] = v['material']
        changed[oid] = o
        notes.append('%s: %s, colors %s, %s' % (oid, v['material'], ', '.join('%s -> %s' % (letters[k][0], c) for k, c in v['colors'].items()) or 'kept', text))
    counts = {}
    for f in d.get('fixtures', []):
        kind = f['type']
        marks = [(m['photo'] - 1, [m['box'][0] * photos[m['photo'] - 1].width / 1000, m['box'][1] * photos[m['photo'] - 1].height / 1000,
                                   m['box'][2] * photos[m['photo'] - 1].width / 1000, m['box'][3] * photos[m['photo'] - 1].height / 1000]) for m in f['marks']]
        try:
            anchor, parts, text = fixture(room, photos, kind, marks, f['color'])
        except ValueError as e:
            notes.append('fixture "%s" (%s) REFUSED: %s' % (f['name'], kind, e))
            continue
        slug = re.sub('_', '-', kind)
        while True:
            counts[kind] = counts.get(kind, 0) + 1
            oid = '%s-%d' % (slug, counts[kind])
            if oid not in objects:
                break
        new[oid] = dict(id=oid, name=f['name'], anchor=anchor, parts=parts, fixed=True)
        notes.append('fixture %s "%s" %s at %s' % (oid, f['name'], f['color'], text))
    return looks, changed, new, textures, notes
