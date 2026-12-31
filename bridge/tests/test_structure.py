"""Changing walls and openings, pictures of the camera with a command, and the events for the chat. python3 bridge/tests/test_structure.py"""
import base64, copy, json, logging, math, os, random, shutil, struct, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [os.path.dirname(HERE), HERE]
from test_bridge import DATA, ROOM, VIEW, Base, bed, shelf
from test_plan import BAY, ELL, shape
from test_rooms import small
import bridge, events, frames, geometry, objects, plan, rooms, structure

OPEN = lambda kind, wall, u0, u1, low, high: dict(kind=kind, wall=wall, along=[u0, u1], bottom=low, top=high)
NICHE = shape('niche', [(-2, -1.5), (.5, -1.5), (.5, -1.75), (1.5, -1.75), (1.5, -1.5), (2, -1.5), (2, 1.5), (-2, 1.5)])


SMALL = rooms.clean(small())


def outline(d): return [list(p) for p in structure.describe(d)['outline']]
def holes(d): return {o[5]: (w.id, round(o[1], 3), round(o[2], 3), o[3], o[4]) for w in geometry.Room(d).mountable for o in w.openings}


class EditTest(unittest.TestCase):
    """structure.edit(): from what the assistant writes to the data of the whole room."""
    def edit(self, change, d=None, camera=None):
        d = d or small(); before = copy.deepcopy(d); new, e = structure.edit(d, change, camera); self.assertEqual(e, []); self.assertEqual(d, before); self.assertEqual(rooms.room_errors(new), []); self.whole(new); return new
    def refused(self, change, d=None, text=''):
        new, e = structure.edit(d or small(), change); self.assertIsNone(new); self.assertTrue(e); self.assertIn(text, ' | '.join(e)); return e
    def whole(self, d):
        """Closed, every edge has exactly one piece of wall that looks inwards, floor and ceiling fit."""
        self.assertEqual(d['interior'], d['floor']); self.assertEqual(d['interior'], d['free']); edges = list(zip(d['interior'], d['interior'][1:] + d['interior'][:1])); room = geometry.Room(d)
        pieces = [(p['a'], p['b']) for s in d['surfaces'] if not s['id'].startswith('partition') for p in [s] + s.get('with', [])]; self.assertEqual(sorted(pieces), sorted(edges))
        for w in room.mountable:
            m = w.point(w.length / 2, 0); self.assertTrue(geometry.inside(d['interior'], m[0] + .05 * w.normal[0], m[2] + .05 * w.normal[1], .001), w.id)
    def test_same_room(self):
        for d in (small(), ELL, BAY, NICHE):
            r = structure.describe(d); n = self.edit(dict(outline=r['outline']), d); [self.assertAlmostEqual(x, y, delta=.0015) for i, o in holes(d).items() for x, y in zip(holes(n)[i][1:], o[1:])]; self.assertEqual({i: o[0] for i, o in holes(n).items()}, {i: o[0] for i, o in holes(d).items()}); self.assertEqual(sorted(n['interior']), sorted([round(v, 3) for v in p] for p in d['interior']))
            self.assertEqual({w['id'] for w in n['surfaces']}, {w['id'] for w in d['surfaces']}); self.assertEqual({w['id']: w.get('color') for w in n['surfaces']}, {w['id']: w.get('color') for w in d['surfaces']})
    def test_openings(self):
        n = self.edit(dict(openings={'door-2': OPEN('door', 'wall-3', 1, 1.9, 0, 2.05), 'window-1': OPEN('window', 'wall-2', .5, 2.5, .8, 2.2), 'p': OPEN('passage', 'wall-4', .2, 1.4, 0, 2.3)}))
        self.assertEqual(holes(n), {'door-1': ('wall-1', 1, 1.9, 0, 2.05), 'door-2': ('wall-3', 1, 1.9, 0, 2.05), 'window-1': ('wall-2', .5, 2.5, .8, 2.2), 'p': ('wall-4', .2, 1.4, 0, 2.3)}); self.assertEqual([x['id'] for x in n['doors'] if x.get('open')], ['p'])
        n = self.edit(dict(openings={'door-1': None, 'window-1': None})); self.assertEqual((n['doors'], n['windows']), ([], []))
        self.assertEqual(holes(self.edit(dict(openings={'window-1': OPEN('window', 'wall-3', 0, 4, 0, 2.5)})))['window-1'], ('wall-3', 0, 4, 0, 2.5))                 # as big as the wall
        for x, text in ((OPEN('door', 'wall-3', 3.5, 4.4, 0, 2), 'the wall is 0..4.00'), (OPEN('door', 'wall-9', 0, 1, 0, 2), 'must be one of'), (OPEN('door', 'wall-1', 1.5, 2.4, 0, 2), 'overlap'), (OPEN('door', 'wall-3', 1, 2, 0, 2.7), 'the ceiling is at'),
                        (OPEN('gate', 'wall-3', 1, 2, 0, 2), 'kind must be'), (OPEN('door', 'wall-3', 1, 1.1, 0, 2), 'smaller than'), (dict(kind='door', wall='wall-3'), 'needs exactly'), (dict(OPEN('door', 'wall-3', 1, 2, 0, 2), x=1), 'needs exactly'), (dict(kind='door', wall='wall-3', box=[1, 1, 9, 9]), 'no picture'), (5, 'must be an object')): self.refused(dict(openings=dict(d=x)), text=text)
        self.refused(dict(openings=dict(nothing=None)), text='no opening "nothing"')
    def test_moved_wall(self):
        n = self.edit(dict(move={'wall-2': .5})); r = geometry.Room(n); self.assertAlmostEqual(r.walls['wall-1'].length, 4.5); self.assertAlmostEqual(rooms.area(n['floor']), 13.5)
        self.assertEqual(holes(n)['door-1'], holes(small())['door-1']); w = r.walls['wall-2']; self.assertEqual((w.a[0], w.b[0]), (2.5, 2.5)); self.assertEqual(holes(n)['window-1'][1:3], holes(small())['window-1'][1:3])          # the window has moved with its wall
        n = self.edit(dict(move={'wall-1': .5, 'wall-4': -.4})); self.assertAlmostEqual(rooms.area(n['floor']), 3.6 * 3.5); self.assertAlmostEqual(holes(n)['door-1'][1], .6)      # the door stays where it was in the room
        self.refused(dict(move={'wall-4': -1.2}), text='"door-1" does not fit on "wall-1"'); self.edit(dict(move={'wall-4': -1.2}, openings={'door-1': None})); self.refused(dict(move={'wall-2': -5}), text='leaves nothing of'); self.refused(dict(move={'wall-7': 1}), text='must be one of')
        n = self.edit(dict(move={'wall-2': .4}), BAY); self.assertEqual(len(n['interior']), 5); self.assertEqual(holes(n)['window-1'][3:], (.8, 2.2))                        # a slanted one: the neighbours become longer
    def test_moved_wall_in_line_gets_a_step(self):
        d = self.edit(dict(outline=[[-2, -1.5, 'wall-1'], [1, -1.5, 'wall-5'], [2, -1.5, 'wall-2'], [2, 1.5, 'wall-3'], [-2, 1.5, 'wall-4']])); n = self.edit(dict(move={'wall-5': .3}), d); self.assertAlmostEqual(rooms.area(n['floor']), 12.3); self.assertEqual(len(n['interior']), 6)
        s = next(s for s in n['surfaces'] if s['id'] == 'wall-5'); self.assertEqual(len(s['with']), 1); self.assertAlmostEqual(geometry.Room(n).walls['wall-5'].length, 1); n = self.edit(dict(move={'wall-1': -.3}), d); self.assertAlmostEqual(rooms.area(n['floor']), 11.1)
    def test_niche(self):
        r = structure.read(NICHE); self.assertEqual(len(r['outline']), 8); n = self.edit(dict(move={r['outline'][2][2]: .2}), NICHE); self.assertAlmostEqual(rooms.area(n['floor']), rooms.area(NICHE['floor']) + .2)
        n = self.edit(dict(outline=[[-2, -1.5, 'wall-1'], [0, -1.5, 'niche'], [0, -1.8, 'niche'], [1.2, -1.8, 'niche'], [1.2, -1.5, 'wall-1b'], [2, -1.5, 'wall-2'], [2, 1.5, 'wall-3'], [-2, 1.5, 'wall-4']], openings={'door-1': None}))
        s = next(s for s in n['surfaces'] if s['id'] == 'niche'); self.assertEqual((s['a'], len(s['with'])), ([0, -1.8], 2)); self.assertEqual(s['color'], '#E0DCD0'); self.assertIn('niche-strip0', [w['id'] for w in n['walls']])
        n = self.edit(dict(outline=[[-2, -1.5, 'a'], [2, -1.5, 'wall-2'], [2, 1.5, 'wall-3'], [-2, 1.5, 'wall-4']])); self.assertEqual(holes(n)['door-1'][0], 'a')           # another id in the same place takes the door over
    def test_outline_the_other_way_round(self):
        n = self.edit(dict(outline=[[-2, -1.5, 'wall-4'], [-2, 1.5, 'wall-3'], [2, 1.5, 'wall-2'], [2, -1.5, 'wall-1']])); self.assertEqual(holes(n), holes(small()))
    def test_broken_outlines(self):
        c = outline(small())
        for o, text in ((c[:2], '3..60 corners'), ([[-2, -1.5, 'a'], [2, 1.5, 'b'], [2, -1.5, 'c'], [-2, 1.5, 'd']], 'crosses itself'), (c + [[-2, 1.5, 'x']], 'the same place'), ([c[0], c[1], [2, -3, 'x'], *c[2:]], 'turns back'), ([c[0], c[1], c[2], [0, -1.5, 'x'], c[3]], 'two parts'),
                        ([[0, 0, 'a'], [1, 0, 'b'], [1, 1, 'c'], [0, 1, 'd']], 'an area of only'), ([c[0], c[1], [2, 0, 'wall-1'], c[2], c[3]], 'used for two walls'), ([[p[0], p[1], 'floor'] for p in c], '3..60 corners'), ([['x', 0, 'a']] + c, '3..60 corners')): self.refused(dict(outline=o), text=text)
        self.refused(dict(outline=[[-2, -1.5, 'n1'], [2, -1.5, 'n2'], [2, 0, 'n3'], [-2, 0, 'n4']], openings={}), text='"window-1"'); self.refused(dict(outline=[[-5, 5, 'n1'], [5, 5, 'n2'], [5, 9, 'n3'], [-5, 9, 'n4']]), text='which is gone')
        for x, text in (([], 'must be an object'), ({}, 'empty'), (dict(walls=1), 'unknown key'), (dict(move=[]), 'must be an object'), (dict(move={'wall-1': 'x'}), 'a distance'), (dict(height=9), '1.9..6'), (dict(move={'wall-1': float('nan')}), 'a distance')): self.refused(x, text=text)
    def test_height_and_partitions(self):
        n = self.edit(dict(height=2.8)); self.assertEqual(geometry.Room(n).walls['wall-1'].top, 2.8); self.refused(dict(height=2.0), text='the ceiling is at 2.00')
        n = self.edit(dict(partitions={'partition-1': dict(a=[0, -1.5], b=[0, .3])})); r = geometry.Room(n); a, b = r.walls['partition-1a'], r.walls['partition-1b']; self.assertAlmostEqual(a.normal[0], -b.normal[0]); self.assertEqual(structure.describe(n)['partitions'], {'partition-1': dict(a=[0, -1.5], b=[0, .3])})
        self.refused(dict(openings=dict(d=OPEN('door', 'partition-1a', .2, 1, 0, 2))), n, 'gap between two partitions'); self.assertEqual(self.edit(dict(partitions={'partition-1': None}), n)['surfaces'], self.edit(dict(outline=outline(small())))['surfaces']); self.refused(dict(partitions={'partition-9': None}), text='no "partition-9"')
        self.refused(dict(partitions={'partition-1': dict(a=[0, 0], b=[9, 0])}), text='not inside'); self.refused(dict(partitions={'x': None}), text='must look like'); self.refused(dict(partitions={'partition-1': dict(a=[0, 0], b=[.1, 0])}), text='shorter')
    def test_room_modelled_by_hand(self):
        self.assertNotIn('outline', structure.describe(DATA)); self.assertIn('modelled by hand', structure.text(DATA))
        for k in (dict(move={'back': .1}), dict(height=2.7), dict(outline=outline(small()))): self.refused(k, DATA, 'modelled by hand')
        n, e = structure.edit(DATA, dict(openings=dict(door2=OPEN('door', 'bed_side', .5, 1.4, 0, 2.05)))); self.assertEqual(e, []); self.assertNotIn('modelFile', n); self.assertEqual([x['id'] for x in n['doors']], ['door', 'door2']); self.assertEqual(n['walls'], DATA['walls']); self.assertEqual(n['fixtures'], DATA['fixtures'])
    def test_random(self):
        """Whatever is accepted is a whole room again and can be changed further; the plan can be drawn."""
        r, good = random.Random(5), 0
        for i in range(400):
            d = copy.deepcopy(r.choice([small(), ELL, BAY, NICHE]))
            for _ in range(3):
                walls = [w for w, _ in structure.runs(structure.read(d)['outline'])]; k = r.random()
                c = dict(move={r.choice(walls): round(r.uniform(-1.2, 1.2), 2) or .1}) if k < .6 else dict(openings={'n%d' % i: OPEN(r.choice(structure.KINDS), r.choice(walls), (u := r.uniform(0, 2)), u + r.uniform(.3, 1.5), 0, 2)}) if k < .9 else dict(height=round(r.uniform(2.2, 3.2), 2))
                n, e = structure.edit(d, c)
                if n is None: self.assertTrue(e); continue
                good += 1; self.assertEqual(rooms.room_errors(n), [], c); self.whole(n); self.assertEqual(structure.read(n)['outline'] is None, False); d = n
        self.assertGreater(good, 500)


