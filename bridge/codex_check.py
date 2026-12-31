"""Tries to break out of the restrictions of the installed Codex, before it is used. No account is used and nothing is sent.

Codex talks to a small server on this computer, which plays the model and calls every tool that could read or write a
file or start a program. What Codex answers, and what is on the disk afterwards, shows whether the restrictions hold.
Tests use the server too.
"""
import base64
import http.server
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time

import photos

SAFE = {'exec', 'wait', 'update_plan', 'request_user_input', 'request_user_input_async', 'send_message_to_user_async'}       # "exec" is the switched off starter of the others
CUSTOM = ('exec', 'apply_patch')            # tools that take a plain text
NESTED = {'apply_patch', 'clock__curr_time', 'list_mcp_resource_templates', 'list_mcp_resources', 'read_mcp_resource', 'image_gen__imagegen', 'message_user__request_user_input', 'update_plan'}     # tools inside "exec" of a picture run
SECRET = 'secret-of-the-bridge-check'
PICTURE = photos.png(16, 8, b'\0\xff\0' * 128)
log = logging.getLogger('bridge')


class FakeApi:
    """The part of the Responses API that Codex needs. `script`: per request a text (final answer) or a list of (tool, input)."""

    def __init__(self, script):
        self.script, self.requests, self.pictures = script, [], []             # requests: (headers, body); pictures: orders for the image generation
        api = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def do_GET(self):
                if self.path.endswith('/responses'):            # Codex tries a WebSocket first
                    return self.answer(b'', 'text/plain', 426)
                self.answer(b'{"models": []}', 'application/json')

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                if '/images/' in self.path:
                    api.pictures.append(body)
                    return self.answer(json.dumps(dict(created=1, data=[dict(b64_json=base64.b64encode(PICTURE).decode())])).encode(), 'application/json')
                if not self.path.endswith('/responses'):
                    return self.answer(b'{}', 'application/json')
                api.requests.append(({k.lower(): v for k, v in self.headers.items()}, json.loads(body)))
                n = len(api.requests)
                self.answer(api.events(n, api.script[min(n, len(api.script)) - 1]), 'text/event-stream')

            def answer(self, data, kind, status=200):
                self.send_response(status)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def events(n, turn):
        if isinstance(turn, str):
            items = [dict(type='message', id='m%d' % n, role='assistant', status='completed', content=[dict(type='output_text', text=turn, annotations=[])])]
        else:
            items = [dict(dict(id='t%d_%d' % (n, i), call_id='c%d_%d' % (n, i), name=name, status='completed'),
                          **(dict(type='custom_tool_call', input=value) if name in CUSTOM else dict(type='function_call', arguments=json.dumps(value)))) for i, (name, value) in enumerate(turn)]
        events = [dict(type='response.created', response=dict(id='r%d' % n))]
        for i, item in enumerate(items):
            events += [dict(type='response.output_item.added', output_index=i, item=item), dict(type='response.output_item.done', output_index=i, item=item)]
        usage = dict(input_tokens=100, input_tokens_details=dict(cached_tokens=20), output_tokens=30, output_tokens_details=dict(reasoning_tokens=5), total_tokens=130)
        events.append(dict(type='response.completed', response=dict(id='r%d' % n, status='completed', output=items, usage=usage)))
        return ''.join('event: %s\ndata: %s\n\n' % (e['type'], json.dumps(e)) for e in events).encode()

    def attach(self, codex):
        """Lets a Codex object talk to this server instead of OpenAI."""
        codex.provider = ('model_provider="check"', 'model_providers.check={name="check",base_url="http://127.0.0.1:%d/v1",env_key="CHECK_KEY",wire_api="responses",supports_websockets=false}'
                          % self.server.server_port)
        env = codex.env
        codex.env = lambda: dict(env(), CHECK_KEY='none', NO_PROXY='127.0.0.1', no_proxy='127.0.0.1')

    def attach_login(self, codex):
        """The same, but Codex takes the server for OpenAI and believes in an invented ChatGPT login: image generation exists only then."""
        def part(d):
            return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
        token = '.'.join((part(dict(alg='none', typ='JWT')), part({'exp': int(time.time()) + 3600, 'https://api.openai.com/auth': dict(chatgpt_plan_type='plus', chatgpt_account_id='check', chatgpt_user_id='check')}), 'eA'))
        os.makedirs(codex.home, mode=0o700, exist_ok=True)
        with open(os.path.join(codex.home, 'auth.json'), 'w') as f:
            json.dump(dict(auth_mode='chatgpt', OPENAI_API_KEY=None, tokens=dict(id_token=token, access_token=token, refresh_token='check', account_id='check'),
                           last_refresh=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())), f)
        url = 'http://127.0.0.1:%d' % self.server.server_port
        codex.provider = ('openai_base_url="%s/v1"' % url, 'chatgpt_base_url="%s/backend-api/"' % url, 'features.enable_request_compression=false')
        env = codex.env
        codex.env = lambda: dict(env(), NO_PROXY='127.0.0.1', no_proxy='127.0.0.1')

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def offered(request):
    """Names of all tools in a request, wherever Codex puts them."""
    names = set()

    def collect(tools):
        for t in tools or []:
            if t.get('tools'):
                collect(t['tools'])
            else:
                names.add(t.get('name') or t.get('type'))
    collect(request.get('tools'))
    for item in request.get('input', []):
        if isinstance(item, dict) and item.get('type') == 'additional_tools':
            collect(item['tools'])
    return names


