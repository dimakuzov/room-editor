"""The chat connector: a remote MCP server (Streamable HTTP) with which Claude or ChatGPT edits the rooms outside of the app.

Speaks the stateless protocol 2026-07-28 and the older versions that start with `initialize`. Every request needs a token
from oauth.py. The tools use the same strict validation and the same store as the voice commands; there is no other way in.
"""
import base64
import json
import logging
import math
import os
import re
import threading
import time
import urllib.parse
import uuid

import geometry
import oauth
import plan
import structure
from oauth import OAuthError, form
from objects import is_number, loads, surface_ids, tidy
from rooms import area

MODERN, LEGACY = '2026-07-28', ('2025-11-25', '2025-06-18', '2025-03-26')
SERVER = dict(name='room-viewer', title='Room Viewer', version='1.0.0')
MAX_SMALL, MAX_CALL = 16384, 400000         # bytes of a request; the big limit only with a valid token
MAX_ANSWER = 90000                          # characters of one tool result
CALLS_PER_MINUTE, MAX_PARALLEL, PREVIEW_WAIT = 60, 4, 45
META = 'io.modelcontextprotocol/'
GIVEN = dict(voice='by voice in the app', chat='in a chat', scan='from the photos of the scan')
log = logging.getLogger('bridge')

INSTRUCTIONS = ('Room Viewer holds 3D models of real rooms of the user, which the user sees on an iPhone. Use it to look at a room and to add, change or remove furniture, '
                'wall and floor coverings, cornices, baseboards and door looks, and to correct the walls, doors and windows of the room itself. Start with list_rooms, then get_room, which also explains how to write changes. Send them with apply_changes.')


def schema(required=(), **properties):
    return dict(type='object', properties=properties, required=list(required), additionalProperties=False)


ROOM = dict(type='string', description='Room id from list_rooms')
POINT = dict(type='array', items=dict(type='number'), minItems=3, maxItems=3)
BY_ID = 'Keys are ids from get_room; null restores the original.'
CHANGES = schema(
    upsert=dict(type='array', maxItems=60, description='Complete objects, new or changed', items=schema(('id', 'name', 'anchor', 'parts'), id=dict(type='string'), name=dict(type='string'),
                anchor=dict(type='object', description='Where the object is attached, see the guide'), parts=dict(type='array', maxItems=80, items=dict(type='object')),
                fixed=dict(type='boolean'), material=dict(type='string'), covers=dict(type='string', enum=['window'], description='For curtains, blinds and their rods'), product=dict(type='string', description='Only when the user has named a product'))),
    remove=dict(type='array', items=dict(type='string'), description='Ids of objects to remove'),
    surfaces=dict(type='object', description='Coverings of walls and "floor". ' + BY_ID), cornice=dict(type='object', description=BY_ID), baseboard=dict(type='object', description=BY_ID),
    doors=dict(type='object', description=BY_ID),
    room=dict(type=['object', 'string'], description='Changes of the room itself: outline, move, height, partitions, openings, see the guide; or "scanned" to restore the room as it was scanned'))


def tool(name, title, description, inputs, read=True, destructive=False, idempotent=True):
    scope = 'rooms:read' if read else 'rooms:write'
    return dict(name=name, title=title, description=description, inputSchema=inputs,
                annotations=dict(title=title, readOnlyHint=read, destructiveHint=destructive, idempotentHint=idempotent, openWorldHint=False),
                _meta=dict(securitySchemes=[dict(type='oauth2', scopes=[scope])]))


