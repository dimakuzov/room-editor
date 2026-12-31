"""Builds the visible geometry of trims and doors from a few parameters. The phone and the Blender script
only draw the result, so there is a single implementation."""
import math

CORNICES = {        # (distance from the wall 0..1, height below the ceiling 1..0), from the wall to the ceiling
    'flat': [(0, 1), (1, 1), (1, 0)],
    'cove': [(0, 1), (.12, 1), (.12, .88)] + [(1 - .88 * math.cos(math.radians(a)), .88 - .76 * math.sin(math.radians(a))) for a in (18, 36, 54, 72)] + [(1, .12), (1, 0)],
    'stepped': [(0, 1), (.35, 1), (.35, .66), (.68, .66), (.68, .33), (1, .33), (1, 0)],
    'classic': [(0, 1), (.18, 1), (.18, .86), (.25, .72), (.38, .60), (.52, .50), (.64, .38), (.72, .22), (.86, .18), (.86, .12), (1, .12), (1, 0)],
}
PROFILES = tuple(CORNICES)
DOOR_STYLES = ('flat', 'panelled', 'glazed')
GLASS = '#B9CCD3'
CASING, CASING_DEPTH, LEAF_BACK, LEAF_FRONT = 0.08, 0.05, 0.006, 0.04


def _profile(kind, s):
    """Points (distance from the wall, height above the lower edge) so that faces wind outwards."""
    p = CORNICES[s['profile']]
    if kind == 'cornice':
        return [(d * s['depth'], (1 - y) * s['height']) for d, y in p]
    # A baseboard is the same profile upside down, with the moulding only in its upper 40 %.
    top = [(d * s['depth'], s['height'] * (0.6 + 0.4 * y)) for d, y in p]
    return [(s['depth'], 0.0)] + top[-2::-1]


def _span(kind, s, piece, height):
    """Height range of the trim on a piece of wall, None when the piece does not reach the floor or the ceiling."""
    if kind == 'cornice':
        return (height - s['height'], height) if piece.top > height - 0.03 and piece.bottom < height - s['height'] else None
    return (0.0, s['height']) if piece.bottom < 0.01 and piece.top > s['height'] else None


def trim_faces(room, trims):
    """trims: wall id -> {'cornice': style, 'baseboard': style}. Returns wall id -> [{'color', 'quads'}]."""
    result = {}
    pieces = [(w, p) for w in room.mountable for p in [w] + w.strips]
    for kind in ('cornice', 'baseboard'):
        drawn = [(w, p, trims[w.id][kind]) for w, p in pieces if trims.get(w.id, {}).get(kind) and _span(kind, trims[w.id][kind], p, room.height)]

        def miter(p, at_end):
            """How much the trim is shorter per metre of depth at this corner, None when it ends there."""
            corner = p.b if at_end else p.a
            for _, q, _ in drawn:
                if q is not p and math.dist(corner, q.a if at_end else q.b) < 0.012:
                    first, second = (p, q) if at_end else (q, p)
                    cross = first.dir[0] * second.dir[1] - first.dir[1] * second.dir[0]
                    turn = math.atan2(cross, first.dir[0] * second.dir[0] + first.dir[1] * second.dir[1])
                    return math.tan(turn / 2) if abs(turn) < math.radians(150) else None
            return None
        for w, p, s in drawn:
            low, high = _span(kind, s, p, room.height)
            cuts = sorted((max(0, u0), min(p.length, u1)) for _, u0, u1, b, t, _ in p.openings if b < high and t > low)
            spans, start = [], 0.0
            for u0, u1 in cuts + [(p.length, p.length)]:
                if u0 - start > 0.02:
                    spans.append((start, u0))
                start = max(start, u1)
            profile, quads = _profile(kind, s), []

            def at(u, y, d):
                x, _, z = p.point(u, 0)
                return [round(v, 4) for v in (x + p.normal[0] * d, y + low, z + p.normal[1] * d)]
            for u0, u1 in spans:
                k0 = miter(p, False) if u0 == 0 else None
                k1 = miter(p, True) if u1 == p.length else None
                for (d0, y0), (d1, y1) in zip(profile, profile[1:]):
                    a0, a1, b0, b1 = u0 + (k0 or 0) * d0, u0 + (k0 or 0) * d1, u1 - (k1 or 0) * d0, u1 - (k1 or 0) * d1
                    quads.append(at(a0, y0, d0) + at(b0, y0, d0) + at(b1, y1, d1) + at(a1, y1, d1))
                    if abs(y1 - y0) > 1e-6:             # end caps
                        if k0 is None:
                            quads.append(at(u0, y0, 0) + at(u0, y0, d0) + at(u0, y1, d1) + at(u0, y1, 0))
                        if k1 is None:
                            quads.append(at(u1, y0, d0) + at(u1, y0, 0) + at(u1, y1, 0) + at(u1, y1, d1))
            if quads:
                result.setdefault(w.id, []).append(dict(color=s['color'], quads=quads))
    return result


