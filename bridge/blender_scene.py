"""Runs inside Blender: builds the room from a validated job file, saves a .blend and renders it.

    Blender -b --factory-startup -P blender_scene.py -- job.json

The job is written by renders.py. Nothing in it is executed; names and numbers were checked by rooms.py and objects.py.
Model coordinates (x, y up, z) become Blender coordinates (x, -z, y).
"""
import json
import math
import os
import re
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import geometry     # noqa: E402  (needs the path above)

TEXTURE = 1024
GAP = 0.003
VIEW_DEPTH, VIEW_MARGIN, VIEW_REACH = 0.4, 0.6, 2.0        # metres, like in the app
# tint: of the photo outside; pane and glow: of a window without a photo; window and sky: light that falls in; world: from everywhere
LIGHT = dict(day=dict(tint=(1, 1, 1), pane=(.86, .93, 1), glow=.8, window=7, sky=(.88, .94, 1), world=.4, lamps=(1, .96, .9)),
             evening=dict(tint=(.62, .33, .17), pane=(1, .55, .3), glow=.45, window=3.5, sky=(1, .6, .35), world=.22, lamps=(1, .88, .72)),
             night=dict(tint=(.012, .018, .05), pane=(.02, .03, .08), glow=.6, window=.15, sky=(.4, .5, .9), world=.05, lamps=(1, .86, .68)))
ROUGHNESS = dict(wood=.45, laminate=.35, tile=.25, stone=.35, glass=.1, metal=.3, leather=.45, plastic=.4, fabric=.95, carpet=1, paint=.85, wallpaper=.85, plaster=.9, concrete=.8, brick=.9)


def progress(value, text):
    print('RV_PROGRESS %.3f %s' % (value, text), flush=True)


def to_blender(p):
    return Vector((p[0], -p[2], p[1]))


def linear(color):
    c = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c] + [1.0]


