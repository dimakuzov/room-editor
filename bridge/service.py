#!/usr/bin/env python3
"""Runs the bridge in the background of a Mac, without a Terminal window, and starts it at every login. For the assistant that sets
the project up: the user presses nothing here.

    bridge/service.sh start          start now and at every login (LaunchAgent). Ends any other bridge of this computer first
    bridge/service.sh status         what works, what is missing, whether a phone is connected
    bridge/service.sh qr             opens the page with the QR code, to connect another iPhone or a new installation of the app
    bridge/service.sh restart        for example after an update of the program (it also notices that by itself)
    bridge/service.sh stop           until the next login
    bridge/service.sh remove         stop, and no start at login any more. Rooms and pairing stay
    bridge/service.sh assistant codex|claude [--accept-limits]      who answers in the app
    bridge/service.sh limits         what the user has to agree to before ChatGPT is used
    bridge/service.sh sign-in        opens the browser again for the sign-in with ChatGPT
    bridge/service.sh chat | chat-off      opens a page to connect a chat (needs Tailscale) | disconnects all chats
    bridge/service.sh watch [minutes]      waits until something happens on the iPhone, says it in one line and ends. Without news it ends after 60 minutes
    bridge/service.sh news           the same without waiting: what happened since the last time
    bridge/service.sh viewer         address of the 3D viewer, the rooms, what is selected there, and the view that the user wants a picture of
    bridge/service.sh tool NAME [FILE]     reads or changes a room: list_rooms, get_room, apply_changes, undo_last_change, make_plan. FILE has the arguments as JSON, - for stdin
    bridge/service.sh new            the next command starts a new conversation

The LaunchAgent is ~/Library/LaunchAgents/roomviewer.bridge.plist. It removes itself when the folder of the project is gone.
"""
import json
import os
import plistlib
import re
import signal
import subprocess
import sys
import time

import control
import events
from objects import write_atomic
from storage import DATA, folder

LABEL, PORT = 'roomviewer.bridge', 8765
HERE = os.path.dirname(os.path.abspath(__file__))
START = os.path.join(HERE, 'start_bridge.command')
MAC = sys.platform == 'darwin'
# macOS asks for permission, or refuses silently, when a program in the background reads these places.
GUARDED = ('Desktop', 'Documents', 'Downloads', 'Library/Mobile Documents', 'Library/CloudStorage')
# $1: start_bridge.command, $2: this LaunchAgent
RUN = 'if [[ -f "$1" ]]; then exec /bin/zsh "$1" --service; fi; rm -f "$2"; exit 0'


def agent():
    return os.path.expanduser('~/Library/LaunchAgents/%s.plist' % LABEL)


def guarded(path):
    """Name of the protected place in which the path lies, or None."""
    path, home = os.path.realpath(path), os.path.realpath(os.path.expanduser('~'))
    for g in GUARDED:
        if (path + '/').lower().startswith(os.path.join(home, g).lower() + '/'):
            return g
    return 'an external volume' if path.startswith('/Volumes/') else None