class StoreTest(Base):
    """What happens to everything that hangs, stands and is drawn in the room."""
    def setUp(self):
        super().setUp(); self.pair(); self.upload(small(), title='Den'); self.d = self.b.spaces['den']; self.st = self.d.store
        style = dict(profile='flat', height=.1, depth=.05, color='#FFFFFF')
        ok = dict(upsert=[dict(bed(x=.9, z=.4, yaw=0), id='bed'), dict(shelf(), id='shelf', anchor=dict(to='wall', wall='wall-3', along=2, height=1.4)), dict(shelf(), id='far', anchor=dict(to='wall', wall='wall-4', along=1.5, height=1.4))], surfaces={'wall-1': dict(pattern='paint', color='#112233'), 'wall-2': dict(pattern='brick', color='#885544')},
                  cornice={w: style for w in ('wall-1', 'wall-2', 'wall-3', 'wall-4')}, doors={'door-1': dict(style='panelled', color='#553311')}); c, e = self.st.check(ok); self.assertEqual(e, []); self.st.apply(c, {}, dict(source='voice', text='start'))
    def do(self, **c):
        c, e = self.st.check(c); self.assertEqual(e, []); self.st.apply(c, {}, dict(source='voice', text='x')); self.valid(); return self.st
    def valid(self):
        """Loading checks everything against the room; nothing may be dropped."""
        s = objects.Store(self.st.path, geometry.Room(self.d.scanned)); self.assertEqual(s.dropped, []); self.assertEqual(s.room.data, self.st.room.data); self.assertEqual({k: v for k, (_, v) in s.items.items() if v}, {k: v for k, (_, v) in self.st.items.items() if v})
    def test_things_go_along(self):
        place = lambda i: geometry.object_frame(self.d.room, self.st.objects[i]['anchor'])[0]; a, b, f = place('shelf'), place('bed'), place('far'); faces = json.dumps(self.st._all('trim'))
        self.do(room=dict(move={'wall-3': .5, 'wall-4': .3})); p = place('shelf'); self.assertAlmostEqual(p[2], a[2] + .5); self.assertAlmostEqual(p[0], a[0]); self.assertAlmostEqual(place('far')[0], f[0] - .3); self.assertEqual(place('bed'), b)            # hanging things move with the wall, standing ones stay
        self.assertNotEqual(json.dumps(self.st._all('trim')), faces); quads = self.st._all('trim')['wall-3']['faces'][0]['quads']; self.assertAlmostEqual(max(q[2] for q in quads), 2.0)       # the cornice is drawn at the new place
        before = dict(self.st.items); old = place('bed'); self.do(room=dict(move={'wall-2': -.5})); self.assertLess(place('bed')[0], old[0])                    # pushed away
        done, e = self.st.undo(); self.assertIsNone(e); self.valid(); self.assertEqual(place('bed'), old); self.assertEqual({k: v for k, (_, v) in self.st.items.items()}, {k: v for k, (_, v) in before.items()})
        done, e = self.st.undo(); self.assertIsNone(e); self.valid(); self.assertIs(self.st.room, self.st.scanned); self.assertEqual(place('shelf'), a); self.assertEqual(json.dumps(self.st._all('trim')), faces); self.assertIsNone(self.st.undo()[1]); self.assertEqual(self.st.objects, {})
    def test_refused(self):
        e = lambda **c: ' | '.join(self.st.check(c)[1]); rev = self.st.rev
        self.assertIn('"shelf"', e(room=dict(openings={'door-2': OPEN('door', 'wall-3', .3, 3.7, 0, 2.05)}))); self.assertIn('"bed" does not fit', e(room=dict(move={'wall-2': -1.9, 'wall-3': -.2}, openings={'window-1': None})))
        self.assertIn('which is gone', e(room=dict(outline=[[-2, -1.5, 'wall-1'], [2, -1.5, 'wall-2'], [2, 1, 'wall-5'], [-2, 1, 'wall-4']]))); self.assertIn('spans', e(room=dict(move={'wall-3': .1}), upsert=[dict(shelf(), id='s2', anchor=dict(to='wall', wall='wall-3', along=.1, height=1))]))
        self.assertIn('already as it was scanned', e(room='scanned')); self.assertIn('must be an object, or "scanned"', e(room='old')); self.assertIn('not possible here', e(look=True)); self.assertEqual(self.st.rev, rev)
        self.do(room=dict(openings={'door-2': OPEN('door', 'wall-3', .3, 3.7, 0, 2.05)}), remove=['shelf'])                                       # both in one change
    def test_new_and_removed_walls(self):
        self.do(room=dict(outline=[[-2, -1.5, 'wall-1'], [2, -1.5, 'wall-2'], [2, 1.5, 'wall-5'], [0, 1.5, 'wall-3'], [-2, 1.5, 'wall-4']]))
        s = self.st; self.assertEqual(s.objects['shelf']['anchor']['wall'] in ('wall-3', 'wall-5'), True); self.assertEqual(s.surfaces['wall-5'], s.surfaces['wall-2']); self.assertIn('wall-5', s.trims)
        self.do(room=dict(outline=[[-2, -1.5, 'wall-1'], [2, -1.5, 'wall-2'], [2, 1.5, 'wall-3'], [-2, 1.5, 'wall-4']])); self.assertNotIn('wall-5', s.surfaces); self.assertNotIn('wall-5', s.trims)
        self.do(room=dict(openings={'door-1': None})); self.assertEqual(s.doors, {}); s.undo(); self.assertEqual(list(s.doors), ['door-1']); self.valid()
        self.do(room=dict(openings={'door-1': OPEN('door', 'wall-1', 2, 2.8, 0, 2.1)})); d = s._all('door')['door-1']; self.assertAlmostEqual(d['anchor']['along'], 2.4)       # the look of the door follows
    def test_scanned_again(self):
        self.do(room=dict(move={'wall-3': .5})); self.do(room='scanned'); self.assertIs(self.st.room, self.st.scanned); self.assertAlmostEqual(self.st.objects['shelf']['anchor']['along'], 2); s, e = self.st.undo(); self.assertIsNone(e); self.assertAlmostEqual(self.d.data['interior'][2][1], 2.0); self.valid()
    def test_undo_after_moving_by_hand(self):
        self.do(room=dict(move={'wall-3': .5})); self.assertIsNone(self.st.move('shelf', dict(along=1.2, height=1.2))); s, e = self.st.undo(); self.assertIsNone(e); self.assertEqual(self.st.objects['shelf']['anchor']['along'], 1.2); self.valid()
        self.do(room=dict(move={'wall-3': .5})); self.st.apply(dict(upsert=[dict(bed(x=-1, z=.9, yaw=0), id='b2')]), {}); s, e = self.st.undo(); self.assertIsNone(e); self.assertLess(self.st.objects['b2']['anchor']['z'], .9); self.valid()
    def test_phone_gets_it(self):
        ask = lambda rev=0, epoch='': self.post('/sync', dict(room='den', version='abcdef01', epoch=epoch, since=rev, history=0))[1]
        d = ask(); self.assertEqual(d['geometry'], dict(room=None)); self.assertIsNone(ask(d['rev'], d['epoch'])['geometry']); self.assertTrue(d['eyes'])
        self.do(room=dict(move={'wall-3': .5})); n = ask(d['rev'], d['epoch']); self.assertEqual(n['geometry']['room'], self.d.data); self.assertEqual([o['id'] for o in n['objects']], ['far']);          # its wall begins at another corner now
        self.assertFalse(n['full']); json.dumps(n)
        self.assertIsNone(ask(n['rev'], n['epoch'])['geometry']); self.st.undo(); self.assertEqual(ask(n['rev'], n['epoch'])['geometry'], dict(room=None))
    def test_restart_and_other_computer(self):
        self.do(room=dict(move={'wall-3': .5})); data, content = self.d.data, dict(geometry=self.d.data, upsert=list(self.st.objects.values()), surfaces=self.st.surfaces); self.start(); self.assertEqual(self.b.spaces['den'].data, data); self.assertEqual(self.b.spaces['den'].scanned, SMALL)
        self.b.auth.started -= 10; self.upload(small(), title='Den'); self.assertEqual(self.b.spaces['den'].data, data)                                # sent again by the phone, for example after an update of the app
        other = rooms.clean(small(height=2.6)); self.upload(other, title='Den'); self.assertEqual(self.b.spaces['den'].data, other)                                  # really another scan
        shutil.rmtree(self.b.spaces['den'].path); self.b.spaces.clear(); self.assertEqual(self.upload(small(), title='Den', content=content), (200, dict(refused=[]))); self.assertEqual(self.b.spaces['den'].data, data); self.assertEqual(len(self.b.spaces['den'].store.objects), 3)
        shutil.rmtree(self.b.spaces['den'].path); self.b.spaces.clear(); r = self.upload(small(), title='Den', content=dict(geometry=dict(data, name='x')))[1]; self.assertEqual(r, dict(refused=['it is another room'])); self.assertEqual(self.b.spaces['den'].data, SMALL)
    def test_damaged_file(self):
        self.do(room=dict(move={'wall-3': .5})); f = self.st.path
        with open(f) as g: d = json.load(g)
        d['items']['room:geometry'][1]['interior'] = []
        with open(f, 'w') as g: json.dump(d, g)
        self.start(); s = self.b.spaces['den']; self.assertEqual(s.data, SMALL); self.assertTrue(s.store.dropped)
    def test_drawings(self):
        self.do(room=dict(move={'wall-3': .5}, openings={'window-2': OPEN('window', 'wall-3', 3, 3.8, .9, 2)}, partitions={'partition-1': dict(a=[-.6, 1], b=[-.6, 2])})); d = plan.Drawing('x', self.d.room, list(self.st.objects.values()), self.st.trims, self.st.doors, ''); self.assertTrue(d.make().startswith(b'%PDF'))