class Builder:
    def __init__(self, job):
        self.job, self.materials, self.photos = job, {}, {}
        self.room = geometry.Room(job['room'])
        self.light_of = LIGHT[job.get('light', 'day')]

    def collection(self, name):
        c = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(c)
        return c

    def material(self, color, name=None, roughness=0.6):
        key = (color, roughness)
        if key not in self.materials:
            m = bpy.data.materials.new(name or 'Color ' + color)
            m.use_nodes = True
            b = m.node_tree.nodes['Principled BSDF']
            b.inputs['Base Color'].default_value = linear(color)
            b.inputs['Roughness'].default_value = roughness
            m.diffuse_color = linear(color)
            self.materials[key] = m
        return self.materials[key]

    def photo(self, name):
        """Texture cut out of a photo, None when the file is missing."""
        path = os.path.join(self.job['textures'], name + '.png')
        if name not in self.photos:
            self.photos[name] = bpy.data.images.load(path) if os.path.exists(path) else None
            if self.photos[name]:
                self.photos[name].pack()
            else:
                print('texture', name, 'is missing, using the colour')
        return self.photos[name]

    def textured(self, t, roughness):
        key = (t['id'], roughness)
        if key not in self.materials:
            m = bpy.data.materials.new('Photo ' + t['id'])
            m.use_nodes = True
            nodes = m.node_tree.nodes
            image = nodes.new('ShaderNodeTexImage')
            image.image = self.photo(t['id'])
            m.node_tree.links.new(image.outputs['Color'], nodes['Principled BSDF'].inputs['Base Color'])
            nodes['Principled BSDF'].inputs['Roughness'].default_value = roughness
            self.materials[key] = m
        return self.materials[key]

    def mesh(self, name, faces, collection, origin=None, uvs=None, part=None, of=None):
        """faces: list of (points in model coordinates, material), counter-clockwise from the visible side.
        part: wall, floor, ceiling, door or window, of: its id. The viewer reads both to group and hide things."""
        me, slots, verts, polys, index = bpy.data.meshes.new(name), [], [], [], []
        offset = to_blender(origin) if origin else Vector()
        for points, m in faces:
            polys.append(tuple(range(len(verts), len(verts) + len(points))))
            verts += [to_blender(p) - offset for p in points]
            if m not in slots:
                slots.append(m)
            index.append(slots.index(m))
        me.from_pydata(verts, [], polys)
        for m in slots:
            me.materials.append(m)
        me.polygons.foreach_set('material_index', index)
        if uvs:
            layer = me.uv_layers.new(name='UV')
            layer.data.foreach_set('uv', [v for face in uvs for p in face for v in p])
        me.update()
        o = bpy.data.objects.new(name, me)
        o.location = offset
        if part:
            o['room_viewer_part'], o['room_viewer_of'] = part, of or part
        collection.objects.link(o)
        return o

    # --- base room ---

    def wall_cells(self, w, cut=('door', 'window')):
        """Rectangles (u0, u1, y0, y1) of a wall without its openings."""
        holes = [(max(0, u0), min(w.length, u1), b, t) for k, u0, u1, b, t, _ in w.openings if k in cut]
        us = sorted({0.0, w.length, *[u for h in holes for u in h[:2]]})
        ys = sorted({w.bottom, w.top, *[y for h in holes for y in h[2:]]})
        return [(u0, u1, y0, y1) for u0, u1 in zip(us, us[1:]) for y0, y1 in zip(ys, ys[1:])
                if u1 - u0 > 1e-6 and y1 - y0 > 1e-6
                and not any(a < (u0 + u1) / 2 < b and c < (y0 + y1) / 2 < d for a, b, c, d in holes)]

    @staticmethod
    def on_wall(w, u, y, out=0.0):
        x, _, z = w.point(u, y)
        return x + w.normal[0] * out, y, z + w.normal[1] * out

    def base(self):
        room, c = self.room, self.collection('Room')
        if self.job.get('model'):
            before = set(bpy.data.objects)
            bpy.ops.wm.usd_import(filepath=self.job['model'])
            for o in set(bpy.data.objects) - before:
                for k in list(o.users_collection):
                    k.objects.unlink(o)
                c.objects.link(o)
            for o in c.objects:             # the parts are named after the surfaces, see tools/make_demo_room.py
                name = o.name.lower()
                wall = max((i for i in room.walls if name.startswith(i.lower())), key=len, default=None)
                part = 'door' if name.endswith('_door') else 'window' if name.endswith('_glass') else 'wall' if wall else name if name in ('floor', 'ceiling') else None
                if o.type == 'MESH' and part:
                    o['room_viewer_part'], o['room_viewer_of'] = part, o.name if part in ('door', 'window') else wall or part
            print('imported', os.path.basename(self.job['model']), len(c.objects), 'objects')
            return
        for w in room.walls.values():
            m = self.material(w.color or ('#E4E0D8' if w.mount else '#CFC9BE'), 'Wall ' + w.id)
            faces = [([self.on_wall(p, u0, y0), self.on_wall(p, u1, y0), self.on_wall(p, u1, y1), self.on_wall(p, u0, y1)], m)
                     for p in [w] + w.strips for u0, u1, y0, y1 in self.wall_cells(p)]
            self.mesh('Wall ' + w.id, faces, c, part='wall', of=w.id)
            for kind, u0, u1, y0, y1, i in w.openings:
                if kind == 'window':
                    self.window(w, i, u0, u1, y0, y1, c)
                elif i not in self.job['doors'] and i not in self.job['passages']:
                    m = self.material('#B9A68C', 'Door')
                    self.mesh('Door ' + i, [([self.on_wall(w, u0, y0), self.on_wall(w, u1, y0), self.on_wall(w, u1, y1), self.on_wall(w, u0, y1)], m)], c, part='door', of=i)
        self.flat('Floor', room.free, 0, self.material(room.floor_color or '#B79F82', 'Floor'), True, c, part='floor')
        self.flat('Ceiling', self.job['room']['interior'], room.height, self.material('#F1EFEA', 'Ceiling'), False, c, part='ceiling')

    def flat(self, name, outline, y, material, up, collection, uv=None, part=None):
        points = [(x, y, z) for x, z in outline]
        if (sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1])) > 0) == up:
            points.reverse()        # a positive (x, z) area faces down
        return self.mesh(name, [(points, material)], collection, uvs=[[uv(p[0], p[2]) for p in points]] if uv else None, part=part)

    def window(self, w, name, u0, u1, y0, y1, c):
        view = self.outside(w, name, u0, u1, y0, y1, c)
        glass = bpy.data.materials.get('Window light')
        if not glass and not view:
            glass = bpy.data.materials.new('Window light')
            glass.use_nodes = True
            b = glass.node_tree.nodes['Principled BSDF']
            b.inputs['Base Color'].default_value = (0.75, 0.86, 0.95, 1)
            b.inputs['Emission Color'].default_value = (*self.light_of['pane'], 1)
            b.inputs['Emission Strength'].default_value = self.light_of['glow']
        frame = self.material('#F4F3EF', 'Window frame', 0.4)
        if not view:
            self.mesh('Window ' + name, [([self.on_wall(w, a, b, -0.03) for a, b in ((u0, y0), (u1, y0), (u1, y1), (u0, y1))], glass)], c, part='window', of=name)
        t, n = 0.05, max(1, round((u1 - u0) / 0.9))
        bars = [(u0, u1, y0, y0 + t), (u0, u1, y1 - t, y1)]
        for i in range(n + 1):
            u = u0 + (u1 - u0) * i / n - (0 if i == 0 else t if i == n else t / 2)
            bars.append((u, u + t, y0 + t, y1 - t))
        faces = []
        for a, b, e, f in bars:
            faces += self.box_faces([(b - a), (f - e), 0.05], [(a + b) / 2, (e + f) / 2, -0.005], frame, lambda p: self.on_wall(w, p[0], p[1], p[2]))
        self.mesh('Window frame ' + name, faces, c, part='window', of=name)

    def outside(self, w, name, u0, u1, y0, y1, c):
        """The photo of what is outside, a little behind the wall, with the same measures as in the app. False without a photo."""
        path = self.job.get('views', {}).get(name)
        if not path or not os.path.exists(path):
            return False
        image = bpy.data.images.load(path)
        image.pack()
        m = bpy.data.materials.new('Outside ' + name)
        m.use_nodes = True
        nodes, links = m.node_tree.nodes, m.node_tree.links
        texture, tint, glow = nodes.new('ShaderNodeTexImage'), nodes.new('ShaderNodeMix'), nodes.new('ShaderNodeEmission')
        texture.image, texture.extension = image, 'EXTEND'
        tint.data_type, tint.blend_type = 'RGBA', 'MULTIPLY'
        tint.inputs['Factor'].default_value = 1
        colors = [i for i in tint.inputs if i.type == 'RGBA']
        colors[1].default_value = (*self.light_of['tint'], 1)
        links.new(texture.outputs['Color'], colors[0])
        links.new(next(o for o in tint.outputs if o.type == 'RGBA'), glow.inputs['Color'])
        if self.job['what'] == 'glb':            # the format knows a plain picture that shines, but no tint
            links.new(texture.outputs['Color'], glow.inputs['Color'])
        links.new(glow.outputs['Emission'], nodes['Material Output'].inputs['Surface'])
        left, right = self.free_sides(w, u0, u1)
        a, b, e, f = u0 - left, u1 + right, y0 - VIEW_REACH, y1 + VIEW_REACH

        def uv(u, y):
            return (u - u0 + VIEW_MARGIN) / (u1 - u0 + 2 * VIEW_MARGIN), (y - y0 + VIEW_MARGIN) / (y1 - y0 + 2 * VIEW_MARGIN)
        corners = ((a, e), (b, e), (b, f), (a, f))
        self.mesh('Outside ' + name, [([self.on_wall(w, u, y, -VIEW_DEPTH) for u, y in corners], m)], c, uvs=[[uv(u, y) for u, y in corners]], part='window', of=name)
        return True

    def free_sides(self, w, u0, u1):
        """How far the picture can go to both sides without reaching into another part of the room."""
        def reach(u, sign):
            for k in range(1, 21):
                x, _, z = self.on_wall(w, u + sign * VIEW_REACH * k / 20, 1, -VIEW_DEPTH)
                if geometry.inside(self.room.interior, x, z, 0.02):
                    return VIEW_REACH * (k - 2) / 20 if k > 1 else 0
            return VIEW_REACH
        return reach(u0, -1), reach(u1, 1)

    # --- coverings: the same patterns as in the app ---

    def coverings(self):
        if not self.job['surfaces']:
            return
        c = self.collection('Coverings')
        for sid, f in self.job['surfaces'].items():
            m = bpy.data.materials.new('%s on %s' % (f['pattern'], sid))
            m.use_nodes = True
            nodes, links = m.node_tree.nodes, m.node_tree.links
            image = nodes.new('ShaderNodeTexImage')
            image.image = self.photo(f['texture']) if f['pattern'] == 'photo' else texture(f, sid)
            if not image.image:
                image.image = texture(dict(f, pattern='paint'), sid)
            links.new(image.outputs['Color'], nodes['Principled BSDF'].inputs['Base Color'])
            nodes['Principled BSDF'].inputs['Roughness'].default_value = ROUGHNESS.get(f.get('material'), 0.35 if f['pattern'] in ('wood', 'tile') else 0.85)
            pu, pv = period(f)

            def uv(a, b, f=f, pu=pu, pv=pv):
                return (b / pu, -a / pv) if f['turn'] == 90 else (a / pu, -b / pv)
            if f['pattern'] == 'photo':
                def uv(a, b, pu=pu, pv=pv):
                    return a / pu, b / pv
            if sid == 'floor':
                self.flat('Covering floor', self.room.free, GAP, m, True, c, uv, part='floor')
                continue
            w, faces, uvs = self.room.walls[sid], [], []
            for p in [w] + w.strips:
                shift = w.along(*p.a) if p is not w and abs(w.out(*p.a)) < geometry.EPS and abs(w.out(*p.b)) < geometry.EPS else 0
                for u0, u1, y0, y1 in self.wall_cells(p):
                    q = ((u0, y0), (u1, y0), (u1, y1), (u0, y1))
                    faces.append(([self.on_wall(p, u, y, GAP) for u, y in q], m))
                    uvs.append([uv(u + shift, y) for u, y in q])
            self.mesh('Covering ' + sid, faces, c, uvs=uvs, part='wall', of=sid)

    # --- trims, doors, objects ---

    def trims(self):
        if not self.job['trims']:
            return
        c = self.collection('Trims')
        for wall, groups in self.job['trims'].items():
            faces = [([q[0:3], q[3:6], q[6:9], q[9:12]], self.material(g['color'], roughness=0.5)) for g in groups for q in g['quads']]
            if faces:
                self.mesh('Trim ' + wall, faces, c, part='wall', of=wall)

    @staticmethod
    def box_faces(size, offset, material, place):
        faces = []
        for k in range(3):
            i, j = (k + 1) % 3, (k + 2) % 3
            for s in (1, -1):
                ring = []
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))[::s]:
                    p = list(offset)
                    p[k] += s * size[k] / 2
                    p[i] += a * size[i] / 2
                    p[j] += b * size[j] / 2
                    ring.append(place(p))
                faces.append((ring, material))
        return faces

    def parts(self, name, anchor, parts, collection, roughness=0.6):
        origin, ax, az = geometry.object_frame(self.room, anchor)

        def place(p):
            return origin[0] + ax[0] * p[0] + az[0] * p[2], origin[1] + p[1], origin[2] + ax[1] * p[0] + az[1] * p[2]
        faces, uvs = [], []
        for p in parts:
            t = p.get('texture')
            m = self.textured(t, roughness) if t and self.photo(t['id']) else self.material(p['color'], roughness=roughness)
            before = len(faces)
            if p['shape'] == 'box':
                faces += self.box_faces(p['size'], p['offset'], m, place)
                # Texture coordinates in metres of the object: y upwards on the sides, z on the top.
                local = self.box_faces(p['size'], p['offset'], m, lambda q: tuple(q))
                w, h = t['size'] if t else (1, 1)
                uvs += [[((q[2] if n < 2 else q[0]) / w, (q[2] if n in (2, 3) else q[1]) / h) for q in ring] for n, (ring, _) in enumerate(local)]
                continue
            k = 'xyz'.index(p.get('axis', 'y'))
            i, j, n, h, r = (k + 1) % 3, (k + 2) % 3, 32, p['length'] / 2, p['radius']

            def point(a, side):
                q = list(p['offset'])
                q[k] += side * h
                q[i] += r * math.cos(2 * math.pi * a / n)
                q[j] += r * math.sin(2 * math.pi * a / n)
                return place(q)
            faces += [([point(a, -1), point(a + 1, -1), point(a + 1, 1), point(a, 1)], m) for a in range(n)]
            faces += [([point(a, 1) for a in range(n)], m), ([point(a, -1) for a in range(n)][::-1], m)]
            uvs += [[(0, 0)] * len(f[0]) for f in faces[before:]]
        o = self.mesh(name, faces, collection, origin=origin, uvs=uvs)
        # Rotate the object frame into the object, so that it can be turned and moved naturally in Blender.
        z = Matrix.Rotation(math.atan2(-ax[1], ax[0]), 4, 'Z')
        o.data.transform(z.inverted())
        o.rotation_euler = (0, 0, math.atan2(-ax[1], ax[0]))
        return o

    def added(self):
        if self.job['doors']:
            c = self.collection('Doors')
            for i, d in self.job['doors'].items():
                o = self.parts('Door ' + i, d['anchor'], d['parts'], c)
                o['room_viewer_part'], o['room_viewer_of'] = 'door', i
        every = self.collection('Items')
        for o in self.job['objects']:           # one collection each, to be switched on and off in the outliner
            c = bpy.data.collections.new(o['name'])
            every.children.link(c)
            made, (lo, hi) = self.parts(o['name'], o['anchor'], o['parts'], c, ROUGHNESS.get(o.get('material'), 0.6)), geometry.bounds(o['parts'])
            for x in (made, c):
                x['room_viewer_id'], x['size'] = o['id'], [round(b - a, 3) for a, b in zip(lo, hi)]
                if o.get('product'):
                    x['product'] = o['product']

    # --- light and camera ---

    def light(self):
        c, scene = self.collection('Lights and camera'), bpy.context.scene
        world = bpy.data.worlds.new('World')
        scene.world = world
        world.use_nodes = True
        world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.9, 0.94, 1, 1)
        world.node_tree.nodes['Background'].inputs['Strength'].default_value = self.light_of['world']
        xs, zs = [p[0] for p in self.room.free], [p[1] for p in self.room.free]
        # One soft ceiling light per 3 x 3 m cell keeps L-shaped rooms lit in every corner.
        nx, nz = max(1, round((max(xs) - min(xs)) / 3)), max(1, round((max(zs) - min(zs)) / 3))
        for i in range(nx):
            for j in range(nz):
                x, z = min(xs) + (i + .5) * (max(xs) - min(xs)) / nx, min(zs) + (j + .5) * (max(zs) - min(zs)) / nz
                if not geometry.inside(self.room.free, x, z):
                    continue
                d = bpy.data.lights.new('Ceiling light', 'AREA')
                d.shape, d.size, d.size_y = 'RECTANGLE', (max(xs) - min(xs)) / nx * .7, (max(zs) - min(zs)) / nz * .7
                d.energy = 5.5 * d.size * d.size_y
                d.color = self.light_of['lamps']
                o = bpy.data.objects.new('Ceiling light', d)
                o.location = to_blender((x, self.room.height - 0.02, z))
                o.visible_camera = False
                c.objects.link(o)
        for w in self.room.mountable:
            for kind, u0, u1, y0, y1, _ in w.openings:
                if kind == 'window':
                    d = bpy.data.lights.new('Window light', 'AREA')
                    d.shape, d.size, d.size_y, d.energy, d.color = 'RECTANGLE', u1 - u0, y1 - y0, self.light_of['window'] * (u1 - u0) * (y1 - y0), self.light_of['sky']
                    o = bpy.data.objects.new('Window light', d)
                    p = self.on_wall(w, (u0 + u1) / 2, (y0 + y1) / 2, 0.06)
                    o.location = to_blender(p)
                    o.rotation_euler = to_blender((w.normal[0], -0.15, w.normal[1])).to_track_quat('-Z', 'Z').to_euler()
                    o.visible_camera = False
                    c.objects.link(o)
        cam = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
        cam.data.clip_start = 0.03
        c.objects.link(cam)
        scene.camera = cam
        return cam

    def view(self):
        """Position, direction, vertical field of view and image size (portrait for the view of the phone)."""
        v = self.job.get('view')
        if v and geometry.inside(self.room.free, v['position'][0], v['position'][2]) and 0.1 < v['position'][1] < self.room.height - 0.05:
            aspect = v['aspect']            # width / height
            wide = 1920 if aspect >= 1 else 1080            # it fits into 1920 x 1080, upright or across
            wide = min(wide, (1080 if aspect >= 1 else 1920) * aspect)
            size = (round(wide), round(wide / aspect))
            return v['position'], v['direction'], v['fov'], size
        if v:
            print('the phone was outside of the model room, using an automatic view')
        best = None
        cx = sum(p[0] for p in self.room.free) / len(self.room.free)
        cz = sum(p[1] for p in self.room.free) / len(self.room.free)
        for x, z in self.room.floor:
            d = math.hypot(cx - x, cz - z)
            if d < 0.8:
                continue
            for back in (0.35, 0.7, 1.05):
                p = (x + (cx - x) / d * back, 1.55, z + (cz - z) / d * back)
                direction = ((cx - x) / d, -0.16, (cz - z) / d)
                hit = geometry.raycast(self.room, p, direction, self.job['objects'])
                if not geometry.inside(self.room.free, p[0], p[2]) or not hit:
                    continue
                n = [geometry.ray_object(self.room, o, p, direction) for o in self.job['objects']]
                clear = min([hit['distance']] + [t for t in n if t is not None])
                if best is None or clear > best[0] + 0.3:
                    best = (clear, p, direction)
        if not best:
            best = (0, (cx, 1.55, cz), (0, -0.1, -1))
        return best[1], best[2], 62, (1728, 1080)

    def aim(self, cam, position, direction, fov, size):
        cam.location = to_blender(position)
        cam.rotation_euler = to_blender(direction).to_track_quat('-Z', 'Y').to_euler()
        cam.data.sensor_fit = 'VERTICAL'
        cam.data.angle = math.radians(fov)
        r = bpy.context.scene.render
        r.resolution_x, r.resolution_y, r.resolution_percentage = size[0] // 2 * 2, size[1] // 2 * 2, 100

    @staticmethod
    def aim_exactly(cam, c):
        """The camera of a photo: position, turn including roll, focal lengths and centre. c: see CAMERA in photos.py. The picture is as big as preview() makes it."""
        x, y, z = (to_blender(c[k]) for k in ('right', 'up', 'forward'))
        cam.matrix_world = Matrix.Translation(to_blender(c['position'])) @ Matrix((x, y, -z)).transposed().to_4x4()
        d, w, h, squeeze = cam.data, c['width'], c['height'], c['fx'] / c['fy']
        d.sensor_fit, d.sensor_width, d.lens = 'HORIZONTAL', 36, 36 * c['fx'] / w
        if c.get('across'):                     # no perspective: metres that the picture is wide
            d.type, d.ortho_scale = 'ORTHO', c['across']
        d.shift_x, d.shift_y = (w / 2 - c['cx']) / w, (c['cy'] - h / 2) / w * squeeze
        r = bpy.context.scene.render
        r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100
        r.pixel_aspect_x, r.pixel_aspect_y = max(1, 1 / squeeze), max(1, squeeze)
        return (w, h)

    def animate(self, cam, position, direction, frames):
        """A slow move: a small step sideways while the camera turns by 24 degrees."""
        side = (-direction[2], 0, direction[0])
        n = math.hypot(side[0], side[2]) or 1
        for k in range(9):
            t = k / 8 - .5
            reach = next((r for r in (0.5, 0.35, 0.2, 0.0)
                          if all(geometry.inside(self.room.floor, position[0] + side[0] / n * r * s, position[2] + side[2] / n * r * s) for s in (-.8, .8))), 0)
            p = (position[0] + side[0] / n * reach * t, position[1], position[2] + side[2] / n * reach * t)
            a = math.radians(-24 * t)
            d = (direction[0] * math.cos(a) - direction[2] * math.sin(a), direction[1], direction[0] * math.sin(a) + direction[2] * math.cos(a))
            cam.location = to_blender(p)
            q = to_blender(d).to_track_quat('-Z', 'Y')
            cam.rotation_mode = 'QUATERNION'
            if k and q.dot(last) < 0:
                q.negate()
            last = q.copy()
            cam.rotation_quaternion = q
            cam.keyframe_insert('location', frame=1 + k * (frames - 1) / 8)
            cam.keyframe_insert('rotation_quaternion', frame=1 + k * (frames - 1) / 8)


