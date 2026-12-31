"""The bridge without a terminal: the page with the QR code, the questions of service.py, restarts, and the whole way with a stand-in
for launchctl. python3 bridge/tests/test_service.py   (the last part needs zsh, and once the packages from PyPI)"""
import json, logging, os, plistlib, shutil, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); BRIDGE = os.path.dirname(HERE); sys.path[:0] = [BRIDGE, HERE]
from test_bridge import Base
import bridge, control, events, pairing, service

# launchd in small: starts the program of the plist, starts it again after an error, ends it with SIGTERM
LAUNCHCTL = '''#!%s
import os, plistlib, signal, subprocess, sys, time
d = os.path.dirname(os.path.abspath(__file__)); pid = d + '/launchd.pid'
def alive():
    try: p = int(open(pid).read()); os.kill(p, 0); return p
    except (OSError, ValueError): return None
open(d + '/calls', 'a').write(' '.join(sys.argv[1:]) + '\\n'); what = sys.argv[1]
if what == 'print': sys.exit(0 if alive() else 113)
if what == 'bootout':
    p = alive()
    if p: os.kill(p, signal.SIGTERM)
if what == 'bootstrap':
    if os.fork(): time.sleep(.3); sys.exit(0)
    os.setsid(); j = plistlib.load(open(sys.argv[3], 'rb')); open(pid, 'w').write(str(os.getpid())); out = open(j['StandardOutPath'], 'a'); stopping = []
    os.dup2(out.fileno(), 1); os.dup2(out.fileno(), 2); child = [None]
    def end(*_): stopping.append(1); child[0].terminate()
    signal.signal(signal.SIGTERM, end)
    while True:
        child[0] = subprocess.Popen(j['ProgramArguments'], cwd=j['WorkingDirectory'], stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=dict(HOME=os.environ['HOME'], PATH=os.environ['PATH'], USER='x'))
        code = child[0].wait(); open(d + '/ends', 'a').write('%%d\\n' %% code)
        if stopping or code == 0: break
        time.sleep(.5)
    os.remove(pid)
''' % sys.executable


class PageTest(Base):
    def setUp(self):
        super().setUp(); self.now, self.opened, self.links = [1000.0], [], []; self.b.relay = mock.Mock(main=None); self.b.relay.open_pairing = lambda code, s: self.links.append(code) or 'RV1$' + code
        self.funnel = mock.Mock(url=None); self.p = pairing.Pairing(self.b, self.funnel, pairing.Page(self.home, 'connect', self.opened.append), draw=lambda t: '<svg>%s</svg>' % t, clock=lambda: self.now[0])
    def state(self):
        with open(self.home + '/control-pages/connect/state.js') as f: return json.loads(f.read()[6:-1])
    def test_until_paired(self):
        self.p.step(); self.assertEqual(self.opened, [self.home + '/control-pages/connect/page.html']); s = self.state(); self.assertIn(self.links[0], s['code']); self.assertEqual(s['until'], 1300); self.assertEqual(os.stat(self.home + '/control-pages/connect/state.js').st_mode & 0o77, 0); self.assertEqual(os.stat(self.home + '/control-pages').st_mode & 0o77, 0)
        self.now[0] += 200; self.p.step(); self.assertEqual(len(self.links), 1)
        for n in range(2, 6): self.now[0] += 285; self.p.step(); self.assertEqual((len(self.links), len(self.opened)), (n, 1))          # a new code in time, the same page
        self.pair(); self.p.step(); s = self.state(); self.assertEqual((s['title'], s['code']), ('Connected', '')); self.assertIn('Test phone', s['text'])
        self.now[0] += 9999; self.p.step(); self.assertEqual((len(self.links), len(self.opened)), (5, 1))
    def test_paired_through_tailscale_only(self): self.pair(); self.p.count = self.b.paired; self.assertTrue(self.p.missing()); self.p.step(); self.assertEqual(len(self.opened), 1); self.b.relay = None; self.assertFalse(self.p.missing())
    def test_another_phone(self):
        self.pair(); self.b.relay.main = object(); self.p.step(); self.assertEqual(self.opened, []); self.p.ask(); self.assertEqual(len(self.opened), 1); self.assertIn('will be replaced', self.state()['note'])
        for _ in range(9): self.now[0] += 285; self.p.step()
        self.assertEqual(len(self.links), pairing.ROUNDS); self.assertEqual(self.state()['title'], 'Closed'); self.p.ask(); self.assertEqual(len(self.opened), 2)
    def test_address(self):
        self.b.relay = None; self.p.step(); self.assertIn('in a moment', self.state()['text']); self.funnel.url = 'https://a.b.ts.net'; self.p.step(); self.assertIn('https://a.b.ts.net', self.state()['text']); self.p.close(); self.assertNotIn('ts.net', self.state()['text'])


