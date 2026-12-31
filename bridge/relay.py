"""The way from the phone to this computer through a relay (folder relay/), the one of this project or the user's own.

The relay sees only encrypted messages. Inside of the encryption (secure_channel.py) travel the same signed requests as through
Tailscale, and auth.py checks them in the same way: whoever knows the key of a channel still needs the key in the Secure
Enclave of the paired iPhone. Only the requests of the app are reachable here, not the connector for chats.

A QR code opens a channel of its own for five minutes. With the answer to a successful pairing the phone gets the channel
and the key for daily use, encrypted, so a photo of the QR code is worthless afterwards.

Frames inside the encryption: kind (1 byte), number of the request (4 bytes, big-endian), content.
    H phone     {"path", "time", "nonce", "signature", "size"}; then D frames until `size` is reached
    R computer  {"status", "size"}; then D frames
    A both      number of D frames received (4 bytes). At most WINDOW frames may be on their way
    X phone     does not want the answer any more
"""
import hashlib
import json
import logging
import os
import re
import secrets
import ssl
import struct
import threading
import time

from objects import loads, write_atomic

CHUNK, WINDOW, ACK_EVERY = 65000, 32, 16        # like in the app
MAX_STREAMS, HANDSHAKE_SECONDS, STALL_SECONDS = 8, 15, 60
WAIT = (1, 2, 5, 10, 20, 30)                    # seconds between attempts to connect
REPLACED = 4001
DEFAULT = 'https://room-relay.glassroom-ar.workers.dev'        # used until the user chooses another one with --relay
log = logging.getLogger('bridge')


def address(text):
    """(https address, None) or (None, error). http only for tests on this computer."""
    t = (text or '').strip().rstrip('/')
    if '://' not in t:
        t = 'https://' + t
    m = re.fullmatch(r'(https?)://([a-z0-9.-]{1,200}(?::\d{1,5})?)', t.lower())
    if not m or m.group(1) == 'http' and m.group(2).split(':')[0] not in ('127.0.0.1', 'localhost') or m.group(1) == 'https' and '.' not in m.group(2):
        return None, 'The address of the relay must look like https://room-relay.your-name.workers.dev'
    return t.lower(), None


def channel_of(token):
    return hashlib.sha256(token.encode()).hexdigest()[:32]


class Stream:
    """One request and its answer."""

    def __init__(self, head):
        self.head, self.parts, self.size, self.frames = head, [], 0, 0
        self.credit, self.gone = threading.Semaphore(WINDOW), False


class Session:
    """One connection of the phone, from the handshake to the end."""

    def __init__(self, link, number):
        self.link, self.number, self.opened = link, number, time.time()
        self.sending = self.receiving = None
        self.lock, self.streams, self.closed = threading.Lock(), {}, False

    def message(self, data):
        import secure_channel
        if not self.receiving:
            h = secure_channel.Handshake(self.link.key, self.link.prologue, initiator=False)
            h.read(data)
            answer = h.write()
            self.sending, self.receiving = h.split()
            with self.lock:
                self.link.send(self.number, answer)
            log.info('RELAY %s: encrypted connection with the phone, %d ms after it joined', self.link.name, 1000 * (time.time() - self.opened))
            return
        plain = self.receiving.decrypt(data)
        kind, i, content = plain[:1], struct.unpack('>I', plain[1:5])[0], plain[5:]
        s = self.streams.get(i)
        if kind == b'H':
            self.begin(i, content)
        elif not s:
            return              # answered or given up already
        elif kind == b'D':
            s.parts.append(content)
            s.size += len(content)
            s.frames += 1
            if s.size > s.head['size']:
                raise ValueError('more data than announced')
            if s.frames % ACK_EVERY == 0:
                self.frame(b'A', i, struct.pack('>I', ACK_EVERY))
            if s.size == s.head['size']:
                self.run(i, s)
        elif kind == b'A':
            for _ in range(min(struct.unpack('>I', content)[0], WINDOW)):
                s.credit.release()
        elif kind == b'X':
            log.info('RELAY %s: the phone no longer waits for %s', self.link.name, s.head['path'])
            self.streams.pop(i).gone = True

    def begin(self, i, content):
        d = loads(content.decode('utf-8'))
        if not isinstance(d, dict) or not all(isinstance(d.get(k), str) and len(d[k]) <= 200 for k in ('path', 'time', 'nonce', 'signature')) or type(d.get('size')) is not int or d['size'] < 0:
            raise ValueError('bad request head')
        if i in self.streams:
            raise ValueError('request number used twice')
        s = Stream(d)
        if len(self.streams) >= MAX_STREAMS or d['size'] > self.link.limit(d['path']):
            busy = len(self.streams) >= MAX_STREAMS
            log.warning('RELAY %s: %s with %d bytes refused, %s', self.link.name, d['path'][:40], d['size'], 'too many requests at once' if busy else 'too large')
            data = json.dumps(dict(error='too_many' if busy else 'too_large')).encode()
            self.frame(b'R', i, json.dumps(dict(status=503 if busy else 413, size=len(data))).encode())
            return self.frame(b'D', i, data)
        self.streams[i] = s
        if not d['size']:
            self.run(i, s)

    def run(self, i, s):
        threading.Thread(target=self.answer, args=(i, s, b''.join(s.parts)), daemon=True).start()
        s.parts = []

    def answer(self, i, s, body):
        path, started, sent = s.head['path'], time.time(), 0
        try:
            status, d = self.link.handle(path, {'X-RV-Time': s.head['time'], 'X-RV-Nonce': s.head['nonce'], 'X-RV-Signature': s.head['signature']}, body)
            if isinstance(d, str):
                with open(d, 'rb') as f:
                    size = os.fstat(f.fileno()).st_size
                    self.frame(b'R', i, json.dumps(dict(status=status, size=size)).encode())
                    while sent < size and not s.gone:
                        data = f.read(min(CHUNK, size - sent))
                        if not data:
                            raise OSError('the file became shorter while it was sent')
                        self.data(i, s, data)
                        sent += len(data)
            else:
                data = json.dumps(d, ensure_ascii=False).encode()
                self.frame(b'R', i, json.dumps(dict(status=status, size=len(data))).encode())
                while sent < len(data) and not s.gone:
                    self.data(i, s, data[sent:sent + CHUNK])
                    sent += CHUNK
            if len(body) + sent > 500000:
                log.info('RELAY %s: %s %d, %.1f MB in, %.1f MB out, %.1f s', self.link.name, path, status, len(body) / 1e6, sent / 1e6, time.time() - started)
            self.link.answered(path, status)
        except Exception as e:
            if not self.closed and not s.gone:
                log.warning('RELAY %s: the answer to %s was not delivered after %.1f s: %r', self.link.name, path[:40], time.time() - started, e)
                self.link.refuse(self, 'answer not delivered')
        finally:
            self.streams.pop(i, None)

    def data(self, i, s, data):
        if not s.credit.acquire(timeout=STALL_SECONDS):
            raise TimeoutError('the phone does not take more data')
        self.frame(b'D', i, data)

    def frame(self, kind, i, content):
        with self.lock:             # encryption and sending must have the same order
            if self.closed:
                raise ConnectionError('the phone has left')
            self.link.send(self.number, self.sending.encrypt(kind + struct.pack('>I', i) + content))

    def close(self):
        self.closed = True
        for s in list(self.streams.values()):
            s.gone = True
            s.credit.release()


