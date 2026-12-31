#!/usr/bin/env python3
"""Room Viewer bridge: receives signed commands from the paired iPhone and lets Claude or ChatGPT furnish its rooms.
The same rooms can be edited from a chat, see connector.py."""
import argparse
import base64
import html
import http.server
import json
import logging
import logging.handlers
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

import frames
import geometry
import packages
import pictures
import plan
import relay
import shapes
import structure
import viewer
from auth import CODE_SECONDS, Auth, Rejected
from connector import Connector
from control import Control
from events import Events
from assistants import ASSISTANTS, Settings, ask, choose, prepare, set_up, title
from model import find
from model_codex import NOTICE
from oauth import CODE_SECONDS as CHAT_CODE_SECONDS, OAuth
from objects import TEXTURE, is_number, loads, tidy, write_atomic
from pairing import Page, Pairing
from renders import Projects, Renderer
from photos import MAX_PHOTO_BODY, MAX_PHOTOS, jpeg_size
from scans import MAX_TURNS, TIMEOUT, Scans
from storage import DATA, OLD, folder, migrate
from rooms import ROOM_ID, RoomSpace, area, clean, is_text, room_errors

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW_BYTES = 700000         # JPEG of the view through a window
MAX_BODY, MAX_ROOM_BODY, MAX_TEXT, MAX_CHANGES, MAX_CONNECTIONS, MAX_ROOMS, MAX_WISH = 16384, 1500000, 1000, 300000, 16, 200, 500
VIEW_WAIT = 150             # seconds for the view of the model that Blender draws for the assistant; the first time the graphics card needs longer
LOOK_WAIT = 90              # seconds for the picture that the assistant has asked for; the user may have to answer a question first
log = logging.getLogger('bridge')


