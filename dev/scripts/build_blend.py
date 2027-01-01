#!/usr/bin/env python3
"""Step 5: writes room.blend with Blender.   python3 build_blend.py work_folder

One collection per thing, so that everything can be switched on and off in the outliner. Needs an installed Blender (or the Python package bpy);
the script starts itself once more inside of it. The environment variable BLENDER names a Blender in an unusual place.
Exit code 4: Blender must be run outside of the sandbox, see SANDBOX.
"""
import math
import os
import subprocess
import sys

from roomlib import area, cameras, installed_blender, linear, open_room, sandboxed, scene

SANDBOX = ('ROOM.BLEND WAS NOT WRITTEN: Blender was not started, because on a Mac it crashes in the sandbox of Codex and ChatGPT.\n'
           'Run the same command again outside of the sandbox, with the approval of the user. Nothing is wrong with the room.')
INSIDE = '--inside-blender'


def blender():
    """Command that runs this file inside of Blender, or None."""
    me = os.path.abspath(__file__)
    p = installed_blender()
    if p:
        return [p, '-b', '--factory-startup', '--python-exit-code', '3', '-P', me, '--', INSIDE]
    try:
        if subprocess.run([sys.executable, '-c', 'import bpy'], capture_output=True, timeout=120).returncode == 0:
            return [sys.executable, me, INSIDE]
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def blender_point(p):
    return float(p[0]), -float(p[2]), float(p[1])


def material(bpy, look, room, cache):
    t = look.get('texture')
    key = (look['color'], t and t['image'])
    if key in cache:
        return cache[key]
    m = bpy.data.materials.new(t['image'] if t else look['color'])
    m.use_nodes = True
    b = m.node_tree.nodes['Principled BSDF']
    b.inputs['Base Color'].default_value = m.diffuse_color = linear(look['color']) + [1]
    b.inputs['Roughness'].default_value = .7
    if t:
        n = m.node_tree.nodes.new('ShaderNodeTexImage')
        n.image = bpy.data.images.load(os.path.join(room.folder, t['image']))
        n.image.pack()
        m.node_tree.links.new(n.outputs['Color'], b.inputs['Base Color'])
    cache[key] = m
    return m


def write(folder, target):
    """Runs inside of Blender."""
    import bpy
    from mathutils import Vector
    room, cache, groups, off = open_room(os.path.join(folder, 'room.json')), {}, {}, []
    bpy.ops.wm.read_factory_settings(use_empty=True)
    stage = bpy.context.scene
    stage.unit_settings.system = 'METRIC'
    layers = bpy.context.view_layer
    for n in scene(room):
        if n['group'] not in groups:
            groups[n['group']] = bpy.data.collections.new(n['group'])
            stage.collection.children.link(groups[n['group']])
        c = groups[n['group']]
        if n['group'] != 'Room':
            c = bpy.data.collections.new(n['name'])
            groups[n['group']].children.link(c)
        verts, polys, slots, index, uvs = [], [], [], [], []
        for points, look, uv in n['faces']:
            m = material(bpy, look, room, cache)
            if m not in slots:
                slots.append(m)
            index.append(slots.index(m))
            polys.append(tuple(range(len(verts), len(verts) + len(points))))
            verts += [blender_point(p) for p in points]
            size = (look.get('texture') or {}).get('size', (1, 1))
            uvs += [v for q in uv for v in (q[0] / size[0], q[1] / size[1])]
        me = bpy.data.meshes.new(n['name'])
        me.from_pydata(verts, [], polys)
        for m in slots:
            me.materials.append(m)
        me.polygons.foreach_set('material_index', index)
        me.uv_layers.new(name='UV').data.foreach_set('uv', uvs)
        me.update()
        o = bpy.data.objects.new(n['name'], me)
        o.location, o.rotation_euler = blender_point(n['origin']), (0, 0, math.atan2(-n['x'][1], n['x'][0]))
        c.objects.link(o)
        for k, v in dict(id=n['id'], **n['extras']).items():
            o[k] = v
        if not n['enabled']:
            off.append((n['group'], c.name))
    for group, name in off:
        layers.layer_collection.children[group].children[name].exclude = True
    p = room.outline
    cx, cz = [(min(q[k] for q in p) + max(q[k] for q in p)) / 2 for k in (0, 1)]
    lights = bpy.data.collections.new('Light and camera')
    stage.collection.children.link(lights)
    d = bpy.data.lights.new('Ceiling light', 'AREA')
    d.shape, d.size, d.size_y, d.energy = 'RECTANGLE', max(q[0] for q in p) - min(q[0] for q in p), max(q[1] for q in p) - min(q[1] for q in p), 6 * abs(area(p))
    o = bpy.data.objects.new('Ceiling light', d)
    o.location = blender_point((cx, room.height - .03, cz))
    lights.objects.link(o)
    _, cam, _ = cameras(room)[-1]
    o = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    o.location, o.rotation_euler = blender_point(cam.eye), Vector(blender_point(cam.f)).to_track_quat('-Z', 'Y').to_euler()
    o.data.angle, o.data.clip_start = math.radians(80), .05
    lights.objects.link(o)
    stage.camera = o
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=target, compress=True)
    print('RESULT: Blender %s, %d collections, switched off: %s' % (bpy.app.version_string, len(bpy.data.collections), ', '.join(n for _, n in off) or 'none'))


def main():
    if INSIDE in sys.argv:
        return write(*sys.argv[sys.argv.index(INSIDE) + 1:])
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    folder = os.path.abspath(sys.argv[1])
    out = os.path.join(folder, 'room.blend')
    if sandboxed():
        print(SANDBOX)
        raise SystemExit(4)
    command = blender()
    if not command:
        raise SystemExit('NO BLENDER HERE, room.blend was not written. Install Blender, or if it is there, name it in the environment variable BLENDER.')
    made = os.path.join(folder, 'room.new.blend')
    r = subprocess.run(command + [folder, made], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=900)
    if r.returncode or not os.path.exists(made):
        raise SystemExit('Blender failed (%s, exit code %s):\n%s' % (command[0], r.returncode, (r.stdout + r.stderr)[-3000:]))
    os.replace(made, out)
    print('%s: %d KB. %s' % (out, os.path.getsize(out) // 1024, next((l[8:] for l in r.stdout.splitlines() if l.startswith('RESULT: ')), '')))


if __name__ == '__main__':
    main()
