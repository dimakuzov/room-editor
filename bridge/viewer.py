"""The 3D viewer in a browser: http://127.0.0.1:8766/ on this computer, served by the bridge. The page is in viewer/.

It shows every room of the installation, always as objects.json has it: Blender writes the room as GLB whenever a page is open and
something has changed. Nothing is edited here and no .blend is read. Models that were made in a chat (data/models/<name>/room.glb)
are shown as they are.

A port of its own, because port 8765 can be opened to the internet for chats. This one never is: it listens on 127.0.0.1 only, answers
only under its own address (another website cannot pretend to be it), takes changes only from its own page, and hands out only the files
listed in PAGE and what it made itself. No path from a request ever becomes the path of a file.

data/view/      selection.json, request.json and request.png (the view for a picture made in the chat), views.json (saved views)
"""
import base64
import hashlib
import http.server
import json
import logging
import math
import os
import re
import shutil
import struct
import threading
import time
import urllib.parse

import geometry
import pictures
from objects import is_number, loads, write_atomic
from renders import Renderer
from rooms import is_text
from storage import folder

PORT = 8766
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, '..', 'viewer')
THREE = 'vendor/three/'
PAGE = {'/': 'index.html', '/viewer.js': 'viewer.js', **{'/' + THREE + f: THREE + f for f in (
    'build/three.module.min.js', 'build/three.core.min.js', 'examples/jsm/controls/OrbitControls.js', 'examples/jsm/loaders/GLTFLoader.js', 'examples/jsm/utils/BufferGeometryUtils.js')}}
KINDS = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.png': 'image/png', '.glb': 'model/gltf-binary'}
BUILD = 1                       # higher after a change of blender_scene.py that should reach the models of the viewer
MAX_BODY, MAX_PNG, MAX_VIEWS, MAX_NAMES = 12000000, 8000000, 100, 5000
QUIET, AGAIN = 1.0, 60          # seconds without a change before a model is written; seconds until a failed one is tried again
FRAMES = {'4:3': (1600, 1200), '16:9': (1920, 1080), '3:4': (1200, 1600)}
log = logging.getLogger('bridge')


