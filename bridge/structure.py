"""Changing the room itself: walls, partitions, doors, windows, passages and the height.

The assistant says what it wants in short: which wall moves, where a door is, or the whole outline. This file builds everything that
follows from it: wall pieces with their openings, floor, ceiling and the elements for finding the room again with the phone. Then it
checks the result strictly. Nothing is written here, see objects.Store.

"room" in the changes, every key optional; they are used in this order:
    "outline"      [[x, z, "wall-1"], ...]   all corners in order, each with the id of the wall that starts there
    "move"         {"wall-1": 0.3}           metres, outwards positive; the neighbours follow
    "height"       2.7
    "partitions"   {"partition-1": {"a": [x, z], "b": [x, z]} or null}      thin walls inside the room, seen from both sides
    "openings"     {"door-1": {"kind", "wall", "along": [from, to], "bottom", "top"} or null}
                   with a picture "box": [left, top, right, bottom] in thousandths of picture 1 instead of along, bottom and top
or "scanned" for the room as it was scanned.
"""
import json
import math
import re

import geometry
from objects import is_number

ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
KINDS = ('door', 'window', 'passage')
MAX_CORNERS, MIN_EDGE, TOUCH, MIN_OPENING, STRIP = 60, 0.03, 0.05, 0.2, 0.15
NUDGE = 0.8                 # metres that a standing thing may be moved by itself when a wall comes closer


def near(p, q, d=0.02):
    return math.dist(p, q) < d


def signed(p):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])) / 2


def full(s, height):
    return s.get('bottom', 0) < 0.01 and s.get('top', height) > height - 0.01


def read(d):
    """The room in the short form, with plain lists: {height, outline or None, partitions, openings, colors}.
    outline is None for a room that was modelled by hand and has built-in things: its walls cannot be changed."""
    h, room = d['height'], geometry.Room(d)
    pieces = [(p, s['id']) for s in d['surfaces'] for p in [s] + s.get('with', []) if s['mount'] and full(p, h) and not s['id'].startswith('partition-')]
    points = [list(p) for p in d['interior']]
    if signed(points) < 0:
        points.reverse()
    outline = []
    for a, b in zip(points, points[1:] + points[:1]):
        found = [i for p, i in pieces if near(p['a'], a) and near(p['b'], b)]
        outline.append([*a, found[0]] if found else None)
    same = all(len(d[k]) == len(points) and all(any(near(p, q) for q in points) for p in d[k]) for k in ('floor', 'free'))
    others = [s for s in d['surfaces'] if not s['id'].startswith('partition-')]
    if None in outline or not same or len(pieces) != len(points) or len({o[2] for o in outline}) != len(others):
        outline = None
    partitions = {s['id'][:-1]: dict(a=list(s['a']), b=list(s['b'])) for s in d['surfaces'] if re.fullmatch(r'partition-.*a', s['id'])}
    openings, passages = {}, {x['id'] for x in d['doors'] if x.get('open')}
    for w in room.mountable:
        for kind, u0, u1, bottom, top, i in w.openings:
            openings[i] = dict(kind='passage' if i in passages else kind, wall=w.id, along=[round(u0, 3), round(u1, 3)], bottom=round(bottom, 3), top=round(top, 3))
    return dict(height=h, outline=outline, partitions=partitions, openings=openings, colors={s['id']: s['color'] for s in d['surfaces'] if s.get('color')})


def describe(d):
    """For the assistant, in the format in which it writes changes."""
    r = read(d)
    out = dict(height=r['height'], openings=r['openings'])
    if r['outline']:
        out.update(outline=[[round(x, 3), round(z, 3), i] for x, z, i in r['outline']], partitions=r['partitions'])
    return out


def text(d):
    r = describe(d)
    return ('The structure of the room, as "room" in the changes takes it:' if 'outline' in r else
            'The structure of the room. It was modelled by hand: only its doors, windows and passages can be changed, not the walls:') + '\n' + json.dumps(r, ensure_ascii=False)


# --- the change ---

