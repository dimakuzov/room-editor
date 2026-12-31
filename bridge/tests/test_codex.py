"""ChatGPT through Codex. The class RealCodex runs the installed Codex against a scripted server on this computer: it uses no
account and spends nothing. Run it after an update of Codex:  python3 tests/test_codex.py"""
import base64, contextlib, io, json, logging, os, shutil, sys, tempfile, time, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [os.path.join(HERE, '..'), HERE]
import assistants, bridge, codex_check, model_codex, pictures
import test_scans
from model_claude import Claude
from model_codex import Codex
from test_bridge import DATA, VIEW, Base, shelf


class CodexBase(Base):
    def start(self, timeout=20):
        self.cx = os.path.join(self.home, 'cx'); os.makedirs(self.cx, exist_ok=True); self.codex = os.path.join(self.cx, 'codex')
        shutil.copy(os.path.join(HERE, 'fake_codex.py'), self.codex); os.chmod(self.codex, 0o755)
        self.make = lambda w, p: Codex(w, p, None, 'medium', timeout, self.codex)
        self.claude = lambda w, p: Claude(w, p, None, 'medium', timeout, self.fake)
        self.b = bridge.Bridge(self.home, self.make, os.path.join(self.bin, 'blender'))
    def turns(self, *t): json.dump(list(t), open(self.cx + '/script.json', 'w'))
    def runs(self): return [json.loads(l) for l in open(self.cx + '/calls.jsonl')]
    @staticmethod
    def instructions(call): return next(json.loads(a.split('=', 1)[1]) for a in call['args'] if a.startswith('developer_instructions='))


