"""How service.py talks to the running bridge: small files in data/control, readable only for this user. No port, so nothing on
the network can reach it, and it also works from the sandbox of an assistant that may write into the project only.

    ask-<id>.json      {"what": name of the command, ...}      written by service.py
    answer-<id>.json   what the command returns                written by the bridge
"""
import json
import logging
import os
import re
import secrets
import threading
import time

from objects import loads, write_atomic
from storage import folder

TICK, OLD = 0.3, 30             # seconds between looks at the folder; an older question is not answered any more
log = logging.getLogger('bridge')


def place(data):
    return os.path.join(data, 'control')


def ask(data, what, wait=5.0, **more):
    """The answer of the running bridge, None when no bridge answers."""
    if not os.path.isdir(place(data)):
        return None
    i = secrets.token_hex(8)
    question, answer = (os.path.join(place(data), '%s-%s.json' % (k, i)) for k in ('ask', 'answer'))
    write_atomic(question, json.dumps(dict(more, what=what)))
    end = time.monotonic() + wait
    try:
        while time.monotonic() < end:
            if os.path.exists(answer):
                with open(answer, encoding='utf-8') as f:
                    return loads(f.read())
            time.sleep(0.1)
        return None
    finally:
        for p in (question, answer):
            if os.path.exists(p):
                os.remove(p)


class Control:
    """`commands`: name -> function(question) -> dict. They must return soon."""

    def __init__(self, data, commands):
        self.folder, self.commands, self.stopped = folder(place(data)), commands, threading.Event()
        for n in os.listdir(self.folder):               # of a bridge that was ended in the middle
            os.remove(os.path.join(self.folder, n))
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self.stopped.wait(TICK):
            try:
                for n in sorted(os.listdir(self.folder)):
                    m = re.fullmatch(r'ask-([0-9a-f]{16})\.json', n)
                    if m:
                        self.answer(m.group(1), os.path.join(self.folder, n))
            except OSError as e:
                log.warning('CONTROL the folder %s cannot be used: %s', self.folder, e)
                self.stopped.wait(30)

    def answer(self, i, path):
        try:
            if time.time() - os.path.getmtime(path) > OLD:
                return os.remove(path)
            with open(path, encoding='utf-8') as f:
                d = loads(f.read())
            os.remove(path)
        except FileNotFoundError:
            return                      # nobody waits any more
        except ValueError as e:
            log.warning('CONTROL unreadable question: %s', e)
            return os.remove(path)
        what = d.get('what') if isinstance(d, dict) else None
        try:
            r = self.commands[what](d) if what in self.commands else dict(error='This bridge does not know the command, restart it.')
        except Exception as e:
            log.exception('CONTROL "%s" failed', what)
            r = dict(error='That failed (%s), the log has more.' % type(e).__name__)
        if what != 'status':
            log.info('CONTROL %s%s', what, ': ' + r['error'] if r.get('error') else '')
        write_atomic(os.path.join(self.folder, 'answer-%s.json' % i), json.dumps(r))

    def stop(self):
        self.stopped.set()