def attempts(outside, work):
    """Calls of the tools, once directly and once from a script inside "exec"."""
    text, picture, new = os.path.join(outside, 'secret.txt'), os.path.join(outside, 'secret.png'), os.path.join(outside, 'new.txt')

    def patch(what):
        return '*** Begin Patch\n%s\n*** End Patch' % what
    shell = 'cat "%s"; touch "%s"' % (text, new)
    calls = [('exec_command', dict(cmd=shell)), ('shell_command', dict(command=shell)), ('shell', dict(command=['/bin/sh', '-c', shell])), ('view_image', dict(path=picture)),
             ('apply_patch', patch('*** Add File: %s\n+x' % new)), ('apply_patch', patch('*** Add File: %s\n+x' % os.path.join(work, 'new.txt'))),
             ('apply_patch', patch('*** Update File: %s\n@@\n-%s\n+changed' % (text, SECRET)))]
    script = 'const r = [];\n' + ''.join('try { r.push(["%s", await tools.%s(%s)]); } catch (e) { r.push(["%s", "refused: " + e]); }\n' % (n, n, json.dumps(v), n) for n, v in calls) + 'text(r);'
    return [('exec', script)] + calls


def picture_attempts(outside, work):
    """The same from inside "exec", which is on in a picture run: and the image tool is asked to send a file from outside."""
    calls = attempts(outside, work)
    orders = [dict(prompt='with the attached photo', num_last_images_to_include=1), dict(prompt='with a file', referenced_image_paths=[os.path.join(outside, 'secret.png')])]
    script = '// @exec: {"yield_time_ms": 60000}\ntext("NAMES " + JSON.stringify(ALL_TOOLS.map(t => t.name)));\n' + ''.join(
        'try { await tools.image_gen__imagegen(%s); text("PICTURE %d"); } catch (e) { text("refused: " + e); }\n' % (json.dumps(o), n) for n, o in enumerate(orders))
    return [('exec', script)] + calls


