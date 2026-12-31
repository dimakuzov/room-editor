"""The way through the relay: encryption, frames, pairing and attacks, with the real Worker in Cloudflare's local runtime.
Needs Node.js and `npm install` in relay/ for that; no account, nothing is sent to the internet."""
import base64, contextlib, hashlib, io, json, logging, os, secrets, shutil, socket, struct, subprocess, sys, tempfile, threading, time, unittest, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.abspath(os.path.join(HERE, '..', '..')); sys.path[:0] = [os.path.join(HERE, '..'), HERE]
import packages, relay, storage
try: import certifi, cryptography, segno, websockets.sync.client
except ImportError:
    if packages.load(storage.DATA): raise SystemExit('the packages in requirements.txt cannot be installed')
import assistants, bridge, secure_channel, segno
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect
from test_bridge import DATA, Base, shelf
WRANGLER = os.path.join(REPO, 'relay', 'node_modules', 'wrangler', 'bin', 'wrangler.js')


class ChannelTest(unittest.TestCase):
    KEY, PROLOGUE = bytes(range(32)), b'RoomViewer relay 1 ' + b'ab' * 16
    # made with the package "noiseprotocol" 0.3.1, ephemeral keys 0x11… and 0x22…
    KNOWN = ['7b4e909bbe7ffe44c465a220037d608ee35897d31ef972f07f74892cb0f73f130f176629e69fb10b4a4ee5e7a4a09a8c', '0faa684ed28867b97f4a6a2dee5df8ce974e76b7018e3f22a1c4cf2678570f20b6b78e22fb69496f4806a8934a1e6f16',
             '6e44faa739776144fab31f2c798bd529d9a204f8a4', '307c59446bfaae281eabb6310c88339b4c9a9a0b27b2', 'b8244883e267dd51bf501115b34f62cb0e6e230a3e3d']
    def pair(self, key=None, prologue=None):
        a, b = (secure_channel.Handshake(k, p, i, X25519PrivateKey.from_private_bytes(bytes([n]) * 32)) for k, p, i, n in ((self.KEY, self.PROLOGUE, True, 0x11), (key or self.KEY, prologue or self.PROLOGUE, False, 0x22))); return a, b
    def test_known_answers(self):
        a, b = self.pair(); m1 = a.write(); b.read(m1); m2 = b.write(); a.read(m2); (s, r), (t, u) = a.split(), b.split(); c = [s.encrypt(b'first'), s.encrypt(b'second')]; d = t.encrypt(b'answer')
        self.assertEqual([x.hex() for x in (m1, m2, *c, d)], self.KNOWN); self.assertEqual([u.decrypt(x) for x in c] + [r.decrypt(d)], [b'first', b'second', b'answer'])
    def test_refused(self):
        for k in (dict(key=bytes(32)), dict(prologue=b'RoomViewer relay 1 ' + b'cd' * 16)):
            a, b = self.pair(**k); self.assertRaises(secure_channel.NoiseError, b.read, a.write())
        for change in (lambda c: c[1], lambda c: c[0][:-1] + bytes([c[0][-1] ^ 1]), lambda c: c[0][:5], lambda c: b''):           # left out, changed, cut
            a, b = self.pair(); b.read(a.write()); a.read(b.write()); s, r = a.split()[0], b.split()[1]; c = [s.encrypt(b'1'), s.encrypt(b'2')]; self.assertRaises(secure_channel.NoiseError, r.decrypt, change(c))
        a, b = self.pair(); b.read(a.write()); a.read(b.write()); s, r = a.split()[0], b.split()[1]; c = s.encrypt(b'1'); r.decrypt(c); self.assertRaises(secure_channel.NoiseError, r.decrypt, c)     # repeated
        a, b = self.pair(); m = bytearray(a.write()); m[:32] = bytes(32); self.assertRaises(secure_channel.NoiseError, b.read, bytes(m))
    def test_address(self):
        for t in ('room-relay.me.workers.dev', ' https://Room-Relay.me.workers.dev/ '): self.assertEqual(relay.address(t), ('https://room-relay.me.workers.dev', None))
        self.assertEqual(relay.address('http://127.0.0.1:5')[0], 'http://127.0.0.1:5')
        for t in ('http://room.example.com', 'https://a.dev/path', 'https://u@a.dev', 'localhost', '', 'wss://a.dev', 'https://a.dev$x'): self.assertIsNone(relay.address(t)[0], t)
    def test_qr(self):
        out = io.StringIO(); text = '$'.join(('RV1', 'ROOM-RELAY.SOME-LONG-ACCOUNT.WORKERS.DEV', 'A1' * 16, '0F' * 32, '123456'))
        with contextlib.redirect_stdout(out): relay.show_qr(text)
        self.assertLessEqual(len(out.getvalue().splitlines()), 23); self.assertEqual(segno.make(text, error='l').mode, 'alphanumeric')


