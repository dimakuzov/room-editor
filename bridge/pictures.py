"""The button Render for ChatGPT: a photorealistic picture of what the phone shows, made by the image generation of the user's plan.

One separate run in work/render. It gets the picture of the screen and a text with measured facts and the names of the
objects and the spoken wishes of the user for this picture, nothing else: no conversation, no photos of the scan, no other file. The rules come from skills/room-photoreal.
"""
import json
import logging
import math
import os
import re
import secrets
import shutil
import threading
import time

import geometry
import photos
from objects import write_atomic

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(HERE, '..', 'skills', 'room-photoreal', 'SKILL.md')
MAX_FRAME, TIMEOUT, USUAL = 1100000, 900, 150          # bytes of the JPEG; seconds; seconds a picture usually takes, for the progress
LIGHTS = ('day', 'evening', 'night')
log = logging.getLogger('bridge')


def section(text, title):
    """What stands in a Markdown file below "## title"."""
    m = re.search(r'^## %s\n(.*?)(?=^## |\Z)' % re.escape(title), text, re.S | re.M)
    if not m:
        raise ValueError('SKILL.md has no part "%s"' % title)
    return m.group(1).strip()


def instructions(writing):
    with open(SKILL, encoding='utf-8') as f:
        skill = f.read()
    with open(os.path.join(HERE, 'render_instructions.md'), encoding='utf-8') as f:
        return f.read().replace('{{WRITING}}', writing).replace('{{FREEDOM}}', section(skill, 'Freedom levels')).replace('{{PROMPT}}', section(skill, 'Prompt'))


class Camera:
    """Position, direction, vertical field of view and width / height of the picture on the phone. The phone may be tilted, its roll is not known."""

    def __init__(self, view):
        n = math.sqrt(sum(v * v for v in view['direction']))
        self.position, self.forward = view['position'], [v / n for v in view['direction']]
        r = (-self.forward[2], 0.0, self.forward[0])
        n = math.hypot(r[0], r[2])
        self.right = [v / n for v in r] if n > 1e-6 else [1.0, 0.0, 0.0]
        a, b = self.right, self.forward
        self.up = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
        self.y = math.tan(math.radians(view['fov']) / 2)
        self.x = self.y * view['aspect']

    def project(self, p):
        """(0..1 from the left, 0..1 from the top, metres in front of the camera)"""
        q = [p[k] - self.position[k] for k in range(3)]
        x, y, z = (sum(a * b for a, b in zip(q, v)) for v in (self.right, self.up, self.forward))
        d = max(z, 0.05)
        return (x / d / self.x + 1) / 2, (1 - y / d / self.y) / 2, z


def seen_from(room, objects, camera, open_room=False):
    """What is in the picture, from the foreground to the background: (distance, object, box in thousandths).
    open_room: looked at from outside or with hidden walls, then only other things can be in the way."""
    found = []
    for o in objects:
        (px, py, pz), ax, az = geometry.object_frame(room, o['anchor'])
        lo, hi = geometry.bounds(o['parts'])

        def at(f):
            x, y, z = (lo[k] + (hi[k] - lo[k]) * f[k] for k in range(3))
            return px + ax[0] * x + az[0] * z, py + y, pz + ax[1] * x + az[1] * z
        corners = [camera.project(at((a, b, c))) for a in (0, 1) for b in (0, 1) for c in (0, 1)]
        if max(c[2] for c in corners) < 0.1:
            continue
        box = [min(c[0] for c in corners), min(c[1] for c in corners), max(c[0] for c in corners), max(c[1] for c in corners)]
        box = [min(1, max(0, v)) for v in box]
        if (box[2] - box[0]) * (box[3] - box[1]) < 0.0005:
            continue
        # Free sight to at least one of 27 points inside of it; other things count with their outer dimensions.
        free, near = 0, math.inf
        for f in [(a, b, c) for a in (.1, .5, .9) for b in (.1, .5, .9) for c in (.1, .5, .9)]:
            p = at(f)
            u, v, z = camera.project(p)
            near = min(near, math.dist(p, camera.position))
            if z > 0.05 and 0 <= u <= 1 and 0 <= v <= 1:
                if open_room:
                    start = camera.start(p)
                    d = max(math.dist(p, start), 1e-6)
                    way = [(p[k] - start[k]) / d for k in range(3)]
                    between = [geometry.ray_object(room, x, start, way) for x in objects if x is not o]
                    free += not any(b is not None and b < d - 0.05 for b in between)
                    continue
                hit = geometry.raycast(room, camera.position, [p[k] - camera.position[k] for k in range(3)], objects)
                free += bool(hit and (hit['object'] == o['id'] or hit['object'] is None and hit['distance'] > math.dist(p, camera.position) - 0.05))
        if free:
            found.append((near, o, [round(1000 * v) for v in box]))
    return sorted(found, key=lambda x: x[0])