class Refused(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


class ChatModel:
    """data/models/<name>/room.glb, with what renders.Renderer wants to know of a room."""

    def __init__(self, path):
        self.path, self.glb = path, os.path.join(path, 'room.glb')
        self.id, self.title = 'model:' + os.path.basename(path), os.path.basename(path)

    def glb_order(self):
        return dict(glb=self.glb)


# --- the camera of the page ---

def check_view(v):
    """The camera as the page sends it, only with the known keys. Raises Refused."""
    def vector(x):
        return isinstance(x, list) and len(x) == 3 and all(is_number(a, -1000, 1000) for a in x)
    if not isinstance(v, dict) or not all(vector(v.get(k)) for k in ('eye', 'target', 'up')):
        raise Refused(400, 'The camera is not valid: eye, target and up.')
    if math.dist(v['eye'], v['target']) < 1e-4 or v.get('aspect') not in FRAMES or v.get('projection') not in ('perspective', 'orthographic') or v.get('mode') not in ('orbit', 'top', 'walk'):
        raise Refused(400, 'The camera is not valid: direction, aspect, projection or mode.')
    if not is_number(v.get('lens_mm'), 5, 300) or not is_number(v.get('shift'), -20, 20) or not is_number(v.get('ortho_width'), 0.01, 1000):
        raise Refused(400, 'The camera is not valid: lens, shift or width.')
    names(v.get('hidden'))
    return {k: v[k] for k in ('eye', 'target', 'up', 'aspect', 'projection', 'mode', 'lens_mm', 'shift', 'ortho_width', 'hidden')}


def names(v):
    if not isinstance(v, list) or len(v) > MAX_NAMES or not all(isinstance(n, str) and len(n) <= 200 for n in v):
        raise Refused(400, 'The list of names is not valid.')
    return v


def camera_of(view):
    """Size, intrinsics and axes like those of a photo, see CAMERA in photos.py. "across": metres, for a view without perspective."""
    def unit(a):
        n = math.sqrt(sum(x * x for x in a))
        if n < 1e-6:
            raise Refused(400, 'The camera is not valid: it looks along its own upright axis.')
        return [x / n for x in a]

    def cross(a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    w, h = FRAMES[view['aspect']]
    forward = unit([b - a for a, b in zip(view['eye'], view['target'])])
    right = unit(cross(forward, unit(view['up'])))
    flat = view['projection'] == 'orthographic'
    f = view['lens_mm'] / 36 * w                # the page thinks of a film 36 mm wide
    return dict(width=w, height=h, fx=f, fy=f, cx=w / 2, cy=h / 2 * (1 + (0 if flat else view['shift'])), position=view['eye'], right=right, up=cross(right, forward), forward=forward,
                **(dict(across=view['ortho_width']) if flat else {}))


class Eye:
    """Like pictures.Camera, for a camera of the page: project() gives 0..1 from the left, 0..1 from the top, metres in front of it."""

    def __init__(self, c):
        self.c, self.position, self.forward, self.right, self.up = c, c['position'], c['forward'], c['right'], c['up']

    def project(self, p):
        c, q = self.c, [p[k] - self.position[k] for k in range(3)]
        x, y, z = (sum(a * b for a, b in zip(q, v)) for v in (self.right, self.up, self.forward))
        f = c['width'] / c['across'] if c.get('across') else c['fx'] / max(z, 0.05)
        return (c['cx'] + f * x) / c['width'], (c['cy'] - f * y) / c['height'], z

    def start(self, p):
        """Where the ray to p begins. Without perspective all rays are parallel."""
        z = self.project(p)[2]
        return [a - z * f for a, f in zip(p, self.forward)] if self.c.get('across') else self.position


def png_size(data):
    return struct.unpack('>II', data[16:24]) if data[:8] == b'\x89PNG\r\n\x1a\n' and data[12:16] == b'IHDR' and len(data) > 60 else None


class Viewer:
    def __init__(self, bridge, blender=None):
        self.bridge, self.folder = bridge, folder(bridge.data, 'view')
        self.export, self.renderer = Renderer('viewer', blender), Renderer('renders', blender)      # its pictures go into the gallery of the room
        self.lock, self.changed, self.failed, self.running = threading.RLock(), {}, {}, None
        self.server, self.port, self.asked = None, None, 0.0

    # --- rooms ---

    def models(self):
        """Models made in a chat."""
        base = os.path.join(self.bridge.data, 'models')
        found = [ChatModel(os.path.join(base, n)) for n in sorted(os.listdir(base))] if os.path.isdir(base) else []
        return {m.id: m for m in found if os.path.isfile(m.glb) and not os.path.islink(m.glb) and not os.path.islink(m.path) and is_text(m.title, 100)}

    def find(self, i):
        with self.bridge.lock:
            s = self.bridge.spaces.get(i) if isinstance(i, str) else None
        s = s or self.models().get(i if isinstance(i, str) else None)
        if not s:
            raise Refused(404, 'There is no such room any more.')
        return s

    @staticmethod
    def title(s):
        return s.title if isinstance(s, ChatModel) else str(s.meta.get('title') or s.id)

    def rooms(self):
        with self.bridge.lock:
            now = self.bridge.current()
            rooms = [dict(id=s.id, title=self.title(s), kind='app') for s in self.bridge.spaces.values()]
        return dict(rooms=rooms + [dict(id=m.id, title=m.title, kind='chat') for m in self.models().values()], now=now.id if now else None)

    @staticmethod
    def built(s):
        """(path of the GLB or None, its version)"""
        if isinstance(s, ChatModel):
            f = os.stat(s.glb)
            return s.glb, '%d-%d' % (f.st_mtime_ns, f.st_size)
        path = os.path.join(s.path, 'viewer.glb')
        try:
            with open(os.path.join(s.path, 'viewer.json'), encoding='utf-8') as f:
                version = loads(f.read())['key']
            return (path, version) if os.path.isfile(path) else (None, None)
        except (OSError, ValueError, KeyError, TypeError):
            return None, None

    @staticmethod
    def key(s):
        return '%d %s %s' % (BUILD, s.meta.get('version'), s.revision)

    def state(self, i):
        """What the page asks every two seconds. Writes the model anew if it is old."""
        s = self.find(i)
        path, version = self.built(s)
        d = dict(id=s.id, title=self.title(s), version=version, state='ready', message='')
        if isinstance(s, ChatModel) or version == self.key(s):
            return d
        return dict(d, **self.write(s, path))

    def write(self, s, old):
        """Starts Blender for the GLB of a room, one at a time."""
        with self.lock:
            key, now = self.key(s), time.monotonic()
            if self.running:
                return dict(state='building', message='The model is being written…' if self.running == s.id else 'Another room is being written first…')
            if self.changed.get(s.id, (None,))[0] != key:
                self.changed[s.id] = (key, now)
            if old and now - self.changed[s.id][1] < QUIET:           # a finger may still be dragging something
                return dict(state='building', message='The model has changed…')
            bad = self.failed.get(s.id)
            if bad and bad[0] == key and now - bad[1] < AGAIN:
                return dict(state='error', message=bad[2])
            problem = self.start(self.export, s, 'glb')
            if problem:
                self.failed[s.id] = (key, now, problem)
                return dict(state='error', message=problem)
            self.running = s.id
            threading.Thread(target=self.finish, args=(s, key, time.monotonic()), daemon=True).start()
            return dict(state='building', message='The model is being written…')

    def start(self, renderer, s, what, **more):
        """An error text or None."""
        shared = self.bridge.renderer           # it has looked for Blender already
        renderer.command = renderer.command or shared.command
        with self.bridge.lock:                  # nothing may change while the order is written
            return renderer.start(s, what, checked=bool(renderer.command) and shared.status()['ready'], **more)

    def finish(self, s, key, t0):
        r = self.export
        r.thread.join()
        try:
            path = r.files.pop(r.job['id'], None)
            with self.bridge.lock:
                if self.bridge.spaces.get(s.id) is not s:
                    return log.info('VIEWER the room "%s" is gone, its model is not kept', s.id)
                if r.job['state'] != 'done' or not path:
                    self.failed[s.id] = (key, time.monotonic(), 'The model could not be written, the log on the computer says why.')
                    return log.error('VIEWER the model of "%s" could not be written, the page keeps the last one. It is tried again after %d s or the next change', s.id, AGAIN)
                os.replace(path, os.path.join(s.path, 'viewer.glb'))
                write_atomic(os.path.join(s.path, 'viewer.json'), json.dumps(dict(key=key)))
                log.info('VIEWER model of "%s" at revision %s written in %.1f s, %d KB', s.id, key.split(' ')[-1], time.monotonic() - t0, os.path.getsize(os.path.join(s.path, 'viewer.glb')) // 1024)
        except OSError as e:
            log.error('VIEWER the model of "%s" could not be kept: %s', s.id, e)
        finally:
            shutil.rmtree(os.path.join(s.path, r.folder), ignore_errors=True)
            self.running = None

    # --- what the page and the chat share ---

    def read(self, name, default):
        try:
            with open(os.path.join(self.folder, name), encoding='utf-8') as f:
                d = loads(f.read())
            return d if isinstance(d, dict) else default
        except (OSError, ValueError):
            return default

    def keep(self, name, d):
        write_atomic(os.path.join(self.folder, name), json.dumps(d, ensure_ascii=False, indent=1))

    def select(self, d):
        s, found = self.find(d.get('room')), d.get('objects')
        if not isinstance(found, list) or len(found) > MAX_NAMES:
            raise Refused(400, 'The selection is not valid.')
        clean = []
        for o in found:
            if not isinstance(o, dict) or not all(isinstance(o.get(k), str) and len(o[k]) <= 200 for k in ('name', 'id')) or not all(isinstance(o.get(k), list) and len(o[k]) == 3 and all(is_number(x, -10000, 10000) for x in o[k]) for k in ('size', 'center')):
                raise Refused(400, 'The selection is not valid.')
            clean.append({k: o[k] for k in ('name', 'id', 'size', 'center')})
        with self.lock:
            self.keep('selection.json', dict(room=s.id, objects=clean, time=int(time.time())))
        log.info('VIEWER selection in "%s": %s', s.id, ', '.join(o['id'] or o['name'] for o in clean)[:300] or 'nothing')
        return dict(count=len(clean))

    def views(self, i):
        return self.read('views.json', {}).get(self.find(i).id, {})

    def save_view(self, d):
        """{"room", "name", "view"}; without a view the saved one is deleted."""
        s, name = self.find(d.get('room')), d.get('name')
        if not is_text(name, 60):
            raise Refused(400, 'The name of the view is not valid.')
        with self.lock:
            every = self.read('views.json', {})
            mine = every.setdefault(s.id, {})
            if d.get('view') is None:
                mine.pop(name, None)
            elif name not in mine and len(mine) >= MAX_VIEWS:
                raise Refused(409, 'There are %d saved views already, delete some first.' % MAX_VIEWS)
            else:
                state = d.get('state') if isinstance(d.get('state'), dict) else {}
                state = {k: v for k, v in state.items() if k in ('eye', 'target', 'up') and isinstance(v, list) and len(v) == 3 and all(is_number(x, -1000, 1000) for x in v) or k in ('yaw', 'pitch') and is_number(v, -1000, 1000) or k == 'vertical' and isinstance(v, bool)}
                mine[name] = dict(check_view(d['view']), state=state)
            self.keep('views.json', every)
        log.info('VIEWER view "%s" of "%s" %s', name, s.id, 'deleted' if d.get('view') is None else 'saved')
        return dict(views=mine)

    # --- pictures ---

    def render(self, d):
        s, kind, view, light = self.find(d.get('room')), d.get('kind'), check_view(d.get('view')), d.get('light', 'day')
        if kind not in ('image', 'blender') or light not in pictures.LIGHTS:
            raise Refused(400, 'Unknown kind of picture or light.')
        camera = camera_of(view)
        if kind == 'blender':
            problem = self.start(self.renderer, s, 'image', view=dict(camera=camera, hidden=view['hidden']), light=light)
            if problem:
                raise Refused(409, problem)
            log.info('VIEWER Blender picture of "%s", job %s, %s, %d things hidden', s.id, self.renderer.job['id'], view['aspect'], len(view['hidden']))
            return dict(job=self.renderer.job['id'], message='Blender is rendering…')
        try:
            png = base64.b64decode(d.get('png', ''), validate=True)
        except (ValueError, TypeError):
            png = b''
        size = png_size(png)
        if not size or len(png) > MAX_PNG or not all(64 <= v <= 4096 for v in size):
            raise Refused(400, 'The picture of the view is not valid.')
        text = self.describe(s, view, camera, light, names(d.get('visible')))
        with self.lock:
            with open(os.path.join(self.folder, 'request.new'), 'wb') as f:
                f.write(png)
            os.replace(os.path.join(self.folder, 'request.new'), os.path.join(self.folder, 'request.png'))
            self.keep('request.json', dict(room=s.id, title=self.title(s), time=int(time.time()), light=light, text=text))
        self.bridge.events.asked(self.title(s))
        log.info('VIEWER view of "%s" for a picture in the chat: %d x %d, %d KB, light %s\n%s', s.id, *size, len(png) // 1024, light, text)
        return dict(message='The view is saved. If the chat does not begin by itself, write “render” there, with your wishes if you have any.')

    def describe(self, s, view, camera, light, visible):
        """The text for the chat: only the view and what the model has. Things that are hidden in the page are not named."""
        if isinstance(s, ChatModel):
            return '\n'.join(['Time of day: ' + light, 'In the model and not hidden: ' + (', '.join(json.dumps(n, ensure_ascii=False) for n in visible) or 'nothing')])
        hidden = set(view['hidden'])
        with self.bridge.lock:
            objects = [o for o in s.store.objects.values() if o['name'].encode()[:63].decode('utf-8', 'ignore') not in hidden]
            open_room = bool(view['hidden']) and any(re.match(r'(?i)(wall|ceiling|covering)', n) for n in hidden) or not geometry.inside(s.room.free, view['eye'][0], view['eye'][2])
            return pictures.describe(s, dict(position=camera['position'], direction=camera['forward'], fov=2 * math.degrees(math.atan(camera['height'] / 2 / camera['fy'])), aspect=camera['width'] / camera['height']),
                                     light, camera=Eye(camera), objects=objects, open_room=open_room)

    def job(self):
        j = self.renderer.job
        if not j:
            return dict(state='none')
        return dict({k: j[k] for k in ('id', 'state', 'progress', 'room')}, message='The picture is in the gallery of the room, also in the app.' if j['state'] == 'done' else j['text'])

    def picture(self, i):
        path = self.renderer.files.get(i) if isinstance(i, str) else None
        if not path or not os.path.isfile(path):
            raise Refused(404, 'There is no such picture any more.')
        return path

    # --- for service.py ---

    def report(self, _=None):
        """What the assistant in a chat may need: address, rooms, selection and the last view for a picture."""
        selection, request, r = self.read('selection.json', {}), self.read('request.json', {}), self.rooms()
        ids = {x['id'] for x in r['rooms']}
        png = os.path.join(self.folder, 'request.png')
        return dict(url='http://127.0.0.1:%d/' % self.port if self.port else None, open=time.time() - self.asked < 15, rooms=r['rooms'], now=r['now'],
                    selection=selection if selection.get('room') in ids else {}, request=dict(request, picture=png) if request.get('room') in ids and os.path.exists(png) else {})

    # --- server ---

    def serve(self, port=PORT):
        """In a thread. Waits when the port is taken, for example by an older bridge that is just ending."""
        def run():
            told = False
            while True:
                try:
                    self.server = make_server(self, port)
                    break
                except OSError as e:
                    if not told:
                        log.warning('VIEWER port %d is in use (%s), it is tried again until it is free', port, e)
                    told = True
                    time.sleep(5)
            self.port = self.server.server_address[1]
            log.info('VIEWER at http://127.0.0.1:%d/, only for browsers on this computer', self.port)
            self.server.serve_forever()
        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        self.export.stop()
        self.renderer.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()


def policy(page):
    """Content-Security-Policy: only own files, and the one inline script of the page by its hash."""
    inline = ' '.join("'sha256-%s'" % base64.b64encode(hashlib.sha256(m.encode()).digest()).decode() for m in re.findall(r'<script type="importmap">(.*?)</script>', page, re.S))
    return ("default-src 'none'; script-src 'self' %s; style-src 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'self' blob:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % inline)


def make_server(viewer, port):
    class Handler(http.server.BaseHTTPRequestHandler):
        timeout, server_version, sys_version = 20, 'RoomViewer', ''

        def answer(self, status, data, kind='application/json; charset=utf-8', **headers):
            self.send_response(status)
            for k, v in dict({'Content-Type': kind, 'Content-Length': str(len(data)), 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
                              'Cross-Origin-Resource-Policy': 'same-origin', 'Cross-Origin-Opener-Policy': 'same-origin', 'Connection': 'close'}, **headers).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def json(self, d, status=200):
            self.answer(status, json.dumps(d, ensure_ascii=False).encode())

        def file(self, path):
            with open(path, 'rb') as f:
                data = f.read()
            kind = KINDS[os.path.splitext(path)[1]]
            self.answer(200, data, kind, **({'Content-Security-Policy': policy(data.decode('utf-8'))} if kind.startswith('text/html') else {}))

        def guard(self, path):
            """Only this address, and only the page itself. A name of another website that points to 127.0.0.1 has another Host."""
            own = ['%s:%d' % (h, self.server.server_address[1]) for h in ('127.0.0.1', 'localhost')]
            host, origin, site = self.headers.get('Host'), self.headers.get('Origin'), self.headers.get('Sec-Fetch-Site')
            if self.headers.get_all('Host') != [host] or host not in own:
                raise Refused(403, 'Wrong address.')
            if origin is not None and origin != 'http://' + host or self.command == 'POST' and origin is None:
                raise Refused(403, 'Only the page of the viewer may do that.')
            if site not in (None, 'same-origin', 'none') and path != '/':          # a link from somewhere else may open the page, nothing more
                raise Refused(403, 'Only the page of the viewer may do that.')

        def body(self):
            n = self.headers.get('Content-Length', '')
            if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                raise Refused(415, 'JSON is needed.')
            if not re.fullmatch(r'\d{1,9}', n) or int(n) > MAX_BODY or 'Transfer-Encoding' in self.headers:
                raise Refused(413, 'Too large.')
            try:
                d = loads(self.rfile.read(int(n)).decode('utf-8'))
            except (ValueError, RecursionError):
                raise Refused(400, 'No valid JSON.')
            if not isinstance(d, dict):
                raise Refused(400, 'No valid JSON.')
            return d

        def handle_any(self):
            path, _, query = self.path.partition('?')
            try:
                self.guard(path)
                q = {k: v[0] for k, v in urllib.parse.parse_qs(query, max_num_fields=5).items()}
                get = {'/api/rooms': lambda: viewer.rooms(), '/api/room': lambda: viewer.state(q.get('id')), '/api/views': lambda: dict(views=viewer.views(q.get('id'))),
                       '/api/selection': lambda: viewer.read('selection.json', {}), '/api/render': lambda: viewer.job()}
                post = {'/api/selection': viewer.select, '/api/views': viewer.save_view, '/api/render': viewer.render}
                if self.command == 'GET' and path in PAGE:
                    return self.file(os.path.join(HOME, PAGE[path]))
                if self.command == 'GET' and path in get:
                    viewer.asked = time.time()
                    return self.json(get[path]())
                if self.command == 'GET' and path == '/model.glb':
                    found = viewer.built(viewer.find(q.get('id')))[0]
                    if not found:
                        raise Refused(404, 'The model is not written yet.')
                    return self.file(found)
                if self.command == 'GET' and path == '/picture.png':
                    return self.file(viewer.picture(q.get('id')))
                if self.command == 'POST' and path in post:
                    return self.json(post[path](self.body()))
                raise Refused(404 if self.command in ('GET', 'POST') else 405, 'Not found.')
            except Refused as e:
                if e.status != 404:
                    log.warning('VIEWER refused %s %s: %s (Host %s, Origin %s)', self.command, path[:60], e, str(self.headers.get('Host'))[:60], str(self.headers.get('Origin'))[:60])
                self.close_connection = True
                self.json(dict(message=str(e)), e.status)
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception:
                log.exception('VIEWER %s %s failed', self.command, path[:60])
                self.close_connection = True
                self.json(dict(message='Something went wrong, the log on the computer says why.'), 500)

        do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_OPTIONS = do_PATCH = handle_any

        def log_message(self, *args):
            pass

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads, slots = True, threading.BoundedSemaphore(24)

        def process_request(self, request, address):
            if not self.slots.acquire(timeout=2):
                return self.shutdown_request(request)
            super().process_request(request, address)

        def process_request_thread(self, request, address):
            try:
                super().process_request_thread(request, address)
            finally:
                self.slots.release()

        def handle_error(self, request, address):
            pass

    return Server(('127.0.0.1', port), Handler)
