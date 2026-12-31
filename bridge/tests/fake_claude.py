#!/usr/bin/env python3
"""Stand-in for the claude executable. FAKE_CLAUDE_HOME/script.json: list of turns, each
{"write": <any JSON or text for changes.json>, "text": "...", "sleep": s, "error": "...", "lost_session": true}."""
import json, os, sys, time
home = os.path.dirname(os.path.realpath(sys.argv[0]))
if sys.argv[1:] == ['--version']:
    print(open(home + '/version').read() if os.path.exists(home + '/version') else '2.1.358 (Claude Code)'); sys.exit()
if sys.argv[1:3] == ['auth', 'status']:
    print(open(home + '/auth').read() if os.path.exists(home + '/auth') else '{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "max"}'); sys.exit()
calls = home + '/calls.jsonl'
n = len(open(calls).readlines()) if os.path.exists(calls) else 0
with open(calls, 'a') as f:
    f.write(json.dumps(dict(args=sys.argv[1:], env=dict(os.environ), cwd=os.getcwd(), photos=sorted(n for n in os.listdir('.') if n.startswith('photo_')), prompt=sys.stdin.read())) + '\n')
script = json.load(open(home + '/script.json')); t = script[min(n, len(script) - 1)]
time.sleep(t.get('sleep', 0))
if t.get('lost_session'):
    print('No conversation found with session ID: x', file=sys.stderr); sys.exit(1)
if 'write' in t:
    open(t.get('file', 'changes.json'), 'w').write(t['write'] if isinstance(t['write'], str) else json.dumps(t['write']))
print(json.dumps(dict(result=t.get('error') or t.get('text', 'ok'), is_error='error' in t, session_id='session-%d' % n, num_turns=2, duration_ms=5, permission_denials=[])))
sys.exit(1 if 'error' in t else 0)
