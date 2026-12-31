"""The only module that knows about Codex, the command line program of OpenAI, used with a ChatGPT login.
See model.py for the interface and codex_check.py for the test of the restrictions.

Codex has no switch that leaves only "write this one file", as Claude Code has. So here the model gets no usable tool at
all: photos are attached to the request, the answer is a JSON object {file, reply}, and this module writes the file.
The tools are switched off as far as Codex allows. It still carries out some calls that it has not offered, such as
view_image; there only its sandbox helps, whose profile allows reading nothing but the files of the system. Therefore
codex_check.py tries to break out before Codex is used.
"""
import glob
import json
import logging
import os
import re
import shutil
import subprocess
import threading

import codex_check
import codex_install
from model import Model, Result, find
from objects import write_atomic

MIN_VERSION = (0, 180, 0)       # the version the arguments below were tested with
APPS = ['/Applications/%s.app/Contents/Resources/codex' % a for a in ('Codex', 'ChatGPT')]
LAUNCHER = 'code_mode_host'     # runs the tools; without it the calls of the model fail
OFF = (LAUNCHER, 'shell_tool', 'unified_exec', 'shell_snapshot', 'apps', 'plugins', 'remote_plugin', 'hooks', 'multi_agent', 'image_generation', 'browser_use',
       'browser_use_external', 'computer_use', 'in_app_browser', 'goals', 'sleep_tool', 'tool_suggest', 'memories', 'view_image')
SETTINGS = ('cli_auth_credentials_store="file"', 'approval_policy="never"', 'project_doc_max_bytes=0', 'skills.include_instructions=false',
            'history.persistence="none"', 'analytics.enabled=false', 'default_permissions="bridge"', 'permissions.bridge.filesystem={":minimal"="read"}')
log = logging.getLogger('bridge')
SCHEMA = dict(type='object', properties=dict(file=dict(type=['string', 'null']), reply=dict(type='string')), required=['file', 'reply'], additionalProperties=False)
HARMLESS = ('agent_message', 'reasoning', 'error', 'todo_list')        # events of a run; anything else means that a tool was used
HOW = 'To install the right one:  bridge/start_bridge.command --setup --assistant codex'
SIGN_IN = 600                   # seconds the browser page may take

NOTICE = '''ChatGPT works through Codex, the program of OpenAI. Before you use it the first time:

  - Your commands and the list of things in the room go to OpenAI. Photos of a scan, and pictures
    of the camera that ChatGPT may look at while you talk, go there only if you agree in the app.
    The button Render sends what the screen shows, the names and places of the objects and your spoken wishes, and makes a picture with your plan.
  - Codex gets its own sign-in, only for this program. Your personal Codex settings, instructions and connections are not used.
  - Claude Code can be told to have no other tools. Codex cannot. Most are switched off, and for the
    others only the sandbox of Codex keeps your files closed. The bridge tries to break out at every start and refuses Codex if it can.
  - This relies on Codex itself. If OpenAI changes it, a new version may be refused. Then the bridge offers the one it was tested with.
  - The limits of your ChatGPT plan apply. OpenAI recommends API keys for automated use, so check for yourself that this use is fine.
'''


