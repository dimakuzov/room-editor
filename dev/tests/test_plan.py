"""python3 dev/tests/test_plan.py   The plan as PDF: the four finished scripts, each alone from a temporary file. Needs numpy; reading the text back needs
pdftotext of poppler. KEEP=/folder keeps the PDFs. Fonts are taken from this computer: what it does not have is skipped."""
import glob, json, math, os, re, shutil, subprocess, sys, tempfile, unittest, zlib

HERE = os.path.dirname(os.path.abspath(__file__)); DEV = os.path.dirname(HERE); SCRIPTS = os.path.join(DEV, '..', 'skills', 'room-from-glb', 'scripts'); sys.path[:0] = [DEV, HERE, DEV + '/scripts']; sys.dont_write_bytecode = True
import plan_pdf, roomlib as R
from test_scripts import L, STUDIO, box

STEPS = ('plan_floor', 'plan_walls', 'plan_list', 'plan_pdf')
BAY = dict(name='bay', height=3.1, outline=[[-4, -3], [2.4, -3], [4, -1.4], [4, 3], [-4, 3]], objects=[], openings=[dict(id='w', kind='window', wall='wall-2', along=[.5, 1.7], bottom=.8, top=2.2), dict(id='d', kind='door', wall='wall-4', along=[6, 6.9], bottom=0, top=2.1)])


def turned(d, angle):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle)); d = json.loads(json.dumps(d)); d['outline'] = [[round(x * c - z * s, 4), round(x * s + z * c, 4)] for x, z in d['outline']]; d['objects'] = [o for o in d['objects'] if o['anchor']['to'] == 'wall']; return d


def thing(i, name, x=0, z=0): return dict(id=i, name=name, anchor=dict(to='floor', x=x, z=z, yaw=0), parts=[box(.5, .5, .5)])


