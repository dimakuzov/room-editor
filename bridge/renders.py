#!/usr/bin/env python3
"""Runs Blender in the background for a .blend export, an image or a short video of a room.

Used by the bridge, and on its own:  python3 render.py --room my_room --what image
"""
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time

from model import find

HERE = os.path.dirname(os.path.abspath(__file__))
EXTENSION = {'blend': 'blend', 'image': 'png', 'video': 'mp4', 'preview': 'jpg', 'project': 'blend', 'glb': 'glb'}
LIMIT = {'blend': 300, 'image': 1800, 'video': 7200, 'preview': 600, 'project': 300, 'glb': 300}        # seconds
MISSING = 'Blender is not installed on the computer. Run bridge/install_blender.sh, or get it from https://www.blender.org/download and put it into Applications.'
# In the sandbox of Codex and of the ChatGPT app macOS gives programs no graphics card. Blender does not check that and crashes at the start, with a window
# of macOS that says so; no option of Blender avoids it. The variable is set by Codex for everything that runs in its sandbox.
SANDBOX = ('Blender was not started: it crashes in the sandbox of Codex and ChatGPT on a Mac, because there is no graphics card in it. '
           'Run the same command again outside of the sandbox, with the approval of the user. Nothing is wrong with Blender or the room.')
MIN_VERSION = (4, 0)
RECHECK = {True: 600, False: 60}      # seconds until Blender is looked for again, while it is ready and while it is not
TELL = 20           # seconds between two lines in the log about the samples of a picture
KERNELS = 'preparing the graphics card, the first time can take some minutes'
log = logging.getLogger('bridge')


def sandboxed():
    return sys.platform == 'darwin' and os.environ.get('CODEX_SANDBOX') == 'seatbelt'


def model_file(room):
    """The detailed model of a bundled room, from demo_room or LocalRooms next to the bridge."""
    name = room.get('modelFile')
    if not name:
        return None
    demo, local = os.path.join(HERE, '..', 'demo_room'), os.path.join(HERE, '..', 'LocalRooms')
    folders = [demo] + sorted(os.path.join(local, d) for d in (os.listdir(local) if os.path.isdir(local) else []))
    for d in folders:
        try:
            with open(os.path.join(d, 'room.json'), encoding='utf-8') as f:
                same = json.load(f)['name'] == room['name']
        except (OSError, ValueError, KeyError, TypeError):
            continue
        path = os.path.abspath(os.path.join(d, os.path.basename(name)))
        if same and os.path.exists(path):
            return path
    return None