def launchctl(*args):
    r = subprocess.run(['launchctl', *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


def domain():
    return 'gui/%d' % os.getuid()


def loaded():
    return launchctl('print', '%s/%s' % (domain(), LABEL))[0] == 0


def installed():
    """The start_bridge.command that starts at login, or None."""
    try:
        with open(agent(), 'rb') as f:
            return plistlib.load(f)['ProgramArguments'][4]
    except (OSError, KeyError, IndexError, ValueError, plistlib.InvalidFileException):
        return None


def listeners():
    """[(process number, command line)] of what listens on the port of the bridge."""
    try:
        out = subprocess.run(['lsof', '-nP', '-iTCP:%d' % PORT, '-sTCP:LISTEN', '-t'], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                             env=dict(os.environ, PATH=os.environ.get('PATH', '') + ':/usr/sbin:/usr/bin')).stdout
        return [(int(p), subprocess.run(['ps', '-ww', '-o', 'command=', '-p', p], capture_output=True, text=True, timeout=30).stdout.strip()) for p in out.split()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def unload():
    """Ends the background bridge, whichever folder it belongs to."""
    if not loaded():
        return
    launchctl('bootout', '%s/%s' % (domain(), LABEL))
    end = time.monotonic() + 30
    while loaded() and time.monotonic() < end:
        time.sleep(0.5)


def clear():
    """Ends a bridge in a Terminal window. An error text or None."""
    for pid, command in listeners():
        if not re.search(r'(^|[ /])bridge\.py( |$)', command):
            return 'Port %d is used by another program (%s). The bridge needs it.' % (PORT, command[:120] or 'process %d' % pid)
        print('Ending the bridge that runs in a window (process %d).' % pid)
        os.kill(pid, signal.SIGTERM)
    end = time.monotonic() + 30
    while listeners():
        if time.monotonic() > end:
            return 'The other bridge does not end. Close its window, then start this again.'
        time.sleep(0.5)
    return None


def start():
    if not MAC:
        return 'Only a Mac can run it in the background this way. Elsewhere:  bridge/start_bridge.command'
    place = guarded(HERE)
    if place:
        name = os.path.basename(os.path.dirname(HERE))
        return ('The project lies in %s. macOS does not let programs in the background read that place reliably. Move the whole folder first, for example to  ~/%s , '
                'then open it there and run this again.' % (place, name))
    old = installed()
    if old and old != START:
        print('Until now the copy in %s was started at login. From now on it is this one; every copy has its own rooms and its own connected iPhone.' % os.path.dirname(os.path.dirname(old)))
    unload()
    error = clear()
    if error:
        return error
    out = os.path.join(folder(DATA), 'start.log')           # only what comes before bridge.log
    open(out, 'w').close()
    os.chmod(out, 0o600)
    os.makedirs(os.path.dirname(agent()), exist_ok=True)
    with open(agent(), 'wb') as f:
        plistlib.dump(dict(Label=LABEL, ProgramArguments=['/bin/zsh', '-c', RUN, 'roomviewer', START, agent()], WorkingDirectory='/', RunAtLoad=True,
                           KeepAlive=dict(SuccessfulExit=False), ThrottleInterval=15, ExitTimeOut=20, ProcessType='Interactive', StandardOutPath=out, StandardErrorPath=out), f)
    launchctl('enable', '%s/%s' % (domain(), LABEL))
    for i in range(10):         # directly after the end of the last one launchd refuses for a moment
        code, text = launchctl('bootstrap', domain(), agent())
        if code == 0 or loaded():
            break
        time.sleep(1)
    else:
        return 'macOS did not start it: %s' % text
    print('Started. It starts at every login from now on.')
    return status(30)


def describe(s):
    """Lines for the assistant, and the exit code: 0 works, 3 something is left to do."""
    t = ['Bridge: %s, %s, folder %s' % (dict(running='running', waiting='waiting, something is missing', checking='getting ready').get(s['phase'], s['phase']), 'in the background' if s['background'] else 'in a Terminal window', s['folder'])]
    todo = list(s['problems'])
    if s['sign_in']:
        todo.append('USER: sign in with ChatGPT on the page in the browser.' + (' If no page has opened, open this one for them: ' + s['sign_in_url'] if s['sign_in_url'] else ''))
    t.append('Assistant: %s%s' % (s['assistant'], '. ' + s['note'] if s['note'] else ''))
    if s['phase'] == 'running':
        t.append('Connection: ' + ('relay %s, %s' % (s['relay'], 'connected' if s['relay_online'] else 'NOT CONNECTED, is the Mac online?') if s['relay'] else 'Tailscale %s' % (s['tailscale'] or 'is starting')))
        if s['phone_needed']:
            todo.append('USER: open the app and point the iPhone at the QR code on the page in the browser. If the page was closed: bridge/service.sh qr')
        else:
            t.append('iPhone: %s, %s' % (s['phone'], 'last heard %d s ago' % s['phone_seen'] if s['phone_seen'] is not None else 'not heard since the start'))
        t.append('Blender: ' + (s['blender'] or 'ready'))
        t.append('Chats: %s%s' % (', '.join(s['chats']) or 'none', ', Tailscale at %s' % s['tailscale'] if s['relay'] and s['tailscale'] else ''))
    if s['changed']:
        t.append('The program has changed since the start. It starts again by itself within a minute or two, or at once with restart.')
    return '\n'.join(t + ['TO DO: ' + x for x in todo]), 3 if todo else 0


def status(wait=0):
    end, last = time.monotonic() + wait, None
    while True:
        s = control.ask(DATA, 'status')
        if s and (s['phase'] in ('running', 'waiting') or s.get('sign_in')) or time.monotonic() > end:
            break
        last = s or last
        time.sleep(1)
    s = s or last
    at_login = installed()
    if s:
        text, code = describe(s)
        print(text)
    else:
        code = 1
        print('Bridge: not running' + (', or not ready to answer yet' if MAC and loaded() else ''))
        for name in ('bridge.log', 'start.log'):
            try:
                with open(os.path.join(DATA, name), encoding='utf-8', errors='replace') as f:
                    lines = f.read()[-4000:].splitlines()[-5:]
                if lines:
                    print('Last lines of data/%s:\n  %s' % (name, '\n  '.join(lines)))
            except OSError:
                pass
    if MAC:
        print('Start at login: ' + ('yes' if at_login == START else 'yes, but another copy: ' + at_login if at_login else 'no'))
    return code


def remote(what, **more):
    r = control.ask(DATA, what, **more)
    if r is None:
        return 'The bridge is not running. Start it with  bridge/service.sh start'
    if r.get('error'):
        return r['error']
    if r.get('note'):
        print(r['note'])
    return 0


def untold():
    """Events that were not printed before. Each one is printed once, whichever command does it."""
    told = os.path.join(DATA, 'events-told')
    d = events.read(DATA)
    try:
        with open(told, encoding='utf-8') as f:
            last = int(f.read())
    except (OSError, ValueError):
        last = 0
    if last > d['last']:            # the folder data was made anew
        last = 0
    new = [e for e in d['events'] if e['n'] > last]
    if new:
        write_atomic(told, str(d['last']))
    return new, d.get('connected', False)


def tell(new):
    words = dict(connected='the iPhone has connected', disconnected='the iPhone has disconnected or does not answer any more', new='a new model was made: %s', changed='the model was changed on the iPhone: %s', asked='the user has pressed Render in the viewer and waits for a picture of this view, see  bridge/service.sh viewer : %s', picture='a render is finished: %s')
    for e in new:
        text = words.get(e['kind'], e['kind'])
        print('EVENT %s: %s' % (time.strftime('%Y-%m-%d %H:%M', time.localtime(e['time'])), text % json.dumps(str(e.get('room')), ensure_ascii=False) if '%s' in text else text), flush=True)
        if e.get('file'):               # deleted on the phone meanwhile?
            print('  show it small: ![Render](<%s>)' % e['file'] if os.path.exists(e['file']) else '  the picture was deleted again', flush=True)


def show_viewer():
    r = control.ask(DATA, 'viewer', 10)
    if not r or not r.get('url'):
        return 'The viewer does not run. ' + ('It starts with the bridge:  bridge/service.sh start' if not r else r.get('error') or 'Its port is taken, data/bridge.log has more. Try again in some seconds.')
    print('Viewer: %s   (%s)' % (r['url'], 'a page is open' if r['open'] else 'no page is open now'))
    for x in r['rooms']:
        print('  %s  %s%s' % (x['id'], json.dumps(x['title'], ensure_ascii=False), ', last open on the iPhone' if x['id'] == r['now'] else ', made in a chat' if x['kind'] == 'chat' else ''))
    if not r['rooms']:
        print('  no rooms yet')
    s, q = r['selection'], r['request']
    if s.get('objects'):
        print('Selected in room %s, %s:' % (s['room'], ago(s['time'])))
        for o in s['objects']:
            print('  %s  id %s, %s m, middle at %s' % (json.dumps(o['name'], ensure_ascii=False), o['id'] or 'none', ' x '.join('%.2f' % v for v in o['size']), [round(v, 2) for v in o['center']]))
    if q:
        print('View for a picture, room %s, %s\nPicture of the view: %s\n--- what the model has in it ---\n%s' % (q['room'], ago(q['time']), q['picture'], q['text']))
    return 0


def ago(t):
    n = max(0, int(time.time() - t))
    return '%d s ago' % n if n < 120 else '%d minutes ago' % (n // 60) if n < 7200 else 'at ' + time.strftime('%Y-%m-%d %H:%M', time.localtime(t))


def tool(more):
    if not more:
        return 'Which tool?  bridge/service.sh tool list_rooms'
    try:
        if len(more) < 2:
            text = '{}'
        elif more[1] == '-':
            text = sys.stdin.read()
        else:
            with open(more[1], encoding='utf-8') as f:
                text = f.read()
        arguments = json.loads(text)
    except (OSError, ValueError) as e:
        return 'The arguments cannot be read: %s' % e
    r = control.ask(DATA, 'tool', 30, name=more[0], arguments=arguments)
    if r is None:
        return 'The bridge is not running. Start it with  bridge/service.sh start'
    if r.get('error'):
        return r['error']
    print(r['text'])
    return 0


def watch(minutes):
    """Ends at the first news, so that an assistant that waits for the end of the command can say it at once."""
    end, look = time.monotonic() + minutes * 60, 0.0
    while True:
        new, connected = untold()
        if new:
            time.sleep(2)           # what belongs together comes together
            tell(new + untold()[0])
            return 0
        if time.monotonic() >= look:
            look = time.monotonic() + 60
            if not control.ask(DATA, 'status', 10) and not (time.sleep(40) or control.ask(DATA, 'status', 10)):       # a restart takes a moment
                print('STOPPED: the bridge is not running. See  bridge/service.sh status')
                return 1
        if time.monotonic() >= end:
            print('NOTHING for %g minutes, the iPhone is %s.' % (minutes, 'connected' if connected else 'not connected'))
            return 0
        time.sleep(1)


def main(args):
    what, more = args[0] if args else 'help', args[1:]
    if what in ('restart', 'stop', 'remove') and MAC:
        ours = installed() == START
        if what == 'restart':
            return start() if ours else 'This copy does not run in the background yet:  bridge/service.sh start'
        if ours or what == 'remove':
            unload()
        elif installed():
            return 'The bridge in the background belongs to another copy: %s' % installed()
        control.ask(DATA, 'stop', 3)        # one in a Terminal window
        if what == 'remove' and os.path.exists(agent()):
            os.remove(agent())
        print('Stopped. It starts again at the next login.' if what == 'stop' and installed() else 'Stopped, and it does not start at login. Rooms and pairing are still there.')
        return 0
    if what == 'start':
        return start()
    if what == 'stop':
        return remote('stop')
    if what == 'status':
        return status()
    if what == 'watch':
        try:
            minutes = float(more[0]) if more else 60
        except ValueError:
            return 'How many minutes?  bridge/service.sh watch 60'
        return watch(max(0.05, min(minutes, 1440)))
    if what == 'news':
        new, connected = untold()
        tell(new)
        print('%sThe iPhone is %s now.' % ('' if new else 'Nothing new. ', 'connected' if connected else 'not connected'))
        return 0
    if what == 'viewer':
        return show_viewer()
    if what == 'tool':
        return tool(more)
    if what == 'limits':
        from model_codex import NOTICE
        print(NOTICE)
        return 0
    if what == 'qr':
        r = remote('qr')
        if r == 0:
            print('The page with the QR code has opened in the browser. It gets new codes for a while and says when the iPhone is connected.')
        return r
    if what in ('assistant', 'sign-in'):
        accept = '--accept-limits' in more
        key = next((k for k in more if not k.startswith('-')), None)
        if what == 'assistant' and key not in ('codex', 'claude'):
            return 'Say which one:  bridge/service.sh assistant codex  or  bridge/service.sh assistant claude'
        from assistants import Settings
        settings = Settings(folder(DATA))
        if accept:
            settings.set(codex_notice=True)
        elif key == 'codex' and settings.values.get('codex_notice') is not True:
            return 'The user has to agree first. Show them the text of  bridge/service.sh limits , ask, and after a yes add --accept-limits.'
        r = remote('assistant', key=key)
        if r != 0:
            return r
        time.sleep(4)
        return status(20)
    if what in ('chat', 'chat-off', 'new'):
        return remote(what)
    print(__doc__)
    return 0 if what in ('help', '--help', '-h') else 2


if __name__ == '__main__':
    result = main(sys.argv[1:])
    if isinstance(result, str):
        print(result)
        result = 1
    sys.exit(result)
