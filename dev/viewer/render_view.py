"""Runs inside Blender for the button Render of the 3D viewer: a picture of a finished model from the camera of the page.

    blender -b --factory-startup -P render_view.py -- render.json          (written by server.py)
Coordinates of the model (x, y up, z) become those of Blender (x, -z, y).
"""
import json
import re
import sys

import bpy
from mathutils import Matrix, Vector

# window: light from the sky, world: from everywhere, lamps: colour of the light under the ceiling
LIGHT = dict(day=dict(sky=(.88, .94, 1), world=.4, lamps=(1, .96, .9)), evening=dict(sky=(1, .6, .35), world=.22, lamps=(1, .88, .72)), night=dict(sky=(.4, .5, .9), world=.05, lamps=(1, .86, .68)))


def progress(value):
    print('RV_PROGRESS %.3f' % value, flush=True)


def to_blender(p):
    return Vector((p[0], -p[2], p[1]))


def choose_device(allowed):
    """Cycles on the graphics card. The factory settings leave it off. Returns the kind of card or 'CPU', and names."""
    try:
        p = bpy.context.preferences.addons['cycles'].preferences
    except KeyError:
        return 'CPU', []
    for backend in ('METAL', 'OPTIX', 'CUDA', 'HIP', 'ONEAPI') if allowed else ():
        try:
            p.compute_device_type = backend         # TypeError: not in this Blender
            p.get_devices()
            cards = [d for d in p.devices if d.type == backend]
        except Exception as e:
            print('device', backend, 'not usable:', str(e)[:160])
            continue
        if cards:
            for d in p.devices:
                d.use = d.type == backend
            return backend, [d.name for d in cards]
    try:
        p.compute_device_type = 'NONE'
    except TypeError:
        pass
    return 'CPU', []


def samples(*a):
    m = re.search(r'Sample (\d+)/(\d+)', a[0]) if a and isinstance(a[0], str) else None
    if m:
        progress(.08 + .9 * int(m.group(1)) / max(1, int(m.group(2))))


def light_up(scene, light):
    points = [o.matrix_world @ Vector(p) for o in scene.objects if o.type == 'MESH' for p in o.bound_box] or [Vector((-2, -2, 0)), Vector((2, 2, 2.6))]
    lo, hi = ([f(p[k] for p in points) for k in range(3)] for f in (min, max))
    world = bpy.data.worlds.new('World')
    scene.world, world.use_nodes = world, True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (*light['sky'], 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = light['world']
    d = bpy.data.lights.new('Ceiling light', 'AREA')
    d.shape, d.size, d.size_y, d.color = 'RECTANGLE', (hi[0] - lo[0]) * .7, (hi[1] - lo[1]) * .7, light['lamps']
    d.energy = 7 * d.size * d.size_y
    lamp = bpy.data.objects.new('Ceiling light', d)
    lamp.location, lamp.visible_camera = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] - .05), False
    scene.collection.objects.link(lamp)


def aim(scene, c):
    """Position, turn, focal length and shifted centre, as the page has them."""
    cam = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    scene.collection.objects.link(cam)
    scene.camera = cam
    x, y, z = (to_blender(c[k]) for k in ('right', 'up', 'forward'))
    cam.matrix_world = Matrix.Translation(to_blender(c['position'])) @ Matrix((x, y, -z)).transposed().to_4x4()
    d, w, h = cam.data, c['width'], c['height']
    d.clip_start, d.sensor_fit, d.sensor_width, d.lens = .03, 'HORIZONTAL', 36, 36 * c['f'] / w
    if c.get('across'):
        d.type, d.ortho_scale = 'ORTHO', c['across']
    d.shift_x, d.shift_y = (w / 2 - c['cx']) / w, (c['cy'] - h / 2) / w
    r = scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100


def main():
    with open(sys.argv[sys.argv.index('--') + 1], encoding='utf-8') as f:
        job = json.load(f)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=job['glb'])
    scene, hidden, ids = bpy.context.scene, set(job['hidden']), set(job['hidden_ids'])
    light_up(scene, LIGHT[job['light']])
    for o in scene.objects:             # Blender changes a name that is there twice, an id stays
        o.hide_render = o.type == 'MESH' and (o['id'] in ids if o.get('id') else o.name in hidden)
    aim(scene, job['camera'])
    scene.view_settings.view_transform = 'Standard'
    scene.render.engine = 'CYCLES'
    c = scene.cycles
    c.samples, c.use_denoising, c.max_bounces = job['samples'], True, 6
    c.use_adaptive_sampling, c.adaptive_threshold, c.adaptive_min_samples = True, .05, 16
    device, cards = choose_device(job['gpu'])
    c.device = 'CPU' if device == 'CPU' else 'GPU'
    if device != 'CPU' and hasattr(c, 'denoising_use_gpu'):
        c.denoising_use_gpu = True
    bpy.app.handlers.render_stats.append(samples)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = job['output']
    print('RV_DEVICE %s %s, Blender %s, %d objects' % (device, ', '.join(cards), bpy.app.version_string, len(scene.objects)), flush=True)
    progress(.08)
    bpy.ops.render.render(write_still=True)
    progress(1)


if __name__ == '__main__':
    main()
