#!/usr/bin/env python3
"""Writes what the local server knows of rooms, views and pictures of the 3D viewer into the folder of the user.   python3 write_rooms.py home

home: the folder with models/. Run write_page.py, write_scene.py, write_rooms.py and write_server.py, then
open_viewer.py, which checks and starts it all.
"""
# Complete by itself: run it from anywhere, unchanged.
import os
import sys

FILES = {}

FILES['rooms.py'] = r'''"""The models, the selection, the saved views and the pictures of the 3D viewer. server.py gives them to the page. Only the standard library.

home/models/<name>/room.glb     what is shown, and renders/ beside it
home/viewer/state/              selection.json, views.json, request.json and request.png (the view for a picture made in the chat)
"""
import base64
import json
import logging
import math
import os
import re
import secrets
import shutil
import struct
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_PNG, MAX_VIEWS, MAX_NAMES = 8000000, 100, 5000
LIMIT = 1800            # seconds for one picture
FRAMES = {'4:3': (1600, 1200), '16:9': (1920, 1080), '3:4': (1200, 1600)}
LIGHTS = ('day', 'evening', 'night')
log = logging.getLogger('viewer')


class Refused(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


def is_number(v, low, high):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high


def vector(v, limit=1000):
    return isinstance(v, list) and len(v) == 3 and all(is_number(a, -limit, limit) for a in v)


def names(v):
    if not isinstance(v, list) or len(v) > MAX_NAMES or not all(isinstance(n, str) and len(n) <= 200 for n in v):
        raise Refused(400, 'The list of names is not valid.')
    return v


def loads(text):
    def no(x):
        raise ValueError(x + ' is not allowed')
    return json.loads(text, parse_constant=no)


# --- the camera of the page ---

def check_view(v):
    """The camera as the page sends it, only with the known keys."""
    if not isinstance(v, dict) or not all(vector(v.get(k)) for k in ('eye', 'target', 'up')):
        raise Refused(400, 'The camera is not valid: eye, target and up.')
    if math.dist(v['eye'], v['target']) < 1e-4 or v.get('aspect') not in FRAMES or v.get('projection') not in ('perspective', 'orthographic') or v.get('mode') not in ('orbit', 'top', 'walk'):
        raise Refused(400, 'The camera is not valid: direction, aspect, projection or mode.')
    if not is_number(v.get('lens_mm'), 5, 300) or not is_number(v.get('shift'), -20, 20) or not is_number(v.get('ortho_width'), 0.01, 1000):
        raise Refused(400, 'The camera is not valid: lens, shift or width.')
    v = dict(v, hidden=names(v.get('hidden')), hidden_ids=names(v.get('hidden_ids', [])))
    return {k: v[k] for k in ('eye', 'target', 'up', 'aspect', 'projection', 'mode', 'lens_mm', 'shift', 'ortho_width', 'hidden', 'hidden_ids')}


def camera_of(view):
    """Size, focal length and centre in pixels, position and axes. "across": metres, for a view without perspective."""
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
    flat = view['projection'] == 'orthographic'         # the page thinks of a film 36 mm wide
    return dict(width=w, height=h, f=view['lens_mm'] / 36 * w, cx=w / 2, cy=h / 2 * (1 + (0 if flat else view['shift'])), position=view['eye'],
                right=right, up=cross(right, forward), forward=forward, across=view['ortho_width'] if flat else None)


def png_size(data):
    return struct.unpack('>II', data[16:24]) if data[:8] == b'\x89PNG\r\n\x1a\n' and data[12:16] == b'IHDR' and len(data) > 60 else None


class Viewer:
    def __init__(self, home):
        self.home, self.state_folder = home, os.path.join(home, 'viewer', 'state')
        os.makedirs(self.state_folder, mode=0o700, exist_ok=True)
        self.lock, self.job, self.process, self.picture_path = threading.RLock(), None, None, None

    # --- models ---

    def models(self):
        """{name: path of its GLB}"""
        base = os.path.join(self.home, 'models')
        found = {n: os.path.join(base, n, 'room.glb') for n in sorted(os.listdir(base))} if os.path.isdir(base) else {}
        return {n: f for n, f in found.items() if os.path.isfile(f) and not os.path.islink(f) and not os.path.islink(os.path.dirname(f)) and n.isprintable() and len(n) <= 100}

    def find(self, i):
        path = self.models().get(i) if isinstance(i, str) else None
        if not path:
            raise Refused(404, 'There is no such room any more.')
        return path

    def room(self, i):
        """What the page asks every two seconds. Another version: the page loads the model again."""
        f = os.stat(self.find(i))
        return dict(id=i, title=i, version='%d-%d' % (f.st_mtime_ns, f.st_size), state='ready', message='')

    # --- what the page and the chat share ---

    def read(self, name):
        try:
            with open(os.path.join(self.state_folder, name), encoding='utf-8') as f:
                d = loads(f.read())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def keep(self, name, data):
        path = os.path.join(self.state_folder, name)
        with open(path + '.new', 'wb') as f:
            f.write(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, indent=1).encode())
        os.replace(path + '.new', path)

    def select(self, d):
        self.find(d.get('room'))
        found, clean = d.get('objects'), []
        if not isinstance(found, list) or len(found) > MAX_NAMES:
            raise Refused(400, 'The selection is not valid.')
        for o in found:
            if not isinstance(o, dict) or not all(isinstance(o.get(k), str) and len(o[k]) <= 200 for k in ('name', 'id')) or not vector(o.get('size'), 10000) or not vector(o.get('center'), 10000):
                raise Refused(400, 'The selection is not valid.')
            clean.append({k: o[k] for k in ('name', 'id', 'size', 'center')})
        with self.lock:
            self.keep('selection.json', dict(room=d['room'], objects=clean, time=time.strftime('%Y-%m-%d %H:%M:%S')))
        log.info('selection in "%s": %s', d['room'], ', '.join(o['id'] or o['name'] for o in clean)[:300] or 'nothing')
        return dict(count=len(clean))

    def save_view(self, d):
        """{"room", "name", "view"}; without a view the saved one is deleted."""
        self.find(d.get('room'))
        name = d.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 60 or not name.isprintable():
            raise Refused(400, 'The name of the view is not valid.')
        with self.lock:
            every = self.read('views.json')
            mine = every.setdefault(d['room'], {})
            if d.get('view') is None:
                mine.pop(name, None)
            elif name not in mine and len(mine) >= MAX_VIEWS:
                raise Refused(409, 'There are %d saved views already, delete some first.' % MAX_VIEWS)
            else:
                s = d.get('state') if isinstance(d.get('state'), dict) else {}
                s = {k: v for k, v in s.items() if k in ('eye', 'target', 'up') and vector(v) or k in ('yaw', 'pitch') and is_number(v, -1000, 1000) or k == 'vertical' and isinstance(v, bool)}
                mine[name] = dict(check_view(d['view']), state=s)
            self.keep('views.json', every)
        return dict(views=mine)

    # --- pictures ---

    def render(self, d):
        glb, kind, view, light = self.find(d.get('room')), d.get('kind'), check_view(d.get('view')), d.get('light', 'day')
        if kind not in ('image', 'blender') or light not in LIGHTS:
            raise Refused(400, 'Unknown kind of picture or light.')
        camera = camera_of(view)
        if kind == 'blender':
            return self.start_blender(d['room'], glb, view, camera, light)
        try:
            png = base64.b64decode(d.get('png', ''), validate=True)
        except (ValueError, TypeError):
            png = b''
        size = png_size(png)
        if not size or len(png) > MAX_PNG or not all(64 <= v <= 4096 for v in size):
            raise Refused(400, 'The picture of the view is not valid.')
        text = '\n'.join(['Time of day: ' + light, 'In the model and not hidden: ' + (', '.join(json.dumps(n, ensure_ascii=False) for n in names(d.get('visible'))) or 'nothing')])
        with self.lock:
            self.keep('request.png', png)
            self.keep('request.json', dict(room=d['room'], time=time.strftime('%Y-%m-%d %H:%M:%S'), light=light, text=text, view=view, picture=os.path.join(self.state_folder, 'request.png')))
        log.info('view of "%s" for a picture in the chat: %d x %d, %d KB, light %s', d['room'], *size, len(png) // 1024, light)
        return dict(message='The view is saved. Now write “render” in the chat, with your wishes if you have any.')

    def start_blender(self, room, glb, view, camera, light):
        inside = 'Blender.app/Contents/MacOS/Blender'
        blender = next((p for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + inside, os.path.expanduser('~/Applications/' + inside)) if p and os.path.exists(p)), None)
        if not blender:
            raise Refused(409, 'Blender was not found on this computer. Ask for it in the chat.')
        with self.lock:
            if self.job and self.job['state'] == 'running':
                raise Refused(409, 'Blender is still busy with the last picture.')
            folder = os.path.join(os.path.dirname(glb), 'renders')
            os.makedirs(folder, exist_ok=True)
            out = os.path.join(folder, time.strftime('%Y%m%d_%H%M%S') + '.png')
            order = dict(glb=glb, output=out, camera=camera, light=light, hidden=view['hidden'], hidden_ids=view['hidden_ids'], samples=96, gpu=True)
            self.job = dict(id=secrets.token_hex(8), state='running', progress=0.0, room=room, message='Blender is rendering…')
            threading.Thread(target=self.run_blender, args=(self.job, blender, order), daemon=True).start()
        return dict(job=self.job['id'], message=self.job['message'])

    def run_blender(self, job, blender, order):
        started, path, state, text = time.time(), os.path.join(self.state_folder, 'render.json'), 'error', 'Blender failed, viewer/viewer.log says why.'
        try:
            for gpu in (True, False):
                self.keep('render.json', dict(order, gpu=gpu))
                log.info('RENDER %s of "%s" with %s, %s, light %s, %d things hidden', os.path.basename(order['output']), job['room'], blender, 'graphics card if there is one' if gpu else 'processor', order['light'], len(order['hidden']))
                p = self.process = subprocess.Popen([blender, '-b', '--factory-startup', '-noaudio', '--python-exit-code', '3', '-P', os.path.join(HERE, 'render_view.py'), '--', path],
                                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
                timer, tail, device = threading.Timer(LIMIT, p.kill), [], None
                timer.start()
                for line in p.stdout:
                    m = re.match(r'RV_PROGRESS ([\d.]+)', line)
                    if m:
                        job['progress'] = float(m.group(1))
                        continue
                    if line.startswith('RV_DEVICE '):
                        device = line.split()[1]
                        log.info('RENDER on %s', line[10:].strip())
                    tail = (tail + [line.rstrip()])[-40:]
                code = p.wait()
                timer.cancel()
                if code == 0 and os.path.exists(order['output']):
                    self.picture_path = (job['id'], order['output'])
                    state, text = 'done', 'Saved in the folder of the room: renders/' + os.path.basename(order['output'])
                    break
                log.error('RENDER Blender ended with %s after %.0f s:\n  %s', code, time.time() - started, '\n  '.join(tail))
                if device in (None, 'CPU') or code < 0:          # the graphics card is not to blame
                    break
        except Exception:
            log.exception('RENDER failed')
        finally:
            job.update(state=state, message=text, progress=1.0 if state == 'done' else job['progress'])
            log.info('RENDER %s after %.0f s', state, time.time() - started)

    def picture(self, i):
        if not self.picture_path or self.picture_path[0] != i or not os.path.isfile(self.picture_path[1]):
            raise Refused(404, 'There is no such picture any more.')
        return self.picture_path[1]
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
