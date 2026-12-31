"""python3 tests/test_connector.py   (OAuth, MCP and the tools of the chat connector; no account and no network needed)"""
import base64, hashlib, http.client, json, os, secrets, sys, time, unittest, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_bridge import ROOM, VIEW, bed, shelf
from test_rooms import Paired, small
import connector, oauth

BASE, CLAUDE, CHATGPT = 'https://mac.example.ts.net', 'https://claude.ai/api/mcp/auth_callback', 'https://chatgpt.com/connector_platform_oauth_redirect'
CIMD = 'https://claude.ai/oauth/mcp-oauth-client-metadata'


class Chat(Paired):
    def setUp(self):
        super().setUp(); self.now, self.fetched = [time.time()], []; self.prepare()
    def prepare(self):
        o = self.o = self.b.oauth; o.base, o.clock, o.fetch = BASE, lambda: self.now[0], self.document
    def document(self, url):
        self.fetched.append(url); return dict(client_id=url, client_name='Claude', redirect_uris=[CLAUDE])
    def http(self, method, path, body=b'', headers=None):
        body = body.encode() if isinstance(body, str) else body
        return self.b.connector.handle(method, path, headers or {}, lambda limit: body if len(body) <= limit else None)
    def form(self, path, d):
        s, h, b = self.http('POST', path, urllib.parse.urlencode(d)); return s, h, json.loads(b) if h.get('Content-Type') == 'application/json' else b.decode()
    def request(self, **k):
        self.verifier = secrets.token_urlsafe(48)
        return {a: b for a, b in dict(dict(client_id=CIMD, redirect_uri=CLAUDE, response_type='code', code_challenge=oauth.b64(hashlib.sha256(self.verifier.encode()).digest()), code_challenge_method='S256',
                state='st&ate', scope='rooms:read rooms:write', resource=BASE + '/mcp'), **k).items() if b is not None}
    def show(self, **k): return self.http('GET', '/oauth/authorize?' + urllib.parse.urlencode(self.request(**k)))
    def authorize(self, q, code=None):
        self.now[0] += 2; return self.form('/oauth/authorize', dict(q, window_code=code or self.o.open_code(), do='connect'))
    def back(self, h): return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(h['Location']).query))
    def exchange(self, q, code, **k): return self.form('/oauth/token', {a: b for a, b in dict(dict(grant_type='authorization_code', code=code, client_id=q['client_id'], redirect_uri=q['redirect_uri'], code_verifier=self.verifier, resource=BASE + '/mcp'), **k).items() if b is not None})
    def refresh(self, t, **k): return self.form('/oauth/token', dict(dict(grant_type='refresh_token', refresh_token=t['refresh_token'], client_id=CIMD), **k))
    def connect(self, **k):
        q = self.request(**k); s, h, _ = self.authorize(q); self.assertEqual(s, 303); s, _, t = self.exchange(q, self.back(h)['code']); self.assertEqual(s, 200, t); self.tokens = t; return t
    def rpc(self, name, params=None, token=None, headers=None, modern=True, rid=1):
        token = token or self.tokens['access_token']; params = dict(params or {}); h = dict(Authorization='Bearer ' + token)
        if modern:
            params['_meta'] = {connector.META + 'protocolVersion': connector.MODERN, connector.META + 'clientCapabilities': {}}; h.update({'MCP-Protocol-Version': connector.MODERN, 'Mcp-Method': name})
            if 'name' in params: h['Mcp-Name'] = params['name']
        h.update(headers or {}); d = dict(jsonrpc='2.0', method=name, params=params)
        if rid is not None: d['id'] = rid
        s, h, b = self.http('POST', '/mcp', json.dumps(d), {k: v for k, v in h.items() if v is not None}); return s, json.loads(b) if b else None
    def code(self, *a, **k): s, d = self.rpc(*a, **k); return s, d['error']['code']
    def tool(self, name, **a):
        s, d = self.rpc('tools/call', dict(name=name, arguments=a)); self.assertEqual(s, 200, d); return d['result']['isError'], d['result']['content']
    def ok(self, name, **a): e, c = self.tool(name, **a); self.assertFalse(e, c); return json.loads(c[-1]['text'])
    def bad(self, name, **a): e, c = self.tool(name, **a); self.assertTrue(e, c); return c[0]['text']
    def change(self, changes, revision=None, tool=None, **k):
        return (tool or self.ok)('apply_changes', **dict(dict(room=ROOM.name, revision=revision or self.s.revision, changes=changes, request='Add it', summary='Added.'), **k))