# --- textures ---

def _hash(a, b, seed):
    a, b = np.asarray(a).astype(np.int64).astype(np.uint32), np.asarray(b).astype(np.int64).astype(np.uint32)
    h = a * np.uint32(374761393) + b * np.uint32(668265263) + np.uint32(seed * 2246822519 % 2 ** 32)
    h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
    return (h ^ (h >> np.uint32(16))).astype(np.float32) / 4294967296


def _noise(u, v, nx, ny, seed):
    x, y = u * nx, v * ny
    i, j = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    f, g = x - i, y - j
    f, g = f * f * (3 - 2 * f), g * g * (3 - 2 * g)
    i0, j0 = i % nx, j % ny
    i1, j1 = (i0 + 1) % nx, (j0 + 1) % ny
    return (_hash(i0, j0, seed) * (1 - f) + _hash(i1, j0, seed) * f) * (1 - g) + (_hash(i0, j1, seed) * (1 - f) + _hash(i1, j1, seed) * f) * g


def period(f):
    """Metres covered by one repetition of the texture."""
    if f['pattern'] in ('paint', 'concrete'):
        return 2.0, 2.0
    if f['pattern'] == 'photo':
        return f['length'], f['width']
    if f['pattern'] == 'stripes':
        return 2 * f['width'], 2 * f['width']
    return max(1, min(8, math.floor(1.6 / f['length'] + .5))) * f['length'], 2 * max(1, min(8, math.floor(.8 / f['width'] + .5))) * f['width']


