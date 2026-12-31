"""python3 bridge/tests/test_plan.py   (the plan as PDF; reading the text back needs pdftotext of poppler)"""
import json, logging, math, os, re, shutil, subprocess, sys, tempfile, unittest, zlib

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from test_bridge import DATA, ROOM, Base, bed, shelf
from test_rooms import small
import geometry, pictures, plan, rooms
from scripts import join, visual


def shape(name, points, doors=(), windows=(), turn=0, height=2.7):
    """A room with these corners, clockwise seen from above; openings are (wall, from, to, bottom, top, passage?)."""
    c, s, n = math.cos(math.radians(turn)), math.sin(math.radians(turn)), len(points); r = lambda p: [round(p[0] * c - p[1] * s, 4), round(p[0] * s + p[1] * c, 4)]; p = [r(q) for q in points]
    walls = [dict(id='wall-%d' % (i + 1), a=p[i], b=p[(i + 1) % n], mount=True, color='#E0DCD0') for i in range(n)]
    def cut(kind, items):
        for j, (w, u0, u1, low, high, *passage) in enumerate(items):
            a, b = p[w], p[(w + 1) % n]; l = math.dist(a, b); at = lambda u: [a[k] + (b[k] - a[k]) * u / l for k in (0, 1)]
            yield dict(dict(id='%s-%d' % (kind, j + 1), a=at(u0), b=at(u1), bottom=low, top=high), **(dict(open=True) if passage else {}))
    return small(name, height=height, interior=p, floor=p, free=p, walls=[dict(id=w['id'], a=w['a'], b=w['b']) for w in walls], surfaces=walls, doors=list(cut('door', doors)), windows=list(cut('window', windows)))


ELL = shape('ell', [(-3.1, -2.4), (2.9, -2.4), (2.9, .3), (.6, .3), (.6, 2.7), (-3.1, 2.7)], [(4, 1.2, 2.05, 0, 2.07), (3, .5, 1.6, 0, 2.4, 1)], [(0, .8, 2.3, .9, 2.3), (1, .6, 1.9, 0, 2.3)], turn=17)
BAY = shape('bay', [(-4, -3), (2.4, -3), (4, -1.4), (4, 3), (-4, 3)], [(3, 6, 6.9, 0, 2.1)], [(1, .5, 1.7, .8, 2.2)], height=3.1)


class Chains(plan.Drawing):
    """Notes the numbers of every chain."""
    def chain(self, base, d, n, marks, k, offset, start=0.0, step=10):
        m = plan.merge(marks); before = len(self.said); super().chain(base, d, n, marks, k, offset, start, step); self.chains.append((round((m[-1] - m[0]) * 1000), self.said[before:]))
    def make(self):
        self.said, self.chains, write = [], [], self.pdf.text; self.pdf.text = lambda x, y, t, *a, **k: (self.said.append(t), write(x, y, t, *a, **k))[1]; return super().make()


