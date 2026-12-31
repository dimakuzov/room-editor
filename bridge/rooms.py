"""Strict validation of room data sent by the phone, and everything the bridge keeps per room."""
import json
import math
import os
import re
import time

import geometry
from objects import Store, is_color, is_number, loads, write_atomic

ROOM_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
SURFACE_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
MAX_HISTORY = 300


def is_text(v, high):
    return isinstance(v, str) and 0 < len(v) <= high and v.isprintable()


def is_point(p):
    return isinstance(p, list) and len(p) == 2 and all(is_number(x, -50, 50) for x in p)


def area(poly):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2


def crosses(poly):
    """True when two edges of the polygon that are not neighbours touch each other."""
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    n = len(poly)
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            a, b, c, d = poly[i], poly[i + 1], poly[j], poly[(j + 1) % n]
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return True
    return False


def room_errors(d):
    """Errors in the room data, an empty list when it can be used."""
    if not isinstance(d, dict):
        return ['the room must be a JSON object']
    e = []
    need = ('name', 'height', 'interior', 'walls', 'doors', 'windows', 'surfaces', 'floor', 'free', 'fixtures')
    e += ['missing "%s"' % k for k in need if k not in d]
    e += ['unknown key "%s"' % str(k)[:40] for k in d if k not in need + ('modelFile', 'title', 'floorColor')]
    if e:
        return e
    if not isinstance(d['name'], str) or not ROOM_ID.fullmatch(d['name']):
        e.append('name must be lower-case letters, digits, "-" and "_"')
    if d.get('modelFile') is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,60}', str(d['modelFile'])):
        e.append('modelFile must be a plain file name')
    if d.get('title') is not None and not is_text(d['title'], 60):
        e.append('title must be 1..60 printable characters')
    if d.get('floorColor') is not None and not is_color(d['floorColor']):
        e.append('floorColor must look like "#A0522D"')
    if not is_number(d['height'], 1.8, 10):
        return e + ['height must be 1.8..10 m']
    h = d['height']
    for k in ('interior', 'floor', 'free'):
        p = d[k]
        if not isinstance(p, list) or not 3 <= len(p) <= 80 or not all(is_point(x) for x in p):
            e.append('%s must be a list of 3..80 points [x, z]' % k)
        elif not 1 <= area(p) <= 2000:
            e.append('%s has an area of %.2f m2' % (k, area(p)))
        elif crosses(p):
            e.append('the outline "%s" crosses itself' % k)

    def items(key, low, high, required, optional, pattern=SURFACE_ID):
        v = d[key]
        if not isinstance(v, list) or not low <= len(v) <= high:
            e.append('%s must be a list of %d..%d items' % (key, low, high))
            return []
        good = []
        for i, s in enumerate(v):
            where, before = '%s %d' % (key, i), len(e)
            if not isinstance(s, dict):
                e.append(where + ' must be an object')
                continue
            e.extend('%s: missing "%s"' % (where, k) for k in required if k not in s)
            e.extend('%s: unknown key "%s"' % (where, str(k)[:40]) for k in s if k not in required + optional)
            if 'id' in s and not (isinstance(s['id'], str) and pattern.fullmatch(s['id'])):
                e.append(where + ': bad id')
            if not (is_point(s.get('a')) and is_point(s.get('b'))):
                e.append(where + ': a and b must be points [x, z]')
            elif math.dist(s['a'], s['b']) < 0.02:
                e.append(where + ' has no length')
            bottom, top = s.get('bottom'), s.get('top')
            if not all(x is None or is_number(x, 0, h + 0.01) for x in (bottom, top)) or (bottom or 0) >= (h if top is None else top):
                e.append(where + ': bottom and top must be 0..height')
            if s.get('color') is not None and not is_color(s['color']):
                e.append(where + ': color must look like "#A0522D"')
            if len(e) == before:
                good.append(s)
        if required[0] == 'id' and len({s['id'] for s in good}) != len(good):
            e.append('%s: the same id appears twice' % key)
        return good
    items('walls', 1, 120, ('id', 'a', 'b'), ('bottom', 'top'))
    for k in ('doors', 'windows'):
        items(k, 0, 40, ('id', 'a', 'b', 'bottom', 'top'), ('open',))
    for s in items('surfaces', 3, 120, ('id', 'a', 'b', 'mount'), ('bottom', 'top', 'with', 'color')):
        if s['id'] == 'floor' or not isinstance(s['mount'], bool):
            e.append('surface "%s": mount must be true or false, and the id "floor" is reserved' % s['id'])
        if not isinstance(s.get('with', []), list) or len(s.get('with', [])) > 20:
            e.append('surface "%s": bad "with"' % s['id'])
            continue
        for w in s.get('with', []):
            if not isinstance(w, dict) or set(w) - {'a', 'b', 'bottom', 'top'} or not is_point(w.get('a')) or not is_point(w.get('b')) or math.dist(w['a'], w['b']) < 0.02 \
                    or not all(w.get(k) is None or is_number(w[k], 0, h + 0.01) for k in ('bottom', 'top')):
                e.append('surface "%s": bad "with"' % s['id'])
    if not isinstance(d['fixtures'], list) or len(d['fixtures']) > 30 or not all(is_text(f, 300) for f in d['fixtures']):
        e.append('fixtures must be up to 30 short texts')
    if not e:
        room = None
        try:
            room = geometry.Room(clean(d))
        except ValueError:
            e.append('a door or a window does not lie on any wall')
        for w in room.mountable if room else []:
            for kind, u0, u1, b, t, i in w.openings:
                if u0 < -0.05 or u1 > w.length + 0.05:
                    e.append('%s "%s" sticks out of wall %s' % (kind, i, w.id))
    return e[:20]


