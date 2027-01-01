#!/usr/bin/env python3
"""The plan as PDF, 4 of 4: writes work_folder/plan.pdf.   python3 plan_pdf.py work_folder [--font file.ttf]

Takes the drawing of plan_floor.py, plan_walls.py and plan_list.py. The letters come from fonts of this computer, and only those that are used are embedded, so names in
Latin, Cyrillic, Greek, Hebrew or Arabic letters look the same everywhere. It says which fonts it took and which letters none of them has; a thing with such a
name appears with its id. --font: a TrueType font to try first. Standard library only.
"""
# Complete by itself: run it from anywhere, unchanged.
import glob
import json
import os
import re
import struct
import sys
import unicodedata
import zlib

K = 72 / 25.4           # points per mm
CAPITAL = .73           # height of a capital letter in ems
CHINESE = ((0x2E80, 0x2FDF), (0x3000, 0x303F), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0xFF00, 0xFF60))
PLACES = ('/System/Library/Fonts/Supplemental/Arial Unicode.ttf', '/Library/Fonts/Arial Unicode.ttf', '/System/Library/Fonts/Supplemental/Arial.ttf',
          os.path.join(os.environ.get('WINDIR', 'C:/Windows'), 'Fonts', 'arial.ttf'), os.path.join(os.environ.get('WINDIR', 'C:/Windows'), 'Fonts', 'segoeui.ttf'),
          '/usr/share/fonts/**/DejaVuSansCondensed.ttf', '/usr/share/fonts/**/DejaVuSans.ttf', '/usr/share/fonts/**/NotoSans-Regular.ttf', '/usr/share/fonts/**/LiberationSans-Regular.ttf')
# Widths of Helvetica, for a computer without any of these fonts: every PDF program has it, with Western letters only.
HELVETICA = [int(v) for v in ('278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 ' + '556 ' * 10 + '278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 '
             '611 722 667 944 667 667 611 278 278 278 469 556 333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584').split()]


# --- letters in the order and shape in which they are printed: only what names need, not all of Unicode ---

def forms():
    """Arabic letter, or lam with alef -> {isolated, final, initial, medial}, from the table of Unicode."""
    out = {}
    for c in [*range(0xFB50, 0xFC00), *range(0xFE80, 0xFEFD)]:
        kind, *letters = unicodedata.decomposition(chr(c)).split() or ['']
        key = ''.join(chr(int(x, 16)) for x in letters)
        if kind.startswith('<') and (len(key) == 1 or len(key) == 2 and key[0] == '\u0644'):
            out.setdefault(key, {})[kind[1:-1]] = chr(c)
    return out


def join(text):
    """Arabic letters in their joined forms."""
    table, units = forms(), []
    while text:
        n = 2 if len(text) > 1 and text[:2] in table else 1
        units.append(text[:n])
        text = text[n:]
    first = [u == '\u0640' or 'initial' in table.get(u, {}) for u in units] + [False]           # joins with the letter after it
    last = [u == '\u0640' or 'final' in table.get(u, {}) for u in units] + [False]              # joins with the letter before it
    out = ''
    for i, u in enumerate(units):
        before, after = i > 0 and first[i - 1] and last[i], first[i] and last[i + 1]
        out += table.get(u, {}).get('medial' if before and after else 'final' if before else 'initial' if after else 'isolated', u)
    return out