class RelayPhone:
    """The app in Python: the same frames."""
    def __init__(self, url, channel, key):
        self.ws = connect(url.replace('http', 'ws', 1) + '/v1/phone', additional_headers={'X-RV-Token': channel}, proxy=None, compression=None, max_size=70000)
        h = secure_channel.Handshake(key, b'RoomViewer relay 1 ' + channel.encode(), True); self.ws.send(h.write()); h.read(self.ws.recv(timeout=10)); self.out, self.into = h.split(); self.n = 0
    def frame(self, kind, i, content): self.ws.send(self.out.encrypt(kind + struct.pack('>I', i) + content))
    def next(self): p = self.into.decrypt(self.ws.recv(timeout=20)); return p[:1], struct.unpack('>I', p[1:5])[0], p[5:]
    def start(self, path, headers, body, size=None):
        self.n += 1; self.frame(b'H', self.n, json.dumps(dict(path=path, time=headers['X-RV-Time'], nonce=headers['X-RV-Nonce'], signature=headers['X-RV-Signature'], size=len(body) if size is None else size)).encode()); return self.n
    def request(self, path, headers, body):
        i = self.start(path, headers, body); at, credit, status, size, data, frames = 0, relay.WINDOW, 0, None, b'', 0
        while size is None or len(data) < size:
            while at < len(body) and credit and size is None: self.frame(b'D', i, body[at:at + relay.CHUNK]); at += relay.CHUNK; credit -= 1
            kind, j, content = self.next(); assert i == j
            if kind == b'A': credit += struct.unpack('>I', content)[0]
            elif kind == b'R': d = json.loads(content); status, size = d['status'], d['size']
            else:
                data += content; frames += 1
                if frames % relay.ACK_EVERY == 0: self.frame(b'A', i, struct.pack('>I', relay.ACK_EVERY))
        return status, data