class ControlTest(Base):
    def test_questions(self):
        def bad(d): raise KeyError('x')
        self.assertIsNone(control.ask(self.home, 'status', .2)); c = control.Control(self.home, dict(status=lambda d: dict(got=d.get('n')), bad=bad)); self.addCleanup(c.stop)
        self.assertEqual(control.ask(self.home, 'status', n=5), dict(got=5)); self.assertIn('KeyError', control.ask(self.home, 'bad')['error']); self.assertIn('restart it', control.ask(self.home, 'x')['error']); self.assertEqual(os.listdir(self.home + '/control'), [])
        for name, text in (('ask-' + 'a' * 16 + '.json', '{'), ('ask-' + 'b' * 16 + '.json', '[]'), ('notes.txt', '')): open(self.home + '/control/' + name, 'w').write(text)
        time.sleep(1); self.assertNotIn('ask-' + 'a' * 16 + '.json', os.listdir(self.home + '/control')); c.stop(); time.sleep(.5); self.assertIsNone(control.ask(self.home, 'status', .5))


class SignInTest(Base):
    def test_browser(self):
        from model_codex import Codex
        tool = self.home + '/program'; open(tool, 'w').write('#!/bin/sh\necho "go to https://auth.openai.com/oauth/authorize?x=1"\nread a && exit 9\nexec sleep 20\n'); os.chmod(tool, 0o755); m = Codex(self.home, self.home + '/p.md', command=tool); t = threading.Thread(target=m.sign_in); t.start()
        for _ in range(50):
            if m.login_url: break
            time.sleep(.1)
        self.assertEqual(m.login_url, 'https://auth.openai.com/oauth/authorize?x=1'); m.stop_sign_in(); t.join(5); self.assertFalse(t.is_alive()); self.assertIsNone(m.login)          # asked again, or the bridge ends


class WatchTest(Base):
    def test_update_and_move(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True); put = lambda n, t: open(d + '/' + n, 'w').write(t); put('bridge.py', 'a = 1'); put('x.py', 'b = 1'); w = bridge.Watch(self.b, d)
        self.assertEqual([w.step(), w.step(), w.changed()], [None, None, False]); put('x.py', 'b = = 2'); self.assertEqual([w.step(), w.step(), w.step()], [None] * 3); self.assertTrue(w.changed()); put('x.py', 'b = 33')
        self.b.busy_room = 'demo_room'; self.assertEqual([w.step(), w.step()], [None, None]); self.b.busy_room = None; self.assertEqual(w.step(), 'restart'); shutil.rmtree(d); self.assertEqual([w.step(), w.step()], [None, 'gone'])


