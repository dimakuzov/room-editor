#!/usr/bin/env python3
"""Cuts the fine surface into named things and cleans each one by its nature.   objects.py WORK

"objects" in job.json: [{"name": "Sofa", "kind": "soft", "group": "Furniture", "box": [x0, x1, y0, y1, z0, z1]}, ...]; earlier ones win where boxes overlap.
A connected lump goes to the box that holds most of it, so boxes may be generous. Kinds:
  soft    sofas, cushions: strongly smoothed, rounded, small holes closed
  chair   chairs, stools: smoothed, thin legs kept
  thing   lamps, devices, small things on tables
  plant   hardly smoothed
  relief  ornament, capitals, sculpture: nearly as scanned, many triangles
What lies on the clean architecture is removed first, otherwise there are two walls. Legs and poles thinner than 2 cm often break: build them as "tube" in "pieces".
Order of the work, and it matters: remove edges with three triangles, close small holes, smooth, reduce, loosen triangles that still fold.
Writes WORK/mesh/objects.npz and prints the health of every thing; folded should be below 1 %, for plants below 2 %.
"""
# Complete by itself: run it from anywhere, unchanged.
from concurrent.futures import ProcessPoolExecutor
import json
import os
import sys
import time

import numpy as np


def read_job(work):
    with open(os.path.join(work, 'job.json'), encoding='utf-8') as f:
        return json.load(f)


def part(work, *names):
    path = os.path.join(work, *names)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def box_test(p, box, margin=0.):
    """Which points lie in [x0, x1, y0, y1, z0, z1], for numpy and torch."""
    k = p[:, 0] == p[:, 0]
    for a in range(3):
        k &= (p[:, a] > box[2 * a] + margin) & (p[:, a] < box[2 * a + 1] - margin)
    return k


def edge_list(f):
    return np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])


