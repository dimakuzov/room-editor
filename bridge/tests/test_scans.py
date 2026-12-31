"""python3 tests/test_scans.py   (photos of a new room: upload, checks, measuring, textures, deletion; no account needed)"""
import array, base64, copy, http.client, json, math, os, struct, sys, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_bridge import bed, shelf
from test_rooms import Paired, small
import geometry, objects, photos, rooms

DEN = rooms.clean(small()); ROOM = geometry.Room(DEN)
W, H, F = 400, 300, 280.0
REAL = '/9j/4AAQSkZJRgABAQAAAAAAAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAAgADADAREAAhEBAxEB/8QAFgABAQEAAAAAAAAAAAAAAAAAAAYI/8QAFhAAAwAAAAAAAAAAAAAAAAAAABRh/8QAFwEBAQEBAAAAAAAAAAAAAAAAAAcGCf/EABYRAAMAAAAAAAAAAAAAAAAAAAAVYf/aAAwDAQACEQMRAD8AzO9TAJodJ21D1CaBtQ9QmgbUPUJoG1D1CaBtQ9QmgbUnn6XVNCMtqH6E0Dah+hNA2ofoTQNqH6E0Dah+hNA2pPvUuqaEZbUPUJoG1D1CaBtQ9QmgbUPUJoG1D1CaBtSfepdk0Iy2oeoTQNqHqE0Dah6hNA2oeoTQNqHqE0Dan//Z'


def jpeg(w=W, h=H): return b'\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08' + struct.pack('>HH', h, w) + b'\x03' + b'\0' * 200


def camera(p, q, things=(), holes=0.0):
    """Message of the phone for a photo taken at p towards q. Its depth is exact, except for a share without a value."""
    d = [b - a for a, b in zip(p, q)]; n = math.hypot(*d); f = [v / n for v in d]; n = math.hypot(f[0], f[2]); r = [-f[2] / n, 0, f[0] / n]
    u = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0]]; w, h = 100, 75; z = array.array('H')
    for j in range(h):
        for i in range(w):
            a, b = ((i + .5) * W / w - W / 2) / F, -((j + .5) * H / h - H / 2) / F; ray = [f[k] + r[k] * a + u[k] * b for k in range(3)]
            n = math.hypot(*ray); ray = [v / n for v in ray]; t = min([geometry.raycast(ROOM, p, ray)['distance']] + [x for x in (geometry.ray_object(ROOM, o, p, ray) for o in things) if x is not None]) / n
            z.append(0 if (i * 31 + j * 17) % 100 < holes * 100 else int(min(60, t) * 1000))
    if sys.byteorder == 'big': z.byteswap()
    return dict(width=W, height=H, fx=F, fy=F, cx=W / 2, cy=H / 2, position=list(p), right=r, up=u, forward=f, depthWidth=w, depthHeight=h, depth=base64.b64encode(z.tobytes()).decode(), jpeg=base64.b64encode(jpeg()).decode(), exposure=.01)


def picture(photo, plane, color):
    """Pixels of a photo in which `plane` has the colour color(s, t)."""
    rows = []
    for v in range(H):
        row = bytearray()
        for u in range(W): p = plane.hit(photo, u + .5, v + .5); row += bytes(reversed(color(*p) if p else (0, 0, 0)))
        rows.append(bytes(row))
    return W, H, 3, rows