def runs(outline):
    """[(wall id, [edge numbers])] in order; a wall can have short pieces around the corner, such as the sides of a niche."""
    n, out = len(outline), []
    first = next((i for i in range(n) if outline[i][2] != outline[i - 1][2]), 0)
    for k in range(n):
        i = (first + k) % n
        if out and out[-1][0] == outline[i][2]:
            out[-1][1].append(i)
        else:
            out.append((outline[i][2], [i]))
    return out


def edge(outline, i):
    return outline[i][:2], outline[(i + 1) % len(outline)][:2]


def main_edge(outline, wall):
    """Number of the longest piece of a wall, None if there is no such wall."""
    found = [i for i, p in enumerate(outline) if p[2] == wall]
    return max(found, key=lambda i: math.dist(*edge(outline, i))) if found else None


def cross(p, d, q, e):
    """Where the line p + d meets q + e, None when they are nearly parallel."""
    c = d[0] * e[1] - d[1] * e[0]
    if abs(c) < 0.05 * math.hypot(*d) * math.hypot(*e):
        return None
    k = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / c
    return [p[0] + d[0] * k, p[1] + d[1] * k]


def move(outline, wall, by):
    """(new outline, error). Outwards is positive. The two neighbours become longer or shorter, a wall in the same line gets a step."""
    n, i = len(outline), main_edge(outline, wall)
    a, b = edge(outline, i)
    length = math.dist(a, b)
    d = [(b[k] - a[k]) / length for k in (0, 1)]
    out = [d[1] * by, -d[0] * by]                 # the normal of a wall is (-dz, dx) and points inwards
    p, q = [a[k] + out[k] for k in (0, 1)], [b[k] + out[k] for k in (0, 1)]
    before, after = edge(outline, i - 1), edge(outline, (i + 1) % n)
    u = cross(p, d, before[0], [before[1][k] - before[0][k] for k in (0, 1)])
    v = cross(p, d, after[0], [after[1][k] - after[0][k] for k in (0, 1)])
    new = [list(x) for x in outline]
    new[i][:2] = u or p
    new[(i + 1) % n][:2] = v or q
    for k, old in ((i - 1, before), (i, (a, b)), ((i + 1) % n, after)):
        x, y = edge(new, k % n)
        e, f = [old[1][m] - old[0][m] for m in (0, 1)], [y[m] - x[m] for m in (0, 1)]
        if math.hypot(*f) < MIN_EDGE or e[0] * f[0] + e[1] * f[1] <= 0:
            if (k % n == (i - 1) % n and u is None) or (k % n == (i + 1) % n and v is None):
                continue            # replaced by a step below
            return outline, 'moving "%s" by %.2f leaves nothing of "%s"; write the new "outline" instead' % (wall, by, outline[k % n][2])
    if v is None:
        new.insert(i + 1, [*q, wall])
        new[(i + 2) % len(new)][:2] = b
    if u is None:
        new.insert(i, [*a, wall])
    return new, None


def distance(p, a, b):
    """From a point to a piece of a line."""
    e, q = [b[k] - a[k] for k in (0, 1)], [p[k] - a[k] for k in (0, 1)]
    t = max(0, min(1, (q[0] * e[0] + q[1] * e[1]) / max(e[0] ** 2 + e[1] ** 2, 1e-9)))
    return math.dist(p, [a[k] + t * e[k] for k in (0, 1)])


def outline_errors(o):
    n, e = len(o), []
    for i in range(n):
        a, b = edge(o, i)
        c = o[(i + 2) % n][:2]
        if math.dist(a, b) < MIN_EDGE:
            return ['outline: corner %d (%.2f, %.2f) and the next one are the same place' % (i + 1, *a)]
        d, f = [b[k] - a[k] for k in (0, 1)], [c[k] - b[k] for k in (0, 1)]
        if d[0] * f[0] + d[1] * f[1] < -0.999 * math.hypot(*d) * math.hypot(*f):
            e.append('outline: the wall turns back on itself at corner (%.2f, %.2f)' % tuple(b))
    for i in range(n):
        for j in range(n):
            if j in (i, (i - 1) % n):
                continue
            if distance(o[i][:2], *edge(o, j)) < TOUCH and not (j == (i + 1) % n or j == (i - 2) % n):
                e.append('outline: corner %d (%.2f, %.2f) lies on "%s", the room would fall into two parts' % (i + 1, *o[i][:2], o[j][2]))
    from rooms import crosses
    if not e and crosses([p[:2] for p in o]):
        e.append('the outline crosses itself')
    if not e and abs(signed([p[:2] for p in o])) < 1.5:
        e.append('the outline has an area of only %.2f m2' % abs(signed([p[:2] for p in o])))
    seen = [w for w, _ in runs(o)]
    e += ['outline: "%s" is used for two walls that are not next to each other, give one of them a new id' % w for w in sorted({w for w in seen if seen.count(w) > 1})]
    return e