def clean(d):
    """Drops null values, which the phone may write for absent optional keys."""
    if isinstance(d, dict):
        return {k: clean(v) for k, v in d.items() if v is not None}
    return [clean(v) for v in d] if isinstance(d, list) else d


class RoomSpace:
    """One room: geometry, objects, session of Claude and conversation. Lives in its own directory, see storage.py."""

    def __init__(self, path, data, meta):
        """data: the room as the phone has scanned it. Changes of the walls are in the store, `room` and `data` have them."""
        self.path, self.scanned, self.meta = path, data, meta
        self.moved, self.outside = set(), set()      # ids changed by hand / in the chat since the last voice command
        self.seen = {}              # revision -> objects as a chat has read them
        self.is_new = not os.path.exists(os.path.join(path, 'objects.json'))
        self.store = Store(os.path.join(path, 'objects.json'), geometry.Room(data))
        try:
            with open(self.session_file, encoding='utf-8') as f:
                d = loads(f.read())
        except FileNotFoundError:
            d = {}
        self.session, self.forgotten = d.get('session'), d.get('forgotten', 0)       # nothing before this time belongs to the conversation
        h = self._read('history.json', {})
        self.history, self.history_rev = h.get('entries', []), h.get('rev', 0)
        for x in self.history:
            if x['state'] == 'busy':
                self.finish_entry(x['id'], 'error', 'The computer program was closed before the answer came.')

    @property
    def id(self):
        return self.store.room.name

    @property
    def room(self):
        return self.store.room

    @property
    def data(self):
        return self.store.room.data

    @property
    def session_file(self):
        return os.path.join(self.path, '..', '..', 'state', 'sessions', os.path.basename(self.path) + '.json')

    def _read(self, name, default):
        try:
            with open(os.path.join(self.path, name), encoding='utf-8') as f:
                return loads(f.read())
        except FileNotFoundError:
            return default

    def _write(self, name, value):
        write_atomic(os.path.join(self.path, name), json.dumps(value, ensure_ascii=False, indent=1))

    @classmethod
    def load(cls, path):
        """None when the phone has not sent the geometry yet (state migrated from the first version)."""
        file = os.path.join(path, 'room.json')
        if not os.path.exists(file):
            return None
        with open(file, encoding='utf-8') as f:
            d = loads(f.read())
        errors = room_errors(d['room'])
        if errors:
            raise ValueError('; '.join(errors))
        return cls(path, d['room'], d['meta'])

    @classmethod
    def create(cls, path, data, meta):
        os.makedirs(path, mode=0o700, exist_ok=True)
        write_atomic(os.path.join(path, 'room.json'), json.dumps(dict(room=data, meta=meta), ensure_ascii=False, indent=1))
        return cls(path, data, meta)

    def rename(self, title):
        self.meta['title'] = title
        self._write('room.json', dict(room=self.scanned, meta=self.meta))

    def set_session(self, session):
        self.session = session
        os.makedirs(os.path.dirname(self.session_file), mode=0o700, exist_ok=True)
        write_atomic(self.session_file, json.dumps(dict(session=session, forgotten=self.forgotten)))

    def forget(self):
        """The next command starts a new conversation."""
        self.forgotten = int(time.time())
        self.set_session(None)

    def add_entry(self, cid, text, **more):
        self.history.append(dict(dict(id=cid, time=int(time.time()), text=text, state='busy', reply='', rev=0), **more))
        self._touch(self.history[-1])

    def finish_entry(self, cid, state, reply):
        for x in self.history:
            if x['id'] == cid:
                x.update(state=state, reply=reply)
                x.pop('wants', None)
                self._touch(x)

    def mark(self, cid, **more):
        """Adds to an entry, or takes away what is None."""
        x = self.entry(cid)
        if x:
            x.update(more)
            for k in [k for k, v in more.items() if v is None]:
                del x[k]
            self._touch(x)

    def texture_file(self, name):
        return os.path.join(self.path, 'textures', name + '.png')

    def add_textures(self, files):
        os.makedirs(os.path.join(self.path, 'textures'), mode=0o700, exist_ok=True)
        for name, data in files.items():
            with open(self.texture_file(name), 'wb') as f:
                f.write(data)

    @property
    def revision(self):
        """For a chat. Contains the epoch, so that it never fits a room that was deleted and scanned again."""
        return '%s.%d' % (self.store.epoch[:8], self.store.rev)

    def remember(self):
        self.seen[self.store.rev] = self.store.objects
        for old in sorted(self.seen)[:-20]:
            del self.seen[old]

    def entry(self, cid):
        return next((x for x in self.history if x['id'] == cid), None)

    def _touch(self, x):
        self.history_rev += 1
        x['rev'] = self.history_rev
        self.history = self.history[-MAX_HISTORY:]
        self._write('history.json', dict(rev=self.history_rev, entries=self.history))
