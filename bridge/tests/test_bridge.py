"""python3 tests/test_bridge.py   (standard library only, no Claude account and no network needed)"""
import base64, copy, hashlib, http.client, json, logging, math, os, random, secrets, shutil, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import auth, bridge, geometry, objects, p256
from model_claude import Claude

with open(os.path.join(HERE, '../../demo_room/room.json')) as f: DATA = json.load(f)
ROOM = geometry.Room(DATA)
logging.basicConfig(level=logging.CRITICAL)


def multiply(k, point):
    acc, q = p256.ZERO, (point[0], point[1], 1)
    for i in range(255, -1, -1):
        acc = p256._double(acc)
        if k >> i & 1: acc = p256._add(acc, q)
    z = pow(acc[2], -1, p256.P)
    return acc[0] * z * z % p256.P, acc[1] * z * z * z % p256.P


class Phone:
    """What the app does, with a software key instead of the Secure Enclave."""
    def __init__(self, bridge_id='pair'):
        self.d, self.bridge_id, self.shift = secrets.randbelow(p256.N - 1) + 1, bridge_id, 0
        x, y = multiply(self.d, p256.G); self.public = b'\x04' + x.to_bytes(32, 'big') + y.to_bytes(32, 'big')
    def sign(self, message):
        k = secrets.randbelow(p256.N - 1) + 1; r = multiply(k, p256.G)[0] % p256.N
        s = pow(k, -1, p256.N) * (int.from_bytes(hashlib.sha256(message).digest(), 'big') + r * self.d) % p256.N
        return r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    def headers(self, path, body, method='POST', now=None):
        stamp, nonce = str(int((now or time.time()) + self.shift)), secrets.token_hex(16)
        return {'X-RV-Time': stamp, 'X-RV-Nonce': nonce, 'X-RV-Signature': base64.b64encode(self.sign(auth.signed_text(method, path, self.bridge_id, stamp, nonce, body))).decode()}
    def pair_body(self, code): return json.dumps(dict(code=code, device='Test phone', public_key=base64.b64encode(self.public).decode())).encode()


def shelf(**a): return dict(id='shelf-1', name='Shelf', anchor=dict(dict(to='wall', wall='bed_side', along=2.0, height=1.4), **a), parts=[dict(shape='box', size=[1.1, .05, .26], offset=[0, 0, .13], color='#F4F3EF')])
def bed(**a): return dict(id='bed-1', name='Bed', anchor=dict(dict(to='floor', x=.8, z=.2, yaw=270), **a), parts=[dict(shape='box', size=[1.6, .5, 2.0], offset=[0, .25, 0], color='#888888')])
VIEW = dict(position=[0, 1.5, 0], direction=[1, -.1, 0], hit=None)


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.home, True)
        self.bin = os.path.join(self.home, 'bin'); os.mkdir(self.bin); self.fake = os.path.join(self.bin, 'claude')
        shutil.copy(os.path.join(HERE, 'fake_claude.py'), self.fake); os.chmod(self.fake, 0o755)
        self.script([dict(text='Hi')]); self.start()
        self.phone = Phone(); self.b.auth.started -= 10
    def start(self, timeout=20): self.b = bridge.Bridge(self.home, lambda w, p: Claude(w, p, None, 'medium', timeout, self.fake), os.path.join(self.bin, 'blender'))
    def upload(self, data=None, **k): return self.post('/room', dict(dict(room=data or DATA, title='Room', version='abcdef01', content={}), **k))
    def sync(self, since=0, epoch='', history=0, room=None): return self.post('/sync', dict(room=room or ROOM.name, version='abcdef01', since=since, epoch=epoch, history=history))[1]
    @property
    def s(self): return self.b.spaces[ROOM.name]
    def script(self, turns): json.dump(turns, open(os.path.join(self.bin, 'script.json'), 'w'))
    def calls(self):
        p = os.path.join(self.bin, 'calls.jsonl'); return [json.loads(l) for l in open(p)] if os.path.exists(p) else []
    def pair(self):
        body = self.phone.pair_body(self.b.auth.open_pairing()); s, d = self.b.handle('POST', '/pair', self.phone.headers('/pair', body), body)
        self.assertEqual(s, 200); self.phone.bridge_id = d['bridge_id']; self.assertEqual(self.upload(), (200, dict(refused=[])))
    def post(self, path, d, phone=None):
        body = json.dumps(d).encode(); return self.b.handle('POST', path, (phone or self.phone).headers(path, body), body)
    def command(self, text='Add a shelf', cid=None, room=None):
        room = room or ROOM.name; r = self.post('/command', dict(room=room, id=cid or secrets.token_hex(4), text=text, view=VIEW)); self.assertEqual(r[0], 202, r); self.b.worker.join(30); e = self.b.spaces[room].history[-1]; return dict(e, text=e['reply'])


