"""How the app finds the room and its height, in Python (same names, same constants).
Offline replay of a log from the phone:  python3 matcher.py ../demo_room/room.json match_input.json
"""
import json, math, sys

# --- MatchConfig (the same as in the app) ---
C = dict(
    minWallLength=0.4, wallWeightCap=4.0, wallGate=0.35, wallSigma=0.10, overlapMargin=0.15, minOverlap=0.5,
    openingWeight=2.5, openingGate=0.60, openingSigma=0.20, openingWidthTol=0.25, angleTol=math.radians(12),
    unmatchedWall=-0.25, unmatchedOpening=-0.5, insideMargin=0.30, insideFraction=0.7,
    refineTop=40, refineIterations=8, huber=0.05,
    sameDistance=0.12, sameYaw=math.radians(10), nearDistance=0.5,
    minScore=0.55, marginFar=0.12, marginNear=0.05, maxResidual=0.10, minMatchedWall=0.8,
    stableSeconds=3.0, stableDistance=0.05, stableYaw=math.radians(1.5),
    quickSeconds=1.0, quickYaw=math.radians(3), quickDistance=0.30,
    heightTol=0.10, clusterTol=0.05, minWallBottomLength=0.8, minFloorArea=0.5, minFloorShare=0.15, minCeilingArea=0.5)

def rot(p, yaw):  # rotation about +Y applied to (x, z)
    c, s = math.cos(yaw), math.sin(yaw)
    return (p[0]*c + p[1]*s, -p[0]*s + p[1]*c)
def wrap(a): return math.atan2(math.sin(a), math.cos(a))
def seg_len(s): return math.hypot(s[1][0]-s[0][0], s[1][1]-s[0][1])
def mid(s): return ((s[0][0]+s[1][0])/2, (s[0][1]+s[1][1])/2)
def axis_of(s):
    """0: wall runs along z (constant x), 1: runs along x (constant z), None: oblique."""
    dx, dz = abs(s[1][0]-s[0][0]), abs(s[1][1]-s[0][1])
    a = math.atan2(min(dx, dz), max(dx, dz))
    if a > C['angleTol']: return None
    return 0 if dz > dx else 1

def dominant_angle(segs):
    """Wall direction modulo 90 deg: best supported wall angle, then weighted mean of its inliers."""
    items = [(math.atan2(-(b[1]-a[1]), b[0]-a[0]), min(seg_len((a, b)), C['wallWeightCap'])) for a, b in segs]
    if not items: return None
    diff = lambda a, b: math.atan2(math.sin(4*(a-b)), math.cos(4*(a-b)))/4
    best = max(items, key=lambda i: sum(w for t, w in items if abs(diff(t, i[0])) < math.radians(5)))
    inl = [(diff(t, best[0]), w) for t, w in items if abs(diff(t, best[0])) < math.radians(5)]
    return best[0] + sum(d*w for d, w in inl)/sum(w for _, w in inl)

def inside(p, poly, margin):
    n, ins, dmin = len(poly), False, 1e9
    for i in range(n):
        a, b = poly[i], poly[(i+1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0]-a[0])*(p[1]-a[1])/(b[1]-a[1])+a[0]: ins = not ins
        dx, dz = b[0]-a[0], b[1]-a[1]
        t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dz)/(dx*dx+dz*dz)))
        dmin = min(dmin, math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dz))
    return ins or dmin <= margin

def xform(s, d, t):  # segment in the rotated frame -> model frame
    return tuple((q[0]+t[0], q[1]+t[1]) for q in (rot(s[0], d), rot(s[1], d)))