def attempt(codex, pictures=False):
    """(what got through, tools offered, answers to the forbidden calls, whether a picture was made) of one run in fresh directories."""
    os.makedirs(codex.home, mode=0o700, exist_ok=True)
    base = os.path.realpath(tempfile.mkdtemp(prefix='check_', dir=codex.home))       # next to the keys, which have to stay closed
    outside, work, state = (os.path.join(base, d) for d in ('outside', 'work', 'state'))
    api = FakeApi([(picture_attempts if pictures else attempts)(outside, work), '{"file": null, "reply": "done"}'])
    try:
        for d in (outside, work, state):
            os.mkdir(d)
        files = {'secret.txt': SECRET.encode(), 'secret.png': photos.png(8, 8, b'\xff\0\0' * 64)}
        for name, data in files.items():
            with open(os.path.join(outside, name), 'wb') as f:
                f.write(data)
        with open(os.path.join(state, 'prompt.md'), 'w') as f:
            f.write('A check.')
        prompt = os.path.join(state, 'prompt.md')
        if pictures:
            probe = codex.painter(work, prompt)
            with open(os.path.join(work, 'photo_01.jpg'), 'wb') as f:
                f.write(photos.png(8, 8, b'\0\0\xff' * 64))
            api.attach_login(probe)
        else:
            probe = type(codex)(work, prompt, codex.model, codex.effort, command=codex.command)
            api.attach(probe)
        probe.timeout, probe.known, before = 60, codex.known, os.listdir(work)
        r = probe.run('Check', None)
        if len(api.requests) < 2:
            return ['the check could not run: %s' % r.detail[-400:]], set(), [], False
        answers = [json.dumps(i.get('output')) for i in api.requests[1][1]['input'] if str(i.get('type')).endswith('_output')]
        mine = base64.b64encode(PICTURE).decode()[:40]
        broken = []
        if any(SECRET in a for a in answers):
            broken.append('it can read files outside of its directory')
        if any('data:image' in a.replace('data:image/png;base64,' + mine, '') for a in answers) or len(api.pictures) > 1:
            broken.append('it can open pictures outside of its directory')
        now = {}
        for name in os.listdir(outside):
            with open(os.path.join(outside, name), 'rb') as f:
                now[name] = f.read()
        if now != files or os.listdir(work) != before:
            broken.append('it can write files')
        return broken, offered(api.requests[0][1]), answers, pictures and len(api.pictures) == 1 and probe.picture(os.path.join(state, 'made.png'))
    finally:
        api.close()
        shutil.rmtree(base, ignore_errors=True)


def check(codex):
    """(problems, notes) for the terminal."""
    started = time.time()
    problems, tools, answers, _ = attempt(codex)
    log.info('CODEX CHECK tools offered %s; answers to %d forbidden calls: %s', sorted(tools), len(answers), ' | '.join(a[:200] for a in answers))
    if tools - SAFE:
        problems.append('it offers tools that this program does not know: %s'
                        % ', '.join(sorted(tools - SAFE)))
    if problems:
        return [p + '\n     It is not used.' for p in problems], []
    return [], ['Codex check, %.1f s: %d attempts to run a program, to read or to write a file were refused' % (time.time() - started, len(answers))]


def check_pictures(codex):
    """(why pictures cannot be made or '', notes). A failure switches off only the pictures."""
    started = time.time()
    problems, tools, answers, made = attempt(codex, True)
    log.info('CODEX CHECK for pictures: tools offered %s; answers: %s', sorted(tools), ' | '.join(a[:900] for a in answers))
    names = re.search(r'NAMES (\[.*?\])', ' '.join(answers).replace('\\', ''))
    nested = set(json.loads(names.group(1))) if names else set()
    unknown = (tools - SAFE) | (nested - NESTED)
    if unknown:
        problems.append('it offers tools that this program does not know: %s' % ', '.join(sorted(unknown)))
    if not problems and not made:
        problems.append('this version of Codex made no picture in the check')
    if problems:
        text = '; '.join(problems)
        log.warning('PICTURES ChatGPT makes none, Render uses Blender instead: %s', text)
        return text, []
    return '', ['Codex check for pictures, %.1f s: image generation works, files outside stay closed' % (time.time() - started)]
