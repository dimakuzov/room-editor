"""Where everything is kept: <repository>/data, ignored by git.

settings.json   the chosen assistant, the address of the relay
venv/           Python packages for the relay
python/, models/        of the skill room-from-glb: its Python packages, and the models made in a chat
codex/          the program Codex, when the bridge has installed it
rooms/<room>/   room.json, objects.json, history.json, textures/, renders/ (the gallery), views/ (what is outside of the windows),
                photos/ (only when the user keeps them), room.blend, viewer.glb
state/          pairing.json, relay.json and connectors.json (keys and sign-ins), sessions/<room>.json, codex/ (own sign-in
                of Codex), the last system prompts
control/        questions of service.py and answers of the bridge
control-pages/  the pages with the QR code and with the code for chats
view/           of the 3D viewer: selection, saved views, the last view for a picture made in the chat
events.json, events-told        what service.py watch and news tell, and the number of the last one told
start.log       what the bridge in the background says before bridge.log is open
work/           the directories in which the assistant works. Nothing else is there, above all no keys
deleted/        rooms deleted on the phone
bridge.log
"""
import json
import logging
import os
import re
import shutil
import time

DATA = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data'))
OLD = os.path.expanduser('~/RoomViewerBridge')         # until December 2026
log = logging.getLogger('bridge')


def folder(*path):
    p = os.path.join(*path)
    os.makedirs(p, mode=0o700, exist_ok=True)
    return p


def _first_version(old):
    """Room name of the very first version, which kept a single room directly in the state directory."""
    try:
        with open(os.path.join(old, 'state', 'objects.json'), encoding='utf-8') as f:
            name = json.load(f)['room']
        if re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}', name):
            return name
        raise ValueError('bad room name')
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.error('MOVE the room of the first version is unreadable and stays where it is: %s', e)


def migrate(old, data):
    """Copies everything from the old place once. The originals are not touched. Returns True when something was copied.
    The state comes last: as long as it is missing in `data`, the copy counts as not done and is repeated."""
    if os.path.exists(os.path.join(data, 'state', 'pairing.json')) or not os.path.exists(os.path.join(old, 'state', 'pairing.json')):
        return False
    folder(data)
    new, state = os.path.join(data, '.moving'), os.path.join(old, 'state')
    if os.path.exists(new):
        shutil.rmtree(new)
    log.info('MOVE copying everything from %s to %s', old, data)
    rooms, sessions = folder(new, 'rooms'), folder(new, 'state', 'sessions')
    for name in ('pairing.json', 'connectors.json'):
        if os.path.exists(os.path.join(state, name)):
            shutil.copy2(os.path.join(state, name), os.path.join(new, 'state', name))

    def session(source, room):
        if os.path.exists(source):
            shutil.copy2(source, os.path.join(sessions, room + '.json'))
    for room in sorted(os.listdir(os.path.join(state, 'rooms'))) if os.path.isdir(os.path.join(state, 'rooms')) else []:
        source = os.path.join(state, 'rooms', room)
        if os.path.isdir(source):
            shutil.copytree(source, os.path.join(rooms, room), ignore=shutil.ignore_patterns('session.json', '*.tmp'))
            session(os.path.join(source, 'session.json'), room)
    first = _first_version(old)
    if first and not os.path.exists(os.path.join(rooms, first, 'objects.json')):
        shutil.copy2(os.path.join(state, 'objects.json'), os.path.join(folder(rooms, first), 'objects.json'))
        session(os.path.join(state, 'session.json'), first)
    if os.path.isdir(os.path.join(state, 'deleted')):
        shutil.copytree(os.path.join(state, 'deleted'), os.path.join(new, 'deleted'))
    for kind in ('renders', 'photos'):
        source = os.path.join(old, kind)
        for name in sorted(os.listdir(source)) if os.path.isdir(source) else []:
            m = re.fullmatch(r'(.+)_(\d{8}_\d{6})', name) if kind == 'photos' else None
            room, rest = (m.group(1), (kind, m.group(2))) if m else (name, (kind,))
            if os.path.isdir(os.path.join(rooms, room)) and os.path.isdir(os.path.join(source, name)):
                shutil.copytree(os.path.join(source, name), os.path.join(rooms, room, *rest))
            else:
                log.info('MOVE %s belongs to no room any more and stays where it is', os.path.join(source, name))
    names = sorted(os.listdir(rooms))
    for name in ('rooms', 'deleted', 'state'):
        source, target = os.path.join(new, name), os.path.join(data, name)
        if os.path.exists(source):
            if os.path.exists(target):
                os.replace(target, '%s.before_move_%s' % (target, time.strftime('%Y%m%d_%H%M%S')))
            os.replace(source, target)
    shutil.rmtree(new, True)
    log.info('MOVED %d rooms (%s), pairing and chat sign-ins. The old folder %s is unchanged and not used any more; delete it when everything works.', len(names), ', '.join(names), old)
    return True