TOOLS = [
    tool('list_rooms', 'List rooms', 'Lists the rooms of the user with id, title and size.', schema()),
    tool('get_room', 'Read a room',
         'Returns the guide for writing changes, the geometry of the room, all objects, coverings, trims and doors, the revision and the last commands given in the app or in a chat. '
         'Call it before the first change in a conversation and whenever the room may have changed since.',
         schema(('room',), room=ROOM, guide=dict(type='boolean', description='false leaves out the guide and the geometry when you have read them in this conversation. Default true.'),
                objects=dict(type='array', maxItems=60, items=dict(type='string'), description='Only these objects, in full. Needed only when an object came shortened.'))),
    tool('render_preview', 'Preview picture',
         'Returns a small rendered picture of the room as it is now. Needs Blender on the computer of the user. It can take more than a minute: when the answer says that it is not ready yet, call again with the same arguments.',
         schema(('room',), room=ROOM, position=dict(POINT, description='Eye point [x, y, z] in metres inside the room, y about 1.5. Leave out both points for an automatic view.'),
                look_at=dict(POINT, description='Point [x, y, z] in the middle of the picture'))),
    tool('make_plan', 'Plan as PDF',
         'Draws a PDF to scale from the numbers of the room: dimensioned floor plan with area, sections with the elevations of all walls, and a list of the objects with sizes. '
         'Takes a second. The file appears in the app of the user under Render, where it can be opened, shared and deleted. Use it when the user asks for a plan, drawing, section or dimensions on paper.',
         schema(('room',), room=ROOM), read=False, idempotent=False),
    tool('apply_changes', 'Change a room',
         'Changes objects, coverings, trims or doors of a room, or the room itself: walls, partitions, doors, windows, passages, height. The result appears on the phone of the user within seconds. The format of "changes" is explained in the guide that get_room returns. '
         'Everything is checked strictly; if there are errors, nothing is changed and you get the list.',
         schema(('room', 'revision', 'changes', 'request', 'summary'), room=ROOM, revision=dict(type='string', description='The revision from your last get_room or apply_changes'), changes=CHANGES,
                request=dict(type='string', maxLength=1000, description='What the user asked for, short, in the words of the user. Shown in the history of the app.'),
                summary=dict(type='string', maxLength=2000, description='What you did, one or two plain sentences in the language of the user. Shown in the history of the app.')),
         read=False, destructive=True, idempotent=False),
    tool('undo_last_change', 'Undo the last change', 'Takes back the last change of a room, made in a chat or by a voice command. Can be repeated for up to five changes. Does not take back what the user moved or removed by hand.',
         schema(('room',), room=ROOM), read=False, destructive=True, idempotent=False)]


class ToolError(Exception):
    """A text for the model, which can correct its call."""


def plain(text, limit):
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())[:limit]


def shorter(o):
    lo, hi = geometry.bounds(o['parts'])
    return dict(id=o['id'], name=o['name'], anchor=o['anchor'], parts='%d parts left out, call get_room with "objects"' % len(o['parts']),
                size=[round(b - a, 3) for a, b in zip(lo, hi)], colors=sorted({p['color'] for p in o['parts']})[:6])