class AuthTest(Base):
    def test_rejections_never_reach_claude(self):
        body = json.dumps(dict(room=ROOM.name, id='1', text='hello', view=VIEW)).encode(); good = lambda p=None: (p or self.phone).headers('/command', body)
        def refused(headers, data=body, path='/command', error='unauthorized'):
            s, d = self.b.handle('POST', path, headers, data); self.assertEqual((s, d), (401, dict(error=error)))
        refused(good())                                     # nobody paired
        self.pair()
        refused({}); refused(dict(good(), **{'X-RV-Signature': ''}))  # unsigned
        refused(good(Phone(self.phone.bridge_id)))          # unknown key
        refused(good(), body + b' ')                        # changed body
        refused(self.phone.headers('/sync', body))          # signature of another path
        refused(good(), path='/move')
        other = copy.copy(self.phone); other.bridge_id = 'x' * 32; refused(good(other))   # signed for another bridge
        for name, bad in (('Time', '1e9'), ('Nonce', 'zz'), ('Signature', '!!'), ('Signature', base64.b64encode(b'\0' * 64).decode())): refused(dict(good(), **{'X-RV-' + name: bad}))
        self.phone.shift = -300; refused(good(), error='clock'); self.phone.shift = 300; refused(good(), error='clock'); self.phone.shift = 0
        h = good(); self.assertEqual(self.b.handle('POST', '/command', h, body)[0], 202); self.b.worker.join(); refused(h)      # replay
        self.assertEqual(len(self.calls()), 1)
        self.start(); h2 = self.phone.headers('/command', body, now=time.time() - 5); refused(h2, error='clock')    # replay after a restart
        self.assertEqual(len(self.calls()), 1)
    def test_pairing_code(self):
        clock = [1000.0]; a = auth.Auth(os.path.join(self.home, 'p.json'), lambda: clock[0])
        def attempt(code, phone=self.phone, body=None):
            clock[0] += 2; body = body or phone.pair_body(code)
            try: return a.pair('POST', '/pair', phone.headers('/pair', body), body)
            except auth.Rejected as e: return e.public
        self.assertEqual(attempt('123456'), 'pairing_closed')
        code = a.open_pairing(); wrong = '%06d' % ((int(code) + 1) % 10 ** 6)
        self.assertEqual([attempt(wrong) for _ in range(5)], ['wrong_code'] * 4 + ['pairing_closed']); self.assertEqual(attempt(code), 'pairing_closed')
        code = a.open_pairing(); clock[0] += auth.CODE_SECONDS; self.assertEqual(attempt(code), 'pairing_closed')
        code = a.open_pairing(); attempt(wrong); clock[0] -= 2; self.assertEqual(attempt(code), 'too_fast')
        body = self.phone.pair_body(code); thief = Phone(); clock[0] += 2
        with self.assertRaises(auth.Rejected): a.pair('POST', '/pair', thief.headers('/pair', body), body)          # key without proof
        self.assertEqual(attempt(None, body=b'[1]'), 'wrong_code'); self.assertEqual(len(attempt(code)), 32)
        self.assertEqual(attempt(code), 'pairing_closed')                                                           # works once
        self.assertEqual(auth.Auth(a.path).key, a.key)
    def test_new_phone_replaces_old(self):
        self.pair(); old, self.phone = self.phone, Phone(); self.b.auth.last_try = 0; self.pair()
        self.assertEqual(self.post('/sync', dict(room=ROOM.name, version='abcdef01'), old)[0], 401); self.assertEqual(self.post('/sync', dict(room=ROOM.name, version='abcdef01'))[0], 200)
    def test_bad_points(self):
        for raw in (b'', b'\x04' + b'\0' * 64, b'\x04' + b'\x01' * 64, b'\x02' + self.phone.public[1:]): self.assertRaises(ValueError, p256.parse_key, raw)
    def test_http(self):
        server = bridge.make_server(self.b, 0); threading.Thread(target=server.serve_forever, daemon=True).start(); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        def ask(method, path, body=b'', headers={}):
            c = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5); c.request(method, path, body, headers); r = c.getresponse(); return r.status, r.read()
        self.assertEqual(ask('GET', '/')[0], 404); self.assertEqual(ask('GET', '/../state/pairing.json')[0], 404); self.assertEqual(ask('POST', '/command', b'{}')[0], 401)
        self.assertEqual(ask('POST', '/sync', b'x' * 20000)[0], 413); self.assertEqual([self.b.limit(p) for p in ('/command', '/frame', '/sync')], [bridge.MAX_ROOM_BODY] * 2 + [bridge.MAX_BODY]); self.pair(); body = json.dumps(dict(room=ROOM.name, version='abcdef01', since=0, epoch='')).encode()
        s, d = ask('POST', '/sync', body, self.phone.headers('/sync', body)); self.assertEqual(s, 200); self.assertEqual(json.loads(d)['objects'], [])


