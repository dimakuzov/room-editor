"""Synthetic test of the matcher and height logic: random pose, noise, partial capture, furniture."""
import json, math, os, random, sys, time
from matcher import *
room = prepare_model(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '../demo_room/room.json'))))
R = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1); G = R.gauss
def capture(kind):
    walls, doors, windows, openings = [], [], [], []
    def wall(a, b, trim=True):
        ax = axis_of((a, b)); L = seg_len((a, b)); off = G(0, .025); ang = G(0, math.radians(.7))
        f0, f1 = (R.uniform(0, .35), R.uniform(.65, 1)) if trim and R.random() < .5 else (0, 1)
        pts = []
        for f in (f0, f1):
            p = [a[0]+(b[0]-a[0])*f+G(0, .03), a[1]+(b[1]-a[1])*f+G(0, .03)]; p[ax] = a[ax]+off+math.tan(ang)*(f-.5)*L; pts.append(tuple(p))
        walls.append(tuple(pts))
    names = ['door_side', 'bed_side', 'back', 'window_wall']
    keep = {'full': names, 'three': R.sample(names, 3), 'two': [R.choice(names[:2]), R.choice(names[2:])], 'noWindow': names,
            'noOpenings': names, 'furniture': names, 'doorCorner': ['door_side', 'back'], 'windowCorner': [R.choice(names[:2]), 'window_wall']}[kind]
    if 'door_side' in keep: wall((-2.10, -2.30), (-2.10, 2.25))
    if 'bed_side' in keep: wall((2.30, -2.30), (2.30, 2.25))
    if 'back' in keep:
        r = R.random()
        if r < .4: wall((-2.10, 2.25), (2.30, 2.25))
        elif r < .8: wall((-.40, 1.61), (2.30, 1.61), False); (R.random() < .6 and wall((-2.10, 2.25), (-.40, 2.25), False))
        else: wall((-2.10, 2.25), (-.40, 2.25), False)
    if 'window_wall' in keep:
        z = R.choice((-2.30, -2.55)); wall((-2.10, z), (2.30, z))
    if 'door_side' in keep and kind != 'noOpenings':
        o, s = G(0, .04), G(0, .04); d = ((-2.10+G(0, .02), .95+o-s), (-2.10+G(0, .02), 1.85+o+s))
        (openings if R.random() < .2 else doors).append(d)
    if 'window_wall' in keep and kind not in ('noWindow', 'noOpenings'):
        o, s = G(0, .05), G(0, .05); w = [(-1.00+o-s, z), (1.567+o+s, z)]
        if R.random() < .25: w[1] = (-1.00+R.uniform(.8, 1.6), z)
        windows.append(tuple(w))
    if kind == 'furniture':
        for _ in range(R.randint(1, 3)):   # fake walls: furniture fronts, corridor behind the open door
            x, z = R.uniform(-1.4, 1.6), R.uniform(-1.9, 1.7); L = R.uniform(.5, 2)
            walls.append(((x, z), (x+L, z)) if R.random() < .5 else ((x, z), (x, z+L)))
        if R.random() < .5: walls.append(((-3.0, 1.0), (-3.0, 3.5)))
    path = [(R.uniform(-1, 1.2), R.uniform(-1.6, 1.6)) for _ in range(12)]
    yaw, T = R.uniform(-math.pi, math.pi), (R.uniform(-3, 3), R.uniform(-3, 3))
    f = lambda p: (rot(p, yaw)[0]+T[0], rot(p, yaw)[1]+T[1])
    F = lambda l: [tuple(map(f, R.sample(s, 2))) for s in l]
    return dict(walls=F(walls), doors=F(doors), windows=F(windows), openings=F(openings), path=[f(p) for p in path]), yaw, T