class OAuthTest(Chat):
    def test_discovery(self):
        s, h, b = self.http('POST', '/mcp', '{}'); self.assertEqual(s, 401); self.assertIn('resource_metadata="%s/.well-known/oauth-protected-resource/mcp"' % BASE, h['WWW-Authenticate'])
        for p in ('', '/mcp'):
            s, _, b = self.http('GET', '/.well-known/oauth-protected-resource' + p); d = json.loads(b); self.assertEqual((s, d['resource'], d['authorization_servers']), (200, BASE + '/mcp', [BASE]))
        d = json.loads(self.http('GET', '/.well-known/oauth-authorization-server')[2]); self.assertEqual((d['issuer'], d['code_challenge_methods_supported'], d['token_endpoint_auth_methods_supported']), (BASE, ['S256'], ['none']))
        self.assertTrue(d['client_id_metadata_document_supported'] and d['authorization_response_iss_parameter_supported']); self.assertEqual(self.http('GET', '/.well-known/openid-configuration')[0], 404)
        self.o.base = None; self.assertEqual(self.http('POST', '/mcp', '{}')[0], 503)
    def test_flow_with_client_document(self):
        q = self.request(); s, h, b = self.http('GET', '/oauth/authorize?' + urllib.parse.urlencode(q)); page = b.decode(); self.assertEqual(s, 200); self.assertIn('Connect Claude?', page); self.assertIn('<b>claude.ai</b>', page); self.assertIn('value="st&amp;ate"', page)
        self.assertIn("frame-ancestors 'none'; form-action 'self' https://claude.ai", h['Content-Security-Policy']); self.assertIn(oauth.STYLE_HASH, h['Content-Security-Policy'])
        s, h, _ = self.authorize(q); r = self.back(h); self.assertEqual((s, r['state'], r['iss']), (303, 'st&ate', BASE)); self.assertTrue(h['Location'].startswith(CLAUDE + '?'))
        s, h, t = self.exchange(q, r['code']); self.assertEqual((s, h['Cache-Control'], t['token_type'], t['scope']), (200, 'no-store', 'Bearer', 'rooms:read rooms:write')); self.assertEqual(self.rpc('tools/list', token=t['access_token'])[0], 200)
        self.assertEqual(self.fetched, [CIMD]); self.assertEqual(self.o.connected(), ['Claude'])
        with open(self.o.path) as f: saved = f.read()
        self.assertNotIn(t['access_token'], saved); self.assertNotIn(t['refresh_token'], saved); self.assertEqual(os.stat(self.o.path).st_mode & 0o77, 0)
        self.start(); self.prepare(); self.assertEqual(self.rpc('tools/list', token=t['access_token'])[0], 200)       # survives a restart
    def test_registration(self):
        def register(d): s, _, b = self.http('POST', '/oauth/register', json.dumps(d)); return s, json.loads(b)
        s, d = register(dict(redirect_uris=[CHATGPT], client_name='<b>x', token_endpoint_auth_method='client_secret_basic')); self.assertEqual((s, d['token_endpoint_auth_method']), (201, 'none')); self.assertNotIn('client_secret', d)
        self.connect(client_id=d['client_id'], redirect_uri=CHATGPT); self.assertEqual(self.o.connected(), ['ChatGPT'])
        for uris in (['https://evil.example/cb'], [CLAUDE, 'https://evil.example/cb'], ['https://claude.ai.evil.example/api/mcp/auth_callback'], [CLAUDE + '?x=1'], ['http://claude.ai/api/mcp/auth_callback'], ['javascript:alert(1)'], ['http://localhost@evil.example/cb'], [], 'x', [5]): self.assertEqual(register(dict(redirect_uris=uris))[0], 400, uris)
        forged = d['client_id'][:-1] + ('0' if d['client_id'][-1] != '0' else '1'); s, h, b = self.authorize(self.request(client_id=forged, redirect_uri=CHATGPT)); self.assertEqual(s, 400); self.assertNotIn('Location', h)
        self.assertEqual(self.http('POST', '/oauth/register', 'x' * 20000)[0], 413); self.assertEqual(self.http('POST', '/oauth/register', '[' * 9000)[0], 400)
    def test_unknown_redirects_never_leave(self):
        for k in (dict(redirect_uri='https://evil.example/'), dict(redirect_uri=CHATGPT), dict(client_id='https://evil.example/c.json'), dict(client_id='https://claude.ai/oauth/../x'), dict(client_id='https://claude.ai@evil.example/oauth/x'), dict(client_id='x'), dict(client_id=None), dict(redirect_uri=None)):
            s, h, _ = self.show(**k); self.assertEqual(s, 400, k); self.assertNotIn('Location', h)
        self.assertTrue(set(self.fetched) <= {CIMD})
        for k, e in ((dict(code_challenge_method='plain'), 'invalid_request'), (dict(code_challenge=None), 'invalid_request'), (dict(response_type='token'), 'unsupported_response_type'), (dict(resource='https://other.example/mcp'), 'invalid_target')):
            s, h, _ = self.show(**k); self.assertEqual((s, self.back(h)['error'], self.back(h)['iss']), (303, e, BASE)); self.assertNotIn('code', self.back(h))
        self.assertEqual(self.http('GET', '/oauth/authorize?state=1&state=2')[0], 400)
        s, h, _ = self.form('/oauth/authorize', dict(self.request(), do='cancel')); self.assertEqual(self.back(h)['error'], 'access_denied')
    def test_document_failures(self):
        def broken(url): raise OSError('no certificates')
        other = 'https://claude.ai/oauth/other'; self.o.fetch = broken; self.connect(); self.assertEqual(self.show(client_id=other)[0], 400)
        self.o.documents.clear(); self.o.fetch = lambda url: dict(client_id='https://claude.ai/oauth/else', redirect_uris=[CLAUDE]); self.assertEqual(self.show(client_id=other)[0], 400)
        self.o.fetches = []; self.assertEqual([self.show(client_id='https://claude.ai/oauth/n%d' % i)[0] for i in range(12)], [400] * 10 + [429] * 2)
    def test_loopback(self):
        self.o.fetch = lambda url: dict(client_id=url, redirect_uris=['http://localhost/callback', 'http://127.0.0.1/callback']); c = 'https://claude.ai/oauth/claude-code-client-metadata'; good = 'http://localhost:3118/callback'
        self.assertIn('not a website', self.show(client_id=c, redirect_uri=good)[2].decode()); self.connect(client_id=c, redirect_uri=good)
        self.assertEqual(self.o.connected()[-1], 'Claude Code'); self.o.fetch = lambda url: (_ for _ in ()).throw(OSError()); self.connect(client_id='https://chatgpt.com/oauth/codex/client.json', redirect_uri='http://127.0.0.1:34249/callback'); self.assertIn('ChatGPT', self.o.connected()[-1])
        for u in ('http://localhost:3118/other', 'http://localhost.evil.example:1/callback', 'http://10.0.0.1/callback'): self.assertEqual(self.authorize(self.request(client_id=c, redirect_uri=u))[0], 400, u)
    def test_window_code(self):
        q = self.request(); self.assertIn('No code is open', self.authorize(q, code='x')[2])
        code = self.o.open_code(); wrong = '%08d' % ((int(code) + 1) % 10 ** 8)
        for left in ('4 attempts', '3 attempts', '2 attempts', '1 attempts', 'for a new one'): self.assertIn(left, self.authorize(q, code=wrong)[2])
        self.assertIn('No code is open', self.authorize(q, code=code)[2]); code = self.o.open_code(); self.now[0] += oauth.CODE_SECONDS; self.assertIn('No code is open', self.authorize(q, code=code)[2])
        code = self.o.open_code(); self.assertEqual(self.authorize(q, code=code[:4] + ' ' + code[4:])[0], 303); self.assertIn('No code is open', self.authorize(q, code=code)[2])          # works once
        code = self.o.open_code(); self.authorize(q, code='1'); self.assertIn('Too fast', self.form('/oauth/authorize', dict(q, window_code=code, do='connect'))[2])
    def test_token_checks(self):
        for k in (dict(code_verifier='x' * 43), dict(code_verifier=None), dict(client_id='other'), dict(redirect_uri=CHATGPT)):
            q = self.request(); c = self.back(self.authorize(q)[1])['code']; s, _, d = self.exchange(q, c, **k); self.assertEqual((s, d['error']), (400, 'invalid_grant'), k)
        q = self.request(); c = self.back(self.authorize(q)[1])['code']; self.assertEqual(self.exchange(q, c, resource='https://other.example')[2]['error'], 'invalid_target'); self.now[0] += 61; self.assertEqual(self.exchange(q, c)[2]['error'], 'invalid_grant')
        q = self.request(); c = self.back(self.authorize(q)[1])['code']; t = self.exchange(q, c)[2]; self.assertEqual(self.exchange(q, c)[2]['error'], 'invalid_grant'); self.assertEqual(self.rpc('tools/list', token=t['access_token'])[0], 401)     # code used twice
        self.assertEqual(self.form('/oauth/token', dict(grant_type='password'))[2]['error'], 'unsupported_grant_type')
    def test_refresh(self):
        def works(*t): return [self.rpc('tools/list', token=x['access_token'])[0] for x in t]
        a = self.connect(); self.now[0] += 3500; b = self.refresh(a)[2]; self.assertEqual(works(a, b), [200, 200]); self.now[0] += 100; self.assertEqual(works(a, b), [401, 200])
        self.refresh(b); self.now[0] += 5; d = self.refresh(b)[2]; self.assertEqual(works(d), [200])      # the answer got lost
        self.assertEqual(self.refresh(d, client_id='other')[0], 400); self.now[0] += 3601; self.assertEqual(works(d), [401])
        e = self.refresh(d)[2]; self.now[0] += 100; self.assertEqual(self.refresh(d)[2]['error'], 'invalid_grant'); self.assertEqual(works(e), [401]); self.assertEqual(self.refresh(e)[0], 400)       # stolen and used again
        f = self.connect(); self.now[0] += oauth.REFRESH_SECONDS; self.assertEqual(self.refresh(f)[2]['error'], 'invalid_grant')
    def test_revocation_and_audience(self):
        a, b = self.connect(), self.connect(); self.assertEqual(self.form('/oauth/revoke', dict(token=a['refresh_token'], client_id=CIMD))[0], 200); self.assertEqual([self.rpc('tools/list', token=x['access_token'])[0] for x in (a, b)], [401, 200])
        self.o.base = 'https://other.example.ts.net'; self.assertEqual(self.rpc('tools/list', token=b['access_token'])[0], 401); self.o.base = BASE
        self.assertEqual(self.o.revoke_all(), 1); self.assertEqual(self.rpc('tools/list', token=b['access_token'])[0], 401); self.assertEqual(self.refresh(b)[0], 400)
    def test_phone_and_chat_are_separate(self):
        t = self.connect()['access_token']; body = json.dumps(dict(room=ROOM.name, version='abcdef01')).encode()
        self.assertEqual(self.b.handle('POST', '/sync', dict(Authorization='Bearer ' + t), body)[0], 401); self.assertEqual(self.http('POST', '/mcp', body, self.phone.headers('/mcp', body))[0], 401)
        body = self.phone.pair_body(self.o.open_code()); self.assertEqual(self.b.handle('POST', '/pair', self.phone.headers('/pair', body), body)[1]['error'], 'pairing_closed')
    def test_over_http(self):
        t = 'Bearer ' + self.connect()['access_token']; port = self.serve()
        def ask(method, path, body=None, **h): c = http.client.HTTPConnection('127.0.0.1', port, timeout=5); c.request(method, path, body, h); r = c.getresponse(); return r.status, r.headers, r.read()
        s, h, _ = ask('POST', '/mcp', b'{"jsonrpc":"2.0","id":1,"method":"initialize"}'); self.assertEqual(s, 401); self.assertIn('resource_metadata', h['WWW-Authenticate'])
        self.assertEqual(ask('GET', '/mcp', Authorization=t)[0], 405); self.assertEqual(ask('DELETE', '/mcp', Authorization=t)[0], 405); self.assertEqual(ask('POST', '/mcp', b'{}', Origin='https://evil.example', Authorization=t)[0], 403)
        big = json.dumps(dict(jsonrpc='2.0', id=1, method='ping', params=dict(x='y' * 100000))).encode(); self.assertEqual(ask('POST', '/mcp', big, Authorization=t)[0], 200); self.assertEqual(self.http('POST', '/mcp', b' ' * (connector.MAX_CALL + 1), dict(Authorization=t))[0], 413)
        s, h, b = ask('GET', '/oauth/authorize?' + urllib.parse.urlencode(self.request())); self.assertEqual((s, h['X-Frame-Options']), (200, 'DENY')); self.assertEqual(ask('GET', '/oauth/nothing')[0], 404); self.assertEqual(ask('GET', '/mcpx')[0], 404)


