"""Room geometry shared by the validator and the tests. The app has the same math.

Model coordinates: metres, Y up, floor at y = 0. A wall runs from a (left end) to b (right end) as seen from
inside the room. The origin of an object is its anchor point: the point that touches the wall or the floor.
Object frame: x to the right, y up, z away from the wall (wall object) or towards its front (floor object).
"""
import json
import math

EPS = 0.005
MAX_COVER = 0.4         # depth of something that covers a window


class Wall:
    def __init__(self, d, height):
        self.id, self.a, self.b, self.mount = d['id'], d['a'], d['b'], d['mount']
        self.bottom, self.top = d.get('bottom', 0.0), d.get('top', height)
        dx, dz = self.b[0] - self.a[0], self.b[1] - self.a[1]
        self.length = math.hypot(dx, dz)
        self.dir = (dx / self.length, dz / self.length)
        self.normal = (-self.dir[1], self.dir[0])      # (x, z), points into the room
        self.openings = []                             # (kind, along min, along max, bottom, top, id)
        self.color = d.get('color')
        self.strips = [Wall(dict(id=self.id, a=s['a'], b=s['b'], bottom=s.get('bottom', 0.0), top=s.get('top', height), mount=False), height)
                       for s in d.get('with', [])]     # more pieces that share covering and trim

    def point(self, along, y):
        return self.a[0] + self.dir[0] * along, y, self.a[1] + self.dir[1] * along

    def along(self, x, z):
        return (x - self.a[0]) * self.dir[0] + (z - self.a[1]) * self.dir[1]

    def out(self, x, z):
        return (x - self.a[0]) * self.normal[0] + (z - self.a[1]) * self.normal[1]


class Room:
    def __init__(self, d):
        self.data = d
        self.name, self.height, self.fixtures = d['name'], d['height'], d['fixtures']
        self.interior, self.floor, self.free, self.floor_color = d['interior'], d['floor'], d['free'], d.get('floorColor')
        self.doors = {}                                # door id -> (wall, along min, along max, bottom, top)
        self.walls = {s['id']: Wall(s, self.height) for s in d['surfaces']}
        self.mountable = [w for w in self.walls.values() if w.mount]
        for kind, group in (('door', d['doors']), ('window', d['windows'])):
            for e in group:
                x, z = [(e['a'][k] + e['b'][k]) / 2 for k in (0, 1)]
                w = min((w for w in self.mountable if -EPS <= w.along(x, z) <= w.length + EPS), key=lambda w: abs(w.out(x, z)))
                u = sorted((w.along(*e['a']), w.along(*e['b'])))
                w.openings.append((kind, u[0], u[1], e['bottom'], e['top'], e['id']))
                if kind == 'door':
                    self.doors[e['id']] = (w, u[0], u[1], e['bottom'], e['top'])

    @classmethod
    def load(cls, path):
        with open(path, encoding='utf-8') as f:
            return cls(json.load(f))


def part_half(p):
    if p['shape'] == 'box':
        return [v / 2 for v in p['size']]
    r, h = p['radius'], p['length'] / 2
    return {'x': [h, r, r], 'y': [r, h, r], 'z': [r, r, h]}[p.get('axis', 'y')]


def bounds(parts):
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for p in parts:
        for k, h in enumerate(part_half(p)):
            lo[k], hi[k] = min(lo[k], p['offset'][k] - h), max(hi[k], p['offset'][k] + h)
    return lo, hi


def object_frame(room, anchor):
    """Anchor point and the x, z axes of the object frame in model coordinates, axes as (x, z)."""
    if anchor['to'] == 'wall':
        w = room.walls[anchor['wall']]
        return w.point(anchor['along'], anchor['height']), w.dir, w.normal
    a = math.radians(anchor['yaw'])
    return (anchor['x'], 0.0, anchor['z']), (math.cos(a), -math.sin(a)), (math.sin(a), math.cos(a))


def inside(polygon, x, z, margin=0.05):
    return footprint_fits(polygon, ((x, 0, z), (1, 0), (0, 1)), [-margin, 0, -margin], [margin, 0, margin])


