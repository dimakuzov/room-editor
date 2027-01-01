"""python3 dev/tests/test_blender_setup.py   Installing Blender, with stand-ins for curl and the tools of macOS. Nothing is downloaded."""
import hashlib, os, shutil, subprocess, tempfile, unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'skills', 'room-from-glb', 'scripts', 'install_blender.sh')


class BlenderInstallTest(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True); self.bin = self.d + '/bin'; os.mkdir(self.bin); old = os.environ['PATH']; os.environ['PATH'] = self.bin + os.pathsep + old; self.addCleanup(os.environ.update, PATH=old)
    def tool(self, name, text):
        with open(self.bin + '/' + name, 'w') as f: f.write('#!/bin/bash\n' + text)
        os.chmod(self.bin + '/' + name, 0o755)
    def run_script(self, arm='1', tamper=False, listing=None):
        dmg = b'image'; sha = hashlib.sha256(dmg if not tamper else b'other').hexdigest(); names = listing or ['blender-5.2.%d-macos-arm64.dmg' % n for n in (0, 9, 10)] + ['blender-4.5.7-macos-x64.dmg', 'blender-5.2.11-linux-x64.tar.xz']
        self.tool('uname', 'echo Darwin'); self.tool('sysctl', 'echo ' + arm); self.tool('shasum', 'sha256sum "$3"'); self.tool('ditto', 'cp -R "$1" "$2"'); self.tool('hdiutil', 'echo "$@" >> %s/hdiutil.log\nif [ "$1" = attach ]; then mkdir -p "${@: -1}/Blender.app/Contents/MacOS"; printf "#!/bin/bash\\necho Blender 5.2.10" > "${@: -1}/Blender.app/Contents/MacOS/Blender"; chmod 755 "${@: -1}/Blender.app/Contents/MacOS/Blender"; fi' % self.d)
        self.tool('curl', 'echo "${@: -1}" >> %s/urls\nout=/dev/stdout; while [ $# -gt 1 ]; do [ "$1" = -o ] && out="$2"; shift; done\ncase "$1" in */) printf "%%s\\n" %s;; *.sha256) printf "%%s\\n" %s;; *) printf image > "$out";; esac' % (self.d, ' '.join('\'<a href="%s">%s</a>\'' % (n, n) for n in names), ' '.join("'%s  %s'" % (sha, n) for n in names)))
        r = subprocess.run(['bash', SCRIPT], env=dict(os.environ, HOME=self.d, TMPDIR=self.d), capture_output=True, text=True); return r.returncode, r.stdout + r.stderr
    @unittest.skipIf(os.path.exists('/Applications/Blender.app') or os.access('/Applications', os.W_OK), 'would touch the real Applications folder')
    def test_install(self):
        app = self.d + '/Applications/Blender.app'; code, text = self.run_script(tamper=True); self.assertEqual(code, 1, text); self.assertIn('wrong checksum', text); self.assertFalse(os.path.exists(app)); self.assertFalse(os.path.exists(self.d + '/hdiutil.log'))
        code, text = self.run_script(); self.assertEqual(code, 0, text); self.assertIn('installed: ' + app, text); self.assertTrue(os.access(app + '/Contents/MacOS/Blender', os.X_OK)); self.assertEqual(os.listdir(self.d + '/Applications'), ['Blender.app'])
        with open(self.d + '/urls') as f: self.assertIn('https://download.blender.org/release/Blender5.2/blender-5.2.10-macos-arm64.dmg\n', f.readlines())
        with open(self.d + '/hdiutil.log') as f: self.assertIn('detach', f.read())
        self.assertFalse([n for n in os.listdir(self.d) if n.startswith('tmp.')]); os.remove(self.d + '/urls'); code, text = self.run_script(); self.assertEqual(code, 0); self.assertIn('already there', text); self.assertFalse(os.path.exists(self.d + '/urls'))
        shutil.rmtree(app); self.run_script(arm=''); self.assertIn('Blender4.5/blender-4.5.7-macos-x64.dmg', open(self.d + '/urls').read()); shutil.rmtree(app); self.assertIn('no Blender 5.2', self.run_script(listing=['x'])[1])


if __name__ == '__main__': unittest.main(warnings='ignore')