def pixels(f):
    """Float array (TEXTURE, TEXTURE, 3) with sRGB values, first row = start of the pattern."""
    color, second = [np.array([int(f[k][i:i + 2], 16) / 255 for i in (1, 3, 5)], np.float32) for k in ('color', 'color2')]
    pu, pv = period(f)
    line = (np.arange(TEXTURE, dtype=np.float32) + .5) / TEXTURE
    u, v = np.meshgrid(line, line)
    tone, mask, p = np.ones_like(u), np.ones_like(u), f['pattern']
    if p == 'paint':
        tone += .02 * (_noise(u, v, 256, 256, 1) - .5)
    elif p == 'concrete':
        tone += .16 * (_noise(u, v, 6, 6, 1) - .5) + .10 * (_noise(u, v, 24, 24, 2) - .5) + .06 * (_noise(u, v, 200, 200, 3) - .5)
    elif p == 'stripes':
        mask = (u < .5).astype(np.float32)
    else:
        length, width, joint = f['length'], f['width'], f['joint']
        row = np.floor(v * pv / width)
        shift = (row % 2) / 2 if p == 'brick' else _hash(row, row * 0, 7) if p == 'wood' else 0
        a = u * pu / length + shift
        du, dv = (a - np.floor(a)) * length, v * pv - row * width
        k = _hash(np.floor(a) % round(pu / length), row, 11) - .5

        def count(x):
            return max(1, math.floor(x + .5))
        if p == 'wood':
            tone += .22 * k + .14 * (_noise(u, v, count(pu * 3), count(pv * 160), 3) - .5) + .14 * (_noise(u, v, count(pu * 1.5), count(pv * 35), 4) - .5)
        elif p == 'brick':
            tone += .28 * k + .16 * (_noise(u, v, count(pu * 150), count(pv * 150), 5) - .5)
        else:
            tone += .05 * k + .03 * (_noise(u, v, 64, 64, 6) - .5)
        if joint > 0:
            edge = np.minimum(np.minimum(du, length - du), np.minimum(dv, width - dv))
            mask = np.clip((edge - joint / 2) / (max(pu, pv) / TEXTURE) + .5, 0, 1)
    return np.clip(second * (1 - mask[..., None]) + color * (tone * mask)[..., None], 0, 1)