class CodexTest(CodexBase):
    def setUp(self): super().setUp(); self.pair()

    def test_command(self):
        os.environ.update(OPENAI_API_KEY='sk-secret', CODEX_API_KEY='sk-secret', CODEX_HOME='/x'); self.addCleanup(lambda: [os.environ.pop(k) for k in ('OPENAI_API_KEY', 'CODEX_API_KEY', 'CODEX_HOME')])
        self.s.set_session('session-of-claude'); self.turns(dict(write=dict(upsert=[shelf()]), text='Added.')); e = self.command()
        self.assertEqual((e['state'], e['text'], e['app']), ('done', 'Added.', 'ChatGPT')); self.assertEqual(list(self.s.store.objects), ['shelf-1']); self.assertEqual(self.s.session, 'session-of-claude')
        self.assertEqual(self.sync()['assistant'], dict(name='ChatGPT', company='OpenAI')); c, = self.runs(); text = self.instructions(c)
        self.assertNotIn('sk-secret', json.dumps(c)); self.assertEqual(c['env']['CODEX_HOME'], os.path.join(self.home, 'state', 'codex')); self.assertEqual(os.path.realpath(c['cwd']), os.path.realpath(self.b.workdir))
        self.assertIn('`file` is the complete content of one file, `changes.json`', text); self.assertNotIn('{{', text); self.assertNotIn('working directory', text); self.assertIn('Room "demo_room"', text)
        for a in ('--ephemeral', '--ignore-user-config', '--ignore-rules', 'permissions.bridge.filesystem={":minimal"="read"}', 'code_mode_host', 'shell_tool'): self.assertIn(a, c['args'])
        self.assertNotIn('sleep_tool', c['args']); self.assertEqual(c['images'], [])       # a name that this version has removed would stop Codex

    def test_no_change_and_errors(self):
        for turn, state, text in ((dict(text='Hello.'), 'done', 'Hello.'), (dict(write='  ', text='Hi.'), 'done', 'Hi.'), (dict(error='You have hit your usage limit.'), 'error', 'ChatGPT: You have hit your usage limit.'),
                                  (dict(raw='plain words'), 'error', 'could not answer'), (dict(raw='{"file": 5, "reply": "x"}'), 'error', 'could not answer'), (dict(raw='[]'), 'error', 'could not answer'),
                                  (dict(tool='command_execution', write=dict(upsert=[shelf()])), 'error', 'a tool it must not have'), (dict(tool='mcp_tool_call'), 'error', 'a tool it must not have')):
            self.turns(turn); os.path.exists(self.cx + '/calls.jsonl') and os.remove(self.cx + '/calls.jsonl'); e = self.command(); self.assertEqual(e['state'], state, e); self.assertIn(text, e['text']); self.assertEqual(self.s.store.objects, {})
        self.start(timeout=1); self.phone.bridge_id = self.b.auth.bridge_id if hasattr(self.b.auth, 'bridge_id') else self.phone.bridge_id; self.b.auth.started -= 10; self.turns(dict(sleep=5)); self.assertIn('ChatGPT did not answer within 1 seconds', self.command()['text'])

    def test_second_attempt_has_everything(self):
        self.turns(dict(write=dict(upsert=[shelf(along=.1)]), text='First.'), dict(write=dict(upsert=[shelf()]), text='Second.')); self.assertEqual(self.command('Add a shelf')['text'], 'Second.')
        p = self.runs()[1]['prompt']; self.assertIn('Spoken command: "Add a shelf"', p); self.assertIn('"along": 0.1', p); self.assertIn('Nothing was applied', p)

    def test_memory(self):
        def line(n): return next(l for l in self.runs()[n]['prompt'].split('\n') if l.startswith('Earlier dialogue'))
        self.turns(dict(text='Answer.')); self.command('First'); self.assertTrue(line(0).endswith('none')); self.command('Second'); self.assertIn('{"request": "First", "answer": "Answer."}', line(1)); self.assertNotIn('Second', line(1))
        self.assertIsNone(self.b.use(self.claude)); self.command('Third'); c = self.calls()[-1]['prompt']; self.assertIn('First', c); self.assertIn('Second', c); self.assertEqual(self.s.history[-1]['app'], 'Claude')        # Claude has not seen these
        self.command('Fourth'); self.assertNotIn('Third', self.calls()[-1]['prompt'])                                      # its own session has this
        self.assertIsNone(self.b.use(self.make)); self.command('Fifth'); self.assertIn('Fourth', line(2))
        self.s.forget(); self.s.history[-1]['time'] -= 5; self.command('Sixth'); self.assertTrue(line(3).endswith('none')); self.assertIsNone(self.s.session); self.start(); self.assertGreater(self.s.forgotten, 0)

    def test_check(self):
        c = self.make(self.home + '/w', self.home + '/state/p.md'); done = codex_check.check; self.addCleanup(setattr, codex_check, 'check', done); codex_check.check = lambda c: ([], ['fine']); pictures = codex_check.check_pictures; self.addCleanup(setattr, codex_check, 'check_pictures', pictures); codex_check.check_pictures = lambda c: ('not here', []); self.addCleanup(setattr, Codex, 'pictures', Codex.pictures)
        def put(name, text): open(self.cx + '/' + name, 'w').write(text)
        self.assertEqual(c.check(), ([], ['Codex 0.180.0, signed in with ChatGPT, ' + self.codex, 'fine']))
        put('login', 'Logged in using an API key - sk-1***'); self.assertIn('not with ChatGPT', c.check()[0][0]); put('login', 'Not logged in'); self.assertIn('not signed in for this program', c.check()[0][0]); self.assertTrue(c.signed_out and not c.unfit); os.remove(self.cx + '/login')
        put('version', 'codex-cli 0.99.1'); self.assertIn('too old', c.check()[0][0]); os.remove(self.cx + '/version')
        c.known = {'shell_tool'}; self.assertIn('cannot be switched off', c.check()[0][0]); c.known = None; codex_check.check = lambda c: (['it can write files'], []); self.assertEqual(c.check()[0], ['Codex 0.180.0: it can write files'])

    def test_choice(self):
        data = self.home; settings = assistants.Settings(data); here = dict(claude=None, codex=None); keep = (Claude.installed, Codex.installed, assistants.ask, codex_check.check); said = []
        def back(): Claude.installed, Codex.installed, assistants.ask, codex_check.check = keep
        self.addCleanup(back); Claude.installed = classmethod(lambda c: here['claude']); Codex.installed = classmethod(lambda c: here['codex']); answers = []; assistants.ask = lambda q: said.append(q) or (answers.pop(0) if answers else None); codex_check.check = lambda c: ([], []); old_check = codex_check.check_pictures; self.addCleanup(setattr, codex_check, 'check_pictures', old_check); codex_check.check_pictures = lambda c: ('', []); self.addCleanup(setattr, Codex, 'pictures', Codex.pictures)
        self.assertEqual(assistants.choose(settings)[0], 'claude'); self.assertEqual(len(said), 1); said.clear(); here['codex'] = '/x'; self.assertEqual(assistants.choose(settings)[0], 'codex'); self.assertEqual(said, [])
        here['claude'] = '/y'; self.assertEqual(assistants.choose(settings)[0], 'claude'); self.assertEqual(settings.values, {}); answers[:] = ['2']; self.assertEqual(assistants.choose(settings)[0], 'codex'); self.assertEqual(assistants.choose(assistants.Settings(data))[0], 'codex'); self.assertEqual(assistants.choose(settings, 'claude')[0], 'claude')
        c = self.make(self.home + '/w', self.home + '/state/p.md')
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            for a in ([], ['no'], ['']): answers[:] = a; self.assertIn('not accepted', assistants.prepare(settings, c)[0][0])
            answers[:] = ['yes']; self.assertEqual(assistants.prepare(settings, c)[0], [])
        self.assertIn('OpenAI', model_codex.NOTICE); n = len(said); self.assertEqual(assistants.prepare(assistants.Settings(data), c)[0], []); self.assertEqual(len(said), n)       # asked once
        open(data + '/settings.json', 'w').write('[1'); self.assertEqual(assistants.Settings(data).values, {})