class PlanTest(Base):
    def space(self, data, items=(), title='Гостиная'):
        path = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, path, True); s = rooms.RoomSpace.create(path + '/r', data, dict(title=title, version='abcdef01')); self.assertEqual(s.store.seed(dict(upsert=list(items))), []); return s
    def drawing(self, s):
        d = Chains(s.meta['title'], s.room, list(s.store.objects.values()), s.store.trims, s.store.doors, '1.1.2026'); d.passages = [x['id'] for x in s.data['doors'] if x.get('open')]; return d, d.make()
    def text(self, data):
        if not shutil.which('pdftotext'): self.skipTest('needs pdftotext')
        with tempfile.NamedTemporaryFile(suffix='.pdf') as f: f.write(data); f.flush(); r = subprocess.run(['pdftotext', '-layout', f.name, '-'], capture_output=True, timeout=30); self.assertEqual((r.returncode, r.stderr), (0, b'')); return r.stdout.decode()

    def test_file(self):
        data = plan.draw(self.space(DATA)); self.assertTrue(data.startswith(b'%PDF-1.')); self.assertTrue(data.rstrip().endswith(b'%%EOF')); self.assertLess(len(data), 100000)
        start = int(re.search(rb'startxref\s+(\d+)', data).group(1)); self.assertEqual(data[start:start + 4], b'xref')
        for n, at in enumerate(re.findall(rb'(\d{10}) \d{5} n', data), 1): self.assertTrue(data[int(at):].startswith(b'%d 0 obj' % n), n)
        self.assertEqual(data.count(b'/Type /Page '), 2); self.assertIn(b'/MediaBox [0 0 1190.55 841.89]', data)          # A3 across: 420 x 297 mm
        for m in re.finditer(rb'/FlateDecode[^>]*>>\s*stream\r?\n', data): zlib.decompressobj().decompress(data[m.end():])

    def test_text(self):
        t = self.text(plan.draw(self.space(DATA, [dict(shelf(), name='Полка «ЛАКК», белая'), dict(bed(), name='Кровать')])))
        for word in ('Гостиная', 'Полка «ЛАКК», белая', 'Кровать', 'Floor plan 1:25', 'Sections with wall elevations 1:50', 'View A', 'View D', 'phone scan', 'check them on site', '150 mm thick by convention', 'Sheet 2 of 2', '±0.000', '+%.3f' % ROOM.height): self.assertIn(word, t)

    def test_numbers(self):
        for data in (DATA, small(), ELL, BAY):
            d, _ = self.drawing(self.space(data)); self.assertGreater(len(d.chains), 8)
            for length, said in d.chains: self.assertLessEqual(abs(sum(map(int, said)) - length), 5, (data['name'], said))      # the parts add up to the whole
        d, data = self.drawing(self.space(ELL)); numbers = [s for _, s in d.chains]; self.assertIn(['800', '1500', '3700'], numbers); self.assertIn(['600', '1300', '800', '500', '1100', '800'], numbers); self.assertIn(['900', '1400', '400'], numbers); self.assertIn(['6000'], numbers)
        self.assertIn('Area 25.1 m²', d.said); self.assertTrue(any(t.startswith('Passage ') and '1100 wide, 2400 high' in t for t in d.said)); self.assertEqual([g['name'] for g in d.groups], list('ABCD'))
        d, _ = self.drawing(self.space(BAY)); self.assertEqual(len(d.groups), 5); self.assertIn(['500', '1200', '560'], [s for _, s in d.chains])

    def test_elevations_show_what_hangs_there(self):
        s = self.space(small(), [dict(shelf(along=1.5, height=1.2), id='s', anchor=dict(to='wall', wall='wall-3', along=1.5, height=1.2))]); lo, hi = geometry.bounds(s.store.objects['s']['parts']); d, _ = self.drawing(s)
        low = round((1.2 + lo[1]) * 1000); self.assertIn('%d, C' % low, d.said); marks = [[int(x) for x in said] for _, said in d.chains]; self.assertTrue(any(len(m) == 3 and m[1] == round((hi[0] - lo[0]) * 1000) and sum(m) == 4000 for m in marks), marks)

    def test_many_objects_and_strange_names(self):
        items = [dict(bed(x=0, z=.4, yaw=0), id='b%d' % i, name=['x' * 80, '\u4f60\u597d', 'a (b) \\ c', 'é 🛏'][i % 4][:60]) for i in range(60)]; t = self.text(plan.draw(self.space(small(), items, title='Den (1) \\'))); self.assertIn('List of things', t); self.assertIn('a (b) \\ c', t); self.assertIn('Den (1) \\', t)

    def test_other_scripts(self):
        for text, printed in (('Полка (LACK) 1,20', 'Полка (LACK) 1,20'), ('שולחן עבודה 120 ס"מ (לבן)', '(ןבל) מ"ס 120 הדובע ןחלוש'), ('Shelf שלום 12 abc', 'Shelf 12 םולש abc'), ('מדף IKEA LACK 1.20 לבן', 'ןבל IKEA LACK 1.20 ףדמ'), ('שָׁלוֹם', 'םולש'), ('', '')): self.assertEqual(visual(text), printed)
        self.assertEqual(join('طاولة'), '\ufec3\ufe8e\ufeed\ufedf\ufe94'); self.assertEqual(join('الأريكة')[:3], '\ufe8d\ufef7\ufead'); self.assertEqual(join('شَاي'.replace('\u064e', '')), '\ufeb7\ufe8e\ufef1'); self.assertEqual(visual('طاولة'), join('طاولة')[::-1])
        names = ['שולחן עבודה', 'طاولة خشبية', '白色书架 120 cm', 'Çalışma masası', 'Étagère größe', 'Estantería']; data = plan.draw(self.space(small(), [dict(bed(x=0, z=.4, yaw=0), id='n%d' % i, name=n) for i, n in enumerate(names)], title='客厅')); self.assertIn(b'/UniGB-UCS2-H', data)
        self.assertNotIn(b'STSong', plan.draw(self.space(small()))); t = re.sub('[\u200e\u200f\u202a-\u202e\u2066-\u2069]', '', self.text(data))
        for n in names + ['客厅']: self.assertIn(n, t)

    def test_scales(self):
        for size, scale in ((1.5, 25), (4, 50), (8, 100), (18, 200)):
            d, _ = self.drawing(self.space(shape('hall', [(-size, -size), (size, -size), (size, size), (-size, size)]))); self.assertEqual(d.scale, scale)

    def test_bridge(self):
        self.pair(); self.assertIs(self.sync()['renderer']['plan'], True); self.s.store.seed(dict(upsert=[shelf()])); job = self.sync()['render']; s, a = self.post('/plan', dict(room=ROOM.name)); self.assertEqual(s, 200, a)
        i, = self.post('/renders', dict(room=ROOM.name))[1]['items']; self.assertEqual((i['name'], i['what'], i['by']), (a['name'], 'plan', 'Room Viewer')); self.assertEqual(self.sync()['render'], job); self.assertEqual(self.calls(), [])       # no assistant, and a running render stays visible
        for small_one in (True, False): s, path = self.post('/file', dict(room=ROOM.name, name=i['name'], small=small_one)); self.assertEqual((s, os.path.getsize(path)), (200, i['size']))
        self.assertEqual(self.post('/plan', dict(room='nowhere'))[0], 409); self.assertEqual(self.post('/discard', dict(room=ROOM.name, name=i['name']))[0], 200); self.assertEqual([f for f in os.listdir(self.s.path + '/renders') if not f.startswith('small')], [])
        self.addCleanup(setattr, plan, 'draw', plan.draw); plan.draw = lambda s: 1 / 0; self.assertIn('could not be drawn', self.post('/plan', dict(room=ROOM.name))[1]['message']); self.assertEqual(pictures.gallery(self.s), [])


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s') if '-v' in sys.argv else logging.disable(logging.CRITICAL)
    unittest.main(warnings='ignore')
