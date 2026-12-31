"""Builds and renders a furnished room with the real Blender. Skipped when Blender is not installed.

    python3 bridge/tests/test_blender.py                      (Blender from Applications or the PATH)
    RV_BLENDER=/path/to/blender python3 bridge/tests/test_blender.py
"""
import logging, os, shutil, struct, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
import objects, renders, rooms
from test_bridge import DATA, bed, shelf
from test_rooms import small


class BlenderTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.home, True)
        self.r = renders.Renderer('renders', os.environ.get('RV_BLENDER')); self.r.fast_video = False
        if self.r.check(): self.skipTest(self.r.check())
    def run_job(self, data, what, changes, **k):
        s = rooms.RoomSpace.create(self.home + '/' + data['name'], rooms.clean(data), dict(title='Test', version='00000000'))
        self.assertEqual(objects.changes_errors(s.room, changes, []), []); s.store.apply(changes, {})
        self.assertIsNone(self.r.start(s, what, samples=1, **k)); self.r.thread.join(); self.assertEqual(self.r.job['state'], 'done', self.r.job['text'])
        path = self.r.files[self.r.job['id']]; self.assertTrue(os.path.getsize(path[:path.rindex('.')] + '.blend') > 20000); return path
    def test_everything(self):
        style = dict(profile='cove', height=.1, depth=.05, color='#FFFFFF'); walls = [s['id'] for s in DATA['surfaces'] if s['mount']]
        surfaces = {w: dict(pattern=p, color='#886644') for w, p in zip(walls + ['floor'], ('paint', 'concrete', 'tile', 'brick', 'stripes', 'paint', 'wood'))}
        path = self.run_job(DATA, 'image', dict(upsert=[bed(), shelf()], surfaces=surfaces, cornice={w: style for w in walls}, baseboard={w: style for w in walls}, doors=dict(door=dict(style='glazed', color='#885522'))),
                            view=dict(position=[1.2, 1.5, -1.2], direction=[-.86, -.18, .5], fov=62, aspect=.5))
        with open(path, 'rb') as f: head = f.read(24)
        self.assertEqual(struct.unpack('>II', head[16:24]), (960, 1920))
    def test_photo_textures_and_preview(self):
        import photos
        d = rooms.clean(small()); s = rooms.RoomSpace.create(self.home + '/den', d, dict(title='Test', version='00000000')); rgb = b''.join(bytes((200, 40, 40) if (x // 8 + y // 8) % 2 else (40, 40, 200)) for y in range(64) for x in range(64)); s.add_textures({'a' * 16: photos.png(64, 64, rgb)})
        b = bed(x=0, z=.4, yaw=0); b['parts'][0]['texture'] = dict(id='a' * 16, size=[.5, .5]); missing = dict(bed(x=0, z=-.9, yaw=0), id='bed-2'); missing['parts'][0].update(size=[1, .3, .6], offset=[0, .15, 0], texture=dict(id='b' * 16, size=[.5, .5]))
        self.assertEqual(s.store.apply_scan({'floor': dict(pattern='photo', texture='a' * 16, color='#784078', material='tile', length=1.0, width=1.0), 'wall-1': dict(pattern='photo', texture='c' * 16, color='#C0C0A0', material='brick', length=1.0, width=1.0)}, {}, {'bed-1': b, 'bed-2': missing}, 0), [])
        import base64, test_scans
        os.makedirs(s.path + '/views')
        with open(s.path + '/views/window-1.jpg', 'wb') as f: f.write(base64.b64decode(test_scans.REAL))
        self.assertIsNone(self.r.start(s, 'preview', samples=1, light='evening')); self.r.thread.join(); self.assertEqual(self.r.job['state'], 'done', self.r.job['text']); path = self.r.files[self.r.job['id']]
        with open(path, 'rb') as f: data = f.read()
        self.assertEqual(photos.jpeg_size(data), (1000, 624)); self.assertLess(len(data), 700000); self.assertFalse(os.path.exists(path[:-4] + '.blend')); self.keep = path
        if os.environ.get('RV_KEEP'): shutil.copy(path, os.environ['RV_KEEP'])
    def test_same_camera_as_the_photo(self):
        """The view of the model for the assistant: every corner of a red box lies where Camera.project() has it, with roll and a centre off the middle."""
        try: from PIL import Image
        except ImportError: self.skipTest('needs Pillow')
        import math, time, frames
        s = rooms.RoomSpace.create(self.home + '/den', rooms.clean(small()), dict(title='Test', version='00000000')); b = bed(x=.5, z=.6, yaw=30); b['parts'] = [dict(shape='box', size=[.5, .6, .4], offset=[0, .3, 0], color='#FF0000')]; c, e = s.store.check(dict(upsert=[b])); self.assertEqual(e, []); s.store.apply(c, {})
        cross = lambda a, b: [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; unit = lambda v: [x / math.sqrt(sum(y * y for y in v)) for x in v]
        p, roll = [-.6, 1.5, -.9], math.radians(12); f = unit([1.0, -1.1, 1.3]); r = unit(cross(f, [0, 1, 0])); u = cross(r, f); r, u = [math.cos(roll) * a + math.sin(roll) * b for a, b in zip(r, u)], [math.cos(roll) * b - math.sin(roll) * a for a, b in zip(r, u)]
        camera = frames.Camera(dict(width=1200, height=1600, fx=1150.0, fy=1150.0, cx=640.0, cy=770.0, position=p, right=r, up=u, forward=f)); t0 = time.time()
        self.assertIsNone(self.r.start(s, 'preview', dict(camera=camera.d), samples=16)); self.r.thread.join(); self.assertEqual(self.r.job['state'], 'done', self.r.job['text']); path = self.r.files[self.r.job['id']]; image = Image.open(path).convert('RGB'); print('\n%.1f s, %s, %d KB' % (time.time() - t0, image.size, os.path.getsize(path) // 1024)); self.assertEqual(image.size, (750, 1000))
        if os.environ.get('RV_KEEP'): shutil.copy(path, os.environ['RV_KEEP'])
        red = [(x, y) for y in range(image.size[1]) for x in range(image.size[0]) for v in [image.getpixel((x, y))] if v[0] > 60 and v[0] > 2.5 * max(v[1:])]; self.assertGreater(len(red), 2000)
        a = math.radians(30); corners = [camera.project([.5 + x * math.cos(a) + z * math.sin(a), y, .6 - x * math.sin(a) + z * math.cos(a)]) for x in (-.25, .25) for y in (0, .6) for z in (-.2, .2)]
        for k, n in ((0, 750), (1, 1000)):
            for pick in (min, max): self.assertAlmostEqual(pick(q[k] for q in red), pick(q[k] for q in corners) * n, delta=4)
    def test_changed_room(self):
        """A moved wall, a corner cut off, a new door, a passage and a partition: the program has cut the holes, Blender builds from the same data."""
        d = rooms.clean(small()); s = rooms.RoomSpace.create(self.home + '/den', d, dict(title='Test', version='00000000'))
        for room in (dict(move={'wall-3': .6}), dict(openings={'door-2': dict(kind='door', wall='wall-3', along=[.4, 1.3], bottom=0, top=2.05), 'way': dict(kind='passage', wall='wall-4', along=[.6, 1.8], bottom=0, top=2.2)})):
            c, errors = s.store.check(dict(room=room)); self.assertEqual(errors, []); s.store.apply(c, {})
        self.assertIsNone(self.r.start(s, 'image', samples=int(os.environ.get('RV_SAMPLES', 1)), view=dict(position=[1.7, 1.6, -1.2], direction=[-.65, -.15, .75], fov=80, aspect=.5))); self.r.thread.join(); self.assertEqual(self.r.job['state'], 'done', self.r.job['text'])
        path = self.r.files[self.r.job['id']]; self.assertTrue(os.path.getsize(path[:path.rindex('.')] + '.blend') > 20000)
        if os.environ.get('RV_KEEP'): shutil.copy(path, os.environ['RV_KEEP'])
    def test_scanned_room_export(self): self.run_job(small(), 'blend', dict(upsert=[bed(x=0, z=.4, yaw=0)]))
    def test_open_passage(self): d = small('hall'); d['doors'][0]['open'] = True; self.run_job(d, 'blend', {})


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    unittest.main(warnings='ignore')
