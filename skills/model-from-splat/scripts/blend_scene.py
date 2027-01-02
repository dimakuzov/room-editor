#!/usr/bin/env python3
"""Last step: writes the finished model with Blender.   blend_scene.py WORK [name] [folder]

WORK/model.blend and model.glb, or other ones if a name and a folder are given; existing files are only replaced with --replace at the end.
Every thing is its own object with its name, in a collection per group; z is up, the floor is 0, metres. Needs Blender 4.0 or newer; the
environment variable BLENDER names one in an unusual place.
Exit code 4: on a Mac Blender must be run outside of the sandbox of Codex and ChatGPT, with the approval of the user.
"""
# Complete by itself: run it from anywhere, unchanged.
from glob import glob
import json
import math
import os
import shutil
import subprocess
import sys

import numpy as np


def sandboxed():
    """Without a graphics card Blender crashes at the start on a Mac, and the sandbox of Codex has none. Codex sets this variable for what runs in it."""
    return sys.platform == 'darwin' and os.environ.get('CODEX_SANDBOX') == 'seatbelt'


def blender_path():
    """Path of Blender, or None. The newest one on Windows."""
    mac = 'Blender.app/Contents/MacOS/Blender'
    found = sorted(glob(os.path.join(os.environ.get('ProgramFiles', 'C:/Program Files'), 'Blender Foundation', 'Blender *', 'blender.exe')), key=lambda p: [int(n) for n in os.path.basename(os.path.dirname(p)).split()[-1].split('.') if n.isdigit()])
    for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + mac, os.path.expanduser('~/Applications/' + mac), *found[::-1]):
        if p and os.path.exists(p):
            return p
    return None


INSIDE = '--inside-blender'


def write(work, blend, glb):
    """Runs inside of Blender."""
    import bpy              # first, bmesh is a part of it
    import bmesh
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, groups, total, images = bpy.context.scene, {}, {}, []
    for which in ('architecture', 'objects'):
        path = os.path.join(work, 'mesh', which + '_uv.npz')
        if not os.path.exists(path):
            continue
        with np.load(path) as z:
            v, f, uv, own, smooth, names = (z[k] for k in ('v', 'f', 'uv', 'own', 'smooth', 'names'))
        m = bpy.data.materials.new('Baked ' + which)
        m.use_nodes = True
        shader = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        image = m.node_tree.nodes.new('ShaderNodeTexImage')
        image.image = bpy.data.images.load(os.path.abspath(os.path.join(work, 'mesh', which + '.jpg')))
        images.append(image.image)
        m.node_tree.links.new(image.outputs['Color'], shader.inputs['Base Color'])
        shader.inputs['Roughness'].default_value = .9
        uv = uv.copy()
        uv[..., 1] = 1 - uv[..., 1]
        for i, (name, group) in enumerate(names):
            k = own == i
            if not k.any():
                continue
            u, j = np.unique(f[k], return_inverse=True)
            me = bpy.data.meshes.new(str(name))
            me.from_pydata(v[u].tolist(), [], j.reshape(-1, 3).tolist())
            if len(me.polygons) != k.sum():
                raise SystemExit('Blender lost triangles of ' + str(name))
            me.uv_layers.new(name='UVMap').data.foreach_set('uv', uv[k].reshape(-1).astype(np.float32))
            me.polygons.foreach_set('use_smooth', smooth[k])
            me.materials.append(m)
            if which == 'architecture':         # back to squares, sharp edges stay sharp
                b = bmesh.new()
                b.from_mesh(me)
                bmesh.ops.remove_doubles(b, verts=b.verts, dist=1e-4)
                bmesh.ops.join_triangles(b, faces=b.faces, cmp_uvs=True, angle_face_threshold=.01, angle_shape_threshold=math.pi)
                for e in b.edges:
                    e.smooth = len(e.link_faces) == 2 and e.calc_face_angle(3.) < math.radians(31)
                b.to_mesh(me)
                b.free()
            me.update()
            o = bpy.data.objects.new(str(name), me)
            if str(group) not in groups:
                groups[str(group)] = bpy.data.collections.new(str(group))
                scene.collection.children.link(groups[str(group)])
            groups[str(group)].objects.link(o)
            lo, hi = np.array([c[:] for c in o.bound_box]).min(0), np.array([c[:] for c in o.bound_box]).max(0)
            at = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])       # the origin under the middle: easy to move and turn
            me.vertices.foreach_set('co', (v[u] - at).reshape(-1).astype(np.float32) if which == 'objects' else np.array([c.co[:] for c in me.vertices], np.float32).reshape(-1) - np.tile(at, len(me.vertices)).astype(np.float32))
            o.location = at.tolist()
            me.update()
            total[str(group)] = total.get(str(group), 0) + int(k.sum())
    world = bpy.data.worlds.new('World')
    world.use_nodes = True
    scene.world = world
    for n in world.node_tree.nodes:
        if n.type == 'BACKGROUND':
            n.inputs[0].default_value = 1, 1, 1, 1
    scene.unit_settings.system = 'METRIC'
    bpy.ops.export_scene.gltf(filepath=glb, export_format='GLB', export_yup=True, export_cameras=False)
    for image in images:
        image.pack()
    bpy.ops.wm.save_as_mainfile(filepath=blend, compress=True)
    print('RESULT: Blender %s, %d objects, triangles: %s' % (bpy.app.version_string, len(bpy.data.objects), json.dumps(total)))


def main():
    if INSIDE in sys.argv:
        return write(*sys.argv[sys.argv.index(INSIDE) + 1:][:3])
    a = [x for x in sys.argv[1:] if x != '--replace']
    if not 1 <= len(a) <= 3:
        raise SystemExit(__doc__)
    work = os.path.abspath(a[0])
    target = os.path.join(os.path.abspath(a[2]) if len(a) == 3 else work, a[1] if len(a) > 1 else 'model')
    files = [target + '.blend', target + '.glb']
    there = [p for p in files if os.path.exists(p)]
    if there and '--replace' not in sys.argv:
        raise SystemExit('Already there: %s. Take another name, or add --replace.' % ', '.join(there))
    if sandboxed():
        print('Blender was not started, because it crashes in this sandbox. Run the same command outside of it, with the approval of the user.')
        sys.exit(4)
    me, blender = os.path.abspath(__file__), blender_path()
    if blender:
        command = [blender, '-b', '--factory-startup', '--python-exit-code', '3', '-P', me, '--', INSIDE]
    elif subprocess.run([sys.executable, '-c', 'import bpy'], capture_output=True).returncode == 0:
        command = [sys.executable, me, INSIDE]
    else:
        raise SystemExit('NO BLENDER HERE. Install it, or name it in the environment variable BLENDER.')
    r = subprocess.run(command + [work, *files], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace')
    result = [l for l in r.stdout.split('\n') if l.startswith('RESULT')]
    if r.returncode or not result or not all(os.path.exists(p) for p in files):
        raise SystemExit('Blender failed (exit code %s):\n%s' % (r.returncode, (r.stdout + r.stderr)[-3000:]))
    print(result[0])
    for p in files:
        print('written: %s, %.1f MB' % (p, os.path.getsize(p) / 1e6))


if __name__ == '__main__':
    main()