class Link:
    """The connection of this computer to one channel. Connects again by itself until stop()."""

    def __init__(self, relay, token, key, pairing=False):
        self.relay, self.token, self.key, self.pairing = relay, token, key, pairing
        self.name = 'pairing' if pairing else 'main'
        self.prologue = b'RoomViewer relay 1 ' + channel_of(token).encode()
        self.socket, self.session, self.stopped, self.online = None, None, threading.Event(), threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def handle(self, path, headers, body):
        if (path == '/pair') != self.pairing:
            return 404, dict(error='not_found')
        status, d = self.relay.bridge.handle('POST', path, headers, body)
        if self.pairing and status == 200:
            d = dict(d, relay=self.relay.paired())
        return status, d

    def limit(self, path):
        return self.relay.bridge.limit(path)

    def answered(self, path, status):
        if self.pairing and status == 200:
            t = threading.Timer(5, self.stop)           # the phone goes on in its own channel
            t.daemon = True
            t.start()

    def send(self, number, data):
        self.socket.send(struct.pack('>I', number) + data)

    def refuse(self, session, why):
        """Ends the connection of the phone, which may try again."""
        if session is self.session:
            log.info('RELAY %s: connection of the phone closed, %s', self.name, why)
            session.close()
            self.session = None
            try:
                self.socket.send(json.dumps(dict(close=session.number)))
            except Exception:
                pass            # the relay is gone as well

    def connect(self):
        import certifi
        from websockets.sync.client import connect
        local = self.relay.url.startswith('http:')
        context = None
        if not local:
            context = ssl.create_default_context()
            context.load_verify_locations(certifi.where())      # Python from python.org comes without certificates
        headers = {'X-RV-Token': self.token}
        if self.relay.access_key:
            headers['X-RV-Relay-Key'] = self.relay.access_key
        return connect('ws' + self.relay.url[4:] + '/v1/host', additional_headers=headers, ssl=context, max_size=70000, compression=None,
                       open_timeout=15, ping_interval=20, ping_timeout=20, close_timeout=3, **({'proxy': None} if local else {}))

    def run(self):
        failures, last = 0, ''
        while not self.stopped.is_set():
            try:
                self.socket = self.connect()
                log.info('RELAY %s: connected to %s', self.name, self.relay.url)
                failures, last, since = 0, '', time.time()
                self.online.set()
                if self.stopped.is_set():
                    self.socket.close()
                self.receive()
                if time.time() - since < 10:
                    failures = 1
            except Exception as e:
                why = self.explain(e)
                if why != last:             # not every attempt during a night without internet
                    log.warning('RELAY %s: %s. Trying again.', self.name, why)
                last, failures = why, failures + 1
            self.online.clear()
            if self.session:
                self.session.close()
                self.session = None
            self.stopped.wait(WAIT[min(failures, len(WAIT)) - 1] if failures else 0.5)

    @staticmethod
    def explain(e):
        response = getattr(e, 'response', None)
        if response is None:
            return 'not connected (%s: %s)' % (type(e).__name__, str(e)[:200])
        if b'wrong_relay_key' in (response.body or b''):
            return 'the relay wants another access key, see relay/README.md'
        return {404: 'at this address is no Room Viewer relay', 429: 'the relay refuses, too many connections'}.get(response.status_code, 'the relay answered with status %d' % response.status_code)

    def receive(self):
        from websockets.exceptions import ConnectionClosed
        while True:
            try:
                m = self.socket.recv(timeout=5)
            except TimeoutError:
                m = None
            except ConnectionClosed as e:
                if not self.stopped.is_set():
                    code = e.rcvd.code if e.rcvd else None
                    log.warning('RELAY %s: connection lost (%s)%s', self.name, e, '. Another bridge with the same data has taken over' if code == REPLACED else '')
                    if code == REPLACED:
                        self.stopped.wait(30)
                return
            s = self.session
            if s and not s.receiving and time.time() - s.opened > HANDSHAKE_SECONDS:
                self.refuse(s, 'no handshake')
            if isinstance(m, str):
                self.control(m)
            elif m and self.session:
                try:
                    self.session.message(m)
                except Exception as e:      # wrong key or not our app; nothing of it has been used
                    log.warning('RELAY %s: message of the phone refused: %s: %s', self.name, type(e).__name__, str(e)[:200])
                    if self.session:
                        self.refuse(self.session, 'bad message')

    def control(self, text):
        d = json.loads(text)
        if self.session and ('open' in d or d.get('closed') == self.session.number):
            self.session.close()
            self.session = None
        if 'open' in d:
            self.session = Session(self, d['open'])

    def stop(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        if self.session:
            self.session.close()
        if self.socket:
            try:
                self.socket.close()
            except Exception:
                pass
        log.info('RELAY %s: closed', self.name)


class Relay:
    """Both channels, and the secrets of the daily one in state/relay.json."""

    def __init__(self, bridge, url, access_key=None):
        self.bridge, self.url, self.access_key = bridge, url, access_key
        self.path = os.path.join(bridge.state, 'relay.json')
        self.main = self.pairing = None
        self.lock = threading.Lock()
        d = saved(bridge.state)
        if d and d['url'] == url:
            self.main = Link(self, d['token'], bytes.fromhex(d['key']))
        elif d:
            log.warning('RELAY the address has changed from %s to %s. Pair the phone again.', d['url'], url)

    def open_pairing(self, code, seconds):
        """The text of the QR code. Upper case makes the code smaller."""
        with self.lock:
            if self.pairing:
                self.pairing.stop()
            token, key = secrets.token_hex(32), secrets.token_bytes(32)
            link = self.pairing = Link(self, token, key, pairing=True)
        timer = threading.Timer(seconds, link.stop)
        timer.daemon = True
        timer.start()
        return '$'.join(('RV1', self.url.split('://')[1], channel_of(token), key.hex(), code)).upper()

    def paired(self):
        """Called after a phone has proved that it knows the code: a new channel and key for daily use."""
        with self.lock:
            if self.main:
                self.main.stop()
            token, key = secrets.token_hex(32), secrets.token_bytes(32)
            write_atomic(self.path, json.dumps(dict(url=self.url, token=token, key=key.hex())))
            self.main = Link(self, token, key)
        self.main.online.wait(5)           # the phone connects as soon as it has the answer
        log.info('RELAY the phone has got its own channel and key, the QR code is worthless now')
        return dict(channel=channel_of(token), key=key.hex())

    def forget(self):
        """The phone was paired through Tailscale, the channel of the earlier phone is closed."""
        with self.lock:
            if self.main:
                self.main.stop()
                self.main = None
            if os.path.exists(self.path):
                os.remove(self.path)
                log.info('RELAY the channel of the earlier phone was deleted')

    def stop(self):
        for link in (self.main, self.pairing):
            if link:
                link.stop()


def saved(state):
    """{"url", "token", "key"} of the daily channel or None."""
    try:
        with open(os.path.join(state, 'relay.json'), encoding='utf-8') as f:
            d = loads(f.read())
        if re.fullmatch('[0-9a-f]{64}', d['token']) and re.fullmatch('[0-9a-f]{64}', d['key']) and isinstance(d['url'], str):
            return d
        raise ValueError('bad values')
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.error('RELAY relay.json cannot be used, pair the phone again: %s', e)
        return None


def show_qr(text):
    import io
    import segno
    out = io.StringIO()
    segno.make(text, error='l', micro=False).terminal(out, compact=True, border=2)
    print('\n'.join('\x1b[97;40m%s\x1b[0m' % l for l in out.getvalue().splitlines()), flush=True)       # white on black in every colour scheme of the window
