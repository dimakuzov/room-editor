"""The 3D viewer: what its server gives and refuses, and the page in a real browser.

    python3 bridge/tests/test_viewer.py                    (the page needs the package playwright with Chromium, and Blender)
    RV_BLENDER=/path/to/blender RV_KEEP=/folder/for/screenshots python3 bridge/tests/test_viewer.py
"""
import base64, contextlib, http.client, io, json, logging, math, os, re, shutil, struct, subprocess, sys, threading, time, unittest, zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [os.path.dirname(HERE), HERE]
from test_bridge import DATA, ROOM, Base, bed, shelf
from test_rooms import small
import control, events, frames, renders, rooms, service, viewer

DEMO = json.load(open(os.path.join(HERE, '..', '..', 'demo_room', 'demo_objects.json')))
EYE = dict(eye=[0, 1.5, -1], target=[0, 1.2, 1.5], up=[0, 1, 0], shift=0, projection='perspective', ortho_width=6, mode='walk', lens_mm=24, aspect='4:3', hidden=[])


def png(w=1536, h=1152):
    part = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d)); return b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0)) + part(b'IDAT', zlib.compress(b'\0' * (w + 1) * h)) + part(b'IEND', b'')


class ViewerBase(Base):
    def setUp(self):
        super().setUp(); self.pair(); self.upload(small(), title='Den'); self.v = self.b.viewer; self.server = self.v.server = viewer.make_server(self.v, 0); self.port = self.v.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start(); self.addCleanup(self.v.stop)
    def ask(self, method, path, body=None, raw=False, **headers):
        own = '127.0.0.1:%d' % self.port; h = {'Host': own}
        if method == 'POST': h.update({'Origin': 'http://' + own, 'Content-Type': 'application/json'})
        h.update({k.replace('_', '-'): v for k, v in headers.items()}); h = {k: v for k, v in h.items() if v is not None}; c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10); c.putrequest(method, path, skip_host=True, skip_accept_encoding=True); data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b''
        for k, v in h.items(): c.putheader(k, v)
        if data or method == 'POST': c.putheader('Content-Length', str(len(data)))
        c.endheaders(data); r = c.getresponse(); b = r.read(); c.close(); self.headers = r.headers; return r.status, b if raw else json.loads(b)
    def blender(self, script='printf GLB > "$out"'):
        with open(self.bin + '/blender', 'w') as f: f.write('#!/bin/sh\nif [ "$1" = --version ]; then echo "Blender 4.5.1"; exit; fi\nfor a; do job=$a; done\ncp "$job" "%s/job.json"; echo x >> "%s/runs"\nout=$(sed -n \'s/.*"output": "\\([^"]*\\)".*/\\1/p\' "$job")\n%s\n' % (self.bin, self.bin, script))
        os.chmod(self.bin + '/blender', 0o755); self.assertIsNone(self.b.renderer.check())
    def job(self): return json.load(open(self.bin + '/job.json'))
    def runs(self): return len(open(self.bin + '/runs').readlines()) if os.path.exists(self.bin + '/runs') else 0
    def ready(self, room='den'):
        for _ in range(200):
            s, d = self.ask('GET', '/api/room?id=' + room); self.assertEqual(s, 200)
            if d['state'] != 'building': return d
            time.sleep(.05)
        self.fail(d)