class Codex(Model):
    name, company, program = 'ChatGPT', 'OpenAI', 'Codex'
    keep_env = ('CODEX_CA_CERTIFICATE', 'SSL_CERT_FILE')
    folder = None               # where codex_install.py puts it, set by the bridge
    pictures = 'it was not checked yet'      # why ChatGPT cannot make pictures, '' when it can. Set by check()
    allowed = ()                # tools that a run may use
    needs = ()                  # names from OFF that stay on
    provider = ()               # only for the check: arguments for the local server

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.home = os.path.join(os.path.dirname(self.system_prompt), 'codex')     # own settings and sign-in, apart from ~/.codex
        self.thread = None          # number of the last run
        self.known, self.unfit, self.signed_out = None, False, False       # unfit: another version could do better
        self.login, self.login_url = None, None         # while the browser waits for the sign-in

    @property
    def sessions(self):
        """Always off. A resumed session would keep the instructions of its start and stay on the disk. The bridge sends the recent dialogue instead."""
        return False

    @sessions.setter
    def sessions(self, _):
        pass

    @classmethod
    def installed(cls):
        """The one installed for this project first, because it has the tested version. Then the user's own, then the one inside of the ChatGPT app."""
        return cls.folder and codex_install.path(cls.folder) or find('codex', APPS)

    def writing(self):
        return ('Your final answer has two fields. `file` is the complete content of one file, `%s`, as a text; null means that you write no file. `reply` is what the '
                'instructions below call your answer. You have no tools: no shell, no internet and no files. Do not call any, just answer.' % self.output)

    @staticmethod
    def photos():
        return 'All photos are attached to the message in the order of their numbers, the first picture is photo_01.jpg.'

    def env(self):
        os.makedirs(self.home, mode=0o700, exist_ok=True)
        return dict(super().env(), CODEX_HOME=self.home)

    def off(self):
        """Codex stops at names it does not know, so only those of the installed version are used."""
        if self.known is None:
            lines = [l.split() for l in self.quick('features', 'list').splitlines()]
            self.known = {l[0] for l in lines if len(l) >= 3 and l[1] != 'removed'}
        return [f for f in OFF if f in self.known and f not in self.needs]

    def arguments(self):
        with open(self.system_prompt, encoding='utf-8') as f:
            instructions = f.read()
        os.makedirs(self.home, mode=0o700, exist_ok=True)
        schema = os.path.join(self.home, 'answer.json')
        write_atomic(schema, json.dumps(SCHEMA))
        a = [self.command, 'exec']
        for photo in sorted(glob.glob(os.path.join(glob.escape(self.workdir), 'photo_*.jpg'))):
            a += ['-i', photo]
        a += ['--json', '--ephemeral', '--skip-git-repo-check', '--ignore-user-config', '--ignore-rules', '--no-subagents', '--web-search', 'disabled', '--output-schema', schema]
        for s in SETTINGS + ('developer_instructions=' + json.dumps(instructions, ensure_ascii=False),) + tuple(self.provider):
            a += ['-c', s]
        for f in self.off():
            a += ['--disable', f]
        if self.model:
            a += ['--model', self.model]
        if self.effort:
            a += ['-c', 'model_reasoning_effort=' + json.dumps(self.effort)]
        return a

    def painter(self, workdir, system_prompt):
        return CodexPainter(workdir, system_prompt, self.model, self.effort, command=self.command, output='nothing.json')

    # --- before the start ---

    def signed_in(self):
        """"ChatGPT", another way of signing in, or None."""
        m = re.search(r'Logged in using (.+)', self.quick('login', 'status', '-c', SETTINGS[0]))
        return m and m.group(1).strip()

    def sign_in(self):
        """Opens the browser and waits. What the user types there never comes to this program."""
        self.stop_sign_in()         # it would keep the port for the answer of the browser
        p = self.login = subprocess.Popen([self.command, 'login', '-c', SETTINGS[0]], env=self.env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        timer = threading.Timer(SIGN_IN, p.kill)
        timer.start()
        log.info('SIGN-IN with ChatGPT: a page has opened in the browser, waiting for at most %d minutes', SIGN_IN // 60)
        for line in p.stdout:
            m = re.search(r'https://auth\.openai\.com/\S+', line)
            if m:
                self.login_url = m.group(0)
        code = p.wait()
        timer.cancel()
        self.login, self.login_url = None, None
        log.info('SIGN-IN ended (exit %s)', code)

    def stop_sign_in(self):
        p = self.login
        if p and p.poll() is None:
            p.kill()
            p.wait()

    def check(self):
        self.unfit = not self.command
        if not self.command:
            return ['Codex is not installed. ' + HOW], []
        try:
            version = re.search(r'(\d+)\.(\d+)\.(\d+)', self.quick('--version'))
            if not version or tuple(map(int, version.groups())) < MIN_VERSION:
                self.unfit = True
                return ['Codex %s (%s) is too old, %s or newer is needed. %s' % (version.group(0) if version else '(unknown version)', self.command, '.'.join(map(str, MIN_VERSION)), HOW)], []
            login = self.signed_in()
            self.signed_out = login is None
            if login != 'ChatGPT':
                return ['Codex is %s. The page for it opens with:  bridge/service.sh sign-in' % ('signed in with "%s", not with ChatGPT' % login if login else 'not signed in for this program')], []
            if LAUNCHER not in self.off():
                self.unfit = True
                return ['Codex %s has no switch "%s" any more, so its tools cannot be switched off. It is not used.' % (version.group(0), LAUNCHER)], []
            problems, notes = codex_check.check(self)
            self.unfit = bool(problems)
            if not problems:
                Codex.pictures, more = codex_check.check_pictures(self)
                notes += more
        except (OSError, subprocess.SubprocessError) as e:
            self.unfit = True
            return ['Codex does not answer (%s): %s' % (self.command, e)], []
        return ['Codex %s: %s' % (version.group(0), p) for p in problems], ['Codex %s, signed in with ChatGPT, %s' % (version.group(0), self.command)] + notes

    # --- a run ---

    def run(self, prompt, session):
        """`session` belongs to Claude and is given back unchanged."""
        done = self.execute(self.arguments(), prompt)
        if not done:
            return Result('', session, 'ChatGPT did not answer within %d seconds.' % self.timeout, 'timeout')
        code, out, err = done
        texts, errors, used, usage = [], [], [], {}
        self.thread = None
        for line in out.splitlines():
            try:
                e = json.loads(line)
                kind, item = e.get('type'), e.get('item') or {}
            except (ValueError, AttributeError):
                continue
            if kind == 'item.completed' and item.get('type') == 'agent_message':
                texts.append(item.get('text') or '')
            elif kind == 'thread.started':
                self.thread = str(e.get('thread_id'))
            elif item and item.get('type') not in HARMLESS and not (item.get('type') == 'tool_call' and item.get('tool') in self.allowed):
                used.append('%s %s' % (item.get('type'), item.get('tool') or ''))
            elif kind == 'turn.failed':
                errors.append(str((e.get('error') or {}).get('message')))
            elif kind == 'error':
                errors.append(str(e.get('message')))
            elif kind == 'turn.completed':
                usage = e.get('usage') or {}
        detail = 'exit %d; tokens in %s (cached %s) out %s (thinking %s); %s' % (code, usage.get('input_tokens'), usage.get('cached_input_tokens'), usage.get('output_tokens'),
                                                                                usage.get('reasoning_output_tokens'), ' | '.join(errors + [err.strip()[-600:]]))
        if used:
            return Result('', session, 'ChatGPT used a tool it must not have. The answer was thrown away, the log on the computer says why.', 'TOOLS USED %s; %s' % (sorted(set(used)), detail))
        if code or not texts:
            return Result('', session, 'ChatGPT: ' + (errors[-1] if errors else 'no answer, the log on the computer says why.')[:300], detail)
        try:
            d = json.loads(texts[-1])
            file, reply = d['file'], d['reply']
            if not isinstance(reply, str) or not (file is None or isinstance(file, str)):
                raise ValueError('wrong types')
        except (ValueError, KeyError, TypeError) as e:
            return Result('', session, 'ChatGPT could not answer, the log on the computer says why.', '%s; answer without the agreed form (%r): %s' % (detail, e, texts[-1][-600:]))
        if file and file.strip():
            write_atomic(os.path.join(self.workdir, self.output), file)
        return Result(reply.strip(), session, None, detail)


class CodexPainter(Codex):
    """The run for the button Render: one photo goes in, one picture comes out. Only here image generation is on, and the
    starter of tools that it needs. The sandbox is the same: neither its script nor the image tool can read a file, the
    photo is attached to the request. Codex saves the picture in its own folder, and picture() takes it from there."""
    allowed = ('exec', 'wait', 'image_generation')
    needs = (LAUNCHER, 'image_generation')

    def writing(self):
        return 'Your final answer has two fields: `file` is always null, `reply` is your answer as a text. Use no other tool than image generation and what is needed to start it.'

    def folder_of_run(self):
        made = os.path.join(self.home, 'generated_images')
        return os.path.join(made, self.thread) if self.thread and re.fullmatch(r'[0-9a-f-]{8,64}', self.thread) else None

    def picture(self, target):
        """Moves the last picture of the run to `target`. False when there is none."""
        folder = self.folder_of_run()
        files = sorted(glob.glob(os.path.join(glob.escape(folder), '*.png')), key=os.path.getmtime) if folder else []
        if files:
            shutil.move(files[-1], target)
        self.forget()
        return bool(files)

    def forget(self):
        folder = self.folder_of_run()
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
