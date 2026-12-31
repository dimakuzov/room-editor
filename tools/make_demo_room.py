"""Builds demo_room/room_clean.usdz for the invented demo room described in demo_room/room.json.

Run with Blender:  blender -b -P tools/make_demo_room.py   (or `python3` with the bpy module installed)
"""
import json, math, os
import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOM = os.path.join(HERE, '..', 'demo_room')
room = json.load(open(os.path.join(ROOM, 'room.json')))
H = room['height']
bpy.ops.wm.read_factory_settings(use_empty=True)


def material(name, rgb):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (*[(c / 255) ** 2.2 for c in rgb], 1)
    return mat


M = {k: material(k, c) for k, c in dict(wall=(222, 218, 208), floor=(172, 140, 104), ceiling=(238, 236, 230),
                                          door=(150, 108, 74), glass=(160, 196, 214), wardrobe=(206, 200, 190)).items()}


def face(name, points, mat):
    """points are (x, height, z) in model space, counter-clockwise as seen from inside the room."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, -z, y) for x, y, z in points], [], [tuple(range(len(points)))])
    mesh.materials.append(M[mat])
    bpy.context.scene.collection.objects.link(bpy.data.objects.new(name, mesh))


def quad(name, a, b, y0, y1, mat):
    """A vertical rectangle from a (left) to b (right) as seen from inside."""
    face(name, [(a[0], y0, a[1]), (b[0], y0, b[1]), (b[0], y1, b[1]), (a[0], y1, a[1])], mat)


def wall(name, a, b, y0, y1, mat):
    """A wall rectangle with door and window openings lying on it cut out and filled."""
    length = math.dist(a, b)
    ux, uz = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    at = lambda u: (a[0] + ux * u, a[1] + uz * u)
    holes = []
    for kind, items in (('door', room['doors']), ('glass', room['windows'])):
        for o in items:
            off = [abs((p[0] - a[0]) * uz - (p[1] - a[1]) * ux) for p in (o['a'], o['b'])]
            u = sorted((p[0] - a[0]) * ux + (p[1] - a[1]) * uz for p in (o['a'], o['b']))
            if max(off) < 0.1 and u[1] > 0 and u[0] < length:
                holes.append((max(u[0], 0), min(u[1], length), o['bottom'], o['top'], kind))
    cursor = 0
    for i, (u0, u1, bottom, top, kind) in enumerate(sorted(holes)):
        quad('%s_%d' % (name, i), at(cursor), at(u0), y0, y1, mat)
        if bottom > y0:
            quad('%s_%d_below' % (name, i), at(u0), at(u1), y0, bottom, mat)
        quad('%s_%d_above' % (name, i), at(u0), at(u1), top, y1, mat)
        quad('%s_%d_%s' % (name, i, kind), at(u0), at(u1), bottom, top, kind)
        cursor = u1
    quad(name + '_end', at(cursor), at(length), y0, y1, mat)


for s in room['surfaces']:
    mat = 'wardrobe' if s['id'].startswith('wardrobe') else 'wall'
    wall(s['id'], s['a'], s['b'], 0, s.get('top', H), mat)
    for i, extra in enumerate(s.get('with', [])):
        wall('%s_with%d' % (s['id'], i), extra['a'], extra['b'], extra.get('bottom', 0), H, mat)


def horizontal(name, outline, y, mat, up):
    points = [(x, y, z) for x, z in outline]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1]))
    if (area > 0) == up:      # a positive (x, z) area faces down
        points.reverse()
    face(name, points, mat)


horizontal('floor', room['free'], 0, 'floor', True)
horizontal('ceiling', room['interior'], H, 'ceiling', False)

out = os.path.join(ROOM, room['modelFile'])
bpy.ops.wm.usd_export(filepath=out, export_materials=True, generate_preview_surface=True, convert_orientation=True,
                      export_global_up_selection='Y', export_global_forward_selection='NEGATIVE_Z')
print('wrote', out, os.path.getsize(out), 'bytes')
for o in bpy.context.scene.objects:
    n = o.data.polygons[0].normal
    c = o.data.polygons[0].center
    if o.name in ('floor', 'ceiling', 'door_side_end', 'bed_side_end'):
        print('normal', o.name, [round(v, 2) for v in n], 'center', [round(v, 2) for v in c])
