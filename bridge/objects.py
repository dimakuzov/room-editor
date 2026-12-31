"""Strict validation of changes.json and the versioned store the phone synchronises with."""
import copy
import json
import logging
import math
import os
import re
import unicodedata
import uuid

import geometry
import shapes

MAX_OBJECTS, MAX_PARTS, MAX_UNDO = 60, 80, 5
GEOMETRY = 'room:geometry'
log = logging.getLogger('bridge')
ID = re.compile(r'[a-z0-9][a-z0-9-]{0,39}')
COLOR = re.compile(r'#[0-9A-Fa-f]{6}')
TEXTURE = re.compile(r'[0-9a-f]{16}')
# pattern: (default joint/second color, default length, default width, default joint), None = parameter not used
PATTERNS = {
    'paint': (None, None, None, None),
    'concrete': (None, None, None, None),
    'wood': ('#5A4632', 1.2, 0.12, 0.002),
    'tile': ('#D0CDC6', 0.3, 0.3, 0.003),
    'brick': ('#CFC8BC', 0.25, 0.065, 0.01),
    'stripes': ('#FFFFFF', None, 0.1, None),
}


def is_number(v, low, high):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and low <= v <= high


def is_color(v):
    return isinstance(v, str) and bool(COLOR.fullmatch(v))


def loads(text):
    def refuse(name):
        raise ValueError('%s is not allowed' % name)
    return json.loads(text, parse_constant=refuse)


def _keys(d, required, optional, where, e):
    e += ['%s: missing "%s"' % (where, k) for k in required if k not in d]
    e += ['%s: unknown key "%s"' % (where, str(k)[:40]) for k in d if k not in required and k not in optional]


def _part_errors(p, where):
    if not isinstance(p, dict) or p.get('shape') not in ('box', 'cylinder'):
        return [where + ': shape must be "box" or "cylinder"']
    e = []

    def vector(key, low, high):
        v = p.get(key)
        if key in p and not (isinstance(v, list) and len(v) == 3 and all(is_number(x, low, high) for x in v)):
            e.append('%s: %s must be 3 numbers in %g..%g m' % (where, key, low, high))
    if p['shape'] == 'box':
        _keys(p, ('shape', 'size', 'offset', 'color'), ('texture',), where, e)
        vector('size', 0.001, 6)
        t = p.get('texture')
        if 'texture' in p and not (isinstance(t, dict) and set(t) == {'id', 'size'} and isinstance(t['id'], str) and TEXTURE.fullmatch(t['id'])
                                   and isinstance(t['size'], list) and len(t['size']) == 2 and all(is_number(x, 0.05, 10) for x in t['size'])):
            e.append(where + ': texture can only be copied unchanged from an object of this room, or left out')
    else:
        _keys(p, ('shape', 'radius', 'length', 'offset', 'color'), ('axis',), where, e)
        for key, high in (('radius', 2), ('length', 6)):
            if key in p and not is_number(p[key], 0.001, high):
                e.append('%s: %s must be 0.001..%d m' % (where, key, high))
        if p.get('axis', 'y') not in ('x', 'y', 'z'):
            e.append(where + ': axis must be "x", "y" or "z"')
    vector('offset', -6, 6)
    if 'color' in p and not is_color(p['color']):
        e.append(where + ': color must look like "#A0522D"')
    return e