class CommandTest(Base):
    def setUp(self): super().setUp(); self.pair()
    def test_flow(self):
        os.environ.update(ANTHROPIC_API_KEY='sk-secret', ANTHROPIC_BASE_URL='http://x', CLAUDE_CODE_USE_BEDROCK='1')
        self.addCleanup(lambda: [os.environ.pop(k) for k in ('ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_USE_BEDROCK')])
        self.script([dict(write=dict(upsert=[shelf()]), text='Added.'), dict(text='It is white.'), dict(write=dict(upsert=[bed()], surfaces=dict(floor=dict(pattern='wood', color='#805030')))), dict(write=dict(remove=['shelf-1'], surfaces=dict(floor=None)))])
        self.assertEqual(self.command()['text'], 'Added.'); first = self.sync(); self.assertEqual([o['id'] for o in first['objects']], ['shelf-1']); self.assertTrue(first['full'])
        c = self.calls()[0]; self.assertFalse([k for k in c['env'] if 'ANTHROPIC' in k or 'BEDROCK' in k]); self.assertNotIn('--bare', c['args']); self.assertNotIn('--resume', c['args'])
        self.assertEqual(os.path.realpath(c['cwd']), os.path.realpath(self.b.workdir)); self.assertIn('--restricted', c['args']); self.assertIn('"bed_side"', c['prompt'])
        self.command(); self.assertEqual(self.calls()[1]['args'][-2:], ['--resume', 'session-0']); self.assertIn('shelf-1', self.calls()[1]['prompt'])
        self.command(); d = self.sync(first['rev'], first['epoch']); self.assertFalse(d['full'])            # only what changed
        self.assertEqual([o['id'] for o in d['objects']], ['bed-1']); self.assertEqual(d['surfaces'][0]['finish'], dict(pattern='wood', color='#805030', color2='#5A4632', length=1.2, width=.12, joint=.002, turn=0))
        self.command(); d = self.sync(d['rev'], d['epoch']); self.assertEqual((d['objects'], d['removed'], d['surfaces']), ([], ['shelf-1'], [dict(id='floor', finish=None)]))
        self.start(); self.b.auth.started -= 10; self.assertEqual(list(self.s.store.objects), ['bed-1']); self.assertEqual(self.s.session, 'session-3')   # survives a restart
    def test_retry(self):
        self.script([dict(write=dict(upsert=[shelf(along=.1)])), dict(write=dict(upsert=[shelf()]), text='Fixed.')]); self.assertEqual(self.command()['text'], 'Fixed.')
        self.assertIn('spans along', self.calls()[1]['prompt']); self.assertEqual(self.calls()[1]['args'][-1], 'session-0'); self.assertEqual(len(self.s.store.objects), 1)
    def test_two_bad_answers_change_nothing(self):
        self.script([dict(write='{oops')]); r = self.command(); self.assertEqual(r['state'], 'error'); self.assertEqual(len(self.calls()), 2); self.assertEqual(self.s.store.rev, 0)
    def test_does_not_fit_answer(self):
        self.script([dict(write=dict(upsert=[shelf(along=.1)])), dict(text='It is 45 cm too wide.')]); r = self.command(); self.assertEqual((r['state'], r['text']), ('done', 'It is 45 cm too wide.')); self.assertEqual(self.s.store.objects, {})
    def test_errors(self):
        self.script([dict(error='Not logged in · Please run /login')]); r = self.command(); self.assertEqual(r['state'], 'error'); self.assertIn('Not logged in', r['text']); self.assertIsNone(self.b.busy_room)
    def test_lost_session_starts_a_new_one(self):
        self.s.set_session('gone'); self.script([dict(lost_session=True), dict(text='Hi')]); self.assertEqual(self.command()['state'], 'done'); self.assertNotIn('--resume', self.calls()[1]['args'])
    def test_timeout_and_busy(self):
        self.start(1); self.b.auth.started -= 10; self.script([dict(sleep=30)]); t = time.time()
        self.assertEqual(self.post('/command', dict(room=ROOM.name, id='a', text='x', view=VIEW))[0], 202); self.assertEqual(self.post('/command', dict(room=ROOM.name, id='b', text='x', view=VIEW)), (409, dict(error='busy')))
        self.assertEqual(self.post('/command', dict(room=ROOM.name, id='a', text='x', view=VIEW))[0], 202); self.assertTrue(self.sync()['busy']); self.b.worker.join(10); self.assertLess(time.time() - t, 8)
        self.assertIn('did not answer', self.s.history[-1]['reply']); self.assertEqual(len(self.calls()), 1)
    def test_move(self):
        self.script([dict(write=dict(upsert=[shelf(), bed()]))]); self.command(); s = self.s.store
        self.assertEqual(self.post('/move', dict(room=ROOM.name, id='shelf-1', to=dict(along=1.0, height=1.0)))[0], 200); self.assertEqual(s.objects['shelf-1']['anchor'], dict(to='wall', wall='bed_side', along=1.0, height=1.0))
        for d in (dict(id='shelf-1', to=dict(along=.2, height=1)), dict(id='shelf-1', to=dict(x=0, z=0)), dict(id='bed-1', to=dict(along=1, height=1)), dict(id='nope', to=dict(x=0, z=0)), dict(id='shelf-1', to=dict(along=1, height=1, wall='back')), dict(id=['x'], to=None)):
            self.assertEqual(self.post('/move', dict(d, room=ROOM.name))[0], 409, d)
        self.command(); self.assertIn('Moved by hand since your last answer: shelf-1', self.calls()[1]['prompt'])
    def test_move_while_claude_works(self):
        self.script([dict(write=dict(upsert=[shelf()]))]); self.command(); before = self.s.store.objects; self.s.store.move('shelf-1', dict(along=1.0, height=1.0)); red = shelf(); red['parts'][0]['color'] = '#FF0000'
        self.s.store.apply(dict(upsert=[red]), before); o = self.s.store.objects['shelf-1']; self.assertEqual((o['anchor']['along'], o['parts'][0]['color']), (1.0, '#FF0000'))
        self.s.store.apply(dict(upsert=[shelf(along=3.0)]), before); self.assertEqual(self.s.store.objects['shelf-1']['anchor']['along'], 3.0)
    def test_bad_requests(self):
        for d in (dict(id='1', text='', view=VIEW), dict(id='1', text='x' * 2000, view=VIEW), dict(id='1', text='x', view=dict(position=[0, 0], direction=[0, 0, 1])), dict(id='1', text='x', view=dict(position=[0, 0, 0], direction=[0, 0, 0])), dict(id=1, text='x', view=VIEW), []):
            self.assertEqual(self.post('/command', dict(d, room=ROOM.name) if d else d)[0], 400, d)
        self.assertEqual(self.post('/sync', dict(room='other'))[1]['error'], 'unknown_room'); self.assertEqual(self.post('/sync', dict(room=ROOM.name, version='00000000'))[1]['error'], 'unknown_room'); self.assertEqual(self.post('/sync', dict(room=['x']))[0], 409); self.assertEqual(self.calls(), [])
    def test_symlink_in_workdir(self):
        secret = os.path.join(self.home, 'secret'); open(secret, 'w').write('keep'); os.symlink(secret, self.b.changes); self.script([dict(write=dict(upsert=[shelf()]))]); self.command(); self.assertEqual(open(secret).read(), 'keep'); self.assertEqual(len(self.s.store.objects), 1)
    def test_checks(self):
        m = self.b.model; self.assertEqual(m.check()[0], [])
        open(self.bin + '/version', 'w').write('2.1.100 (Claude Code)'); self.assertIn('claude update', m.check()[0][0]); os.remove(self.bin + '/version')
        for a, t in (('{"loggedIn": false, "authMethod": "none"}', 'claude auth login'), ('{"loggedIn": true, "authMethod": "api_key"}', 'not with a subscription')): open(self.bin + '/auth', 'w').write(a); self.assertIn(t, m.check()[0][0])