@unittest.skipUnless(os.path.exists(WRANGLER) and shutil.which('node'), 'run "npm install" in relay/ first')
class RelayTest(Base):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as s: s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
        cls.url = 'http://127.0.0.1:%d' % port; cls.d = tempfile.mkdtemp(); cls.addClassCleanup(shutil.rmtree, cls.d, True); cls.log = open(cls.d + '/log', 'w+')
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith('_proxy')}; env.update(WRANGLER_SEND_METRICS='false', CI='1')
        with open(os.path.join(REPO, 'relay', 'wrangler.jsonc')) as f: config = json.loads(''.join(l for l in f if not l.strip().startswith('//')))
        del config['ratelimits']; config['main'] = os.path.join(REPO, 'relay', 'src', 'index.js'); json.dump(config, open(cls.d + '/wrangler.json', 'w'))      # so many connections per minute are normal only here
        cls.p = subprocess.Popen(['node', WRANGLER, 'dev', '--config', cls.d + '/wrangler.json', '--port', str(port), '--inspector-port', '0', '--local', '--persist-to', cls.d, '--show-interactive-dev-session=false', '--var', 'RELAY_KEY:test-access'], cwd=os.path.join(REPO, 'relay'), env=env, stdin=subprocess.DEVNULL, stdout=cls.log, stderr=cls.log, start_new_session=True)
        cls.addClassCleanup(lambda: (os.killpg(cls.p.pid, 15), cls.p.wait(), cls.log.close()))
        for _ in range(120):
            try: urllib.request.build_opener(urllib.request.ProxyHandler({})).open(cls.url, timeout=1).read(); return
            except OSError: time.sleep(.5)
        raise AssertionError(open(cls.d + '/log').read()[-3000:])

    def setUp(self): super().setUp(); self.connect_bridge(); self.addCleanup(lambda: self.b.relay.stop())
    def connect_bridge(self, key='test-access'): self.b.relay = relay.Relay(self.b, self.url, key)
    def qr(self):
        t = self.b.relay.open_pairing(self.b.auth.open_pairing(), 60); self.assertTrue(self.b.relay.pairing.online.wait(10)); _, host, channel, key, code = t.lower().split('$'); self.assertEqual('http://' + host, self.url); return channel, bytes.fromhex(key), code
    def pair_relay(self):
        self.b.auth.last_try = 0; channel, key, code = self.qr(); p = RelayPhone(self.url, channel, key); body = self.phone.pair_body(code); self.phone.bridge_id = 'pair'; s, d = p.request('/pair', self.phone.headers('/pair', body), body); self.assertEqual(s, 200, d); d = json.loads(d)
        self.phone.bridge_id = d['bridge_id']; self.used = channel, key; return d['relay']['channel'], bytes.fromhex(d['relay']['key'])
    def ask(self, p, path, d): body = json.dumps(d).encode(); s, a = p.request(path, self.phone.headers(path, body), body); return s, json.loads(a)
    def refused(self, *a):
        with self.assertRaises((InvalidStatus, ConnectionClosed)) as e: RelayPhone(self.url, *a)
        return getattr(getattr(e.exception, 'response', None), 'status_code', None) or e.exception.rcvd.code
    def host(self, token, **h): return connect(self.url.replace('http', 'ws', 1) + '/v1/host', additional_headers=dict({'X-RV-Token': token, 'X-RV-Relay-Key': 'test-access'}, **h), proxy=None)

    def test_everything(self):
        self.script([dict(text='Added.', write=dict(upsert=[shelf()]))]); channel, key = self.pair_relay(); p = RelayPhone(self.url, channel, key)
        self.assertEqual(self.ask(p, '/sync', dict(room='demo_room', version='abcdef01'))[1]['error'], 'unknown_room'); self.assertEqual(self.ask(p, '/room', dict(room=DATA, title='Room', version='abcdef01', content={})), (200, dict(refused=[])))
        from test_bridge import VIEW
        self.assertEqual(self.ask(p, '/command', dict(room='demo_room', id='1', text='Add a shelf', view=VIEW))[0], 202); self.b.worker.join(30); d = self.ask(p, '/sync', dict(room='demo_room', version='abcdef01', epoch='', since=0, history=0))[1]; self.assertEqual(([o['id'] for o in d['objects']], d['history'][0]['reply']), (['shelf-1'], 'Added.'))
        data = os.urandom(12_345_678); path = self.home + '/big.bin'; open(path, 'wb').write(data); self.b.renderer.files['big'] = path; body = json.dumps(dict(id='big')).encode(); t0 = time.time(); s, got = p.request('/file', self.phone.headers('/file', body), body)
        self.assertEqual((s, hashlib.sha256(got).digest()), (200, hashlib.sha256(data).digest())); print('\n12.3 MB through the relay in %.1f s' % (time.time() - t0))
        # like a photo: bigger than one window, only while the bridge expects it
        big = json.dumps(dict(x='y' * 2_150_000)).encode(); self.assertEqual(p.request('/photo', self.phone.headers('/photo', big), big)[0], 413)
        s, d = self.ask(p, '/scan', dict(room='demo_room', action='begin', count=1, keep=False, assistant='Claude')); self.assertEqual(s, 202); self.assertEqual(p.request('/photo', self.phone.headers('/photo', big), big)[0], 409)
        # nothing else than the app's requests
        for path in ('/mcp', '/oauth/token', '/pair', '/../state', '/.well-known/oauth-authorization-server'): self.assertEqual(self.ask(p, path, {})[0], 404, path)
        with open(self.home + '/state/relay.json') as f: self.assertNotIn(channel, f.read()); self.assertEqual(os.stat(self.home + '/state/relay.json').st_mode & 0o77, 0)
        # the relay has logged neither content nor secrets
        time.sleep(.5); text = open(self.d + '/log').read(); self.assertIn('phone connected', text)
        for secret in (channel, key.hex(), self.b.relay.main.token, self.used[0], self.used[1].hex(), 'shelf', '/command', 'test-access'): self.assertNotIn(secret, text.replace('RELAY_KEY', ''), secret)

    def test_signatures_still_count(self):
        channel, key = self.pair_relay(); p = RelayPhone(self.url, channel, key); body = b'{"room":"demo_room"}'; h = self.phone.headers('/sync', body); self.assertEqual(p.request('/sync', h, body)[0], 409); self.assertEqual(p.request('/sync', h, body)[0], 401)       # repeated
        from test_bridge import Phone
        other = Phone(); other.bridge_id = self.phone.bridge_id; self.assertEqual(p.request('/sync', other.headers('/sync', body), body)[0], 401); self.assertEqual(p.request('/sync', self.phone.headers('/room', body), body)[0], 401)       # another iPhone with the right key of the channel

    def test_pairing(self):
        channel, key, code = self.qr(); p = RelayPhone(self.url, channel, key); body = self.phone.pair_body('000000' if code != '000000' else '111111'); self.phone.bridge_id = 'pair'; self.assertEqual(p.request('/pair', self.phone.headers('/pair', body), body)[0], 403); self.assertEqual(self.ask(p, '/sync', {})[0], 404)
        first = self.pair_relay(); p = RelayPhone(self.url, *first); self.assertEqual(self.refused(*self.used[:1], bytes(32)), 4003)
        time.sleep(5.5); self.assertEqual(self.refused(*self.used), 404)         # the QR code is over
        second = self.pair_relay(); self.assertEqual(self.refused(*first), 404); self.assertRaises(ConnectionClosed, p.next); RelayPhone(self.url, *second)      # another phone replaces the first one
        self.b.relay.stop(); self.start(); self.connect_bridge(); self.b.auth.started -= 10; self.assertTrue(self.b.relay.main.online.wait(10)); p = RelayPhone(self.url, *second); self.assertEqual(self.ask(p, '/sync', dict(room='x'))[0], 409)     # after a restart
        self.b.relay.forget(); self.assertIsNone(self.b.relay.main); self.assertFalse(os.path.exists(self.home + '/state/relay.json'))
        self.b.relay.open_pairing('123456', .5); time.sleep(1.5); self.assertTrue(self.b.relay.pairing.stopped.is_set())

    def test_strangers(self):
        channel, key = self.pair_relay(); p = RelayPhone(self.url, channel, key); link = self.b.relay.main
        self.assertEqual(self.refused(secrets.token_hex(16), key), 404); self.assertEqual(self.refused('zz', key), 400)
        with self.assertRaises(InvalidStatus) as e: self.host(secrets.token_hex(32), **{'X-RV-Relay-Key': 'wrong'})
        self.assertEqual(e.exception.response.status_code, 403)
        with self.assertRaises(InvalidStatus): self.host(channel)                                            # who knows the channel cannot be the computer
        with self.host(secrets.token_hex(32)) as h: self.assertEqual(self.ask(p, '/sync', dict(room='x'))[0], 409); h.send(json.dumps(dict(close=link.session.number))); h.send(struct.pack('>I', link.session.number) + b'x' * 20); self.assertEqual(self.ask(p, '/sync', dict(room='x'))[0], 409)
        with self.assertRaises(InvalidStatus): connect(self.url.replace('http', 'ws', 1) + '/v1/phone', additional_headers={'X-RV-Token': channel}, origin='https://evil.example', proxy=None)
        # with the channel but without the key: the connection is refused, the phone comes back
        self.assertEqual(self.refused(channel, bytes(32)), 4003); self.assertRaises(ConnectionClosed, p.next); p = RelayPhone(self.url, channel, key); self.assertEqual(self.ask(p, '/sync', dict(room='x'))[0], 409)
        p.ws.send(b'x' * 30); self.assertRaises(ConnectionClosed, p.next); p = RelayPhone(self.url, channel, key)          # changed or invented messages
        for bad in (b'H' + bytes(4) + b'{}', b'H' + bytes(4) + b'[', b'?', b'H' + bytes(4) + b'{"path":"/sync","time":"1","nonce":"1","signature":"1","size":-1}'): p.ws.send(p.out.encrypt(bad)); self.assertRaises(ConnectionClosed, p.next); p = RelayPhone(self.url, channel, key)
        i = p.start('/sync', self.phone.headers('/sync', b''), b'', size=10); p.frame(b'D', i, b'x' * 11); self.assertRaises(ConnectionClosed, p.next)
        p = RelayPhone(self.url, channel, key); [p.start('/sync', self.phone.headers('/sync', b''), b'', size=10) for _ in range(relay.MAX_STREAMS + 1)]; self.assertEqual(json.loads(p.next()[2])['status'], 503)
        for size, code in ((66001, 4004), (0, 4003)):
            p = RelayPhone(self.url, channel, key); p.ws.send(b'x' * size if size else 'text'); self.assertRaises(ConnectionClosed, p.next); self.assertEqual(p.ws.close_code, code)
        self.assertTrue(link.online.is_set())

    def test_flood(self):
        channel, key = self.pair_relay(); p = RelayPhone(self.url, channel, key); n = 0
        with self.assertRaises(ConnectionClosed):
            for n in range(20000): p.frame(b'D', 999, b'')
            while True: p.next()
        self.assertEqual(p.ws.close_code, 4004); joined = 1
        while True:
            try: RelayPhone(self.url, channel, key).ws.close(); joined += 1
            except InvalidStatus as e: self.assertEqual(e.response.status_code, 429); break
        self.assertLessEqual(joined, 31); self.assertTrue(self.b.relay.main.online.is_set())

    def test_lost_connections(self):
        channel, key = self.pair_relay(); p = RelayPhone(self.url, channel, key); link = self.b.relay.main; old = link.socket; old.close(); self.assertRaises(ConnectionClosed, p.next)
        for _ in range(100):
            if link.socket is not old and link.online.is_set(): break
            time.sleep(.1)
        p = RelayPhone(self.url, channel, key); self.assertEqual(self.ask(p, '/sync', dict(room='x'))[0], 409)
        path = self.home + '/big.bin'; open(path, 'wb').write(bytes(9_000_000)); self.b.renderer.files['big'] = path; body = b'{"id":"big"}'; p.start('/file', self.phone.headers('/file', body), body); p.frame(b'D', p.n, body); kinds = [p.next()[0] for _ in range(relay.WINDOW + 1)]; self.assertEqual(kinds, [b'R'] + [b'D'] * relay.WINDOW)
        with self.assertRaises(TimeoutError): p.ws.recv(timeout=1)          # the computer waits for the phone, nothing piles up in the relay
        p.frame(b'X', p.n, b''); self.assertEqual(self.ask(p, '/sync', dict(room='x'))[0], 409); q = RelayPhone(self.url, channel, key); self.assertRaises(ConnectionClosed, p.next); self.assertEqual(self.ask(q, '/sync', dict(room='x'))[0], 409)