def jpeg(w, h): return b'\xff\xd8\xff\xe0\x00\x04ab' + b'\xff\xc0\x00\x0b\x08' + struct.pack('>HH', h, w) + b'\x01\x01\x11\x00' + b'\0' * 40
def looking(position, target, w=1440, h=1920, f=1400, **more):
    """A picture of a phone that is held upright."""
    d = [b - a for a, b in zip(position, target)]; n = math.sqrt(sum(v * v for v in d)); fw = [v / n for v in d]; r = [-fw[2], 0, fw[0]]; n = math.hypot(*r); r = [v / n for v in r]; up = [r[1] * fw[2] - r[2] * fw[1], r[2] * fw[0] - r[0] * fw[2], r[0] * fw[1] - r[1] * fw[0]]
    return dict(dict(width=w, height=h, fx=f, fy=f, cx=w / 2, cy=h / 2, position=position, right=r, up=up, forward=fw, jpeg=base64.b64encode(jpeg(w, h)).decode()), **more)


class FrameTest(Base):
    def setUp(self): super().setUp(); self.pair(); self.upload(small(), title='Den'); self.d = self.b.spaces['den']; self.view = dict(position=[0, 1.5, -.9], direction=[0, 0, 1])
    def ask(self, text='Look', frame=None, **k): return self.post('/command', dict(dict(room='den', id='c%d' % time.time_ns(), text=text, view=self.view, eyes=True, assistant='Claude'), **(dict(frame=frame) if frame else {}), **k))
    def box(self, c, w, u0, u1, low, high):
        q = [c.project(w.point(u, y)) for u, y in ((u0, (low + high) / 2), (u1, (low + high) / 2), ((u0 + u1) / 2, low), ((u0 + u1) / 2, high))]; x = [q[0][0], q[1][0]]; return [round(1000 * v) for v in (min(x), q[3][1], max(x), q[2][1])]
    def test_box_becomes_metres(self):
        c = frames.parse(looking([-.5, 1.5, -1], [.3, 1.2, 1.5])).camera; w = self.d.room.walls['wall-3']; b = self.box(c, w, 1.2, 2.1, 0, 2.05)
        n, e = structure.edit(small(), dict(openings=dict(door=dict(kind='door', wall='wall-3', box=b))), c); self.assertEqual(e, []); found = holes(n)['door']
        for x, y in zip(found[1:], (1.2, 2.1, 0, 2.05)): self.assertAlmostEqual(x, y, delta=.02)
        self.assertEqual(found[3], 0); self.assertIn('does not lie on', structure.edit(small(), dict(openings=dict(door=dict(kind='door', wall='wall-1', box=b))), c)[1][0]); self.assertIn('must be [left', structure.edit(small(), dict(openings=dict(door=dict(kind='door', wall='wall-3', box=[5, 5, 5, 9]))), c)[1][0])
        n, e = structure.edit(small(), dict(move={'wall-3': .5}, openings=dict(door=dict(kind='window', wall='wall-3', box=b))), c); self.assertEqual(e, []); self.assertGreater(holes(n)['door'][2] - holes(n)['door'][1], .95)       # measured on the wall at its new place
    def test_description(self):
        self.d.store.apply(dict(upsert=[dict(bed(x=0, z=.4, yaw=0), id='bed')]), {}); f = frames.parse(looking([0, 1.5, 1.2], [-.5, 1.1, -1.5])); t, n = frames.describe(self.d.room, list(self.d.store.objects.values()), f); print('\n' + t)
        self.assertIn('- wall-1: along', t); self.assertNotIn('- wall-3', t); self.assertIn('door "door-1" of the model: box', t); self.assertIn('"bed" box', t); self.assertEqual(n['objects'], 1); self.assertIn('field of view 54.4 degrees across and 68.9 upright, picture 1440 x 1920', t); self.assertNotIn('outside of the MODEL', t); self.assertIn('outside of the MODEL', frames.describe(self.d.room, [], frames.parse(looking([0, 1.5, 9], [0, 1.1, -1.5])))[0])
    def test_with_the_command(self):
        self.script([dict(write=dict(room=dict(openings={'door-2': dict(kind='door', wall='wall-3', box=self.box(frames.parse(looking([0, 1.5, -.9], [0, 1.2, 1.5])).camera, self.d.room.walls['wall-3'], 1.5, 2.4, 0, 2))})), text='Added the door.'), dict(text='ok')])
        with self.assertLogs('bridge', 'INFO') as l: self.assertEqual(self.ask('There is a door', looking([0, 1.5, -.9], [0, 1.2, 1.5]))[0], 202); self.b.worker.join(20)
        self.assertEqual(self.d.history[-1]['state'], 'done', self.d.history[-1]); self.assertIn('door-2', holes(self.d.data)); c, = self.calls(); self.assertEqual(c['photos'], ['photo_01.jpg']); self.assertIn('--no-session-persistence', c['args']); self.assertNotIn('--resume', c['args']); self.assertIn('Read tool', c['prompt']); self.assertIn('- wall-3: along', c['prompt'])
        self.assertEqual([n for n in os.listdir(self.b.workdir) if n.startswith('photo')], []); self.assertIsNone(self.d.session); text = '\n'.join(l.output); self.assertIn('FRAME goes to Claude of Anthropic: the picture of the camera, ', text); self.assertNotIn(base64.b64encode(jpeg(1440, 1920)).decode()[:60], text); self.assertIn('ROOM CHANGED', text); self.assertIn('door-2 added', text)
        self.ask('Nice'); self.b.worker.join(20); c = self.calls()[1]; self.assertEqual(c['photos'], []); self.assertNotIn('--no-session-persistence', c['args']); self.assertIn('There is a door', c['prompt'])      # the next run knows what was done without the picture
    def wait(self):
        for _ in range(100):
            e = self.d.history[-1]
            if e.get('wants'): return e
            time.sleep(.05)
        self.fail('nobody asks for a picture')
    def test_the_assistant_asks(self):
        self.script([dict(write=dict(look=True), text='Смотрю.'), dict(write=dict(room=dict(move={'wall-3': .2})), text='Стена сдвинута.')]); self.ask('Посмотри, что тут'); e = self.wait(); self.assertEqual((e['wants'], e['state']), ('frame', 'busy')); sent = self.post('/sync', dict(room='den', version='abcdef01', epoch='', since=0, history=0))[1]; self.assertEqual(sent['history'][-1]['wants'], 'frame')
        self.assertEqual(self.post('/frame', dict(room='den', id='x', assistant='Claude', frame=looking([0, 1.5, -.9], [0, 1.2, 1.5])))[0], 409); self.assertEqual(self.post('/frame', dict(room='den', id=e['id'], assistant='ChatGPT', frame=looking([0, 1.5, -.9], [0, 1.2, 1.5])))[0], 400)       # agreed for another assistant
        self.assertEqual(self.post('/frame', dict(room='den', id=e['id'], assistant='Claude', frame=looking([0, 1.5, -.9], [0, 1.2, 1.5])))[0], 200); self.b.worker.join(20); e = self.d.history[-1]; self.assertEqual((e['state'], e['reply'], e.get('wants'), e['frame']), ('done', 'Стена сдвинута.', None, True)); a, b = self.calls()
        self.assertIn('{"look": true}', a['prompt']); self.assertEqual((a['photos'], len(b['photos'])), ([], 1)); self.assertNotIn('you can ask for one', b['prompt']); self.assertEqual(self.d.session, 'session-0'); self.assertAlmostEqual(self.d.data['interior'][2][1], 1.7)
        self.assertEqual(self.post('/frame', dict(room='den', id=e['id'], assistant='Claude'))[0], 409)
    def test_no_picture(self):
        self.script([dict(write=dict(look=True)), dict(text='Tell me where it is.')] * 2); self.ask(); e = self.wait(); self.post('/frame', dict(room='den', id=e['id'], refused=True)); self.b.worker.join(20); self.assertIn('does not allow', self.calls()[1]['prompt']); self.assertEqual(self.d.history[-1]['state'], 'done')
        keep = bridge.LOOK_WAIT; self.addCleanup(setattr, bridge, 'LOOK_WAIT', keep); bridge.LOOK_WAIT = .3; self.ask(); self.b.worker.join(20); self.assertIn('did not send it', self.calls()[3]['prompt']); self.assertEqual(self.d.history[-1]['reply'], 'Tell me where it is.'); self.assertIsNone(self.b.wanted)
        self.script([dict(write=dict(look=True)), dict(text='I cannot see.')]); os.remove(os.path.join(self.bin, 'calls.jsonl')); self.post('/command', dict(room='den', id='old', text='Look', view=self.view)); self.b.worker.join(20); self.assertIn('cannot send a picture now', self.calls()[1]['prompt']); self.assertEqual(self.d.history[-1]['reply'], 'I cannot see.')      # an older app
    def blender(self, script):
        with open(self.bin + '/blender', 'w') as f: f.write('#!/bin/sh\nif [ "$1" = --version ]; then echo "Blender 4.5.1"; exit; fi\nfor a; do job=$a; done\ncp "$job" "%s/job.json"\nout=$(sed -n \'s/.*"output": "\\([^"]*\\)".*/\\1/p\' "$job")\n%s\n' % (self.bin, script))
        os.chmod(self.bin + '/blender', 0o755); self.assertIsNone(self.b.renderer.check())
    def test_view_of_the_model(self):
        with open(self.bin + '/model.jpg', 'wb') as f: f.write(jpeg(750, 1000))
        self.blender('cp "%s/model.jpg" "$out"' % self.bin); good = looking([0, 1.5, -.9], [0, 1.2, 1.5]); old = dict(good, screen=base64.b64encode(jpeg(600, 1300)).decode())        # an older app still sends its screen
        self.script([dict(write=dict(model_view=True), text='Comparing.'), dict(write=dict(room=dict(move={'wall-3': .2})), text='Moved.')])
        with self.assertLogs('bridge', 'INFO') as l: self.assertEqual(self.ask('Is it right?', old)[0], 202); self.b.worker.join(20)
        a, b = self.calls(); self.assertEqual((a['photos'], b['photos']), (['photo_01.jpg'], ['photo_01.jpg', 'photo_02.jpg'])); self.assertIn('{"model_view": true}', a['prompt']); self.assertIn('Picture 2 is not a photo', b['prompt']); self.assertNotIn('you can ask for one', b['prompt']); self.assertEqual(self.d.history[-1]['reply'], 'Moved.')
        with open(self.bin + '/job.json') as f: job = json.load(f)
        self.assertEqual((job['what'], job['view']['camera']), ('preview', {k: good[k] for k in job['view']['camera']})); self.assertEqual(set(job['view']['camera']), set(frames.photos.CAMERA)); self.assertFalse(os.path.exists(self.d.path + '/sight')); self.assertEqual([n for n in os.listdir(self.b.workdir) if n.startswith('photo')], [])
        text = '\n'.join(l.output); self.assertRegex(text, r'MODEL VIEW ready after [\d.]+ s: 750 x 1000'); self.assertIn('and the view of the model', text)
    def test_no_view_of_the_model(self):
        good, calls = looking([0, 1.5, -.9], [0, 1.2, 1.5]), os.path.join(self.bin, 'calls.jsonl'); turns = [dict(write=dict(model_view=True)), dict(write=dict(model_view=True)), dict(text='Without.')]
        self.script([turns[0], turns[2]]); self.ask('x', good); self.b.worker.join(20); self.assertIn('Blender is not ready', self.calls()[0]['prompt']); self.assertIn('not possible now', self.calls()[1]['prompt']); self.assertEqual(self.d.history[-1]['reply'], 'Without.'); os.remove(calls)       # no Blender
        for script, why in (('exit 3', 'Blender failed'), ('sleep 30', 'took too long')):
            keep = bridge.VIEW_WAIT; bridge.VIEW_WAIT = 1; self.blender(script); self.script(turns); t0 = time.time(); self.ask('x', good); self.b.worker.join(20); bridge.VIEW_WAIT = keep; self.assertLess(time.time() - t0, 10)
            c = self.calls(); self.assertEqual([x['photos'] for x in c], [['photo_01.jpg']] * 3); self.assertIn(why, c[1]['prompt']); self.assertIn('not possible now', c[2]['prompt']); self.assertEqual((self.d.history[-1]['state'], self.d.history[-1]['reply']), ('done', 'Without.')); self.assertFalse(os.path.exists(self.d.path + '/sight')); os.remove(calls)
        self.script([turns[0], turns[2]]); self.ask('x'); self.b.worker.join(20); self.assertIn('not possible now', self.calls()[1]['prompt'])            # without a picture there is no camera
    def test_photo_mode_for_a_render(self):
        self.blender('exit 3'); say = lambda t, **k: (self.post('/command', dict(dict(room='den', id='p%d' % time.time_ns(), text=t, view=self.view, eyes=True, photo=True, assistant='Claude'), **k)), self.b.worker.join(20), self.d.history[-1])[2]; keep = self.b.model.__class__; self.addCleanup(lambda: 'pictures' in vars(keep) and delattr(keep, 'pictures'))
        self.script([dict(write=dict(render=''), text='Aim now.'), dict(write=dict(render='вечер, горит лампа'), text='Наводите.'), dict(write=dict(render='evening', room=dict(move={'wall-3': .2})), text='Moved.'), dict(write=dict(render='x')), dict(text='Tap the wrench.'), dict(write=dict(render='x' * 501)), dict(write=dict(render='y')), dict(write=dict(render='z', look=True)), dict(text='ok')])
        with self.assertLogs('bridge', 'INFO') as l: e = say('render please')
        self.assertEqual((e['state'], e['render'], e['reply']), ('done', '', 'Aim now.')); p = self.calls()[0]['prompt']; self.assertIn('open it with {"render": "wishes"}', p); self.assertIn('cannot follow wishes', p); self.assertIn('PHOTO MODE opens', '\n'.join(l.output)); self.assertIsNone(self.b.renderer.job)          # nothing is rendered by it
        keep.pictures = ''; self.assertEqual(say('фотореалистичный рендер вечером')['render'], 'вечер, горит лампа'); self.assertNotIn('cannot follow', self.calls()[1]['prompt']); sent = self.post('/sync', dict(room='den', version='abcdef01', epoch='', since=0, history=0))[1]; self.assertEqual(sent['history'][-1]['render'], 'вечер, горит лампа')
        e = say('move the wall and render in the evening'); self.assertEqual(e['render'], 'evening'); self.assertAlmostEqual(self.d.data['interior'][2][1], 1.7)
        e = say('render', photo=False); self.assertNotIn('render', e); self.assertIn('this version of the app cannot open it', self.calls()[3]['prompt']); self.assertIn('not possible now', self.calls()[4]['prompt']); self.assertEqual(e['reply'], 'Tap the wrench.')
        self.assertEqual(say('render')['render'], 'y'); self.assertIn('at most 500', self.calls()[6]['prompt']); self.assertNotIn('render', say('render')); self.assertIn('must stand alone', self.calls()[8]['prompt'])
    def test_bad_frames(self):
        good = looking([0, 1.5, 0], [0, 1.2, 1.5])
        for k in (dict(width=5), dict(fx='x'), dict(up=[0, 0, 0]), dict(jpeg='%%'), dict(jpeg=base64.b64encode(b'GIF').decode()), dict(width=1000), dict(position=[0, 0])): self.assertEqual(self.ask(frame=dict(good, **k))[0], 400, k)
        self.assertEqual(self.calls(), []); self.assertIsNone(self.b.busy_room); self.assertEqual(self.d.history, [])
    def test_undo_by_voice(self):
        self.script([dict(write=dict(room=dict(move={'wall-3': .2}))), dict(write=dict(undo=True), text='Back.'), dict(write=dict(undo=True)), dict(text='There is nothing.')]); self.ask('move'); self.b.worker.join(20); self.assertNotEqual(self.d.data, SMALL); self.ask('undo'); self.b.worker.join(20); self.assertEqual(self.d.data, SMALL); self.assertEqual(self.d.history[-1]['reply'], 'Back.'); self.ask('undo'); self.b.worker.join(20); self.assertIn('nothing was undone', self.calls()[3]['prompt'])