def describe(space, view, light, wish='', camera=None, objects=None, open_room=False):
    """The message of the run: measured numbers, fixed words, the names that the objects have, and the wishes.
    camera, objects, open_room: from viewer.py, where things can be hidden and the camera can stand outside."""
    room, store = space.room, space.store
    camera = camera or Camera(view)

    def place(o):
        a = o['anchor']
        return 'on wall %s, along %.2f, height %.2f' % (a['wall'], a['along'], a['height']) if a['to'] == 'wall' else 'on the floor at x %.2f, z %.2f, turned by %.0f degrees' % (a['x'], a['z'], a['yaw'])
    objects = list(store.objects.values()) if objects is None else objects
    t = ['Time of day: ' + light]
    if wish:
        t.append('Wishes of the user for this picture, from speech recognition: ' + json.dumps(wish, ensure_ascii=False))
    t += ['', 'In the picture, from the foreground to the background. Boxes are [left, top, right, bottom], 0..1000:']
    visible = seen_from(room, objects, camera, open_room)
    for n, (distance, o, box) in enumerate(visible, 1):
        t.append('%d. %s: %.1f m away, box %s' % (n, json.dumps(o['name'], ensure_ascii=False), distance, box))
    if not visible:
        t.append('no objects')
    words = ['%s with %s' % ('the floor' if k == 'floor' else 'wall ' + k, 'its real covering' if v['pattern'] == 'photo' else v['pattern']) for k, v in {**store.looks, **store.surfaces}.items()]
    kinds = sorted({k for v in store.trims.values() for k in ('cornice', 'baseboard') if v.get(k)})
    t += ['', 'Coverings: ' + (', '.join(words) or 'plain walls and floor'), 'Trims: ' + (', '.join(kinds) or 'none')]
    t += ['', 'The room in metres, x and z on the floor, y up:', 'Camera at (%.2f, %.2f, %.2f), looking along (%.2f, %.2f, %.2f), %.0f degrees high' % (*camera.position, *camera.forward, view['fov']),
          'Height %.2f, outline (x, z): %s' % (room.height, ', '.join('(%.2f, %.2f)' % tuple(p) for p in room.interior))]
    for w in room.mountable:
        for o in w.openings:
            t.append('%s in wall %s, along %.2f..%.2f, height %.2f..%.2f' % (o[0], w.id, *o[1:5]))
    for w in room.mountable:
        t.append('wall %s from (%.2f, %.2f) to (%.2f, %.2f)' % (w.id, *w.a, *w.b))
    for o in objects:
        lo, hi = geometry.bounds(o['parts'])
        t.append('%s: %s, %.2f wide, %.2f high, %.2f deep' % (json.dumps(o['name'], ensure_ascii=False), place(o), *(hi[k] - lo[k] for k in range(3))))
    return '\n'.join(t)