def object_errors(room, o):
    if not isinstance(o, dict):
        return ['every object must be a JSON object']
    where, e = 'object "%s"' % str(o.get('id'))[:40], []
    _keys(o, ('id', 'name', 'anchor', 'parts'), ('fixed', 'material', 'product', 'covers'), where, e)
    if 'product' in o and not (isinstance(o['product'], str) and 0 < len(o['product']) <= 80 and o['product'].isprintable()):
        e.append(where + ': product must be 1..80 printable characters, or left out')
    if not isinstance(o.get('fixed', False), bool) or not (isinstance(o.get('material', ''), str) and len(o.get('material', '')) <= 20):
        e.append(where + ': fixed must be true or false, material a short word')
    if 'covers' in o and (o['covers'] != 'window' or not isinstance(o.get('anchor'), dict) or o['anchor'].get('to') != 'wall'):
        e.append(where + ': covers can only be "window", for a curtain, a blind or a rod on a wall')
    if 'id' in o and not (isinstance(o['id'], str) and ID.fullmatch(o['id'])):
        e.append(where + ': id must be lower-case letters, digits and dashes, up to 40')
    if 'name' in o and not (isinstance(o['name'], str) and 0 < len(o['name']) <= 60 and o['name'].isprintable()):
        e.append(where + ': name must be 1..60 printable characters')
    a = o.get('anchor')
    if not isinstance(a, dict) or a.get('to') not in ('wall', 'floor'):
        e.append(where + ': anchor.to must be "wall" or "floor"')
    else:
        numbers = ('along', 'height') if a['to'] == 'wall' else ('x', 'z', 'yaw')
        _keys(a, ('to',) + (('wall',) if a['to'] == 'wall' else ()) + numbers, (), where + ' anchor', e)
        if a['to'] == 'wall' and 'wall' in a and a['wall'] not in [w.id for w in room.mountable]:
            e.append('%s: anchor.wall must be one of %s' % (where, ', '.join(w.id for w in room.mountable)))
        e += ['%s: anchor.%s must be a number' % (where, k) for k in numbers
              if k in a and not is_number(a[k], *((-360, 360) if k == 'yaw' else (-20, 20)))]
    parts = o.get('parts')
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS:
        e.append('%s: parts must be a list of 1..%d parts' % (where, MAX_PARTS))
    else:
        for i, p in enumerate(parts):
            e += _part_errors(p, '%s part %d' % (where, i))
    return e or ['%s: %s' % (where, x) for x in geometry.placement_errors(room, a, parts, o.get('covers'))]


def look_errors(room, sid, v):
    """Original look of a wall or the floor, found out from photos. The model cannot write it, only photos.py does."""
    if sid not in surface_ids(room):
        return ['look: unknown surface "%s"' % str(sid)[:40]]
    good = isinstance(v, dict) and is_color(v.get('color')) and isinstance(v.get('material'), str) and (
        v.get('pattern') == 'paint' or v.get('pattern') == 'photo' and isinstance(v.get('texture'), str) and TEXTURE.fullmatch(v['texture'])
        and is_number(v.get('length'), 0.05, 10) and is_number(v.get('width'), 0.05, 10))
    return [] if good else ['look of "%s" is damaged' % sid]


def surface_ids(room):
    return [w.id for w in room.mountable] + ['floor']


def finish_errors(room, sid, f):
    if sid not in surface_ids(room):
        return ['surfaces: "%s" must be one of %s' % (str(sid)[:40], ', '.join(surface_ids(room)))]
    if f is None:
        return []
    where = 'surface "%s"' % sid
    if not isinstance(f, dict) or not isinstance(f.get('pattern'), str) or f['pattern'] not in PATTERNS:
        return ['%s: pattern must be one of %s, or the whole value null to restore the original' % (where, ', '.join(PATTERNS))]
    e = []
    color2, length, width, joint = PATTERNS[f['pattern']]
    optional = [k for k, v in (('color2', color2), ('length', length), ('width', width), ('joint', joint), ('turn', width)) if v is not None]
    _keys(f, ('pattern', 'color'), optional, where + ' (%s)' % f['pattern'], e)
    e += ['%s: %s must look like "#A0522D"' % (where, k) for k in ('color', 'color2') if k in f and not is_color(f[k])]
    for k, low, high in (('length', 0.03, 3), ('width', 0.02, 1.5), ('joint', 0, 0.03)):
        if k in f and not is_number(f[k], low, high):
            e.append('%s: %s must be %g..%g m' % (where, k, low, high))
    if 'turn' in f and f['turn'] not in (0, 90):
        e.append(where + ': turn must be 0 or 90')
    return e