class EventsTest(Base):
    def test_events(self):
        now = [1000.0]; e = events.Events(self.home, lambda: now[0]); kinds = lambda: [x['kind'] for x in events.read(self.home)['events']]
        e.step(); self.assertEqual(kinds(), []); e.heard(); e.heard(); now[0] += 100; e.step(); e.heard(); now[0] += 140; e.step(); self.assertEqual(kinds(), ['connected'])                            # a short pause is no event
        e.room('new', 'Den'); e.room('changed', 'Den'); e.room('changed', 'Hall'); e.room('changed', 'Hall'); self.assertEqual(kinds(), ['connected', 'new', 'changed']); e = events.Events(self.home, lambda: now[0]); e.room('changed', 'Hall'); e.heard(); self.assertEqual(len(kinds()), 3)      # also after a restart of the bridge
        now[0] += 200; e.step(); e.step(); e.heard(); e.room('changed', 'Den'); self.assertEqual(kinds()[3:], ['disconnected', 'connected', 'changed'])
        for _ in range(99): e.add('x')
        self.assertEqual(len(kinds()), events.KEEP); open(events.path(self.home), 'w').write('{'); self.assertEqual(events.read(self.home)['last'], 0)
    def test_from_the_phone(self):
        self.pair(); self.script([dict(write=dict(upsert=[shelf()]), text='A secret answer')]); self.command('My secret words'); self.command('Again')
        with open(events.path(self.home)) as f: text = f.read()
        self.assertEqual([(x['kind'], x.get('room')) for x in json.loads(text)['events']], [('connected', None), ('new', 'Room')]); self.assertNotIn('secret', text)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s') if '-v' in sys.argv else logging.getLogger('bridge').addHandler(logging.NullHandler())
    unittest.main(warnings='ignore')