class ValidationTest(unittest.TestCase):
    def errors(self, *upsert, **k): return objects.changes_errors(ROOM, dict(upsert=list(upsert), **k), ['old'])
    def bad(self, text, *upsert, **k): e = self.errors(*upsert, **k); self.assertTrue(any(text in x for x in e), (text, e))
    def test_objects(self):
        self.assertEqual(self.errors(shelf(), bed(), remove=['old']), [])
        def change(o, f): o = copy.deepcopy(o); f(o); return o
        part = lambda **k: change(shelf(), lambda o: o['parts'][0].update(k))
        self.bad('missing "name"', change(shelf(), lambda o: o.pop('name'))); self.bad('unknown key "mount"', dict(shelf(), mount='wall')); self.bad('id must be', dict(shelf(), id='Shelf 1')); self.bad('id must be', dict(shelf(), id='../x'))
        self.bad('name must be', dict(shelf(), name='a\nb')); self.bad('anchor.to', dict(shelf(), anchor=None)); self.bad('anchor.wall must', shelf(wall='wardrobe')); self.bad('unknown key "x"', shelf(x=1)); self.bad('must be a number', shelf(along='1')); self.bad('must be a number', shelf(along=True))
        self.bad('3 numbers', part(size=[1, 1])); self.bad('3 numbers', part(size=[1, 1, 99])); self.bad('3 numbers', part(size=[1, 1, 0])); self.bad('color must', part(color='white')); self.bad('shape must', part(shape='sphere')); self.bad('unknown key "radius"', part(radius=1)); self.bad('1..80 parts', dict(shelf(), parts=[]))
        self.bad('twice', shelf(), shelf()); self.bad('no such object', remove=['x']); self.bad('both', dict(shelf(), id='old'), remove=['old']); self.bad('must be a JSON object', 'x'); self.bad('must be lists', surfaces=[])
        self.assertTrue(objects.changes_errors(ROOM, [], [])); self.assertRaises(ValueError, objects.loads, '{"a": NaN}'); self.bad('more than 60', *[dict(shelf(), id='s%d' % i) for i in range(61)])
    def test_anchor_and_fit(self):
        def off(o, *v): o = copy.deepcopy(o); o['parts'][0]['offset'] = list(v); return o
        self.bad('smallest z', off(shelf(), 0, 0, .3)); self.bad('smallest z', off(shelf(), 0, 0, 0)); self.bad('smallest y', off(bed(), 0, .4, 0)); self.bad('anchor point', off(shelf(), 2, 0, .13)); self.bad('anchor point', off(bed(), 3, .25, 0))
        self.bad('spans along', shelf(along=4.2)); self.bad('spans height', shelf(height=2.59)); self.bad('covers the door', shelf(wall='door_side', along=1.2)); self.bad('covers the window', shelf(wall='window_niche', along=1.2))
        self.assertEqual(self.errors(shelf(wall='door_side', along=1.2, height=2.3)), []); self.assertEqual(self.errors(shelf(wall='window_niche', along=1.2, height=2.45)), [])     # above the door and the window
        self.bad('footprint', bed(x=1.8)); self.bad('footprint', bed(z=1.6)); self.bad('footprint', bed(x=9)); self.assertEqual(self.errors(bed(x=1.29, z=.79)), []); self.bad('footprint', bed(x=1.29, z=.81))
        big = bed(); big['parts'][0]['size'] = [4, .5, 5]; self.bad('4.00 wide, 0.50 high, 5.00 deep', big); tall = bed(); tall['parts'][0].update(size=[1, 3, 1], offset=[0, 1.5, 0]); self.bad('ceiling', tall)
        deep = shelf(); deep['parts'][0].update(size=[.5, .1, 4.6], offset=[0, 0, 2.3]); self.bad('footprint', deep)
    def test_surfaces(self):
        e = lambda s, f: objects.changes_errors(ROOM, dict(surfaces={s: f}), [])
        for f in (None, dict(pattern='paint', color='#112233'), dict(pattern='tile', color='#112233', length=.6, width=.6, joint=.002, turn=90), dict(pattern='stripes', color='#112233', color2='#445566', width=.2)): self.assertEqual(e('bed_side', f), [], f)
        for s, f in (('ceiling', None), ('wardrobe', None), ('floor', 'red'), ('floor', dict(pattern='lava', color='#112233')), ('floor', dict(pattern=['paint'], color='#112233')), ('floor', dict(pattern='paint', color='red')), ('floor', dict(pattern='paint', color='#112233', length=1)), ('floor', dict(pattern='tile', color='#112233', length=99)), ('floor', dict(pattern='tile', color='#112233', turn=45)), ('floor', dict(pattern='tile'))): self.assertTrue(e(s, f), (s, f))


