"""Photos of a new room on their way: upload from the phone, one separate run of the model, result into the room, deletion.

The model works in its own directory, which contains only the photos. It writes result.json; photos.py checks and uses it.
"""
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time

import photos
from objects import loads, write_atomic

HERE = os.path.dirname(os.path.abspath(__file__))
OPEN_SECONDS, TIMEOUT, MAX_TURNS, MAX_RESULT = 900, 900, 60, 200000
log = logging.getLogger('bridge')


class Scans:
    def __init__(self, bridge, folder, model):
        self.bridge, self.folder, self.model, self.prompt = bridge, folder, model, model.system_prompt
        self.job, self.opened, self.photos, self.count, self.keep, self.thread = None, 0.0, {}, 0, False, None
        self.clean()

    def clean(self):
        """Nothing of an earlier or broken run stays on the disk."""
        if os.path.isdir(self.folder):
            for name in os.listdir(self.folder):
                path = os.path.join(self.folder, name)
                shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)
        os.makedirs(self.folder, mode=0o700, exist_ok=True)

    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def receiving(self):
        """Big requests are read only while the phone has announced photos."""
        return bool(self.job and self.job['state'] == 'receiving' and time.time() - self.opened < OPEN_SECONDS)

    def file(self, i):
        return os.path.join(self.folder, 'photo_%02d.jpg' % i)

    # --- requests of the phone, called with the lock of the bridge ---

    def begin(self, space, count, keep, agreed):
        """Returns (id, None) or (None, error). `agreed`: name of the assistant for which the user has allowed the photos."""
        if agreed != self.model.name:
            log.warning('SCAN "%s" refused: the user agreed to send photos to "%s", but %s is in use', space.id, str(agreed)[:40], self.model.name)
            return None, 'The computer now works with %s (%s). Please decide again whether the photos may go there.' % (self.model.name, self.model.company)
        if self.running():
            return None, '%s is still looking at the photos of another scan.' % self.model.name
        self.clean()
        self.job = dict(id=secrets.token_hex(8), room=space.id, state='receiving', text='Receiving the photos')
        self.opened, self.photos, self.count, self.keep = time.time(), {}, count, keep
        timer = threading.Timer(OPEN_SECONDS, self.expire, (self.job,))
        timer.daemon = True
        timer.start()
        log.info('SCAN "%s": %d photos announced, %s', space.id, count, 'they will be kept' if keep else 'they are deleted afterwards')
        return self.job['id'], None

    def expire(self, job):
        """The phone has not sent everything: the photos that did arrive are deleted."""
        with self.bridge.lock:
            if job is self.job and job['state'] == 'receiving':
                self.clean()
                job.update(state='error', text='Not all photos have arrived.')
                log.warning('SCAN "%s": only %d of %d photos have arrived in time, they were deleted', job['room'], len(self.photos), self.count)
                self.photos = {}

    def add(self, d):
        if not self.receiving() or d.get('scan') != self.job['id'] or d.get('room') != self.job['room']:
            return 'No photos are expected.'
        i = d.get('index')
        if not isinstance(i, int) or isinstance(i, bool) or not 1 <= i <= self.count:
            raise ValueError('bad index')
        photo, jpeg = photos.parse(d)
        with open(self.file(i), 'wb') as f:
            f.write(jpeg)
        self.photos[i] = photo
        log.info('SCAN photo %d of %d: %d x %d, %d KB, exposure %.4f s, at %s', i, self.count, photo.width, photo.height, len(jpeg) // 1024, photo.d['exposure'], [round(v, 2) for v in photo.position])
        return None

    def finish(self, d):
        if not self.receiving() or d.get('scan') != self.job['id']:
            return 'No photos are expected.'
        if len(self.photos) != self.count:
            return '%d of %d photos have arrived.' % (len(self.photos), self.count)
        space = self.bridge.spaces.get(self.job['room'])
        if not space:
            return 'The room is gone.'
        self.job.update(state='running', text='%s is looking at the photos' % self.model.name)
        self.thread = threading.Thread(target=self.work, args=(self.job, space, [self.photos[i] for i in range(1, self.count + 1)]), daemon=True)
        self.thread.start()
        return None

    # --- the run ---

    def written(self):
        """What the last attempt has left, for the next one."""
        path = os.path.join(self.folder, 'result.json')
        if os.path.islink(path) or not os.path.isfile(path):
            return '(nothing)'
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read(MAX_RESULT)

    def read(self, room, objects):
        path = os.path.join(self.folder, 'result.json')
        try:
            if os.path.islink(path) or os.path.getsize(path) > MAX_RESULT:
                return None, ['result.json is too big']
            with open(path, encoding='utf-8') as f:
                d = loads(f.read())
        except FileNotFoundError:
            return None, ['result.json was not written']
        except (ValueError, OSError, RecursionError) as e:
            return None, ['result.json is not valid JSON: %s' % e]
        return d, photos.result_errors(d, room, objects, self.count)

    def work(self, job, space, pictures):
        started, state, text = time.time(), 'error', 'The photos could not be used, the log on the computer says why. The room keeps the colours measured by the phone.'
        try:
            with self.bridge.lock:
                objects, rev = dict(space.store.objects), space.store.rev
            with open(os.path.join(HERE, 'scan_instructions.md'), encoding='utf-8') as f:
                write_atomic(self.prompt, f.read().replace('{{PHOTOS}}', self.model.photos()).replace('{{WRITING}}', self.model.writing())
                             .replace('{{MATERIALS}}', ', '.join(photos.MATERIALS)).replace('{{FIXTURES}}', ', '.join(photos.FIXTURES)))
            message = first = photos.describe(space.room, objects, pictures)
            log.info('SCAN "%s": %s starts with %d photos, %.1f MB\n%s', space.id, self.model.name, self.count, sum(os.path.getsize(self.file(i)) for i in range(1, self.count + 1)) / 1e6, message)
            for attempt in (1, 2):
                t0 = time.time()
                r = self.model.run(message, None)
                log.info('SCAN %s run %d, %.1f s: %s', self.model.name, attempt, time.time() - t0, r.detail)
                if r.error:
                    text = r.error + ' The room keeps the colours measured by the phone.'
                    return
                d, errors = self.read(space.room, objects)
                if not errors:
                    break
                log.warning('SCAN result.json refused (attempt %d):\n  %s', attempt, '\n  '.join(errors))
                # The run is not saved as a session, because that would keep the photos. The second one starts from the first result.
                message = '%s\n\nYou have written this result.json before:\n%s\n\nIt has errors:\n- %s\nLook again only at the photos you need, and write the corrected complete file.' % (first, self.written(), '\n- '.join(errors))
            else:
                return
            if d.get('light'):
                log.info('SCAN light: %s', ' '.join(d['light'].split()))
            files = [self.file(i) for i in range(1, self.count + 1)]
            looks, changed, fixtures, textures, notes = photos.interpret(d, space.room, objects, pictures, files)
            for n in notes:
                log.info('SCAN %s', n)
            with self.bridge.lock:
                if self.bridge.spaces.get(space.id) is not space:
                    text = 'The room was changed or deleted while %s was looking at the photos.' % self.model.name
                    return
                space.add_textures(textures)
                skipped = space.store.apply_scan(looks, changed, fixtures, rev)
                if skipped:
                    log.info('SCAN not applied, changed meanwhile or not valid: %s', '; '.join(skipped))
                space.outside |= set(changed) | set(fixtures)
            state = 'done'
            text = '%d surfaces and %d objects got their true colours, %d textures, %d fixtures found%s.' % (len(looks), len(changed), len(textures), len(fixtures), ': ' + ', '.join(f['name'] for f in fixtures.values()) if fixtures else '')
            with self.bridge.lock:
                cid = 'scan-' + job['id']
                space.add_entry(cid, 'Photos of the room', source='scan', app=self.model.name)
                space.finish_entry(cid, 'done', text)
        except Exception:
            log.exception('SCAN failed')
        finally:
            self.dispose(space, state)
            job.update(state=state, text=text)
            log.info('SCAN "%s" %s after %.0f s: %s', space.id, state, time.time() - started, text)

    def dispose(self, space, state):
        try:
            if self.keep:
                target = os.path.join(space.path, 'photos', time.strftime('%Y%m%d_%H%M%S'))
                os.makedirs(target, mode=0o700)
                for i, p in self.photos.items():
                    shutil.move(self.file(i), target)
                    write_atomic(os.path.join(target, 'photo_%02d.json' % i), json.dumps(p.d))
                log.info('SCAN photos are kept in %s', target)
            self.clean()
            if not self.keep:
                log.info('SCAN %d photos deleted from this computer', self.count)
        except OSError as e:
            log.error('SCAN THE PHOTOS COULD NOT BE REMOVED from %s: %s', self.folder, e)
        self.photos = {}

    def stop(self):
        self.model.stop()
        if not self.running():
            self.clean()