def visual(text):
    """The text as it is printed from the left to the right: Hebrew and Arabic turned round, numbers and Latin words in them not."""
    kinds = [unicodedata.bidirectional(c) for c in text]
    if not any(k in ('R', 'AL', 'AN') for k in kinds):
        return text
    # Vowel signs are optional in both scripts and need a real layout engine, so they are left out, as are invisible marks.
    text = join(''.join(c for c, k in zip(text, kinds) if k not in ('NSM', 'BN') and unicodedata.category(c) != 'Cf'))
    kind = ['R' if k in ('R', 'AL') else 'N' if k in ('EN', 'AN') else k if k == 'L' else '-' for k in map(unicodedata.bidirectional, text)]
    base = next((k for k in kind if k in 'LR'), 'L')
    for m in re.finditer(r'(?<=N)-(?=N)', ''.join(kind)):       # 2.5 and 1,20 are one number
        if text[m.start()] in '.,:/':
            kind[m.start()] = 'N'
    strong = base
    for i, k in enumerate(kind):            # a number belongs to the word before it
        if k in 'LR':
            strong = k
        elif k == 'N' and strong == 'L':
            kind[i] = 'L'
    for m in re.finditer('-+', ''.join(kind)):                  # between two words of one direction like these, otherwise like the line
        a = kind[m.start() - 1] if m.start() else base
        b = kind[m.end()] if m.end() < len(kind) else base
        a, b = ('R' if x == 'N' else x for x in (a, b))
        kind[m.start():m.end()] = [a if a == b else base] * len(m.group())
    level = [{'R': 1, 'N': 2, 'L': 0 if base == 'L' else 2}[k] for k in kind]
    out = [(l, dict(zip('()[]{}<>«»', ')(][}{><»«')).get(c, c) if l == 1 else c) for l, c in zip(level, text)]
    for deep in (2, 1):
        i = 0
        while i < len(out):
            j = i
            while j < len(out) and out[j][0] >= deep:
                j += 1
            out[i:j] = out[i:j][::-1]
            i = max(j, i + 1)
    return ''.join(c for _, c in out)


# --- fonts ---