def shape_errors(c):
    """Whether the change has the right form at all."""
    e = []
    if not isinstance(c, dict):
        return ['"room" must be an object, or "scanned" to restore the scanned room']
    e += ['room: unknown key "%s", possible are outline, move, height, partitions, openings' % str(k)[:40] for k in c if k not in ('outline', 'move', 'height', 'partitions', 'openings')]
    if not c:
        e.append('"room" is empty')
    o = c.get('outline')
    if 'outline' in c and not (isinstance(o, list) and 3 <= len(o) <= MAX_CORNERS and all(isinstance(p, list) and len(p) == 3 and all(is_number(v, -50, 50) for v in p[:2])
                               and isinstance(p[2], str) and ID.fullmatch(p[2]) and p[2] != 'floor' and not p[2].startswith('partition') for p in o)):
        e.append('room.outline must be a list of 3..%d corners [x, z, "wall-id"]' % MAX_CORNERS)
    for k in ('move', 'partitions', 'openings'):
        if not isinstance(c.get(k, {}), dict):
            e.append('room.%s must be an object' % k)
    if e:
        return e
    e += ['room.move: "%s" must be a distance of -10..10 metres, not 0' % str(k)[:40] for k, v in c.get('move', {}).items() if not is_number(v, -10, 10) or not v]
    if 'height' in c and not is_number(c['height'], 1.9, 6):
        e.append('room.height must be 1.9..6 m')
    for i, p in c.get('partitions', {}).items():
        if not re.fullmatch(r'partition-[a-z0-9-]{1,25}', i):
            e.append('room.partitions: the id "%s" must look like "partition-1"' % str(i)[:40])
        elif p is not None and not (isinstance(p, dict) and set(p) == {'a', 'b'} and all(isinstance(p[k], list) and len(p[k]) == 2 and all(is_number(v, -50, 50) for v in p[k]) for k in 'ab')):
            e.append('room.partitions "%s" must be {"a": [x, z], "b": [x, z]}, or null to remove it' % i)
    for i, x in c.get('openings', {}).items():
        where = 'room.openings "%s"' % str(i)[:40]
        if not ID.fullmatch(i):
            e.append(where + ': bad id')
        elif x is None:
            continue
        elif not isinstance(x, dict):
            e.append(where + ' must be an object, or null to remove it')
        else:
            place = ('box',) if 'box' in x else ('along', 'bottom', 'top')
            wrong = sorted(set(x) ^ {'kind', 'wall', *place})
            if wrong:
                e.append('%s needs exactly kind, wall and %s (wrong or missing: %s)' % (where, ', '.join(place), ', '.join(str(w)[:20] for w in wrong)))
                continue
            if x['kind'] not in KINDS:
                e.append('%s: kind must be one of %s' % (where, ', '.join(KINDS)))
            if not isinstance(x['wall'], str):
                e.append(where + ': wall must be a wall id')
            if 'box' in x:
                b = x['box']
                if not (isinstance(b, list) and len(b) == 4 and all(is_number(v, 0, 1000) for v in b) and b[0] < b[2] and b[1] < b[3]):
                    e.append(where + ': box must be [left, top, right, bottom] in thousandths of picture 1')
            elif not (isinstance(x['along'], list) and len(x['along']) == 2 and all(is_number(v, -20, 50) for v in x['along']) and all(is_number(x[k], 0, 10) for k in ('bottom', 'top'))):
                e.append(where + ': along must be [from, to] in metres, bottom and top heights in metres')
    return e