class GeometryTest(unittest.TestCase):
    def test_curtains(self):
        def curtain(wall='window_niche', along=1.3, height=2.3, w=2.5, h=2.2, d=.1, **k): return dict(dict(id='curtain-1', name='Curtain', covers='window', anchor=dict(to='wall', wall=wall, along=along, height=height), parts=[dict(shape='box', size=[w, h, d], offset=[0, .02 - h / 2, d / 2], color='#EEEEEE')]), **k)
        ok = lambda o: objects.object_errors(ROOM, o); self.assertEqual(ok(curtain()), []); plain = curtain(); del plain['covers']; self.assertIn('covers the window', ok(plain)[0])
        front = curtain('window_wall_left', 1.0, 2.5, d=.12, h=2.48); front['parts'][0].update(size=[3.2, 2.48, .12]); front['parts'][0]['offset'][0] = 1.35; self.assertEqual(ok(front), []); del front['covers']; self.assertIn('spans along', ok(front)[0])         # in front of the niche, from the wall next to it
        self.assertIn('at most 0.40 deep', ' '.join(ok(curtain('bed_side', 2, d=.6)))); self.assertIn('covers the door', ok(curtain('door_side', 1))[0]); self.assertIn('does not fit', ok(curtain(w=3.4))[0])            # the sides of the niche
        self.assertIn('covers can only', ok(curtain(covers='door'))[0]); self.assertIn('covers can only', ok(dict(bed(), covers='window'))[0]); self.assertTrue(ok(curtain(along=-.5)))
        a = geometry.drag(ROOM, curtain(w=1)['anchor'], curtain(w=1)['parts'], (9, 9), 'window'); self.assertEqual(geometry.placement_errors(ROOM, a, curtain(w=1)['parts'], 'window'), []); self.assertGreater(a['along'], 1.9)
    def test_frames(self):
        for w in ROOM.walls.values():       # normals point into the room, frames are right-handed
            mid = w.point(w.length / 2, 1); x, z = mid[0] + w.normal[0] * .01, mid[2] + w.normal[1] * .01
            self.assertTrue(geometry.footprint_fits(ROOM.free, ((x, 0, z), (1, 0), (0, 1)), [-.001, 0, -.001], [.001, 0, .001]), w.id)
            r, n = w.dir, w.normal; self.assertAlmostEqual(-r[1], n[0]); self.assertAlmostEqual(r[0], n[1])
        self.assertEqual([(w.id, [o[0] for o in w.openings]) for w in ROOM.mountable if w.openings], [('door_side', ['door']), ('window_niche', ['window'])])
    def test_ray(self):
        r = geometry.raycast(ROOM, [0, 1.5, 0], [1, 0, 0]); self.assertEqual((r['surface'], round(r['along'], 3), round(r['distance'], 3)), ('bed_side', 2.3, 2.3))
        r = geometry.raycast(ROOM, [0, 1.5, 0], [0, 0, -1]); self.assertEqual((r['surface'], r['opening'], round(r['along'], 3)), ('window_niche', 'window', 1.0))
        self.assertEqual(geometry.raycast(ROOM, [0, 1.5, 0], [0, 0, 1])['surface'], 'wardrobe'); self.assertEqual(geometry.raycast(ROOM, [-1, 1.5, 0], [0, 0, 1])['surface'], 'back'); self.assertEqual(geometry.raycast(ROOM, [-1, 1.5, 1.4], [-1, 0, 0])['opening'], 'door')
        self.assertEqual(geometry.raycast(ROOM, [0, 1.5, 0], [0, -1, 0])['point'], [0, 0, 0]); self.assertEqual(geometry.raycast(ROOM, [0, 1.5, 0], [0, 1, .01])['surface'], 'ceiling')
        self.assertEqual(geometry.raycast(ROOM, [0, 1.4, -.29], [1, 0, 0], [shelf()])['object'], 'shelf-1'); self.assertIsNone(geometry.raycast(ROOM, [0, 1.0, -.29], [1, 0, 0], [shelf()])['object'])
        self.assertAlmostEqual(geometry.raycast(ROOM, [0, .3, -1.5], [.5, 0, 1], [bed()])['distance'], geometry.raycast(ROOM, [0, .3, -1.5], [1, 0, 2])['distance']); self.assertEqual(geometry.raycast(ROOM, [0, .3, -1.5], [.5, 0, 1], [bed()])['object'], 'bed-1')
    def test_drag_always_valid(self):
        R = random.Random(3)
        for o, spots in ((shelf(), [('bed_side', 2, 1.4), ('door_side', 3, 1.4), ('door_side', 2, .5), ('window_niche', 1.2, 2.45)]), (bed(), [(.8, .2, 270), (0, 0, 0), (0, 0, 33)])):
            for spot in spots:
                a = dict(o['anchor'], **dict(zip(('wall', 'along', 'height') if o['anchor']['to'] == 'wall' else ('x', 'z', 'yaw'), spot))); self.assertEqual(geometry.placement_errors(ROOM, a, o['parts']), [])
                for _ in range(400):
                    b = geometry.drag(ROOM, a, o['parts'], (R.uniform(-6, 9), R.uniform(-6, 6)) if R.random() < .5 else (list(a.values())[-2] + R.gauss(0, .3), list(a.values())[-1] + R.gauss(0, .3)))
                    self.assertEqual(geometry.placement_errors(ROOM, b, o['parts']), [], (a, b)); self.assertEqual({k: v for k, v in b.items() if k in ('to', 'wall', 'yaw')}, {k: v for k, v in a.items() if k in ('to', 'wall', 'yaw')}); a = b
    def test_drag_slides(self):
        b = geometry.drag(ROOM, bed()['anchor'], bed()['parts'], (5, -.5)); self.assertAlmostEqual(b['x'], 1.3, 1); self.assertAlmostEqual(b['z'], -.5, 2)        # along the wall
        a = shelf(wall='door_side', along=2, height=1)['anchor']; b = geometry.drag(ROOM, a, shelf()['parts'], (.9, 1.5)); self.assertAlmostEqual(b['along'], 1.85, 1); self.assertAlmostEqual(b['height'], 1.5, 2)  # stops at the door


class FirstScreenTest(Base):
    def test_question_without_a_room(self):
        """The app asks this before a room is open: BridgeClient.probe()."""
        ask = dict(room='', version='', epoch='', since=0, history=0); self.assertEqual(self.post('/sync', ask)[0], 401)
        self.pair(); last = self.b.last_room; s, d = self.post('/sync', ask); self.assertEqual((s, d['error']), (409, 'unknown_room')); self.assertEqual(d['assistant'], dict(name='Claude', company='Anthropic')); self.assertEqual(self.b.last_room, last)
        self.b.model.name, self.b.model.company = 'ChatGPT', 'OpenAI'; self.assertEqual(self.post('/sync', ask)[1]['assistant'], dict(name='ChatGPT', company='OpenAI'))      # changed while the app waits


if __name__ == '__main__':
    unittest.main(warnings='ignore')