def box_of(photo, o):
    """Exact outline of an object in a photo, as the model should mark it (0..1000)."""
    lo, hi = geometry.bounds(o['parts']); origin, ax, az = geometry.object_frame(ROOM, o['anchor'])
    q = [photo.project([origin[0] + ax[0] * x + az[0] * z, origin[1] + y, origin[2] + ax[1] * x + az[1] * z]) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    return [round(1000 * v, 1) for v in (min(p[0] for p in q) / W, min(p[1] for p in q) / H, max(p[0] for p in q) / W, max(p[1] for p in q) / H)]


def fix(kind, wall, along, height, w, h, d): return dict(id='x', name='x', anchor=dict(to='wall', wall=wall, along=along, height=height), parts=photos.fixture_parts(kind, w, h, d, '#F0F0F0'))
RADIATOR = fix('radiator', 'wall-2', 1.5, .45, .9, .5, .1)
VIEWS = [([-1.4, 1.5, -.8], [2, .6, .1]), ([-.6, 1.5, .5], [2, .6, .1]), ([0, 1.5, .9], [.4, 1.2, -1.5])]


class MeasureTest(unittest.TestCase):
    def shot(self, i, things=(RADIATOR,), **k): return photos.parse(camera(*VIEWS[i], things, **k))[0]
    def test_messages(self):
        good = camera(*VIEWS[0]); photos.parse(good)
        for k, v in dict(width=399, fx=0, position=[0, 1], right=[1, 1, 0], up=[0, 0, 0], forward=[float('nan'), 0, 0], depth='AAAA', depthWidth=True, jpeg=base64.b64encode(b'GIF89a').decode(), exposure='1').items():
            with self.assertRaises(ValueError, msg=k): photos.parse(dict(good, **{k: v}))
        with self.assertRaises(ValueError): photos.parse({k: v for k, v in good.items() if k != 'cx'})
        with self.assertRaises(ValueError): photos.parse(dict(good, jpeg=base64.b64encode(jpeg() + b'\0' * photos.MAX_JPEG).decode()))
    def test_radiator(self):
        for things, holes, views in ((RADIATOR,), 0, (0, 1)), ((RADIATOR,), .2, (0,)), ((RADIATOR,), .2, (1,)):
            shots = [self.shot(i, things, holes=holes) for i in views]; marks = [(n, [v * s / 1000 for v, s in zip(box_of(p, RADIATOR), (W, H, W, H))]) for n, p in enumerate(shots)]
            a, parts, text = photos.fixture(ROOM, shots, 'radiator', marks, '#F0EEE8'); lo, hi = geometry.bounds(parts); self.assertEqual(a['wall'], 'wall-2'); self.assertIn('depth measured', text)
            for x, y in zip((a['along'], a['height'], hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]), (1.5, .45, .9, .5, .1)): self.assertAlmostEqual(x, y, delta=.035, msg=text)
    def test_tilted_pipe(self):
        pipe = fix('pipe', 'wall-2', 2.6, 1.25, .05, 2.5, .05); p = photos.parse(camera([.4, 1.0, -.3], [2, 2.1, .9], (pipe,)))[0]; origin, ax, az = geometry.object_frame(ROOM, pipe['anchor'])
        ends = [p.project([origin[0] + ax[0] * s * .025 + az[0] * .05, y, origin[2] + ax[1] * s * .025 + az[1] * .05]) for y in (.8, 2.4) for s in (-1, 1)]; box = [min(e[0] for e in ends), min(e[1] for e in ends), max(e[0] for e in ends), max(e[1] for e in ends)]
        self.assertGreater(box[2] - box[0], 1.8 * abs(ends[1][0] - ends[0][0])); w, u0, u1, low, high, _, text = photos.measure(ROOM, [p], 'pipe', [(0, box)]); self.assertLess(u1 - u0, .08, text); self.assertAlmostEqual((u0 + u1) / 2, 2.6, delta=.03); self.assertAlmostEqual(high, 2.4, delta=.05)
    def test_refused_fixtures(self):
        p = self.shot(0); q = self.shot(2); f = lambda *a: photos.fixture(ROOM, [p, q], *a, '#F0F0F0')
        for kind, marks, why in (('radiator', [(0, [150, 120, 160, 128])], 'size'), ('air_conditioner', [(0, [0, 200, 200, 299])], 'wall'), ('boiler', [(1, [150, 60, 330, 260])], '')):
            with self.assertRaises(ValueError) as e: f(kind, marks)
            self.assertIn(why, str(e.exception))
        empty = photos.parse(dict(camera(*VIEWS[0]), depth=base64.b64encode(b'\0' * 15000).decode()))[0]
        with self.assertRaises(ValueError) as e: photos.fixture(ROOM, [empty], 'radiator', [(0, [150, 150, 250, 220])], '#F0F0F0')
        self.assertIn('depth is not known', str(e.exception))
    def test_next_to_a_window(self):
        parts = fix('vent', 'wall-2', .5, 1.5, .4, .3, .02); p = self.shot(1, (parts,)); box = [v * s / 1000 for v, s in zip(box_of(p, parts), (W, H, W, H))]; box[2] += 22       # the mark reaches over the frame of the window
        a, q, text = photos.fixture(ROOM, [p], 'vent', [(0, box)], '#F0F0F0'); self.assertIn('cut at window-1', text); self.assertEqual(geometry.placement_errors(ROOM, a, q), [])
    def region(self, photo, plane, s0, t0, s1, t1): return [photo.project(plane.at(s, t))[:2] for s, t in ((s0, t1), (s1, t1), (s1, t0), (s0, t0))]
    def test_texture(self):
        p = self.shot(0, ()); plane = photos.wall_plane(ROOM.walls['wall-2']); stripe = lambda s, t: tuple(min(255, max(0, int((v + 40 * (int(t / .1) % 2)) * (1.3 - .5 * s)))) for v in (150, 90, 60))      # stripes of 10 cm, lit from the left
        area = photos.region(p, self.region(p, plane, .2, .2, .7, .8), [plane], photos.holes(ROOM.walls['wall-2'])); data, w, h, text = photos.texture(p, picture(p, plane, stripe), area, '#8A6A50')
        self.assertAlmostEqual(w, 1.0, delta=.03); self.assertAlmostEqual(h, 1.2, delta=.03); self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n'); n = struct.unpack('>II', data[16:24]); import zlib
        i = data.index(b'IDAT'); raw = zlib.decompress(data[i + 4:i + 4 + struct.unpack('>I', data[i - 4:i])[0]]); rows = [raw[y * (n[0] * 3 + 1) + 1:(y + 1) * (n[0] * 3 + 1)] for y in range(n[1])]; self.assertEqual(rows[0], rows[-1]); self.assertEqual(rows[5][:3], rows[5][-3:])         # no seams
        mean = [sum(sum(photos.LINEAR[v] for v in r[k::3]) for r in rows) / (n[0] * n[1]) for k in range(3)]; self.assertEqual(['%02X' % photos.srgb(v) for v in mean][1:], ['6A', '50']); self.assertAlmostEqual(photos.srgb(mean[0]), 0x8A, delta=2)
        left, right = [sum(sum(r[a * 3:b * 3:3]) for r in rows) / (b - a) for a, b in ((0, n[0] // 8), (n[0] // 2 - n[0] // 8, n[0] // 2))]; self.assertAlmostEqual(left / right, 1, delta=.03)      # the light is gone
        changes = sum(abs(rows[y][30] - rows[y + 2][30]) > 12 for y in range(0, n[1] // 2 - 2)); self.assertGreater(changes, 4)                                                                      # the stripes are not
    def test_refused_regions(self):
        plane = photos.wall_plane(ROOM.walls['wall-2']); holes = photos.holes(ROOM.walls['wall-2']); p = self.shot(0); clean = self.shot(0, ())
        for photo, area, why in ((p, (1.1, .2, 1.9, .7), 'in front'), (clean, (.5, 1, 1.5, 1.8), 'window'), (clean, (.2, .2, .25, .25), 'smaller')):
            with self.assertRaises(ValueError) as e: photos.region(photo, self.region(photo, plane, *area), [plane], holes)
            self.assertIn(why, str(e.exception))
        area = photos.region(clean, self.region(clean, plane, .2, .2, .7, .8), [plane])
        for color, why in (((255, 255, 250), 'overexposed'), ((2, 2, 2), 'black')):
            with self.assertRaises(ValueError) as e: photos.texture(clean, picture(clean, plane, lambda s, t: color), area, '#808080')
            self.assertIn(why, str(e.exception))
    def test_real_jpeg(self):
        path = os.path.join('/tmp', 'rv_test_%d.jpg' % os.getpid()); self.addCleanup(os.remove, path)
        with open(path, 'wb') as f: f.write(base64.b64decode(REAL))
        self.assertEqual(photos.jpeg_size(base64.b64decode(REAL)), (48, 32))
        try: w, h, step, rows = photos.decode(path)
        except ValueError as e:
            if 'no program' in str(e): self.skipTest(str(e))
            raise
        self.assertEqual((w, h, len(rows)), (48, 32, 32)); top, bottom = rows[1][:3], rows[-2][:3]; self.assertTrue(top[2] > 200 > 60 > top[0], list(top)); self.assertTrue(bottom[0] > 200 > 60 > bottom[2], list(bottom))        # red above, blue below
    def test_result_check(self):
        o = {'bed-1': bed(x=0, z=.4, yaw=0)}; ok = dict(surfaces={'floor': dict(color='#112233', material='wood', texture=None)}, objects={'bed-1': dict(colors=dict(A='#112233'), material='fabric')}, fixtures=[dict(type='radiator', name='R', color='#FFFFFF', marks=[dict(photo=1, box=[1, 2, 3, 4])])], light='x')
        self.assertEqual(photos.result_errors(ok, ROOM, o, 2), [])
        def bad(path, v):
            d = copy.deepcopy(ok); x = d
            for k in path[:-1]: x = x[k]
            x[path[-1]] = v; self.assertTrue(photos.result_errors(d, ROOM, o, 2), path)
        for path, v in ((('x',), 1), (('surfaces', 'nope'), {}), (('surfaces', 'floor', 'color'), 'red'), (('surfaces', 'floor', 'material'), 'gold'), (('surfaces', 'floor', 'texture'), dict(photo=3, corners=[[0, 0]] * 4)), (('surfaces', 'floor', 'texture'), dict(photo=1, corners=[[0, 0], [1, 1]])),
                        (('surfaces', 'floor', 'texture'), dict(photo=1, corners=[[0, 0], [1, 1], [2, 2], [5000, 1]])), (('objects', 'bed-2'), {}), (('objects', 'bed-1', 'colors'), dict(Z='#112233')), (('fixtures', 0, 'type'), 'lamp'), (('fixtures', 0, 'marks'), []), (('fixtures', 0, 'marks', 0, 'box'), [3, 2, 1, 4]), (('fixtures', 0, 'name'), 'a\nb'), (('fixtures',), 5), (('light',), 5)): bad(path, v)


class ScanTest(Paired):
    def setUp(self):
        super().setUp(); self.upload(copy.deepcopy(small()), title='Den', content=dict(upsert=[bed(x=0, z=.4, yaw=0)])); self.addCleanup(setattr, photos, 'decode', photos.decode)
        self.shots = [camera(*v, (RADIATOR,)) for v in VIEWS[:2]]; first = photos.parse(self.shots[0])[0]; plane = photos.wall_plane(ROOM.walls['wall-2']); photos.decode = lambda path: picture(first, plane, lambda s, t: (150 + 40 * (int(t / .1) % 2), 90, 60))
        corners = [[round(1000 * a / s, 1) for a, s in zip(first.project(plane.at(*c)), (W, H))] for c in ((.2, .8), (.7, .8), (.7, .2), (.2, .2))]
        self.result = dict(surfaces={'wall-2': dict(color='#8A6A50', material='brick', texture=dict(photo=1, corners=corners)), 'floor': dict(color='#998877', material='wood', texture=None)}, objects={'bed-1': dict(colors=dict(A='#335577'), material='fabric')},
                           fixtures=[dict(type='radiator', name='Old radiator', color='#F0EEE8', marks=[dict(photo=i + 1, box=box_of(photos.parse(s)[0], RADIATOR)) for i, s in enumerate(self.shots)])], light='Lamp\non the left')
    @property
    def den(self): return self.b.spaces['den']
    def send(self, keep=False, count=None, wait=True):
        s, d = self.post('/scan', dict(room='den', action='begin', count=count or len(self.shots), keep=keep)); self.assertEqual(s, 202, d); scan = d['scan']
        for i, p in enumerate(self.shots): self.assertEqual(self.post('/photo', dict(p, room='den', scan=scan, index=i + 1)), (200, dict(ok=True)))
        r = self.post('/scan', dict(room='den', action='finish', scan=scan))
        if wait and r[0] == 202: self.b.scans.thread.join(30)
        return r
    def files(self): return sorted(os.listdir(os.path.join(self.home, 'work', 'scan')))
    def test_everything(self):
        self.script([dict(file='result.json', write=self.result, text='A radiator.')]); first = self.sync(room='den'); self.assertIsNone(first['scan']); self.assertEqual(self.send()[0], 202); d = self.sync(first['rev'], first['epoch'], first['history_rev'], room='den')
        self.assertEqual(d['scan']['state'], 'done', d['scan']); looks = {x['id']: x['finish'] for x in d['looks']}; self.assertEqual((looks['floor']['pattern'], looks['wall-2']['pattern'], looks['wall-2']['color']), ('paint', 'photo', '#8A6A50'))
        o = {x['id']: x for x in d['objects']}; self.assertEqual((o['bed-1']['parts'][0]['color'], o['bed-1']['material']), ('#335577', 'fabric')); self.assertTrue(o['radiator-1']['fixed']); self.assertEqual(o['radiator-1']['name'], 'Old radiator'); self.assertAlmostEqual(o['radiator-1']['anchor']['along'], 1.5, delta=.03)
        s, path = self.post('/texture', dict(room='den', id=looks['wall-2']['texture'])); self.assertEqual(s, 200)
        with open(path, 'rb') as f: self.assertEqual(f.read(4), b'\x89PNG')
        for i in ('../room', 'f' * 16, None): self.assertEqual(self.post('/texture', dict(room='den', id=i))[0], 404)
        self.assertEqual(self.files(), []); self.assertEqual((d['history'][0]['source'], d['history'][0]['state']), ('scan', 'done')); c = self.calls()[0]; self.assertIn('--no-session-persistence', c['args']); self.assertNotIn('--resume', c['args']); self.assertIn('Edit(./result.json)', c['args'])
        self.assertEqual(os.path.realpath(c['cwd']), os.path.realpath(self.home + '/work/scan')); self.assertIn('photo_02.jpg', c['prompt']); self.assertIn('- bed-1 in [', c['prompt'] + '- bed-1 in ['); self.assertIn('wall-2 in [', c['prompt'])
        # The result belongs to the room: it survives a restart, the fixture is not dragged, but voice can replace it.
        self.start(); self.b.auth.started -= 10; self.assertIn('radiator-1', self.den.store.objects); self.assertEqual(self.post('/move', dict(room='den', id='radiator-1', to=dict(along=1, height=.5)))[0], 409)
        new = copy.deepcopy(self.den.store.objects['radiator-1']); new['parts'] = photos.fixture_parts('radiator', .8, .4, .1, '#222222'); self.script([dict(), dict(write=dict(upsert=[new]), text='New radiator.')]); self.assertEqual(self.command(room='den')['state'], 'done'); self.assertIn('original look: brick, #8A6A50 with a texture', open(self.b.system_prompt).read())
        self.assertEqual(self.den.store.objects['radiator-1']['parts'][0]['color'], '#222222')
    def test_keep(self):
        self.script([dict(file='result.json', write=self.result)]); self.send(keep=True); k = os.listdir(self.home + '/rooms/den/photos'); self.assertEqual(len(k), 1); self.assertEqual(sorted(os.listdir(self.home + '/rooms/den/photos/' + k[0])), ['photo_01.jpg', 'photo_01.json', 'photo_02.jpg', 'photo_02.json']); self.assertEqual(self.files(), [])
    def test_second_attempt_and_failure(self):
        self.script([dict(file='result.json', write='{oops'), dict(file='result.json', write=self.result)]); self.send(); self.assertEqual(self.b.scans.job['state'], 'done'); self.assertIn('not valid JSON', self.calls()[1]['prompt']); self.assertIn('photo_01.jpg', self.calls()[1]['prompt'])
        rev = self.den.store.rev
        for turns in ([dict(text='I see a room.')], [dict(error='Limit reached')], [dict(file='result.json', write=dict(self.result, evil=1))]):
            n = len(self.calls()); self.script([dict()] * n + turns); self.send(); self.assertEqual(self.b.scans.job['state'], 'error'); self.assertIn('keeps the colours', self.b.scans.job['text']); self.assertEqual((self.den.store.rev, self.files()), (rev, []))
    def test_changed_meanwhile(self):
        self.script([dict(sleep=1, file='result.json', write=self.result)]); self.send(wait=False); self.assertEqual(self.post('/scan', dict(room='den', action='begin', count=1, keep=False))[0], 409); self.assertEqual(self.post('/move', dict(room='den', id='bed-1', to=dict(x=.1, z=.4)))[0], 200); self.b.scans.thread.join()
        o = self.den.store.objects; self.assertEqual((o['bed-1']['anchor']['x'], o['bed-1']['parts'][0]['color']), (.1, '#888888')); self.assertIn('radiator-1', o)
    def test_refused_requests(self):
        p = dict(self.shots[0], room='den', scan='x', index=1); self.assertEqual(self.post('/photo', p)[0], 409)
        for k in (dict(count=0), dict(count=25), dict(count=True), dict(keep=1), dict(action='x')): self.assertEqual(self.post('/scan', dict(dict(room='den', action='begin', count=1, keep=False), **k))[0], 400, k)
        port, body = self.serve(), json.dumps(dict(p, pad='x' * 100000)).encode()
        def ask(): c = http.client.HTTPConnection('127.0.0.1', port, timeout=5); c.request('POST', '/photo', body, self.phone.headers('/photo', body)); return c.getresponse().status
        self.assertEqual(ask(), 413); scan = self.post('/scan', dict(room='den', action='begin', count=2, keep=False))[1]['scan']; self.assertEqual(ask(), 409)          # big messages are read only while photos are expected
        for i in (0, 3, '1', None): self.assertEqual(self.post('/photo', dict(p, scan=scan, index=i))[0], 400)
        self.assertEqual(self.post('/photo', dict(p, scan=scan, jpeg='AAAA'))[0], 400); self.assertEqual(self.post('/photo', dict(p, scan=scan))[0], 200); self.assertIn('1 of 2', self.post('/scan', dict(room='den', action='finish', scan=scan))[1]['message']); self.assertEqual(self.files(), ['photo_01.jpg'])
        self.b.scans.expire(self.b.scans.job); self.assertEqual((self.files(), self.b.scans.job['state']), ([], 'error')); self.assertEqual(self.calls(), [])
        with open(self.home + '/work/scan/photo_01.jpg', 'w') as f: f.write('left over')
        self.start(); self.assertEqual(self.files(), [])
    def test_colours_survive_a_lost_state(self):
        look = dict(objects.complete_look(dict(pattern='photo', texture='0' * 16, color='#8A6A50', material='brick', length=1, width=1))); self.assertEqual(self.upload(copy.deepcopy(small('copy')), content=dict(upsert=[], looks={'wall-2': look, 'nope': look, 'floor': 5}))[0], 200)
        self.assertEqual({k: (v['pattern'], v['color']) for k, v in self.b.spaces['copy'].store.looks.items()}, {'wall-2': ('paint', '#8A6A50')})


del Paired
if __name__ == '__main__':
    unittest.main(warnings='ignore')
