"""Shared parts of the scripts of model-from-splat: the file of Gaussians, cameras, rendering, meshes. make_scripts.py copies what a script uses.

Frame of the model: metres, x and y horizontal, z up, floor at 0, the same as in Blender. job.json has one matrix, to_room, from the frame of the splat
file to it. The Gaussians stay in their own frame, because turning them would also need turning their spherical harmonics; the cameras are converted.
"""
import json
import math
import os
import shutil
import sys
import time
from glob import glob

import numpy as np

DEPTH_UNIT = .001               # metres per step of the 16 bit depth pictures: up to 32 m
AXES = {'x': 0, 'y': 1, 'z': 2}
OTHER = {0: (1, 2), 1: (0, 2), 2: (0, 1)}


# --- the job ---

def read_job(work):
    with open(os.path.join(work, 'job.json'), encoding='utf-8') as f:
        return json.load(f)


def write_job(work, job):
    path = os.path.join(work, 'job.json')
    with open(path + '.new', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(job, f, indent=1, ensure_ascii=False)
    os.replace(path + '.new', path)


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


def in_zones(p, job, margin=0.):
    """Inside of a zone and of no box of leave_out."""
    k = p[:, 0] != p[:, 0]
    for b in job['zones'].values():
        k |= box_test(p, b, margin)
    for b in job.get('leave_out', {}).values():
        k &= ~box_test(p, b, -margin)
    return k


def zone_bounds(job):
    b = np.array(list(job['zones'].values()), float)
    return b[:, ::2].min(0), b[:, 1::2].max(0)


# --- the file ---

def splat_header(path):
    """(names of the values, bytes of the header, number of Gaussians). The order of the values differs between programs."""
    with open(path, 'rb') as f:
        head = b''
        while not head.endswith(b'end_header\n'):
            line = f.readline()
            if not line or len(head) > 100000:
                raise SystemExit('This is no PLY file: ' + path)
            head += line
    lines = head.decode('latin-1').split('\n')
    names = [l.split()[-1] for l in lines if l.startswith('property')]
    if 'format binary_little_endian 1.0' not in [l.strip() for l in lines] or any(l.split()[1] not in ('float', 'float32') for l in lines if l.startswith('property')):
        raise SystemExit('Only an uncompressed binary PLY with float values can be read. Export it again as plain PLY, for example with SuperSplat.')
    missing = {'x', 'y', 'z', 'opacity', 'scale_0', 'rot_0', 'f_dc_0'} - set(names)
    if missing:
        raise SystemExit('This PLY has no Gaussians, it lacks %s. A compressed splat must be exported as plain PLY first.' % ', '.join(sorted(missing)))
    count = int(next(l for l in lines if l.startswith('element vertex')).split()[-1])
    have = (os.path.getsize(path) - len(head)) // (4 * len(names))
    if have < count:
        raise SystemExit('The file is cut off: %d of %d Gaussians. Download or copy it again.' % (have, count))
    return names, len(head), count


def splat_rows(path):
    names, skip, count = splat_header(path)
    return names, np.memmap(path, '<f4', 'r', offset=skip, shape=(count, len(names)))


def splat_basic(path):
    """Positions, opacity, sorted scales and the normal (the thinnest direction) of every Gaussian."""
    names, rows = splat_rows(path)
    at = [names.index(n) for n in ('x', 'y', 'z', 'opacity', 'scale_0', 'scale_1', 'scale_2', 'rot_0', 'rot_1', 'rot_2', 'rot_3')]
    a = np.concatenate([np.array(rows[i:i + 1_000_000][:, at]) for i in range(0, len(rows), 1_000_000)])
    a = a[np.isfinite(a).all(1)]
    w, x, y, z = (a[:, 7:] / np.maximum(np.linalg.norm(a[:, 7:], axis=1, keepdims=True), 1e-9)).T
    turn = np.stack([1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y), 2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x),
                     2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)], 1).reshape(-1, 3, 3)      # [i, axis, xyz]
    scale = np.exp(a[:, 4:7])
    return a[:, :3], 1 / (1 + np.exp(-a[:, 3])), np.sort(scale, 1), turn[np.arange(len(a)), scale.argmin(1)]


def gpu():
    import torch
    return 'cuda' if torch.cuda.is_available() else 'cpu'


def load_splat(job, faint=.02):
    """The Gaussians on the graphics card. faint: those with less opacity are left out."""
    import torch
    names, rows = splat_rows(job['source'])
    at = lambda *n: [names.index(k) for k in n]
    rest = sorted((n for n in names if n.startswith('f_rest_')), key=lambda n: int(n[7:]))
    out = []
    for i in range(0, len(rows), 1_000_000):
        a = np.array(rows[i:i + 1_000_000])
        a = a[np.isfinite(a).all(1) & (a[:, names.index('opacity')] > math.log(faint / (1 - faint)))]
        out.append(torch.from_numpy(a).to(gpu()))
    a = torch.cat(out)
    del out
    sh = a[:, at('f_dc_0', 'f_dc_1', 'f_dc_2')][:, None]
    if rest:
        sh = torch.cat([sh, a[:, at(*rest)].reshape(len(a), 3, -1).transpose(1, 2)], 1)
    return dict(means=a[:, at('x', 'y', 'z')], quats=torch.nn.functional.normalize(a[:, at('rot_0', 'rot_1', 'rot_2', 'rot_3')], dim=1),
                scales=a[:, at('scale_0', 'scale_1', 'scale_2')].exp(), opacities=torch.sigmoid(a[:, names.index('opacity')]), colors=sh)


def room_scale(job):
    return float(np.linalg.det(np.array(job['to_room'])[:3, :3]) ** (1 / 3))