def footprint_fits(polygon, frame, lo, hi):
    """True when the footprint lies inside the polygon: no polygon edge crosses it and its centre is inside."""
    (ox, _, oz), ax, az = frame
    poly = [((p[0] - ox) * ax[0] + (p[1] - oz) * ax[1], (p[0] - ox) * az[0] + (p[1] - oz) * az[1]) for p in polygon]
    mx, mz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
    x0, x1, z0, z1 = min(lo[0] + EPS, mx), max(hi[0] - EPS, mx), min(lo[2] + EPS, mz), max(hi[2] - EPS, mz)
    inside = False
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        if (p[1] > mz) != (q[1] > mz) and mx < (q[0] - p[0]) * (mz - p[1]) / (q[1] - p[1]) + p[0]:
            inside = not inside
        t0, t1 = 0.0, 1.0       # Liang-Barsky clipping of the edge against the rectangle
        for start, d, low, high in ((p[0], q[0] - p[0], x0, x1), (p[1], q[1] - p[1], z0, z1)):
            if abs(d) < 1e-9:
                if start < low or start > high:
                    t1 = -1.0
                continue
            u, v = sorted(((low - start) / d, (high - start) / d))
            t0, t1 = max(t0, u), min(t1, v)
        if t0 <= t1:
            return False
    return inside


def placement_errors(room, anchor, parts, covers=None):
    """Checks by bounding dimensions that the object touches its support, stays on it and in the room.
    covers "window": a curtain, a blind or its rod. It may hang in front of windows, and beyond the end of its wall in
    front of a niche, but not in front of a door."""
    lo, hi = bounds(parts)
    size = 'object is %.2f wide, %.2f high, %.2f deep; ' % tuple(hi[k] - lo[k] for k in range(3))
    e = []
    if anchor['to'] == 'wall':
        w = room.walls[anchor['wall']]
        left, right = anchor['along'] + lo[0], anchor['along'] + hi[0]
        low, high = anchor['height'] + lo[1], anchor['height'] + hi[1]
        if abs(lo[2]) > EPS:
            e.append('the back must lie on the wall: the smallest z of all parts must be 0, it is %.3f' % lo[2])
        if not (lo[0] - EPS <= 0 <= hi[0] + EPS and lo[1] - EPS <= 0 <= hi[1] + EPS):
            e.append('the anchor point (origin) must be within the back of the object')
        if covers and hi[2] - lo[2] > MAX_COVER + EPS:
            e.append(size + 'something that covers a window is at most %.2f deep' % MAX_COVER)
        if covers and not -EPS <= anchor['along'] <= w.length + EPS:
            e.append('the anchor point must be on wall %s, along 0..%.3f' % (w.id, w.length))
        if not covers and (left < -EPS or right > w.length + EPS):
            e.append(size + 'it spans along %.3f..%.3f but wall %s is 0..%.3f' % (left, right, w.id, w.length))
        if low < -EPS or high > w.top + EPS:
            e.append(size + 'it spans height %.3f..%.3f but the wall is 0..%.3f' % (low, high, w.top))
        for kind, u0, u1, b, t in in_front(room, w, covers):
            if left < u1 - EPS and right > u0 + EPS and low < t - EPS and high > b + EPS:
                e.append(size + 'it covers the %s (along %.3f..%.3f, height %.3f..%.3f)' % (kind, u0, u1, b, t))
        polygon = room.free
    else:
        if abs(lo[1]) > EPS:
            e.append('the object must stand on the floor: the smallest y of all parts must be 0, it is %.3f' % lo[1])
        if not (lo[0] - EPS <= 0 <= hi[0] + EPS and lo[2] - EPS <= 0 <= hi[2] + EPS):
            e.append('the anchor point (origin) must be within the footprint of the object')
        if hi[1] > room.height + EPS:
            e.append(size + 'the ceiling is at %.3f' % room.height)
        polygon = room.floor
    if not e and not footprint_fits(polygon, object_frame(room, anchor), lo, hi):
        e.append(size + 'its footprint does not fit into the free floor area here (walls, wardrobe, window niche)')
    return e


def in_front(room, wall, covers):
    """Openings that an object on this wall must leave free, as (kind, along min, along max, bottom, top) of this wall."""
    if not covers:
        return [o[:5] for o in wall.openings]
    found = []
    for w in room.mountable:        # a curtain can reach the next wall in the same plane
        if w.normal[0] * wall.normal[0] + w.normal[1] * wall.normal[1] > 0.999 and abs(wall.out(*w.a)) < 0.02:
            shift = wall.along(*w.a)
            found += [(k, u0 + shift, u1 + shift, b, t) for k, u0, u1, b, t, _ in w.openings if k == 'door']
    return found


