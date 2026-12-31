"""data/events.json: the few things worth a line in the chat where the user has set up the project. service.py watch and news read it.

    connected      the iPhone has begun to talk to this computer
    disconnected   it has been silent for SILENCE seconds: closed, locked, out of the network
    new            a room was scanned
    changed        a room was changed on the iPhone, once per connection
    picture        a render is finished, with "file": a small copy of it, or none for a video
    asked          the user has pressed Render in the 3D viewer for a picture that the assistant in the chat makes

No spoken text and no details, only the title of the room and, for a render, its small copy. A short pause of the app, or a restart of the bridge, is no event.
"""
import json
import logging
import os
import threading
import time

from objects import loads, write_atomic

SILENCE, KEEP = 150, 60
log = logging.getLogger('bridge')


def path(data):
    return os.path.join(data, 'events.json')


def read(data):
    """{"last": number of the last event, "connected": bool, "events": [{"n", "time", "kind", "room"?}]}"""
    try:
        with open(path(data), encoding='utf-8') as f:
            d = loads(f.read())
        if isinstance(d['last'], int) and isinstance(d['events'], list) and all(isinstance(e, dict) and isinstance(e.get('n'), int) and isinstance(e.get('kind'), str) and isinstance(e.get('time'), int) for e in d['events']):
            return d
        raise ValueError('bad values')
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.warning('EVENTS the file is damaged and begins anew: %s', e)
    return dict(last=0, connected=False, events=[])


class Events:
    def __init__(self, data, clock=time.time):
        self.data, self.clock, self.lock = data, clock, threading.Lock()
        self.state = read(data)
        self.seen = clock() if self.state.get('connected') else 0.0        # still connected before the restart: it gets time to come back
        self.told = {(e['kind'], e.get('room')) for e in self.since_connected()}

    def since_connected(self):
        events = self.state['events']
        first = next((i for i in range(len(events) - 1, -1, -1) if events[i]['kind'] == 'connected'), len(events))
        return events[first:]

    def add(self, kind, **more):
        self.state['last'] += 1
        self.state['events'] = (self.state['events'] + [dict(more, n=self.state['last'], time=int(self.clock()), kind=kind)])[-KEEP:]
        try:
            write_atomic(path(self.data), json.dumps(self.state, ensure_ascii=False, indent=1))
        except OSError as e:
            log.warning('EVENTS cannot be written: %s', e)
        log.info('EVENT %d %s %s', self.state['last'], kind, more or '')

    def heard(self):
        """A request of the paired phone."""
        with self.lock:
            self.seen = self.clock()
            if not self.state.get('connected'):
                self.state['connected'], self.told = True, set()
                self.add('connected')

    def step(self):
        """Every few seconds."""
        with self.lock:
            if self.state.get('connected') and self.clock() - self.seen > SILENCE:
                self.state['connected'] = False
                self.add('disconnected')

    def asked(self, title):
        with self.lock:
            self.add('asked', room=title)

    def picture(self, title, file, what):
        with self.lock:
            self.add('picture', room=title, what=what, **(dict(file=file) if file else {}))

    def room(self, kind, title):
        """"new" or "changed"; a new room is not reported as changed as well."""
        with self.lock:
            if (kind, title) in self.told or kind == 'changed' and ('new', title) in self.told:
                return
            self.told.add((kind, title))
            self.add(kind, room=title)
