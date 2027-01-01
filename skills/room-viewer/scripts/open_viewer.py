#!/usr/bin/env python3
"""Starts the 3D viewer and prints its address.   python3 open_viewer.py home [--version V] [--stop] [--files-only] [--foreground]

home: the folder with models/<name>/room.glb. The viewer itself is written into home/viewer by write_page.py, write_scene.py, write_rooms.py and
write_server.py. This program puts itself there too, so the next time home/viewer/open_viewer.py does all of it, as long as the version is the same.
--version: the one that SKILL.md names. It is the checksum of this program, which has the checksums of all other files of the viewer in it.
Large libraries are downloaded once into home/viewer/libraries and checked. The server runs on in the background, only for this computer, and
ends by itself some hours after the last page was closed. --stop ends it now. --files-only: prepares everything and starts nothing.
--foreground: the server runs in this process, for surroundings that end everything a command has started.
Exit codes: 0 fine; 1 failed; 4 run it again outside of the sandbox; 5 another version, or a file of the viewer is missing or was changed;
the output says what to run.
"""
# Complete by itself: run it from anywhere, unchanged.
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import tarfile
import time
import urllib.request


def sandboxed():
    """Without a graphics card Blender crashes at the start on a Mac, and the sandbox of Codex has none. Codex sets this variable for what runs in it."""
    return sys.platform == 'darwin' and os.environ.get('CODEX_SANDBOX') == 'seatbelt'


OWN = {
    'page/index.html': ('write_page.py', '37224debfef04fc5951c2978545f0021e7922853659381c1319426b07e6c4480'),
    'page/viewer.js': ('write_page.py', 'f30f02566d296f07e7730fa9373d609b5f6e282dff33fed353631f856cc0f22f'),
    'page/scene.js': ('write_scene.py', '82193518cc25e0b4ea5d9d5ce717c135e240f88ba03f6923b5f238bccc15b207'),
    'page/model.js': ('write_scene.py', '3bea4ecb6c9e0f3b1de52303a7e70b9e62c881ef328f96f0cd97a1f6d0c948b9'),
    'rooms.py': ('write_rooms.py', '7fe2abef0a8d4b43a8b8ba99ae5a98d883376eeb71b137fd753a790899721746'),
    'server.py': ('write_server.py', '81c06a961ac90cee22a719447fcf32496de81d57d36a6c06b536a2535bca23a1'),
    'render_view.py': ('write_server.py', '42a22df282ec72d6a20e0fba6c68e3913bc03b542fd1ab14968047d43c672e58'),
}
API = 1                 # of the page and the server, see server.py
PORT = 8767             # and the next ones, if it is taken
THREE = '0.182.0'
LIBRARIES = {           # file of the npm package three: SHA-256
    'build/three.module.min.js': '0f860495069067a103d1df99e2bb01260f250e118ed7a50537167412ba195a0a',
    'build/three.core.min.js': 'e5a824c8ec97ee44aeb8ce0ab64664e1dd1777df9d0ab2345b35f9941a9fcf33',
    'examples/jsm/controls/OrbitControls.js': 'c5d5a92da069a9316344b327772486d6c1b78982ad4f2a83b9832e0a47219edd',
    'examples/jsm/loaders/GLTFLoader.js': 'a2d45c28c56774cc789b99154e914c34db3197f9ea2b89fee27600cc2509b14f',
    'examples/jsm/utils/BufferGeometryUtils.js': 'fda7e946b8e0b5ab39b779206589e7a1079a22eb24efb89d7223e03fdfb1f751',
    'LICENSE': 'bfe119ea4fd413f5f7ca3fcd63adb0c4a073ed39daa2fe7d3e6b769e21272601'}