def texture(f, name):
    image = bpy.data.images.new('%s %s' % (f['pattern'], name), TEXTURE, TEXTURE)
    rgba = np.ones((TEXTURE, TEXTURE, 4), np.float32)
    rgba[..., :3] = pixels(f)[::-1]         # Blender stores the bottom row first
    image.pixels.foreach_set(rgba.ravel())
    image.update()
    image.pack()
    return image


# --- render ---

def set_engine(names):
    r = bpy.context.scene.render
    for n in names:
        try:
            r.engine = n
            return n
        except TypeError:
            continue
    raise RuntimeError('no usable render engine in %s' % (names,))


def choose_device(allowed):
    """Cycles on the graphics card. Blender starts with factory settings here, which leave the card off, so it is switched on for this run.
    Returns (backend or 'CPU', names)."""
    try:
        p = bpy.context.preferences.addons['cycles'].preferences
    except KeyError:
        print('Cycles has no preferences, using the CPU')
        return 'CPU', []
    for backend in ('METAL', 'OPTIX', 'CUDA', 'HIP', 'ONEAPI') if allowed else ():
        try:
            p.compute_device_type = backend         # TypeError: not in this Blender
            p.get_devices()
            cards = [d for d in p.devices if d.type == backend]
        except Exception as e:
            print('device', backend, 'not usable:', str(e)[:160])
            continue
        print('device', backend, [d.name for d in cards] or 'none found')
        if cards:
            for d in p.devices:
                d.use = d.type == backend           # without the CPU, it only slows a graphics card down
            return backend, [d.name for d in cards]
    try:
        p.compute_device_type = 'NONE'
    except TypeError:
        pass
    return 'CPU', []


