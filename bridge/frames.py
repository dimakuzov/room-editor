"""A picture of the camera with a command: what the assistant sees, and where the parts of the model are in it.

The phone sends one clean picture with the exact position and the settings of the camera. The assistant gets it as a file, and as a
text the camera and where walls, openings and objects of the model lie in it. It can answer with a box in the picture; Camera.on_wall()
turns that into metres on a wall, so nobody has to estimate sizes. If it wants to see the model from the same camera, Blender draws it.
"""
import base64
import math

import geometry
import photos
from pictures import seen_from

MAX_JPEG = 520000               # bytes of one picture


class Camera(photos.Photo):
    """The camera of picture 1, without depth. project() gives 0..1 from the left and from the top, like pictures.Camera."""

    def __init__(self, d):
        self.d, self.width, self.height = d, d['width'], d['height']
        self.position, self.right, self.up, self.forward = d['position'], d['right'], d['up'], d['forward']

    def depth(self, u, v):
        return None

    def project(self, p):
        q = [p[k] - self.position[k] for k in range(3)]
        x, y, z = (sum(a * b for a, b in zip(q, v)) for v in (self.right, self.up, self.forward))
        d = max(z, 0.05)
        return (self.d['cx'] + self.d['fx'] * x / d) / self.width, (self.d['cy'] - self.d['fy'] * y / d) / self.height, z

    def on_wall(self, w, box):
        """(along from, along to, bottom, top) of a box [left, top, right, bottom] in thousandths, measured in the middle of its sides. None if it is not on this wall."""
        plane = photos.wall_plane(w)
        l, t, r, b = (v / 1000 * s for v, s in zip(box, (self.width, self.height) * 2))
        hits = [plane.hit(self, *p) for p in ((l, (t + b) / 2), (r, (t + b) / 2), ((l + r) / 2, b), ((l + r) / 2, t))]
        if None in hits:
            return None
        u, y = sorted((hits[0][0], hits[1][0])), sorted((hits[2][1], hits[3][1]))
        if min(u[1], w.length) - max(u[0], 0) < 0.5 * (u[1] - u[0]) or y[0] < -0.5 or y[1] > w.top + 0.6:
            return None
        return u[0], u[1], y[0], y[1]


class Frame:
    def __init__(self, camera, jpeg):
        self.camera, self.jpeg = camera, jpeg


def parse(d):
    """Raises ValueError. Anything else in the message, such as the picture of the screen from an older app, is dropped here."""
    if not isinstance(d, dict):
        raise ValueError('frame must be an object')
    photos.check_camera(d, 'frame')

    if not isinstance(d.get('jpeg'), str) or len(d['jpeg']) > MAX_JPEG * 4 // 3 + 8:
        raise ValueError('frame: jpeg is missing, too big or no text')
    jpeg = base64.b64decode(d['jpeg'], validate=True)
    size = photos.jpeg_size(jpeg)
    if not size or not all(32 <= v <= 4100 for v in size):
        raise ValueError('frame: jpeg is no JPEG')
    if any(abs(a - b) > 2 for a, b in zip(size, (d['width'], d['height']))):           # rounding on the phone
        raise ValueError('frame: the picture is %d x %d, not %d x %d as stated' % (*size, d['width'], d['height']))
    return Frame(Camera({k: d[k] for k in photos.CAMERA}), jpeg)


def describe(room, objects, frame):
    """Where the parts of the model lie in picture 1, as text."""
    c = frame.camera

    def mark(p):
        x, y, z = c.project(p)
        return [round(1000 * x), round(1000 * y)] if z > 0.1 and -0.5 <= y <= 1.5 else None

    def free(w, u, y):
        p = w.point(u, y)
        x, v, z = c.project(p)
        if z < 0.1 or not (0 <= x <= 1 and 0 <= v <= 1):
            return False
        hit = geometry.raycast(room, c.position, [p[k] - c.position[k] for k in range(3)])
        return bool(hit) and hit['surface'] == w.id
    t = ['Picture 1 is what the camera sees now. All places in it are in thousandths, [from the left, from the top], boxes are [left, top, right, bottom]. It is the real room.']
    angle = [2 * math.degrees(math.atan(s / 2 / f)) for s, f in ((c.width, c.d['fx']), (c.height, c.d['fy']))]
    t.append('Its camera in the coordinates of the model: position %s, looking along %s, up %s; field of view %.1f degrees across and %.1f upright, picture %d x %d.'
             % (*([round(x, 3) for x in v] for v in (c.position, c.forward, c.up)), *angle, c.width, c.height))
    if not geometry.inside(room.free, c.position[0], c.position[2]):
        t.append('The camera stands outside of the MODEL room, so a wall of the model is probably in the wrong place.')
    t.append('Where the walls of the MODEL lie in picture 1; for some places along the wall the point at the floor and at the ceiling:')
    n = 0
    for w in room.mountable:
        steps = [0.0] + [k * 0.5 for k in range(1, int(w.length / 0.5 - 0.2) + 1)] + [w.length]
        found = [(u, mark(w.point(u, 0)), mark(w.point(u, w.top))) for u in steps if any(free(w, min(w.length - 0.02, max(0.02, u)), h * w.top) for h in (.1, .3, .5, .7, .9))]
        if found:
            n += 1
            t.append('- %s: %s' % (w.id, '; '.join('along %.2f floor %s ceiling %s' % (u, a or 'outside', b or 'outside') for u, a, b in found)))
        for kind, u0, u1, low, high, i in w.openings:
            if any(free(w, u0 + (u1 - u0) * a, low + (high - low) * b) for a in (.1, .5, .9) for b in (.1, .5, .9)):
                q = [c.project(w.point(u, y)) for u in (u0, u1) for y in (low, high)]
                if min(p[2] for p in q) > 0.1:
                    limit = [min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)]
                    t.append('  - %s "%s" of the model: box %s' % (kind, i, [round(1000 * min(1, max(0, v))) for v in limit]))
    if not n:
        t.append('- no wall of the model is in the picture')
    found = seen_from(room, objects, c)
    t.append('Objects of the MODEL in picture 1, the nearest first: ' + ('; '.join('"%s" box %s, %.1f m away' % (o['id'], box, away) for away, o, box in found) or 'none'))
    return '\n'.join(t), dict(walls=n, objects=len(found))