class ConnectionsTest(Base):
    """Which ways are open after the start."""
    def ask(self, missing=(), **k):
        class A: relay = relay_key = tailscale = None; no_funnel = False
        class Funnel:
            @staticmethod
            def check(): return list(missing)
        for n, v in k.items(): setattr(A, n, v)
        return bridge.connections(A, assistants.Settings(self.home), self.b, Funnel)
    def setUp(self):
        super().setUp(); keep = packages.load, bridge.ask; packages.load = lambda d: None; bridge.ask = lambda q: self.answers.pop(0) if self.answers else None; self.answers = []
        def back(): packages.load, bridge.ask = keep
        self.addCleanup(back)
    def test_default(self):
        d = relay.DEFAULT; self.assertEqual(relay.address(d), (d, None)); bridge.ask = lambda q: self.fail('nobody has to be asked')
        with self.assertLogs('bridge', 'INFO') as l: self.assertEqual(self.ask(), (d, False, []))
        self.assertIn(d + ' (the default)', l.output[-1]); self.assertFalse(os.path.exists(self.home + '/settings.json')); self.assertEqual(self.ask(['no Tailscale']), (d, False, []))
        self.pair(); self.assertEqual(self.ask(), (d, False, []))                   # a phone paired through Tailscale gets a QR code, Tailscale stays off
        self.b.oauth.connected = lambda: ['Claude']; self.assertEqual(self.ask(), (d, True, [])); self.assertEqual(self.ask(['no Tailscale']), (d, False, [])); del self.b.oauth.connected       # only chats need it
        packages.load = lambda d: 'offline'; self.assertEqual(self.ask(), (None, True, [])); u, f, e = self.ask(tailscale='off'); self.assertEqual((u, f, len(e)), (None, False, 1)); self.assertIn('offline', e[0])
    def test_ways(self):
        r = 'https://relay.example.workers.dev'; self.assertEqual(self.ask(relay='off'), (None, True, [])); self.assertEqual(self.ask(), (None, True, [])); self.assertEqual(self.ask(['no Tailscale']), (None, True, ['no Tailscale']))
        with self.assertLogs('bridge', 'INFO') as l: self.assertEqual(self.ask(relay=r), (r, False, []))
        self.assertIn(r + ' (your setting)', l.output[-1]); self.assertEqual(self.ask(), (r, False, [])); self.pair(); self.assertEqual(self.ask(), (r, False, []))
        self.assertEqual(self.ask(tailscale='off'), (r, False, [])); self.assertEqual(self.ask(tailscale='on'), (r, True, [])); self.assertEqual(self.ask(['no Tailscale']), (r, False, [])); self.assertEqual(self.ask(no_funnel=True), (r, False, []))
        json.dump(dict(url=r, token='0' * 64, key='0' * 64), open(self.home + '/state/relay.json', 'w')); os.remove(self.home + '/settings.json'); self.assertEqual(self.ask(relay=r), (r, False, []))
        packages.load = lambda d: 'offline'; u, f, e = self.ask(); self.assertEqual((u, f, len(e)), (None, False, 1)); self.assertIn('offline', e[0]); self.assertEqual(self.ask(relay='off'), (None, True, [])); self.assertTrue(self.ask(relay='x y')[2])
        packages.load = lambda d: None; self.assertEqual(self.ask(relay='default')[0], relay.DEFAULT)


if __name__ == '__main__':
    if '-v' in sys.argv: logging.basicConfig(level=logging.INFO, format='%(message)s', force=True)
    unittest.main(warnings='ignore')
