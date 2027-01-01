#!/usr/bin/env python3
"""Step 4: writes the clean model.   python3 build.py work_folder

room.glb, for the 3D viewer and every other 3D program. It needs no Blender; room.blend is made by build_blend.py.
"""
import os
import sys

from roomlib import load_room, write_glb


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    room, glb = load_room(os.path.join(sys.argv[1], 'room.json')), os.path.join(sys.argv[1], 'room.glb')
    off = write_glb(room, glb)
    print('%s: %d KB, %d things%s' % (glb, os.path.getsize(glb) // 1024, len(room.objects) - len(off), ', switched off and left out: ' + ', '.join(off) if off else ''))


if __name__ == '__main__':
    main()