SITES = ('https://cdn.jsdelivr.net/npm/three@%s/' % THREE, 'https://unpkg.com/three@%s/' % THREE)
PACKAGE = 'https://registry.npmjs.org/three/-/three-%s.tgz' % THREE        # 12 MB, only if both sites fail
SANDBOX = ('THE VIEWER WAS NOT STARTED: the sandbox of Codex and ChatGPT on a Mac would end it, or keep it from the browser and from Blender.\n'
           'Run the same command again outside of the sandbox, with the approval of the user.')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def content(path):
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        return b''


def check_me(wanted):
    """This program without changes of line ends, and its version. It must be the wanted one."""
    me = content(os.path.abspath(__file__)).replace(b'\r\n', b'\n').rstrip(b'\n') + b'\n'
    version = sha(me)[:12]
    if wanted and version != wanted:
        print('ANOTHER VERSION: %s is %s, the skill has %s. If this is the one in the folder of the user, run scripts/open_viewer.py of the skill.' % (os.path.abspath(__file__), version, wanted))
        print('If it is that one already, it was changed on the way: write it again, exactly as it is.')
        raise SystemExit(5)
    return me, version


def check_own(folder):
    """Every file must be exactly the one that belongs to this version."""
    bad = {f: script for f, (script, want) in OWN.items() if sha(content(os.path.join(folder, *f.split('/')))) != want}
    if bad:
        print('NOT COMPLETE: %s missing, of another version, or changed on the way.' % ', '.join(sorted(bad)))
        print('Run only these of the skill, exactly as they are, with the same folder: %s. Then this one again.' % ', '.join(sorted(set(bad.values()))))
        raise SystemExit(5)


def download(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'room-viewer'}), timeout=60) as r:
        return r.read()


def libraries(folder):
    """Downloads what is missing. Nothing is kept whose checksum is wrong."""
    top = os.path.join(folder, 'libraries', 'three-' + THREE)
    missing, package, notes = [f for f, want in LIBRARIES.items() if sha(content(os.path.join(top, *f.split('/')))) != want], None, []
    if not missing:
        return print('Libraries: three.js %s is there' % THREE)
    print('Libraries: downloading %d files of three.js %s, once' % (len(missing), THREE), flush=True)
    for f in missing:
        data = None
        for site in SITES if package is None else ():
            try:
                data = download(site + f)
                if sha(data) == LIBRARIES[f]:
                    break
                notes.append('%s has a wrong checksum' % (site + f))
            except OSError as e:
                notes.append('%s: %s' % (site + f, e))
            data = None
        if data is None:
            try:
                package = package or tarfile.open(fileobj=io.BytesIO(download(PACKAGE)), mode='r:gz')
                data = package.extractfile('package/' + f).read()
            except (OSError, KeyError, AttributeError, tarfile.TarError) as e:
                notes.append('%s: %s' % (PACKAGE, e))
        if data is None or sha(data) != LIBRARIES[f]:
            raise SystemExit('FAILED: three.js cannot be downloaded. Is this computer online, or does a sandbox keep this command from the internet?\n  ' + '\n  '.join(notes))
        path = os.path.join(top, *f.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.new', 'wb') as out:
            out.write(data)
        os.replace(path + '.new', path)
    print('Libraries: complete, checksums are right%s' % (', from ' + PACKAGE if package else ''))


def ask(port, path, body=None):
    """The answer of a viewer at this port, or None."""
    own = 'http://127.0.0.1:%d' % port
    try:
        r = urllib.request.Request(own + path, data=None if body is None else json.dumps(body).encode(), headers={'Origin': own, 'Content-Type': 'application/json'})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=5) as f:
            return json.loads(f.read())
    except (OSError, ValueError):
        return None


def running(home, folder):
    """(port, what it says about itself) of the viewer of this folder, or None."""
    try:
        port = json.loads(content(os.path.join(folder, 'state', 'server.json')))['port']
    except (ValueError, KeyError, TypeError):
        return None
    about = ask(port, '/api/about')
    return (port, about) if about and os.path.realpath(str(about.get('home'))) == os.path.realpath(home) else None