def edit(data, change, camera=None):
    """(new room data, errors). `camera`: frames.Camera of picture 1, for places marked in it."""
    e = shape_errors(change)
    if e:
        return None, e
    r, old = read(data), geometry.Room(data)
    if r['outline'] is None and any(k in change for k in ('outline', 'move', 'height', 'partitions')):
        return None, ['this room was modelled by hand: only its "openings" can be changed']
    outline, colors = [list(p) for p in r['outline'] or []], dict(r['colors'])
    if 'outline' in change:
        outline = [list(p) for p in change['outline']]
        if signed([p[:2] for p in outline]) < 0:        # the other way round: every wall keeps its two corners
            n = len(outline)
            outline = [[*outline[(n - k) % n][:2], outline[(n - k - 1) % n][2]] for k in range(n)]
        e += outline_errors(outline)
        for w, _ in runs(outline):                      # a new wall looks like the one before it
            if w not in colors and w not in old.walls:
                ids = [x for x, _ in runs(outline)]
                like = next((colors[x] for x in ids[:ids.index(w)][::-1] + ids[::-1] if x in colors), None)
                if like:
                    colors[w] = like
    for w, by in change.get('move', {}).items():
        if e:
            break
        if main_edge(outline, w) is None:
            e.append('room.move: "%s" must be one of %s' % (w[:40], ', '.join(i for i, _ in runs(outline))))
            continue
        outline, error = move(outline, w, by)
        e += [error] if error else outline_errors(outline)
    if e:
        return None, e[:20]
    height = change.get('height', r['height'])
    partitions = {k: v for k, v in {**r['partitions'], **change.get('partitions', {})}.items() if v}
    e += ['room.partitions: there is no "%s" to remove' % k for k, v in change.get('partitions', {}).items() if v is None and k not in r['partitions']]
    if r['outline'] is None:
        new = json.loads(json.dumps(data))
    else:
        new = build(data, outline, partitions, height, colors)
        polygon = [p[:2] for p in outline]
        for k, p in partitions.items():
            if k in change.get('partitions', {}) or 'outline' in change or 'move' in change:
                m = [(p['a'][n] + p['b'][n]) / 2 for n in (0, 1)]
                if math.dist(p['a'], p['b']) < 0.3:
                    e.append('partition "%s" is shorter than 0.3 m' % k)
                elif not geometry.inside(polygon, *m, 0.02) or not all(geometry.inside(polygon, *p[n], 0.01) or min(distance(p[n], *edge(outline, i)) for i in range(len(outline))) < TOUCH for n in 'ab'):
                    e.append('partition "%s" is not inside of the room' % k)
    if e:
        return None, e[:20]
    # A room that was drawn as a file cannot show the change, from now on it is drawn from the numbers.
    new.pop('modelFile', None)
    room = geometry.Room(dict(new, doors=[], windows=[]))
    openings, e = place_openings(r, old, room, change.get('openings', {}), height, camera)
    if e:
        return None, e[:20]
    new['doors'], new['windows'] = [], []
    for i, x in openings.items():
        w = room.walls[x['wall']]
        a, b = (w.point(u, 0) for u in x['along'])
        item = dict(id=i, a=[round(a[0], 4), round(a[2], 4)], b=[round(b[0], 4), round(b[2], 4)], bottom=round(x['bottom'], 4), top=round(x['top'], 4))
        if x['kind'] == 'passage':
            item['open'] = True
        new['windows' if x['kind'] == 'window' else 'doors'].append(item)
    from rooms import room_errors           # rooms.py needs objects.py, and that one this file
    e = room_errors(new)
    return (None, e) if e else (new, [])


