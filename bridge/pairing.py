"""The page with the QR code. It opens by itself in the browser of this computer while no phone is paired, gets a new code in time,
and says when the phone is connected. Nobody has to press anything.

data/control-pages/<name>/page.html stays the same; it loads state.js next to it every two seconds. Both are files that only this user can
read. The code in them works once and for five minutes.
"""
import html
import json
import logging
import os
import subprocess
import sys
import threading
import time

from auth import CODE_SECONDS
from objects import write_atomic
from storage import folder

EARLY, ROUNDS = 20, 3           # a new code this many seconds before the old one ends; codes for another phone while one is paired
log = logging.getLogger('bridge')
PAGE = '''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Room Viewer</title><style>
body{font:20px -apple-system,system-ui,sans-serif;background:#fff;color:#111;margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}
h1{font-size:30px;margin:0 0 8px}p{margin:8px 24px;max-width:36em}#code svg{width:min(60vh,86vw);height:auto;display:block;margin:12px auto}small{color:#666}b{font-size:1.3em;letter-spacing:.08em}
</style></head><body><h1 id="title">Room Viewer</h1><p id="text"></p><div id="code"></div><small id="note"></small><script>
var shown = null, last = Date.now();
function state(s) {
  last = Date.now();
  var old = s.until && Date.now() / 1000 > s.until + 5, key = s.id + old;
  if (key === shown) return;
  shown = key;
  document.getElementById('title').textContent = old ? 'This code has expired' : s.title;
  document.getElementById('text').innerHTML = old ? 'Room Viewer on this computer does not answer. Ask your assistant to start it.' : s.text;
  document.getElementById('code').innerHTML = old ? '' : s.code;
  document.getElementById('note').textContent = old ? '' : s.note;
}
function look() { var e = document.createElement('script'); e.src = 'state.js?' + Date.now(); e.onload = e.onerror = function () { e.remove(); }; document.body.appendChild(e); }
look(); setInterval(look, 2000);
</script></body></html>
'''


def open_page(path):
    """On a Mac the default browser shows it. Elsewhere the path stands in the log."""
    if sys.platform != 'darwin':
        return log.info('PAGE open this file in a browser: %s', path)
    r = subprocess.run(['open', path], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    if r.returncode:
        log.warning('PAGE the browser did not open (%s). The file is %s', (r.stderr or r.stdout).strip()[:200], path)


class Page:
    def __init__(self, data, name, show=open_page):
        self.folder, self.show, self.number = folder(folder(data, 'control-pages'), name), show, 0
        self.path = os.path.join(self.folder, 'page.html')
        write_atomic(self.path, PAGE)

    def set(self, title, text, code='', note='', until=None):
        """`text` and `code` are HTML."""
        self.number += 1
        write_atomic(os.path.join(self.folder, 'state.js'), 'state(%s)' % json.dumps(dict(id='%d-%d' % (time.time(), self.number), title=title, text=text, code=code, note=note, until=until)).replace('<', '\\u003c'))

    def open(self):
        self.show(self.path)


def svg(text):
    import segno
    return segno.make(text, error='l', micro=False).svg_inline(scale=8, border=3, omitsize=True)


class Pairing:
    """Shows codes until a phone is paired. step() is called every second."""

    def __init__(self, bridge, funnel, page, draw=svg, tell=None, clock=time.time):
        self.bridge, self.funnel, self.page, self.draw, self.tell, self.clock = bridge, funnel, page, draw, tell, clock      # tell: for a terminal without a browser
        self.until, self.left, self.count, self.asked, self.address = 0.0, 0, 0, False, None
        self.showing, self.quiet, self.lock = False, False, threading.RLock()        # quiet: a phone was paired since the start, so no page opens by itself

    def missing(self):
        """No phone is paired in the way that is used now. A phone that was paired through Tailscale does not count when the relay is used."""
        return self.bridge.auth.key is None or bool(self.bridge.relay) and not self.bridge.relay.main

    def ask(self):
        """The user wants to connect a phone, also when one is paired already."""
        with self.lock:
            self.begin(ROUNDS)
            return dict(until=int(self.until), path=self.page.path)

    def begin(self, rounds):
        self.asked, self.left, self.count, self.showing = not self.missing(), rounds, self.bridge.paired, True
        self.renew()
        self.page.open()

    def renew(self):
        code = self.bridge.auth.open_pairing()
        self.until, self.address = self.clock() + CODE_SECONDS, self.funnel.url
        text = drawing = ''
        if self.bridge.relay:
            link = self.bridge.relay.open_pairing(code, CODE_SECONDS)
            drawing, text = self.draw(link), 'Open the app Room Viewer on your iPhone and point it at this code.'
            if self.tell:
                self.tell(link, code)
        else:
            text = 'In the app Room Viewer choose “Connect with an address instead” and type:<br><br>%s<br><b>%s</b>' % (html.escape(self.address or 'the address appears here in a moment'), code)
            if self.tell:
                self.tell(None, code)
        self.page.set('Connect your iPhone', text, drawing, 'The code changes by itself. This page says when the iPhone is connected.' + (' The iPhone that is connected now will be replaced.' if self.asked else ''), self.until)
        log.info('PAIRING a new code is on the page, %s', 'no phone is paired this way yet' if self.missing() else 'for another phone')

    def step(self):
        with self.lock:
            if self.showing and self.bridge.paired != self.count:
                self.showing, self.quiet = False, True
                self.page.set('Connected', '%s is connected. You can close this page and go on in the app.' % html.escape(self.bridge.auth.device or 'The iPhone'))
                return log.info('PAIRING done')
            if not self.showing:
                if self.missing() and not self.quiet:
                    self.begin(0)
                return
            if not self.bridge.relay and self.address != self.funnel.url:
                return self.renew()
            if self.clock() < self.until - EARLY:
                return
            if self.asked:
                self.left -= 1
                if self.left <= 0:
                    self.showing = False
                    self.page.set('Closed', 'No other iPhone was connected. Ask your assistant for the QR code when you need it.')
                    return log.info('PAIRING closed, nobody has used the code')
            self.renew()

    def close(self):
        if self.showing:
            self.page.set('Room Viewer was stopped', 'Ask your assistant to start it.')