def report_device(engine, device, names, size, samples, frames=1):
    """renders.py writes this into the log, and decides by it what to try when the render fails."""
    print('RV_DEVICE ' + json.dumps(dict(engine=engine, device=device, names=names, size=list(size), samples=samples, frames=frames)), flush=True)


def report_samples(*a):
    """What Cycles is doing. Newer versions of Blender no longer print it by themselves."""
    if a and isinstance(a[0], str):
        m = re.search(r'Sample (\d+)/(\d+)', a[0])
        if m:
            print('RV_SAMPLE %s/%s' % m.groups(), flush=True)
        elif 'render kernels' in a[0]:
            print('RV_KERNELS', flush=True)


def finished_model(job):
    """A model that was made in a chat: the GLB as it is, with a soft light under the ceiling. Returns the camera."""
    bpy.ops.import_scene.gltf(filepath=job['glb'])
    scene, light = bpy.context.scene, LIGHT[job.get('light', 'day')]
    points = [o.matrix_world @ Vector(p) for o in scene.objects if o.type == 'MESH' for p in o.bound_box] or [Vector((-2, -2, 0)), Vector((2, 2, 2.6))]
    lo, hi = ([f(p[k] for p in points) for k in range(3)] for f in (min, max))
    world = bpy.data.worlds.new('World')
    scene.world, world.use_nodes = world, True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (*light['sky'], 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = light['world']
    d = bpy.data.lights.new('Ceiling light', 'AREA')
    d.shape, d.size, d.size_y, d.color = 'RECTANGLE', (hi[0] - lo[0]) * .7, (hi[1] - lo[1]) * .7, light['lamps']
    d.energy = 7 * d.size * d.size_y
    lamp, cam = bpy.data.objects.new('Ceiling light', d), bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    lamp.location, lamp.visible_camera, cam.data.clip_start = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] - .05), False, .03
    for o in (lamp, cam):
        scene.collection.objects.link(o)
    scene.camera = cam
    return cam