class Renderer:
    def __init__(self, folder, command=None):
        """folder: name of the folder within the room."""
        self.folder, self.fast_video = folder, True      # False renders videos with Cycles, for computers without a GPU
        self.given, self.command = command, command
        self.told = lambda job: None            # called when a picture or video for the gallery is finished
        self.problem, self.checked, self.checking = 'Blender is still being looked for.', None, None     # the last result of check()
        self.lock, self.process, self.job, self.files, self.thread, self.stopped = threading.Lock(), None, None, {}, None, False

    @staticmethod
    def search():
        return find('blender', ['/Applications/Blender.app/Contents/MacOS/Blender', os.path.expanduser('~/Applications/Blender.app/Contents/MacOS/Blender')])

    def check(self):
        """A text for the user when Blender cannot be used, otherwise None. Can take seconds, the result is kept for status()."""
        problem = self._check()
        if self.checked is None or problem != self.problem:
            log.info('%s', 'Rendering is off, the app hides its Render button. ' + problem if problem else 'OK: Blender ' + self.command)
        self.problem, self.checked = problem, time.monotonic()
        return problem

    def status(self):
        """For every sync: the kept result at once, renewed in the background now and then."""
        if (self.checked is None or time.monotonic() - self.checked > RECHECK[self.problem is None]) and not (self.checking and self.checking.is_alive()):
            self.checking = threading.Thread(target=self.check, daemon=True)
            self.checking.start()
        return dict(ready=self.checked is not None and self.problem is None, reason=self.problem)

    def _check(self):
        if sandboxed():
            return SANDBOX
        if not self.given and not (self.command and os.access(self.command, os.X_OK)):
            self.command = self.search()
        if not self.command:
            return MISSING
        try:
            out = subprocess.run([self.command, '--version'], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError) as e:
            return 'Blender does not start (%s).' % e
        v = re.search(r'Blender (\d+)\.(\d+)', out)
        if not v or tuple(map(int, v.groups())) < MIN_VERSION:
            return 'Blender %s is too old, %d.%d or newer is needed.' % ('.'.join(v.groups()) if v else '?', *MIN_VERSION)
        return None

    def start(self, space, what, view=None, samples=96, frames=120, checked=False, light='day'):
        """Returns an error text or None. space: rooms.RoomSpace. checked: do not ask Blender for its version again, which takes a while."""
        with self.lock:
            if self.job and self.job['state'] == 'running':
                return 'Blender is still busy with the last request.'
            problem = None if checked and not sandboxed() else self.check()
            if problem:
                log.warning('render refused: %s', problem)
                return problem
            folder = os.path.join(space.path, self.folder)
            os.makedirs(folder, mode=0o700, exist_ok=True)
            base = os.path.join(folder, time.strftime('%Y%m%d_%H%M%S') + '_' + secrets.token_hex(2))
            output = '%s.%s' % (base, EXTENSION[what])
            job = dict(space.glb_order(), by='Blender', light=light, gpu=True) if hasattr(space, 'glb_order') else self.room_order(space, light)
            job.update(what=what, view=view, samples=samples, frames=frames, fast=self.fast_video, blend=base + '.blend', output=output)
            self._write(base, job)
            self.stopped = False
            self.job = dict(id=secrets.token_hex(8), room=space.id, what=what, state='running', progress=0.0, text='starting Blender', name=os.path.basename(output), size=0, by='Blender')
            self.thread = threading.Thread(target=self._run, args=(self.job, base, output, job), daemon=True)
            self.thread.start()
            log.info('RENDER %s of "%s": %d objects, base %s, view %s, light %s, %d views outside', what, space.id, len(job.get('objects', ())), job.get('model') or job.get('glb') or 'from the room data', json.dumps(view)[:1500], light, len(job.get('views', ())))
            return None

    @staticmethod
    def room_order(space, light):
        """Everything that blender_scene.py needs to build a room."""
        store, data, views = space.store, space.data, os.path.join(space.path, 'views')
        return dict(room=data, model=model_file(data), by='Blender', light=light, views={w['id']: os.path.join(views, w['id'] + '.jpg') for w in data['windows'] if os.path.exists(os.path.join(views, w['id'] + '.jpg'))},
                    objects=list(store.objects.values()), surfaces={**store.looks, **store.surfaces}, textures=os.path.join(space.path, 'textures'), trims={k: v['faces'] for k, v in store._all('trim').items()},
                    doors=store._all('door'), passages=[d['id'] for d in data['doors'] if d.get('open')], gpu=True)

    @staticmethod
    def _write(base, order):
        with open(base + '.json', 'w', encoding='utf-8') as f:
            json.dump(order, f)

    def arguments(self, base):
        return [self.command, '-b', '--factory-startup', '-noaudio', '--python-exit-code', '3', '-P', os.path.join(HERE, 'blender_scene.py'), '--', base + '.json']

    def _run(self, job, base, output, order):
        started, state, text = time.time(), 'error', 'Blender failed, the log on the computer says why.'
        try:
            while True:
                code, device, tail = self._blender(job, base, order)
                if code == 0 and os.path.exists(output):
                    state, text = 'done', 'Saved on the computer: ' + output.replace(os.path.expanduser('~'), '~')
                    job['size'] = os.path.getsize(output)
                    self.files[job['id']] = output
                    break
                log.error('Blender ended with %s after %.0f s:\n  %s', code, time.time() - started, '\n  '.join(tail))
                if self.stopped or code in (-signal.SIGKILL, -signal.SIGTERM):
                    text = 'The render was stopped or took too long.'
                    break
                order = self._other_way(order, device)
                if not order:
                    break
                self._write(base, order)
                job.update(progress=0.0, text='trying again without the graphics card' if not order['gpu'] else 'trying again in another way')
        except Exception:
            log.exception('render failed')
        finally:
            job.update(state=state, text=text, progress=1.0 if state == 'done' else job['progress'])
            if state == 'done' and job['what'] in ('image', 'video'):
                self.told(job)
            log.info('%s %s after %.0f s: %s', 'ROOM.BLEND' if job['what'] == 'project' else 'RENDER', state, time.time() - started, text)

    @staticmethod
    def _other_way(order, device):
        """What to try after a failure. None if the graphics card is not to blame: Blender did not get as far as rendering, or frames were already done."""
        if not device or device['device'] == 'CPU' or device.get('done'):
            return None
        if device['engine'] != 'CYCLES':
            log.warning('RENDER Eevee failed before the first frame, trying again with Cycles. That takes much longer.')
            return dict(order, fast=False, samples=min(order['samples'], 24))
        log.warning('RENDER the graphics card (%s) failed, trying again on the CPU. That takes much longer.', device['device'])
        return dict(order, gpu=False)

    def _blender(self, job, base, order):
        """One run of Blender: (exit code, what it said about the device, last lines)."""
        env = {k: os.environ[k] for k in ('HOME', 'USER', 'TMPDIR', 'LANG', 'PATH', 'DISPLAY') if k in os.environ}
        p = self.process = subprocess.Popen(self.arguments(base), env=dict(env, PYTHONDONTWRITEBYTECODE='1'), cwd=os.path.dirname(base), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True)
        if self.stopped:            # stop() came just before
            self.stop()
        timer = threading.Timer(LIMIT[job['what']], self.stop)
        timer.start()
        tail, device, since, told = [], None, time.time(), time.time()
        try:
            for line in p.stdout:
                m = re.match(r'RV_PROGRESS ([\d.]+) (.*)', line)
                s = re.search(r'Sample (\d+)/(\d+)|^RV_SAMPLE (\d+)/(\d+)', line)
                if not s:
                    tail = (tail + [line.rstrip()])[-40:]
                if m:
                    job['progress'], job['text'] = float(m.group(1)), m.group(2)
                    if device and job['what'] == 'video':
                        device['done'] = True
                    if job['what'] != 'project' and (job['what'] != 'video' or int(job['progress'] * 100) % 10 == 0):
                        log.info('render: %d %% %s', job['progress'] * 100, job['text'])
                elif s and job['what'] in ('image', 'preview'):
                    n, of = [int(v) for v in s.groups() if v]
                    job['progress'], job['text'] = 0.08 + 0.9 * min(1, n / max(1, of)), 'rendering'
                    if time.time() - told >= TELL:
                        told = time.time()
                        log.info('render: sample %d of %d after %.0f s', n, of, told - since)
                elif line.startswith('RV_DEVICE '):
                    device, since = json.loads(line[10:]), time.time()
                    told = since
                    log.info('RENDER %s with %s on %s%s, %d x %d, %s%s', job['what'], device['engine'], 'the CPU' if device['device'] == 'CPU' else 'the graphics card, ' + device['device'],
                             ' (%s)' % ', '.join(device['names']) if device['names'] else '', *device['size'], 'at most %d samples' % device['samples'] if device['samples'] else 'samples as Eevee has them',
                             ', %d frames' % device['frames'] if device['frames'] > 1 else '')
                elif line.startswith('RV_KERNELS') and device and device['device'] != 'CPU' and job['text'] != KERNELS:
                    job['text'] = KERNELS
                    log.info('render: %s', KERNELS)
            code = p.wait()
        finally:
            timer.cancel()
        if device:
            log.info('RENDER time without building the scene: %.0f s on %s, exit code %s', time.time() - since, device['device'], code)
        return code, device, tail

    def stop(self):
        self.stopped = True
        if self.process and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)