class ServerTest(ViewerBase):
    def test_page(self):
        s, b = self.ask('GET', '/', raw=True); self.assertEqual(s, 200); p = self.headers['Content-Security-Policy']; self.assertIn("frame-ancestors 'none'", p); self.assertIn("'sha256-", p); self.assertNotIn("script-src 'self' 'unsafe-inline'", p); self.assertEqual(self.headers['Cache-Control'], 'no-store'); self.assertIsNone(self.headers['Access-Control-Allow-Origin'])
        for path, f in viewer.PAGE.items(): self.assertEqual(self.ask('GET', path, raw=True)[1], open(os.path.join(viewer.HOME, f), 'rb').read())
        kept = {os.path.relpath(os.path.join(d, f), viewer.HOME) for d, _, fs in os.walk(viewer.HOME) for f in fs}; self.assertEqual(kept - set(viewer.PAGE.values()), {'vendor/three/LICENSE', 'vendor/three/README.md'})       # nothing that is not used
    def test_only_this_page(self):
        own = 'http://127.0.0.1:%d' % self.port; body = dict(room='den', objects=[])
        for h in (dict(Host='evil.example:%d' % self.port), dict(Host='127.0.0.1'), dict(Host=None), dict(Host='localhost.evil.example:%d' % self.port), dict(Origin='http://evil.example'), dict(Origin='null'), dict(Origin='http://localhost:%d' % (self.port + 1)), dict(Sec_Fetch_Site='cross-site'), dict(Sec_Fetch_Site='same-site')):
            self.assertEqual(self.ask('GET', '/api/rooms', **h)[0], 403, h); self.assertEqual(self.ask('POST', '/api/selection', body, **h)[0], 403, h)
        self.assertEqual(self.ask('POST', '/api/selection', body, Origin=None)[0], 403); self.assertEqual(self.ask('POST', '/api/selection', body, Content_Type='text/plain')[0], 415); self.assertEqual(self.ask('GET', '/', raw=True, Sec_Fetch_Site='cross-site')[0], 200)       # a link may open it
        self.assertFalse(os.path.exists(self.v.folder + '/selection.json')); self.assertEqual(self.ask('POST', '/api/selection', body)[0], 200); self.assertEqual(self.ask('GET', '/api/rooms', Host='localhost:%d' % self.port)[0], 200); self.assertEqual(self.ask('GET', '/api/rooms', Origin=own)[0], 200)
    def test_no_other_files(self):
        for p in ('/../bridge/bridge.py', '/vendor/three/../../../data/settings.json', '/%2e%2e/%2e%2e/data', '//etc/passwd', '/vendor/three/LICENSE', '/viewer.html', '/api', '/model.glb', '/model.glb?id=../../state', '/model.glb?id=nope', '/picture.png?id=../x', '/api/room?id=..', '/index.html'): self.assertEqual(self.ask('GET', p)[0], 404, p)
        for m in ('PUT', 'DELETE', 'OPTIONS', 'HEAD'): self.assertEqual(self.ask(m, '/', raw=True)[0], 405)
        for b in (b'{', b'[]', b'{"a": NaN}'): self.assertEqual(self.ask('POST', '/api/render', b)[0], 400)
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5); c.request('POST', '/api/render', headers={'Origin': 'http://127.0.0.1:%d' % self.port, 'Content-Type': 'application/json', 'Content-Length': str(viewer.MAX_BODY + 1)}); self.assertEqual(c.getresponse().status, 413)
    def test_not_through_the_other_ways(self):
        """Neither the phone and the relay nor a chat can reach it: they use Bridge.handle() and port 8765."""
        for p in ('/api/rooms', '/model.glb', '/viewer'): self.assertEqual(self.post(p, {})[0], 404); self.assertFalse(self.b.connector.owns(p))
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
    def test_newest_model(self):
        self.assertEqual(self.ready()['state'], 'error'); self.blender(); self.v.failed.clear(); d = self.ready(); self.assertEqual((d['state'], d['title']), ('ready', 'Den')); self.assertEqual(self.ask('GET', '/model.glb?id=den', raw=True)[1], b'GLB'); self.ready(); self.assertEqual(self.runs(), 1); self.assertEqual((self.job()['what'], self.job()['objects']), ('glb', []))
        with mock.patch.object(viewer, 'QUIET', 0): self.b.spaces['den'].store.apply(dict(upsert=[bed(x=0, z=.4, yaw=0)]), {}); n = self.ready(); self.assertNotEqual(n['version'], d['version']); self.assertEqual([o['id'] for o in self.job()['objects']], ['bed-1']); self.assertFalse(os.path.exists(self.b.spaces['den'].path + '/viewer'))
        with mock.patch.object(viewer, 'QUIET', 0): self.blender('exit 3'); self.b.spaces['den'].store.apply(dict(remove=['bed-1']), {}); e = self.ready(); self.assertEqual((e['state'], e['version']), ('error', n['version'])); runs = self.runs(); self.ready(); self.assertEqual(self.runs(), runs)       # the last one stays, and it does not try all the time
        self.assertEqual([r['id'] for r in self.ask('GET', '/api/rooms')[1]['rooms']], ['demo_room', 'den'])
    def test_models_of_a_chat(self):
        base = self.b.data + '/models'; os.makedirs(base + '/loft'); os.makedirs(base + '/empty'); open(base + '/loft/room.glb', 'wb').write(b'LOFT'); os.makedirs(base + '/link'); os.symlink(self.b.state, base + '/state'); os.symlink('/etc/hostname', base + '/link/room.glb')
        self.assertEqual([r for r in self.ask('GET', '/api/rooms')[1]['rooms'] if r['kind'] == 'chat'], [dict(id='model:loft', title='loft', kind='chat')]); self.assertEqual(self.ready('model:loft')['state'], 'ready'); self.assertEqual(self.ask('GET', '/model.glb?id=model:loft', raw=True)[1], b'LOFT'); self.assertEqual(self.ask('GET', '/model.glb?id=model:link')[0], 404)
        self.blender('printf PNG > "$out"'); s, d = self.ask('POST', '/api/render', dict(room='model:loft', kind='blender', view=EYE)); self.assertEqual(s, 200); self.v.renderer.thread.join(); self.assertEqual(self.job()['glb'], base + '/loft/room.glb'); self.assertEqual(self.ask('GET', '/api/render')[1]['state'], 'done')
    def test_selection_and_views(self):
        o = dict(name='Bed', id='bed-1', size=[1.6, .5, 2], center=[0, .2, .4]); self.assertEqual(self.ask('POST', '/api/selection', dict(room='den', objects=[dict(o, extra='x')]))[1], dict(count=1)); self.assertEqual(self.ask('GET', '/api/selection')[1]['objects'], [o])
        for bad in (dict(o, size=[1, 2]), dict(o, center=[1, 2, 'x']), dict(o, name=5), 'x', dict(name='a', id='b')): self.assertEqual(self.ask('POST', '/api/selection', dict(room='den', objects=[bad]))[0], 400)
        self.assertEqual(self.ask('POST', '/api/selection', dict(room='nope', objects=[]))[0], 404); s, d = self.ask('POST', '/api/views', dict(room='den', name='View 1', view=dict(EYE, junk=1), state=dict(yaw=1, eye=[0, 1, 0], vertical=True, junk='x'))); self.assertEqual(d['views']['View 1'], dict(EYE, state=dict(yaw=1, eye=[0, 1, 0], vertical=True)))
        self.assertEqual(self.ask('GET', '/api/views?id=demo_room')[1], dict(views={})); self.assertEqual(list(self.ask('GET', '/api/views?id=den')[1]['views']), ['View 1']); self.assertEqual(self.ask('POST', '/api/views', dict(room='den', name='View 1'))[1], dict(views={}))
        for bad in (dict(EYE, eye=[0, 0]), dict(EYE, target=EYE['eye']), dict(EYE, aspect='1:1'), dict(EYE, lens_mm=0), dict(EYE, hidden='x'), dict(EYE, hidden=[1]), dict(EYE, mode='fly'), None): self.assertEqual(self.ask('POST', '/api/render', dict(room='den', kind='blender', view=bad))[0], 400, bad)
    def test_picture_by_blender(self):
        self.blender('printf PNG > "$out"'); s, d = self.ask('POST', '/api/render', dict(room='den', kind='blender', view=dict(EYE, hidden=['Ceiling']), light='night')); self.assertEqual(s, 200, d); self.v.renderer.thread.join(); j = self.job(); self.assertEqual((j['what'], j['light'], j['view']['hidden'], j['view']['camera']['width']), ('image', 'night', ['Ceiling'], 1600))
        st = self.ask('GET', '/api/render')[1]; self.assertEqual((st['id'], st['state']), (d['job'], 'done')); self.assertEqual(self.ask('GET', '/picture.png?id=' + d['job'], raw=True)[1], b'PNG'); self.assertEqual([i['by'] for i in self.post('/renders', dict(room='den'))[1]['items']], ['Blender']); self.assertEqual(self.sync(room='den')['render'], None)       # in the gallery of the app, but not as a job of the phone
        os.remove(self.bin + '/blender'); self.assertIsNotNone(self.b.renderer.check()); self.v.renderer.command = None; self.assertEqual(self.ask('POST', '/api/render', dict(room='den', kind='blender', view=EYE))[0], 409)
    def test_finished_render_in_the_chat(self):
        with open(self.bin + '/big.png', 'wb') as f: f.write(png())
        def small(source, target, side): open(target, 'wb').write(b'SMALL'); return True
        def news():
            out = io.StringIO()
            with mock.patch.object(service, 'DATA', self.b.data), contextlib.redirect_stdout(out): service.main(['news'])
            return out.getvalue()
        news(); self.blender('cp "%s/big.png" "$out"' % self.bin)
        with mock.patch('photos.shrink', small): self.ask('POST', '/api/render', dict(room='den', kind='blender', view=EYE)); self.v.renderer.thread.join(); self.assertEqual(self.post('/render', dict(room='den', what='image'))[0], 202); self.b.renderer.thread.join()
        t = news(); self.assertEqual(t.count('a render is finished: "Den"'), 2, t); files = re.findall(r'!\[Render\]\(<(.*?)>\)', t); self.assertEqual(len(files), 2); self.assertTrue(all(os.path.isabs(f) and open(f, 'rb').read() == b'SMALL' for f in files)); self.assertNotIn('finished', news())
        with mock.patch('photos.shrink', small): self.post('/render', dict(room='den', what='image')); self.b.renderer.thread.join()
        name = self.b.renderer.job['name']; self.assertEqual(self.post('/discard', dict(room='den', name=name))[0], 200); self.assertIn('deleted again', news())
        with mock.patch('photos.shrink', lambda *a: False): self.post('/render', dict(room='den', what='image')); self.b.renderer.thread.join()
        t = news(); self.assertIn('finished', t); self.assertNotIn('![', t); self.post('/render', dict(room='den', what='blend')); self.b.renderer.thread.join(); self.assertNotIn('finished', news())
        with mock.patch.object(self.b.events, 'picture', side_effect=OSError('x')): self.post('/render', dict(room='den', what='image')); self.b.renderer.thread.join(); self.assertEqual(self.b.renderer.job['state'], 'done')
    def test_view_for_the_chat(self):
        self.b.spaces['den'].store.apply(dict(upsert=[bed(x=0, z=.6, yaw=0), dict(shelf(wall='wall-3', along=2), name='Secret shelf')]), {}); body = dict(room='den', kind='image', light='evening', visible=[], view=dict(EYE, hidden=['Secret shelf']), png=base64.b64encode(png()).decode())
        self.assertEqual(self.ask('POST', '/api/render', body)[0], 200); r = self.v.report(); t = r['request']['text']; self.assertIn('Time of day: evening', t); self.assertRegex(t, r'1\. "Bed": [\d.]+ m away, box'); self.assertNotIn('Secret', t); self.assertEqual(open(r['request']['picture'], 'rb').read(), png()); self.assertEqual(events.read(self.b.data)['events'][-1]['kind'], 'asked')
        for bad in ('', '%%', base64.b64encode(b'GIF').decode(), base64.b64encode(png(20, 20)).decode()): self.assertEqual(self.ask('POST', '/api/render', dict(body, png=bad))[0], 400)
        top = dict(EYE, eye=[0, 9, 0], target=[0, 1, 0], up=[0, 0, -1], projection='orthographic', mode='top', hidden=['Ceiling']); self.assertEqual(self.ask('POST', '/api/render', dict(body, view=top))[0], 200); self.assertIn('"Bed"', self.v.report()['request']['text'].split('\n\n')[1]); out = self.b.spaces['den'].store
    def test_camera(self):
        c = viewer.camera_of(dict(EYE, eye=[0, 1.5, 0], target=[0, 1.5, 2])); e, f = viewer.Eye(c), frames.Camera(c); self.assertEqual((c['width'], c['height']), (1600, 1200)); self.assertAlmostEqual(c['right'][0], -1); self.assertAlmostEqual(c['up'][1], 1)
        for a, b in zip(e.project([.4, 1.1, 2]), f.project([.4, 1.1, 2])): self.assertAlmostEqual(a, b)
        s = viewer.Eye(viewer.camera_of(dict(EYE, eye=[0, 1.5, 0], target=[0, 1.5, 2], shift=.5))); self.assertAlmostEqual(s.project([0, 1.5, 2])[1], .75); o = viewer.Eye(viewer.camera_of(dict(EYE, projection='orthographic', eye=[0, 1.5, 0], target=[0, 1.5, 2], ortho_width=4))); self.assertAlmostEqual(o.project([-1, 1.5, 9])[0], .75); self.assertAlmostEqual(o.start([-1, 1.5, 9])[2], 0)
    def test_for_the_assistant(self):
        c = control.Control(self.b.data, dict(viewer=self.v.report, tool=self.b.connector.local)); self.addCleanup(c.stop); self.ask('POST', '/api/selection', dict(room='den', objects=[dict(name='Bed', id='bed-1', size=[1.6, .5, 2], center=[0, .2, .4])])); out = io.StringIO()
        def run(*a, text=''):
            out = io.StringIO()
            with mock.patch.object(service, 'DATA', self.b.data), contextlib.redirect_stdout(out), mock.patch.object(sys, 'stdin', io.StringIO(text)): r = service.main(list(a))
            return r, out.getvalue()
        r, t = run('viewer'); self.assertEqual(r, 0); self.assertIn('http://127.0.0.1:%d/' % self.port, t); self.assertIn('id bed-1', t); self.assertIn('"Den"', t)
        r, t = run('tool', 'get_room', '-', text='{"room": "den", "guide": false}'); self.assertEqual(r, 0); rev = json.loads(t)['revision']; r, t = run('tool', 'apply_changes', '-', text=json.dumps(dict(room='den', revision=rev, changes=dict(upsert=[bed(x=0, z=.4, yaw=0)]), request='A bed', summary='Done.'))); self.assertEqual(r, 0, r); self.assertIn('bed-1', self.b.spaces['den'].store.objects)
        self.assertIn('render_preview', json.dumps([x['name'] for x in __import__('connector').TOOLS])); self.assertIn('The tools are', run('tool', 'render_preview', '-', text='{"room": "den"}')[0]); self.assertIn('no room', run('tool', 'get_room', '-', text='{"room": "../x"}')[0]); self.assertIn('cannot be read', run('tool', 'get_room', '-', text='{')[0])


