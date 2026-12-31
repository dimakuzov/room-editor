#!/usr/bin/env python3
"""Step 3: writes the clean model.   python3 build.py work_folder [--no-blend]

room.glb needs nothing but Python. room.blend needs Blender: an installed one, or the Python package bpy.
Exit code 4: room.glb is written, but Blender must be run outside of the sandbox, see SANDBOX.
"""
import argparse
import os
import shutil
import subprocess
import sys

import roomlib as R

HERE = os.path.dirname(os.path.abspath(__file__))


# Without a graphics card Blender crashes at the start on a Mac, and the sandbox of Codex has none. Codex sets this variable for what runs in it.
SANDBOX = ('ROOM.BLEND WAS NOT WRITTEN: Blender was not started, because on a Mac it crashes in the sandbox of Codex and ChatGPT.\n'
           'Run the same command again outside of the sandbox, with the approval of the user. room.glb is finished, nothing is wrong with the room.')


def sandboxed():
    return sys.platform == 'darwin' and os.environ.get('CODEX_SANDBOX') == 'seatbelt'


def installed_blender():
    """Path of Blender, or None."""
    inside = 'Blender.app/Contents/MacOS/Blender'
    for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + inside, os.path.expanduser('~/Applications/' + inside)):
        if p and os.path.exists(p):
            return p
    return None


def blender():
    """Command that can run build_blend.py, or None."""
    try:
        if subprocess.run([sys.executable, '-c', 'import bpy'], capture_output=True, timeout=120).returncode == 0:
            return [sys.executable, os.path.join(HERE, 'build_blend.py')]
    except (OSError, subprocess.SubprocessError):
        pass
    p = installed_blender()
    return p and [p, '-b', '--factory-startup', '--python-exit-code', '3', '-P', os.path.join(HERE, 'build_blend.py'), '--']


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folder')
    p.add_argument('--no-blend', action='store_true')
    a = p.parse_args()
    file = os.path.join(a.folder, 'room.json')
    room = R.load_room(file)
    for w in R.warnings(room):
        print('WARNING: ' + w)
    glb = os.path.join(a.folder, 'room.glb')
    off = R.write_glb(room, glb)
    print('%s: %d KB, %d things%s' % (glb, os.path.getsize(glb) // 1024, len(room.objects) - len(off), ', switched off and left out: ' + ', '.join(off) if off else ''))
    if a.no_blend:
        return
    if sandboxed():
        print(SANDBOX)
        raise SystemExit(4)
    command, out = blender(), os.path.join(a.folder, 'room.blend')
    if not command:
        print('NO BLENDER HERE, room.blend was not written. Either `pip install bpy` (about 350 MB, needs the Python version it was built for),\n'
              'or on a computer with Blender:  blender -b -P build_blend.py -- room.json room.blend')
        return
    r = subprocess.run(command + [os.path.abspath(file), os.path.abspath(out)], capture_output=True, text=True, timeout=900)
    if r.returncode or not os.path.exists(out):
        raise SystemExit('Blender failed:\n' + (r.stdout + r.stderr)[-3000:])
    print('%s: %d KB. %s' % (out, os.path.getsize(out) // 1024, next((l[8:] for l in r.stdout.splitlines() if l.startswith('RESULT: ')), '')))


if __name__ == '__main__':
    main()
