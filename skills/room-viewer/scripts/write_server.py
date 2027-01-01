#!/usr/bin/env python3
"""Writes the local server and the picture by Blender of the 3D viewer into the folder of the user.   python3 write_server.py home

home: the folder with models/. Run write_page.py, write_scene.py, write_rooms.py and write_server.py, then
open_viewer.py, which checks and starts it all.
"""
# Complete by itself: run it from anywhere, unchanged.
import os
import sys

FILES = {}

FILES['server.py'] = r'''"""The local server of the 3D viewer. open_viewer.py starts it:  python3 server.py home port version

Only the standard library. It shows every model in home/models/<name>/room.glb as it is now; nothing is edited here. It listens on 127.0.0.1
only, answers only under its own address (another website cannot pretend to be it), takes changes only from its own page, and hands out only
the files that it has found in page/ and libraries/ at the start and what it made itself. No path from a request becomes the path of a file.

home/viewer/state/      server.json (address, process), selection.json, views.json, request.json and request.png (the view for a picture made in the chat)
home/viewer/viewer.log  what it did and refused
It ends by itself when no page has asked anything for IDLE seconds.
"""
import base64
import hashlib
import http.server
import json
import logging
import os
import re
import signal
import sys
import threading
import time
import urllib.parse

from rooms import Refused, Viewer, loads

API = 1                 # what the page and a server agree on; higher when one of them no longer fits the other
HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.png': 'image/png', '.glb': 'model/gltf-binary'}
MAX_BODY, IDLE = 12000000, 6 * 3600         # bytes of a request; seconds without a page
log = logging.getLogger('viewer')


def page_files():
    """{path of a request: file}"""
    found = {}
    for part, top in (('page', os.path.join(HERE, 'page')), ('libraries', HERE)):
        for d, _, files in os.walk(os.path.join(HERE, part)):
            for f in (os.path.join(d, n) for n in files if os.path.splitext(n)[1] in ('.html', '.js')):
                if not os.path.islink(f):
                    found['/' + os.path.relpath(f, top).replace(os.sep, '/')] = f
    found['/'] = found.pop('/index.html')
    return found


def policy(page):
    """Content-Security-Policy: only own files, and the one inline script of the page by its hash."""
    inline = ' '.join("'sha256-%s'" % base64.b64encode(hashlib.sha256(m.encode()).digest()).decode() for m in re.findall(r'<script type="importmap">(.*?)</script>', page, re.S))
    return ("default-src 'none'; script-src 'self' %s; style-src 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'self' blob:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % inline)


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
        if origin is not None and origin != 'http://' + host or self.command == 'POST' and origin is None or site not in (None, 'same-origin', 'none') and path != '/':
            raise Refused(403, 'Only the page of the viewer may do that.')          # a link from somewhere else may open the page, nothing more

    def body(self):
        n = self.headers.get('Content-Length', '')
        if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
            raise Refused(415, 'JSON is needed.')
        if not re.fullmatch(r'\d{1,9}', n) or int(n) > MAX_BODY or 'Transfer-Encoding' in self.headers:
            raise Refused(413, 'Too large.')
        try:
            d = loads(self.rfile.read(int(n)).decode('utf-8'))
        except (ValueError, RecursionError):
            d = None
        if not isinstance(d, dict):
            raise Refused(400, 'No valid JSON.')
        return d

    def handle_any(self):
        v, s, (path, _, query) = self.server.viewer, self.server, self.path.partition('?')
        try:
            self.guard(path)
            q = {k: x[0] for k, x in urllib.parse.parse_qs(query, max_num_fields=5).items()}
            get = {'/api/about': lambda: dict(api=API, version=s.version, home=v.home, pid=os.getpid()), '/api/rooms': lambda: dict(rooms=[dict(id=n, title=n, kind='chat') for n in v.models()], now=None),
                   '/api/room': lambda: v.room(q.get('id')), '/api/views': lambda: dict(views=v.read('views.json').get(q.get('id'), {})), '/api/selection': lambda: v.read('selection.json'), '/api/render': lambda: v.job or dict(state='none')}
            post = {'/api/selection': v.select, '/api/views': v.save_view, '/api/render': v.render, '/api/stop': s.stop}
            if self.command == 'GET' and path in s.page:
                s.asked = time.monotonic()
                return self.file(s.page[path])
            if self.command == 'GET' and path in get:
                s.asked = s.asked if path == '/api/about' else time.monotonic()
                return self.json(get[path]())
            if self.command == 'GET' and path in ('/model.glb', '/picture.png'):
                return self.file((v.find if path == '/model.glb' else v.picture)(q.get('id')))
            if self.command == 'POST' and path in post:
                return self.json(post[path](self.body()))
            raise Refused(404 if self.command in ('GET', 'POST') else 405, 'Not found.')
        except Refused as e:
            if e.status != 404:
                log.warning('refused %s %s: %s (Host %s, Origin %s)', self.command, path[:60], e, str(self.headers.get('Host'))[:60], str(self.headers.get('Origin'))[:60])
            self.json(dict(message=str(e)), e.status)
        except (ConnectionError, TimeoutError):
            pass
        except Exception:
            log.exception('%s %s failed', self.command, path[:60])
            self.json(dict(message='Something went wrong, viewer/viewer.log says why.'), 500)
        finally:
            self.close_connection = True

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_OPTIONS = do_PATCH = handle_any

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads, allow_reuse_address = True, os.name != 'nt'

    def __init__(self, viewer, port, version):
        super().__init__(('127.0.0.1', port), Handler)
        self.viewer, self.version, self.page, self.asked = viewer, version, page_files(), time.monotonic()

    def stop(self, _=None):
        threading.Timer(.3, self.shutdown).start()
        return dict(message='The viewer ends.')

    def watch(self):
        while True:
            time.sleep(60)
            v = self.viewer
            if time.monotonic() - self.asked > IDLE and not (v.job and v.job['state'] == 'running') or not os.path.isdir(v.state_folder):
                log.info('END no page has asked anything for %d hours, or the folder is gone', IDLE // 3600)
                return self.stop()

    def handle_error(self, request, address):
        pass


def main():
    home, port, version = os.path.abspath(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname).1s %(message)s', stream=sys.stdout)
    viewer = Viewer(home)
    server = Server(viewer, port, version)
    port = server.server_address[1]

    def end(*_):
        server.stop()
    signal.signal(signal.SIGTERM, end)
    viewer.keep('server.json', dict(url='http://127.0.0.1:%d/' % port, port=port, pid=os.getpid(), version=version))
    log.info('START http://127.0.0.1:%d/ for %s, process %d, Python %s, %d files of the page, %d models', port, home, os.getpid(), sys.version.split()[0], len(server.page), len(viewer.models()))
    threading.Thread(target=server.watch, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    if viewer.process and viewer.process.poll() is None:
        viewer.process.kill()
    if viewer.read('server.json').get('pid') == os.getpid():
        os.remove(os.path.join(viewer.state_folder, 'server.json'))
    log.info('END')


if __name__ == '__main__':
    main()
'''