def describe_room(room, looks):
    """The part of the system prompt that depends on the room."""
    t = ['Room "%s", ceiling at %.2f. A wall end in the list is (x, z).' % (room.name, room.height), '', 'Walls for objects, coverings and trims:']
    for w in room.mountable:
        t.append('- %s: %.2f long; along 0 at (%.2f, %.2f), along %.2f at (%.2f, %.2f); points into the room along (%.2f, %.2f)%s'
                 % (w.id, w.length, *w.a, w.length, *w.b, *w.normal, original(looks.get(w.id), w.color)))
        t += ['  - %s "%s": along %.2f..%.2f, height %.2f..%.2f, %s' % (o[0], o[5], *o[1:5], 'only curtains and blinds may cover it' if o[0] == 'window' else 'keep it free') for o in w.openings]
    t += ['', 'Free floor for standing objects, corners (x, z): ' + ', '.join('(%.2f, %.2f)' % tuple(p) for p in room.floor)]
    if original(looks.get('floor'), room.floor_color):
        t.append('Floor' + original(looks.get('floor'), room.floor_color))
    for i in room.doors:
        lo, hi = shapes.door_limits(room, i)
        t.append('Details of door "%s" must stay within x %.2f..%.2f, y %.2f..%.2f, z %.2f..%.2f' % (i, lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
    t += ['', structure.text(room.data)]
    t += ['', 'Fixtures:'] + (['- ' + f for f in room.fixtures] or ['- none'])
    return '\n'.join(t)


def original(look, color):
    if look:
        return '; original look: %s, %s%s' % (look['material'], look['color'], ' with a texture from a photo' if look['pattern'] == 'photo' else '')
    return '; original color ' + color if color else ''


def vector(v, limit):
    return isinstance(v, list) and len(v) == 3 and all(is_number(x, -limit, limit) for x in v)


class BadRequest(Exception):
    pass


class UnknownRoom(Exception):
    """The phone answers this by sending the room."""


class Bridge:
    """All request logic without sockets, so that it can be tested directly."""

    PATHS = ('pair', 'room', 'rename', 'delete', 'sync', 'move', 'remove', 'command', 'render', 'file', 'scan', 'photo', 'texture', 'view', 'renders', 'discard', 'plan', 'frame')

    def __init__(self, data, make_model, blender=None):
        """data: the folder described in storage.py."""
        self.data = folder(data)
        self.workdir, self.state, self.rooms = folder(data, 'work', 'voice'), folder(data, 'state'), folder(data, 'rooms')      # the assistant works away from keys and rooms
        self.changes, self.system_prompt = os.path.join(self.workdir, 'changes.json'), os.path.join(self.state, 'system_prompt.md')
        self.lock = threading.RLock()
        self.auth = Auth(os.path.join(self.state, 'pairing.json'))
        self.spaces = {}
        for name in sorted(os.listdir(self.rooms)):
            try:
                space = RoomSpace.load(os.path.join(self.rooms, name))
            except (ValueError, KeyError, TypeError, OSError) as e:
                log.error('room "%s" cannot be loaded and is left as it is: %s', name, e)
                continue
            if space:
                self.report(space)
                self.spaces[space.id] = space
            else:
                log.info('room "%s": waiting for its geometry from the phone', name)
        self.model, scan = self.models(make_model)
        self.scans = Scans(self, os.path.join(data, 'work', 'scan'), scan)       # a separate run in its own directory
        self.renderer = Renderer('renders', blender)
        self.painter = pictures.Painter(os.path.join(data, 'work', 'render'))         # pictures by ChatGPT
        self.last_job = self.renderer      # or self.painter, whichever was used last
        self.previews = Renderer(os.path.join('renders', 'previews'), blender)        # for chats; the app does not see these
        self.sight = Renderer('sight', blender)     # the model from the camera of a picture, for the assistant; deleted after the command
        self.projects = Projects(self)
        self.viewer = viewer.Viewer(self, blender)       # the 3D viewer in a browser of this computer
        self.oauth = OAuth(os.path.join(self.state, 'connectors.json'))
        self.connector = Connector(self, self.oauth)
        self.busy_room, self.last_room, self.phone_seen = None, None, 0.0
        self.worker, self.rejected, self.reject_logged = None, 0, 0.0
        self.relay = None           # relay.Relay when it is used
        self.paired = 0             # phones paired since the start
        self.events = Events(data)
        for r in (self.renderer, self.painter, self.viewer.renderer):
            r.told = self.rendered
        self.wanted = None          # {"id", "event", "frame", "refused"} while the assistant waits for a picture
        self.clear_frames()

    def models(self, make_model):
        """Two of the same assistant: one for the voice, one for the photos."""
        scan = make_model(os.path.join(self.data, 'work', 'scan'), os.path.join(self.state, 'scan_prompt.md'))
        scan.output, scan.turns, scan.sessions, scan.timeout = 'result.json', MAX_TURNS, False, TIMEOUT
        return make_model(self.workdir, self.system_prompt), scan

    def working(self):
        return bool(self.busy_room or self.scans.running() or self.scans.receiving() or self.painter.running())

    def occupied(self):
        """Something would be lost by a restart."""
        with self.lock:
            return self.working() or any(r.job and r.job['state'] == 'running' for r in (self.renderer, self.previews, self.projects.renderer, self.viewer.renderer))

    def use(self, make_model):
        """Changes the assistant. Returns an error while one is working or photos are on their way."""
        with self.lock:
            if self.working():
                return '%s is still working, try again when it has finished.' % self.model.name
            self.model, self.scans.model = self.models(make_model)

    @staticmethod
    def report(space):
        for e in space.store.dropped:
            log.warning('room "%s", dropped from the saved state: %s', space.id, e)
        s = space.store
        log.info('room "%s" (%s): %d objects, coverings %s, trims %s, doors %s, revision %d, %d messages', space.id, space.meta.get('title'), len(s.objects),
                 list(s.surfaces) or 'original', list(s.trims) or 'none', list(s.doors) or 'original', s.rev, len(space.history))

    # --- requests ---

    def handle(self, method, path, headers, body):
        """Returns (status, dict) or (status, path of a file). Nothing is parsed before the signature is verified."""
        name = path[1:]
        try:
            if method != 'POST' or path[:1] != '/' or name not in self.PATHS:
                return 404, dict(error='not_found')
            if name == 'pair':
                bridge_id = self.auth.pair(method, path, headers, body)
                log.info('PAIRED with "%s"', self.auth.device)
                self.paired += 1
                return 200, dict(bridge_id=bridge_id, model=self.model.name)
            self.auth.check(method, path, headers, body)
        except Rejected as e:
            self.log_rejected(path, e.reason)
            return e.status, dict(error=e.public)
        if time.time() - self.phone_seen > 30:
            log.info('phone connected')
        self.phone_seen = time.time()
        self.events.heard()
        try:
            d = loads(body.decode('utf-8'))
            if not isinstance(d, dict):
                raise BadRequest('not an object')
            return getattr(self, '_' + name)(d)
        except UnknownRoom as e:
            # The app asks this also without a room, to see whether the computer is there and who answers.
            return 409, dict(error='unknown_room', message=str(e), assistant=dict(name=self.model.name, company=self.model.company))
        except (ValueError, BadRequest, RecursionError) as e:
            log.warning('bad request %s: %s', path, e)
            return 400, dict(error='bad_request', message=str(e)[:600])

    def limit(self, path):
        """Largest body of a request."""
        return MAX_ROOM_BODY if path in ('/room', '/render', '/view', '/command', '/frame') else MAX_PHOTO_BODY if path == '/photo' and self.scans.receiving() else MAX_BODY

    def log_rejected(self, path, reason):
        self.rejected += 1
        if time.time() - self.reject_logged >= 2:         # an attacker cannot flood the log
            log.warning('REJECTED %s: %s (%d so far)', path[:80], reason, self.rejected)
            self.reject_logged = time.time()

    def space(self, d):
        s = self.spaces.get(d.get('room')) if isinstance(d.get('room'), str) else None
        if s is None:
            raise UnknownRoom('the computer does not know this room')
        self.last_room = s.id
        return s

    def _room(self, d):
        """Geometry of a room from the phone. The content is used only when the computer has none for this room."""
        data, title, version = clean(d.get('room')), d.get('title'), d.get('version')
        if not is_text(title, 60) or not isinstance(version, str) or not re.fullmatch(r'[0-9a-f]{8,64}', version):
            raise BadRequest('a room needs a title and a version')
        errors = room_errors(data)
        if errors:
            raise BadRequest('the room cannot be used: ' + '; '.join(errors))
        with self.lock:
            if self.busy_room == data['name']:
                return 409, dict(error='busy')
            if data['name'] not in self.spaces and len(self.spaces) >= MAX_ROOMS:
                raise BadRequest('more than %d rooms' % MAX_ROOMS)
            known, content = self.spaces.get(data['name']), d.get('content') or {}
            space = RoomSpace.create(os.path.join(self.rooms, data['name']), data, dict(title=title, version=version))
            if known and any(known.scanned.get(k) != data.get(k) for k in ('height', 'interior', 'surfaces', 'doors', 'windows', 'floor', 'free')):
                log.warning('room "%s" was scanned again: its walls are taken from the phone', space.id)
                space.store.forget_geometry()
            refused = []
            if space.is_new:
                refused = space.store.seed(content)
                for e in refused:
                    log.warning('room "%s", item from the phone refused: %s', space.id, e)
            else:
                space.store.save()
            self.spaces[space.id] = space
            log.info('ROOM RECEIVED "%s" (%s): %.1f m2, %d walls, %d doors, %d windows, %s', space.id, title, area(data['floor']), len(data['surfaces']), len(data['doors']),
                     len(data['windows']), 'new' if space.is_new else 'state kept')
            if space.is_new:
                self.events.room('new', title)
            space.is_new = False
            self.report(space)
            return 200, dict(refused=refused)

    def _rename(self, d):
        if not is_text(d.get('title'), 60):
            raise BadRequest('title must be 1..60 printable characters')
        with self.lock:
            self.space(d).rename(d['title'])
        log.info('room "%s" is now called "%s"', d['room'], d['title'])
        return 200, dict(ok=True)

    def _delete(self, d):
        """Moves the room aside instead of destroying it."""
        with self.lock:
            if self.busy_room == d.get('room'):
                return 409, dict(error='busy')
            s = self.spaces.pop(d.get('room'), None) if isinstance(d.get('room'), str) else None
            if s:
                for r in (self.renderer, self.painter, self.previews, self.sight, self.projects.renderer, self.viewer.export, self.viewer.renderer):
                    if r.job and r.job['room'] == s.id:
                        r.stop()
                target = os.path.join(folder(self.data, 'deleted'), '%s_%s' % (time.strftime('%Y%m%d_%H%M%S'), s.id))
                if os.path.exists(s.session_file):
                    os.remove(s.session_file)
                os.replace(s.path, target)
                log.info('room "%s" deleted on the phone, its data was moved to %s', s.id, target)
        return 200, dict(ok=True)

    def _sync(self, d):
        with self.lock:
            s = self.space(d)
            if d.get('version') != s.meta.get('version'):
                raise UnknownRoom('the geometry of the room has changed')
            answer = s.store.since(d.get('epoch'), d.get('since'))
            seen = d.get('history') if not answer['full'] and is_number(d.get('history'), 0, s.history_rev) else 0
            return 200, dict(answer, busy=self.busy_room is not None, busy_here=self.busy_room == s.id, history_rev=s.history_rev,
                             history=[x for x in s.history if x['rev'] > seen], render=self.last_job.job, renderer=dict(self.renderer.status(), pictures=self.model.name if self.paints() else 'Blender', plan=True), scan=self.scans.job, photos=MAX_PHOTOS, eyes=True,
                             assistant=dict(name=self.model.name, company=self.model.company))

    def _scan(self, d):
        """Announces photos of a room, and starts the run when all have arrived."""
        with self.lock:
            if d.get('action') == 'finish':
                error = self.scans.finish(d)
                return (409, dict(error='refused', message=error)) if error else (202, dict(scan=d['scan']))
            s, count, keep = self.space(d), d.get('count'), d.get('keep')
            if d.get('action') != 'begin' or not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_PHOTOS or not isinstance(keep, bool):
                raise BadRequest('a scan needs 1..%d photos and "keep"' % MAX_PHOTOS)
            scan, error = self.scans.begin(s, count, keep, d.get('assistant', 'Claude'))        # older versions of the app ask for Claude
        return (409, dict(error='refused', message=error)) if error else (202, dict(scan=scan))

    def _photo(self, d):
        with self.lock:
            error = self.scans.add(d)
        return (409, dict(error='refused', message=error)) if error else (200, dict(ok=True))

    def _texture(self, d):
        s, name = self.space(d), d.get('id')
        if not isinstance(name, str) or not TEXTURE.fullmatch(name) or not os.path.exists(s.texture_file(name)):
            return 404, dict(error='not_found', message='This texture is not on the computer.')
        return 200, s.texture_file(name)

    def _move(self, d):
        with self.lock:
            s = self.space(d)
            error = 'it is fixed' if s.store.objects.get(str(d.get('id')), {}).get('fixed') else s.store.move(d.get('id'), d.get('to'))
            if error:
                log.warning('move of "%s" to %s refused: %s', str(d.get('id'))[:40], str(d.get('to'))[:80], error)
                return 409, dict(error='refused', message=error[:300])
            s.moved.add(d['id'])
            self.events.room('changed', s.meta.get('title'))
            log.info('user moved "%s": %s', d['id'], json.dumps(s.store.objects[d['id']]['anchor']))
            return 200, dict(rev=s.store.rev)

    def _remove(self, d):
        with self.lock:
            s = self.space(d)
            error = s.store.remove(d.get('id'))
            log.info('user removed "%s"%s', str(d.get('id'))[:40], ': ' + error if error else '')
            if not error:
                self.events.room('changed', s.meta.get('title'))
            return 200, dict(rev=s.store.rev)           # an object that is already gone is fine

    def _command(self, d):
        text, cid, view = d.get('text'), d.get('id'), d.get('view')
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or not isinstance(cid, str) or not 0 < len(cid) <= 64:
            raise BadRequest('a command needs an id and a text of 1..%d characters' % MAX_TEXT)
        self.check_view(view)
        # Newer versions of the app say whether they can send a picture, and send one with the command when the user has taken it.
        frame, eyes = self.frame(d), d.get('eyes') is True
        photo = d.get('photo') is True         # the app can open its photo mode for a render
        with self.lock:
            s = self.space(d)
            if s.entry(cid):
                return 202, dict(accepted=True)         # the phone repeats a command whose answer got lost
            if self.busy_room:
                return 409, dict(error='busy')
            self.busy_room = s.id
            s.add_entry(cid, text.strip(), app=self.model.name, **({'frame': True} if frame else {}))
            before, moved, s.moved = s.store.objects, sorted(s.moved), set()
            outside, s.outside = sorted(s.outside), set()
            try:
                hit = geometry.raycast(s.room, view['position'], view['direction'], list(before.values()))
                self.worker = threading.Thread(target=self.work, args=(s, cid, text.strip(), before, lambda: self.prompt(s, text, view, hit, moved, outside), frame, eyes, photo), daemon=True)
                self.worker.start()
            except Exception:
                self.busy_room = None
                s.finish_entry(cid, 'error', 'Something went wrong on the computer, the log on the computer says why.')
                raise
        log.info('COMMAND in "%s": "%s"%s', s.id, text, ', with a picture' if frame else '' if eyes else '; this version of the app cannot send pictures')
        log.info('view %s, screen centre %s; the app reported %s', json.dumps(view['position']), json.dumps(hit), json.dumps(view.get('hit'))[:300])
        return 202, dict(accepted=True)

    def frame(self, d):
        """The picture in a message, or None. Raises ValueError. Pictures are never written into the log."""
        if d.get('frame') is None:
            return None
        if d.get('assistant') != self.model.name:           # the user has agreed for one of them
            raise BadRequest('%s answers now, not %s. Try again' % (self.model.name, str(d.get('assistant'))[:20]))
        f = frames.parse(d['frame'])
        log.info('FRAME received: camera %d x %d, %d KB; camera at %s looking along %s', f.camera.width, f.camera.height, len(f.jpeg) // 1024,
                 [round(v, 2) for v in f.camera.position], [round(v, 2) for v in f.camera.forward])
        return f

    def _frame(self, d):
        """The picture that the assistant has asked for, or the word that the user does not want to send one."""
        w = self.wanted
        if not w or w['id'] != d.get('id'):
            return 409, dict(error='refused', message='Nobody waits for a picture any more.')
        w['frame'], w['refused'] = self.frame(d), d.get('refused') is True
        log.info('FRAME %s', 'refused by the user' if w['refused'] else 'arrived after %.0f s' % (time.time() - w['since']) if w['frame'] else 'could not be taken by the phone')
        w['event'].set()
        return 200, dict(ok=True)

    def clear_frames(self):
        for n in os.listdir(self.workdir):
            if re.fullmatch(r'photo_\d+\.jpg', n):
                os.remove(os.path.join(self.workdir, n))

    @staticmethod
    def check_view(view):
        if not isinstance(view, dict) or not vector(view.get('position'), 100) or not vector(view.get('direction'), 1.01) or not any(view['direction']):
            raise BadRequest('view.position and view.direction are missing')

    def _render(self, d):
        s, what, view, light, frame = self.space(d), d.get('what'), d.get('view'), d.get('light', 'day'), d.get('frame')
        wish = d.get('wish') or ''
        if light not in pictures.LIGHTS:
            raise BadRequest('light must be one of %s' % ', '.join(pictures.LIGHTS))
        if frame is not None and (not isinstance(frame, str) or len(frame) > MAX_ROOM_BODY):
            raise BadRequest('frame must be a JPEG in base64')
        if not isinstance(wish, str) or len(wish) > MAX_WISH:
            raise BadRequest('wish must be a text of at most %d characters' % MAX_WISH)
        if what not in ('blend', 'image', 'video'):
            raise BadRequest('what must be "blend", "image" or "video"')
        if view is not None:
            self.check_view(view)
            if not is_number(view.get('fov'), 10, 130) or not is_number(view.get('aspect'), 0.3, 3):
                raise BadRequest('view.fov and view.aspect are missing')
            view = {k: view[k] for k in ('position', 'direction', 'fov', 'aspect')}
        with self.lock:
            # Older versions of the app send no picture of the screen, then Blender does it.
            worker = self.painter if what == 'image' and frame and view and self.paints() else self.renderer
            if worker is self.painter:
                model = self.model.painter(self.painter.folder, os.path.join(self.state, 'render_prompt.md'))
                error = worker.start(s, model, base64.b64decode(frame, validate=True), view, light, ' '.join(wish.split()))
            else:
                error = worker.start(s, what, view, light=light)
            if not error:
                self.last_job = worker
        return (409, dict(error='refused', message=error)) if error else (202, dict(job=worker.job['id']))

    def paints(self):
        """Whether the assistant makes the pictures itself, see codex_check.check_pictures()."""
        return getattr(self.model, 'pictures', None) == ''

    def _view(self, d):
        """What is outside of a window, cut out of a photo of the scan. For Blender only, no assistant gets it."""
        s, window = self.space(d), d.get('window')
        if window not in [w['id'] for w in s.data['windows']] or not isinstance(d.get('jpeg'), str):
            raise BadRequest('unknown window')
        data = base64.b64decode(d['jpeg'], validate=True)
        if len(data) > VIEW_BYTES or not jpeg_size(data):
            raise BadRequest('no JPEG, or too big')
        os.makedirs(os.path.join(s.path, 'views'), mode=0o700, exist_ok=True)
        with open(os.path.join(s.path, 'views', window + '.jpg'), 'wb') as f:
            f.write(data)
        log.info('VIEW of window "%s" in "%s", %d KB', window, s.id, len(data) // 1024)
        return 200, dict(ok=True)

    def rendered(self, job):
        """A picture or video is finished: one event for the chat, with a small copy of the picture. Never a reason for a render to fail."""
        try:
            s = self.spaces.get(job['room']) or self.viewer.models().get(job['room'])
            if not s:
                return
            small = pictures.file(s, job['name'], True) if job['what'] == 'image' else None
            small = small if small and small.endswith('.jpg') else None             # without a tool for small copies the picture itself comes back
            log.info('GALLERY %s of "%s" is finished, small copy for the chat: %s', job['name'], s.id, '%d KB' % (os.path.getsize(small) // 1024) if small else 'none')
            self.events.picture(self.viewer.title(s), small and os.path.abspath(small), job['what'])
        except Exception:
            log.exception('GALLERY the chat is not told about %s', job.get('name'))

    def unfinished(self, s):
        """Names of files that are still being written."""
        return [r.job['name'] for r in (self.renderer, self.painter, self.viewer.renderer) if r.job and r.job['state'] == 'running' and r.job['room'] == s.id]

    def _renders(self, d):
        s = self.space(d)
        return 200, dict(items=[i for i in pictures.gallery(s) if i['name'] not in self.unfinished(s)][:300])

    def _plan(self, d):
        """Floor plan and elevations as a PDF, into the gallery. Needs neither Blender nor an assistant."""
        with self.lock:
            s = self.space(d)
            try:
                return 200, dict(name=plan.save(s))
            except Exception:
                log.exception('PLAN of "%s" FAILED', s.id)
                return 500, dict(error='failed', message='The plan could not be drawn, the log on the computer says why.')

    def _discard(self, d):
        s = self.space(d)
        if d.get('name') in self.unfinished(s):
            return 409, dict(error='refused', message='This picture is still being made.')
        gone = pictures.discard(s, d.get('name'))
        log.info('GALLERY the user deleted "%s" of "%s": %s', str(d.get('name'))[:60], s.id, ', '.join(gone) or 'nothing was there')
        return 200, dict(ok=True)               # a picture that is already gone is fine

    def _file(self, d):
        """A file made since the start by the id of its job, or a picture of the gallery by its name."""
        if 'name' in d:
            path = pictures.file(self.space(d), d['name'], d.get('small') is True)
        else:
            path = isinstance(d.get('id'), str) and (self.renderer.files.get(d['id']) or self.painter.files.get(d['id']))
        if not path or not os.path.exists(path):
            return 404, dict(error='not_found', message='The file is no longer available, it is in the folder "renders" on the computer.')
        if not d.get('small'):
            log.info('the phone downloads %s, %.1f MB', os.path.basename(path), os.path.getsize(path) / 1e6)
        return 200, path

    # --- model ---

    @staticmethod
    def guide(s, channel):
        """instructions.md for "voice" or "chat". A line <!-- voice -->, <!-- chat --> or <!-- both --> says for whom the text after it is."""
        with open(os.path.join(HERE, 'instructions.md'), encoding='utf-8') as f:
            parts = re.split(r'<!-- (voice|chat|both) -->\n', f.read())
        text = parts[0] + ''.join(t for who, t in zip(parts[1::2], parts[2::2]) if who in (channel, 'both'))
        return text.replace('{{ROOM}}', describe_room(s.room, s.store.looks))

    def prompt(self, s, text, view, hit, moved, outside):
        def short(v):
            return round(v, 3) if isinstance(v, float) else [short(x) for x in v] if isinstance(v, list) else v
        objects, store = s.store.objects, s.store
        looking = {k: short(v) for k, v in (hit or {}).items() if v is not None}
        return '\n'.join([
            'Spoken command: ' + json.dumps(text.strip(), ensure_ascii=False),
            'Phone position (x, y, z): %s, looking along %s' % (short(view['position']), short(view['direction'])),
            'Middle of the screen: ' + json.dumps(looking),
            'Moved by hand since your last answer: ' + (', '.join(i for i in moved if i in objects) or 'nothing'),
            'Changed in the chat since your last answer: ' + (', '.join(outside) or 'nothing'),
            'Earlier dialogue that you do not remember: ' + (json.dumps(self.dialogue(s), ensure_ascii=False) if self.dialogue(s) else 'none'),
            'Current objects: ' + (json.dumps(list(objects.values()), ensure_ascii=False) if objects else 'none'),
            'Current coverings (others are original): ' + (json.dumps(store.surfaces) if store.surfaces else 'none'),
            'Current trims: ' + (json.dumps(store.trims) if store.trims else 'none'),
            'Current doors (others are original): ' + (json.dumps(store.doors) if store.doors else 'none')])

    def dialogue(self, s):
        """What was asked elsewhere, in a chat or with the other assistant, after the last command that is in the session of this one.
        Without sessions: the latest of everything. The current command is the last entry already."""
        found = []
        for x in reversed(s.history[:-1]):
            own = x.get('source') != 'chat' and x.get('app', 'Claude') == self.model.name and not x.get('frame')
            if len(found) == 10 or x['time'] <= s.forgotten or own and self.model.sessions and x.get('source') != 'scan':
                break
            if x.get('source') == 'scan':
                continue
            found.insert(0, dict(request=x['text'], answer=x['reply'][:300]))
        return found

    def read_changes(self, s, frame=None, eyes=False, can_view=False, photo=False):
        """(changes or None, errors). "render" in them: the wishes for the photo mode of the app, may be empty."""
        try:
            if os.path.islink(self.changes) or os.path.getsize(self.changes) > MAX_CHANGES:
                return None, ['changes.json is too big']
            with open(self.changes, encoding='utf-8') as f:
                changes = tidy(loads(f.read()))
        except FileNotFoundError:
            return None, []
        except (ValueError, OSError, RecursionError) as e:
            return None, ['changes.json is not valid JSON: %s' % e]
        if isinstance(changes, dict) and 'look' in changes:
            if changes != {'look': True}:
                return None, ['"look" must stand alone: {"look": true}']
            if frame:
                return None, ['you have the picture already, "look" is not possible now']
            if not eyes:
                return None, ['the phone cannot send a picture now. Do without, or tell the user to describe it']
            return changes, []
        if isinstance(changes, dict) and 'model_view' in changes:
            if changes != {'model_view': True}:
                return None, ['"model_view" must stand alone: {"model_view": true}']
            if not can_view:
                return None, ['a view of the model is not possible now, the message says why. Go on without']
            return changes, []
        if isinstance(changes, dict) and 'undo' in changes:
            return (changes, []) if changes == {'undo': True} else (None, ['"undo" must stand alone: {"undo": true}'])
        wish = None
        if isinstance(changes, dict) and 'render' in changes:
            wish = changes['render']
            if not photo:
                return None, ['"render" is not possible now, the message says why. Leave it out and tell the user where to tap']
            if not isinstance(wish, str) or len(wish) > MAX_WISH:
                return None, ['"render" must be a text of at most %d characters, empty without wishes' % MAX_WISH]
            changes = {k: v for k, v in changes.items() if k != 'render'}
            if not changes:
                return dict(render=wish), []
        with self.lock:
            changes, errors = s.store.check(changes, frame and frame.camera)
        return (dict(changes, render=wish) if wish is not None and not errors else changes), errors

    def written(self):
        if os.path.islink(self.changes) or not os.path.isfile(self.changes):
            return '(not a file)'
        with open(self.changes, encoding='utf-8', errors='replace') as f:
            return f.read(MAX_CHANGES)

    def look(self, s, cid):
        """Asks the phone for a picture and waits. (frame or None, what to tell the assistant when there is none)"""
        w = self.wanted = dict(id=cid, event=threading.Event(), frame=None, refused=False, since=time.time())
        with self.lock:
            s.mark(cid, wants='frame')
        log.info('FRAME %s has asked for a picture, waiting for the phone', self.model.name)
        try:
            w['event'].wait(LOOK_WAIT)
        finally:
            self.wanted = None
            with self.lock:
                s.mark(cid, wants=None, **({'frame': True} if w['frame'] else {}))
        if w['frame']:
            return w['frame'], ''
        if not w['refused']:
            log.warning('FRAME none came within %d s', LOOK_WAIT)
        return None, 'the user does not allow pictures on the phone' if w['refused'] else 'the phone did not send it'

    def model_view(self, s, frame):
        """The model from exactly the camera of the picture, drawn by Blender: (JPEG or None, why not). Any problem only means that the command goes on without it."""
        r, t0 = self.sight, time.time()
        log.info('MODEL VIEW %s has asked for it, camera %d x %d at %s', self.model.name, frame.camera.width, frame.camera.height, [round(v, 2) for v in frame.camera.position])
        try:
            r.command = r.command or self.renderer.command
            with self.lock:
                problem = r.start(s, 'preview', dict(camera=frame.camera.d), samples=16, checked=bool(r.command) and self.renderer.status()['ready'])
            if problem:
                log.warning('MODEL VIEW not possible: %s', problem)
                return None, 'Blender cannot be used'
            r.thread.join(VIEW_WAIT)
            if r.thread.is_alive():
                log.warning('MODEL VIEW is not ready after %d s (%s), the command goes on without it', VIEW_WAIT, r.job['text'])
                r.stop()
                r.thread.join(10)
                return None, 'Blender took too long'
            path = r.files.pop(r.job['id'], None)
            if r.job['state'] != 'done' or not path:
                log.warning('MODEL VIEW failed after %.0f s, see the lines of Blender above; the command goes on without it', time.time() - t0)
                return None, 'Blender failed'
            with open(path, 'rb') as f:
                data = f.read()
            log.info('MODEL VIEW ready after %.1f s: %s, %d KB', time.time() - t0, '%d x %d' % (jpeg_size(data) or (0, 0)), len(data) // 1024)
            return data, ''
        except Exception:
            log.exception('MODEL VIEW failed, the command goes on without it')
            return None, 'Blender failed'
        finally:
            shutil.rmtree(os.path.join(s.path, r.folder), ignore_errors=True)

    def with_frame(self, s, prompt, frame, model=None, note=''):
        """Puts the picture, and the view of the model if there is one, where the assistant can see them, and says what is in them."""
        self.clear_frames()
        for n, data in enumerate([frame.jpeg] + ([model] if model else []), 1):
            with open(os.path.join(self.workdir, 'photo_%02d.jpg' % n), 'wb') as f:
                f.write(data)
        with self.lock:
            text, found = frames.describe(s.room, list(s.store.objects.values()), frame)
        log.info('FRAME goes to %s of %s: the picture of the camera, %d KB%s; %d walls and %d objects of the model are in it', self.model.name, self.model.company, len(frame.jpeg) // 1024,
                 ', and the view of the model, %d KB' % (len(model) // 1024) if model else '', found['walls'], found['objects'])
        if model:
            text += '\nPicture 2 is not a photo: it is the MODEL as it is now, drawn from exactly the same camera, as you have asked. The places above are valid in it too. Compare both.'
        else:
            text += '\nView of the model: ' + (note or 'you can ask for one from the same camera with {"model_view": true}')
        return '%s\n\nThe user has sent a picture with this command. %s photo_01.jpg is picture 1%s\n%s' % (prompt, self.model.photos(), ', photo_02.jpg is picture 2.' if model else '.', text)

    def photo_line(self, photo):
        """For the message: whether the assistant can open the photo mode of the app."""
        if not self.paints() and not self.renderer.status()['ready']:
            return False, 'Photo mode for renders: no pictures are possible now, Blender is not ready on the computer'
        if not photo:
            return False, 'Photo mode for renders: this version of the app cannot open it for you, say where to tap'
        return True, 'Photo mode for renders: open it with {"render": "wishes"}' + ('' if self.paints() else '. Blender makes the pictures here and cannot follow wishes: write "" and say so if the user had some')

    def work(self, s, cid, command, before, make_prompt, frame, eyes, photo=False):
        started, state, text = time.time(), 'error', 'Something went wrong on the computer, the log on the computer says why.'
        sessions = self.model.sessions
        model, seen, no_view = self.model, None, ''       # seen: the view of the model; no_view: why there is none to ask for
        try:
            write_atomic(self.system_prompt, self.guide(s, 'voice').replace('{{WRITING}}', model.writing()))
            photo, about_photo = self.photo_line(photo)

            def begin(note=''):
                # A run with pictures starts from nothing, so that they do not stay in a conversation on the disk.
                model.sessions = sessions and not frame
                p = make_prompt() + '\n' + about_photo + '\n' + ('Pictures: you can ask for one with {"look": true}' if eyes and not frame else 'Pictures: %s' % (note or 'none possible with this version of the app') if not frame else '')
                return self.with_frame(s, p.rstrip('\n'), frame, seen, no_view) if frame else p
            if not self.renderer.status()['ready']:
                no_view = 'not possible, Blender is not ready on the computer'
            first = prompt = begin()
            attempt = 0
            while attempt < 2:
                attempt += 1
                if os.path.lexists(self.changes):
                    os.remove(self.changes)
                t0 = time.time()
                r = model.run(prompt, s.session if model.sessions else None)
                log.info('%s run %d%s, %.1f s: %s', model.name, attempt, ' with a picture and the view of the model' if seen else ' with a picture' if frame else '', time.time() - t0, r.detail)
                if model.sessions and r.session != s.session:
                    s.set_session(r.session)
                if r.error:
                    text = r.error
                    break
                with self.lock:             # nothing may change between the check and the use
                    changes, errors = self.read_changes(s, frame, eyes, frame is not None and not seen and not no_view, photo)
                    wish = changes.pop('render', None) if changes and not errors else None
                    if wish is not None:
                        s.mark(cid, render=wish)
                        log.info('PHOTO MODE opens on the iPhone for a render of "%s", wishes: "%s"', s.id, wish)
                    asks = not errors and changes and ('look' in changes or 'model_view' in changes)
                    if changes and not errors and 'undo' in changes:
                        done, error = s.store.undo()
                        errors = ['nothing was undone: %s. Make the change yourself, or tell the user' % error] if error else []
                        log.info('UNDO in "%s": %s', s.id, error or done['text'])
                    elif changes and not errors and not asks:
                        s.store.apply(changes, before, dict(source='voice', text=command))
                        self.events.room('changed', s.meta.get('title'))
                if asks and 'model_view' in changes:
                    seen, why = self.model_view(s, frame)
                    no_view, attempt = 'you asked for one, but %s. Go on without' % why if why else '', 0
                    prompt = first = begin()
                    continue
                if asks:
                    frame, why = self.look(s, cid)
                    eyes, attempt = False, 0
                    prompt = first = begin('you asked for one, but %s. Go on without: do what is possible, or tell the user what you need to know' % why if why else '')
                    continue
                if not errors:
                    if changes:
                        log.info('APPLIED in "%s": objects %s, removed %s, other %s', s.id, [o['id'] for o in changes.get('upsert', [])], changes.get('remove', []),
                                 json.dumps({k: v for k, v in changes.items() if k not in ('upsert', 'remove', 'room')})[:1500])
                    state, text = 'done', r.text or 'Done.'
                    break
                log.warning('changes.json refused (attempt %d):\n  %s', attempt, '\n  '.join(errors))
                text = 'I could not make a valid change: ' + errors[0]
                prompt = ('Nothing was applied, changes.json has errors:\n- ' + '\n- '.join(errors) +
                          '\nWrite a corrected complete changes.json. If it cannot fit, write no file and tell the user why.')
                if not model.sessions:
                    prompt = '%s\n\nYou have written this changes.json for the command:\n%s\n\n%s' % (first, self.written(), prompt)
        except Exception:
            log.exception('command failed')
        finally:
            model.sessions = sessions
            self.clear_frames()
            with self.lock:
                self.busy_room = None
                s.finish_entry(cid, state, text[:2000])
            log.info('REPLY after %.1f s [%s]: %s', time.time() - started, state, text)

    def current(self):
        """The room the phone used last, for the keys in the window."""
        return self.spaces.get(self.last_room) or next(iter(self.spaces.values()), None)


def make_server(bridge, port):
    class Handler(http.server.BaseHTTPRequestHandler):
        timeout, server_version, sys_version = 15, 'RoomViewer', ''

        def handle_any(self):
            if bridge.connector.owns(self.path):
                return self.handle_chat()
            try:
                n = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                n = -1
            if not 0 <= n <= bridge.limit(self.path) or 'Transfer-Encoding' in self.headers:
                status, d = 413, dict(error='too_large')
            else:
                status, d = bridge.handle(self.command, self.path, self.headers, self.rfile.read(n))
                if self.path == '/pair' and status == 200 and bridge.relay:
                    bridge.relay.forget()
            if isinstance(d, str):
                return self.send_file(d)
            data = json.dumps(d, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Connection', 'close')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)

        def handle_chat(self):
            def read(limit):
                n = self.headers.get('Content-Length', '0')
                if not re.fullmatch(r'\d{1,9}', n) or int(n) > limit or 'Transfer-Encoding' in self.headers:
                    return None
                return self.rfile.read(int(n))
            status, headers, body = bridge.connector.handle(self.command, self.path, self.headers, read)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def send_file(self, path):
            with open(path, 'rb') as f:
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Length', str(os.fstat(f.fileno()).st_size))
                self.send_header('Connection', 'close')
                self.end_headers()
                shutil.copyfileobj(f, self.wfile, 262144)

        do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_OPTIONS = handle_any

        def log_message(self, *args):
            pass

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads, slots = True, threading.BoundedSemaphore(MAX_CONNECTIONS)

        def process_request(self, request, address):
            if not self.slots.acquire(blocking=False):
                return self.shutdown_request(request)
            super().process_request(request, address)

        def process_request_thread(self, request, address):
            try:
                super().process_request_thread(request, address)
            finally:
                self.slots.release()

        def handle_error(self, request, address):
            log.info('connection dropped: %r', sys.exc_info()[1])

    return Server(('127.0.0.1', port), Handler)


class Funnel:
    """`tailscale funnel` in the foreground: the public address exists only while the bridge runs. Chats need it. The app needs it
    only without a relay."""
    WAIT = (60, 120, 300, 600)

    def __init__(self, port):
        self.port, self.process, self.url, self.stopping, self.for_app, self.failed = port, None, None, False, True, 0
        self.command = find('tailscale', ['/Applications/Tailscale.app/Contents/MacOS/Tailscale'])
        self.env = dict(os.environ, TAILSCALE_BE_CLI='1')

    def check(self):
        if not self.command:
            return ['Tailscale is not installed. Get it from https://tailscale.com/download, open it and sign in.']
        try:
            r = subprocess.run([self.command, 'status', '--json'], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
            state = json.loads(r.stdout).get('BackendState')
        except (ValueError, OSError, subprocess.SubprocessError):
            return ['Tailscale does not answer. Open the Tailscale app and sign in.']
        if state != 'Running':
            return ['Tailscale is "%s". Open the Tailscale app, sign in and connect.' % state]
        return []

    def running(self):
        return bool(self.process)

    def start(self, on_url):
        self.stopping = False
        self.process = subprocess.Popen([self.command, 'funnel', str(self.port)], env=self.env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=self._read, args=(self.process, on_url), daemon=True).start()

    def _read(self, process, on_url):
        for line in process.stdout:
            if line.strip() and not self.failed:
                log.info('tailscale: %s', line.strip())
            m = re.search(r'https://[a-z0-9.-]+\.ts\.net(:\d+)?', line)
            if m and m.group(0) != self.url:
                self.url, self.failed = m.group(0), 0
                on_url(self.url)
        code = process.wait()
        if self.stopping or process is not self.process:
            return
        self.url = None
        if not self.failed:
            log.log(logging.ERROR if self.for_app else logging.WARNING, 'TAILSCALE Funnel ended (exit %s), see the lines above. %s It is tried again by itself.', code,
                    'The phone cannot reach this computer without it.' if self.for_app else 'Only chats need it, the app goes on through the relay.')
        wait = self.WAIT[min(self.failed, len(self.WAIT) - 1)]
        self.failed += 1
        time.sleep(wait)
        if not self.stopping and process is self.process:
            self.start(on_url)

    def stop(self):
        self.stopping, p = True, self.process
        self.process = self.url = None
        if p and p.poll() is None:
            p.terminate()


def connections(a, settings, bridge, funnel):
    """How the phone reaches this computer: (address of the relay or None, whether Tailscale is used, problems)."""
    if a.relay is not None:
        choice = a.relay.strip().lower()
        url, error = (None if choice == 'default' else '', None) if choice in ('', 'off', 'default') else relay.address(a.relay)
        if error:
            return None, False, [error]
        settings.set(relay=url)         # None: the default, also when a later version has another one
    if a.relay_key is not None:
        settings.set(relay_key=a.relay_key)
    if a.tailscale:
        settings.set(tailscale=a.tailscale)
    chosen = settings.values.get('relay')
    url, error = (relay.DEFAULT, None) if chosen is None else relay.address(chosen) if chosen else (None, None)
    if error:
        return None, False, [error]
    # With a relay only chats need Tailscale. A phone that was paired through it gets a QR code for the relay instead.
    old = bridge.auth.key is not None and not relay.saved(bridge.state)
    wanted, chats = settings.values.get('tailscale'), bridge.oauth.connected()
    needed = not a.no_funnel and (wanted == 'on' or wanted != 'off' and bool(chats))
    problems = []
    if url:
        error = packages.load(bridge.data)
        if error and chosen is None and (needed or old and wanted != 'off' and not a.no_funnel):         # nobody asked for the relay, and there is another way
            log.warning('RELAY is not used, Tailscale is: %s', error)
            url = None
        elif error:
            url, problems = None, [error + ' To go on with Tailscale instead:  start_bridge.command --relay off']
    use = needed or not a.no_funnel and not url and not problems
    if use:
        missing = funnel.check()
        if missing and url:
            log.warning('TAILSCALE is not used, so chats cannot reach the rooms: %s', ' '.join(missing))
            use = False
        else:
            problems += missing
    if url or problems:
        log.info('CONNECTION relay %s, Tailscale %s', '%s (%s)' % (url, 'the default' if chosen is None else 'your setting') if url else 'not used',
                 'off, nothing needs it' if not use else 'on, for the chats of ' + ', '.join(chats) if chats else 'on, because of --tailscale on' if url else 'on')
    return url, use, problems


class Watch:
    """In the background nobody restarts the bridge: it notices new code and a missing folder by itself."""
    EVERY = 30

    def __init__(self, bridge, home=None):
        self.bridge, self.home = bridge, home or os.path.dirname(os.path.abspath(__file__))
        self.old = self.seen = self.look()
        self.missing = 0

    def look(self):
        found = {}
        for n in os.listdir(self.home) if os.path.isdir(self.home) else []:
            if n.endswith('.py') or n in ('requirements.txt', 'start_bridge.command'):
                try:
                    s = os.stat(os.path.join(self.home, n))
                    found[n] = (s.st_mtime_ns, s.st_size)
                except OSError:
                    pass
        return found

    def changed(self):
        return self.look() != self.old

    def step(self):
        """None, "gone" or "restart"."""
        now = self.look()
        if 'bridge.py' not in now or not os.path.isdir(self.bridge.state):
            self.missing += 1
            return 'gone' if self.missing >= 2 else None
        self.missing, settled, self.seen = 0, now == self.seen, now
        if now == self.old or not settled or self.bridge.occupied():
            return None
        for n in now:               # half an update must not end a bridge that works
            if n.endswith('.py'):
                try:
                    with open(os.path.join(self.home, n), encoding='utf-8') as f:
                        compile(f.read(), n, 'exec')
                except (OSError, SyntaxError, ValueError) as e:
                    log.warning('UPDATE %s is not usable yet: %s', n, e)
                    return None
        return 'restart'


RESTART = 75                    # exit code: launchd starts the bridge again


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', default=DATA, help='where everything is kept, see storage.py')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--model', help='model of the assistant, for example sonnet; the default is the default of your plan')
    p.add_argument('--assistant', choices=list(ASSISTANTS), help='claude (Claude Code) or codex (ChatGPT); without it your last choice, or what is installed')
    p.add_argument('--effort', default='medium', help='low is faster, high is more careful')
    p.add_argument('--relay', metavar='ADDRESS', help='address of your own relay, see relay/README.md; "off" to do without, "default" for the one of this project. Is remembered')
    p.add_argument('--relay-key', help='only if your relay has a RELAY_KEY. Is remembered')
    p.add_argument('--tailscale', choices=('on', 'off'), help='use Tailscale besides the relay. Without it only when chats are connected. Is remembered')
    p.add_argument('--no-funnel', action='store_true', help='do not use Tailscale this time')
    p.add_argument('--check', action='store_true', help='only check what is installed')
    p.add_argument('--setup', action='store_true', help='install what is missing for --assistant without asking, say what is left for you, and end')
    p.add_argument('--limits', action='store_true', help='show the limits of ChatGPT here, and end')
    p.add_argument('--accept-limits', action='store_true', help='the user has read them and said yes. Is remembered')
    p.add_argument('--viewer', action='store_true', help='only the 3D viewer in the browser, without the app and an assistant; ends when the bridge starts')
    p.add_argument('--service', action='store_true', help='without a terminal, started by service.py')
    a = p.parse_args()
    if a.limits:
        print(NOTICE)
        return 0

    file = logging.handlers.RotatingFileHandler(os.path.join(folder(a.data), 'bridge.log'), maxBytes=2000000, backupCount=3, encoding='utf-8')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname).1s %(message)s', handlers=[file] if a.service else [logging.StreamHandler(sys.stdout), file])

    def interrupt(*_):
        raise KeyboardInterrupt
    for s in (signal.SIGTERM, signal.SIGHUP):           # the end of the session, or the Terminal window was closed
        signal.signal(s, interrupt)
    try:
        return run(a)
    except KeyboardInterrupt:
        log.info('bridge closed before it was ready')
        return 0


def in_use(port):
    with socket.socket() as s:
        return s.connect_ex(('127.0.0.1', port)) == 0


def only_viewer(a):
    """For models made in a chat, on a computer where the app was never set up. Changes nothing in the rooms."""
    if in_use(viewer.PORT):
        print('Port %d is in use. The viewer probably runs already: http://127.0.0.1:%d/' % (viewer.PORT, viewer.PORT))
        return 1
    key = choose(Settings(a.data), a.assistant)[0]
    bridge = Bridge(a.data, lambda workdir, prompt: ASSISTANTS[key](workdir, prompt, None, a.effort))
    Control(a.data, dict(viewer=bridge.viewer.report))
    bridge.viewer.serve()
    print('\nThe viewer: http://127.0.0.1:%d/   Ctrl+C ends it.\n' % viewer.PORT, flush=True)
    try:
        while not in_use(a.port):
            time.sleep(2)
        log.info('VIEWER the bridge has started and shows the viewer itself, this one ends')
    except KeyboardInterrupt:
        pass
    bridge.viewer.stop()
    return 0


def run(a):
    if not a.setup and in_use(a.port):          # an older version may still be running, its state must not be copied now
        if not a.service:
            print('\nThe bridge is already running (port %d is in use), probably in the background. To stop that one:  bridge/service.sh stop\n' % a.port)
            return 1
        log.warning('WAITING another bridge is running on this computer, this one begins when it ends')
        while in_use(a.port):
            time.sleep(5)
    if a.data == DATA:
        migrate(OLD, DATA)
    if a.viewer:
        return only_viewer(a)
    funnel = Funnel(a.port)
    settings = Settings(a.data)
    if a.accept_limits:
        settings.set(codex_notice=True)
        log.info('ASSISTANT the limits of ChatGPT were accepted, passed on by the assistant in the chat')
    ASSISTANTS['codex'].folder = os.path.join(os.path.abspath(a.data), 'codex')
    chosen, reason = choose(settings, a.assistant)
    log.info('ASSISTANT %s, %s', title(chosen), reason)

    def maker(k):
        return lambda workdir, prompt: ASSISTANTS[k](workdir, prompt, a.model if k == chosen else None, a.effort)      # --model fits only one of them
    if a.setup:                 # without a Bridge, because one may be running with the same data
        error = packages.load(a.data)
        if error:
            print(error)
        model = maker(chosen)(folder(a.data, 'work', 'voice'), os.path.join(folder(a.data, 'state'), 'system_prompt.md'))
        return set_up(settings, chosen, model, Renderer('renders').check()) or (1 if error else 0)
    bridge = Bridge(a.data, maker(chosen))

    state, wake, wish, trial = dict(phase='checking', since=int(time.time()), problems=[], note=''), threading.Event(), {}, [None]
    more = {}                       # commands that need everything to be ready

    def status(_):
        page = more.get('pairing')
        busy = trial[0] or bridge.model
        return dict(state, pid=os.getpid(), folder=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), background=a.service, assistant=bridge.model.name,
                    sign_in=getattr(busy, 'login', None) is not None, sign_in_url=getattr(busy, 'login_url', None), limits_accepted=settings.values.get('codex_notice') is True,
                    phone=bridge.auth.device if bridge.auth.key else None, phone_needed=page.missing() if page else None, phone_seen=int(time.time() - bridge.phone_seen) if bridge.phone_seen else None,
                    qr=page.showing if page else False, relay=bridge.relay.url if bridge.relay else None, relay_online=bool(bridge.relay and any(l and l.online.is_set() for l in (bridge.relay.main, bridge.relay.pairing))),
                    tailscale=funnel.url, chats=bridge.oauth.connected(), blender=bridge.renderer.problem, changed=watch.changed())

    def assistant(d):
        key = d.get('key')
        if key is not None and key not in ASSISTANTS:
            return dict(error='The assistant must be one of %s.' % ', '.join(ASSISTANTS))
        settings.read()             # service.py may have written that the user agreed
        if 'switch' in more:
            return more['switch'](key)
        wish.update(key=key)
        getattr(bridge.model, 'stop_sign_in', lambda: None)()
        wake.set()
        return dict(ok=True)

    def ready(name):
        return lambda d: more[name](d) if name in more else dict(error='The bridge is not ready yet, see its status.')

    def stop(_):
        threading.Timer(1, os.kill, (os.getpid(), signal.SIGTERM)).start()
        return dict(ok=True)
    watch = Watch(bridge)
    control = Control(a.data, dict({n: ready(n) for n in ('qr', 'chat', 'chat-off', 'new')}, status=status, assistant=assistant, stop=stop, viewer=bridge.viewer.report, tool=bridge.connector.local))
    if not a.check:
        bridge.viewer.serve()               # also while something for the app is still missing
    browser, delay, told = True, 30, None
    while True:
        problems, notes = prepare(settings, bridge.model, browser)
        bridge.scans.model.command = bridge.model.command       # Codex may have been installed just now
        other = next(k for k in ASSISTANTS if k != chosen)
        if problems and ASSISTANTS[other].installed() and ask('\n%s cannot be used now:\n  %s\nUse %s instead? Type yes or no:' % (title(chosen), '\n  '.join(problems), title(other))) in ('y', 'yes'):
            bridge.use(maker(other))
            problems, notes = prepare(settings, bridge.model)
            if not problems:
                settings.set(assistant=other)
                log.info('ASSISTANT %s instead', title(other))
        elif not problems and (a.assistant or wish.get('key')):
            settings.set(assistant=chosen)
        url, use_funnel, trouble = connections(a, settings, bridge, funnel)
        problems += trouble
        if not problems or not a.service or a.check:
            break
        # In the background there is nobody to read a message, so the bridge stays and tries again: after a while, or when service.py says so.
        state.update(phase='waiting', problems=problems)
        if problems != told:
            log.error('WAITING the bridge cannot start yet:\n  %s', '\n  '.join(problems))
        told, browser = problems, False
        if wake.wait(delay):
            wake.clear()
            browser, delay = True, 30
            if wish.get('key') and wish['key'] != chosen:
                chosen = wish['key']
                log.info('ASSISTANT %s, your choice', title(chosen))
                bridge.use(maker(chosen))
        else:
            delay = min(2 * delay, 600)
        settings.read()
        state.update(phase='checking')
    for n in notes:
        log.info('OK: %s', n)
    if problems:
        print('\nBefore the first start, please fix this:\n' + '\n'.join('  %d. %s' % (i + 1, t) for i, t in enumerate(problems)) + '\n')
        return 1
    log.info('OK: Python %s, %d rooms, everything is in %s', sys.version.split()[0], len(bridge.spaces), a.data)
    bridge.renderer.check()
    if a.check:
        return 0
    try:
        server = make_server(bridge, a.port)
    except OSError as e:
        print('\nPort %d is in use (%s). Is another bridge running?\n' % (a.port, e))
        log.error('port %d is in use: %s', a.port, e)
        return 1
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=bridge.projects.run, daemon=True).start()
    if url:
        bridge.relay = relay.Relay(bridge, url, settings.values.get('relay_key') if url != relay.DEFAULT else None)       # the key is for the user's own relay
    funnel.for_app = not url
    terminal = sys.stdin.isatty()

    def tell(link, code):
        """The code also in the terminal, never in the log."""
        if link:
            print('\n  Open the app and point the iPhone at this code or at the page in the browser. If a room is open there, tap its connection light at the top right first.\n')
            relay.show_qr(link)
        else:
            print('\n  Address:  %s\n  Code:     %s   (valid for %d minutes, works once)\n' % (funnel.url or 'waiting for Tailscale', code, CODE_SECONDS // 60), flush=True)
    pairing, chat_page, want_chat = Pairing(bridge, funnel, Page(a.data, 'connect'), tell=tell if terminal else None), Page(a.data, 'chat'), threading.Event()

    def pages():
        while state['phase'] == 'running':
            try:
                bridge.events.step()
                pairing.step()
            except Exception:
                log.exception('PAIRING the page failed')
                time.sleep(30)
            time.sleep(1)

    def switch(key):
        """In a thread, because a sign-in can take minutes. The result is in the status."""
        key = key or next(k for k, c in ASSISTANTS.items() if c.name == bridge.model.name)
        if trial[0]:
            getattr(trial[0], 'stop_sign_in', lambda: None)()

        def work():
            model = trial[0] = bridge.models(maker(key))[0]
            state.update(note='Checking %s' % title(key))
            failed, remarks = prepare(settings, model)
            if trial[0] is not model:
                return                  # asked again meanwhile
            for n in remarks:
                log.info('OK: %s', n)
            error = ' '.join(failed) or bridge.use(maker(key))
            trial[0] = None
            if error:
                state.update(note='%s stays in use. %s' % (bridge.model.name, error))
                return log.error('ASSISTANT %s', state['note'])
            settings.set(assistant=key)
            state.update(note='%s answers now' % title(key))
            log.info('ASSISTANT %s from now on. The app shows it within some seconds.', title(key))
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t

    def show_chat():
        want_chat.clear()
        code = bridge.oauth.open_code()
        chat_page.set('Connect a chat', 'Add this address as a custom connector in Claude or ChatGPT, then type the code into the page that opens.<br><br>%s<br><b>%s</b>' % (html.escape(bridge.oauth.resource), code),
                      note='The code works once and for %d minutes.' % (CHAT_CODE_SECONDS // 60), until=time.time() + CHAT_CODE_SECONDS)
        chat_page.open()
        if terminal:
            print('\n  Connector address:  %s\n  Code:               %s   (valid for %d minutes, works once)\n' % (bridge.oauth.resource, code, CHAT_CODE_SECONDS // 60), flush=True)

    def chat(_=None):
        if bridge.oauth.base:
            show_chat()
            return dict(ok=True, address=bridge.oauth.resource, note='A page with the address and a code has opened.')
        if not funnel.running():
            missing = funnel.check()
            if missing:
                return dict(error='Chats need Tailscale, the relay is only for the app. ' + ' '.join(missing))
            funnel.start(on_url)
        want_chat.set()
        return dict(ok=True, note='Tailscale is starting. A page with the address and a code opens when it is ready. If nothing opens, the log may have a link where the user has to allow Funnel.')

    def chat_off(_=None):
        n = bridge.oauth.revoke_all()
        if settings.values.get('tailscale') == 'on':
            settings.set(tailscale=None)
        if bridge.relay and funnel.running():
            funnel.stop()
            bridge.oauth.base = None
        log.info('CONNECTOR %d chat connections withdrawn', n)
        return dict(ok=True, note='%d chats disconnected.' % n)

    def new(_=None):
        space = bridge.current()
        if not space:
            return dict(error='No room yet, open one on the phone first.')
        space.forget()
        log.info('the next command in "%s" starts a new conversation', space.id)
        return dict(ok=True)
    more.update({'pairing': pairing, 'switch': lambda key: switch(key) and dict(ok=True), 'qr': lambda _: pairing.ask(), 'chat': chat, 'chat-off': chat_off, 'new': new})

    def on_url(url):
        bridge.oauth.base = url
        log.info('TAILSCALE the computer can be reached at %s', url)
        if want_chat.is_set():
            show_chat()

    def overview():
        if not pairing.missing():
            print('  Paired with "%s".' % bridge.auth.device)
        print('  In the app answers: %s from %s' % (bridge.model.name, bridge.model.company))
        print('  Connected chats: %s' % (', '.join(bridge.oauth.connected()) or 'none'))
        print('  Keys, each followed by Enter:  p pair another phone   n new conversation   a other assistant   q quit\n'
              '  Chats in Claude or ChatGPT:  c connect   x disconnect all\n'
              '  For the room last opened on the phone:  b Blender file   i rendered image   v rendered video\n', flush=True)
    if terminal:
        print('\n' + '=' * 60 + '\n  %s\n' % ('Relay: ' + url if url else 'Through Tailscale') + '=' * 60, flush=True)
        overview()
    if a.no_funnel:
        funnel.url = 'http://127.0.0.1:%d' % a.port
        on_url(funnel.url)
    elif use_funnel:
        log.info('starting Tailscale Funnel; the first time it may print a link where you have to allow Funnel')
        funnel.start(on_url)
    state.update(phase='running', problems=[])
    log.info('READY %s', 'in the background' if a.service else 'in this window')
    threading.Thread(target=pages, daemon=True).start()
    if sys.platform == 'darwin':        # no idle sleep. In the background only on mains power, a battery would be empty
        subprocess.Popen(['caffeinate', '-s' if a.service else '-i', '-w', str(os.getpid())])
    result = 0
    try:
        while True:
            if a.service:
                time.sleep(watch.EVERY)
                what = watch.step()
                if what == 'gone':
                    log.warning('UPDATE the folder of this project is gone or was moved, the bridge ends. Start it again from the new place.')
                    break
                if what == 'restart':
                    log.info('UPDATE the program has changed, starting again')
                    result = RESTART
                    break
                continue
            line = sys.stdin.readline()
            key = line.strip().lower()
            if not line:                # no terminal attached
                time.sleep(3600)
            elif key == 'p':
                pairing.ask()
            elif key == 'a':
                switch(next(k for k, c in ASSISTANTS.items() if c.name != bridge.model.name)).join()
                print('\n  %s\n' % state['note'], flush=True)
            elif key == 'c':
                r = chat()
                print('\n  %s\n' % (r.get('error') or r['note']), flush=True)
            elif key == 'x':
                chat_off()
            elif key == 'n':
                new()
            elif key in ('b', 'i', 'v'):
                space = bridge.current()
                error = bridge.renderer.start(space, dict(b='blend', i='image', v='video')[key]) if space else 'No room yet, open one on the phone first.'
                if error:
                    print(error, flush=True)
            elif key == 'q':
                break
    except KeyboardInterrupt:
        pass
    finally:
        state.update(phase='ending')
        control.stop()
        pairing.close()
        funnel.stop()
        if bridge.relay:
            bridge.relay.stop()
        bridge.model.stop()
        if trial[0]:
            getattr(trial[0], 'stop_sign_in', lambda: None)()
        bridge.scans.stop()
        bridge.renderer.stop()
        bridge.painter.stop()
        bridge.previews.stop()
        bridge.sight.stop()
        bridge.projects.renderer.stop()
        bridge.viewer.stop()
        server.shutdown()
        log.info('bridge closed')
    return result


if __name__ == '__main__':
    sys.exit(main())