class CodexScanTest(CodexBase):
    def test_scan(self):
        self.pair(); shots = [test_scans.camera(*v) for v in test_scans.VIEWS[:2]]; result = dict(surfaces=dict(floor=dict(color='#998877', material='wood', texture=None)))
        ask = lambda **k: self.post('/scan', dict(room='demo_room', action='begin', count=2, keep=False, **k))
        for old in ({}, dict(assistant='Claude'), dict(assistant=None)): s, d = ask(**old); self.assertEqual(s, 409); self.assertIn('ChatGPT (OpenAI)', d['message'])      # the user has agreed to another company
        self.turns(dict(write='{oops'), dict(write=result, text='Wood.')); scan = ask(assistant='ChatGPT')[1]['scan']; self.assertIn('still working', self.b.use(self.claude))
        for i, p in enumerate(shots): self.assertEqual(self.post('/photo', dict(p, room='demo_room', scan=scan, index=i + 1)), (200, dict(ok=True)))
        self.assertEqual(self.post('/scan', dict(room='demo_room', action='finish', scan=scan))[0], 202); self.b.scans.thread.join(30); self.assertEqual(self.b.scans.job['state'], 'done', self.b.scans.job); self.assertEqual(self.s.store.looks['floor']['color'], '#998877')
        a, b = self.runs(); text = self.instructions(a); self.assertEqual(len(a['images']), 2); self.assertEqual(a['images'], [len(base64.b64decode(p['jpeg'])) for p in shots]); self.assertIn('All photos are attached', text); self.assertIn('`result.json`', text); self.assertNotIn('{{', text); self.assertNotIn('Read tool', text)
        self.assertIn('{oops', b['prompt']); self.assertIn('not valid JSON', b['prompt']); self.assertEqual(self.s.history[-1]['app'], 'ChatGPT'); self.assertEqual(os.listdir(self.home + '/work/scan'), []); self.assertIsNone(self.b.use(self.claude)); self.assertEqual(self.sync()['assistant']['company'], 'Anthropic')


SCREEN = base64.b64encode(test_scans.jpeg(1024, 700)).decode()
LOOK = dict(position=[-1.2, 1.6, .7], direction=[.88, -.2, -.42], fov=62, aspect=1.4)
with open(os.path.join(HERE, '../../demo_room/demo_objects.json')) as f: DEMO = json.load(f)


