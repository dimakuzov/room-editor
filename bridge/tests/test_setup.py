"""Installing Codex and Blender, with stand-ins for curl and the tools of macOS. python3 tests/test_setup.py
RV_DOWNLOAD=1 also downloads the real packages of Codex (300 MB) and compares them with codex_install.py."""
import base64, contextlib, hashlib, io, logging, os, shutil, subprocess, sys, tarfile, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); BRIDGE = os.path.join(HERE, '..'); sys.path[:0] = [BRIDGE, HERE]
import assistants, codex_check, codex_install
from model_codex import Codex


class Folder(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True); self.bin = self.d + '/bin'; os.mkdir(self.bin); old = os.environ['PATH']; os.environ['PATH'] = self.bin + os.pathsep + old; self.addCleanup(os.environ.update, PATH=old)
    def tool(self, name, text):
        with open(self.bin + '/' + name, 'w') as f: f.write('#!/bin/bash\n' + text)
        os.chmod(self.bin + '/' + name, 0o755)


class CodexInstallTest(Folder):
    def setUp(self):
        super().setUp(); keep = codex_install.PACKAGES; self.addCleanup(setattr, codex_install, 'PACKAGES', keep); self.addCleanup(setattr, Codex, 'folder', Codex.folder); self.folder = self.d + '/data/codex'
        self.pack(); self.tool('curl', 'echo "$@" >> %s/curl.log\nwhile [ "$1" != -o ]; do shift; done\ncp %s/p.tgz "$2"' % (self.d, self.d))
    def pack(self, extra=()):
        with open(os.path.join(HERE, 'fake_codex.py'), 'rb') as f: program = f.read()
        with tarfile.open(self.d + '/p.tgz', 'w:gz') as t:
            for name, data, mode in [('bin/codex', program, 0o755), ('codex-path/rg', b'x', 0o755), ('codex-package.json', b'{}', 0o644), ('codex-resources/voice/big', b'x', 0o644), *extra]:
                i = tarfile.TarInfo('package/vendor/test-target/' + name); i.size, i.mode = len(data), mode; t.addfile(i, io.BytesIO(data))
        with open(self.d + '/p.tgz', 'rb') as f: codex_install.PACKAGES = {(sys.platform, codex_install.platform.machine()): ('test', 'test-target', base64.b64encode(hashlib.sha512(f.read()).digest()).decode())}
    def test_install(self):
        self.pack([('bin/../../../../../escaped', b'x', 0o755)]); os.makedirs(self.folder + '/0.1.0/old'); self.assertIsNone(codex_install.path(self.folder)); self.assertIsNone(codex_install.install(self.folder)); p = codex_install.path(self.folder)
        self.assertEqual(p, self.folder + '/' + codex_install.VERSION + '/test-target/bin/codex'); self.assertIn('0.180.0', subprocess.check_output([p, '--version'], text=True)); self.assertEqual(os.listdir(self.folder), [codex_install.VERSION])
        self.assertEqual(sorted(os.listdir(os.path.dirname(os.path.dirname(p)))), ['bin', 'codex-package.json', 'codex-path']); self.assertFalse([f for _, _, fs in os.walk(self.d) for f in fs if f == 'escaped'])
        with open(self.d + '/curl.log') as f: line = f.read()
        self.assertIn('--proto =https', line); self.assertIn('https://registry.npmjs.org/@openai/codex/-/codex-%s-test.tgz' % codex_install.VERSION, line)
        self.tool('codex', ''); Codex.folder = None; self.assertEqual(Codex.installed(), self.bin + '/codex'); Codex.folder = self.folder; self.assertEqual(Codex.installed(), p)
    def test_refused(self):
        with open(self.d + '/p.tgz', 'ab') as f: f.write(b'x')
        self.assertIn('not the expected file', codex_install.install(self.folder)); self.assertEqual(os.listdir(self.folder), []); self.tool('curl', 'exit 6'); self.assertIn('curl 6', codex_install.install(self.folder)); self.assertEqual(os.listdir(self.folder), [])
        codex_install.PACKAGES = {}; self.assertIn('only on a Mac', codex_install.install(self.folder))
    def prepare(self, *answers, found=None):
        """What the window does for a new user."""
        Codex.folder = self.folder; os.makedirs(self.d + '/data/state', exist_ok=True); settings = assistants.Settings(self.d + '/data'); model = Codex(self.d, self.d + '/data/state/p.md', command=found); model.command = found
        answers, asked, keep = list(answers), [], (assistants.ask, codex_check.check, Codex.sign_in, sys.stdin); self.addCleanup(setattr, codex_check, 'check_pictures', codex_check.check_pictures); self.addCleanup(setattr, Codex, 'pictures', Codex.pictures); codex_check.check_pictures = lambda c: ('', [])
        def back(): assistants.ask, codex_check.check, Codex.sign_in, sys.stdin = keep
        def sign_in(m): os.remove(os.path.join(os.path.dirname(m.command), 'login'))
        class Window(io.StringIO):
            def isatty(self): return True
        try:
            assistants.ask, sys.stdin = lambda q: asked.append(q) or (answers.pop(0) if answers else None), Window(); codex_check.check = lambda c: ([], []) if c.command != found else (['refused'], []); Codex.sign_in = sign_in
            with contextlib.redirect_stdout(io.StringIO()): return assistants.prepare(settings, model), asked, model
        finally: back()
    def test_new_user(self):
        self.pack([('bin/login', b'Not logged in', 0o644)]); (problems, notes), asked, m = self.prepare('yes', 'yes'); self.assertEqual(problems, []); self.assertEqual(m.command, codex_install.path(self.folder)); self.assertEqual([q.split()[0] for q in asked], ['Use', 'Download'])      # the browser opens by itself
        (problems, _), asked, _ = self.prepare(found=codex_install.path(self.folder)); self.assertEqual(asked, [])          # nothing is asked again, and a refused own version is not installed again
        self.assertEqual(problems, ['Codex 0.180.0: refused'])
    def test_no(self): (problems, _), _, _ = self.prepare('yes', 'no'); self.assertIn('was not installed', problems[-1]); self.assertFalse(os.path.exists(self.d + '/curl.log'))
    def test_unfit_version_of_the_user(self):
        other = self.d + '/other'; os.mkdir(other); shutil.copy(os.path.join(HERE, 'fake_codex.py'), other + '/codex'); os.chmod(other + '/codex', 0o755)
        (problems, _), asked, m = self.prepare('yes', 'yes', found=other + '/codex'); self.assertEqual((problems, m.command), ([], codex_install.path(self.folder)))         # refused by the check
        shutil.rmtree(self.folder); open(other + '/version', 'w').write('codex-cli 0.99.0'); (problems, _), asked, m = self.prepare('yes', found=other + '/codex'); self.assertEqual((problems, m.command), ([], codex_install.path(self.folder)))       # too old
    def test_setup_command(self):
        Codex.folder = self.folder; settings = assistants.Settings(self.d); m = Codex(self.d, self.d + '/p.md', command='x'); m.command = None
        with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(assistants.set_up(settings, 'codex', m, None), 0); self.assertEqual(assistants.set_up(settings, 'codex', m, 'Blender is missing.'), 1)
        self.assertEqual(m.command, codex_install.path(self.folder)); self.assertIn('Everything is installed.', o.getvalue()); self.assertIn('- Blender is missing.', o.getvalue()); self.assertEqual(assistants.Settings(self.d).values, dict(assistant='codex'))      # the user still has to agree
        with open(self.d + '/curl.log') as f: self.assertEqual(len(f.readlines()), 1)
    @unittest.skipUnless(os.environ.get('RV_DOWNLOAD'), 'needs 300 MB')
    def test_real_packages(self):
        os.remove(self.bin + '/curl')
        for name, target, expected in [v for v in self.real.values()]:
            codex_install.PACKAGES = {(sys.platform, codex_install.platform.machine()): (name, target, expected)}; self.assertIsNone(codex_install.install(self.folder + name)); print(name, os.path.getsize(codex_install.path(self.folder + name)))
    real = dict(codex_install.PACKAGES)


