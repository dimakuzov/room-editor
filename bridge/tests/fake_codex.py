#!/usr/bin/env python3
"""Stand-in for the codex executable. script.json next to it: list of turns, each
{"write": <any JSON or text for the file>, "text": "...", "sleep": s, "error": "...", "tool": "...", "raw": "..."}."""
import json, os, sys, time
home = os.path.dirname(os.path.realpath(sys.argv[0])); a = sys.argv[1:]
def file(name, default): return open(home + '/' + name).read() if os.path.exists(home + '/' + name) else default
def event(**k): print(json.dumps(k))
if a == ['--version']: print(file('version', 'codex-cli 0.180.0')); sys.exit()
if a[:2] == ['login', 'status']: print(file('login', 'Logged in using ChatGPT'), file=sys.stderr); sys.exit()
if a == ['features', 'list']: print('code_mode_host   stable   true\nshell_tool   stable   true\nimage_generation   stable   true\nsleep_tool   removed   false'); sys.exit()
calls = home + '/calls.jsonl'
n = len(open(calls).readlines()) if os.path.exists(calls) else 0
with open(calls, 'a') as f:
    f.write(json.dumps(dict(args=a, env=dict(os.environ), cwd=os.getcwd(), prompt=sys.stdin.read(), images=[os.path.getsize(a[i + 1]) for i, x in enumerate(a) if x == '-i'])) + '\n')
script = json.load(open(home + '/script.json')); t = script[min(n, len(script) - 1)]
time.sleep(t.get('sleep', 0)); event(type='thread.started', thread_id='0123-abcd')
event(type='item.completed', item=dict(id='0', type='error', message='only a warning'))
if 'error' in t: event(type='error', message='Reconnecting'); event(type='turn.failed', error=dict(message=t['error'])); sys.exit(1)
if 'picture' in t:
    made = os.path.join(os.environ['CODEX_HOME'], 'generated_images', '0123-abcd'); os.makedirs(made); open(made + '/exec-1.png', 'wb').write(b'\x89PNG\r\n\x1a\n' + b'x' * 50)
    event(type='item.completed', item=dict(id='1', type='tool_call', tool='exec')); event(type='item.completed', item=dict(id='1', type='tool_call', tool='image_generation'))
if 'tool' in t: event(type='item.completed', item=dict(id='1', type=t['tool']))
w = t.get('write'); event(type='item.completed', item=dict(id='2', type='agent_message', text=t.get('raw') or json.dumps(dict(file=w if w is None or isinstance(w, str) else json.dumps(w), reply=t.get('text', 'ok')))))
event(type='turn.completed', usage=dict(input_tokens=10, cached_input_tokens=2, output_tokens=3, reasoning_output_tokens=1))
