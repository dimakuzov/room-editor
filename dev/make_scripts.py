#!/usr/bin/env python3
"""Makes the scripts of the skills, and writes the version of the viewer into its SKILL.md, from their sources in dev/.   python3 dev/make_scripts.py [--check]

An agent runs every script alone from a temporary file, so a script can import nothing of this project. Therefore each one gets a copy of
exactly those parts of roomlib.py and planlib.py that it uses: functions, classes and constants, found by their names. The files of the viewer are embedded as text.
Never edit skills/*/scripts/*.py by hand. --check changes nothing and ends with 1 when a script is not up to date.
"""
import ast
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT = 20000           # bytes of a whole script, embedded text included: the agent has to write it out
GLB, VIEWER = 'room-from-glb', 'room-viewer'
SCRIPTS = {**{n: GLB for n in ('prepare', 'read_scan', 'draft_room', 'check', 'pictures', 'compare', 'build', 'build_blend', 'texture', 'plan_floor', 'plan_walls', 'plan_list', 'plan_pdf')}, 'open_viewer': VIEWER}
WRITERS = {             # script: (the files of the viewer that it writes, what they are)
    'write_page': (('page/index.html', 'page/viewer.js'), 'the page'),
    'write_scene': (('page/scene.js', 'page/model.js'), 'the camera and the model on the page'),
    'write_rooms': (('rooms.py',), 'what the local server knows of rooms, views and pictures'),
    'write_server': (('server.py', 'render_view.py'), 'the local server and the picture by Blender')}
NOTE = '# Complete by itself: run it from anywhere, unchanged.\n'


def read(*path):
    with open(os.path.join(HERE, *path), encoding='utf-8') as f:
        return f.read()


def names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def defined(node):
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        return {node.name}
    return {n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)} if isinstance(node, ast.Assign) else set()


def imported(node):
    """{name in the script: the import as a line}"""
    if isinstance(node, ast.Import):
        return {a.asname or a.name.split('.')[0]: 'import ' + a.name + (' as ' + a.asname if a.asname else '') for a in node.names}
    return {a.asname or a.name: 'from %s import %s' % (node.module, a.name + (' as ' + a.asname if a.asname else '')) for a in node.names}


LIBRARIES = ('roomlib', 'planlib')


def library():
    """roomlib.py and planlib.py as [(names, what it uses, text)] in their order, and their imports."""
    parts, imports, every = [], {}, set()
    for name in LIBRARIES:
        text = read(name + '.py')
        lines = text.split('\n')
        body = ast.parse(text).body
        every |= set().union(*(defined(n) for n in body))           # a library knows only itself and the ones before it
        for n in body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                if getattr(n, 'module', None) not in LIBRARIES:
                    imports.update(imported(n))
            elif defined(n):
                parts.append((defined(n), names(n) & (every | set(imports)), '\n'.join(lines[n.lineno - 1:n.end_lineno])))
    return parts, imports


def script(name):
    """A script with everything that it needs from the library."""
    text = read('scripts', name + '.py')
    tree, lines = ast.parse(text), text.split('\n')
    parts, known = library()
    own = set().union(*(defined(n) for n in tree.body))
    wanted, imports, drop = set(), {}, set()
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module in LIBRARIES:
            wanted |= {a.name for a in n.names}
            drop |= set(range(n.lineno - 1, n.end_lineno))
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            imports.update(imported(n))
            drop |= set(range(n.lineno - 1, n.end_lineno))
    asked = set(wanted)
    size = -1
    while size != len(wanted):
        size = len(wanted)
        for has, uses, _ in parts:
            if has & wanted:
                wanted |= uses & set().union(*(p[0] for p in parts))
    used = [p for p in parts if p[0] & wanted]
    missing = asked - set().union(set(), *(p[0] for p in used))
    clash = own & set().union(set(), *(p[0] for p in used))
    if missing or clash:
        raise SystemExit('%s: not in the libraries: %s; defined twice: %s' % (name, sorted(missing), sorted(clash)))
    for _, uses, _ in used:
        imports.update({k: known[k] for k in uses & set(known)})
    first = next(n for n in tree.body if isinstance(n, ast.Expr))          # the docstring
    head = '\n'.join(lines[:first.end_lineno]) + '\n'
    body = '\n'.join(l for i, l in enumerate(lines) if i >= first.end_lineno and i not in drop).strip('\n')
    plain = sorted(v for v in imports.values() if not re.search(r'numpy|bpy|mathutils', v))
    extra = sorted(v for v in imports.values() if re.search(r'numpy|bpy|mathutils', v))
    shared = '\n\n'.join(('\n' if t.startswith(('class', 'def')) else '') + t for _, _, t in used)
    shared = re.sub(r'(?m)^([A-Z_]+ = .*)\n\n(?=[A-Z_]+ = )', r'\1\n', shared)
    return head + NOTE + '\n'.join(plain) + ('\n\n' + '\n'.join(extra) if extra else '') + ('\n\n\n' if (shared or body).lstrip('\n').startswith(('def', 'class')) else '\n\n') + (shared.strip('\n') + '\n\n\n' if shared else '') + body + '\n'


