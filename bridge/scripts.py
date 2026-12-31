"""Letters in the order and shape in which they are printed, for writers that only put one glyph after the other, such as pdf.py.

Hebrew and Arabic run from the right to the left, with numbers and Latin words in between from the left; Arabic letters join.
This is the part of the Unicode rules that names and titles of one line need, not all of them. Standard library only.
"""
import re
import unicodedata

MIRROR = dict(zip('()[]{}<>«»', ')(][}{><»«'))


def _forms():
    """letter -> {isolated, final, initial, medial}, and the forms of lam with alef, from the table of Unicode."""
    one, pair = {}, {}
    for c in [*range(0xFB50, 0xFC00), *range(0xFE80, 0xFEFD)]:
        kind, *letters = unicodedata.decomposition(chr(c)).split() or ['']
        if kind.startswith('<') and len(letters) in (1, 2):
            key = ''.join(chr(int(x, 16)) for x in letters)
            (one if len(key) == 1 else pair).setdefault(key, {})[kind[1:-1]] = chr(c)
    return one, {k: v for k, v in pair.items() if k[0] == '\u0644'}


FORMS, LAM_ALEF = _forms()


def join(text):
    """Arabic letters in their joined forms."""
    if not any('\u0600' <= c <= '\u06ff' for c in text):
        return text
    units, i = [], 0
    while i < len(text):
        n = 2 if text[i:i + 2] in LAM_ALEF else 1
        units.append(text[i:i + n])
        i += n
    out = []

    def table(k):
        return LAM_ALEF.get(units[k]) or FORMS.get(units[k], {}) if 0 <= k < len(units) else {}

    def leads(k):           # joins with the letter after it
        return 0 <= k < len(units) and (units[k] == '\u0640' or 'initial' in table(k))

    def follows(k):         # joins with the letter before it
        return 0 <= k < len(units) and (units[k] == '\u0640' or 'final' in table(k))
    for k, u in enumerate(units):
        before, after = leads(k - 1) and follows(k), leads(k) and follows(k + 1)
        out.append(table(k).get('medial' if before and after else 'final' if before else 'initial' if after else 'isolated', u))
    return ''.join(out)


def visual(text):
    """The text as it is printed from the left to the right."""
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
    out = [(l, MIRROR.get(c, c) if l == 1 else c) for l, c in zip(level, text)]
    for deep in (2, 1):
        i = 0
        while i < len(out):
            j = i
            while j < len(out) and out[j][0] >= deep:
                j += 1
            out[i:j] = out[i:j][::-1]
            i = max(j, i + 1)
    return ''.join(c for _, c in out)
