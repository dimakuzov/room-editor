"""Writes room.blend: one collection per thing, so that everything can be switched on and off in the outliner.

    blender -b -P build_blend.py -- room.json room.blend        or, with the package bpy:  python3 build_blend.py room.json room.blend
"""
import math
import os
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import roomlib as R     # noqa: E402  (needs the path above)


def blender_point(p):
    return Vector((float(p[0]), -float(p[2]), float(p[1])))


def material(look, room, cache):
    t = look.get('texture')
    key = (look['color'], t and t['image'])
    if key in cache:
        return cache[key]
    m = bpy.data.materials.new(t['image'] if t else look['color'])
    m.use_nodes = True
    b = m.node_tree.nodes['Principled BSDF']
    b.inputs['Base Color'].default_value = m.diffuse_color = R.linear(look['color']) + [1]
    b.inputs['Roughness'].default_value = .7
    if t:
        n = m.node_tree.nodes.new('ShaderNodeTexImage')
        n.image = bpy.data.images.load(os.path.join(room.folder, t['image']))
        n.image.pack()
        m.node_tree.links.new(n.outputs['Color'], b.inputs['Base Color'])
    cache[key] = m
    return m


def main():
    source, target = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    room, cache, groups, off = R.load_room(source), {}, {}, []
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    layers = bpy.context.view_layer
    for n in R.scene(room):
        if n['group'] not in groups:
            groups[n['group']] = bpy.data.collections.new(n['group'])
            scene.collection.children.link(groups[n['group']])
        c = groups[n['group']]
        if n['group'] != 'Room':
            c = bpy.data.collections.new(n['name'])
            groups[n['group']].children.link(c)
        verts, polys, slots, index, uvs = [], [], [], [], []
        for points, look, uv in n['faces']:
            m = material(look, room, cache)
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
    p = [q for q in room.outline]
    cx, cz = [(min(q[k] for q in p) + max(q[k] for q in p)) / 2 for k in (0, 1)]
    lights = bpy.data.collections.new('Light and camera')
    scene.collection.children.link(lights)
    d = bpy.data.lights.new('Ceiling light', 'AREA')
    d.shape, d.size, d.size_y, d.energy = 'RECTANGLE', max(q[0] for q in p) - min(q[0] for q in p), max(q[1] for q in p) - min(q[1] for q in p), 6 * abs(R.area(p))
    o = bpy.data.objects.new('Ceiling light', d)
    o.location = blender_point((cx, room.height - .03, cz))
    lights.objects.link(o)
    _, cam, _ = R.cameras(room)[-1]
    o = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    o.location, o.rotation_euler = blender_point(cam.eye), (blender_point(cam.eye + cam.f) - blender_point(cam.eye)).to_track_quat('-Z', 'Y').to_euler()
    o.data.angle, o.data.clip_start = math.radians(80), .05
    lights.objects.link(o)
    scene.camera = o
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=target, compress=True)
    print('RESULT: %d collections, switched off: %s' % (len(bpy.data.collections), ', '.join(n for _, n in off) or 'none'))


if __name__ == '__main__':
    main()
