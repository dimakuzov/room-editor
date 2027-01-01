"""python3 dev/tests/test_viewer.py   The 3D viewer as an agent makes it: every script alone from a temporary file that is deleted afterwards, then the
server, its refusals, and the page in a real browser.

Needs the internet once for three.js (HOME_OF_LIBRARIES=/folder keeps it between runs). The page needs the package playwright with Chromium, the picture
by Blender a Blender (BLENDER=/path if it is in an unusual place). KEEP=/folder keeps screenshots."""
import base64, http.client, json, os, re, shutil, signal, struct, subprocess, sys, tempfile, time, unittest, zlib

HERE = os.path.dirname(os.path.abspath(__file__)); DEV = os.path.dirname(HERE); SKILLS = os.path.join(DEV, '..', 'skills'); sys.path[:0] = [DEV, HERE]; sys.dont_write_bytecode = True
import roomlib as R
from test_scripts import L

WRITERS = ('write_page', 'write_scene', 'write_rooms', 'write_server')
EYE = dict(eye=[0, 1.5, -1], target=[0, 1.2, 1.5], up=[0, 1, 0], shift=0, projection='perspective', ortho_width=6, mode='walk', lens_mm=24, aspect='4:3', hidden=[])
CACHE = os.environ.get('HOME_OF_LIBRARIES') or tempfile.mkdtemp()


def png(w=1536, h=1152):
    part = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d)); return b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0)) + part(b'IDAT', zlib.compress(b'\0' * (w + 1) * h)) + part(b'IEND', b'')


