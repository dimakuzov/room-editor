#!/usr/bin/env python3
"""Runs the scripts of model-from-splat on a small room made of Gaussians, and measures the result against the true room.

    python3 dev/tests/test_splat.py [folder]

Needs torch, open3d, scipy, Pillow and Blender or bpy (another Python for the last step: environment variable BPY_PYTHON). No graphics card:
fake/gsplat.py draws instead of gsplat then, slowly and without transparency. So this does not test how real scans behave.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, '..', '..', 'skills', 'model-from-splat', 'scripts')
SIZE = 4., 5., 2.7
SOFA = np.array([0, 1.4, .45]), np.array([.9, .42, .42])


def scan():
    """Points, normals and colors of a room with a door recess, an ellipsoid as a sofa, a pole; some haze."""
    rng, p, n, c = np.random.default_rng(1), [], [], []

    def sheet(at, axis, side, u, v, color):
        i, j = [a for a in range(3) if a != axis]
        k = int((u[1] - u[0]) * (v[1] - v[0]) * 2500)
        q, m = np.zeros((k, 3)), np.zeros((k, 3))
        q[:, axis], q[:, i], q[:, j], m[:, axis] = at, rng.uniform(*u, k), rng.uniform(*v, k), side
        p.append(q), n.append(m), c.append(np.tile(color, (k, 1)))
    (X, Y, Z) = SIZE[0] / 2, SIZE[1] / 2, SIZE[2]
    sheet(0, 2, 1, (-X, X), (-Y, Y), (.5, .35, .2))
    sheet(Z, 2, -1, (-X, X), (-Y, Y), (.9, .9, .9))
    sheet(-X, 0, 1, (-Y, Y), (0, Z), (.8, .3, .3))
    for u, v in (((-Y, -.5), (0, Z)), ((.5, Y), (0, Z)), ((-.5, .5), (2.1, Z))):
        sheet(X, 0, -1, u, v, (.3, .8, .3))
    sheet(X + .15, 0, -1, (-.5, .5), (0, 2.1), (.2, .2, .2))
    sheet(-.5, 1, 1, (X, X + .15), (0, 2.1), (.7, .7, .7)), sheet(.5, 1, -1, (X, X + .15), (0, 2.1), (.7, .7, .7)), sheet(2.1, 2, -1, (X, X + .15), (-.5, .5), (.7, .7, .7))
    sheet(-Y, 1, 1, (-X, X), (0, Z), (.3, .3, .8)), sheet(Y, 1, -1, (-X, X), (0, Z), (.8, .8, .3))
    d = rng.normal(size=(90000, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    q, m = SOFA[0] + d * SOFA[1], d / SOFA[1]
    p.append(q), n.append(m / np.linalg.norm(m, axis=1, keepdims=True)), c.append(np.tile((.2, .7, .7), (len(d), 1)))
    p, n, c = np.concatenate(p), np.concatenate(n), np.concatenate(c)
    return p + n * rng.normal(0, .003, (len(p), 1)), n, c


def write_ply(path, p, n, c):
    """In a turned, smaller frame with y down, as scanning apps write it."""
    a = np.radians(20)
    r = .8 * np.array([[np.cos(a), np.sin(a), 0], [0, 0, -1], [-np.sin(a), np.cos(a), 0]])
    q, m = p @ r.T + (1, 2, 3), n @ r.T / .8
    w = np.stack([1 + m[:, 2], -m[:, 1], m[:, 0], np.zeros(len(m))], 1)      # turns z onto the normal
    w[w[:, 0] < 1e-6] = 0, 1, 0, 0
    w /= np.linalg.norm(w, axis=1, keepdims=True)
    s = np.log(np.tile((.016, .016, .001), (len(p), 1)))
    names = ['x', 'y', 'z', 'rot_0', 'rot_1', 'rot_2', 'rot_3', 'scale_0', 'scale_1', 'scale_2', 'opacity', 'f_dc_0', 'f_dc_1', 'f_dc_2']
    a = np.concatenate([q, w, s, np.full((len(p), 1), 3.), (c - .5) / .28209479], 1).astype('<f4')
    with open(path, 'wb') as f:
        f.write(('ply\nformat binary_little_endian 1.0\nelement vertex %d\n%send_header\n' % (len(a), ''.join('property float %s\n' % x for x in names))).encode() + a.tobytes())


JOB = {
    'zones': {'room': [-2.1, 2.2, -2.6, 2.6, -.1, 2.8]}, 'cameras': {'heights': [1.3], 'step': 1.9, 'close_step': 1.2},
    'planes': {'floor': {'axis': 'z', 'side': 1, 'near': .03, 'within': {'x': [-1.5, 1.5], 'y': [-2, 0]}}, 'ceiling': {'axis': 'z', 'side': -1, 'near': 2.68, 'within': {'x': [-1.5, 1.5], 'y': [-2, 2]}},
               'west': {'axis': 'x', 'side': 1, 'near': -1.98, 'within': {'y': [-2, 2], 'z': [.5, 2.4]}}, 'east': {'axis': 'x', 'side': -1, 'near': 1.97, 'within': {'y': [1, 2.3], 'z': [.5, 2.4]}},
               'south': {'axis': 'y', 'side': 1, 'near': -2.48, 'within': {'x': [-1.5, 1.5], 'z': [.5, 2.4]}}, 'north': {'axis': 'y', 'side': -1, 'near': 2.52, 'within': {'x': [-1.5, 1.5], 'z': [1.2, 2.4]}}},
    'pieces': [{'name': 'Floor', 'kind': 'wall', 'at': 'floor', 'u': ['west', 'east'], 'v': ['south', 'north']}, {'name': 'Ceiling', 'kind': 'wall', 'at': 'ceiling', 'u': ['west', 'east'], 'v': ['south', 'north']},
               {'name': 'Wall_west', 'kind': 'wall', 'at': 'west', 'u': ['south', 'north'], 'v': ['floor', 'ceiling']},
               {'name': 'Wall_east', 'kind': 'wall', 'at': 'east', 'u': ['south', 'north'], 'v': ['floor', 'ceiling'], 'holes': [{'u': [-.5, .5], 'v': ['floor', 2.1], 'deep': .15, 'closed': 'Door'}]},
               {'name': 'Wall_south', 'kind': 'wall', 'at': 'south', 'u': ['west', 'east'], 'v': ['floor', 'ceiling']}, {'name': 'Wall_north', 'kind': 'wall', 'at': 'north', 'u': ['west', 'east'], 'v': ['floor', 'ceiling']}],
    'objects': [{'name': 'Sofa', 'kind': 'soft', 'group': 'Furniture', 'box': [-1.2, 1.2, .8, 2., 0, 1.2]}]}


def main():
    work = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
    work = os.path.join(os.path.abspath(work), 'room')
    os.makedirs(work, exist_ok=True)
    env = {**os.environ}
    try:
        import gsplat                                                   # noqa: F401
        import torch
        assert torch.cuda.is_available()
    except (ImportError, AssertionError):
        env['PYTHONPATH'] = os.path.join(HERE, 'fake')

    def run(name, *a, python=sys.executable):
        start = time.time()
        r = subprocess.run([python, os.path.join(SCRIPTS, name + '.py'), *map(str, a)], capture_output=True, text=True, env=env)
        print('--- %.0f s' % (time.time() - start), name, *a, '\n' + r.stdout.strip(), flush=True)
        if r.returncode:
            raise SystemExit('%s FAILED\n%s' % (name, r.stderr[-3000:]))
        return r.stdout
    p, n, c = scan()
    write_ply(os.path.join(work, 'scan.ply'), p, n, c)
    run('inspect_splat', work, os.path.join(work, 'scan.ply'), '--scale', 1.25)
    path = os.path.join(work, 'job.json')
    with open(path) as f:
        job = json.load(f)
    # the direction of the walls is only known up to quarter turns and the middle up to some mm: fit the true room
    m = np.array(job['to_room'])
    a = np.radians(20)
    r = .8 * np.array([[np.cos(a), np.sin(a), 0], [0, 0, -1], [-np.sin(a), np.cos(a), 0]])
    t = m[:3, :3] @ r
    assert np.allclose(np.abs(t).max(1), 1, atol=.002) and t[2, 2] > .999, t
    q = np.eye(4)
    q[:3, :3] = np.round(t).T
    q = q @ m
    q[:2, 3] -= (q[:3, :3] @ (1, 2, 3) + q[:3, 3])[:2]
    job.update(JOB, to_room=q.tolist())
    with open(path, 'w') as f:
        json.dump(job, f)
    run('views', work, 'tour'), run('views', work, 'slice', 'top', .3, .6, -2.2, 2.3, -2.7, 2.7), run('views', work, 'slice', '-x', -2.1, -1.9, -2.6, 2.6, 0, 2.8)
    run('frames', work, 'room'), run('fuse', work, 'coarse', .02), run('quality', work), run('planes', work, 'find'), run('planes', work)
    with open(path) as f:
        planes = json.load(f)['planes']
    for name, true in dict(floor=0, ceiling=2.7, west=-2, east=2, south=-2.5, north=2.5).items():
        assert abs(planes[name]['at'] - true) < .01, (name, planes[name]['at'])
    run('build_pieces', work), run('frames', work, 'close'), run('fuse', work, 'fine', .0125), run('objects', work), run('frames', work, 'front', 'west')
    with np.load(os.path.join(work, 'mesh', 'objects.npz')) as z:
        v = z['v']
    off = np.abs(np.linalg.norm((v - SOFA[0]) / SOFA[1], axis=1) - 1) * .42
    print('sofa against the truth: median %.1f mm, p95 %.1f mm' % (1000 * np.median(off), 1000 * np.percentile(off, 95)))
    assert np.median(off) < .01
    run('bake', work, 'architecture', 2048), run('bake', work, 'objects', 1024)
    from PIL import Image
    for which, name, color in (('architecture', 'Wall_west', (.8, .3, .3)), ('architecture', 'Floor', (.5, .35, .2)), ('objects', 'Sofa', (.2, .7, .7))):
        with np.load(os.path.join(work, 'mesh', which + '_uv.npz')) as z:
            k = z['own'] == [x[0] for x in z['names']].index(name)
            uv = z['uv'][k].mean(1)
        im = np.asarray(Image.open(os.path.join(work, 'mesh', which + '.jpg')))
        x, y = (uv * len(im)).astype(int).T
        got = np.median(im[y, x], 0) / 255
        print(name, 'color', got.round(2))
        assert np.abs(got - color).max() < .05, (name, got)
    run('side_by_side', work)
    for name in ('model.blend', 'model.glb'):
        if os.path.exists(os.path.join(work, name)):
            os.remove(os.path.join(work, name))
    run('blend_scene', work, python=os.environ.get('BPY_PYTHON', sys.executable))
    print('OK', work)


if __name__ == '__main__':
    main()