class BlenderInstallTest(Folder):
    def run_script(self, arm='1', tamper=False, listing=None):
        dmg = b'image'; sha = hashlib.sha256(dmg if not tamper else b'other').hexdigest(); names = listing or ['blender-5.2.%d-macos-arm64.dmg' % n for n in (0, 9, 10)] + ['blender-4.5.7-macos-x64.dmg', 'blender-5.2.11-linux-x64.tar.xz']
        self.tool('uname', 'echo Darwin'); self.tool('sysctl', 'echo ' + arm); self.tool('shasum', 'sha256sum "$3"'); self.tool('ditto', 'cp -R "$1" "$2"'); self.tool('hdiutil', 'echo "$@" >> %s/hdiutil.log\nif [ "$1" = attach ]; then mkdir -p "${@: -1}/Blender.app/Contents/MacOS"; printf "#!/bin/bash\\necho Blender 5.2.10" > "${@: -1}/Blender.app/Contents/MacOS/Blender"; chmod 755 "${@: -1}/Blender.app/Contents/MacOS/Blender"; fi' % self.d)
        self.tool('curl', 'echo "${@: -1}" >> %s/urls\nout=/dev/stdout; while [ $# -gt 1 ]; do [ "$1" = -o ] && out="$2"; shift; done\ncase "$1" in */) printf "%%s\\n" %s;; *.sha256) printf "%%s\\n" %s;; *) printf image > "$out";; esac' % (self.d, ' '.join('\'<a href="%s">%s</a>\'' % (n, n) for n in names), ' '.join("'%s  %s'" % (sha, n) for n in names)))
        r = subprocess.run(['bash', os.path.join(BRIDGE, 'install_blender.sh')], env=dict(os.environ, HOME=self.d, TMPDIR=self.d), capture_output=True, text=True); return r.returncode, r.stdout + r.stderr
    @unittest.skipIf(os.path.exists('/Applications/Blender.app') or os.access('/Applications', os.W_OK), 'would touch the real Applications folder')
    def test_install(self):
        app = self.d + '/Applications/Blender.app'; code, text = self.run_script(tamper=True); self.assertEqual(code, 1, text); self.assertIn('wrong checksum', text); self.assertFalse(os.path.exists(app)); self.assertFalse(os.path.exists(self.d + '/hdiutil.log'))
        code, text = self.run_script(); self.assertEqual(code, 0, text); self.assertIn('installed: ' + app, text); self.assertTrue(os.access(app + '/Contents/MacOS/Blender', os.X_OK)); self.assertEqual(os.listdir(self.d + '/Applications'), ['Blender.app'])
        with open(self.d + '/urls') as f: self.assertIn('https://download.blender.org/release/Blender5.2/blender-5.2.10-macos-arm64.dmg\n', f.readlines())
        with open(self.d + '/hdiutil.log') as f: self.assertIn('detach', f.read())
        self.assertFalse([n for n in os.listdir(self.d) if n.startswith('tmp.')]); os.remove(self.d + '/urls'); code, text = self.run_script(); self.assertEqual(code, 0); self.assertIn('already there', text); self.assertFalse(os.path.exists(self.d + '/urls'))
        shutil.rmtree(app); self.run_script(arm=''); self.assertIn('Blender4.5/blender-4.5.7-macos-x64.dmg', open(self.d + '/urls').read()); shutil.rmtree(app); self.assertIn('no Blender 5.2', self.run_script(listing=['x'])[1])


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s') if '-v' in sys.argv else logging.disable(logging.CRITICAL)
    unittest.main(warnings='ignore')