class ProtocolTest(Chat):
    def setUp(self): super().setUp(); self.connect()
    def test_modern(self):
        s, d = self.rpc('server/discover'); r = d['result']; self.assertEqual((s, r['resultType'], r['supportedVersions'][0]), (200, 'complete', '2026-07-28')); self.assertIn('ttlMs', r)
        r = self.rpc('tools/list')[1]['result']; self.assertEqual(r['cacheScope'], 'private'); self.assertEqual([t['name'] for t in r['tools'] if t['annotations']['readOnlyHint']], ['list_rooms', 'get_room', 'render_preview']); self.assertIn('make_plan', [t['name'] for t in r['tools']])
        for h in ({'Mcp-Method': 'x'}, {'Mcp-Method': None}, {'MCP-Protocol-Version': '2025-11-25'}, {'MCP-Protocol-Version': None}): self.assertEqual(self.code('tools/list', headers=h), (400, -32020), h)
        call = dict(name='list_rooms', arguments={}); self.assertEqual(self.code('tools/call', call, headers={'Mcp-Name': 'get_room'}), (400, -32020)); self.assertEqual(self.rpc('tools/call', call, headers={'Mcp-Name': '=?base64?%s?=' % base64.b64encode(b'list_rooms').decode()})[0], 200)
        self.assertEqual(self.code('resources/list'), (404, -32601)); self.assertEqual(self.code('tools/call', dict(name='shell', arguments={})), (400, -32602))
        def raw(version, **more): return self.http('POST', '/mcp', json.dumps(dict(jsonrpc='2.0', id=1, method='tools/list', params=dict(_meta=dict({connector.META + 'protocolVersion': version}, **more)))), {'Authorization': 'Bearer ' + self.tokens['access_token'], 'MCP-Protocol-Version': version, 'Mcp-Method': 'tools/list'})
        s, _, b = raw('1900-01-01'); e = json.loads(b)['error']; self.assertEqual((s, e['code'], e['data']['requested']), (400, -32022, '1900-01-01')); self.assertEqual(json.loads(raw(connector.MODERN)[2])['error']['code'], -32602)
    def test_legacy(self):
        for asked, got in (('2025-06-18', '2025-06-18'), ('2025-03-26', '2025-03-26'), ('2024-11-05', '2025-11-25')):
            s, d = self.rpc('initialize', dict(protocolVersion=asked, capabilities={}, clientInfo=dict(name='x', version='1')), modern=False); self.assertEqual((s, d['result']['protocolVersion']), (200, got)); self.assertNotIn('resultType', d['result'])
        self.assertEqual(self.rpc('notifications/initialized', modern=False, rid=None), (202, None)); self.assertEqual(self.rpc('ping', modern=False)[1]['result'], {}); self.assertEqual(len(self.rpc('tools/list', modern=False, headers={'MCP-Protocol-Version': '2025-06-18'})[1]['result']['tools']), 6)
        self.assertEqual(self.rpc('tools/list', modern=False, headers={'MCP-Protocol-Version': '1999-01-01'})[0], 400); self.assertEqual(self.rpc('prompts/list', modern=False)[1]['error']['code'], -32601)
    def test_garbage(self):
        h = dict(Authorization='Bearer ' + self.tokens['access_token'])
        for b in ('', '{', '[]', '5', '{"jsonrpc":"2.0","id":null,"method":"ping"}', '{"jsonrpc":"2.0","id":true,"method":"ping"}', '{"jsonrpc":"2.0","id":1,"method":5}', '{"jsonrpc":"2.0","id":1,"method":"ping","params":[]}', '[' * 100000, '{"jsonrpc":"2.0","id":NaN,"method":"ping"}', b'\xff\xfe'): self.assertEqual(self.http('POST', '/mcp', b, h)[0], 400, b[:40])
    def test_limits(self):
        for _ in range(connector.CALLS_PER_MINUTE): self.assertEqual(self.rpc('tools/list')[0], 200)
        self.assertEqual(self.rpc('tools/list')[0], 429)
    def test_read_only_access(self):
        self.connect(scope='rooms:read'); self.ok('list_rooms'); self.assertEqual(self.rpc('tools/call', dict(name='undo_last_change', arguments=dict(room=ROOM.name)))[0], 403)