def quoted(text):
    if "'''" in text or text.endswith("'") or text.endswith('\\'):
        raise SystemExit("an embedded file must not contain ''' or end with ' or \\")
    return "r'''" + text + "'''"


def writer(name):
    files, what = WRITERS[name]
    text = ('#!/usr/bin/env python3\n"""Writes %s of the 3D viewer into the folder of the user.   python3 %s.py home\n\n'
            'home: the folder with models/. Run write_page.py, write_scene.py, write_rooms.py and write_server.py, then\nopen_viewer.py, which checks and starts it all.\n"""\n%simport os\nimport sys\n\nFILES = {}\n'
            % (what, name, NOTE))
    for f in files:
        text += '\nFILES[%r] = %s\n' % (f, quoted(read('viewer', os.path.basename(f))))
    return text + '''

def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    for name, text in FILES.items():
        path = os.path.join(os.path.abspath(sys.argv[1]), 'viewer', *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.new', 'w', encoding='utf-8', newline='\\n') as f:
            f.write(text)
        os.replace(path + '.new', path)
        print('written: %s, %d bytes' % (path, len(text.encode())))


if __name__ == '__main__':
    main()
'''


def own_files():
    """Which script writes which file, and its checksum: open_viewer.py finds out with it whether something is missing or was changed on the way."""
    return 'OWN = {\n' + ''.join("    '%s': ('%s.py', '%s'),\n" % (f, w, hashlib.sha256(read('viewer', os.path.basename(f)).encode()).hexdigest()) for w, (files, _) in WRITERS.items() for f in files) + '}'


def made():
    """{path in the repository: text}"""
    out = {}
    for name, skill in SCRIPTS.items():
        text = script(name)
        if name == 'open_viewer':
            text = text.replace('OWN = {}', own_files())
        out['skills/%s/scripts/%s.py' % (skill, name)] = text
    for name in WRITERS:
        out['skills/%s/scripts/%s.py' % (VIEWER, name)] = writer(name)
    # SKILL.md is the only thing that an agent has to read to know whether the viewer on the computer of the user is this one.
    opened, guide = 'skills/%s/scripts/open_viewer.py' % VIEWER, 'skills/%s/SKILL.md' % VIEWER
    version = hashlib.sha256(out[opened].encode()).hexdigest()[:12]
    out[guide], n = re.subn(r'--version [0-9a-f]{12}', '--version ' + version, read('..', *guide.split('/')))
    if not n:
        raise SystemExit('%s does not name the version of the viewer' % guide)
    return out


def main():
    bad = []
    for path, text in made().items():
        if path.endswith('.py'):
            ast.parse(text)
        full, size = os.path.join(HERE, '..', *path.split('/')), len(text.encode())
        try:
            with open(full, encoding='utf-8') as f:
                same = f.read() == text
        except FileNotFoundError:
            same = False
        print('%6d bytes  %s%s' % (size, path, '' if same else '   NOT UP TO DATE' if '--check' in sys.argv else '   written'))
        if size > LIMIT:
            bad.append('%s is bigger than %d bytes' % (path, LIMIT))
        if same:
            continue
        if '--check' in sys.argv:
            bad.append(path + ' is not up to date')
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    if bad:
        raise SystemExit('PROBLEM: ' + '; '.join(bad))


if __name__ == '__main__':
    main()