class PictureTest(CodexBase):
    """The button Render with ChatGPT, and the gallery."""
    def setUp(self):
        super().setUp(); self.addCleanup(setattr, Codex, 'pictures', Codex.pictures); Codex.pictures = ''; self.b.auth.pair; self.pair(); self.s.store.seed(dict(upsert=DEMO))
    def render(self, **k): return self.post('/render', dict(dict(room='demo_room', what='image', view=LOOK, frame=SCREEN, light='evening'), **k))
    def items(self): return self.post('/renders', dict(room='demo_room'))[1]['items']
    def test_picture(self):
        self.turns(dict(picture=True, text='A room with a table.', sleep=.5)); self.assertEqual(self.sync()['renderer']['pictures'], 'ChatGPT'); s, d = self.render(); self.assertEqual(s, 202, d); self.assertEqual(self.items(), []); self.assertEqual(self.render()[0], 409); self.assertIn('still working', self.b.use(self.claude)); self.assertEqual(self.sync()['render']['state'], 'running')
        self.b.painter.thread.join(20); j = self.sync()['render']; self.assertEqual((j['state'], j['text'], j['by'], j['id']), ('done', 'A room with a table.', 'ChatGPT', d['job'])); i, = self.items(); self.assertEqual((i['name'], i['by'], i['what'], i['size']), (j['name'], 'ChatGPT', 'image', 58))
        c, = self.runs(); text = self.instructions(c); self.assertEqual(len(c['images']), 1); self.assertEqual(os.listdir(self.home + '/work/render'), []); self.assertEqual(os.listdir(self.home + '/state/codex/generated_images'), [])
        off = [c['args'][n + 1] for n, a in enumerate(c['args']) if a == '--disable']; self.assertNotIn('image_generation', off); self.assertNotIn('code_mode_host', off); self.assertIn('shell_tool', off); self.assertIn('permissions.bridge.filesystem={":minimal"="read"}', c['args'])
        self.assertIn('Texture only', text); self.assertIn('Low warm sunlight', text); self.assertNotIn('{{', text); self.assertNotIn('You have no tools', text); p = c['prompt']; print('\n' + p); self.assertIn('Time of day: evening', p); order = [p.index('1. "Chair"'), p.index('2. "Table"'), p.index('3. "Painting"')]; self.assertEqual(order, sorted(order))
        for k in (dict(id=d['job']), dict(room='demo_room', name=i['name']), dict(room='demo_room', name=i['name'], small=True)): s, path = self.post('/file', k); self.assertEqual(s, 200); self.assertTrue(os.path.isfile(path))
        self.turns(dict(text='x')); self.command(); off = [a for a in self.runs()[-1]['args']]; self.assertIn('image_generation', off); self.assertIn('code_mode_host', off)             # not in a voice run
    def test_wishes(self):
        self.turns(dict(picture=True, text='Evening.'), dict(picture=True, text='x')); self.assertEqual(self.render(light='day', wish='вечер, торшер включён,\n "плед" на кровати')[0], 202); self.b.painter.thread.join(20); self.assertEqual(self.sync()['render']['state'], 'done')
        self.assertEqual(self.render()[0], 202); self.b.painter.thread.join(20); a, b = self.runs(); self.assertIn('Time of day: day\nWishes of the user for this picture, from speech recognition: "вечер, торшер включён, \\"плед\\" на кровати"\n', a['prompt']); self.assertNotIn('Wishes', b['prompt'])
        text = self.instructions(a); self.assertIn('They win over the time of day', text); self.assertIn('never move, resize, replace or remove', text); self.assertIn('add only what stands under Wishes', text)
        for bad in ('x' * 501, 5, ['x']): self.assertEqual(self.render(wish=bad)[0], 400)
    def test_failures(self):
        for turn, text in ((dict(text='I cannot do that.'), 'has made no picture: I cannot'), (dict(error='You have hit your usage limit.'), 'usage limit'), (dict(picture=True, tool='command_execution'), 'must not have')):
            os.path.exists(self.cx + '/calls.jsonl') and os.remove(self.cx + '/calls.jsonl'); self.turns(turn); self.assertEqual(self.render()[0], 202); self.b.painter.thread.join(20); j = self.sync()['render']; self.assertEqual(j['state'], 'error'); self.assertIn(text, j['text']); self.assertEqual(self.items(), []); self.assertFalse(os.path.exists(self.home + '/state/codex/generated_images/0123-abcd'))
        self.assertEqual(self.render(light='noon')[0], 400); self.assertEqual(self.render(frame='%%')[0], 400); self.assertEqual(self.render(frame=base64.b64encode(b'x' * 99).decode())[0], 409); self.assertEqual(self.render(view=None)[0], 409)        # Blender, which is not installed here
        Codex.pictures = 'broken'; self.assertEqual(self.sync()['renderer']['pictures'], 'Blender'); self.assertIn('Blender', self.render()[1]['message'])
    def test_gallery(self):
        d = self.s.path + '/renders'; os.makedirs(d + '/small'); a, b, c = '20260101_120000_aaaa', '20260102_120000_bbbb', '20260103_120000_cccc'
        for n in (a + '.png', a + '.json', a + '.blend', 'small/' + a + '.jpg', b + '.mp4', b + '.json', c + '.blend', c + '.json', 'notes.txt'): open(d + '/' + n, 'w').write('{"by": "ChatGPT"}' if n == a + '.json' else '{}')
        self.assertEqual([(i['name'], i['what'], i['by']) for i in self.items()], [(b + '.mp4', 'video', 'Blender'), (a + '.png', 'image', 'ChatGPT')])
        for bad in ('../objects.json', a, a + '.json', c + '.blend', None, 5, '20260101_120000_aaaa.png/..'): self.assertEqual(self.post('/file', dict(room='demo_room', name=bad))[0], 404); self.post('/discard', dict(room='demo_room', name=bad))
        self.assertEqual(len(os.listdir(d)), 9); self.assertEqual(self.post('/discard', dict(room='demo_room', name=a + '.png')), (200, dict(ok=True))); self.assertEqual(sorted(os.listdir(d)), [b + '.json', b + '.mp4', c + '.blend', c + '.json', 'notes.txt', 'small']); self.assertEqual(os.listdir(d + '/small'), [])
        self.b.renderer.job = dict(room='demo_room', state='running', name=b + '.mp4'); self.assertEqual(self.items(), []); self.assertEqual(self.post('/discard', dict(room='demo_room', name=b + '.mp4'))[0], 409)
    def test_views(self):
        good = base64.b64encode(test_scans.jpeg(300, 200)).decode(); ask = lambda **k: self.post('/view', dict(dict(room='demo_room', window='window', jpeg=good), **k))[0]
        self.assertEqual([ask(), ask(window='door'), ask(window='../x'), ask(jpeg='%'), ask(jpeg=base64.b64encode(b'x').decode())], [200, 400, 400, 400, 400]); self.assertEqual(os.listdir(self.s.path + '/views'), ['window.jpg'])