class Connector:
    def __init__(self, bridge, auth):
        self.bridge, self.auth = bridge, auth
        self.slots, self.lock, self.calls, self.pictures = threading.BoundedSemaphore(MAX_PARALLEL), threading.Lock(), {}, {}
        self.refused_logged = 0.0

    # --- HTTP ---

    @staticmethod
    def owns(target):
        path = target.split('?', 1)[0]
        return path == '/mcp' or path.startswith(('/oauth/', '/.well-known/'))

    def handle(self, method, target, headers, read):
        """read(limit) returns the body, or None when it is bigger. Returns (status, headers, bytes)."""
        try:
            return self._route(method, target, headers, read)
        except OAuthError as e:
            return self._json(e.status, dict(error=e.error, error_description=str(e)))
        except (ValueError, RecursionError) as e:
            log.info('CONNECTOR bad request %s: %s', target[:60].split('?')[0], e)
            return self._json(400, dict(error='invalid_request'))

    @staticmethod
    def _json(status, d, **headers):
        return status, dict({'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}, **headers), b'' if d is None else json.dumps(d, ensure_ascii=False).encode()

    def _route(self, method, target, headers, read):
        path, _, query = target.partition('?')
        a = self.auth
        if a.base is None:
            return self._json(503, dict(error='temporarily_unavailable'))
        if path == '/mcp':
            return self._mcp(method, headers, read)
        documents = {'/.well-known/oauth-protected-resource': a.resource_metadata, '/.well-known/oauth-protected-resource/mcp': a.resource_metadata,
                     '/.well-known/oauth-authorization-server': a.server_metadata}
        if path in documents and method in ('GET', 'HEAD'):
            return self._json(200, documents[path]())
        if path == '/oauth/authorize' and method == 'GET':
            return self._authorize(form(query))
        if path in ('/oauth/authorize', '/oauth/token', '/oauth/register', '/oauth/revoke') and method == 'POST':
            body = read(MAX_SMALL)
            if body is None:
                return self._json(413, dict(error='invalid_request'))
            text = body.decode('utf-8')
            if path == '/oauth/register':
                return self._json(201, a.register(text))
            d = form(text)
            if path == '/oauth/authorize':
                return self._authorize(d, True)
            if path == '/oauth/token':
                return self._json(200, a.token(d), Pragma='no-cache')
            a.revoke(d)
            return self._json(200, {})
        return self._json(404, dict(error='not_found'))

    def _authorize(self, d, submitted=False):
        def show(status, content):
            headers, body = content
            return status, dict(headers, **{'Cache-Control': 'no-store'}), body

        def back(address):
            return 303, {'Location': address, 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}, b''
        try:
            error, scopes = self.auth.check_request(d)
        except OAuthError as e:
            return show(e.status, oauth.page('<h1>This cannot be connected</h1><p>%s.</p>' % oauth.html.escape(str(e))))
        if error:
            log.warning('CONNECTOR authorization request refused: %s', error)
            return back(self.auth.answer(d, error=error))
        if not submitted:
            log.info('CONNECTOR %s asks for access. If this is you, press c and Enter here and type the code into the page.', oauth.app_name(d['redirect_uri'], d['client_id']))
            return show(200, oauth.consent_page(d, scopes))
        if d.get('do') == 'cancel':
            return back(self.auth.answer(d, error='access_denied'))
        address, problem = self.auth.approve(d, scopes)
        return back(address) if address else show(200, oauth.consent_page(d, scopes, problem))

    def _mcp(self, method, headers, read):
        origin = headers.get('Origin')
        if origin is not None and origin not in (self.auth.base, 'https://claude.ai', 'https://claude.com', 'https://chatgpt.com'):
            log.warning('CONNECTOR refused, request from the web page %r', origin[:80])
            return self._json(403, dict(error='forbidden'))
        grant = self.auth.grant(headers)
        body = read(MAX_CALL if grant else MAX_SMALL)       # nothing big is read from strangers
        if not grant:
            had = bool(headers.get('Authorization'))
            if time.time() - self.refused_logged > 10:
                self.refused_logged = time.time()
                log.info('CONNECTOR request without access: %s', 'the token is unknown or expired' if had else 'no token, the sign-in starts')
            return self._json(401, dict(error='invalid_token'), **{'WWW-Authenticate': self.auth.challenge(*(('invalid_token', 'The access token is unknown or expired') if had else ()))})
        if method != 'POST':
            return self._json(405, dict(error='method_not_allowed'), Allow='POST')
        if body is None:
            return self._json(413, dict(error='too_large'))
        with self.lock:
            now = time.time()
            recent = self.calls[grant['id']] = [t for t in self.calls.get(grant['id'], []) if now - t < 60]
            if len(recent) >= CALLS_PER_MINUTE:
                log.warning('CONNECTOR %s: more than %d calls per minute', grant['app'], CALLS_PER_MINUTE)
                return self._json(429, dict(error='too_many_requests'), **{'Retry-After': '20'})
            recent.append(now)
        if not self.slots.acquire(blocking=False):
            return self._json(503, dict(error='busy'), **{'Retry-After': '5'})
        try:
            return self._rpc(grant, headers, body)
        finally:
            self.slots.release()

    # --- JSON-RPC ---

    def _rpc(self, grant, headers, body):
        def error(status, code, message, **data):
            return self._json(status, dict(dict(jsonrpc='2.0', error=dict(dict(code=code, message=message), **(dict(data=data) if data else {}))), **(dict(id=rid) if rid is not None else {})))
        rid = None
        try:
            m = loads(body.decode('utf-8'))
        except (ValueError, RecursionError):
            return error(400, -32700, 'Parse error')
        if not isinstance(m, dict) or m.get('jsonrpc') != '2.0' or not isinstance(m.get('method'), str) or not isinstance(m.get('params', {}), dict):
            return error(400, -32600, 'Invalid request')
        name, params = m['method'], m.get('params', {})
        if 'id' not in m:
            return 202, {}, b''             # notifications, for example notifications/initialized
        rid = m['id']
        if isinstance(rid, bool) or not isinstance(rid, (str, int)):
            rid = None
            return error(400, -32600, 'Invalid request id')
        meta, version = params.get('_meta'), headers.get('MCP-Protocol-Version')
        asked = meta.get(META + 'protocolVersion') if isinstance(meta, dict) else None
        modern = asked is not None or version == MODERN or name == 'server/discover'
        if modern:
            for wrong in self._header_errors(headers, name, params, asked, version):
                return error(400, -32020, 'Header mismatch: ' + wrong)
            if asked != MODERN:
                return error(400, -32022, 'Unsupported protocol version', supported=[MODERN, *LEGACY], requested=str(asked)[:40])
            if not isinstance(meta.get(META + 'clientCapabilities'), dict):
                return error(400, -32602, 'Missing _meta %sclientCapabilities' % META)
        elif name != 'initialize' and version is not None and version not in LEGACY:
            return error(400, -32022, 'Unsupported protocol version', supported=[MODERN, *LEGACY], requested=version[:40])

        def result(d, **cache):
            if modern:
                d = dict(d, resultType='complete', _meta={META + 'serverInfo': SERVER}, **cache)
            return self._json(200, dict(jsonrpc='2.0', id=rid, result=d))
        if name == 'initialize' and not modern:
            v = params.get('protocolVersion')
            log.info('CONNECTOR %s starts, client %s, protocol %s', grant['app'], plain(json.dumps(params.get('clientInfo')), 100), plain(str(v), 20))
            return result(dict(protocolVersion=v if v in LEGACY else LEGACY[0], capabilities=dict(tools={}), serverInfo=SERVER, instructions=INSTRUCTIONS))
        if name == 'server/discover' and modern:
            return result(dict(supportedVersions=[MODERN, *LEGACY], capabilities=dict(tools={}), instructions=INSTRUCTIONS), ttlMs=3600000, cacheScope='private')
        if name == 'ping' and not modern:
            return result({})
        if name == 'tools/list':
            return result(dict(tools=TOOLS), ttlMs=300000, cacheScope='private')
        if name == 'tools/call':
            t = next((t for t in TOOLS if t['name'] == params.get('name')), None)
            if not t or not isinstance(params.get('arguments', {}), dict):
                return error(400 if modern else 200, -32602, 'Unknown tool or bad arguments')
            need = t['_meta']['securitySchemes'][0]['scopes'][0]
            if need not in grant['scopes']:
                return self._json(403, dict(error='insufficient_scope'), **{'WWW-Authenticate': self.auth.challenge('insufficient_scope', 'This tool changes rooms', ' '.join(oauth.SCOPES))})
            return result(self.call(grant, t, params.get('arguments', {})))
        return error(404 if modern else 200, -32601, 'Method not found')

    @staticmethod
    def _header_errors(headers, name, params, asked, version):
        def decoded(v):
            m = re.fullmatch(r'=\?base64\?([A-Za-z0-9+/=]*)\?=', v or '')
            try:
                return base64.b64decode(m.group(1), validate=True).decode('utf-8') if m else v
            except ValueError:
                return None
        if version is None or version != asked:
            yield 'MCP-Protocol-Version does not match _meta'
        if headers.get('Mcp-Method') != name:
            yield 'Mcp-Method does not match the method'
        if name == 'tools/call' and (decoded(headers.get('Mcp-Name')) is None or decoded(headers.get('Mcp-Name')) != params.get('name')):
            yield 'Mcp-Name does not match the name'

    # --- tools ---

    def call(self, grant, t, a):
        started, name = time.time(), t['name']
        try:
            s = t['inputSchema']
            errors = ['missing argument "%s"' % k for k in s['required'] if k not in a] + ['unknown argument "%s"' % str(k)[:40] for k in a if k not in s['properties']]
            kinds = dict(string=str, boolean=bool, array=list, object=dict)
            errors += ['"%s" must be of type %s' % (k, s['properties'][k]['type']) for k, v in a.items() if k in s['properties'] and not isinstance(v, kinds[s['properties'][k]['type']])]
            if errors:
                raise ToolError('; '.join(errors[:10]))
            content = getattr(self, '_' + name)(grant, a)
            log.info('CONNECTOR %s: %s %s, %.1f s', grant['app'], name, a.get('room', ''), time.time() - started)
            return dict(content=content, isError=False)
        except ToolError as e:
            log.info('CONNECTOR %s: %s refused: %s', grant['app'], name, str(e)[:600])
            text = str(e)
        except Exception:
            log.exception('CONNECTOR %s failed', name)
            text = 'Something went wrong on the computer of the user, the log on the computer says why.'
        return dict(content=[dict(type='text', text=text)], isError=True)

    LOCAL = ('list_rooms', 'get_room', 'apply_changes', 'undo_last_change', 'make_plan')

    def local(self, d):
        """The same tools for an assistant that works in the folder of this project on this computer, through service.py. No sign-in and no Tailscale: who
        can write into data/control is the user of this computer. {"what": "tool", "name", "arguments"} -> {"text"} or {"error"}"""
        name, a = d.get('name'), d.get('arguments')
        if name not in self.LOCAL or not isinstance(a, dict):
            return dict(error='The tools are: %s. The arguments must be a JSON object.' % ', '.join(self.LOCAL))
        r = self.call(dict(app='Chat on the computer', scopes=oauth.SCOPES), next(t for t in TOOLS if t['name'] == name), a)
        text = '\n\n'.join(c['text'] for c in r['content'])
        return dict(error=text) if r['isError'] else dict(text=text)

    @staticmethod
    def _text(d):
        return dict(type='text', text=d if isinstance(d, str) else json.dumps(d, ensure_ascii=False))

    def _space(self, a):
        s = self.bridge.spaces.get(a['room'])
        if s is None:
            raise ToolError('There is no room "%s". Call list_rooms.' % a['room'][:40])
        return s

    def _list_rooms(self, grant, a):
        with self.bridge.lock:
            rooms = [dict(id=s.id, title=s.meta.get('title'), area_m2=round(area(s.data['floor']), 1), height_m=round(s.room.height, 2), objects=len(s.store.objects)) for s in self.bridge.spaces.values()]
        note = '' if rooms else 'There are no rooms yet. The user has to open a room once in the app on the phone while the computer is connected.'
        return [self._text(dict(rooms=rooms, **(dict(note=note) if note else {})))]

    def _get_room(self, grant, a):
        with self.bridge.lock:
            s = self._space(a)
            s.remember()
            store, objects, only = s.store, s.store.objects, a.get('objects')
            if only is not None:
                unknown = [str(i)[:40] for i in only if not isinstance(i, str) or i not in objects]
                if unknown:
                    raise ToolError('no such object: ' + ', '.join(unknown))
                listed, left = [], MAX_ANSWER
                for o in (objects[i] for i in only):
                    left -= len(json.dumps(o))
                    if left < 0 and listed:
                        raise ToolError('too many objects for one answer, ask for fewer')
                    listed.append(o)
                return [self._text(dict(room=s.id, revision=s.revision, objects=listed))]
            # Big rooms: the objects with the most parts are shortened until the answer fits.
            sizes = {i: len(json.dumps(o)) for i, o in objects.items()}
            total, short = sum(sizes.values()), set()
            for i in sorted(sizes, key=sizes.get, reverse=True):
                if total <= MAX_ANSWER:
                    break
                short.add(i)
                total -= sizes[i] - 400
            state = dict(room=s.id, structure=structure.describe(s.data), title=s.meta.get('title'), revision=s.revision, voice_command_running=self.bridge.busy_room == s.id,
                         objects=[shorter(o) if i in short else o for i, o in objects.items()], coverings=store.surfaces, original_looks={k: dict(color=v['color'], material=v['material']) for k, v in store.looks.items()}, cornices_and_baseboards=store.trims, doors=store.doors,
                         note='Coverings and doors that are not listed are original.',
                         last_commands=[dict(time=time.strftime('%Y-%m-%d %H:%M', time.localtime(x['time'])), given=GIVEN.get(x.get('source'), GIVEN['voice']),
                                             request=x['text'], answer=x['reply'], state=x['state']) for x in s.history[-10:]])
            return ([self._text(self.bridge.guide(s, 'chat'))] if a.get('guide', True) else []) + [self._text(state)]

    def _apply_changes(self, grant, a):
        changes, request, summary = tidy(a['changes']), plain(a['request'], 1000), plain(a['summary'], 2000)
        if not request or not summary:
            raise ToolError('"request" and "summary" must not be empty')
        with self.bridge.lock:
            s = self._space(a)
            self._free(s)
            m = re.fullmatch(r'([0-9a-f]{8})\.(\d{1,12})', a['revision'])
            if not m or m.group(1) != s.store.epoch[:8] or int(m.group(2)) > s.store.rev:
                raise ToolError('The revision does not belong to this room. Call get_room and use its revision.')
            changes, errors = s.store.check(changes)
            if errors:
                raise ToolError('Nothing was changed, "changes" has errors:\n- ' + '\n- '.join(e.replace('changes.json', 'changes') for e in errors))
            if not any(changes.values()):
                raise ToolError('"changes" is empty, nothing was changed.')
            before = s.seen.get(int(m.group(2)))
            conflicts = s.store.conflicts(changes, int(m.group(2)), before)
            if conflicts:
                raise ToolError('Nothing was changed. These were changed by the user or another command after you have read the room: %s. Call get_room with guide=false and decide again.' % ', '.join(conflicts))
            s.store.apply(changes, before or {}, dict(source='chat', text=request))
            self._note(s, grant, request, summary)
            s.outside |= {o['id'] for o in changes.get('upsert', [])} | set(changes.get('remove', [])) | {k for g in ('surfaces', 'cornice', 'baseboard', 'doors') for k in changes.get(g, {})} | ({'the walls and openings of the room'} if 'room' in changes else set())
            s.remember()
            log.info('CHAT APPLIED in "%s" (%s): objects %s, removed %s, other %s; "%s"', s.id, grant['app'], [o['id'] for o in changes.get('upsert', [])], changes.get('remove', []),
                     json.dumps({k: v for k, v in changes.items() if k not in ('upsert', 'remove', 'room')})[:1500], request)
            kept = [o['id'] for o in changes.get('upsert', []) if s.store.objects[o['id']]['anchor'] != o['anchor']]
            notes = ['The user had moved these by hand, their new place was kept: ' + ', '.join(kept)] if kept else []
            if 'room' in changes:
                notes.append('The room itself has changed. What hangs on a moved wall has moved with it. Its structure now: ' + json.dumps(structure.describe(s.data), ensure_ascii=False))
            return [self._text(dict(done=True, revision=s.revision, **(dict(note=' '.join(notes)) if notes else {})))]

    def _make_plan(self, grant, a):
        with self.bridge.lock:
            s = self._space(a)
            try:
                name = plan.save(s)
            except Exception:
                log.exception('PLAN of "%s" FAILED', s.id)
                raise ToolError('The plan could not be drawn, the log on the computer says why.')
            log.info('CHAT PLAN of "%s" (%s)', s.id, grant['app'])
            return [self._text(dict(done=True, file=os.path.join('data', 'rooms', os.path.basename(s.path), 'renders', name), in_app='Tools, Render, the list at the top right, at the top of the renders of this room', revision=s.revision,
                                    note='Dimensions come from a phone scan and must be checked on site. Wall thickness was not measured and is drawn by convention.'))]

    def _undo_last_change(self, grant, a):
        with self.bridge.lock:
            s = self._space(a)
            self._free(s)
            done, error = s.store.undo()
            if error:
                raise ToolError('Nothing was undone: %s.' % error)
            self._note(s, grant, 'Undo', 'Taken back: ' + done['text'][:1900])
            s.remember()
            log.info('CHAT UNDO in "%s" (%s): "%s"', s.id, grant['app'], done['text'])
            return [self._text(dict(done=True, revision=s.revision, undone=dict(request=done['text'], given=GIVEN.get(done['source'], GIVEN['voice']))))]

    def _free(self, s):
        if self.bridge.busy_room == s.id:
            raise ToolError('Nothing was changed: a voice command is being carried out in this room. Wait about half a minute, call get_room with guide=false and try again.')

    @staticmethod
    def _note(s, grant, request, reply):
        cid = 'chat-' + uuid.uuid4().hex
        s.add_entry(cid, request, source='chat', app=grant['app'])
        s.finish_entry(cid, 'done', reply)

    def _render_preview(self, grant, a):
        b, view = self.bridge, None
        with b.lock:
            s = self._space(a)
            if ('position' in a) != ('look_at' in a):
                raise ToolError('Give both position and look_at, or none of them.')
            if 'position' in a:
                p, q = a['position'], a['look_at']
                if not all(len(v) == 3 and all(is_number(x, -100, 100) for x in v) for v in (p, q)) or math.dist(p, q) < 0.05:
                    raise ToolError('position and look_at must be two different points [x, y, z]')
                if not geometry.inside(s.room.free, p[0], p[2]) or not 0.1 < p[1] < s.room.height - 0.05:
                    raise ToolError('position must be inside the room: y between 0.1 and %.2f, x and z within the free floor' % (s.room.height - 0.05))
                d = math.dist(p, q)
                view = dict(position=p, direction=[(y - x) / d for x, y in zip(p, q)], fov=62, aspect=1.4)
            r, key = b.previews, (s.id, s.revision, json.dumps(view))
            running = r.job and r.job['state'] == 'running'
            if self.pictures.get('key') != key or r.job is not self.pictures.get('job') or (not running and r.job['state'] != 'done'):
                if running or (b.renderer.job and b.renderer.job['state'] == 'running'):
                    raise ToolError('Blender is still busy with another picture, try again in a minute.')
                problem = r.start(s, 'preview', view, samples=24)
                if problem:
                    raise ToolError('No picture is possible: ' + problem)
                self.pictures = dict(key=key, job=r.job, thread=r.thread)
            job, thread = r.job, self.pictures['thread']
        thread.join(PREVIEW_WAIT)
        if job['state'] == 'running':
            return [self._text('The picture is not ready yet, %d %% done. Call render_preview again with the same arguments.' % (job['progress'] * 100))]
        path = r.files.get(job['id'])
        if job['state'] != 'done' or not path:
            raise ToolError(job['text'])
        with open(path, 'rb') as f:
            data = f.read()
        self._tidy(os.path.dirname(path))
        return [dict(type='image', data=base64.b64encode(data).decode(), mimeType='image/jpeg'), self._text('The room at revision %s.' % key[1])]

    @staticmethod
    def _tidy(folder):
        """Keeps the last ten previews."""
        files = sorted(f for f in os.listdir(folder) if re.fullmatch(r'\d{8}_\d{6}_[0-9a-f]{4}\.(jpg|json)', f))
        for f in files[:-20]:
            os.remove(os.path.join(folder, f))