def stop(home, folder):
    now = running(home, folder)
    if now:
        ask(now[0], '/api/stop', {})
        for _ in range(50):
            if not running(home, folder):
                break
            time.sleep(.2)
        print('The viewer that was running has ended.' if not running(home, folder) else 'The old viewer does not end, process %s.' % now[1].get('pid'))
    return now


def free_port(wanted):
    for port in (wanted, *range(PORT, PORT + 20), 0):
        with socket.socket() as s:
            if os.name != 'nt':         # the same port again directly after the end of the last viewer: a page that is still open finds the new one
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(('127.0.0.1', port))
                return s.getsockname()[1]
            except OSError:
                continue


def start(home, folder, version, port, foreground):
    command = [sys.executable, '-B', os.path.join(folder, 'server.py'), home, str(port), version]
    if foreground:
        print('The viewer: http://127.0.0.1:%d/   It runs as long as this command.' % port, flush=True)
        return subprocess.call(command)
    log = os.path.join(folder, 'viewer.log')
    if os.path.exists(log) and os.path.getsize(log) > 2000000:
        os.replace(log, log + '.old')
    more = dict(creationflags=0x00000008 | 0x00000200) if os.name == 'nt' else dict(start_new_session=True)       # a process of its own, not ended with this one
    with open(log, 'ab') as out:
        p = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=out, stderr=out, **more)
    for _ in range(75):
        about = ask(port, '/api/about')
        if about and about.get('pid') == p.pid:
            return 0
        if p.poll() is not None:
            break
        time.sleep(.2)
    print('FAILED: the viewer did not start (exit code %s). The end of %s:\n%s' % (p.poll(), log, content(log)[-3000:].decode('utf-8', 'replace')))
    if p.poll() is None:
        p.kill()
    return 1


def main():
    arguments = sys.argv[1:]
    wanted = arguments.pop(arguments.index('--version') + 1) if '--version' in arguments[:-1] else None
    places, options = [a for a in arguments if a[:2] != '--'], {a for a in arguments if a[:2] == '--'} - {'--version'}
    if len(places) != 1 or options - {'--stop', '--files-only', '--foreground'}:
        raise SystemExit(__doc__)
    home = os.path.abspath(places[0])
    folder = os.path.join(home, 'viewer')
    if '--stop' in options:
        print('' if stop(home, folder) else 'No viewer is running for this folder.')
        return 0
    me, version = check_me(wanted)
    mine = os.path.join(folder, 'open_viewer.py')
    if content(mine) != me:
        os.makedirs(folder, exist_ok=True)
        with open(mine + '.new', 'wb') as f:
            f.write(me)
        os.replace(mine + '.new', mine)
    check_own(folder)
    print('Files: version %s, complete and unchanged' % version)
    if sandboxed() and '--files-only' not in options:
        print(SANDBOX)
        return 4
    libraries(folder)
    with open(os.path.join(folder, 'viewer.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(api=API, version=version, three=THREE), f)
    if '--files-only' in options:
        print('Files: complete, version %s, in %s' % (version, folder))
        return 0
    now = running(home, folder)
    if now and now[1].get('version') == version and '--foreground' not in options:
        port = now[0]
        print('The viewer is running already.')
    else:
        stop(home, folder)
        port = free_port(now[0] if now else PORT)
        code = start(home, folder, version, port, '--foreground' in options)
        if code or '--foreground' in options:
            return code
        print('Started, version %s. It runs on in the background; its log is %s' % (version, os.path.join(folder, 'viewer.log')))
    print('VIEWER: http://127.0.0.1:%d/' % port)
    rooms = (ask(port, '/api/rooms') or {}).get('rooms', [])
    for r in rooms:
        print('  %s : http://127.0.0.1:%d/#%s' % (r['title'], port, urllib.request.quote(r['id'])))
    if not rooms:
        print('  no rooms yet: nothing in %s' % os.path.join(home, 'models', '<name>', 'room.glb'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