def drag(room, anchor, parts, target, covers=None):
    """Moves the anchor towards target on the same support and returns the new anchor. It slides along walls,
    openings and the wardrobe. target: (along, height) for a wall object, (x, z) for a floor object."""
    keys = ('along', 'height') if anchor['to'] == 'wall' else ('x', 'z')

    def at(u, v):
        return dict(anchor, **{keys[0]: u, keys[1]: v})

    def fits(u, v):
        return not placement_errors(room, at(u, v), parts, covers)
    u, v = target
    if anchor['to'] == 'wall':
        lo, hi = bounds(parts)
        w = room.walls[anchor['wall']]
        if covers:
            u = max(0, min(w.length, u))
        else:
            u = max(-lo[0], min(w.length - hi[0], u))
        v = max(-lo[1], min(w.top - hi[1], v))
    if fits(u, v):
        return at(u, v)
    p, q = anchor[keys[0]], anchor[keys[1]]

    def farthest(test):
        if test(1.0):
            return 1.0
        a, b = 0.0, 1.0
        for _ in range(12):
            m = (a + b) / 2
            a, b = (m, b) if test(m) else (a, m)
        return a
    p0 = p
    p = p0 + (u - p0) * farthest(lambda m: fits(p0 + (u - p0) * m, q))
    q0 = q
    q = q0 + (v - q0) * farthest(lambda m: fits(p, q0 + (v - q0) * m))
    return at(p, q)


def ray_object(room, o, origin, d):
    """Distance to the bounding box of an object, or None."""
    (px, py, pz), ax, az = object_frame(room, o['anchor'])
    lo, hi = bounds(o['parts'])
    r = (origin[0] - px, origin[1] - py, origin[2] - pz)
    start = (r[0] * ax[0] + r[2] * ax[1], r[1], r[0] * az[0] + r[2] * az[1])
    step = (d[0] * ax[0] + d[2] * ax[1], d[1], d[0] * az[0] + d[2] * az[1])
    t0, t1 = 0.0, math.inf
    for k in range(3):
        if abs(step[k]) < 1e-9:
            if not lo[k] <= start[k] <= hi[k]:
                return None
            continue
        u, v = sorted(((lo[k] - start[k]) / step[k], (hi[k] - start[k]) / step[k]))
        t0, t1 = max(t0, u), min(t1, v)
    return t0 if t0 <= t1 else None


def raycast(room, origin, direction, objects=()):
    """First model surface hit by the ray, plus the id of an added object in front of it."""
    n = math.sqrt(sum(v * v for v in direction))
    d = [v / n for v in direction]
    hits = []
    for w in room.walls.values():
        down = d[0] * w.normal[0] + d[2] * w.normal[1]
        if down >= -1e-6:
            continue            # seen from behind or parallel
        t = -w.out(origin[0], origin[2]) / down
        along, y = w.along(origin[0] + d[0] * t, origin[2] + d[2] * t), origin[1] + d[1] * t
        if t > 1e-4 and 0 <= along <= w.length and w.bottom <= y <= w.top:
            opening = [k for k, u0, u1, b, top, _ in w.openings if u0 <= along <= u1 and b <= y <= top]
            hits.append(dict(surface=w.id, distance=t, along=along, height=y, opening=opening[0] if opening else None))
    if d[1] < -1e-6:
        hits.append(dict(surface='floor', distance=-origin[1] / d[1]))
    if d[1] > 1e-6:
        hits.append(dict(surface='ceiling', distance=(room.height - origin[1]) / d[1]))
    hits = [h for h in hits if h['distance'] > 1e-4]
    if not hits:
        return None
    best = min(hits, key=lambda h: h['distance'])
    best['point'] = [origin[k] + d[k] * best['distance'] for k in range(3)]
    near = [(ray_object(room, o, origin, d), o['id']) for o in objects]
    near = [x for x in near if x[0] is not None and x[0] < best['distance'] + 0.01]
    best['object'] = min(near)[1] if near else None
    return best