class FunnelTest(Base):
    def test_only_chats(self):
        tool = self.home + '/tailscale'; open(tool, 'w').write('#!/bin/sh\necho listener already exists for port 443\nexit 1\n'); os.chmod(tool, 0o755)
        for for_app, level in ((False, 'WARNING'), (True, 'ERROR')):
            f = bridge.Funnel(1); f.command, f.for_app, f.WAIT = tool, for_app, (.1,)
            with self.assertLogs('bridge', 'INFO') as l: f.start(lambda u: None); time.sleep(1); f.stop()
            ends = [r for r in l.records if 'ended' in r.getMessage()]; self.assertEqual([r.levelname for r in ends], [level]); self.assertEqual('cannot reach' in ends[0].getMessage(), for_app); self.assertGreater(f.failed, 1)


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True); self.bin, self.home = self.d + '/bin', self.d + '/home'; os.mkdir(self.bin); os.mkdir(self.home)
        with open(self.bin + '/launchctl', 'w') as f: f.write(LAUNCHCTL)
        os.chmod(self.bin + '/launchctl', 0o755); shutil.copy(os.path.join(HERE, 'fake_claude.py'), self.bin + '/claude'); os.chmod(self.bin + '/claude', 0o755)
        self.port = 18765; self.env = dict(os.environ, HOME=self.home, PATH=self.bin + os.pathsep + os.environ['PATH']); self.addCleanup(self.end)
    def copy(self, name):
        p = '%s/%s' % (self.d, name); shutil.copytree(BRIDGE, p + '/bridge', ignore=shutil.ignore_patterns('tests', '__pycache__'))
        for f in ('service.py', 'bridge.py'):
            with open(p + '/bridge/' + f) as g: t = g.read()
            with open(p + '/bridge/' + f, 'w') as g: g.write(t.replace('8765', str(self.port)).replace("MAC = sys.platform == 'darwin'", 'MAC = True').replace('EVERY = 30', 'EVERY = 1'))
        return p
    def run_it(self, p, *a, code=None):
        r = subprocess.run([p + '/bridge/service.sh', *a], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120); self.assertEqual(r.stderr, ''); self.assertIn(r.returncode, (code,) if code is not None else (0, 3), r.stdout); return r.stdout
    def end(self): subprocess.run([self.bin + '/launchctl', 'bootout', 'x'], env=self.env); time.sleep(2)
    def test_place(self):
        with mock.patch.dict(os.environ, HOME=self.home):
            for q, g in (('Downloads/room', 'Downloads'), ('documents/a/b', 'Documents'), ('Projects/room', None), ('DownloadsOld/x', None)): self.assertEqual(service.guarded(self.home + '/' + q), g)
        self.assertEqual(service.guarded('/Volumes/Disk/room'), 'an external volume')
    @unittest.skipUnless(shutil.which('zsh') and os.path.exists('/bin/zsh') and shutil.which('lsof'), 'needs zsh and lsof')
    def test_whole_way(self):
        import packages
        a, b = self.copy('first room'), self.copy('second'); self.assertIn('not running', self.run_it(a, 'status', code=1)); self.assertIn('service.sh start', self.run_it(a, 'restart', code=1))
        r = subprocess.run([sys.executable, '-c', 'import sys; sys.path[:0]=[%r]; import packages; sys.exit(packages.load(%r))' % (a + '/bridge', a + '/data')], capture_output=True, text=True)
        if r.returncode: self.skipTest('the packages cannot be installed: ' + r.stderr[-200:])
        shutil.copytree(a + '/data/venv', b + '/data/venv', symlinks=True)
        for p in (a, b): open(p + '/data/settings.json', 'w').write('{"relay": "http://127.0.0.1:9"}')
        old = subprocess.Popen([sys.executable, '-B', 'bridge.py', '--no-funnel'], cwd=b + '/bridge', env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); self.addCleanup(old.kill)       # an older one in a window
        for _ in range(60):
            if bridge.in_use(self.port): break
            time.sleep(.5)
        t = self.run_it(a, 'start'); print('\n' + t); self.assertIn('Ending the bridge that runs in a window', t); self.assertEqual(old.wait(10), 0); self.assertIn('running, in the background', t); self.assertIn('Assistant: Claude', t); self.assertIn('NOT CONNECTED', t); self.assertIn('TO DO: USER: open the app', t); self.assertIn('Start at login: yes', t)
        with open(self.home + '/Library/LaunchAgents/roomviewer.bridge.plist', 'rb') as f: j = plistlib.load(f)
        self.assertEqual((j['Label'], j['RunAtLoad'], j['KeepAlive']), ('roomviewer.bridge', True, dict(SuccessfulExit=False))); self.assertTrue(os.path.exists(a + '/data/control-pages/connect/state.js')); self.assertIn('has opened', self.run_it(a, 'qr'))
        with open(a + '/data/bridge.log') as f: log = f.read()
        self.assertNotIn('Traceback', log); self.assertIn('READY in the background', log); self.assertNotIn('ailscale: ', log); code = json.loads(open(a + '/data/control-pages/connect/state.js').read()[6:-1])['code']; self.assertIn('<svg', code)
        self.assertIn('agree first', self.run_it(a, 'assistant', 'codex', code=1))
        self.assertIn('Nothing new. The iPhone is not connected', self.run_it(a, 'news')); self.assertIn('NOTHING for 0.05 minutes', self.run_it(a, 'watch', '0.05')); self.assertIn('How many', subprocess.run([a + '/bridge/service.sh', 'watch', 'x'], env=self.env, capture_output=True, text=True).stdout)
        e = events.Events(a + '/data'); w = subprocess.Popen([a + '/bridge/service.sh', 'watch'], env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True); time.sleep(3); self.assertIsNone(w.poll()); e.heard(); e.room('new', 'Den'); t, _ = w.communicate(timeout=15)
        self.assertEqual(w.returncode, 0); self.assertEqual([l.split(': ', 1)[1] for l in t.strip().split('\n')], ['the iPhone has connected', 'a new model was made: "Den"']); self.assertIn('Nothing new. The iPhone is connected', self.run_it(a, 'news'))
        e.clock = lambda: time.time() + 999; e.step(); t = self.run_it(a, 'news'); self.assertIn('EVENT', t); self.assertIn('disconnected', t); self.assertIn('not connected now', t)
        ends = lambda: open(self.bin + '/ends').read().split() if os.path.exists(self.bin + '/ends') else []
        with open(a + '/bridge/scripts.py', 'a') as f: f.write('\n# new version\n')
        for _ in range(60):
            if '75' in ends(): break
            time.sleep(.5)
        self.assertEqual(ends(), ['75']); time.sleep(4); self.assertIn('running, in the background', self.run_it(a, 'status'))       # started again by itself with the new code
        t = self.run_it(b, 'start'); self.assertIn('Until now the copy in %s' % a, t); self.assertIn('folder ' + b, t); self.assertIn('not running', self.run_it(a, 'status', code=1)); self.assertIn('another copy', self.run_it(a, 'stop', code=1))
        self.assertIn('next login', self.run_it(b, 'stop', code=0)); self.assertIn('STOPPED', subprocess.run([b + '/bridge/service.sh', 'watch'], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90).stdout); self.assertFalse(bridge.in_use(self.port)); self.run_it(b, 'start')
        os.rename(b, self.d + '/moved'); time.sleep(5); self.assertFalse(bridge.in_use(self.port)); self.assertEqual(ends()[-1], '0')       # the folder was moved: it ends and is not started again
        r = subprocess.run(j['ProgramArguments'][:4] + [b + '/bridge/start_bridge.command', service.agent().replace(os.path.expanduser('~'), self.home)]); self.assertEqual(r.returncode, 0); self.assertFalse(os.path.exists(self.home + '/Library/LaunchAgents/roomviewer.bridge.plist'))      # at the next login
        t = self.run_it(self.d + '/moved', 'start'); self.assertIn('folder ' + self.d + '/moved', t); self.assertIn('does not start at login', self.run_it(self.d + '/moved', 'remove', code=0)); self.assertFalse(os.path.exists(self.home + '/Library/LaunchAgents/roomviewer.bridge.plist'))
    @unittest.skipUnless(os.path.exists('/bin/zsh') and shutil.which('lsof'), 'needs zsh and lsof')
    def test_something_is_missing(self):
        p = self.copy('room'); os.makedirs(p + '/data'); open(p + '/data/settings.json', 'w').write('{"relay": "", "tailscale": "off", "assistant": "claude"}'); os.remove(self.bin + '/claude'); self.env['PATH'] = self.bin + ':/usr/bin:/bin'
        t = self.run_it(p, 'start', code=3); print('\n' + t); self.assertIn('waiting, something is missing', t); self.assertIn('TO DO: Claude Code is not installed', t); time.sleep(2); self.assertFalse(os.path.exists(self.bin + '/ends'))      # it stays and waits, instead of starting again and again
        self.assertIn('service.sh', self.run_it(p, 'qr', code=1) + 'service.sh'); self.run_it(p, 'remove', code=0)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s') if '-v' in sys.argv else None
    unittest.main(warnings='ignore')