def build(data, outline, partitions, height, colors):
    points = [[round(v, 4) for v in p[:2]] for p in outline]
    surfaces = []
    for w, edges in runs(outline):
        main = max(edges, key=lambda i: math.dist(*edge(outline, i)))
        pieces = {i: dict(a=points[i], b=points[(i + 1) % len(points)]) for i in edges}
        s = dict(id=w, **pieces[main], mount=True)
        strips = [pieces[i] for i in edges if i != main]
        if strips:
            s['with'] = strips
        if w in colors:
            s['color'] = colors[w]
        surfaces.append(s)
    for k, p in partitions.items():
        a, b = ([round(v, 4) for v in p[n]] for n in 'ab')
        for side, x, y in (('a', a, b), ('b', b, a)):
            surfaces.append(dict(id=k + side, a=x, b=y, mount=True, **({'color': colors[k + side]} if k + side in colors else {})))
    walls = []                  # what RoomPlan can measure, for finding the room again; the same as in the app
    for s in surfaces:
        if s['id'].startswith('partition-') and s['id'].endswith('b'):
            continue
        walls.append(dict(id=s['id'], a=s['a'], b=s['b']))
        walls += [dict(id='%s-strip%d' % (s['id'], n), a=p['a'], b=p['b']) for n, p in enumerate(s.get('with', [])) if math.dist(p['a'], p['b']) >= STRIP]
    keep = {k: data[k] for k in ('name', 'title', 'floorColor', 'fixtures') if k in data}
    return dict(keep, height=height, interior=points, floor=points, free=points, walls=walls, surfaces=surfaces, doors=[], windows=[])


def same_place(old, room, wall, x, z):
    """The wall of the changed room that is where the point of the old wall was: the same id, or else the one in the same place."""
    if wall in room.walls and room.walls[wall].mount:
        return room.walls[wall]
    n = old.walls[wall].normal
    found = [w for w in room.mountable if w.normal[0] * n[0] + w.normal[1] * n[1] > 0.95 and abs(w.out(x, z)) < 0.1 and -0.02 <= w.along(x, z) <= w.length + 0.02]
    return min(found, key=lambda w: abs(w.out(x, z))) if found else None


def place_openings(r, old, room, wanted, height, camera):
    """({id: opening}, errors): the old ones stay where they are in the room, the wanted ones come on top."""
    out, e = {}, []
    for i, x in r['openings'].items():
        if i in wanted:
            continue
        ends = [old.walls[x['wall']].point(u, 0) for u in x['along']]
        w = same_place(old, room, x['wall'], (ends[0][0] + ends[1][0]) / 2, (ends[0][2] + ends[1][2]) / 2)
        if not w:
            e.append('"%s" was on "%s", which is gone. Give it a place in "openings", or null' % (i, x['wall']))
            continue
        u = sorted(w.along(p[0], p[2]) for p in ends)
        top = x['top'] if x['top'] <= height else height if x['top'] - height < 0.1 else x['top']
        if u[0] >= -0.05 and u[1] <= w.length + 0.05:
            u = [max(0, u[0]), min(w.length, u[1])]
        out[i] = dict(x, wall=w.id, along=u, top=top)
    for i, x in wanted.items():
        if x is None:
            if i not in r['openings']:
                e.append('there is no opening "%s" to remove' % i)
            continue
        if x['wall'] not in room.walls or not room.walls[x['wall']].mount:
            e.append('"%s": wall must be one of %s' % (i, ', '.join(w.id for w in room.mountable)))
            continue
        if x['wall'].startswith('partition-') and r['openings'].get(i, {}).get('wall') != x['wall']:
            e.append('"%s": a partition cannot have openings. For a passage leave a gap between two partitions' % i)
            continue
        if 'box' in x:
            if not camera:
                e.append('"%s": there is no picture with this command, use along, bottom and top' % i)
                continue
            found = camera.on_wall(room.walls[x['wall']], x['box'])
            if not found:
                e.append('"%s": in the picture this box does not lie on "%s"' % (i, x['wall']))
                continue
            u0, u1, bottom, top = found
            if x['kind'] != 'window' and bottom < 0.2:
                bottom = 0.0
            x = dict(kind=x['kind'], wall=x['wall'], along=[u0, u1], bottom=max(0.0, bottom), top=min(height, top))
            length = room.walls[x['wall']].length
            if u0 > -0.15 and u1 < length + 0.15:           # a box is never exact at the corner
                x['along'] = [max(0.0, u0), min(length, u1)]
        out[i] = dict(x, along=sorted(x['along']))
    for i, x in out.items():
        w, (u0, u1) = room.walls[x['wall']], x['along']
        if u0 < -0.001 or u1 > w.length + 0.001:
            e.append('"%s" does not fit on "%s": it spans along %.2f..%.2f, the wall is 0..%.2f. Give it another place in "openings", or null' % (i, w.id, u0, u1, w.length))
        elif u1 - u0 < MIN_OPENING or x['top'] - x['bottom'] < MIN_OPENING:
            e.append('"%s" is smaller than %.1f m' % (i, MIN_OPENING))
        elif x['top'] > height + 0.001:
            e.append('"%s" reaches up to %.2f, the ceiling is at %.2f' % (i, x['top'], height))
    ids = list(out)
    for n, i in enumerate(ids):
        for j in ids[n + 1:]:
            a, b = out[i], out[j]
            if a['wall'] == b['wall'] and min(a['along'][1], b['along'][1]) - max(a['along'][0], b['along'][0]) > 0.01 and min(a['top'], b['top']) - max(a['bottom'], b['bottom']) > 0.01:
                e.append('"%s" and "%s" overlap on "%s"' % (i, j, a['wall']))
    return out, e