n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
print('%-13s %8s %8s %8s %9s %9s %9s | reasons when not accepted' % ('case', 'accept', 'WRONG', 'top1 ok', 'med cm', 'p95 cm', 'p95 deg'))
for kind in ('full', 'three', 'two', 'doorCorner', 'windowCorner', 'noWindow', 'noOpenings', 'furniture'):
    acc = wrong = top = 0; E, Y, why = [], [], {}; t0 = time.time()
    for _ in range(n):
        meas, yaw, T = capture(kind); cs = solve(room, meas); f = failed_criteria(room, cs, True)
        ok = False
        if cs:
            c = rot(room['center'], yaw); e = math.hypot(c[0]+T[0]-cs[0]['center'][0], c[1]+T[1]-cs[0]['center'][1]); y = abs(wrap(yaw-cs[0]['yaw']))
            ok = e < .15 and y < math.radians(3)
        top += ok
        if not f:
            acc += 1; wrong += not ok; E.append(e*100); Y.append(math.degrees(y))
        for k in f: why[k] = why.get(k, 0)+1
    E.sort(); Y.sort(); q = lambda v, p: v[min(len(v)-1, int(p*len(v)))] if v else float('nan')
    print('%-13s %7.1f%% %7.1f%% %7.1f%% %9.1f %9.1f %9.2f | %s  (%.0f ms)' % (kind, 100*acc/n, 100*wrong/n, 100*top/n, q(E, .5), q(E, .95), q(Y, .95), why, 1000*(time.time()-t0)/n))
# --- simulated sweeps: walls grow while the phone turns around ---
def sweep(furniture):
    cam = (R.uniform(-.9, 1.1), R.uniform(-1.2, 1.2)); head, sign, speed = R.uniform(-math.pi, math.pi), R.choice((-1, 1)), math.radians(R.uniform(12, 25))
    yaw, T = R.uniform(-math.pi, math.pi), (R.uniform(-3, 3), R.uniform(-3, 3)); f = lambda p: (rot(p, yaw)[0]+T[0], rot(p, yaw)[1]+T[1])
    zw = R.choice((-2.30, -2.55, None)); real = [('walls', (-2.10, -2.30), (-2.10, 2.25)), ('walls', (2.30, -2.30), (2.30, 1.60)), ('walls', (-2.10, 2.25), (-.40, 2.25)), ('walls', (-.40, 1.61), (2.30, 1.61)),
        ('doors' if R.random() < .5 else 'openings', (-2.10, .95), (-2.10, 1.85)), ('windows', (-1.00, -2.52), (1.567, -2.52))]
    real += [('walls', (-2.10, zw), (2.30, zw))] if zw else [('walls', (-2.10, -2.30), (-1.00, -2.30)), ('walls', (-1.00, -2.55), (1.60, -2.55))]
    if furniture:
        for _ in range(R.randint(1, 3)):
            x, z, L = R.uniform(-1.4, 1.2), R.uniform(-1.9, 1.2), R.uniform(.5, 1.8); real.append(('walls', (x, z), (x+L, z)) if R.random() < .5 else ('walls', (x, z), (x, z+L)))
    seen = [None]*len(real); off = [G(0, .025) for _ in real]; tilt = [G(0, math.radians(1)) for _ in real]
    for t in range(1, 41):
        head += sign*speed; out = dict(walls=[], doors=[], windows=[], openings=[], path=[f(cam)])
        for i, (g, a, b) in enumerate(real):
            vis = [u/40 for u in range(41) if abs(wrap(math.atan2(a[1]+(b[1]-a[1])*u/40-cam[1], a[0]+(b[0]-a[0])*u/40-cam[0])-head)) < math.radians(30)]
            if vis: seen[i] = (min(vis+list(seen[i] or ())), max(vis+list(seen[i] or ())))
            if not seen[i] or (seen[i][1]-seen[i][0])*seg_len((a, b)) < .3 or (g != 'walls' and seen[i][1]-seen[i][0] < .5): continue
            ax = axis_of((a, b)); pts = []
            for u in seen[i]:
                p = [a[0]+(b[0]-a[0])*u+G(0, .015), a[1]+(b[1]-a[1])*u+G(0, .015)]; p[ax] = a[ax]+off[i]+G(0, .01)+math.tan(tilt[i])*(u-.5)*seg_len((a, b)); pts.append(f(tuple(p)))
            out[g].append(tuple(pts))
        yield t, out, yaw, T