def trim_errors(room, kind, wall, s):
    ids = [w.id for w in room.mountable]
    if wall not in ids:
        return ['%s: "%s" must be one of %s' % (kind, str(wall)[:40], ', '.join(ids))]
    if s is None:
        return []
    where, e = '%s "%s"' % (kind, wall), []
    if not isinstance(s, dict):
        return [where + ' must be an object, or null to remove it']
    _keys(s, ('profile', 'height', 'depth', 'color'), (), where, e)
    if 'profile' in s and s['profile'] not in shapes.PROFILES:
        e.append('%s: profile must be one of %s' % (where, ', '.join(shapes.PROFILES)))
    for k, high in (('height', 0.4), ('depth', 0.3 if kind == 'cornice' else 0.06)):
        if k in s and not is_number(s[k], 0.005, high):
            e.append('%s: %s must be 0.005..%g m' % (where, k, high))
    if 'color' in s and not is_color(s['color']):
        e.append(where + ': color must look like "#A0522D"')
    return e


def door_errors(room, door, s):
    if door not in room.doors:
        return ['doors: "%s" must be one of %s' % (str(door)[:40], ', '.join(room.doors) or '(this room has no door)')]
    if s is None:
        return []
    where, e = 'door "%s"' % door, []
    if not isinstance(s, dict):
        return [where + ' must be an object, or null to restore the original']
    _keys(s, ('style', 'color'), ('casing', 'rows', 'columns', 'handle', 'handleColor', 'details'), where, e)
    if 'style' in s and s['style'] not in shapes.DOOR_STYLES:
        e.append('%s: style must be one of %s' % (where, ', '.join(shapes.DOOR_STYLES)))
    e += ['%s: %s must look like "#A0522D"' % (where, k) for k in ('color', 'handleColor') if k in s and not is_color(s[k])]
    if s.get('casing') is not None and not is_color(s['casing']):
        e.append(where + ': casing must be a color, or null for no casing')
    for k, high in (('rows', 5), ('columns', 3)):
        if k in s and not (is_number(s[k], 1, high) and isinstance(s[k], int)):
            e.append('%s: %s must be a whole number 1..%d' % (where, k, high))
    if s.get('handle', 'right') not in ('left', 'right', 'none'):
        e.append(where + ': handle must be "left", "right" or "none"')
    details = s.get('details', [])
    if not isinstance(details, list) or len(details) > 60:
        return e + [where + ': details must be a list of up to 60 parts']
    for i, p in enumerate(details):
        e += _part_errors(p, '%s detail %d' % (where, i))
    if not e and details:
        (lo, hi), (low, high) = geometry.bounds(details), shapes.door_limits(room, door)
        if any(lo[k] < low[k] - geometry.EPS or hi[k] > high[k] + geometry.EPS for k in range(3)):
            e.append('%s: details span x %.2f..%.2f, y %.2f..%.2f, z %.2f..%.2f but must stay within x %.2f..%.2f, y %.2f..%.2f, z %.2f..%.2f'
                     % (where, lo[0], hi[0], lo[1], hi[1], lo[2], hi[2], low[0], high[0], low[1], high[1], low[2], high[2]))
    return e


def complete_door(s):
    full = dict(casing=s['color'], rows=2, columns=1, handle='right', handleColor='#8C8C88', details=[])
    full.update(s)
    return full


def complete_finish(f):
    """The app always receives every parameter."""
    color2, length, width, joint = PATTERNS[f['pattern']]
    full = dict(color2=color2 or f['color'], length=length or 1.0, width=width or 1.0, joint=joint or 0.0, turn=0)
    full.update(f)
    return full


def complete_look(v):
    full = dict(color2=v['color'], length=2.0, width=2.0, joint=0.0, turn=0, material='other')
    full.update(v)
    return full


def finish_spec(f):
    """Without the parameters its pattern does not use."""
    if not isinstance(f, dict) or f.get('pattern') not in PATTERNS:
        return f
    color2, length, width, joint = PATTERNS[f['pattern']]
    used = [k for k, v in (('color2', color2), ('length', length), ('width', width), ('joint', joint), ('turn', width)) if v is not None]
    return {k: v for k, v in f.items() if k in used or k not in ('color2', 'length', 'width', 'joint', 'turn')}