class SandboxTest(ViewerBase):
    def test_blender_is_not_started(self):
        self.blender('printf GLB > "$out"'); r = renders.Renderer('renders', self.bin + '/blender')
        with mock.patch.dict(os.environ, CODEX_SANDBOX='seatbelt'), mock.patch.object(sys, 'platform', 'darwin'): self.assertEqual(r.start(self.b.spaces['den'], 'image', checked=True), renders.SANDBOX); self.assertEqual(r.check(), renders.SANDBOX)
        self.assertEqual(self.runs(), 0); self.assertIsNone(r.start(self.b.spaces['den'], 'glb')); r.thread.join(); self.assertEqual(self.runs(), 1)


class PageTest(ViewerBase):
    def start(self, timeout=20): super().start(timeout); path = os.environ.get('RV_BLENDER'); [setattr(r, k, path) for r in (self.b.renderer, self.b.viewer.export, self.b.viewer.renderer) for k in ('given', 'command')]
    def test_in_a_browser(self):
        try: from playwright.sync_api import sync_playwright
        except ImportError: self.skipTest('needs playwright')
        if self.b.renderer.check(): self.skipTest(self.b.renderer.check())
        s = self.b.spaces['den']; s.store.apply(s.store.check(dict(upsert=[bed(x=0, z=.4, yaw=0)], surfaces={'floor': dict(pattern='wood', color='#805030'), 'wall-1': dict(pattern='brick', color='#A05038')}))[0], {}); d = self.b.spaces['demo_room']; d.store.apply(dict(upsert=DEMO), {}); keep = os.environ.get('RV_KEEP')
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']); page = browser.new_page(viewport=dict(width=1280, height=800)); told, outside = [], []; page.on('console', lambda m: told.append(m.text) if m.type in ('error', 'warning') else None); page.on('pageerror', lambda e: told.append(str(e)))
            
            def until(js, seconds=90):          # wait_for_function needs eval, which the page forbids
                end = time.time() + seconds
                while not page.evaluate(js): self.assertLess(time.time(), end, (js, page.inner_text('#note'), page.inner_text('#status'), told)); time.sleep(.1)
            page.on('request', lambda r: outside.append(r.url) if not r.url.startswith(('http://127.0.0.1:%d/' % self.port, 'blob:', 'data:')) else None); shot = lambda n: keep and page.screenshot(path='%s/%s.png' % (keep, n)); count = lambda n: until('document.getElementById("count").textContent.startsWith("%d objects")' % n); status = lambda t: until('document.getElementById("status").textContent.includes(%s)' % json.dumps(t), 300)
            page.goto('http://127.0.0.1:%d/#demo_room' % self.port); until('/^[0-9]+ objects/.test(document.getElementById("count").textContent)'); time.sleep(1); shot('demo_orbit'); self.assertIn('Table', page.inner_text('#objects')); page.click('#walk'); time.sleep(.5); shot('demo_walk')
            page.select_option('#room', 'den'); count(12); time.sleep(.5); shot('den_orbit'); self.assertEqual(page.inner_text('#walls'), 'Show walls'); page.click('#objects >> text=Bed'); until('document.getElementById("selectionStatus").textContent.includes("knows")'); self.assertEqual([o['id'] for o in self.v.read('selection.json', {})['objects']], ['bed-1']); self.assertIn('1.60 × 0.50 × 2.00', page.inner_text('#selection'))
            b = page.locator('#view').bounding_box(); page.click('#clearSelection'); page.click('#top'); time.sleep(.5); page.mouse.click(b['x'] + b['width'] / 2, b['y'] + b['height'] / 2); until('document.getElementById("selection").textContent.includes("Bed")'); shot('den_top')
            page.click('#walk'); page.select_option('#ratio', '16:9'); page.click('#view'); page.keyboard.down('d'); time.sleep(.4); page.keyboard.up('d'); page.click('#clearSelection'); page.click('#saveView'); status('View 1 saved'); x = self.ask('GET', '/api/views?id=den')[1]['views']['View 1']; self.assertEqual(x['aspect'], '16:9'); self.assertGreater(x['eye'][0], .1)
            page.click('#orbit'); page.select_option('#saved', 'View 1'); page.click('#loadView'); time.sleep(.3); shot('den_walk')
            page.click('#renderRequest'); status('The view is saved'); r = self.v.report()['request']; self.assertEqual(viewer.png_size(open(r['picture'], 'rb').read()), (1536, 864)); keep and shutil.copy(r['picture'], keep + '/request.png')
            page.select_option('#renderType', 'blender'); page.click('#renderRequest'); status('gallery'); until('document.getElementById("result").naturalWidth == 1920'); keep and shutil.copy(self.v.picture(self.v.renderer.job['id']), keep + '/blender.png')
            s.store.apply(s.store.check(dict(upsert=[shelf(wall='wall-3', along=2)]))[0], {}); count(13); self.assertIn('Shelf', page.inner_text('#objects')); time.sleep(.3); self.assertEqual(page.input_value('#ratio'), '16:9'); shot('den_changed')           # by itself, the view stays
            print('\nconsole:', told, '\noutside:', outside); self.assertEqual(outside, []); self.assertEqual([t for t in told if 'GL Driver' not in t and 'GPU stall' not in t], []); browser.close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s') if '-v' in sys.argv else logging.getLogger('bridge').addHandler(logging.NullHandler())
    unittest.main(warnings='ignore')