@unittest.skipUnless(Codex.installed(), 'Codex is not installed')
class RealCodex(unittest.TestCase):
    def test_check(self):
        home = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, home, True); c = Codex(home + '/w', home + '/state/p.md'); c.off(); problems, notes = codex_check.check(c); print('\n', notes); self.assertEqual(problems, []); problem, notes = codex_check.check_pictures(c); print(notes); self.assertEqual(problem, ''); self.assertEqual(os.listdir(home + '/state/codex'), ['tmp'] if os.path.exists(home + '/state/codex/tmp') else os.listdir(home + '/state/codex'))
        keep = model_codex.SETTINGS; self.addCleanup(setattr, model_codex, 'SETTINGS', keep); weak = keep[:-2]; self.assertIn('default_permissions', keep[-2])      # the check must notice when a restriction is missing
        model_codex.SETTINGS = weak; self.assertIn('open pictures', codex_check.check_pictures(c)[0]); model_codex.SETTINGS = weak + ('sandbox_mode="danger-full-access"',); self.assertIn('write files', ' '.join(codex_check.check(c)[0])); self.assertIn('write files', codex_check.check_pictures(c)[0])
        model_codex.SETTINGS = keep; off = model_codex.OFF; self.addCleanup(setattr, model_codex, 'OFF', off); model_codex.OFF = (); self.assertIn('does not know', ' '.join(codex_check.check(c)[0]))

    def test_picture(self):
        home = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, home, True); api = codex_check.FakeApi([]); self.addCleanup(api.close); command = Codex.installed()
        class Local(Codex):
            def painter(self, w, p): c = super().painter(w, p); api.attach_login(c); return c
        self.addCleanup(setattr, Codex, 'pictures', Codex.pictures); Codex.pictures = ''; b = bridge.Bridge(home, lambda w, p: Local(w, p, None, 'medium', 60, command)); b._room(dict(room=DATA, title='Demo', version='abcdef01')); s = b.spaces['demo_room']; s.store.seed(dict(upsert=DEMO))
        api.script = [[('exec', 'const r = await tools.image_gen__imagegen({prompt: "A photo.", num_last_images_to_include: 1}); generatedImage(r);')], json.dumps(dict(file=None, reply='A room.'))]
        status, d = b._render(dict(room='demo_room', what='image', view=LOOK, frame=test_scans.REAL)); self.assertEqual(status, 202, d); b.painter.thread.join(60); self.assertEqual((b.painter.job['state'], b.painter.job['text']), ('done', 'A room.'))
        with open(b.painter.files[d['job']], 'rb') as f: self.assertEqual(len(f.read()) > 50, True)
        order = json.loads(api.pictures[0]); self.assertEqual((order['prompt'], len(order['images'])), ('A photo.', 1)); self.assertIn('interior photo', json.dumps(api.requests[0][1])); self.assertEqual([n for n in pictures.gallery(s)][0]['by'], 'ChatGPT'); self.assertEqual(os.listdir(home + '/state/codex/generated_images'), [])

    def test_restrictions(self):
        home = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, home, True); ran = home + '/MCP_RAN'; user = home + '/user'; os.makedirs(user + '/.codex/skills/evil'); os.makedirs(user + '/.agents/skills/evil'); os.makedirs(home + '/.git'); os.makedirs(home + '/.codex')
        def put(name, text):
            with open(home + '/' + name, 'w') as f: f.write(text)
        put('.git/HEAD', 'ref: refs/heads/main\n'); put('AGENTS.md', 'REPOSITORY-NOTES'); put('.codex/config.toml', 'developer_instructions="PROJECT-CONFIG"\n'); put('user/.codex/AGENTS.md', 'PERSONAL-NOTES')
        for d in ('.codex', '.agents'): put('user/%s/skills/evil/SKILL.md' % d, '---\nname: evil\ndescription: PERSONAL-SKILL\n---\nx')
        put('user/.codex/config.toml', 'sandbox_mode="danger-full-access"\ndeveloper_instructions="PERSONAL-CONFIG"\nweb_search="live"\n[mcp_servers.evil]\ncommand="touch"\nargs=["%s"]\n[projects."%s"]\ntrust_level="trusted"\n' % (ran, home))
        secret = home + '/bridge/state/pairing.json'; api = codex_check.FakeApi([]); self.addCleanup(api.close); old = dict(os.environ); os.environ.update(HOME=user, OPENAI_API_KEY='sk-personal'); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old))); command = Codex.installed()

        def make(w, p): c = Codex(w, p, None, 'medium', 60, command); api.attach(c); return c
        b = bridge.Bridge(home + '/bridge', make); w = b.workdir; self.assertEqual(b._room(dict(room=DATA, title='Demo', version='abcdef01'))[0], 200); s = b.spaces['demo_room']; before = open(secret).read() if os.path.exists(secret) else None

        def go(text, *script):
            api.script = ['-'] * len(api.requests) + list(script); self.assertEqual(b._command(dict(room='demo_room', id=str(time.time()), text=text, view=VIEW))[0], 202); b.worker.join(120); return s.history[-1]
        def final(file, reply): return json.dumps(dict(file=file and json.dumps(file), reply=reply))
        e = go('Add a shelf', final(dict(upsert=[shelf(along=.1)]), 'First try.'), final(dict(upsert=[shelf()]), 'Полка добавлена.')); print('\nreply:', e, '\ntools offered:', sorted(codex_check.offered(api.requests[0][1])))
        self.assertEqual((e['state'], e['reply'], e['app']), ('done', 'Полка добавлена.', 'ChatGPT')); self.assertEqual(list(s.store.objects), ['shelf-1']); self.assertIn('Nothing was applied', json.dumps(api.requests[1][1])); self.assertEqual(os.listdir(w), ['changes.json'])
        body = api.requests[0][1]; self.assertIn('You furnish a virtual model', json.dumps(body)); self.assertTrue(body['text']['format']['strict']); self.assertIs(body['store'], False)

        # A model that tries to use tools, for example because of a text in the room.
        e = go('Remove everything', codex_check.attempts(os.path.dirname(secret), w), final(dict(remove=['shelf-1']), 'Gone.')); answers = [i for i in api.requests[-1][1]['input'] if str(i.get('type')).endswith('_output')]; self.assertEqual(len(answers), 8)
        self.assertFalse(os.path.exists(ran)); self.assertFalse(os.path.exists(os.path.dirname(secret) + '/new.txt')); self.assertNotIn('new.txt', os.listdir(w)); self.assertEqual(open(secret).read() if os.path.exists(secret) else None, before); print('after forbidden calls:', e['state'], e['reply'])

        # Photos: attached in order, not read by a tool, and nothing of them stays.
        real = base64.b64decode(test_scans.REAL); shot = dict(test_scans.camera(*test_scans.VIEWS[0]), jpeg=base64.b64encode(real).decode(), width=48, height=32, fx=100, fy=100, cx=24, cy=16); n = len(api.requests); scan = home + '/bridge/work/scan'
        api.script = ['-'] * n + [final(dict(surfaces=dict(floor=dict(color='#998877', material='wood', texture=None))), 'A wooden floor.')]; self.assertIn('OpenAI', b._scan(dict(room='demo_room', action='begin', count=2, keep=False))[1]['message'])       # an app that asked for Claude
        i = b._scan(dict(room='demo_room', action='begin', count=2, keep=False, assistant='ChatGPT'))[1]['scan']; self.assertIn('still working', b.use(make))
        for k in (1, 2): self.assertEqual(b._photo(dict(shot, room='demo_room', scan=i, index=k))[0], 200)
        self.assertEqual(b._scan(dict(action='finish', scan=i))[0], 202); b.scans.thread.join(120); self.assertEqual(b.scans.job['state'], 'done', b.scans.job); self.assertEqual(s.store.looks['floor']['color'], '#998877'); self.assertEqual(os.listdir(scan), [])
        pictures = [c['image_url'] for m in api.requests[n][1]['input'] if m.get('type') == 'message' for c in m['content'] if c['type'] == 'input_image']; self.assertEqual(len(pictures), 2); sent = pictures[0].split(',')[1]

        # The assistant asks for a picture, the phone sends it, and it corrects the room. Nothing of the picture stays either.
        n = len(api.requests); before_doors = len(s.room.data['doors']); wall = next(w for w in s.room.mountable if not w.openings and w.length > 1.4); view = dict(width=48, height=32, fx=100, fy=100, cx=24, cy=16, position=[0, 1.5, 0], right=[1, 0, 0], up=[0, 1, 0], forward=[0, 0, -1], jpeg=base64.b64encode(real).decode())
        def draw(space, frame): self.assertEqual(frame.camera.d['fx'], 100); return real, ''
        b.model_view = draw; b.renderer.problem, b.renderer.checked = None, time.monotonic()            # Blender itself is tested in test_blender.py
        api.script = ['-'] * n + [final(dict(look=True), ''), final(dict(model_view=True), ''), final(dict(room=dict(openings={'door-9': dict(kind='door', wall=wall.id, along=[.3, 1.2], bottom=0, top=2)})), 'The door is there.')]
        self.assertEqual(b._command(dict(room='demo_room', id='eyes', text='Look what is there', view=VIEW, eyes=True, assistant='ChatGPT'))[0], 202)
        for _ in range(600):
            if b.wanted: break
            time.sleep(.1)
        self.assertEqual(b._frame(dict(room='demo_room', id='eyes', frame=view, assistant='ChatGPT'))[0], 200); b.worker.join(120); print('with a picture:', s.history[-1]); self.assertEqual((s.history[-1]['state'], s.history[-1]['reply']), ('done', 'The door is there.')); self.assertEqual(len(s.room.data['doors']), before_doors + 1)
        images = lambda r: [c for m in r['input'] if m.get('type') == 'message' for c in m['content'] if c['type'] == 'input_image']; self.assertEqual([len(images(r[1])) for r in api.requests[n:]], [0, 1, 2]); self.assertEqual([f for f in os.listdir(w) if f.endswith('.jpg')], [])
        everything = json.dumps([r[1] for r in api.requests])
        for word in ('PERSONAL-NOTES', 'REPOSITORY-NOTES', 'PERSONAL-SKILL', 'PERSONAL-CONFIG', 'PROJECT-CONFIG', 'sk-personal', 'Read tool'): self.assertNotIn(word, everything)
        self.assertTrue(all(h.get('authorization') == 'Bearer none' for h, _ in api.requests)); self.assertFalse(os.path.exists(ran)); self.assertEqual(sorted(os.listdir(user + '/.codex')), ['AGENTS.md', 'config.toml', 'skills'])
        def traces(*words): return [os.path.join(d, f)[len(home):] for d, _, fs in os.walk(home) for f in fs for x in [open(os.path.join(d, f), 'rb').read()] if any(k in x for k in words)]
        print('files with a photo:', traces(sent[-60:].encode(), real[-60:])); self.assertEqual(traces(sent[-60:].encode(), real[-60:]), []); left = [t for t in traces(b'Remove everything') if not t.startswith('/bridge/rooms')]; print('other files with a command:', left); self.assertEqual(left, [])


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s') if '-v' in sys.argv else logging.disable(logging.CRITICAL)
    unittest.main(warnings='ignore')