class Font:
    """The parts of a TrueType file that a PDF needs."""

    def __init__(self, path):
        with open(path, 'rb') as f:
            self.data = f.read()
        self.path, self.used = path, {}              # glyph -> letter
        self.tables = {self.data[i:i + 4].decode('latin1'): struct.unpack('>II', self.data[i + 8:i + 16]) for i in range(12, 12 + 16 * struct.unpack('>H', self.data[4:6])[0], 16)}
        if 'glyf' not in self.tables or 'OS/2' in self.tables and struct.unpack('>H', self.table('OS/2')[8:10])[0] & 15 == 2:
            raise ValueError('no TrueType outlines, or its maker does not allow to embed it')
        head, hhea, hmtx = self.table('head'), self.table('hhea'), self.table('hmtx')
        self.units, self.long, self.box = struct.unpack('>H', head[18:20])[0], struct.unpack('>h', head[50:52])[0], struct.unpack('>4h', head[36:44])
        self.ascent, self.descent = struct.unpack('>2h', hhea[4:8])
        self.glyphs, self.metrics = struct.unpack('>H', self.table('maxp')[4:6])[0], struct.unpack('>H', hhea[34:36])[0]
        self.advance = struct.unpack('>' + 'H2x' * self.metrics, hmtx[:4 * self.metrics])
        self.map = self.letters()

    def table(self, name):
        start, length = self.tables[name]
        return self.data[start:start + length]

    def letters(self):
        """{letter as number: glyph}"""
        c, found = self.table('cmap'), {}
        for i in range(struct.unpack('>H', c[2:4])[0]):
            platform, _, o = struct.unpack('>HHI', c[4 + 8 * i:12 + 8 * i])
            kind = struct.unpack('>H', c[o:o + 2])[0]
            if platform not in (0, 3):
                continue
            if kind == 12:
                for k in range(struct.unpack('>I', c[o + 12:o + 16])[0]):
                    a, b, g = struct.unpack('>III', c[o + 16 + 12 * k:o + 28 + 12 * k])
                    found.update((v, g + v - a) for v in range(a, b + 1))
            elif kind == 4:
                n = struct.unpack('>H', c[o + 6:o + 8])[0] // 2
                end, start, delta, shift = (struct.unpack('>%dH' % n, c[p:p + 2 * n]) for p in (o + 14, o + 16 + 2 * n, o + 16 + 4 * n, o + 16 + 6 * n))
                for k in range(n):
                    for v in range(start[k], min(end[k], 0xFFFE) + 1):
                        p = o + 16 + 6 * n + 2 * k + shift[k] + 2 * (v - start[k])
                        g = struct.unpack('>H', c[p:p + 2])[0] if shift[k] else v
                        if g:
                            found[v] = (g + delta[k]) & 0xFFFF
        return {v: g for v, g in found.items() if 0 < g < self.glyphs}

    def width(self, glyph):
        return self.advance[min(glyph, self.metrics - 1)] / self.units

    def subset(self):
        """The same file with empty outlines for all glyphs that are not used."""
        loca, glyf, n = self.table('loca'), self.table('glyf'), self.glyphs
        at = struct.unpack('>%d%s' % (n + 1, 'I' if self.long else 'H'), loca[:(n + 1) * (4 if self.long else 2)])
        at = at if self.long else [2 * v for v in at]
        keep, todo = set(), [0] + list(self.used)
        while todo:
            g = todo.pop()
            if g in keep:
                continue
            keep.add(g)
            d, p, more = glyf[at[g]:at[g + 1]], 10, 0x20
            while len(d) > 10 and d[0] & 128 and more:       # made of other glyphs
                flags, part = struct.unpack('>HH', d[p:p + 4])
                todo.append(part)
                p += 4 + (4 if flags & 1 else 2) + (2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0)
                more = flags & 0x20
        body, places, hmtx = bytearray(), [], bytearray(len(self.table('hmtx')))
        for g in range(n):
            places.append(len(body))
            if g in keep:
                body += glyf[at[g]:at[g + 1]]
                body += b'\0' * (-len(body) % 4)
                if g < self.metrics:
                    hmtx[4 * g:4 * g + 4] = self.table('hmtx')[4 * g:4 * g + 4]
        places.append(len(body))
        head = bytearray(self.table('head'))
        head[8:12], head[50:52] = b'\0' * 4, struct.pack('>h', 1)
        tables = {t: self.table(t) for t in ('cvt ', 'fpgm', 'prep', 'hhea', 'maxp') if t in self.tables}
        tables.update(head=bytes(head), glyf=bytes(body), hmtx=bytes(hmtx), loca=struct.pack('>%dI' % len(places), *places))
        n, data = len(tables), b''
        power = n.bit_length() - 1
        out = struct.pack('>IHHHH', 0x10000, n, 16 << power, power, 16 * n - (16 << power))
        for name in sorted(tables):
            t = tables[name]
            padded = t + b'\0' * (-len(t) % 4)
            out += name.encode() + struct.pack('>III', sum(struct.unpack('>%dI' % (len(padded) // 4), padded)) & 0xFFFFFFFF, 12 + 16 * n + len(data), len(t))
            data += padded
        return out + data


class Fonts:
    """Gives every letter the first font that has it. Further ones are read only when needed."""

    def __init__(self, first):
        self.files = [first] if first else []
        for p in PLACES:
            self.files += [f for f in sorted(glob.glob(p, recursive=True)) if f not in self.files]
        self.read, self.chinese, self.western, self.missing = [], False, False, set()

    def every(self):
        yield from self.read
        while self.files:
            path = self.files.pop(0)
            try:
                f = Font(path)
            except (OSError, ValueError, KeyError, IndexError, struct.error) as e:
                print('FONT %s cannot be used: %s' % (path, e))
                continue
            self.read.append(f)
            yield f

    def find(self, letter):
        """(font, code, width in ems) or None. Fonts: a Font, "western" for the built-in Helvetica, "chinese" for one that the PDF program has to bring."""
        for c in dict.fromkeys((letter, unicodedata.normalize('NFKC', letter))):
            for f in self.every() if len(c) == 1 else ():
                if ord(c) in f.map:
                    f.used[f.map[ord(c)]] = letter
                    return f, f.map[ord(c)], f.width(f.map[ord(c)])
        if any(a <= ord(letter) <= b for a, b in CHINESE):
            self.chinese = True
            return 'chinese', ord(letter), 1
        code = letter.encode('cp1252', 'ignore')
        if code and not self.read:
            self.western = True
            base = ord(unicodedata.normalize('NFKD', letter)[0])
            return 'western', code[0], (HELVETICA[base - 32] if 32 <= base < 127 else 556) / 1000
        return None

    def line(self, text):
        """[(font, code, width)] of a text."""
        return [self.find(c) or self.find('?') for c in visual(text)]

    def readable(self, text, other=None):
        """The text, or `other` when no font has all of its letters."""
        text = ' '.join(''.join(c if c.isprintable() else ' ' for c in unicodedata.normalize('NFC', text)).split())
        lost = {c for c in visual(text) if not self.find(c)}
        if lost:
            self.missing |= lost
            print('FONT no font here has %s of "%s"%s' % (' '.join('U+%04X' % ord(c) for c in sorted(lost)), ascii(text)[1:-1], ', the plan shows "%s"' % other if other else ''))
        return other if lost and other else text


# --- the file ---

def draw(e, fonts):
    """One line of plan.json as commands of a PDF."""
    def paint(close=True):
        fill = e.get('fill') is not None
        return ('b' if close else 'B') if e.get('line', .18) and fill else ('s' if close else 'S') if e.get('line', .18) else 'f'
    start = 'q %.3f w %.3f G %d j' % (e.get('line', .18) * K, e.get('color', 0), 0 if e.get('miter', True) else 1)
    if e.get('fill') is not None:
        start += ' %.3f g' % e['fill']
    if e.get('dash'):
        start += ' [%s] 0 d' % ' '.join('%.2f' % (v * K) for v in e['dash'])
    if 'points' in e:
        return ' '.join([start] + ['%.2f %.2f %s' % (x * K, y * K, 'l' if i else 'm') for i, (x, y) in enumerate(e['points'])] + [paint(e.get('close', True)), 'Q'])
    if 'circle' in e:
        x, y, r = e['circle']
        k, c = .5523 * r, ['%.2f %.2f m' % ((x + r) * K, y * K)]
        for a in ((r, k, k, r, 0, r), (-k, r, -r, k, -r, 0), (-r, -k, -k, -r, 0, -r), (k, -r, r, -k, r, 0)):
            c.append(' '.join('%.2f' % ((v + (y if i % 2 else x)) * K) for i, v in enumerate(a)) + ' c')
        return ' '.join([start] + c + [paint(), 'Q'])
    em, text, width = e['size'] / CAPITAL, fonts.readable(e['text'], e.get('other')), None
    while width is None or width > e.get('width', 1e9) and len(text) > 2:
        text = text if width is None else text.rstrip('…')[:-1] + '…'
        letters = fonts.line(text)
        width = sum(l[2] for l in letters) * em
    (x, y), (c, s), out = e['at'], e['angle'], ''
    shift = dict(left=0, center=-width / 2, right=-width)[e['align']]
    x, y = x + c * shift, y + s * shift
    if e.get('back'):
        m = .35
        out = draw(dict(line=0, fill=1, points=[(x + c * u - s * v, y + s * u + c * v) for u, v in ((-m, -m), (width + m, -m), (width + m, e['size'] + m), (-m, e['size'] + m))]), fonts) + '\n'
    out += 'BT %.3f g %.4f %.4f %.4f %.4f %.2f %.2f Tm' % (e.get('color', 0), c, s, -s, c, x * K, y * K)
    last = None
    for f, code, _ in letters:
        if f is not last:
            out += '%s /%s %.2f Tf <' % ('' if last is None else '> Tj', f if isinstance(f, str) else 'F%d' % fonts.read.index(f), em * K)
            last = f
        out += ('%02X' if f == 'western' else '%04X') % code
    return out + ('> Tj ET' if letters else ' ET')


def write(plan, fonts):
    objects = [b'', b'']

    def add(body):
        objects.append(body if isinstance(body, bytes) else body.encode('latin1'))
        return len(objects)

    def stream(data, more=''):
        z = zlib.compress(data, 9)
        return add(('<< /Length %d /Filter /FlateDecode %s>>\nstream\n' % (len(z), more)).encode() + z + b'\nendstream')
    pages, names = [stream('\n'.join(draw(e, fonts) for e in s['draw']).encode('latin1')) for s in plan['sheets']], ''
    for i, f in enumerate(fonts.read):
        if not f.used:
            continue
        program, k = f.subset(), 1000 / f.units
        name = 'PLAN%s+%s' % (chr(65 + i % 26) * 2, re.sub(r'\W', '', os.path.basename(f.path)[:-4]))
        about = add('<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%s] /ItalicAngle 0 /Ascent %d /Descent %d /CapHeight 729 /StemV 80 /FontFile2 %d 0 R >>'
                    % (name, ' '.join('%d' % (v * k) for v in f.box), f.ascent * k, f.descent * k, stream(program, '/Length1 %d ' % len(program))))
        inner = add('<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /FontDescriptor %d 0 R /DW 600 /W [%s] /CIDToGIDMap /Identity >>'
                    % (name, about, ' '.join('%d [%d]' % (g, f.width(g) * 1000) for g in sorted(f.used))))
        used = ['<%04X> <%s>' % (g, unicodedata.normalize('NFKC', c).encode('utf-16-be').hex()) for g, c in sorted(f.used.items())]
        found = stream(('/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /RV def /CMapType 2 def\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n%s\nendcmap CMapName currentdict /CMap defineresource pop end end'
                        % '\n'.join('%d beginbfchar\n%s\nendbfchar' % (len(p), '\n'.join(p)) for p in (used[j:j + 100] for j in range(0, len(used), 100)))).encode())
        names += '/F%d %d 0 R ' % (i, add('<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>' % (name, inner, found)))
    if fonts.western:
        names += '/western %d 0 R ' % add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>')
    if fonts.chinese:
        about = add('<< /Type /FontDescriptor /FontName /STSong-Light /Flags 6 /FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 880 /StemV 93 >>')
        inner = add('<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /FontDescriptor %d 0 R /DW 1000 >>' % about)
        names += '/chinese %d 0 R ' % add('<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H /DescendantFonts [%d 0 R] >>' % inner)
    w, h = plan['paper']
    kids = [add('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Contents %d 0 R /Resources << /Font << %s>> >> >>' % (w * K, h * K, p, names)) for p in pages]
    objects[0], objects[1] = b'<< /Type /Catalog /Pages 2 0 R >>', ('<< /Type /Pages /Count %d /Kids [%s] >>' % (len(kids), ' '.join('%d 0 R' % k for k in kids))).encode()
    info = add('<< /Title <FEFF%s> /Producer (Room Editor) >>' % plan['title'].encode('utf-16-be', 'replace').hex())
    out, places = b'%PDF-1.5\n%\xe2\xe3\xcf\xd3\n', b''
    for i, o in enumerate(objects, 1):
        places += b'%010d 00000 n \n' % len(out)
        out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
    return out + b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1) + places + b'trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, info, len(out))


def main():
    a = sys.argv[1:]
    font = a.pop(a.index('--font') + 1) if '--font' in a[:-1] else None
    a = [v for v in a if v != '--font']
    if len(a) != 1:
        raise SystemExit(__doc__)
    try:
        with open(os.path.join(a[0], 'plan.json'), encoding='utf-8') as f:
            plan = json.load(f)
    except (OSError, ValueError):
        plan = {}
    if plan.get('step') != 3 or plan['model'] != os.path.getmtime(os.path.join(a[0], 'room.json')):
        raise SystemExit('Run plan_floor.py, plan_walls.py and plan_list.py first: there is no complete drawing of room.json as it is now.')
    fonts, path = Fonts(font), os.path.join(a[0], 'plan.pdf')
    data = write(plan, fonts)
    with open(path + '.new', 'wb') as f:
        f.write(data)
    os.replace(path + '.new', path)
    took = [f.path for f in fonts.read if f.used] + ['Helvetica, not embedded: no usable font was found on this computer'] * fonts.western + ['a Chinese font that the PDF program has to bring'] * fonts.chinese
    print('%s: %d sheets A3, %d KB. Letters from: %s' % (path, len(plan['sheets']), len(data) // 1024, '; '.join(took)))
    if fonts.missing:
        print('ATTENTION: %d letters are in no font here, see above. Name a TrueType font that has them with --font, or tell the user which names are replaced.' % len(fonts.missing))


if __name__ == '__main__':
    main()