FILES['render_view.py'] = r'''"""Runs inside Blender for the button Render of the 3D viewer: a picture of a finished model from the camera of the page.

    blender -b --factory-startup -P render_view.py -- render.json          (written by server.py)
Coordinates of the model (x, y up, z) become those of Blender (x, -z, y).
"""
import json
import re
import sys

import bpy
from mathutils import Matrix, Vector

# window: light from the sky, world: from everywhere, lamps: colour of the light under the ceiling
LIGHT = dict(day=dict(sky=(.88, .94, 1), world=.4, lamps=(1, .96, .9)), evening=dict(sky=(1, .6, .35), world=.22, lamps=(1, .88, .72)), night=dict(sky=(.4, .5, .9), world=.05, lamps=(1, .86, .68)))


def progress(value):
    print('RV_PROGRESS %.3f' % value, flush=True)


def to_blender(p):
    return Vector((p[0], -p[2], p[1]))


def choose_device(allowed):
    """Cycles on the graphics card. The factory settings leave it off. Returns the kind of card or 'CPU', and names."""
    try:
        p = bpy.context.preferences.addons['cycles'].preferences
    except KeyError:
        return 'CPU', []
    for backend in ('METAL', 'OPTIX', 'CUDA', 'HIP', 'ONEAPI') if allowed else ():
        try:
            p.compute_device_type = backend         # TypeError: not in this Blender
            p.get_devices()
            cards = [d for d in p.devices if d.type == backend]
        except Exception as e:
            print('device', backend, 'not usable:', str(e)[:160])
            continue
        if cards:
            for d in p.devices:
                d.use = d.type == backend
            return backend, [d.name for d in cards]
    try:
        p.compute_device_type = 'NONE'
    except TypeError:
        pass
    return 'CPU', []


def samples(*a):
    m = re.search(r'Sample (\d+)/(\d+)', a[0]) if a and isinstance(a[0], str) else None
    if m:
        progress(.08 + .9 * int(m.group(1)) / max(1, int(m.group(2))))


def light_up(scene, light):
    points = [o.matrix_world @ Vector(p) for o in scene.objects if o.type == 'MESH' for p in o.bound_box] or [Vector((-2, -2, 0)), Vector((2, 2, 2.6))]
    lo, hi = ([f(p[k] for p in points) for k in range(3)] for f in (min, max))
    world = bpy.data.worlds.new('World')
    scene.world, world.use_nodes = world, True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (*light['sky'], 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = light['world']
    d = bpy.data.lights.new('Ceiling light', 'AREA')
    d.shape, d.size, d.size_y, d.color = 'RECTANGLE', (hi[0] - lo[0]) * .7, (hi[1] - lo[1]) * .7, light['lamps']
    d.energy = 7 * d.size * d.size_y
    lamp = bpy.data.objects.new('Ceiling light', d)
    lamp.location, lamp.visible_camera = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] - .05), False
    scene.collection.objects.link(lamp)


def aim(scene, c):
    """Position, turn, focal length and shifted centre, as the page has them."""
    cam = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    scene.collection.objects.link(cam)
    scene.camera = cam
    x, y, z = (to_blender(c[k]) for k in ('right', 'up', 'forward'))
    cam.matrix_world = Matrix.Translation(to_blender(c['position'])) @ Matrix((x, y, -z)).transposed().to_4x4()
    d, w, h = cam.data, c['width'], c['height']
    d.clip_start, d.sensor_fit, d.sensor_width, d.lens = .03, 'HORIZONTAL', 36, 36 * c['f'] / w
    if c.get('across'):
        d.type, d.ortho_scale = 'ORTHO', c['across']
    d.shift_x, d.shift_y = (w / 2 - c['cx']) / w, (c['cy'] - h / 2) / w
    r = scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100


def main():
    with open(sys.argv[sys.argv.index('--') + 1], encoding='utf-8') as f:
        job = json.load(f)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=job['glb'])
    scene, hidden, ids = bpy.context.scene, set(job['hidden']), set(job['hidden_ids'])
    light_up(scene, LIGHT[job['light']])
    for o in scene.objects:             # Blender changes a name that is there twice, an id stays
        o.hide_render = o.type == 'MESH' and (o['id'] in ids if o.get('id') else o.name in hidden)
    aim(scene, job['camera'])
    scene.view_settings.view_transform = 'Standard'
    scene.render.engine = 'CYCLES'
    c = scene.cycles
    c.samples, c.use_denoising, c.max_bounces = job['samples'], True, 6
    c.use_adaptive_sampling, c.adaptive_threshold, c.adaptive_min_samples = True, .05, 16
    device, cards = choose_device(job['gpu'])
    c.device = 'CPU' if device == 'CPU' else 'GPU'
    if device != 'CPU' and hasattr(c, 'denoising_use_gpu'):
        c.denoising_use_gpu = True
    bpy.app.handlers.render_stats.append(samples)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = job['output']
    print('RV_DEVICE %s %s, Blender %s, %d objects' % (device, ', '.join(cards), bpy.app.version_string, len(scene.objects)), flush=True)
    progress(.08)
    bpy.ops.render.render(write_still=True)
    progress(1)


if __name__ == '__main__':
    main()
'''


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    for name, text in FILES.items():
        path = os.path.join(os.path.abspath(sys.argv[1]), 'viewer', *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.new', 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        os.replace(path + '.new', path)
        print('written: %s, %d bytes' % (path, len(text.encode())))


if __name__ == '__main__':
    main()