def tidy(changes):
    """Takes invisible marks, such as those for the direction of Hebrew and Arabic, out of the names. They would be refused."""
    for o in changes.get('upsert') if isinstance(changes, dict) and isinstance(changes.get('upsert'), list) else ():
        for k in ('name', 'product') if isinstance(o, dict) else ():
            if isinstance(o.get(k), str):
                o[k] = ''.join(c for c in o[k] if unicodedata.category(c) != 'Cf')
    return changes


def changes_errors(room, changes, existing):
    """existing: ids already in the room."""
    if not isinstance(changes, dict):
        return ['changes.json must contain a JSON object']
    e = ['"%s" is not possible here' % k for k in ('room', 'look', 'undo') if k in changes]
    _keys(changes, (), ('upsert', 'remove', 'surfaces', 'cornice', 'baseboard', 'doors', 'room', 'look', 'undo'), 'changes.json', e)
    upsert, remove, surfaces = changes.get('upsert', []), changes.get('remove', []), changes.get('surfaces', {})
    if not isinstance(upsert, list) or not isinstance(remove, list) or not isinstance(surfaces, dict):
        return e + ['"upsert" and "remove" must be lists, "surfaces" must be an object']
    for kind, check in (('cornice', lambda k, v: trim_errors(room, 'cornice', k, v)), ('baseboard', lambda k, v: trim_errors(room, 'baseboard', k, v)),
                        ('doors', lambda k, v: door_errors(room, k, v))):
        group = changes.get(kind, {})
        if not isinstance(group, dict):
            e.append('"%s" must be an object' % kind)
            continue
        for k, v in group.items():
            e += check(k, v)
    for o in upsert:
        e += object_errors(room, o)
    for sid, f in surfaces.items():
        e += finish_errors(room, sid, f)
    ids = [o['id'] for o in upsert if isinstance(o, dict) and isinstance(o.get('id'), str)]
    if len(set(ids)) != len(ids):
        e.append('the same id appears twice in "upsert"')
    for r in remove:
        if not isinstance(r, str) or r not in existing:
            e.append('cannot remove "%s", there is no such object' % str(r)[:40])
        elif r in ids:
            e.append('"%s" is in both "upsert" and "remove"' % r)
    if not e and len((set(existing) | set(ids)) - set(remove)) > MAX_OBJECTS:
        e.append('more than %d objects in the room' % MAX_OBJECTS)
    return e[:20]


def write_atomic(path, text):
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)