# --- what stands in the room ---

def carry(old, room, objects):
    """Takes things along when the room changes: ({id: new anchor}, errors). What hangs stays at its place on the wall and moves with it,
    what stands is pushed away from a wall that comes closer."""
    moved, e = {}, []
    for i, o in objects.items():
        a, parts, covers = o['anchor'], o['parts'], o.get('covers')
        if a['to'] == 'wall':
            x, _, z = old.walls[a['wall']].point(a['along'], a['height'])
            w = same_place(old, room, a['wall'], x, z)
            if not w:
                e.append('"%s" hung on "%s", which is gone. Give it another place in "upsert", or remove it' % (i, a['wall']))
                continue
            new = dict(a, wall=w.id, along=round(w.along(x, z), 4))
            if abs(new['along'] - a['along']) < 0.001:
                new['along'] = a['along']
        else:
            new = a
        why = geometry.placement_errors(room, new, parts, covers)
        if why and a['to'] == 'wall':
            new = slide(room, new, parts, covers)
        elif why:
            new = nudge(room, new, parts)
        if new is None:
            e.append('"%s" does not fit any more (%s). Move or remove it in the same change' % (i, why[0]))
        elif new != a:
            moved[i] = new
    return moved, e


def slide(room, a, parts, covers):
    """The nearest place on the same wall within NUDGE."""
    for k in range(1, int(NUDGE / 0.05) + 1):
        for s in (1, -1):
            b = dict(a, along=round(a['along'] + s * k * 0.05, 4))
            if not geometry.placement_errors(room, b, parts, covers):
                return b
    return None


def nudge(room, a, parts):
    for k in range(1, int(NUDGE / 0.05) + 1):
        for n in range(16):
            b = dict(a, x=round(a['x'] + k * 0.05 * math.cos(math.pi * n / 8), 4), z=round(a['z'] + k * 0.05 * math.sin(math.pi * n / 8), 4))
            if not geometry.placement_errors(room, b, parts):
                return b
    return None


def summary(old, new):
    """What is different, for the log."""
    a, b = read(old), read(new)
    t = ['height %.2f -> %.2f' % (a['height'], b['height'])] if a['height'] != b['height'] else []
    if a['outline'] and b['outline'] and a['outline'] != b['outline']:
        t.append('outline %d -> %d corners, %.1f -> %.1f m2' % (len(a['outline']), len(b['outline']), abs(signed(old['interior'])), abs(signed(new['interior']))))
    for k in ('partitions', 'openings'):
        for i in sorted(set(a[k]) | set(b[k])):
            x, y = a[k].get(i), b[k].get(i)
            if x != y:
                t.append('%s %s' % (i, 'added ' + json.dumps(y) if not x else 'removed' if not y else 'now ' + json.dumps(y)))
    return '; '.join(t) or 'nothing'