class ToolTest(Chat):
    def setUp(self): super().setUp(); self.connect()
    def test_read(self):
        self.script([dict(write=dict(upsert=[shelf()]), text='Added.')]); self.command('Add a shelf'); self.upload(small(), title='Den'); self.assertEqual([(r['id'], r['title'], r['objects']) for r in self.ok('list_rooms')['rooms']], [('demo_room', 'Room', 1), ('den', 'Den', 0)])
        e, c = self.tool('get_room', room=ROOM.name); guide, d = c[0]['text'], json.loads(c[1]['text']); self.assertIn('- bed_side:', guide); self.assertEqual((d['objects'], d['revision'], d['voice_command_running']), ([shelf()], self.s.revision, False)); self.assertEqual((d['last_commands'][0]['request'], d['last_commands'][0]['given']), ('Add a shelf', 'by voice in the app'))
        self.assertEqual(len(self.tool('get_room', room=ROOM.name, guide=False)[1]), 1); self.assertEqual(self.ok('get_room', room=ROOM.name, objects=['shelf-1'])['objects'], [shelf()])
        for a in (dict(room='nope'), dict(room='../state'), dict(), dict(room=5), dict(room=ROOM.name, x=1), dict(room=ROOM.name, objects=['no'])): self.bad('get_room', **a)
    def test_one_guide_for_both(self):
        voice, chat = self.b.guide(self.s, 'voice').replace('{{WRITING}}', self.b.model.writing()), self.b.guide(self.s, 'chat')
        for t in (voice, chat): self.assertNotIn('<!--', t); self.assertNotIn('{{', t); self.assertIn('# It must fit', t); self.assertIn('# Door', t)
        self.assertNotIn('changes.json', chat); self.assertNotIn('spoken', chat.lower()); self.assertNotIn('middle of its screen', chat); self.assertNotIn('apply_changes', voice)
        for word in ('Claude', 'GPT', 'Anthropic', 'OpenAI'): self.assertNotIn(word, chat); self.assertNotIn(word, json.dumps(connector.TOOLS) + connector.INSTRUCTIONS)
    def test_big_room(self):
        parts = [dict(shape='box', size=[.123456, .123456, .123456], offset=[.012345, .061728 + i / 1000, .012345], color='#123456') for i in range(80)]
        for i in range(30): self.change(dict(upsert=[dict(id='o-%d' % i, name='Thing', anchor=dict(to='floor', x=0, z=0, yaw=0), parts=parts)]))
        e, c = self.tool('get_room', room=ROOM.name); self.assertLess(sum(len(x['text']) for x in c), 130000); short = [o['id'] for o in json.loads(c[1]['text'])['objects'] if isinstance(o['parts'], str)]; self.assertTrue(short); self.assertEqual(len(self.ok('get_room', room=ROOM.name, objects=short[:1])['objects'][0]['parts']), 80)
    def test_change_reaches_the_phone(self):
        first = self.sync(); r = self.ok('get_room', room=ROOM.name)['revision']; r = self.change(dict(upsert=[bed(), shelf()], surfaces=dict(floor=dict(pattern='wood', color='#805030'))), r, request='Bed,\nplease', summary='A bed.')['revision']
        d = self.sync(first['rev'], first['epoch'], first['history_rev']); self.assertEqual(sorted(o['id'] for o in d['objects']), ['bed-1', 'shelf-1']); self.assertEqual(d['surfaces'][0]['id'], 'floor')
        h = d['history'][0]; self.assertEqual([h[k] for k in ('text', 'reply', 'state', 'source', 'app')], ['Bed, please', 'A bed.', 'done', 'chat', 'Claude']); self.assertEqual(r, self.s.revision)
        self.script([dict(text='Yes.')]); self.command(); p = self.calls()[0]['prompt']; self.assertIn('Changed in the chat since your last answer: bed-1, floor, shelf-1', p); self.assertIn('{"request": "Bed, please", "answer": "A bed."}', p)
        self.command(); p = self.calls()[1]['prompt']; self.assertIn('Changed in the chat since your last answer: nothing', p); self.assertNotIn('Bed, please', p)
        self.assertEqual([x['given'] for x in self.ok('get_room', room=ROOM.name)['last_commands']], ['in a chat'] + ['by voice in the app'] * 2)
        self.change(dict(remove=['bed-1']), r); self.start(); self.prepare(); self.assertEqual(list(self.s.store.objects), ['shelf-1']); self.assertEqual(len(self.s.history), 4)
        self.b.auth.started -= 10; self.command(); self.assertIn('Added.', self.calls()[2]['prompt'])        # the dialogue of the chat is known after a restart too
    def test_same_strict_checks(self):
        before = self.s.store.rev
        for c, text in ((dict(upsert=[shelf(along=.1)]), 'spans along'), (dict(upsert=[bed()], extra=1), 'unknown key'), (dict(remove=['no']), 'no such object'), (dict(surfaces=dict(back=dict(pattern='lava', color='#112233'))), 'pattern'), ({}, 'empty'), (dict(upsert=[]), 'empty'), (dict(upsert=[bed(), shelf(height=9)]), 'errors')):
            self.assertIn(text, self.change(c, tool=self.bad))
        for r in ('x', '1', 'ffffffff.0', self.s.store.epoch[:8] + '.99', '%s.-1' % self.s.store.epoch[:8]): self.assertIn('revision', self.change(dict(upsert=[bed()]), r, tool=self.bad))
        self.assertIn('request', self.change(dict(upsert=[bed()]), request='\n', tool=self.bad)); self.assertEqual((self.s.store.rev, self.s.history), (before, []))
    def test_finger_and_chat(self):
        self.change(dict(upsert=[bed(), shelf()])); r = self.ok('get_room', room=ROOM.name)['revision']; self.assertEqual(self.post('/move', dict(room=ROOM.name, id='bed-1', to=dict(x=.7, z=.1)))[0], 200)
        blue = bed(); blue['parts'][0]['color'] = '#0000FF'; d = self.change(dict(upsert=[blue]), r); self.assertIn('bed-1', d['note']); o = self.s.store.objects['bed-1']; self.assertEqual((o['anchor']['x'], o['parts'][0]['color']), (.7, '#0000FF'))   # the user's place, the chat's colour
        self.assertIn('bed-1', self.change(dict(upsert=[bed()]), r, tool=self.bad)); self.change(dict(upsert=[shelf(height=1.5)]), r)          # read before the colour changed; other objects are free
        r = self.s.revision; self.post('/remove', dict(room=ROOM.name, id='shelf-1')); self.assertIn('shelf-1', self.change(dict(upsert=[shelf()]), r, tool=self.bad))
        r = self.s.revision; self.change(dict(surfaces=dict(floor=dict(pattern='paint', color='#112233')))); self.assertIn('floor', self.change(dict(surfaces=dict(floor=None)), r, tool=self.bad))
        r = self.s.revision; self.post('/move', dict(room=ROOM.name, id='bed-1', to=dict(x=.8, z=.1))); self.start(); self.prepare(); self.assertIn('bed-1', self.change(dict(upsert=[bed()]), r, tool=self.bad))    # after a restart nothing is guessed
    def test_voice_and_chat(self):
        self.change(dict(upsert=[bed()])); self.script([dict(sleep=1, write=dict(upsert=[shelf()]), text='Added.')]); self.assertEqual(self.post('/command', dict(room=ROOM.name, id='v', text='shelf', view=VIEW))[0], 202)
        self.assertTrue(self.ok('get_room', room=ROOM.name, guide=False)['voice_command_running']); self.assertIn('voice command', self.change(dict(remove=['bed-1']), tool=self.bad)); self.assertIn('voice command', self.bad('undo_last_change', room=ROOM.name)); self.b.worker.join(); self.change(dict(remove=['bed-1']))
        self.assertEqual(list(self.s.store.objects), ['shelf-1'])
    def test_undo(self):
        style = dict(profile='classic', height=.1, depth=.05, color='#FFFFFF'); walls = [w.id for w in ROOM.mountable]
        def content(): return json.dumps([self.s.store.objects, self.s.store._all('trim'), self.s.store.surfaces], sort_keys=True)
        self.script([dict(write=dict(upsert=[shelf()], cornice={w: style for w in walls}))]); self.command('Shelf and cornice'); a = content()
        self.change(dict(upsert=[bed(), shelf(height=1.6)], surfaces=dict(floor=dict(pattern='wood', color='#805030')), cornice={walls[0]: None})); self.change(dict(remove=['bed-1']), request='No bed')
        first = self.sync(); self.assertEqual(self.ok('undo_last_change', room=ROOM.name)['undone']['request'], 'No bed'); self.assertIn('bed-1', self.s.store.objects); self.assertEqual([o['id'] for o in self.sync(first['rev'], first['epoch'])['objects']], ['bed-1'])
        self.start(); self.prepare(); self.ok('undo_last_change', room=ROOM.name); self.assertEqual(content(), a)           # also after a restart, several steps
        self.b.auth.started -= 10; self.post('/move', dict(room=ROOM.name, id='shelf-1', to=dict(along=2, height=1.2))); self.assertIn('shelf-1', self.bad('undo_last_change', room=ROOM.name)); self.assertEqual(self.s.store.objects['shelf-1']['anchor']['height'], 1.2)
        self.assertEqual(self.s.history[-1]['text'], 'Undo'); self.upload(small()); self.assertIn('no change', self.bad('undo_last_change', room='den'))
    def test_the_room_itself(self):
        shape = self.ok('get_room', room=ROOM.name)['structure']; self.assertTrue(shape['openings']); self.upload(small(), title='Den'); s = self.b.spaces['den']; get = lambda **k: self.ok('get_room', room='den', **k)
        change = lambda c, r=None, bad=False: (self.bad if bad else self.ok)('apply_changes', room='den', revision=r or get()['revision'], changes=c, request='Correct the room', summary='Corrected.')
        door = dict(kind='door', wall='wall-3', along=[1, 1.9], bottom=0, top=2.05); old = get()['revision']
        d = change(dict(room=dict(openings={'door-2': door}, move={'wall-3': .5}))); self.assertIn('door-2', d['note']); self.assertIn('door-2', get()['structure']['openings']); self.assertEqual(len(s.room.data['doors']), 2); self.assertEqual(len(s.scanned['doors']), 1)
        self.assertIn('read', change(dict(room=dict(height=2.8)), old, True).lower()); before = s.store.rev                                 # it had not seen the new door
        for c in (dict(openings=dict(x=dict(door, along=[3.5, 4.6]))), dict(move={'wall-3': -9}), dict(openings=dict(nothing=None)), 'other'): self.assertTrue(change(dict(room=c), bad=True))
        self.assertEqual(s.store.rev, before); self.assertIn('door-2', json.dumps(self.sync(room='den')['geometry'])); self.assertEqual(self.ok('undo_last_change', room='den')['undone']['request'], 'Correct the room'); self.assertEqual(len(s.room.data['doors']), 1)
        change(dict(room=dict(height=2.8))); self.assertEqual(s.room.data['height'], 2.8); change(dict(room='scanned')); self.assertEqual(s.room.data['height'], s.scanned['height'])
    def test_names_in_other_scripts(self):
        for n, name in (('a', '\u200fשולחן עבודה\u200f'), ('b', 'طاولة خشبية'), ('c', '白色书架')):
            self.change(dict(upsert=[dict(bed(), id=n, name=name)] if n == 'a' else [dict(shelf(along=.8 if n == 'b' else 2.4), id=n, name=name)]), request='أضف ' + name, summary='נוסף.')
        self.assertEqual([self.s.store.objects[k]['name'] for k in 'abc'], ['שולחן עבודה', 'طاولة خشبية', '白色书架']); self.assertEqual(self.s.history[-1]['reply'], 'נוסף.'); self.assertIn('白色书架', json.dumps(self.sync()['objects'], ensure_ascii=False))
    def test_plan(self):
        a = self.ok('make_plan', room=ROOM.name); self.assertTrue(a['file'].startswith('data/rooms/')); self.assertTrue(os.path.isfile(self.s.path + '/renders/' + os.path.basename(a['file']))); self.assertIn('checked on site', a['note']); self.bad('make_plan', room='nowhere'); self.bad('make_plan', room=ROOM.name, scale=50)
    def test_preview(self):
        self.assertIn('Blender', self.bad('render_preview', room=ROOM.name)); self.addCleanup(setattr, connector, 'PREVIEW_WAIT', connector.PREVIEW_WAIT); connector.PREVIEW_WAIT = 1
        with open(self.bin + '/blender', 'w') as f: f.write('#!/bin/sh\nif [ "$1" = --version ]; then echo "Blender 4.5.1"; exit; fi\nfor a; do job=$a; done\nsleep 1.5\nout=$(sed -n \'s/.*"output": "\\([^"]*\\)".*/\\1/p\' "$job"); printf PICTURE > "$out"\n')
        os.chmod(self.bin + '/blender', 0o755); a = dict(room=ROOM.name, position=[0, 1.5, 0], look_at=[1, 1, 0]); self.assertIn('not ready yet', self.tool('render_preview', **a)[1][0]['text']); self.assertIn('busy', self.bad('render_preview', room=ROOM.name))
        e, c = self.tool('render_preview', **a); self.assertEqual((c[0]['mimeType'], base64.b64decode(c[0]['data'])), ('image/jpeg', b'PICTURE')); job = self.b.previews.job; self.tool('render_preview', **a); self.assertIs(self.b.previews.job, job)
        self.assertIsNone(self.sync()['render']); self.change(dict(upsert=[bed()])); self.tool('render_preview', **a); self.assertIsNot(self.b.previews.job, job); self.b.previews.thread.join()
        for k in (dict(position=[9, 1.5, 0], look_at=[0, 0, 0]), dict(position=[0, 1, 0]), dict(position=[0, 1, 0], look_at=[0, 1, 0]), dict(position=['a', 1, 0], look_at=[0, 1, 0]), dict(position=[0, 1], look_at=[0, 1, 0])): self.bad('render_preview', room=ROOM.name, **k)


if __name__ == '__main__':
    unittest.main(warnings='ignore')
