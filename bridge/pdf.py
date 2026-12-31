"""A small writer for vector drawings as PDF, standard library only. Units are millimetres, the origin is the lower left corner.

The font (fonts/DejaVuSansCondensed.ttf, free licence next to it) is embedded with only the letters that are used, so names in
Latin, Cyrillic, Greek, Hebrew or Arabic letters look the same everywhere and can be searched and copied. A font with Chinese
letters would be bigger than this whole project: they are written with a font that the program showing the PDF has to bring.
"""
import os
import struct
import unicodedata
import zlib

from scripts import visual

FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fonts', 'DejaVuSansCondensed.ttf')
K = 72 / 25.4
CHINESE = ((0x2E80, 0x2FDF), (0x3000, 0x303F), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0xFF00, 0xFF60))


class Font:
    """The parts of a TrueType file that a PDF needs."""

    def __init__(self, path=FONT):
        with open(path, 'rb') as f:
            self.data = f.read()
        n = struct.unpack('>H', self.data[4:6])[0]
        self.tables = {self.data[i:i + 4].decode('latin1'): struct.unpack('>II', self.data[i + 8:i + 16]) for i in range(12, 12 + 16 * n, 16)}
        head, hhea = self.table('head'), self.table('hhea')
        self.units, self.long = struct.unpack('>H', head[18:20])[0], struct.unpack('>h', head[50:52])[0]
        self.box = struct.unpack('>4h', head[36:44])
        self.ascent, self.descent = struct.unpack('>2h', hhea[4:8])
        self.glyphs, metrics = struct.unpack('>H', self.table('maxp')[4:6])[0], struct.unpack('>H', hhea[34:36])[0]
        hmtx = self.table('hmtx')
        self.advance = [struct.unpack('>H', hmtx[4 * i:4 * i + 2])[0] for i in range(metrics)]
        self.map = self._characters()
        self.used = {}              # glyph -> character

    def table(self, name):
        start, length = self.tables[name]
        return self.data[start:start + length]

    def _characters(self):
        c, best = self.table('cmap'), None
        for i in range(struct.unpack('>H', c[2:4])[0]):
            offset = struct.unpack('>I', c[8 + 8 * i:12 + 8 * i])[0]
            kind = struct.unpack('>H', c[offset:offset + 2])[0]
            if kind == 4 and best is None or kind == 12:
                best = (kind, offset)
        kind, o = best
        found = {}
        if kind == 12:
            for i in range(struct.unpack('>I', c[o + 12:o + 16])[0]):
                a, b, g = struct.unpack('>III', c[o + 16 + 12 * i:o + 28 + 12 * i])
                found.update((k, g + k - a) for k in range(a, b + 1))
            return found
        n = struct.unpack('>H', c[o + 6:o + 8])[0] // 2
        end, start, delta, shift = (struct.unpack('>%dH' % n, c[p:p + 2 * n]) for p in (o + 14, o + 16 + 2 * n, o + 16 + 4 * n, o + 16 + 6 * n))
        for i in range(n):
            for k in range(start[i], min(end[i], 0xFFFE) + 1):
                if shift[i]:
                    p = o + 16 + 6 * n + 2 * i + shift[i] + 2 * (k - start[i])
                    g = struct.unpack('>H', c[p:p + 2])[0]
                    g = (g + delta[i]) & 0xFFFF if g else 0
                else:
                    g = (k + delta[i]) & 0xFFFF
                if g:
                    found[k] = g
        return found

    def glyph(self, character):
        """Letters that the font does not have become a question mark."""
        g = self.map.get(ord(character)) or self.map[ord('?')]
        self.used[g] = character
        return g

    def foreign(self, character):
        """A Chinese letter, which is not in this font."""
        return ord(character) not in self.map and any(a <= ord(character) <= b for a, b in CHINESE)

    def width(self, text, size):
        """`text` as printed, see scripts.visual(). `size`: height of the letters box in mm."""
        return sum(self.units if self.foreign(c) else self.advance[min(self.glyph(c), len(self.advance) - 1)] for c in text) * size / self.units

    def subset(self):
        """The same file with empty outlines for all glyphs that are not used."""
        loca, glyf = self.table('loca'), self.table('glyf')
        at = struct.unpack('>%d%s' % (self.glyphs + 1, 'I' if self.long else 'H'), loca[:(self.glyphs + 1) * (4 if self.long else 2)])
        at = at if self.long else [2 * v for v in at]
        keep, todo = set(), [0] + list(self.used)
        while todo:
            g = todo.pop()
            if g in keep:
                continue
            keep.add(g)
            d = glyf[at[g]:at[g + 1]]
            if len(d) > 10 and struct.unpack('>h', d[:2])[0] < 0:       # made of other glyphs
                p = 10
                while True:
                    flags, part = struct.unpack('>HH', d[p:p + 4])
                    todo.append(part)
                    p += 4 + (4 if flags & 1 else 2) + (2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0)
                    if not flags & 0x20:
                        break
        body, places = b'', []
        for g in range(self.glyphs):
            places.append(len(body))
            if g in keep:
                body += glyf[at[g]:at[g + 1]]
                body += b'\0' * (-len(body) % 4)
        places.append(len(body))
        head = bytearray(self.table('head'))
        head[8:12] = b'\0' * 4
        head[50:52] = struct.pack('>h', 1)
        tables = {n: self.table(n) for n in ('cvt ', 'fpgm', 'prep', 'hhea', 'hmtx', 'maxp') if n in self.tables}
        tables.update(head=bytes(head), glyf=body, loca=struct.pack('>%dI' % len(places), *places))
        n = len(tables)
        power = max(k for k in range(16) if 1 << k <= n)
        out, offset, data = struct.pack('>IHHHH', 0x10000, n, 16 << power, power, 16 * n - (16 << power)), 12 + 16 * n, b''
        for name in sorted(tables):
            t = tables[name]
            padded = t + b'\0' * (-len(t) % 4)
            total = sum(struct.unpack('>%dI' % (len(padded) // 4), padded)) & 0xFFFFFFFF
            out += name.encode() + struct.pack('>III', total, offset + len(data), len(t))
            data += padded
        return out + data


class Pdf:
    def __init__(self, title):
        self.title, self.font, self.pages, self.chinese = title, Font(), [], False

    def page(self, width, height):
        self.pages.append((width, height, []))

    def put(self, text):
        self.pages[-1][2].append(text)

    # --- drawing on the last page ---

    def path(self, points, close=True, line=0.18, color=0.0, fill=None, dash=None, miter=True):
        """`line`: width in mm, 0 for none; `color` and `fill`: grey 0 (black) to 1 (white)."""
        if not points or not line and fill is None:
            return
        s = ['q']
        if line:
            s.append('%.3f w %.3f G %d j' % (line * K, color, 0 if miter else 1))
        if fill is not None:
            s.append('%.3f g' % fill)
        if dash:
            s.append('[%s] 0 d' % ' '.join('%.2f' % (v * K) for v in dash))
        s += ['%.2f %.2f %s' % (x * K, y * K, 'l' if i else 'm') for i, (x, y) in enumerate(points)]
        s.append(('b' if close else 'B') if line and fill is not None else ('s' if close else 'S') if line else 'f')
        self.put(' '.join(s + ['Q']))

    def line(self, a, b, line=0.18, **more):
        self.path([a, b], close=False, line=line, **more)

    def circle(self, x, y, r, **more):
        k, c = 0.5523 * r, more
        s = ['q', '%.3f w %.3f G' % (c.get('line', 0.18) * K, c.get('color', 0.0))]
        if c.get('fill') is not None:
            s.append('%.3f g' % c['fill'])
        s.append('%.2f %.2f m' % ((x + r) * K, y * K))
        for a in ((x + r, y + k, x + k, y + r, x, y + r), (x - k, y + r, x - r, y + k, x - r, y), (x - r, y - k, x - k, y - r, x, y - r), (x + k, y - r, x + r, y - k, x + r, y)):
            s.append(' '.join('%.2f' % (v * K) for v in a) + ' c')
        self.put(' '.join(s + ['b' if c.get('fill') is not None else 's', 'Q']))

    def text(self, x, y, text, size=2.5, align='left', angle=(1.0, 0.0), color=0.0, back=False):
        """`size`: height of a capital letter in mm. `angle`: direction of the text as (cos, sin). `back`: on a white ground."""
        em, text = size / 0.73, visual(text)
        width = self.font.width(text, em)
        c, s = angle
        shift = {'left': 0, 'center': -width / 2, 'right': -width}[align]
        x, y = x + c * shift, y + s * shift
        if back:
            m = 0.35
            self.path([(x + c * u - s * v, y + s * u + c * v) for u, v in ((-m, -m), (width + m, -m), (width + m, size + m), (-m, size + m))], line=0, fill=1.0)
        runs = []
        for ch in text:
            foreign = self.font.foreign(ch)
            if not runs or runs[-1][0] != foreign:
                runs.append((foreign, []))
            runs[-1][1].append('%04X' % (ord(ch) if foreign else self.font.glyph(ch)))
            self.chinese |= foreign
        self.put('BT %.3f g %.4f %.4f %.4f %.4f %.2f %.2f Tm %s ET' % (color, c, s, -s, c, x * K, y * K, ' '.join('/F%d %.2f Tf <%s> Tj' % (2 if f else 1, em * K, ''.join(codes)) for f, codes in runs)))
        return width

    def text_width(self, text, size):
        return self.font.width(visual(text), size / 0.73)

    # --- the file ---

    def save(self):
        objects = []

        def add(body):
            objects.append(body if isinstance(body, bytes) else body.encode('latin1'))
            return len(objects)

        def stream(data, more=''):
            z = zlib.compress(data, 9)
            return add(('<< /Length %d /Filter /FlateDecode %s>>\nstream\n' % (len(z), more)).encode() + z + b'\nendstream')
        catalog, tree = add(''), add('')
        f, k = self.font, 1000 / self.font.units
        program = f.subset()
        file = stream(program, '/Length1 %d ' % len(program))
        name = 'RVPLAN+DejaVuSansCondensed'
        descriptor = add('<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%s] /ItalicAngle 0 /Ascent %d /Descent %d /CapHeight 729 /StemV 80 /FontFile2 %d 0 R >>'
                         % (name, ' '.join('%d' % (v * k) for v in f.box), f.ascent * k, f.descent * k, file))
        widths = ' '.join('%d [%d]' % (g, f.advance[min(g, len(f.advance) - 1)] * k) for g in sorted(f.used))
        inner = add('<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /FontDescriptor %d 0 R /DW 600 /W [%s] /CIDToGIDMap /Identity >>'
                    % (name, descriptor, widths))
        used = sorted(f.used.items())
        parts = ['%d beginbfchar\n%s\nendbfchar' % (len(p), '\n'.join('<%04X> <%s>' % (g, unicodedata.normalize('NFKC', c).encode('utf-16-be').hex().upper()) for g, c in p)) for p in (used[i:i + 100] for i in range(0, len(used), 100))]
        letters = stream(('/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /RV def /CMapType 2 def\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n%s\n'
                          'endcmap CMapName currentdict /CMap defineresource pop end end' % '\n'.join(parts)).encode())
        font = add('<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>' % (name, inner, letters))
        fonts = '/F1 %d 0 R' % font
        if self.chinese:
            note = add('<< /Type /FontDescriptor /FontName /STSong-Light /Flags 6 /FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 880 /StemV 93 >>')
            part = add('<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /FontDescriptor %d 0 R /DW 1000 >>' % note)
            fonts += ' /F2 %d 0 R' % add('<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H /DescendantFonts [%d 0 R] >>' % part)
        kids = []
        for width, height, content in self.pages:
            body = stream('\n'.join(content).encode('latin1'))
            kids.append(add('<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] /Contents %d 0 R /Resources << /Font << %s >> >> >>' % (tree, width * K, height * K, body, fonts)))
        objects[catalog - 1] = b'<< /Type /Catalog /Pages %d 0 R >>' % tree
        objects[tree - 1] = ('<< /Type /Pages /Count %d /Kids [%s] >>' % (len(kids), ' '.join('%d 0 R' % k for k in kids))).encode()
        info = add('<< /Title <FEFF%s> /Producer (Room Viewer) >>' % self.title.encode('utf-16-be').hex().upper())
        out, places = b'%PDF-1.5\n%\xe2\xe3\xcf\xd3\n', []
        for i, o in enumerate(objects, 1):
            places.append(len(out))
            out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
        start = len(out)
        out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1) + b''.join(b'%010d 00000 n \n' % p for p in places)
        return out + b'trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, catalog, info, start)