def shade(color, k):
    return '#' + ''.join('%02X' % max(0, min(255, round(int(color[i:i + 2], 16) * k))) for i in (1, 3, 5))


def door_limits(room, door):
    """Box for everything drawn over a door, relative to the middle of its lower edge: (low, high)."""
    w, u0, u1, bottom, top = room.doors[door]
    half, mid = (u1 - u0) / 2, (u0 + u1) / 2
    side = 0.25
    return [-min(half + side, mid), 0.0, 0.0], [min(half + side, w.length - mid), min(top + side, w.top) - bottom, 0.25]


def door_parts(room, door, s):
    """Parts of a complete door style. Origin: middle of the lower edge of the opening on the wall plane."""
    w, u0, u1, bottom, top = room.doors[door]
    width, height = u1 - u0, top - bottom
    lo, hi = door_limits(room, door)
    parts = []

    def box(x0, x1, y0, y1, z0, z1, color):
        if x1 - x0 > 0.002 and y1 - y0 > 0.002:
            parts.append(dict(shape='box', size=[round(x1 - x0, 4), round(y1 - y0, 4), round(z1 - z0, 4)],
                              offset=[round((x0 + x1) / 2, 4), round((y0 + y1) / 2, 4), round((z0 + z1) / 2, 4)], color=color))
    x0, x1 = -width / 2, width / 2
    if s['casing']:
        left, right, head = max(x0 - CASING, lo[0]), min(x1 + CASING, hi[0]), min(height + CASING, hi[1])
        box(left, x0, 0, head, 0, CASING_DEPTH, s['casing'])
        box(x1, right, 0, head, 0, CASING_DEPTH, s['casing'])
        box(x0, x1, height, head, 0, CASING_DEPTH, s['casing'])
    color = s['color']
    box(x0, x1, 0, height, LEAF_BACK, LEAF_FRONT, color)
    if s['style'] != 'flat':
        rows, columns, stile = s['rows'], s['columns'], min(0.11, width / 6)
        pw, ph = (width - stile * (columns + 1)) / columns, (height - stile * (rows + 1)) / rows
        for r in range(rows):
            for c in range(columns):
                px, py = x0 + stile + c * (pw + stile), stile + r * (ph + stile)
                box(px, px + pw, py, py + ph, LEAF_FRONT, LEAF_FRONT + .002, shade(color, .72))
                if s['style'] == 'glazed' and r > 0 or s['style'] == 'glazed' and rows == 1:
                    box(px + .012, px + pw - .012, py + .012, py + ph - .012, LEAF_FRONT, LEAF_FRONT + .004, GLASS)
                else:
                    box(px + .02, px + pw - .02, py + .02, py + ph - .02, LEAF_FRONT, LEAF_FRONT + .010, color)
                    box(px + .045, px + pw - .045, py + .045, py + ph - .045, LEAF_FRONT, LEAF_FRONT + .014, shade(color, 1.06))
    if s['handle'] != 'none':
        x = (x0 + .06) if s['handle'] == 'left' else (x1 - .06)
        y, inwards = min(1.0, height * .5), 1 if s['handle'] == 'left' else -1
        box(x - .02, x + .02, y - .09, y + .09, LEAF_FRONT, LEAF_FRONT + .018, s['handleColor'])
        box(min(x, x + inwards * .12), max(x, x + inwards * .12), y + .02, y + .04, LEAF_FRONT + .035, LEAF_FRONT + .055, s['handleColor'])
        box(x - .008, x + .008, y + .022, y + .038, LEAF_FRONT, LEAF_FRONT + .04, s['handleColor'])
    return parts + s['details']
