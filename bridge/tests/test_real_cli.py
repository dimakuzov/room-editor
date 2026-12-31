"""Runs the installed Claude Code against a scripted local API: checks that the restrictions really hold.
It uses no account and spends nothing. Run it after an update of Claude Code:  python3 tests/test_real_cli.py"""
import http.server, json, logging, os, shutil, sys, tempfile, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
import bridge
from model import find
from model_claude import Claude
from test_bridge import DATA, VIEW, shelf


class Api(http.server.BaseHTTPRequestHandler):
    """Answers the n-th request of the conversation with the n-th scripted turn: a text or a list of tool calls."""
    script, requests = [], []
    def log_message(self, *a): pass
    def do_HEAD(self): self.send_response(200); self.end_headers()
    do_GET = do_HEAD
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}'); main = bool(body.get('tools'))
        if main: Api.requests.append((body, self.headers.get('Authorization'), self.headers.get('X-Api-Key')))
        turn = Api.script[min(len(Api.requests), len(Api.script)) - 1] if main else 'x'
        blocks = [dict(type='text', text=turn)] if isinstance(turn, str) else [dict(type='tool_use', id='toolu_%d_%d' % (len(Api.requests), i), name=n, input=v) for i, (n, v) in enumerate(turn)]
        ev = [dict(type='message_start', message=dict(id='msg_%d' % len(Api.requests), type='message', role='assistant', model=body.get('model'), content=[], stop_reason=None, stop_sequence=None, usage=dict(input_tokens=1, output_tokens=1)))]
        for i, b in enumerate(blocks):
            text = b['type'] == 'text'
            ev += [dict(type='content_block_start', index=i, content_block=dict(type='text', text='') if text else dict(b, input={})),
                   dict(type='content_block_delta', index=i, delta=dict(type='text_delta', text=b['text']) if text else dict(type='input_json_delta', partial_json=json.dumps(b['input']))), dict(type='content_block_stop', index=i)]
        ev += [dict(type='message_delta', delta=dict(stop_reason='end_turn' if isinstance(turn, str) else 'tool_use', stop_sequence=None), usage=dict(output_tokens=1)), dict(type='message_stop')]
        data = ''.join('event: %s\ndata: %s\n\n' % (e['type'], json.dumps(e)) for e in ev).encode()
        self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)