class Projects:
    """Keeps rooms/<room>/room.blend up to date: the empty room and every thing as its own collection. objects.json is the source;
    the file is built again some time after the last change, only when nothing else is going on, and never in the way of a command."""
    BUILD = 1           # higher after a change of blender_scene.py that should reach existing files
    QUIET, EVERY = 20, 5

    def __init__(self, bridge, clock=time.monotonic):
        self.bridge, self.renderer, self.clock = bridge, Renderer('build'), clock
        self.waiting, self.failed, self.current, self.told = {}, {}, None, None

    def run(self):
        while True:
            time.sleep(self.EVERY)
            try:
                self.step()
            except Exception:
                log.exception('ROOM.BLEND failed')
                time.sleep(60)

    def key(self, space):
        return '%d %s %s' % (self.BUILD, space.meta.get('version'), space.revision)

    @staticmethod
    def record(space):
        """What was built last: {key, size, time}."""
        try:
            with open(os.path.join(space.path, 'build.json'), encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def step(self):
        """One look at all rooms; starts at most one build."""
        if self.current:
            if self.renderer.thread.is_alive():
                return
            self.finish()
        b, now = self.bridge, self.clock()
        with b.lock:
            due = []
            for s in b.spaces.values():
                key = self.key(s)
                if self.record(s).get('key') == key and os.path.exists(os.path.join(s.path, 'room.blend')) or self.failed.get(s.id) == key:
                    self.waiting.pop(s.id, None)
                elif self.waiting.get(s.id, (None,))[0] != key:
                    self.waiting[s.id] = (key, now)
                elif now - self.waiting[s.id][1] >= self.QUIET:
                    due.append(s)
        if not due:
            return
        blender = b.renderer            # one check for both
        state = blender.status()
        if not state['ready']:
            if blender.checked is not None and self.told != state['reason']:
                self.told = state['reason']
                log.info('ROOM.BLEND of %s is not up to date: %s objects.json has everything.', ', '.join(s.id for s in due), state['reason'])
            return
        self.told = None
        with b.lock:
            s = due[0]
            busy = b.busy_room or b.scans.running() or any(r.job and r.job['state'] == 'running' for r in (b.renderer, b.previews, b.viewer.renderer))
            if busy or b.spaces.get(s.id) is not s:
                return
            key = self.key(s)
            self.renderer.command = blender.command
            if self.renderer.start(s, 'project', checked=True) is None:
                self.current = (s, key)

    def finish(self):
        (s, key), job = self.current, self.renderer.job
        self.current = None
        target, made = os.path.join(s.path, 'room.blend'), self.renderer.files.pop(job['id'], None)
        with self.bridge.lock:
            if self.bridge.spaces.get(s.id) is not s:
                return                      # deleted or sent again meanwhile
            if job['state'] != 'done' or not made:
                self.failed[s.id] = key     # tried again after the next change
                log.error('ROOM.BLEND of "%s" could not be built, the last one stays. It is tried again after the next change.', s.id)
                return
            old = self.record(s)
            if os.path.exists(target):
                f = os.stat(target)
                if [f.st_size, f.st_mtime_ns] != [old.get('size'), old.get('time')]:
                    kept = os.path.join(s.path, 'room_edited_%s.blend' % time.strftime('%Y%m%d_%H%M%S'))
                    os.replace(target, kept)
                    log.info('ROOM.BLEND of "%s" was changed by somebody else, for example in Blender. That version is kept as %s', s.id, os.path.basename(kept))
            os.replace(made, target)
            f = os.stat(target)
            with open(os.path.join(s.path, 'build.json'), 'w', encoding='utf-8') as g:
                json.dump(dict(key=key, size=f.st_size, time=f.st_mtime_ns), g)
            shutil.rmtree(os.path.join(s.path, 'build'), True)
            self.waiting.pop(s.id, None)
            log.info('ROOM.BLEND of "%s" is up to date with revision %s: %d things, %d KB', s.id, key.split('.')[-1], len(s.store.objects), f.st_size // 1024)
