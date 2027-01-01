#!/usr/bin/env python3
"""Step 0, once per computer: a Python of its own with numpy and Pillow, and a look for Blender.

    python3 prepare.py folder --check       only says what is missing
    python3 prepare.py folder               installs numpy and Pillow into this folder, the Python of the system stays as it is

Exit code 0: everything is there. 3: something is missing. 1: the installation failed.
"""
# Complete by itself: run it from anywhere, unchanged.
import argparse
import os
import shutil
import subprocess
import sys


def installed_blender():
    """Path of Blender, or None."""
    app = 'Blender.app/Contents/MacOS/Blender'
    for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + app, os.path.expanduser('~/Applications/' + app)):
        if p and os.path.exists(p):
            return p
    return None


NEEDED = 'import sys, numpy, PIL.Image; sys.exit(sys.version_info < (3, 9))'


def works(python):
    try:
        return subprocess.run([python, '-B', '-c', NEEDED], stdin=subprocess.DEVNULL, capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def install(folder, python):
    """An error text or None."""
    for command in ([sys.executable, '-m', 'venv', '--clear', folder], [python, '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary', ':all:', 'numpy>=1.26', 'Pillow>=10']):
        try:
            r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as e:
            return str(e)
        if r.returncode:
            return '%s ended with %d:\n%s' % (' '.join(command[1:4]), r.returncode, (r.stdout + r.stderr)[-2000:])
    return None if works(python) else 'numpy and Pillow were installed but do not work.'


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folder')
    p.add_argument('--check', action='store_true')
    a = p.parse_args()
    folder = os.path.abspath(a.folder)
    python = os.path.join(folder, 'Scripts' if os.name == 'nt' else 'bin', 'python')
    ready = works(python)
    if not ready and not a.check:
        if os.path.exists(folder) and os.listdir(folder) and not os.path.exists(os.path.join(folder, 'pyvenv.cfg')):
            raise SystemExit('%s has something else in it. Choose another folder.' % folder)     # --clear would delete it
        error = install(folder, python)
        if error:
            raise SystemExit('FAILED: ' + error)
        ready = True
    blender = installed_blender()
    print('numpy and Pillow: %s' % ('ready, run the scripts with  "%s"' % python if ready else 'MISSING, about 80 MB'))
    print('Blender: %s' % (blender or 'MISSING, only the .blend needs it'))
    sys.exit(0 if ready and blender else 3)


if __name__ == '__main__':
    main()