def to_room(p, job):
    """Points of the splat file in the frame of the model, for numpy and torch."""
    m = np.array(job['to_room'], float)
    if not isinstance(p, np.ndarray):
        import torch
        m = torch.tensor(m, dtype=p.dtype, device=p.device)
    return p @ m[:3, :3].T + m[:3, 3]


def solid_points(g, job):
    """Small opaque Gaussians inside of the zones, in the frame of the model: where real surfaces are."""
    p = to_room(g['means'], job)
    k = in_zones(p, job) & (g['opacities'] > .5) & (g['scales'].amax(1) * room_scale(job) < .1)
    return p[k].cpu().numpy()


# --- cameras and rendering ---

def look(eye, yaw, pitch=0.):
    """Camera matrix, room to camera (x right, y down, z forward). yaw 0 looks along +y, 90 along +x; pitch above 0 looks up."""
    y, p = math.radians(yaw), math.radians(pitch)
    f = np.array([math.sin(y) * math.cos(p), math.cos(y) * math.cos(p), math.sin(p)])
    r = np.array([math.cos(y), -math.sin(y), 0.])
    m = np.eye(4)
    m[:3, :3] = np.stack([r, np.cross(f, r), f])
    m[:3, 3] = -m[:3, :3] @ np.asarray(eye, float)
    return m


def lens(w, h, fov):
    f = w / 2 / math.tan(math.radians(fov) / 2)
    return np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.]])


def splat_camera(m, job):
    """The same camera for the Gaussians in their own frame and unit."""
    m = m @ np.array(job['to_room'], float)
    m[:3] /= room_scale(job)
    return m


def raster(g, m, k, w, h, **more):
    """gsplat with one camera: picture and opacity."""
    import torch
    from gsplat import rasterization
    t = lambda a: torch.tensor(a, dtype=torch.float32, device=g['means'].device)[None]
    a = dict(near_plane=.05, packed=True)
    a.update(more)
    with torch.no_grad():
        out, alpha, _ = rasterization(g['means'], g['quats'], g['scales'], g['opacities'], a.pop('colors', g['colors']), t(m), t(k), w, h, **a)
    return out[0], alpha[0, ..., 0]


def draw_splat(g, m, k, w, h, job):
    """Color picture, uint8 on the card."""
    degree = int(math.sqrt(g['colors'].shape[1])) - 1
    return (raster(g, splat_camera(m, job), k, w, h, sh_degree=degree)[0].clamp(0, 1) * 255).byte()


def camera_spots(solid, job, heights, step, free, near=None, seed=0):
    """Places in free air inside of the zones, at least `free` metres from solid things and, with `near`, at most `near`."""
    from scipy.spatial import cKDTree
    tree, (lo, hi), out = cKDTree(solid), zone_bounds(job), []
    for n, h in enumerate(heights):
        x, y = np.meshgrid(np.arange(lo[0] + step / 2, hi[0], step), np.arange(lo[1] + step / 2, hi[1], step), indexing='ij')
        p = np.stack([x.ravel(), y.ravel(), np.full(x.size, float(h))], 1)
        p[:, :2] += np.random.default_rng(seed + n).uniform(-.2, .2, (len(p), 2)) * step
        p = p[in_zones(p, job, .9 * free)]
        if len(p):
            d = tree.query(p, k=min(8, len(solid)))[0][:, -1]
            out.append(p[(d > free) & (d < (near or 1e9))])
    return np.concatenate(out) if out else np.zeros((0, 3))


# --- meshes ---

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


def shoot(scan, m, k, w, h):
    """What a camera sees of a mesh: depth along the view (0 = nothing), triangle, place in it, normal, direction."""
    import open3d as o3d
    r = scan.create_rays_pinhole(o3d.core.Tensor(np.array(k, float)), o3d.core.Tensor(np.array(m, float)), w, h)
    a, d = scan.cast_rays(r), r.numpy()[..., 3:]
    t = a['t_hit'].numpy()
    z = np.where(np.isfinite(t), t * (d @ np.asarray(m)[2, :3]), 0).astype(np.float32)
    return z, a['primitive_ids'].numpy().astype(np.int64), a['primitive_uvs'].numpy(), a['primitive_normals'].numpy(), d / np.linalg.norm(d, axis=-1, keepdims=True)


def grey_view(hit, wire=False):
    z, _, uv, n, d = hit
    a = np.where(z > 0, np.abs((n * d).sum(-1)) * 140 + 60 + 35 * np.abs(n[..., 0]), 0)
    a = np.repeat(a[..., None], 3, -1)
    if wire:
        a[(z > 0) & (np.minimum(np.minimum(uv[..., 0], uv[..., 1]), 1 - uv.sum(-1)) < .04)] *= .45
    a[z <= 0] = 40, 20, 90
    return a.clip(0, 255).astype(np.uint8)


def load_pieces(work):
    """The clean architecture: vertices, triangles, number of the object of every triangle."""
    with np.load(part(work, 'mesh', 'architecture.npz')) as z:
        return z['v'].astype(float), z['f'].astype(np.int64), z['own']


def blender_path():
    """Path of Blender, or None. The newest one on Windows."""
    mac = 'Blender.app/Contents/MacOS/Blender'
    found = sorted(glob(os.path.join(os.environ.get('ProgramFiles', 'C:/Program Files'), 'Blender Foundation', 'Blender *', 'blender.exe')), key=lambda p: [int(n) for n in os.path.basename(os.path.dirname(p)).split()[-1].split('.') if n.isdigit()])
    for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + mac, os.path.expanduser('~/Applications/' + mac), *found[::-1]):
        if p and os.path.exists(p):
            return p
    return None


def say(start, *what):
    print('%6.0f s ' % (time.time() - start), *what, flush=True)