print('%-20s %9s %9s %10s %11s %11s %11s %11s' % ('sweep', 'quick med', 'ready med', 'quick rate', 'WRONG quick', 'WRONG ready', 'corrections', 'quick p95cm'))
for furniture in (False, True):
    m = max(60, n//2); q, d, bad, badr, corr, E = [], [], 0, 0, 0, []
    for _ in range(m):
        P = Placement(room); first = None
        for t, meas, yaw, T in sweep(furniture):
            P.update(solve(room, meas), True, t)
            if P.placed and first is None:
                first = P.placed; c = rot(room['center'], yaw); e = math.hypot(c[0]+T[0]-first['center'][0], c[1]+T[1]-first['center'][1])
                wrong = e > .35 or abs(wrap(yaw-first['yaw'])) > math.radians(5); bad += wrong; q.append(t); E.append(100*e)
            if P.done_at: break
        corr += P.corrections
        if P.done_at:
            d.append(P.done_at); c = rot(room['center'], yaw); e = math.hypot(c[0]+T[0]-P.placed['center'][0], c[1]+T[1]-P.placed['center'][1]); badr += e > .15 or abs(wrap(yaw-P.placed['yaw'])) > math.radians(3)
    q.sort(); d.sort(); E.sort(); med = lambda v: v[len(v)//2] if v else float('nan')
    print('%-20s %7d s %7s s %9.1f%% %10.1f%% %10.1f%% %11d %11.1f' % ('furniture walls' if furniture else 'clean', med(q), med(d), 100*len(q)/m, 100*bad/m, 100*badr/m, corr, E[int(.95*len(E))]))
# --- height ---
H = room['height']; stats = {}
def hcase(name, make, expect):
    ok = bad = none = 0; reasons = {}
    for _ in range(1000):
        F0 = R.uniform(-1.8, -.8); N = lambda y, s=.02: F0+y+G(0, s)
        r = estimate_height(*make(N), H); reasons[r['reason']] = reasons.get(r['reason'], 0)+1
        if r['floor'] is None: none += 1
        elif abs(r['floor']-F0) < .1: ok += 1
        else: bad += 1
    print('height %-34s correct %5.1f%%  refused %5.1f%%  WRONG %4.1f%%  expected %s  %s' % (name, ok/10, none/10, bad/10, expect, reasons))
W = lambda N, y=0: [(N(y), 3.6), (N(y), 5), (N(y), 2)]
hcase('all cues', lambda N: (W(N), [(N(0, .01), 6), (N(.5), 3)], [(N(H), 10)]), 'floor')
hcase('bed taken as floor, walls fine', lambda N: (W(N), [(N(.5), 3)], [(N(H), 10)]), 'floor')
hcase('bed as floor, wall bottoms at bed', lambda N: (W(N, .5), [(N(.5), 3)], [(N(H), 10)]), 'refuse')
hcase('bed as floor, no ceiling', lambda N: (W(N, .5), [(N(.5), 3)], []), 'refuse')
hcase('wall bottoms behind furniture', lambda N: (W(N, .45), [(N(0, .01), 4)], [(N(H), 10)]), 'floor')
hcase('table, wall bottoms high', lambda N: (W(N, .75), [(N(.75), 1.2)], [(N(H), 10)]), 'refuse')
hcase('small mirror artefact below floor', lambda N: (W(N), [(N(0, .01), 6), (N(-.6), .7)], [(N(H), 10)]), 'floor')
hcase('wrong ceiling (wardrobe top 2.2)', lambda N: (W(N), [(N(0, .01), 6)], [(N(2.2), 1.5)]), 'refuse')