def main():
    with open(sys.argv[sys.argv.index('--') + 1], encoding='utf-8') as f:
        job = json.load(f)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    progress(0.02, 'building the scene')
    if job.get('glb'):
        cam = finished_model(job)
        scene = bpy.context.scene
    else:
        b, scene = Builder(job), bpy.context.scene
        b.base()
        b.coverings()
        b.trims()
        b.added()
        cam = b.light()
    if job['what'] == 'glb':                    # for the viewer in the browser
        progress(0.5, 'writing the model')
        bpy.ops.export_scene.gltf(filepath=job['output'], export_format='GLB', export_apply=True, export_extras=True, export_cameras=False, export_lights=False, export_animations=False)
        return progress(1, 'model written')
    hidden = set((job.get('view') or {}).get('hidden', ()))
    for o in scene.objects:
        if o.type == 'MESH' and o.name in hidden:
            o.hide_render = True
    camera = (job.get('view') or {}).get('camera')
    if camera:
        position, direction, size = camera['position'], camera['forward'], Builder.aim_exactly(cam, camera)
    else:
        position, direction, fov, size = b.view()
        b.aim(cam, position, direction, fov, size)
    scene.view_settings.view_transform = 'Standard'
    scene.render.fps, frames = 24, job['frames']
    scene.frame_start, scene.frame_end = 1, frames
    if not camera:
        b.animate(cam, position, direction, frames)
    scene.frame_set((frames + 1) // 2)          # the middle of the move is the requested view
    engine = set_engine(['CYCLES'])
    scene.cycles.samples, scene.cycles.use_denoising = job['samples'], True
    # Smooth walls need fewer samples than corners and shadows. Compared with all 96 samples, about 40 % of the time and no visible difference.
    scene.cycles.use_adaptive_sampling, scene.cycles.adaptive_threshold, scene.cycles.adaptive_min_samples = True, 0.05, 16
    scene.cycles.max_bounces = 6
    scene.cycles.device = 'GPU'             # also in the saved file; Blender uses the CPU by itself where no card is switched on
    print('Blender', bpy.app.version_string, 'objects', len(bpy.data.objects), 'camera', [round(v, 2) for v in position], [round(v, 2) for v in direction], 'size', size)
    if job['what'] != 'preview':
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=job['blend'], compress=True)
    progress(0.08, 'scene ready')
    fast = job['what'] == 'video' and job['fast']
    if job['what'] in ('image', 'preview', 'video') and not fast:
        backend, names = choose_device(job.get('gpu', True))
        scene.cycles.device = 'CPU' if backend == 'CPU' else 'GPU'
        if backend != 'CPU' and hasattr(scene.cycles, 'denoising_use_gpu'):
            scene.cycles.denoising_use_gpu = True
        bpy.app.handlers.render_stats.append(report_samples)
    if job['what'] == 'preview':                # a small picture for a chat
        scale = min(1, 1000 / max(size))
        scene.render.resolution_x, scene.render.resolution_y = [round(v * scale) // 2 * 2 for v in size]
        scene.render.image_settings.file_format, scene.render.image_settings.quality = 'JPEG', 85
        scene.render.filepath = job['output']
        report_device(engine, backend, names, (scene.render.resolution_x, scene.render.resolution_y), job['samples'])
        bpy.ops.render.render(write_still=True)
    elif job['what'] == 'image':
        scene.render.image_settings.file_format = 'PNG'
        scene.render.filepath = job['output']
        report_device(engine, backend, names, (scene.render.resolution_x, scene.render.resolution_y), job['samples'])
        bpy.ops.render.render(write_still=True)
    elif job['what'] == 'video':
        if fast:
            engine = set_engine(['BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE'])
        scale = 1
        scene.render.resolution_x, scene.render.resolution_y = [round(v * scale) // 2 * 2 for v in size]
        i = scene.render.image_settings
        if hasattr(i, 'media_type'):            # Blender 5
            i.media_type = 'VIDEO'
        i.file_format = 'FFMPEG'
        f = scene.render.ffmpeg
        f.format, f.codec, f.constant_rate_factor = 'MPEG4', 'H264', 'HIGH'
        scene.render.filepath = job['output']
        done = [0]

        def each(*_):
            done[0] += 1
            progress(0.08 + 0.92 * done[0] / frames, 'frame %d of %d' % (done[0], frames))
        bpy.app.handlers.render_post.append(each)
        # Eevee always draws on the graphics card and has no switch for it.
        report_device(engine, 'GPU' if fast else backend, [] if fast else names, (scene.render.resolution_x, scene.render.resolution_y), None if fast else job['samples'], frames)
        bpy.ops.render.render(animation=True)
    progress(1, 'done with %s' % engine)


if __name__ == '__main__':
    main()