class Plan(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
    def run_script(self, name, *more, ok=True):
        alone = tempfile.mkdtemp(); shutil.copy(os.path.join(SCRIPTS, name + '.py'), alone + '/x.py'); r = subprocess.run([sys.executable, '-B', alone + '/x.py', self.d, *more], capture_output=True, text=True, cwd='/'); shutil.rmtree(alone); self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr); self.assertNotIn('Traceback', r.stderr); return r.stdout + r.stderr
    def make(self, room, *more):
        """(what was said, the drawing, the PDF)"""
        self.assertEqual(R.room_errors(room), [])
        with open(self.d + '/room.json', 'w') as f: json.dump(room, f)
        said = ''.join(self.run_script(s, *(more if s == 'plan_pdf' else ())) for s in STEPS); data = open(self.d + '/plan.pdf', 'rb').read(); keep = os.environ.get('KEEP'); keep and shutil.copy(self.d + '/plan.pdf', '%s/%s.pdf' % (keep, self.id().split('.')[-1])); return said, json.load(open(self.d + '/plan.json')), data
    def text(self):
        if not shutil.which('pdftotext'): self.skipTest('needs pdftotext')
        r = subprocess.run(['pdftotext', '-layout', self.d + '/plan.pdf', '-'], capture_output=True); self.assertEqual((r.returncode, r.stderr), (0, b'')); return re.sub('[\u200e\u200f\u202a-\u202e\u2066-\u2069]', '', r.stdout.decode())
    @staticmethod
    def texts(plan): return [e['text'] for s in plan['sheets'] for e in s['draw'] if 'text' in e]
    @staticmethod
    def chains(plan):
        """The numbers of every chain: texts of one size that follow each other with only lines between them."""
        out = []
        for s in plan['sheets']:
            new = True
            for e in s['draw']:
                if 'points' in e and e.get('line') == .13 and not e.get('close', True) and len(e['points']) == 2: new = True
                if e.get('text', '').isdigit() and e['align'] == 'center' and e['size'] in (2.3, 2.3 * .85): out = out + [[]] if new else out; out[-1].append(int(e['text'])); new = False
        return out
    def test_file(self):
        said, plan, data = self.make(L); self.assertIn('2 sheets A3', said); self.assertTrue(data.startswith(b'%PDF-1.')); self.assertTrue(data.rstrip().endswith(b'%%EOF')); self.assertLess(len(data), 200000); start = int(re.search(rb'startxref\s+(\d+)', data).group(1)); self.assertEqual(data[start:start + 4], b'xref')
        for n, at in enumerate(re.findall(rb'(\d{10}) 00000 n', data), 1): self.assertTrue(data[int(at):].startswith(b'%d 0 obj' % n), n)
        self.assertEqual(data.count(b'/Type /Page '), 2); self.assertIn(b'/MediaBox [0 0 1190.55 841.89]', data)
        for m in re.finditer(rb'/FlateDecode[^>]*>>\s*stream\n', data): zlib.decompressobj().decompress(data[m.end():])
        for word in ('Sofa', 'Round table', 'Floor plan 1:25', 'Sections with wall elevations 1:50', 'View A', 'View D', 'phone scan', 'check them on site', '150 mm thick by convention', 'Sheet 2 of 2', '±0.000', '+2.550', 'Area 18.7 m', 'Door C, 900 wide, 2050 high', 'sill at 900', '2100 × 900 × 820', '1580, A'): self.assertIn(word, self.text())
    def test_numbers(self):
        """Every chain adds up to the outer size of its side."""
        for room in (L, STUDIO, BAY, turned(L, 17), turned(BAY, -40)):
            _, plan, _ = self.make(room); c = self.chains(plan); self.assertGreater(len(c), 8); r = R.Room(room); every = {round(w.length * 1000) for w in r.walls} | {round(r.height * 1000)}
            for a in c: self.assertTrue(any(abs(sum(a) - v) <= 10 for v in every | {sum(b) for b in c if len(b) == 1}), (room['name'], a))
        _, plan, _ = self.make(L); c = self.chains(plan); self.assertIn([600, 1200, 600, 1900], c); self.assertIn([2400, 1900], c); self.assertIn([700, 1000, 3800], c); self.assertIn([1580, 40, 930], c)
        _, a, _ = self.make(turned(L, 17)); self.assertEqual(sorted(map(tuple, self.chains(a))), sorted(map(tuple, c)))          # drawn level again
        _, plan, _ = self.make(BAY); self.assertEqual(len([t for t in self.texts(plan) if t.startswith('View ')]), 5); self.assertIn([500, 1200, 560], self.chains(plan))
    def test_scales(self):
        for size, scale in ((1.5, 25), (4, 50), (8, 100), (18, 200)):
            _, plan, _ = self.make(dict(name='hall', height=2.5, outline=[[-size, -size], [size, -size], [size, size], [-size, size]], objects=[])); self.assertEqual(plan['scale'], scale)
    def test_many_things(self):
        off = dict(thing('off', 'Hidden thing'), enabled=False); lamp = dict(id='lamp', name='Lamp', anchor=dict(to='ceiling', x=0, z=0), parts=[dict(shape='cylinder', radius=.2, length=.3, offset=[0, -.15, 0], color='#FFFFFF')])
        _, plan, _ = self.make(dict(L, name='Den (1) \\', objects=[off, lamp] + [thing('b%d' % i, ['x' * 80, 'a (b) \\ c', 'été \t zone'][i % 3], x=-1) for i in range(60)])); t = self.text()
        for w in ('List of things', 'a (b) \\ c', 'Den (1) \\', 'été zone', 'xxx...', '2250'): self.assertIn(w, t)
        self.assertNotIn('Hidden', t); self.assertIn('Sheet %d of %d' % (2 * (len(plan['sheets']),)), t)
    def test_order(self):
        """Nothing old gets into a PDF."""
        self.make(L); self.assertIn('plan_floor.py', self.run_script('plan_walls', ok=False))
        with open(self.d + '/room.json', 'a') as f: f.write(' ')
        os.utime(self.d + '/room.json', (1, 1)); self.assertIn('first', self.run_script('plan_pdf', ok=False)); self.run_script('plan_floor'); self.assertIn('plan_walls.py', self.run_script('plan_list', ok=False)); self.assertIn('first', self.run_script('plan_pdf', ok=False))

    # --- letters ---
    NAMES = ['Диван «ЛАКК»', 'Étagère größe', 'Çalışma masası', 'Ψυγείο', 'שולחן עבודה', 'طاولة خشبية']
    def named(self, names, **k): return dict(L, objects=[thing('n-%d' % i, n, x=-1) for i, n in enumerate(names)], **k)
    def font(self, name): return next(iter(glob.glob('/usr/share/fonts/**/' + name, recursive=True) + glob.glob('/System/Library/Fonts/**/' + name, recursive=True)), None) or self.skipTest('needs ' + name)
    def test_languages(self):
        said, _, _ = self.make(self.named(self.NAMES, name='Гостиная')); t = self.text()
        if 'ATTENTION' in said: self.skipTest('no font with all of these letters here')
        for n in self.NAMES + ['Гостиная']: self.assertIn(n, t)
    def test_order_of_letters(self):
        for text, printed in (('Полка (LACK) 1,20', 'Полка (LACK) 1,20'), ('שולחן עבודה 120 ס"מ (לבן)', '(ןבל) מ"ס 120 הדובע ןחלוש'), ('Shelf שלום 12 abc', 'Shelf 12 םולש abc'), ('מדף IKEA LACK 1.20 לבן', 'ןבל IKEA LACK 1.20 ףדמ'), ('שָׁלוֹם', 'םולש'), ('', '')): self.assertEqual(plan_pdf.visual(text), printed)
        self.assertEqual(plan_pdf.join('طاولة'), '\ufec3\ufe8e\ufeed\ufedf\ufe94'); self.assertEqual(plan_pdf.join('الأريكة')[:3], '\ufe8d\ufef7\ufead'); self.assertEqual(plan_pdf.visual('طاولة'), plan_pdf.join('طاولة')[::-1])
    def test_second_font(self):
        """A font that has Latin letters only is completed by another one."""
        said, _, data = self.make(self.named(['Shelf שולחן']), '--font', self.font('Carlito-Regular.ttf')); self.assertIn('Carlito-Regular.ttf; ', said); self.assertEqual(data.count(b'/FontFile2'), 2); self.assertIn('Shelf', self.text()); self.assertIn('שולחן', self.text())
    def without_fonts(self, room, files=()):
        """plan_pdf.py on a computer that has only these fonts."""
        self.make(room); from unittest import mock; import contextlib, io; out = io.StringIO()
        with mock.patch.object(plan_pdf, 'PLACES', files), mock.patch.object(sys, 'argv', ['x', self.d]), contextlib.redirect_stdout(out): plan_pdf.main()
        return out.getvalue()
    def test_no_font_at_all(self):
        said = self.without_fonts(self.named(['Étagère × 2', 'Диван', 'שולחן'], name='Гостиная')); t = self.text(); self.assertIn('Helvetica, not embedded', said); self.assertIn('ATTENTION', said); self.assertIn('the plan shows "n-1"', said); self.assertIn('U+0414', said); self.assertEqual(said.count('"n-1"'), 1)
        for w in ('Étagère × 2', 'n-1', 'n-2', 'Room', '5500', 'm²', '±0.000'): self.assertIn(w, t)
        self.assertNotIn('?', t)
    def test_a_font_that_lacks_letters(self):
        said = self.without_fonts(self.named(['Regał', 'ชั้นวางของ', '白色书架 120']), [self.font('DejaVuSans.ttf')]); self.assertIn('the plan shows "n-1"', said); self.assertNotIn('"n-0"', said); self.assertIn('has to bring', said); t = self.text(); self.assertIn('Regał', t); self.assertIn('n-1', t); self.assertIn('120', t)
    def test_bad_font_file(self):
        bad = self.d + '/bad.ttf'; open(bad, 'w').write('x' * 50); said, _, _ = self.make(L, '--font', bad); self.assertIn('cannot be used', said); self.assertIn('Sofa', self.text())


if __name__ == '__main__': unittest.main(warnings='ignore')