def parts_of(f, n):
    """A number for every vertex: which connected piece it belongs to."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = edge_list(f)
    return connected_components(coo_matrix((np.ones(len(e), np.int8), (e[:, 0], e[:, 1])), (n, n)), directed=False)[1]


def compact(v, f):
    u, i = np.unique(f, return_inverse=True)
    return v[u], i.reshape(-1, 3).astype(np.int64)


def face_normals(v, f):
    """Unit normals and areas."""
    c = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    a = np.linalg.norm(c, axis=1)
    return c / np.maximum(a, 1e-20)[:, None], a / 2


def neighbours(f, n):
    """Pairs of triangles that share an edge, and how often each edge is used."""
    e = np.sort(edge_list(f), 1).astype(np.int64)
    _, i, c = np.unique(e[:, 0] * n + e[:, 1], return_inverse=True, return_counts=True)
    o = np.argsort(i, kind='stable')
    first = np.r_[0, np.cumsum(c)[:-1]][c == 2]
    t = np.tile(np.arange(len(f)), 3)[o]
    return np.stack([t[first], t[first + 1]], 1), c, e[o][np.r_[0, np.cumsum(c)[:-1]]]


def mesh_health(v, f):
    """Numbers that show burrs: folded = edges where neighbours turn by more than 100 degrees, in percent."""
    pairs, c, e = neighbours(f, len(v))
    n, _ = face_normals(v, f)
    small = 0
    if (c == 1).any():
        rim = e[c == 1]
        _, r = np.unique(rim, return_inverse=True)
        r = r.reshape(-1, 2)
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        _, l = connected_components(coo_matrix((np.ones(len(r)), (r[:, 0], r[:, 1])), (r.max() + 1,) * 2), directed=False)
        small = int((np.bincount(l[r[:, 0]], weights=np.linalg.norm(v[rim[:, 0]] - v[rim[:, 1]], axis=1)) < .19).sum())
    return dict(triangles=len(f), folded=round(100 * float(((n[pairs[:, 0]] * n[pairs[:, 1]]).sum(1) < -.17).mean()), 2) if len(pairs) else 0., edges_of_3=int((c > 2).sum()), small_holes=small)


def ray_scene(v, f):
    """A mesh to measure against with open3d."""
    import open3d as o3d
    s = o3d.t.geometry.RaycastingScene()
    s.add_triangles(o3d.core.Tensor(np.array(v, np.float32)), o3d.core.Tensor(np.array(f, np.uint32)))
    return s


def nearest(scan, p):
    """Distance, nearest point and normal there, in pieces that fit into the memory."""
    import open3d as o3d
    q, n = [], []
    for i in range(0, len(p), 2_000_000):
        r = scan.compute_closest_points(o3d.core.Tensor(np.array(p[i:i + 2_000_000], np.float32)))
        q.append(r['points'].numpy())
        n.append(r['primitive_normals'].numpy())
    q, n = np.concatenate(q), np.concatenate(n)
    return np.linalg.norm(q - p, axis=1), q, n


def load_pieces(work):
    """The clean architecture: vertices, triangles, number of the object of every triangle."""
    with np.load(part(work, 'mesh', 'architecture.npz')) as z:
        return z['v'].astype(float), z['f'].astype(np.int64), z['own']


def say(start, *what):
    print('%6.0f s ' % (time.time() - start), *what, flush=True)


#         smallest piece m2, close holes up to m around, rounds of smoothing, its counter-step, m2 per triangle, last smoothing
KINDS = {'soft': (.03, .8, 300, -.507, 1.3e-4, 4), 'chair': (.008, .5, 36, -.525, 1.3e-4, 4), 'thing': (.01, .15, 10, -.53, .9e-4, 1), 'plant': (.002, .06, 6, -.53, .9e-4, 1), 'relief': (.01, .1, 6, -.53, .4e-4, 1)}


def close_holes(v, f, longest):
    """A fan over every simple hole that is shorter than `longest` around."""
    _, c, e = neighbours(f, len(v))
    rim = {int(a) * len(v) + int(b) for a, b in e[c == 1]}
    follow = {}
    for a, b in edge_list(f):
        if min(a, b) * len(v) + max(a, b) in rim:
            follow.setdefault(int(a), []).append(int(b))
    done, more, faces = set(), [], [f]
    for s in list(follow):
        loop, x = [s], s
        while x not in done and len(follow.get(x, ())) == 1 and len(loop) < 4000:
            done.add(x)
            x = follow[x][0]
            if x == s:
                break
            loop.append(x)
        if x != s or len(loop) < 3 or len(follow[s]) != 1:
            continue
        p = v[loop]
        if np.linalg.norm(p - np.roll(p, -1, 0), axis=1).sum() < longest:
            o = np.array(loop)
            faces.append(np.stack([np.roll(o, -1), o, np.full(len(o), len(v) + len(more))], 1))
            more.append(p.mean(0))
    return (np.concatenate([v, more]) if more else v), np.concatenate(faces)


def clean(job):
    import open3d as o3d
    name, v, f, kind = job
    small, hole, rounds, back, size, last = KINDS[kind]
    _, a = face_normals(v, f)
    label = parts_of(f, len(v))[f[:, 0]]
    f = f[np.bincount(label, weights=a)[label] > small]
    if len(f) < 100:
        return name, None, None, None
    v, f = compact(v, f)
    before = mesh_health(v, f)
    mesh = lambda v, f: o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(v), o3d.utility.Vector3iVector(f.astype(np.int32)))

    def tidy(m):
        m.remove_degenerate_triangles()
        m.remove_duplicated_triangles()
        m.remove_non_manifold_edges()
        m.remove_unreferenced_vertices()
        return np.asarray(m.vertices).copy(), np.asarray(m.triangles).astype(np.int64)
    m = mesh(*close_holes(*tidy(mesh(v, f)), hole)).filter_smooth_taubin(rounds, .5, back)
    m = m.simplify_quadric_decimation(int(min(len(m.triangles), max(800, m.get_surface_area() / size))), boundary_weight=3.)
    v, f = tidy(m.filter_smooth_taubin(last, .5, back))
    for _ in range(6):                  # triangles that still fold: pull their corners to the middle of their neighbours
        n, _ = face_normals(v, f)
        pairs = neighbours(f, len(v))[0]
        bad = (n[pairs[:, 0]] * n[pairs[:, 1]]).sum(1) < .1
        if not bad.any():
            break
        e = edge_list(f)
        e = np.concatenate([e, e[:, ::-1]])
        total = np.zeros_like(v)
        np.add.at(total, e[:, 0], v[e[:, 1]])
        mean = total / np.maximum(np.bincount(e[:, 0], minlength=len(v)), 1)[:, None]
        p = np.unique(f[np.unique(pairs[bad])])
        v[p] = .3 * v[p] + .7 * mean[p]
    label = parts_of(f, len(v))[f[:, 0]]
    v, f = compact(v, f[np.bincount(label)[label] >= 20])
    return name, v, f, (before, mesh_health(v, f))


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    start, work = time.time(), sys.argv[1]
    job = read_job(work)
    things = job.get('objects', [])
    for o in things:
        if o.get('kind') not in KINDS:
            raise SystemExit('%s: unknown kind %s' % (o.get('name'), o.get('kind')))
    with np.load(part(work, 'mesh', 'fine.npz')) as z:
        v, f = z['v'].astype(float), z['f'].astype(np.int64)
    rays = ray_scene(*load_pieces(work)[:2])
    d, _, n = nearest(rays, v[f].mean(1))
    same = (n * face_normals(v, f)[0]).sum(1)
    f = f[~((d < .012) | ((d < .05) & (same > .55)) | ((d < .035) & (np.abs(same) > .8)))]
    v, f = compact(v, f)
    label = parts_of(f, len(v))             # what stays flat on a wall is a rest of that wall
    far = np.zeros(label.max() + 1)
    np.maximum.at(far, label, nearest(rays, v)[0])
    f = f[(far[label[f[:, 0]]] > .055) & (np.bincount(label[f[:, 0]], minlength=len(far))[label[f[:, 0]]] >= 150)]
    v, f = compact(v, f)
    say(start, '%d triangles beside the architecture' % len(f))
    c, which = v[f].mean(1), np.full(len(f), -1)
    for i, o in reversed(list(enumerate(things))):
        which[box_test(c, o['box'])] = i
    lump = np.unique(parts_of(f, len(v))[f[:, 0]], return_inverse=True)[1]
    votes = np.zeros((lump.max() + 1, len(things) + 1))
    np.add.at(votes, (lump, which + 1), 1)
    clear = (votes.max(1) / votes.sum(1))[lump] > .8
    which[clear] = votes.argmax(1)[lump][clear] - 1
    if (which < 0).any():
        r = c[which < 0]
        h, e = np.histogramdd(r, [np.arange(r[:, i].min() - .5, r[:, i].max() + 1, .5) for i in range(3)])
        print('%.0f %% of them are in no box and are left out. Biggest heaps near (x, y, z):' % (100 * (which < 0).mean()), ', '.join('(%.1f, %.1f, %.1f)' % tuple(e[a][k] + .25 for a, k in enumerate(np.unravel_index(t, h.shape))) for t in np.argsort(-h, axis=None)[:6]))
    todo = [(o['name'], *compact(v, f[which == i]), o['kind']) for i, o in enumerate(things) if (which == i).sum() > 200]
    with ProcessPoolExecutor(min(6, max(1, len(todo)))) as pool:
        done = [r for r in pool.map(clean, todo) if r[1] is not None]
    for o in things:
        if o['name'] not in [r[0] for r in done]:
            print('%s: NOTHING FOUND in its box' % o['name'])
    if not done:
        raise SystemExit('No thing was made.')
    group, vs, fs, own, n = {o['name']: o.get('group', 'Objects') for o in things}, [], [], [], 0
    for i, (name, a, b, health) in enumerate(done):
        vs.append(a), fs.append(b + n), own.append(np.full(len(b), i))
        n += len(a)
        print('%-26s folded %5.2f %% -> %5.2f %%, triangles %7d -> %6d, edges of 3: %d, small holes: %d' % (name, health[0]['folded'], health[1]['folded'], health[0]['triangles'], health[1]['triangles'], health[1]['edges_of_3'], health[1]['small_holes']))
    np.savez(part(work, 'mesh', 'objects.npz'), v=np.concatenate(vs).astype(np.float32), f=np.concatenate(fs).astype(np.int32), own=np.concatenate(own), names=np.array([(r[0], group[r[0]]) for r in done]))
    say(start, 'written: mesh/objects.npz, %d things, %d triangles' % (len(done), sum(map(len, fs))))


if __name__ == '__main__':
    main()
