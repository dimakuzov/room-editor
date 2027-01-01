"""python3 dev/tests/test_scripts.py   The finished scripts of room-from-glb, each run as an agent does it: alone, from a temporary file that is deleted
afterwards. Invented rooms are scanned with errors, measured, furnished and built. Needs numpy and Pillow; the test of the .blend file also Blender
(BLENDER=/path if it is in an unusual place) or the package bpy. Pictures of a run are kept with KEEP=/some/folder."""
import contextlib, io, json, math, os, re, shutil, struct, subprocess, sys, tempfile, unittest
from unittest import mock

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); DEV = os.path.dirname(HERE); SKILLS = os.path.join(DEV, '..', 'skills'); SCRIPTS = os.path.join(SKILLS, 'room-from-glb', 'scripts'); sys.path[:0] = [DEV, os.path.join(DEV, 'scripts')]; sys.dont_write_bytecode = True
import build_blend, make_scripts, roomlib as R


def fake_scan(room, path, seed=1, angle=0.0, tilt=0.0, noise=.006, holes=.03, up='y', scale=1.0, flip=False, ceiling=True, skip=(), textured=True):
    """A mesh like that of a phone: 9 cm triangles, waves, holes, thin things of the room, turned and shifted."""
    rng, tri, col = np.random.default_rng(seed), [], []
    for n in R.scene(room):
        if n['id'] in skip or n['id'] == 'ceiling' and not ceiling: continue
        for points, look, _ in n['faces']:
            p = R.to_world(n, points)
            for i in range(1, len(p) - 1):
                a, b, c = p[0], p[i], p[i + 1]; k = max(1, math.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b)) / .09)); g = lambda u, v: a + (b - a) * u / k + (c - a) * v / k
                for u in range(k):
                    for v in range(k - u):
                        tri.append([g(u, v), g(u + 1, v), g(u, v + 1)]); col.append(R.rgb(look['color']))
                        if u + v < k - 1: tri.append([g(u + 1, v), g(u + 1, v + 1), g(u, v + 1)]); col.append(R.rgb(look['color']))
    t, col = np.array(tri), np.array(col); m = t.mean(1); keep = np.ones(len(t), bool)
    for _ in range(int(holes * 200)):       # holes of 10 to 30 cm
        keep &= np.linalg.norm(m - m[rng.integers(len(m))], axis=1) > rng.uniform(.05, .15)
    t, col = t[keep], col[keep]; waves = rng.normal(0, 3, (6, 3)); phase = rng.uniform(0, 6, (6, 3)); q = t.reshape(-1, 3)
    q = q + noise * sum(np.sin(q @ w[:, None] * 1.5 + f) for w, f in zip(waves, phase)) / 2 + rng.normal(0, noise / 3, q.shape)
    c, s = math.cos(angle), math.sin(angle); q = q @ np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]]).T; c, s = math.cos(tilt), math.sin(tilt); q = q @ np.array([[1, 0, 0], [0, c, -s], [0, s, c]]).T + [3.1, -1.4, 7.7]
    if up == 'z': q = q @ np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float).T
    q = (q / scale).astype('<f4').reshape(-1, 3, 3)
    if flip: q = q[:, ::-1]
    uv = np.repeat(((np.arange(len(q)) % 256 + .5) / 256).astype('<f4'), 3); v = np.repeat(((np.arange(len(q)) // 256 + .5) / (len(q) // 256 + 1)).astype('<f4'), 3); uv = np.stack([uv, v], 1)
    import io; from PIL import Image
    im = np.zeros((len(q) // 256 + 1, 256, 3), np.uint8); im.reshape(-1, 3)[:len(q)] = col * 255; b = io.BytesIO(); Image.fromarray(im).save(b, 'PNG'); b = b.getvalue(); data = q.tobytes() + uv.astype('<f4').tobytes(); at = len(data); data += b + b'\0' * (-len(b) % 4)
    d = dict(asset=dict(version='2.0'), scene=0, scenes=[dict(nodes=[1])], nodes=[dict(mesh=0), dict(children=[0], translation=[1, 2, 3], scale=[1, 1, 1])], meshes=[dict(primitives=[dict(attributes=dict(POSITION=0, TEXCOORD_0=1), material=0)])],
             materials=[dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)) if textured else dict(baseColorFactor=[.5, .2, .1, 1]))], textures=[dict(source=0)], images=[dict(bufferView=2, mimeType='image/png')], buffers=[dict(byteLength=len(data))],
             accessors=[dict(bufferView=0, componentType=5126, count=3 * len(q), type='VEC3'), dict(bufferView=1, componentType=5126, count=3 * len(q), type='VEC2')], bufferViews=[dict(buffer=0, byteLength=36 * len(q)), dict(buffer=0, byteOffset=36 * len(q), byteLength=24 * len(q)), dict(buffer=0, byteOffset=at, byteLength=len(b))])
    s = json.dumps(d).encode(); s += b' ' * (-len(s) % 4)
    with open(path, 'wb') as f: f.write(struct.pack('<III', 0x46546C67, 2, 28 + len(s) + len(data)) + struct.pack('<II', len(s), 0x4E4F534A) + s + struct.pack('<II', len(data), 0x004E4942) + data)


def box(w, h, d, y=0, color='#808080', x=0, z=0): return dict(shape='box', size=[w, h, d], offset=[x, y + h / 2, z], color=color)
SOFA = dict(id='sofa', name='Sofa', anchor=dict(to='floor', x=-2.2, z=-.8, yaw=90), parts=[box(2.1, .42, .9, color='#4A6B8A'), box(2.1, .4, .25, .42, '#4A6B8A', z=-.32)])
TABLE = dict(id='table', name='Round table', anchor=dict(to='floor', x=1.6, z=-1.0, yaw=0), parts=[dict(shape='cylinder', radius=.55, length=.04, axis='y', offset=[0, .73, 0], color='#8A5A33'), dict(shape='cylinder', radius=.05, length=.71, axis='y', offset=[0, .355, 0], color='#333333')])
SHELF = dict(id='shelf', name='Shelf', anchor=dict(to='wall', wall='wall-1', along=1.2, height=1.6), parts=[dict(shape='box', size=[1, .04, .25], offset=[0, 0, .125], color='#EEEEEE')])
L = dict(name='L', height=2.55, outline=[[-2.75, -2.15], [2.75, -2.15], [2.75, .25], [.15, .25], [.15, 2.15], [-2.75, 2.15]], surfaces={'floor': dict(color='#A9794B'), 'wall-1': dict(color='#D8C8B0')}, objects=[SOFA, TABLE, SHELF],
         openings=[dict(id='door-1', kind='door', wall='wall-5', along=[.9, 1.8], bottom=0, top=2.05), dict(id='window-1', kind='window', wall='wall-2', along=[.6, 1.8], bottom=.9, top=2.2)])
STUDIO = dict(name='studio', height=3.1, outline=[[-3.4, -2.2], [3.4, -2.2], [3.4, 2.2], [1.2, 2.2], [1.2, 2.6], [-1.0, 2.6], [-1.0, 2.2], [-3.4, 2.2]], surfaces={}, openings=[dict(id='d', kind='passage', wall='wall-1', along=[1, 2.2], bottom=0, top=2.3)], objects=[
    dict(id='bed', name='Bed', anchor=dict(to='floor', x=-2.2, z=0, yaw=90), parts=[box(2, .5, 2.1)]), dict(id='desk', name='Desk', anchor=dict(to='floor', x=2.6, z=1.2, yaw=0), parts=[box(1.2, .74, .6)])])


class Skill(unittest.TestCase):
    def setUp(self):
        self.d = os.environ.get('KEEP') and os.path.join(os.environ['KEEP'], self.id().split('.')[-1]) or tempfile.mkdtemp(); os.makedirs(self.d, exist_ok=True)
        if not os.environ.get('KEEP'): self.addCleanup(shutil.rmtree, self.d, True)
    def run_script(self, name, *a, ok=True):
        alone = tempfile.mkdtemp(); file = os.path.join(alone, 'x%d.py' % len(name)); shutil.copy(os.path.join(SCRIPTS, name), file); r = subprocess.run([sys.executable, '-B', file, *map(str, a)], capture_output=True, text=True, cwd='/'); self.assertEqual(os.listdir(alone), [os.path.basename(file)]); shutil.rmtree(alone); self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr); self.assertNotIn('Traceback', r.stderr); return r.stdout + r.stderr
    def measure(self, room, *more, name='w', **k):
        f = os.path.join(self.d, name); os.makedirs(f, exist_ok=True); fake_scan(R.Room(room), f + '/scan.glb', **k); text = self.run_script('read_scan.py', f + '/scan.glb', f, '--force', *more) + self.run_script('draft_room.py', f, '--force')
        with open(f + '/room.json') as j: return f, json.load(j), text
    def same_shape(self, got, want, tolerance):
        """Same lengths of the walls in the same order, from any corner."""
        a, b = [[w.length for w in R.Room(dict(d, openings=[])).walls] for d in (got, want)]; self.assertEqual(len(a), len(b), (a, b)); e = min(max(abs(x - y) for x, y in zip(a[i:] + a[:i], b)) for i in range(len(a))); self.assertLess(e, tolerance, (a, b)); return e
    def test_l_shape(self):
        for i, (angle, tilt) in enumerate(((0, 0), (.4, .02), (1.2, -.03), (2.9, .01))):
            f, d, text = self.measure(L, angle=angle, tilt=tilt, seed=i); self.same_shape(d, L, .06); self.assertAlmostEqual(d['height'], 2.55, delta=.03); self.assertEqual(R.room_errors(d), []); self.assertIn('step of', text)
    def test_niche_and_bed(self):
        """The bed is bigger than the floor next to it, and the niche is only 40 cm deep."""
        for i in range(3): f, d, text = self.measure(STUDIO, angle=.7 + i, seed=i); self.same_shape(d, STUDIO, .07); self.assertAlmostEqual(d['height'], 3.1, delta=.03)
    def test_units_and_axes(self):
        for k, more in ((dict(up='z'), ['--up', 'z']), (dict(scale=.01), ['--scale', .01]), (dict(flip=True), []), (dict(textured=False), [])): f, d, _ = self.measure(L, *more, angle=.3, **k); self.same_shape(d, L, .06); self.assertAlmostEqual(d['height'], 2.55, delta=.03)
        self.assertIn('ATTENTION', self.measure(L, scale=1.6)[2])
    def test_incomplete_scans_are_reported(self):
        f, d, text = self.measure(L, ceiling=False); self.assertIn('no ceiling', text); self.assertIn('How high', text)
        f, d, text = self.measure(L, skip=('wall-2', 'window-1')); self.assertIn('no wall was found there', text); self.same_shape(d, L, .12); self.assertIn('HARDLY SCANNED', self.run_script('check.py', f))
        self.assertIn('is not replaced', self.run_script('read_scan.py', f + '/scan.glb', f, ok=False)); self.assertIn('is not replaced', self.run_script('draft_room.py', f, ok=False)); open(f + '/x.glb', 'w').write('hello'); self.assertIn('not a GLB', self.run_script('read_scan.py', f + '/x.glb', f, '--force', ok=False))
    def furnished(self):
        """The draft completed as the assistant does it, with the numbers of the truth."""
        f, d, text = self.measure(L); return f, dict(d, **json.loads(json.dumps({k: L[k] for k in ('outline', 'openings', 'surfaces', 'objects')}))), text
    def save(self, f, d):
        with open(f + '/room.json', 'w') as j: json.dump(d, j)
    def test_check(self):
        f, d, text = self.furnished(); self.assertRegex(text, r'thing \d: (0\.\d+|1\.\d+) x 0\.\d+ x (1\.\d+|2\.\d+)'); d0 = json.loads(json.dumps(d)); self.save(f, d)
        text = self.run_script('check.py', f); self.assertNotIn('WARNING', text); self.assertNotIn('MOVE IT', text); self.assertGreater(int(re.search(r'sofa +(\d+)', text).group(1)), 90); self.run_script('pictures.py', f); self.run_script('compare.py', f); p = os.listdir(f + '/pictures'); self.assertTrue({'plan.png', 'top.png', 'compare.png', 'wall_1.png', 'wall_6.png'} <= set(p))
        d['outline'][0][0] -= .1; d['outline'][5][0] -= .1; d['objects'][0]['anchor']['x'] += .5; self.save(f, d); text = self.run_script('check.py', f); self.assertIn('MOVE IT', text); self.assertLess(int(re.search(r'sofa +(\d+)', text).group(1)), 85)
        d = d0; d['objects'][1]['anchor'].update(x=2.7); d['objects'][2]['anchor'].update(along=.2); d['objects'].append(dict(SOFA, id='sofa-2')); self.save(f, d); text = self.run_script('check.py', f)
        for w in ('table (1.10 x 0.75 x 1.10 m) stands through a wall', 'shelf (1.00', 'sofa and sofa-2 stand in each other'): self.assertIn(w, text)
        d['objects'].pop(); d['objects'][0]['enabled'] = False; self.save(f, d); self.assertIn('1 switched off', self.run_script('check.py', f))
    def test_mistakes(self):
        def bad(word, **k): d = json.loads(json.dumps(dict(L, **k))); self.assertTrue(any(word in e for e in R.room_errors(d)), (word, R.room_errors(d)))
        self.assertEqual(R.room_errors(L), []); bad('wrong way', outline=L['outline'][::-1]); bad('height', height='2'); bad('outline', outline=[[0, 0]]); bad('does not fit', openings=[dict(L['openings'][0], along=[.9, 9])]); bad('needs id', openings=[dict(L['openings'][0], kind='hole')])
        bad('does not exist', surfaces={'wall-9': dict(color='#FFFFFF')}); bad('color', surfaces={'floor': dict(color='red')}); bad('own id', objects=[SOFA, SOFA]); bad('anchor', objects=[dict(SOFA, anchor=dict(to='wall', wall='wall-1'))]); bad('part 0', objects=[dict(SOFA, parts=[dict(shape='ball')])]); bad('no parts', objects=[dict(SOFA, parts=[])])
    def test_glb(self):
        f, d, _ = self.furnished(); d['objects'][1].update(enabled=False); d['objects'][0].update(product='Kivik', anchor=dict(SOFA['anchor'], yaw=60, x=-1.2, z=-.6)); from PIL import Image; Image.new('RGB', (8, 8), (200, 30, 30)).save(f + '/t.png'); d['surfaces']['wall-3'] = dict(color='#C81E1E', texture=dict(image='t.png', size=[.5, .5])); self.save(f, d)
        text = self.run_script('build.py', f); self.assertIn('left out: table', text); s = R.Scan(f + '/room.glb'); names = {n.get('extras', {}).get('id'): n for n in s.d['nodes']}; self.assertIn('sofa', names); self.assertNotIn('table', names); self.assertEqual(names['sofa']['extras']['product'], 'Kivik'); self.assertEqual(names['sofa']['extras']['size'], [2.1, .82, .9])
        want = np.concatenate([R.to_world(n, q[0]) for n in R.scene(R.load_room(f + '/room.json')) if n['enabled'] for q in n['faces']]); self.assertLess(np.abs(s.p.reshape(-1, 3).min(0) - want.min(0)).max(), 1e-3); self.assertAlmostEqual(s.p[..., 0].max(), 2.75, 1)
        i = s.d['nodes'].index(names['sofa']); q = R.to_world(next(n for n in R.scene(R.load_room(f + '/room.json')) if n['id'] == 'sofa'), [[1.05, 0, .45]])[0]; self.assertLess(np.linalg.norm(s.p.reshape(-1, 3) - q, axis=1).min(), 1e-3)       # turned the right way
        floor = s.p[(np.abs(s.c[:, 1]) < 1e-6) & (s.n[:, 1] > .9)]; self.assertAlmostEqual(np.linalg.norm(np.cross(floor[:, 1] - floor[:, 0], floor[:, 2] - floor[:, 0]), axis=1).sum() / 2, R.area(L['outline']), 2); self.assertEqual(len(s.d['images']), 1)
        self.assertIn('pictures', self.run_script('pictures.py', f)); self.run_script('compare.py', f); os.remove(f + '/aligned.npz'); self.run_script('check.py', f); self.run_script('pictures.py', f); self.run_script('compare.py', f)
    def test_texture(self):
        f, d, _ = self.furnished(); self.save(f, d); text = self.run_script('texture.py', f, 'floor', 0, .8, -1.6, -1.2, 'floor.png'); k = json.loads('{%s}' % text.strip())['floor']; self.assertEqual(k['texture']['size'], [1.6, .8]); c = R.rgb(k['color']); self.assertLess(max(abs(a - b) for a, b in zip(c, R.rgb('#A9794B'))), .06); d['surfaces']['floor'] = k; self.save(f, d); self.run_script('build.py', f)
        self.assertIn('not scanned', self.run_script('texture.py', f, 'floor', 5, 6, 0, 1, 'x.png', ok=False))
    def test_prepare(self):
        d, script = tempfile.mkdtemp(), os.path.join(SCRIPTS, 'prepare.py'); self.addCleanup(shutil.rmtree, d, True); home = d + '/home'; os.makedirs(home + '/Applications/Blender.app/Contents/MacOS'); open(home + '/Applications/Blender.app/Contents/MacOS/Blender', 'w').close()
        run = lambda *a: subprocess.run([sys.executable, '-B', script, *a], env=dict(os.environ, HOME=home), capture_output=True, text=True); r = run(d + '/py', '--check'); self.assertEqual(r.returncode, 3); self.assertIn('Pillow: MISSING', r.stdout); self.assertFalse(os.path.exists(d + '/py'))
        self.assertIn('something else', run(home).stderr); self.assertTrue(os.path.exists(home + '/Applications')); r = run(d + '/py')
        if r.returncode == 1: self.skipTest('no packages from the internet: ' + r.stderr[-200:])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn('ready', r.stdout); self.assertEqual(run(d + '/py', '--check').returncode, 0)
    def test_sandbox(self):
        os.makedirs(self.d + '/r'); self.save(self.d + '/r', L); started, out = [], io.StringIO()
        with mock.patch.dict(os.environ, CODEX_SANDBOX='seatbelt'), mock.patch.object(sys, 'platform', 'darwin'), mock.patch.object(sys, 'argv', ['x.py', self.d + '/r']), mock.patch.object(build_blend, 'blender', lambda: started.append(1)), contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as e: build_blend.main()
        self.assertEqual((e.exception.code, started), (4, [])); self.assertIn('outside of the sandbox', out.getvalue()); self.assertFalse(os.path.exists(self.d + '/r/room.blend'))
    def test_finished_scripts(self):
        """Made from the sources as they are now, small enough, and nothing that an agent runs first needs numpy."""
        for path, text in make_scripts.made().items():
            with open(os.path.join(DEV, '..', path)) as f: self.assertEqual(f.read(), text, path + ': run dev/make_scripts.py')
            self.assertLessEqual(len(text.encode()), make_scripts.LIMIT, path); self.assertNotRegex(text, r'(?m)^\s*(import|from) (roomlib|build|check|make_scripts)\b')
            if 'room-viewer' in path or path.endswith('prepare.py'): self.assertNotRegex(text, r'(?m)^import numpy')
    def test_package(self):
        """The rules of Agensi for an upload by an agent."""
        root = os.path.join(DEV, '..'); files = subprocess.check_output(['git', '-C', root, 'ls-files', '-co', '--exclude-standard'], text=True).split('\n')[:-1]; files = [f for f in files if os.path.exists(os.path.join(root, f))]; self.assertLessEqual(len(files), 100); self.assertLess(sum(os.path.getsize(os.path.join(root, f)) for f in files), 5000000)
        for f in files:
            self.assertRegex(f, r'^[A-Za-z0-9 ._/-]+$'); self.assertFalse(os.path.islink(os.path.join(root, f)), f); open(os.path.join(root, f), encoding='utf-8').read()
            if f.endswith('SKILL.md'): self.assertRegex(open(os.path.join(root, f)).read(), r'\A---\nname: [a-z-]+\ndescription: .+\n')
    def test_blend(self):
        command = build_blend.blender()
        if not command: self.skipTest('no Blender')
        f, d, _ = self.furnished(); d['objects'][1]['enabled'] = False; self.save(f, d); text = self.run_script('build_blend.py', f); self.assertIn('switched off: Round table', text)
        look = os.path.join(self.d, 'look.py')
        with open(look, 'w') as h: h.write("import bpy,json,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nl=bpy.context.view_layer.layer_collection.children\nprint('LOOK '+json.dumps(dict(groups={c.name:{k.name:k.exclude for k in c.children} for c in l},sofa=[list(o.matrix_world.translation) for o in bpy.data.objects if o.get('id')=='sofa'],box=[max(v[i] for o in bpy.data.objects if o.name=='Floor' for v in o.bound_box) for i in (0,1,2)])))\n")
        run = [sys.executable, look] if command[0] == sys.executable else command[:command.index('-P') + 1] + [look, '--']; out = subprocess.run(run + [f + '/room.blend'], capture_output=True, text=True).stdout; k = json.loads(next(l for l in out.splitlines() if l.startswith('LOOK '))[5:])
        self.assertEqual(k['groups']['Furniture'], {'Sofa': False, 'Round table': True, 'Shelf': False}); self.assertEqual(set(k['groups']['Doors and windows']), {'door-1', 'window-1'}); self.assertAlmostEqual(k['sofa'][0][1], .8, 5); self.assertAlmostEqual(k['box'][0], 2.75, 5)


if __name__ == '__main__': unittest.main(warnings='ignore')