class Painter:
    """Same `job`, `files` and stop() as renders.Renderer."""

    def __init__(self, folder):
        self.folder = folder
        self.lock, self.job, self.files, self.thread, self.model = threading.Lock(), None, {}, None, None
        self.told = lambda job: None            # called when a picture is finished
        self.clean()

    def clean(self):
        """Nothing of an earlier run stays."""
        shutil.rmtree(self.folder, ignore_errors=True)
        os.makedirs(self.folder, mode=0o700, exist_ok=True)

    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, space, model, frame, view, light, wish=''):
        """`frame`: the JPEG from the phone. Returns an error text or None."""
        size = photos.jpeg_size(frame)
        if len(frame) > MAX_FRAME or not size or not all(32 <= v <= 4096 for v in size):
            return 'The picture of the screen cannot be used.'
        with self.lock:
            if self.running():
                return '%s is still busy with the last picture.' % self.job['by']
            self.clean()
            with open(os.path.join(self.folder, 'photo_01.jpg'), 'wb') as f:
                f.write(frame)
            message = describe(space, view, light, wish)
            write_atomic(model.system_prompt, instructions(model.writing()))
            base = time.strftime('%Y%m%d_%H%M%S') + '_' + secrets.token_hex(2)
            self.model, model.timeout = model, TIMEOUT
            self.job = dict(id=secrets.token_hex(8), room=space.id, what='image', state='running', progress=0.0, text='%s is making the picture' % model.name, name=base + '.png', size=0, by=model.name)
            self.thread = threading.Thread(target=self.run, args=(self.job, space, model, message, light), daemon=True)
            self.thread.start()
            log.info('PICTURE of "%s" with %s: screen %d x %d, %d KB, %s\n%s', space.id, model.name, *size, len(frame) // 1024, light, message)

    def run(self, job, space, model, message, light):
        started, state, text = time.time(), 'error', 'The picture could not be made, the log on the computer says why.'
        done = threading.Event()

        def progress():
            while not done.wait(1):
                job['progress'] = 0.95 * (1 - math.exp(-(time.time() - started) / USUAL))
        threading.Thread(target=progress, daemon=True).start()
        try:
            r = model.run(message, None)
            log.info('PICTURE %s, %.0f s: %s', model.name, time.time() - started, r.detail)
            if r.error:
                model.forget()
                text = r.error
                return
            folder = os.path.join(space.path, 'renders')
            os.makedirs(folder, mode=0o700, exist_ok=True)
            target = os.path.join(folder, job['name'])
            if not model.picture(target):
                text = '%s has made no picture: %s' % (model.name, r.text[:300])
                return
            with open(target, 'rb') as f:
                if f.read(8) != b'\x89PNG\r\n\x1a\n':
                    os.remove(target)
                    raise ValueError('the file is no PNG')
            write_atomic(target[:-4] + '.json', json.dumps(dict(by=model.name, light=light)))
            job['size'] = os.path.getsize(target)
            self.files[job['id']] = target
            state, text = 'done', r.text[:300] or 'Done.'
        except Exception:
            log.exception('PICTURE failed')
        finally:
            done.set()
            self.clean()
            job.update(state=state, text=text, progress=1.0 if state == 'done' else job['progress'])
            if state == 'done':
                self.told(job)
            log.info('PICTURE %s after %.0f s, %d KB: %s', state, time.time() - started, job['size'] // 1024, text)

    def stop(self):
        if self.model and self.running():
            self.model.stop()


# --- the pictures, videos and plans of a room that were made so far ---

KINDS = dict(png='image', mp4='video', pdf='plan')
NAME = re.compile(r'(\d{8}_\d{6}_[0-9a-f]{4})\.(%s)' % '|'.join(KINDS))


def gallery(space):
    """Newest first."""
    folder, items = os.path.join(space.path, 'renders'), []
    for name in sorted(os.listdir(folder), reverse=True) if os.path.isdir(folder) else []:
        m = NAME.fullmatch(name)
        path = os.path.join(folder, name)
        if not m or os.path.islink(path):
            continue
        by = 'Blender'
        try:
            with open(os.path.join(folder, m.group(1) + '.json'), encoding='utf-8') as f:
                by = str(json.load(f).get('by', by))[:40]
        except (OSError, ValueError, AttributeError):
            pass
        s = os.stat(path)
        items.append(dict(name=name, what=KINDS[m.group(2)], by=by, size=s.st_size, time=int(s.st_mtime)))
    return items


def file(space, name, small=False):
    """Path of a picture, video or plan, or of a small copy of a picture. None if it does not exist."""
    m = NAME.fullmatch(name) if isinstance(name, str) else None
    path = m and os.path.join(space.path, 'renders', name)
    if not path or not os.path.isfile(path) or os.path.islink(path):
        return None
    if not small or m.group(2) != 'png':
        return path
    copy = os.path.join(space.path, 'renders', 'small', m.group(1) + '.jpg')
    if not os.path.exists(copy):
        os.makedirs(os.path.dirname(copy), mode=0o700, exist_ok=True)
        if not photos.shrink(path, copy, 480):
            return path
    return copy


def discard(space, name):
    """Deletes a picture, video or plan for good, with everything that was made only for it. Returns the names of the files."""
    m, gone = NAME.fullmatch(name) if isinstance(name, str) else None, []
    folder = os.path.join(space.path, 'renders')
    for d in (os.path.join(folder, 'small'), folder) if m else ():
        for n in os.listdir(d) if os.path.isdir(d) else []:
            if n.startswith(m.group(1) + '.'):
                os.remove(os.path.join(d, n))
                gone.append(n)
    return gone