class Store:
    """Objects and surface finishes with revisions. The phone asks for everything newer than what it has.
    items: key -> [revision, value]; key is "<kind>:<id>" with kind object, surface, trim, door or look (original look from photos),
    value None = removed / original. "room:geometry" is the whole room after a change of its walls or openings, None = as scanned."""

    def __init__(self, path, room):
        self.path, self.scanned, self.room = path, room, room
        self.epoch, self.rev, self.items, self.dropped = uuid.uuid4().hex, 0, {}, []
        self.done = []              # the last changes that can be undone: {label..., items: key -> [old value, old revision, new revision]}
        if not os.path.exists(path):
            return
        with open(path, encoding='utf-8') as f:
            d = loads(f.read())
        if d['room'] != room.name:
            self.dropped.append('everything: it belongs to room "%s"' % d['room'])
            return
        self.epoch, self.rev, self.items, self.done = d['epoch'], d['rev'], d['items'], d.get('undo', [])
        changed = self.items.get(GEOMETRY, (0, None))[1]
        if changed is not None:
            errors = self._room_errors(changed)
            if errors:
                self.dropped += ['the changed walls: ' + x for x in errors[:3]]
                self._set(GEOMETRY, None)
            else:
                self.room = geometry.Room(changed)
        old = False
        for key, (_, value) in self.items.items():
            if key.startswith('object:') and value is not None and value.pop('size', None) is None:         # only for readers of the file, see save()
                old = True
        for key, (_, value) in list(self.items.items()):
            kind, name = key.split(':', 1)          # the room file may have changed since
            errors = [] if value is None or kind == 'room' else self._errors(kind, name, value)
            if errors:
                self.dropped += errors
                self._set(key, None)
        if old:                     # written by an older version
            self.save()

    def _room_errors(self, d):
        from rooms import room_errors           # rooms.py needs this file
        return room_errors(d) or ([] if d['name'] == self.scanned.name else ['it is another room'])

    def _errors(self, kind, name, v):
        if kind == 'room':
            return self._room_errors(v)
        if kind == 'object':
            return object_errors(self.room, v)
        if kind == 'surface':
            return finish_errors(self.room, name, finish_spec(v))
        if kind == 'trim':
            return [x for k in ('cornice', 'baseboard') if v.get(k) for x in trim_errors(self.room, k, name, v[k])]
        if kind == 'look':
            return look_errors(self.room, name, v)
        return door_errors(self.room, name, v['style'])

    def _set(self, key, value):
        self.rev += 1
        self.items[key] = [self.rev, value]

    def _all(self, kind):
        return {k[len(kind) + 1:]: v for k, (_, v) in self.items.items() if k.startswith(kind + ':') and v is not None}

    @property
    def objects(self):
        return self._all('object')

    @property
    def surfaces(self):
        return self._all('surface')

    @property
    def looks(self):
        return self._all('look')

    @property
    def trims(self):
        """wall id -> {'cornice': style, 'baseboard': style}"""
        return {k: {n: s for n, s in v.items() if n != 'faces'} for k, v in self._all('trim').items()}

    @property
    def doors(self):
        return {k: v['style'] for k, v in self._all('door').items()}

    def check(self, changes, camera=None):
        """(changes ready for apply(), errors). With "room" in them everything else is checked in the changed room."""
        if not isinstance(changes, dict) or 'room' not in changes:
            return changes, changes_errors(self.room, changes, self.objects)
        import structure
        if changes['room'] == 'scanned':
            if self.room is self.scanned:
                return changes, ['the room is already as it was scanned']
            data = self.scanned.data
        else:
            data, errors = structure.edit(self.room.data, changes['room'], camera)
            if errors:
                return changes, errors
        room, rest = geometry.Room(data), {k: v for k, v in changes.items() if k != 'room'}
        errors = changes_errors(room, rest, self.objects)
        if errors:
            return changes, errors
        gone = {o['id'] for o in rest.get('upsert', [])} | set(rest.get('remove', []))
        errors = structure.carry(self.room, room, {i: o for i, o in self.objects.items() if i not in gone})[1]
        return dict(rest, room=dict(data=None if data is self.scanned.data else data)), errors[:20]

    def _change_room(self, data, skip=()):
        """The walls and everything that hangs on them or is drawn from them. `skip`: ids that somebody else places."""
        import structure
        old, room = self.room, geometry.Room(data) if data else self.scanned
        moved, errors = structure.carry(old, room, {i: o for i, o in self.objects.items() if i not in skip})
        log.info('ROOM CHANGED "%s": %s; taken along: %s%s', room.name, structure.summary(old.data, room.data), moved or 'nothing', '; DO NOT FIT AND STAY: %s' % errors if errors else '')
        self._set(GEOMETRY, data)
        for i, a in moved.items():
            self._set('object:' + i, dict(self.objects[i], anchor=a))
        ids, before = set(surface_ids(room)), set(surface_ids(old))
        for key in [k for k, (_, v) in self.items.items() if v is not None and k.split(':')[0] in ('surface', 'look', 'trim') and k.split(':', 1)[1] not in ids]:
            self._set(key, None)
        self.room = room
        # A new wall looks like the one before it.
        walls = [w.id for w in room.mountable]
        like = {w: next((x for x in (walls[:n][::-1] + walls[n:][::-1]) if x in before), None) for n, w in enumerate(walls) if w not in before}
        trims = self.trims
        for w, x in like.items():
            for kind in ('surface:', 'look:'):
                v = self.items.get(kind + str(x), (0, None))[1]
                if v is not None:
                    self._set(kind + w, v)
            if x in trims:
                trims[w] = dict(trims[x])
        self._apply_trims({}, trims)
        for door, style in self.doors.items():
            if door not in room.doors:
                self._set('door:' + door, None)
                continue
            if door_errors(room, door, style):
                style = {k: v for k, v in style.items() if k != 'details'}
            self._set_door(door, style)

    def _set_door(self, door, s):
        w, u0, u1, bottom, _ = self.room.doors[door]
        full = s and complete_door(s)
        new = full and dict(style=full, parts=shapes.door_parts(self.room, door, full), anchor=dict(to='wall', wall=w.id, along=(u0 + u1) / 2, height=bottom))
        if new != self.items.get('door:' + door, (0, None))[1]:
            self._set('door:' + door, new)

    def forget_geometry(self):
        """The phone has sent another room under the same id."""
        if self.items.get(GEOMETRY, (0, None))[1] is not None:
            self._change_room(None)
            self.done = []
            self.save()

    def _apply_trims(self, changes, trims=None):
        trims = self.trims if trims is None else trims
        for kind in ('cornice', 'baseboard'):
            for wall, s in changes.get(kind, {}).items():
                trims.setdefault(wall, {}).pop(kind, None)
                if s:
                    trims[wall][kind] = s
        # Neighbours are cut to fit each other, so every wall is compared.
        faces, old = shapes.trim_faces(self.room, trims), self._all('trim')
        for wall in set(trims) | set(old):
            new = dict(trims[wall], faces=faces.get(wall, [])) if trims.get(wall) else None
            if new != old.get(wall):
                self._set('trim:' + wall, new)

    def seed(self, changes):
        """First upload of a room: takes every valid item on its own. Returns the errors of the others."""
        errors = []
        if not isinstance(changes, dict):
            return ['no content']
        changed = changes.get('geometry')
        if isinstance(changed, dict):               # changed on another computer, or before this one lost its data
            e = self._room_errors(changed)
            errors += e
            if not e:
                self._set(GEOMETRY, changed)
                self.room = geometry.Room(changed)
        surfaces = changes.get('surfaces')
        if isinstance(surfaces, dict):
            changes = dict(changes, surfaces={k: finish_spec(v) for k, v in surfaces.items()})
        single = [dict(upsert=[o]) for o in changes.get('upsert') or []][:MAX_OBJECTS]
        for kind in ('surfaces', 'cornice', 'baseboard', 'doors'):
            group = changes.get(kind)
            single += [{kind: {k: v}} for k, v in group.items()] if isinstance(group, dict) else []
        looks = changes.get('looks')
        for k, v in looks.items() if isinstance(looks, dict) else ():       # the texture files are gone, the colours are not
            v = complete_look(dict(v, pattern='paint')) if isinstance(v, dict) and 'color' in v else v
            e = look_errors(self.room, k, v)
            errors += e
            if not e:
                self._set('look:' + k, v)
        for c in single:
            e = changes_errors(self.room, c, list(self.objects))
            errors += e
            if not e:
                self.apply(c, {})
        self.save()
        return errors

    def save(self):
        """Every object gets its overall width, height and depth in the file."""
        def described(o):
            lo, hi = geometry.bounds(o['parts'])
            return dict(o, size=[round(b - a, 3) for a, b in zip(lo, hi)])
        items = {k: [r, described(v) if v is not None and k.startswith('object:') else v] for k, (r, v) in self.items.items()}
        write_atomic(self.path, json.dumps(dict(room=self.room.name, epoch=self.epoch, rev=self.rev, items=items, undo=self.done), indent=1, ensure_ascii=False))

    def apply_scan(self, looks, objects, fixtures, rev):
        """Result of the photos. Whatever somebody has changed since revision rev is left alone. Returns what was skipped."""
        old, skipped = dict(self.items), []
        for k, v in looks.items():
            if k in surface_ids(self.room):             # a wall can be gone meanwhile
                self._set('look:' + k, complete_look(v))
        for i, o in {**objects, **fixtures}.items():
            now = self.items.get('object:' + i)
            errors = ['%s has changed meanwhile' % i] if (now[0] > rev if i in objects and now else bool(now) or i in objects) else object_errors(self.room, o)
            if not errors and i in fixtures and len(self.objects) >= MAX_OBJECTS:
                errors = ['too many objects']
            skipped += errors[:1]
            if not errors:
                self._set('object:' + i, o)
        self._remember(dict(source='scan', text='Photos of the room'), old)
        self.save()
        return skipped

    def _remember(self, label, old):
        """Makes the changes since the items were `old` undoable."""
        items = {k: [*(old[k][::-1] if k in old else (None, 0)), v[0]] for k, v in self.items.items() if v is not old.get(k)}
        self.done = (self.done + [dict(label, items=items)] if items else self.done)[-MAX_UNDO:]

    def conflicts(self, changes, rev, before):
        """Ids that somebody else changed after revision rev and that the changes would overwrite.
        before: the objects at that revision, or None when they are not known any more."""
        def newer(key):
            return key in self.items and self.items[key][0] > rev

        def only_moved(oid):
            a, b = (before or {}).get(oid), self.objects.get(oid)
            return a and b and dict(a, anchor=None) == dict(b, anchor=None)
        ids = [o['id'] for o in changes.get('upsert', [])] + changes.get('remove', [])
        found = [i for i in ids if newer('object:' + i) and not only_moved(i)] + (['the walls and openings of the room'] if newer(GEOMETRY) else [])
        for kind, key in (('surfaces', 'surface:'), ('cornice', 'trim:'), ('baseboard', 'trim:'), ('doors', 'door:')):
            found += [i for i in changes.get(kind, {}) if newer(key + i)]
        return sorted(set(found))

    def apply(self, changes, before, label=None):
        """before: objects as the model saw them. An anchor the user moved by hand meanwhile is kept
        when the model did not change it itself. label: description of the change; with it the change can be undone."""
        old = dict(self.items)
        if 'room' in changes:
            self._change_room(changes['room']['data'], {o['id'] for o in changes.get('upsert', [])} | set(changes.get('remove', [])))
        for o in copy.deepcopy(changes.get('upsert', [])):
            seen, now = before.get(o['id']), self.objects.get(o['id'])
            if seen and now and seen['anchor'] != now['anchor'] and o['anchor'] == seen['anchor'] \
                    and not geometry.placement_errors(self.room, now['anchor'], o['parts'], o.get('covers')):
                o['anchor'] = now['anchor']
            self._set('object:' + o['id'], o)
        for r in changes.get('remove', []):
            self._set('object:' + r, None)
        for sid, f in changes.get('surfaces', {}).items():
            self._set('surface:' + sid, f and complete_finish(f))
        if 'cornice' in changes or 'baseboard' in changes:
            self._apply_trims(changes)
        for door, s in changes.get('doors', {}).items():
            self._set_door(door, s)
        if label:
            self._remember(label, old)
        self.save()

    def undo(self):
        """Takes the last change back. Returns (its label, None) or (None, error text)."""
        if not self.done:
            return None, 'there is no change that can be undone'
        last = self.done[-1]
        if GEOMETRY in last['items']:
            return self._undo_room(last)
        later = sorted({k.split(':', 1)[1] for k, (_, _, new) in last['items'].items() if self.items[k][0] != new})
        if later:
            return None, 'changed again since then, by hand or by a later command: ' + ', '.join(later)
        errors = [e for k, (value, _, _) in last['items'].items() if value is not None for e in self._errors(*k.split(':', 1), value)]
        back = [k for k, (value, _, _) in last['items'].items() if k.startswith('object:') and value is not None]
        if not errors and len(set(self.objects) | {k[7:] for k in back}) > MAX_OBJECTS:
            errors = ['more than %d objects in the room' % MAX_OBJECTS]
        if errors:
            return None, '; '.join(errors[:3])
        self.done.pop()
        for k, (value, before, _) in last['items'].items():
            self._set(k, value)
            for d in self.done:                 # the changes before this one can still be undone
                if k in d['items'] and d['items'][k][2] == before:
                    d['items'][k][2] = self.items[k][0]
        self.save()
        return {k: v for k, v in last.items() if k != 'items'}, None

    def _undo_room(self, last):
        """The walls go back. Things that were moved by hand since then stay where they are, or are taken along."""
        import structure
        if self.items[GEOMETRY][0] != last['items'][GEOMETRY][2]:
            return None, 'the room itself was changed again since then'
        data = last['items'][GEOMETRY][0]
        room = geometry.Room(data) if data else self.scanned
        back = {k: v for k, (v, _, new) in last['items'].items() if k.startswith('object:') and self.items[k][0] == new}
        stay = {i: o for i, o in self.objects.items() if 'object:' + i not in back}
        errors = [e for k, v in back.items() if v is not None for e in object_errors(room, v)] + structure.carry(self.room, room, stay)[1]
        if len(stay) + sum(v is not None for v in back.values()) > MAX_OBJECTS:
            errors.append('more than %d objects in the room' % MAX_OBJECTS)
        if errors:
            return None, '; '.join(errors[:3])
        self.done.pop()
        now = dict(self.items)
        self._change_room(data, {k[7:] for k in back})
        rest = {k: v for k, (v, _, new) in last['items'].items() if k == GEOMETRY or k in back or k.split(':')[0] in ('surface', 'look') and now[k][0] == new}
        for k, v in rest.items():
            if self.items[k][1] != v:
                self._set(k, v)
        # Trims and doors are drawn anew from their styles, those that were removed with a wall come back.
        trims, styles = self.trims, {}
        for k, (v, _, new) in last['items'].items():
            kind, name = k.split(':', 1)
            if kind == 'trim' and now[k][0] == new:
                trims.pop(name, None)
                if v:
                    trims[name] = {n: x for n, x in v.items() if n != 'faces'}
            if kind == 'door' and now[k][0] == new:
                styles[name] = v and v['style']
        self._apply_trims({}, trims)
        for name, s in styles.items():
            if name in room.doors:
                self._set_door(name, s)
        for k, (_, before, _) in last['items'].items():
            for d in self.done:
                if k in d['items'] and d['items'][k][2] == before:
                    d['items'][k][2] = self.items[k][0]
        self.save()
        return {k: v for k, v in last.items() if k != 'items'}, None

    def move(self, oid, pos):
        """New position of the anchor on the same support. Returns an error text or None."""
        o = self.objects.get(oid) if isinstance(oid, str) else None
        if o is None:
            return 'no such object'
        keys = ('along', 'height') if o['anchor']['to'] == 'wall' else ('x', 'z')
        if not isinstance(pos, dict) or set(pos) != set(keys) or not all(is_number(v, -20, 20) for v in pos.values()):
            return 'a %s object needs %s' % (o['anchor']['to'], ' and '.join(keys))
        anchor = dict(o['anchor'], **pos)
        errors = geometry.placement_errors(self.room, anchor, o['parts'], o.get('covers'))
        if not errors:
            self._set('object:' + oid, dict(o, anchor=anchor))
            self.save()
        return '; '.join(errors) or None

    def remove(self, oid):
        if not isinstance(oid, str) or oid not in self.objects:
            return 'no such object'
        self._set('object:' + oid, None)
        self.save()
        return None

    def since(self, epoch, rev):
        full = epoch != self.epoch or not is_number(rev, 0, self.rev)
        new = {k: v for k, (r, v) in self.items.items() if full or r > rev}

        def pick(kind):
            return {k[len(kind) + 1:]: v for k, v in new.items() if k.startswith(kind + ':')}
        objects = pick('object')
        return dict(epoch=self.epoch, rev=self.rev, full=full,
                    objects=[v for v in objects.values() if v is not None],
                    removed=[k for k, v in objects.items() if v is None],
                    surfaces=[dict(id=k, finish=v) for k, v in pick('surface').items()],
                    looks=[dict(id=k, finish=v) for k, v in pick('look').items()],
                    trims=[dict(id=k, trim=v) for k, v in pick('trim').items()],
                    doors=[dict(id=k, door=v) for k, v in pick('door').items()],
                    geometry=dict(room=new.get(GEOMETRY)) if full or GEOMETRY in new else None)