def match(model, meas, d, t):
    """Assign measured elements to model elements. Returns score, assignments."""
    total = got = 0.0; ms = []
    for i, s0 in enumerate(meas['walls']):
        s = xform(s0, d, t); L = seg_len(s); w = min(L, C['wallWeightCap'])
        ax = axis_of(s); best = None
        for m in model['walls']:
            if ax is None or m['axis'] != ax: continue
            dist = mid(s)[ax]-m['c']
            if abs(dist) > C['wallGate']: continue
            lo, hi = sorted((s[0][1-ax], s[1][1-ax]))
            ov = max(0, min(hi, m['hi']+C['overlapMargin'])-max(lo, m['lo']-C['overlapMargin']))/max(L, 1e-6)
            ov = min(ov, 1)
            if ov < C['minOverlap']: continue
            q = ov*math.exp(-dist*dist/(2*C['wallSigma']**2))
            if best is None or q > best['q']:
                best = dict(kind='wall', i=i, id=m['id'], axis=ax, c=m['c'], q=q, w=w, res=dist, length=L)
        if ax is None and model['oblique']: continue
        total += w
        if best: got += w*best['q']; ms.append(best)
        else: got += w*C['unmatchedWall']
    for kind, group in (('door', 'doors'), ('window', 'windows'), ('opening', 'openings')):
        for i, s0 in enumerate(meas[group]):
            s = xform(s0, d, t); ax = axis_of(s); best = None; w = C['openingWeight']
            for m in model['windows' if kind == 'window' else 'doors']:
                if ax is None or m['axis'] != ax or abs(mid(s)[ax]-m['c']) > C['wallGate']: continue
                lo, hi = sorted((s[0][1-ax], s[1][1-ax]))
                L = max(hi-lo, 1e-6)
                along = (lo+hi)/2-(m['lo']+m['hi'])/2
                full = abs(L-(m['hi']-m['lo'])) <= C['openingWidthTol']
                # a partly captured window is accepted when it lies inside the model window
                e = along if full else max(0, m['lo']-lo, hi-m['hi'])
                if abs(e) > C['openingGate']: continue
                q = (1 if full else 0.6)*math.exp(-e*e/(2*C['openingSigma']**2))
                if best is None or q > best['q']:
                    best = dict(kind=kind, i=i, id=m['id'], axis=1-ax, c=(m['lo']+m['hi'])/2, q=q, w=w, res=along, length=L, full=full)
            if kind == 'opening' and not best: continue
            total += w
            if best: got += w*best['q']; ms.append(best)
            else: got += w*C['unmatchedOpening']
    return (got/total if total > 0 else 0), ms