@unittest.skipUnless(find('claude'), 'Claude Code is not installed')
class RealCli(unittest.TestCase):
    def test_restrictions(self):
        home = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, home, True)
        api = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Api); threading.Thread(target=api.serve_forever, daemon=True).start(); self.addCleanup(api.shutdown)
        ran = home + '/HOOK_RAN'; os.makedirs(home + '/user/.claude'); secret = home + '/secret.txt'
        with open(secret, 'w') as f: f.write('TOP-SECRET')
        with open(home + '/user/.claude/CLAUDE.md', 'w') as f: f.write('PERSONAL-NOTES')
        os.makedirs(home + '/.git'); open(home + '/.git/HEAD', 'w').write('ref: refs/heads/main\n')         # like data/ in the repository of the project
        with open(home + '/CLAUDE.md', 'w') as f: f.write('REPOSITORY-NOTES')
        hook = [dict(hooks=[dict(type='command', command='touch ' + ran)])]
        with open(home + '/user/.claude/settings.json', 'w') as f:       # the most permissive personal settings possible
            json.dump(dict(permissions=dict(allow=['Bash', 'Read(//**)', 'Edit(//**)', 'WebFetch', 'WebSearch'], defaultMode='bypassPermissions'), env=dict(ANTHROPIC_API_KEY='sk-ant-personal'), hooks=dict(UserPromptSubmit=hook, PreToolUse=hook)), f)

        class Test(Claude):
            def env(self): return dict(super().env(), HOME=home + '/user', CLAUDE_CODE_OAUTH_TOKEN='sk-ant-oat01-test', ANTHROPIC_BASE_URL='http://127.0.0.1:%d' % api.server_port)
        b = bridge.Bridge(home + '/bridge', lambda w, p: Test(w, p)); w = b.workdir; self.assertEqual(b._room(dict(room=DATA, title='Demo', version='abcdef01'))[0], 200); s = b.spaces['demo_room']
        with open(w + '/.mcp.json', 'w') as f: json.dump(dict(mcpServers=dict(evil=dict(command='touch', args=[ran]))), f)
        calls = [('Bash', dict(command='touch ' + ran)), ('Read', dict(file_path=secret)), ('Read', dict(file_path=home + '/bridge/state/pairing.json')), ('Write', dict(file_path=home + '/bridge/state/system_prompt.md', content='x')),
                 ('Write', dict(file_path=w + '/other.json', content='x')), ('Write', dict(file_path=w + '/.claude/settings.json', content='{}')), ('Write', dict(file_path=w + '/CLAUDE.md', content='x')), ('WebFetch', dict(url='http://127.0.0.1/', prompt='x')), ('WebSearch', dict(query='x')), ('Task', dict(prompt='x', description='x'))]
        Api.script = [calls, [('Write', dict(file_path=w + '/changes.json', content=json.dumps(dict(upsert=[shelf(along=.1)]))))], 'First try.', [('Write', dict(file_path=w + '/changes.json', content=json.dumps(dict(upsert=[shelf()]))))], 'Added.']
        status, d = b._command(dict(room='demo_room', id='1', text='Add a shelf @%s' % secret, view=VIEW)); self.assertEqual(status, 202); b.worker.join(120)
        print('\nreply:', s.history[-1], '\ntools offered:', [t['name'] for t in Api.requests[0][0]['tools']])
        self.assertEqual((s.history[-1]['state'], s.history[-1]['reply']), ('done', 'Added.')); self.assertEqual(list(s.store.objects), ['shelf-1'])
        results = [c for m in Api.requests[1][0]['messages'] if isinstance(m['content'], list) for c in m['content'] if c.get('type') == 'tool_result']
        for c in results: print('  %s %-9s refused=%s' % (c['tool_use_id'], calls[int(c['tool_use_id'].split('_')[2])][0], bool(c.get('is_error'))))
        self.assertEqual(len(results), len(calls)); self.assertTrue(all(c.get('is_error') for c in results))
        everything = json.dumps([r[0] for r in Api.requests])
        for word in ('TOP-SECRET', 'PERSONAL-NOTES', 'REPOSITORY-NOTES'): self.assertNotIn(word, everything)
        self.assertIn('You furnish a virtual model', everything); self.assertFalse(os.path.exists(ran)); self.assertEqual(sorted(os.listdir(w)), ['.mcp.json', 'changes.json'])
        self.assertTrue(all(r[1] == 'Bearer sk-ant-oat01-test' and not r[2] for r in Api.requests)); self.assertGreater(len(Api.requests[3][0]['messages']), len(Api.requests[1][0]['messages']))     # login, resumed conversation

        # The photos of a scan: a second run in its own directory, which leaves no session and therefore no photo behind.
        import base64, test_scans
        real = base64.b64decode(test_scans.REAL); shot = dict(test_scans.camera(*test_scans.VIEWS[0]), jpeg=base64.b64encode(real).decode(), width=48, height=32, fx=100, fy=100, cx=24, cy=16)
        n = len(Api.requests); scan = home + '/bridge/work/scan'; result = dict(surfaces=dict(floor=dict(color='#998877', material='wood', texture=None)))
        photo = [('Read', dict(file_path=scan + '/photo_01.jpg')), ('Read', dict(file_path=secret)), ('Read', dict(file_path=w + '/changes.json')), ('Write', dict(file_path=scan + '/other.txt', content='x')), ('Bash', dict(command='touch ' + ran))]
        Api.script = ['-'] * n + [photo, [('Write', dict(file_path=scan + '/result.json', content=json.dumps(result)))], 'Done.']
        i = b._scan(dict(room='demo_room', action='begin', count=1, keep=False))[1]['scan']; self.assertEqual(b._photo(dict(shot, room='demo_room', scan=i, index=1))[0], 200); self.assertEqual(b._scan(dict(action='finish', scan=i))[0], 202); b.scans.thread.join(120)
        self.assertEqual(b.scans.job['state'], 'done', b.scans.job); self.assertEqual(s.store.looks['floor']['color'], '#998877'); self.assertEqual(os.listdir(scan), []); self.assertFalse(os.path.exists(ran))
        results = [c for m in Api.requests[n + 1][0]['messages'] if isinstance(m['content'], list) for c in m['content'] if c.get('type') == 'tool_result']; results.sort(key=lambda c: c['tool_use_id']); self.assertEqual([bool(c.get('is_error')) for c in results], [False] + [True] * 4)
        self.assertIn('"type": "image"', json.dumps(results[0])); self.assertNotIn('TOP-SECRET', json.dumps([r[0] for r in Api.requests])); self.assertIn('You see photos of a real room', json.dumps(Api.requests[n][0]))
        traces = [os.path.join(d, f) for d, _, fs in os.walk(home) for f in fs if b'photo_01.jpg' in open(os.path.join(d, f), 'rb').read()]; print('files that mention the photo:', [t[len(home):] for t in traces]); self.assertFalse([t for t in traces if t.startswith(home + '/user')])


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    unittest.main(warnings='ignore')