class Viewer(unittest.TestCase):
    def setUp(self):
        self.home = os.path.join(os.path.realpath(tempfile.mkdtemp()), 'my rooms'); self.addCleanup(shutil.rmtree, os.path.dirname(self.home), True); self.build('den', L); self.addCleanup(self.run_script, 'open_viewer', '--stop')
        if os.path.exists(CACHE + '/libraries'): shutil.copytree(CACHE + '/libraries', self.home + '/viewer/libraries')
    def build(self, name, d):
        f = os.path.join(self.home, 'models', name); os.makedirs(f, exist_ok=True); R.write_glb(R.Room(json.loads(json.dumps(d)), f), f + '/room.glb'); return f
    def run_script(self, name, *more, code=0, **env):
        """Alone, from a temporary file, with every output caught as an agent does it; the file is gone afterwards."""
        alone = tempfile.mkdtemp(); file = alone + '/script.py'; shutil.copy(os.path.join(SKILLS, 'room-viewer', 'scripts', name + '.py'), file)
        r = subprocess.run([sys.executable, '-B', file, self.home, *more], capture_output=True, text=True, cwd='/', timeout=180, env=dict(os.environ, **env)); shutil.rmtree(alone); self.assertEqual(r.returncode, code, r.stdout + r.stderr); self.assertNotIn('Traceback', r.stderr); return r.stdout + r.stderr
    def open(self):
        for w in WRITERS: self.run_script(w)
        t = self.run_script('open_viewer'); self.port = int(re.search(r'VIEWER: http://127\.0\.0\.1:(\d+)/', t).group(1)); shutil.copytree(self.home + '/viewer/libraries', CACHE + '/libraries', dirs_exist_ok=True); return t
    def about(self): return self.ask('GET', '/api/about')[1]
    def log(self): return open(self.home + '/viewer/viewer.log').read()
    def ask(self, method, path, body=None, raw=False, **headers):
        own = '127.0.0.1:%d' % self.port; h = {'Host': own}
        if method == 'POST': h.update({'Origin': 'http://' + own, 'Content-Type': 'application/json'})
        h.update({k.replace('_', '-'): v for k, v in headers.items()}); h = {k: v for k, v in h.items() if v is not None}; c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10); c.putrequest(method, path, skip_host=True, skip_accept_encoding=True); data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b''
        for k, v in h.items(): c.putheader(k, v)
        if data or method == 'POST': c.putheader('Content-Length', str(len(data)))
        c.endheaders(data); r = c.getresponse(); b = r.read(); c.close(); self.headers = r.headers; return r.status, b if raw else json.loads(b)

    def test_life(self):
        """It lives on without the script, is used again, replaced when it is of another version, and ends."""
        t = self.open(); self.assertIn('Started', t); self.assertIn('/#den', t); a = self.about(); self.assertEqual(a['home'], self.home); time.sleep(1); self.assertEqual(os.getpgid(a['pid']), a['pid'])        # not in the group of the script
        self.assertIn('running already', self.open()); self.assertEqual(self.about()['pid'], a['pid']); self.assertIn('is there', self.run_script('open_viewer'))
        with open(self.home + '/viewer/state/server.json') as f: self.assertEqual(json.load(f)['port'], self.port)
        os.kill(a['pid'], signal.SIGKILL); time.sleep(.5); old = self.port; self.assertIn('Started', self.run_script('open_viewer')); self.assertNotEqual(self.about()['pid'], a['pid']); self.assertEqual(self.port, old)        # the page that is still open goes on
        self.assertIn('has ended', self.run_script('open_viewer', '--stop')); self.assertFalse(os.path.exists(self.home + '/viewer/state/server.json')); self.assertIn('No viewer', self.run_script('open_viewer', '--stop'))
    def version(self): return re.search(r'--version ([0-9a-f]{12})', open(os.path.join(SKILLS, 'room-viewer', 'SKILL.md')).read()).group(1)
    def start(self, *more, code=0):
        """What SKILL.md says for every time: the program in the folder of the user, without any script of the skill."""
        r = subprocess.run([sys.executable, self.home + '/viewer/open_viewer.py', self.home, '--version', self.version(), *more], capture_output=True, text=True, cwd='/', timeout=60); self.assertEqual(r.returncode, code, r.stdout + r.stderr); self.assertNotIn('Traceback', r.stderr); return r.stdout
    def test_used_again(self):
        self.start(code=2); self.assertIn('write_page.py, write_rooms.py, write_scene.py, write_server.py', self.run_script('open_viewer', '--version', self.version(), code=5))
        for w in WRITERS: self.run_script(w)
        t = self.start(); self.assertIn('complete and unchanged', t); self.port = int(re.search(r'VIEWER: http://127\.0\.0\.1:(\d+)/', t).group(1)); pid = self.about()['pid']; self.assertIn('running already', self.start()); self.assertEqual(self.about()['pid'], pid); self.start('--stop'); self.assertIn('Started', self.start())
        f = self.home + '/viewer/rooms.py'; text = open(f).read(); open(f, 'w').write(text + '#'); t = self.start(code=5); self.assertIn('write_rooms.py', t); self.assertNotIn('write_page.py', t); self.run_script('write_rooms'); self.assertIn('running already', self.start())        # only what is needed
        me = self.home + '/viewer/open_viewer.py'; text = open(me).read(); open(me, 'w').write(text.replace('PORT = 8767', 'PORT = 8768')); t = self.start(code=5); self.assertIn('ANOTHER VERSION', t); self.assertIn('running already', self.run_script('open_viewer', '--version', self.version())); self.assertEqual(open(me).read(), text)
        open(me, 'wb').write(text.replace('\n', '\r\n').encode()); self.start(); self.assertEqual(open(me, 'rb').read(), text.encode()); self.assertIn('ANOTHER VERSION', self.run_script('open_viewer', '--version', 'aaaaaaaaaaaa', code=5))
    def test_new_version(self):
        """A new version of one file: the program of the skill asks for that file only, and replaces the viewer that is running."""
        self.open(); pid = self.about()['pid']; import make_scripts; from unittest import mock; real = make_scripts.read; new = lambda *p: real(*p) + ('\n// new\n' if p[-1] == 'viewer.js' else '')
        with mock.patch.object(make_scripts, 'read', new): made = make_scripts.made()
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True); version = re.search(r'--version ([0-9a-f]{12})', made['skills/room-viewer/SKILL.md']).group(1); self.assertNotEqual(version, self.version())
        def run(program, *a, code=0): r = subprocess.run([sys.executable, '-B', program, self.home, *a], capture_output=True, text=True); self.assertEqual(r.returncode, code, r.stdout + r.stderr); return r.stdout
        for n in ('open_viewer', 'write_page'): open('%s/%s.py' % (d, n), 'w').write(made['skills/room-viewer/scripts/%s.py' % n])
        run(self.home + '/viewer/open_viewer.py', '--version', version, code=5); t = run(d + '/open_viewer.py', '--version', version, code=5); self.assertIn(': write_page.py.', t); run(d + '/write_page.py'); self.assertIn('Started', run(self.home + '/viewer/open_viewer.py', '--version', version)); self.assertNotEqual(self.about()['pid'], pid); self.assertIn(b'// new', self.ask('GET', '/viewer.js', raw=True)[1])
    def test_two_homes(self):
        self.open(); first = self.about(), self.port, self.home; self.home = first[2] + ' 2'; self.build('loft', L); shutil.copytree(CACHE + '/libraries', self.home + '/viewer/libraries'); self.assertIn('#loft', self.open()); self.assertNotEqual(self.port, first[1]); self.run_script('open_viewer', '--stop'); self.home, self.port = first[2], first[1]; self.assertEqual(self.about(), first[0])
    def test_changed_on_the_way(self):
        self.assertIn('write_page.py', self.run_script('open_viewer', code=5))
        for w in WRITERS: self.run_script(w)
        with open(self.home + '/viewer/rooms.py', 'a') as f: f.write('\n')
        t = self.run_script('open_viewer', code=5); self.assertIn('write_rooms.py', t); self.assertNotIn('write_page.py', t); self.run_script('write_rooms'); self.assertIn('complete, version', self.run_script('open_viewer', '--files-only')); self.assertEqual(json.load(open(self.home + '/viewer/viewer.json'))['api'], 1)
        f = self.home + '/viewer/libraries/three-0.182.0/examples/jsm/controls/OrbitControls.js'; shutil.copytree(self.home + '/viewer/libraries', CACHE + '/libraries', dirs_exist_ok=True); open(f, 'a').write('x'); self.assertIn('downloading 1 files', self.run_script('open_viewer', '--files-only')); self.assertEqual(open(f).read(), open(CACHE + f[len(self.home + '/viewer'):]).read())
    def test_foreground(self):
        for w in WRITERS: self.run_script(w)
        p = subprocess.Popen([sys.executable, '-B', os.path.join(SKILLS, 'room-viewer', 'scripts', 'open_viewer.py'), self.home, '--foreground'], stdout=subprocess.PIPE, text=True)
        try:
            line = next(l for l in p.stdout if 'http' in l); self.port = int(re.search(r':(\d+)/', line).group(1)); time.sleep(1); self.assertEqual(self.about()['home'], self.home); self.run_script('open_viewer', '--stop'); self.assertEqual(p.wait(20), 0)
        finally: p.kill(); p.stdout.close()
    def test_page_and_refusals(self):
        self.open(); s, b = self.ask('GET', '/', raw=True); self.assertEqual(s, 200); p = self.headers['Content-Security-Policy']; self.assertIn("frame-ancestors 'none'", p); self.assertIn("'sha256-", p); self.assertNotIn("script-src 'self' 'unsafe-inline'", p); self.assertIsNone(self.headers['Access-Control-Allow-Origin'])
        for path in ('/viewer.js', '/scene.js', '/model.js', '/libraries/three-0.182.0/build/three.core.min.js'): self.assertEqual(self.ask('GET', path, raw=True)[0], 200)
        own, body = 'http://127.0.0.1:%d' % self.port, dict(room='den', objects=[])
        for h in (dict(Host='evil.example:%d' % self.port), dict(Host='127.0.0.1'), dict(Host=None), dict(Host='localhost.evil.example:%d' % self.port), dict(Origin='http://evil.example'), dict(Origin='null'), dict(Origin='http://localhost:%d' % (self.port + 1)), dict(Sec_Fetch_Site='cross-site'), dict(Sec_Fetch_Site='same-site')):
            self.assertEqual(self.ask('GET', '/api/rooms', **h)[0], 403, h); self.assertEqual(self.ask('POST', '/api/selection', body, **h)[0], 403, h); self.assertEqual(self.ask('POST', '/api/stop', {}, **h)[0], 403, h)
        self.assertEqual(self.ask('POST', '/api/selection', body, Origin=None)[0], 403); self.assertEqual(self.ask('POST', '/api/selection', body, Content_Type='text/plain')[0], 415); self.assertEqual(self.ask('GET', '/', raw=True, Sec_Fetch_Site='cross-site')[0], 200); self.assertEqual(self.ask('GET', '/api/rooms', Host='localhost:%d' % self.port)[0], 200); self.assertEqual(self.ask('GET', '/api/rooms', Origin=own)[0], 200)
        for p in ('/../server.py', '/server.py', '/rooms.py', '/state/server.json', '/libraries/../../models/den/room.glb', '/%2e%2e/%2e%2e/models', '//etc/passwd', '/index.html', '/model.glb', '/model.glb?id=../viewer', '/model.glb?id=..', '/model.glb?id=/etc', '/picture.png?id=../x', '/api/room?id=..', '/api'): self.assertEqual(self.ask('GET', p)[0], 404, p)
        for m in ('PUT', 'DELETE', 'OPTIONS', 'HEAD'): self.assertEqual(self.ask(m, '/', raw=True)[0], 405)
        for b in (b'{', b'[]', b'{"a": NaN}'): self.assertEqual(self.ask('POST', '/api/render', b)[0], 400)
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5); c.request('POST', '/api/render', headers={'Origin': own, 'Content-Type': 'application/json', 'Content-Length': '12000001'}); self.assertEqual(c.getresponse().status, 413); c.close(); self.assertIn('refused', self.log())
    def test_rooms(self):
        base = self.home + '/models'; os.makedirs(base + '/empty'); os.makedirs(base + '/link'); os.symlink('/etc/hostname', base + '/link/room.glb'); os.symlink(base + '/den', base + '/other'); self.open(); self.build('loft', L)
        self.assertEqual([r['id'] for r in self.ask('GET', '/api/rooms')[1]['rooms']], ['den', 'loft']); v = self.ask('GET', '/api/room?id=den')[1]['version']; self.assertEqual(self.ask('GET', '/model.glb?id=den', raw=True)[1], open(base + '/den/room.glb', 'rb').read()); self.build('den', dict(L, objects=[])); self.assertNotEqual(self.ask('GET', '/api/room?id=den')[1]['version'], v)
    def test_selection_views_request(self):
        self.open(); o = dict(name='Bed', id='bed-1', size=[1.6, .5, 2], center=[0, .2, .4]); state = self.home + '/viewer/state/'; self.assertEqual(self.ask('POST', '/api/selection', dict(room='den', objects=[dict(o, extra='x')]))[1], dict(count=1)); self.assertEqual(json.load(open(state + 'selection.json'))['objects'], [o])
        for bad in (dict(o, size=[1, 2]), dict(o, center=[1, 2, 'x']), dict(o, name=5), 'x', dict(name='a', id='b')): self.assertEqual(self.ask('POST', '/api/selection', dict(room='den', objects=[bad]))[0], 400)
        self.assertEqual(self.ask('POST', '/api/selection', dict(room='nope', objects=[]))[0], 404); s, d = self.ask('POST', '/api/views', dict(room='den', name='View 1', view=dict(EYE, junk=1), state=dict(yaw=1, eye=[0, 1, 0], vertical=True, junk='x'))); self.assertEqual(d['views']['View 1'], dict(EYE, hidden_ids=[], state=dict(yaw=1, eye=[0, 1, 0], vertical=True))); self.assertEqual(self.ask('POST', '/api/views', dict(room='den', name='View 1'))[1], dict(views={}))
        for bad in (dict(EYE, eye=[0, 0]), dict(EYE, target=EYE['eye']), dict(EYE, aspect='1:1'), dict(EYE, lens_mm=0), dict(EYE, hidden='x'), dict(EYE, hidden=[1]), dict(EYE, mode='fly'), None): self.assertEqual(self.ask('POST', '/api/render', dict(room='den', kind='blender', view=bad))[0], 400, bad)
        body = dict(room='den', kind='image', light='evening', visible=['Sofa', 'Round table'], view=EYE, png=base64.b64encode(png()).decode()); self.assertEqual(self.ask('POST', '/api/render', body)[0], 200); r = json.load(open(state + 'request.json')); self.assertIn('evening', r['text']); self.assertIn('"Sofa", "Round table"', r['text']); self.assertEqual(open(r['picture'], 'rb').read(), png())
        for bad in ('', '%%', base64.b64encode(b'GIF').decode(), base64.b64encode(png(20, 20)).decode()): self.assertEqual(self.ask('POST', '/api/render', dict(body, png=bad))[0], 400)
    def fake_blender(self, script):
        f = self.home + '/blender'; open(f, 'w').write('#!/bin/sh\nfor a; do job=$a; done\necho x >> "%s/runs"\nout=$(sed -n \'s/.*"output": "\\([^"]*\\)".*/\\1/p\' "$job")\n%s\n' % (self.home, script)); os.chmod(f, 0o755); os.environ['BLENDER'] = f; self.addCleanup(lambda old=os.environ.get('BLENDER_BEFORE', ''): os.environ.__setitem__('BLENDER', old) if old else os.environ.pop('BLENDER', None))
    def finished(self):
        for _ in range(600):
            j = self.ask('GET', '/api/render')[1]
            if j['state'] != 'running': return j
            time.sleep(.1)
        self.fail(j)
    def test_second_try_without_the_card(self):
        self.fake_blender('echo "RV_DEVICE METAL x"; grep -q \'"gpu": true\' "$job" && exit 3; printf PNG > "$out"'); self.open(); s, d = self.ask('POST', '/api/render', dict(room='den', kind='blender', view=EYE)); self.assertEqual(s, 200, d); j = self.finished(); self.assertEqual(j['state'], 'done', self.log()); self.assertEqual(len(open(self.home + '/runs').readlines()), 2); self.assertEqual(self.ask('GET', '/picture.png?id=' + j['id'], raw=True)[1], b'PNG'); self.assertEqual(len(os.listdir(self.home + '/models/den/renders')), 1)
    def test_sandbox(self):
        """The message of the sandbox comes before anything is started."""
        import importlib.util, io, contextlib; from unittest import mock
        for w in WRITERS: self.run_script(w)
        spec = importlib.util.spec_from_file_location('opened', os.path.join(SKILLS, 'room-viewer', 'scripts', 'open_viewer.py')); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); out = io.StringIO()
        with mock.patch.dict(os.environ, CODEX_SANDBOX='seatbelt'), mock.patch.object(sys, 'platform', 'darwin'), mock.patch.object(sys, 'argv', ['x', self.home]), contextlib.redirect_stdout(out): self.assertEqual(m.main(), 4)
        self.assertIn('outside of the sandbox', out.getvalue()); self.assertFalse(os.path.exists(self.home + '/viewer/state'))

    def test_in_a_browser(self):
        try: from playwright.sync_api import sync_playwright
        except ImportError: self.skipTest('needs playwright')
        chair = dict(id='chair-1', name='Chair', anchor=dict(to='floor', x=-.5, z=.6, yaw=0), parts=[dict(shape='box', size=[.5, .8, .5], offset=[0, .4, 0], color='#C04040')]); two = dict(L, objects=[*L['objects'], chair, dict(chair, id='chair-2', anchor=dict(to='floor', x=-1.6, z=.9, yaw=0))])
        self.build('den', two); self.build('loft', L); self.open(); keep, n = os.environ.get('KEEP'), 2 + 6 + 2 + 5
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']); page = browser.new_page(viewport=dict(width=1280, height=800)); told, outside = [], []; page.on('console', lambda m: told.append(m.text) if m.type in ('error', 'warning') else None); page.on('pageerror', lambda e: told.append(str(e)))
            def until(js, seconds=90):          # wait_for_function needs eval, which the page forbids
                end = time.time() + seconds
                while not page.evaluate(js): self.assertLess(time.time(), end, (js, page.inner_text('#note'), page.inner_text('#status'), told, self.log()[-2000:])); time.sleep(.1)
            page.on('request', lambda r: outside.append(r.url) if not r.url.startswith(('http://127.0.0.1:%d/' % self.port, 'blob:', 'data:')) else None); shot = lambda n: keep and page.screenshot(path='%s/%s.png' % (keep, n)); count = lambda n: until('document.getElementById("count").textContent.startsWith("%d objects")' % n); status = lambda t: until('document.getElementById("status").textContent.includes(%s)' % json.dumps(t), 300)
            state = lambda f: json.load(open(self.home + '/viewer/state/' + f))
            page.goto('http://127.0.0.1:%d/#den' % self.port); count(n); time.sleep(.5); shot('orbit'); self.assertEqual(page.inner_text('#walls'), 'Show walls'); page.click('#objects >> text=Sofa'); until('document.getElementById("selectionStatus").textContent.includes("knows")'); self.assertEqual([o['id'] for o in state('selection.json')['objects']], ['sofa']); self.assertIn('0.90 × 0.82 × 2.10', page.inner_text('#selection'))
            b = page.locator('#view').bounding_box(); page.click('#clearSelection'); page.click('#top'); time.sleep(.5); shot('top'); self.assertEqual(page.input_value('#projection'), 'orthographic'); page.mouse.click(b['x'] + b['width'] / 2 - .5 * b['width'] / 8.25, b['y'] + b['height'] / 2 + .6 * b['width'] / 8.25); until('document.getElementById("selection").textContent.includes("Chair")'); self.assertEqual([o['id'] for o in state('selection.json')['objects']], ['chair-1'])
            page.click('#walk'); self.assertEqual(page.inner_text('#walls'), 'Hide walls'); page.select_option('#ratio', '16:9'); page.click('#view'); page.keyboard.down('d'); time.sleep(.4); page.keyboard.up('d'); page.keyboard.press('Escape'); page.click('#saveView'); status('View 1 saved'); x = state('views.json')['den']['View 1']; self.assertEqual(x['aspect'], '16:9'); self.assertGreater(x['eye'][0], .1); shot('walk')
            page.click('#orbit'); page.select_option('#saved', 'View 1'); page.click('#loadView'); time.sleep(.3); self.assertEqual(page.input_value('#height'), '1.55')
            b = page.locator('#view').bounding_box(); x, y = b['x'] + b['width'] / 2, b['y'] + b['height'] / 2; page.mouse.move(x, y); page.mouse.down(); page.mouse.move(x - 370, y + 30, steps=5); page.mouse.up(); page.select_option('#vertical', '1'); page.fill('#lens', '30'); page.press('#lens', 'Enter'); page.evaluate('document.activeElement.blur()'); page.locator('#objects label', has_text='Chair').nth(1).locator('input').uncheck(); page.click('#renderRequest'); status('The view is saved'); r = state('request.json'); self.assertEqual(struct.unpack('>II', open(r['picture'], 'rb').read()[16:24]), (1536, 864)); self.assertEqual(r['view']['hidden_ids'], ['chair-2']); self.assertEqual(r['text'].count('"Chair"'), 1); keep and shutil.copy(r['picture'], keep + '/request.png')
            if os.environ.get('BLENDER') or R.installed_blender():
                page.select_option('#renderType', 'blender'); page.click('#renderRequest'); status('Saved in the folder'); until('document.getElementById("result").naturalWidth == 1920'); f = self.home + '/models/den/renders'; keep and shutil.copy(f + '/' + os.listdir(f)[0], keep + '/blender.png'); print('\n' + '\n'.join(l for l in self.log().splitlines() if 'RENDER' in l))
            else: print('\nno Blender, the picture was not tested')
            self.build('den', dict(two, objects=[*two['objects'], dict(chair, id='new', name='New chair', anchor=dict(to='floor', x=1.5, z=-.3, yaw=30))])); count(n + 1); self.assertIn('New chair', page.inner_text('#objects')); time.sleep(.3); self.assertEqual(page.input_value('#ratio'), '16:9'); shot('changed')             # by itself, the view stays
            self.assertFalse(page.locator('#objects label', has_text='Chair').nth(1).locator('input').is_checked() and page.locator('#objects label', has_text='Chair').nth(0).locator('input').is_checked())
            page.select_option('#room', 'loft'); count(n - 2); self.assertEqual([t for t in told if 'GL Driver' not in t and 'GPU stall' not in t], []); self.assertEqual(outside, [])
            self.run_script('open_viewer', '--stop'); until('document.getElementById("note").textContent.includes("Open the viewer")'); old = self.port; self.open(); self.assertEqual(self.port, old); until('document.getElementById("note").textContent === ""'); browser.close()


if __name__ == '__main__':
    os.environ['BLENDER_BEFORE'] = os.environ.get('BLENDER', ''); unittest.main(warnings='ignore')