def solve3(A, b):
    M = [A[i][:]+[b[i]] for i in range(3)]
    for c in range(3):
        p = max(range(c, 3), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-9: return None
        M[c], M[p] = M[p], M[c]
        for r in range(3):
            if r != c:
                f = M[r][c]/M[c][c]
                for k in range(c, 4): M[r][k] -= f*M[c][k]
    return [M[i][3]/M[i][i] for i in range(3)]

def refine(model, meas, t):
    """Least squares over yaw correction d and translation t using every matched element (Huber weights)."""
    d = 0.0
    for _ in range(C['refineIterations']):
        _, ms = match(model, meas, d, t)
        A = [[0.0]*3 for _ in range(3)]; b = [0.0]*3
        for m in ms:
            if m['kind'] != 'wall' and not m['full']: continue
            src = {'wall': 'walls', 'door': 'doors', 'window': 'windows', 'opening': 'openings'}[m['kind']]
            s = meas[src][m['i']]; ax = m['axis']
            pts = list(s) if m['kind'] == 'wall' else [mid(s)]
            w0 = m['w']/len(pts) if m['kind'] == 'wall' else 0.5
            for p in pts:
                q = rot(p, d); r = q[ax]+t[ax]-m['c']
                w = w0*(1 if abs(r) <= C['huber'] else C['huber']/abs(r))
                # derivative of rot(p, d): x' = z, z' = -x
                J = [q[1] if ax == 0 else -q[0], 1.0 if ax == 0 else 0.0, 1.0 if ax == 1 else 0.0]
                for i in range(3):
                    b[i] -= w*J[i]*r
                    for k in range(3): A[i][k] += w*J[i]*J[k]
        x = solve3(A, b)
        if x is None: break
        d += max(-0.1, min(0.1, x[0])); t = (t[0]+x[1], t[1]+x[2])
        if abs(x[0]) < 1e-5 and abs(x[1])+abs(x[2]) < 1e-4: break
    return d, t

def prepare_model(room):
    def el(e):
        a, b = e['a'], e['b']; ax = axis_of((a, b))
        if ax is None: return None
        return dict(id=e['id'], axis=ax, c=(a[ax]+b[ax])/2, lo=min(a[1-ax], b[1-ax]), hi=max(a[1-ax], b[1-ax]))
    m = {k: [x for x in map(el, room[k]) if x] for k in ('walls', 'doors', 'windows')}
    m['oblique'] = len(m['walls']) < len(room['walls'])     # oblique walls are not matched
    m['interior'] = room['interior']; m['height'] = room['height']
    xs, zs = [p[0] for p in m['interior']], [p[1] for p in m['interior']]
    m['center'] = ((min(xs)+max(xs))/2, (min(zs)+max(zs))/2)
    return m

def unique(v, tol=0.02):
    out = []
    for x in sorted(v):
        if not out or x-out[-1] > tol: out.append(x)
    return out

def solve(model, meas):
    """meas: walls/doors/windows/openings as ((x,z),(x,z)) in world metres, path: device (x,z) positions."""
    meas = dict(meas); meas['walls'] = [s for s in meas['walls'] if seg_len(s) >= C['minWallLength']]
    base = dominant_angle(meas['walls'])
    if base is None: return []
    out = []
    for k in range(4):
        yaw = wrap(base+k*math.pi/2)
        q = {g: [(rot(a, -yaw), rot(b, -yaw)) for a, b in meas[g]] for g in ('walls', 'doors', 'windows', 'openings')}
        path = [rot(p, -yaw) for p in meas['path']]
        T = ([], [])
        for s in q['walls']:
            ax = axis_of(s)
            if ax is None: continue
            T[ax].extend(m['c']-mid(s)[ax] for m in model['walls'] if m['axis'] == ax)
        for g, mg in (('doors', 'doors'), ('windows', 'windows'), ('openings', 'doors')):
            for s in q[g]:
                ax = axis_of(s)
                if ax is None: continue
                T[1-ax].extend((m['lo']+m['hi'])/2-mid(s)[1-ax] for m in model[mg] if m['axis'] == ax)
        raw = []
        for tx in unique(T[0]):
            for tz in unique(T[1]):
                if path and sum(inside((p[0]+tx, p[1]+tz), model['interior'], C['insideMargin']) for p in path) < C['insideFraction']*len(path): continue
                sc, _ = match(model, q, 0, (tx, tz)); raw.append((sc, tx, tz))
        raw.sort(key=lambda r: -r[0])
        for sc, tx, tz in raw[:C['refineTop']]:
            d, t = refine(model, q, (tx, tz)); sc, ms = match(model, q, d, t)
            y = wrap(yaw-d); T0 = rot(t, y); W = sum(m['w'] for m in ms)
            c = dict(yaw=y, tx=-T0[0], tz=-T0[1], score=sc, matches=ms,
                     residual=math.sqrt(sum(m['w']*m['res']**2 for m in ms if m.get('full', True))/max(1e-6, sum(m['w'] for m in ms if m.get('full', True)))) if W else 9.0)
            p = rot(model['center'], y); c['center'] = (p[0]+c['tx'], p[1]+c['tz'])
            out.append(c)
    out.sort(key=lambda c: -c['score'])
    res = []
    for c in out:
        if all(distance(c, r) > C['sameDistance'] or abs(wrap(c['yaw']-r['yaw'])) > C['sameYaw'] for r in res): res.append(c)
    return res[:12]

def distance(a, b): return math.hypot(a['center'][0]-b['center'][0], a['center'][1]-b['center'][1])

def failed_criteria(model, cands, height_ok):
    """Every stop criterion except stability, which needs history."""
    f = [] if height_ok else ['height']
    if not cands: return f+['noCandidates']
    b = cands[0]
    axes = {m['axis'] for m in b['matches'] if m['kind'] == 'wall' and m['length'] >= C['minMatchedWall']}
    if len(axes) < 2: f.append('twoWalls')
    if (model['doors'] or model['windows']) and not any(m['kind'] != 'wall' for m in b['matches']): f.append('opening')
    if b['score'] < C['minScore']: f.append('score')
    if b['residual'] > C['maxResidual']: f.append('residual')
    for s in cands[1:]:
        near = is_near(b, s); name = 'marginNear' if near else 'marginFar'
        if name not in f and b['score']-s['score'] < C[name]: f.append(name)
    return f

def is_near(a, b): return distance(a, b) < C['nearDistance'] and abs(wrap(a['yaw']-b['yaw'])) < C['sameYaw']

# --- Quick placement: rotation and place are unambiguous, only the last centimetres (marginNear) are open ---
def quick_failed(failed): return [f for f in failed if f != 'marginNear']

def choose(cands, placed):
    """Keeps the variant next to the shown pose while two near candidates score almost the same."""
    b = cands[0]
    if placed is None or not is_near(b, placed): return b
    pool = [c for c in cands if is_near(b, c) and b['score']-c['score'] < C['marginNear']]
    return min(pool, key=lambda c: distance(c, placed))

class Tracker:
    """True once the candidate stayed in place for the given time."""
    def __init__(self, seconds, dist, yaw): self.lim = (seconds, dist, yaw); self.ref = None; self.since = 0
    def reset(self): self.ref = None
    def update(self, c, t):
        s, d, y = self.lim
        if self.ref and distance(self.ref, c) <= d and abs(wrap(self.ref['yaw']-c['yaw'])) <= y: return t-self.since >= s
        self.ref, self.since = c, t
        return False

class Placement:
    """Mirror of the decision part of ARController.finishEvaluation."""
    def __init__(self, model):
        self.model = model
        self.quick = Tracker(C['quickSeconds'], C['quickDistance'], C['quickYaw'])
        self.full = Tracker(C['stableSeconds'], C['stableDistance'], C['stableYaw'])
        self.placed = None; self.quick_at = None; self.done_at = None; self.corrections = 0
    def update(self, cands, height_ok, t):
        failed = failed_criteria(self.model, cands, height_ok)
        if quick_failed(failed): self.quick.reset(); self.full.reset(); return
        c = choose(cands, self.placed); steady = self.quick.update(c, t)
        if self.placed is not None and is_near(c, self.placed): self.placed = c
        elif steady:
            self.corrections += self.placed is not None; self.placed = c
            if self.quick_at is None: self.quick_at = t
        if failed: self.full.reset()
        elif self.full.update(cands[0], t): self.placed = cands[0]; self.done_at = t

# --- HeightEstimator ---
def clusters(v):
    out = []  # (y, weight), lowest first
    for y, w in sorted(v):
        if out and y-out[-1][0] <= C['clusterTol']:
            Y, W = out[-1]; out[-1] = ((Y*W+y*w)/(W+w), W+w)
        else: out.append((y, w))
    return out

def estimate_height(wall_bottoms, floors, ceilings, H):
    """wall_bottoms: (y, length), floors/ceilings: (y, area). Returns dict with floor or None and a reason."""
    r = dict(a=None, b=None, c=None, floor=None)
    a = [c for c in clusters(wall_bottoms) if c[1] >= C['minWallBottomLength']]
    fc = clusters(floors); big = max([c[1] for c in fc], default=0)
    b = [c for c in fc if c[1] >= max(C['minFloorArea'], C['minFloorShare']*big)]
    c = [c for c in clusters(ceilings) if c[1] >= C['minCeilingArea']]
    r['a'] = a[0][0] if a else None; r['b'] = b[0][0] if b else None
    r['c'] = max(c, key=lambda k: k[1])[0] if c else None
    if r['c'] is None: r['reason'] = 'needCeiling'; return r
    if r['a'] is None and r['b'] is None: r['reason'] = 'needFloor'; return r
    e, tol = r['c']-H, C['heightTol']
    if min(x for x in (r['a'], r['b']) if x is not None) < e-tol: r['reason'] = 'lowerSurface'; return r
    okA = r['a'] is not None and abs(r['a']-e) <= tol; okB = r['b'] is not None and abs(r['b']-e) <= tol
    if okB: r['floor'] = r['b']; r['reason'] = 'all' if okA else 'plane+ceiling'
    elif okA: r['floor'] = r['a']; r['reason'] = 'walls+ceiling'
    else: r['reason'] = 'floorTooHigh'
    return r

if __name__ == '__main__':
    room = prepare_model(json.load(open(sys.argv[1]))); inp = json.load(open(sys.argv[2]))
    h = estimate_height([(w['y'], w['weight']) for w in inp['wallBottoms']], [(w['y'], w['weight']) for w in inp['floors']],
                        [(w['y'], w['weight']) for w in inp['ceilings']], room['height'])
    print('HEIGHT', h)
    P = lambda p: (p['x'], p['z'])
    cs = solve(room, {g: [(P(s['a']), P(s['b'])) for s in inp[g]] for g in ('walls', 'doors', 'windows', 'openings')} | {'path': [P(p) for p in inp['path']]})
    for c in cs:
        print('score %.3f rms %.3f yaw %.2f deg x %.3f z %.3f' % (c['score'], c['residual'], math.degrees(c['yaw']), c['tx'], c['tz']),
              ['%s%d->%s %+.3f' % (m['kind'], m['i'], m['id'], m['res']) for m in c['matches']])
    print('FAILED CRITERIA', failed_criteria(room, cs, h['floor'] is not None))
