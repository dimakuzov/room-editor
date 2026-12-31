"""Which assistant answers voice commands and looks at photos of a scan: Claude or ChatGPT."""
import json
import logging
import os
import re
import subprocess
import sys

import codex_install
import model_codex
from model_claude import Claude
from model_codex import Codex
from objects import loads, write_atomic

ASSISTANTS = dict(claude=Claude, codex=Codex)
log = logging.getLogger('bridge')


class Settings:
    """data/settings.json: {"assistant": "claude" or "codex", "codex_notice": true after the user has agreed}."""

    def __init__(self, data):
        self.path, self.values = os.path.join(data, 'settings.json'), {}
        self.read()

    def read(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                self.values = loads(f.read())
            if not isinstance(self.values, dict):
                raise ValueError('not an object')
        except FileNotFoundError:
            self.values = {}
        except (ValueError, OSError) as e:
            log.warning('SETTINGS %s cannot be read and is ignored: %s', self.path, e)
            self.values = {}

    def set(self, **values):
        self.read()                 # service.py may have written meanwhile
        self.values.update(values)
        write_atomic(self.path, json.dumps(self.values, indent=1))


def ask(question):
    """The answer in lower case, None when nobody can answer."""
    if not sys.stdin.isatty():
        return None
    print(question, end=' ', flush=True)
    return sys.stdin.readline().strip().lower()


def title(key):
    c = ASSISTANTS[key]
    return '%s (%s)' % (c.name, c.program)


def choose(settings, wanted=None):
    """(key of the assistant, reason for the log). Asks only if both are installed and nothing was chosen before."""
    if wanted:
        return wanted, 'from the command line'
    saved = settings.values.get('assistant')
    if isinstance(saved, str) and saved in ASSISTANTS:
        return saved, 'your last choice'
    installed = [k for k, c in ASSISTANTS.items() if c.installed()]
    if len(installed) == 1:
        return installed[0], 'the only one installed'
    answer = ask('\nWho should answer in the app?  1 %s   2 %s   Type 1 or 2:' % tuple(title(k) for k in ASSISTANTS))
    if answer in ('1', '2'):
        key = list(ASSISTANTS)[int(answer) - 1]
        settings.set(assistant=key)
        return key, 'your choice'
    return 'claude', 'nothing was chosen, %s' % ('both are installed' if installed else 'none is installed')


def install_codex(model, asked=False):
    """Puts the tested version into data/codex. An error text or None. `asked`: the user has agreed already."""
    if not codex_install.package():
        return 'Codex can be installed by this program only on a Mac.'
    if not asked and ask('Download Codex %s from OpenAI (%d MB, from the npm registry) into %s? Type yes or no:' % (codex_install.VERSION, codex_install.MEGABYTES, model.folder)) not in ('y', 'yes'):
        return 'Codex was not installed.'
    error = codex_install.install(model.folder)
    if not error:
        model.command, model.known = codex_install.path(model.folder), None
    return error


def set_up(settings, key, model, blender):
    """`--setup`: everything that needs no answer of the user. Prints what is left. Returns the exit code."""
    print('\nSetup for %s' % title(key))
    left, version = [], None
    if key == 'codex':
        if model.command:
            try:
                version = re.search(r'(\d+)\.(\d+)\.(\d+)', model.quick('--version'))
            except (OSError, subprocess.SubprocessError) as e:
                log.warning('SETUP Codex does not answer: %s', e)
        if not version or tuple(map(int, version.groups())) < model_codex.MIN_VERSION:
            error = install_codex(model, asked=True)
            if error:
                left.append(error)
        else:
            log.info('SETUP Codex %s is there: %s', version.group(0), model.command)
    else:
        left += model.check()[0]
    if blender:
        left.append(blender)
    settings.set(assistant=key)
    print('\nMissing:\n' + '\n'.join('  - ' + t for t in left) if left else '\nEverything is installed.')
    if key == 'codex' and settings.values.get('codex_notice') is not True:
        print('The user still has to agree to the limits of ChatGPT here: show them with --limits, and after the yes run this again with --accept-limits.')
    print('Then start the bridge:  bridge/service.sh start\n', flush=True)
    return 1 if left else 0


def prepare(settings, model, browser=True):
    """Notice, sign-in and checks. Returns (problems, notes). `browser`: whether a page for the sign-in may open."""
    if not isinstance(model, Codex):
        return model.check()
    if settings.values.get('codex_notice') is not True:
        if sys.stdin.isatty():
            print('\n' + model_codex.NOTICE)
        answer = ask('Use ChatGPT with these limits? Type yes or no:')
        if answer not in ('y', 'yes'):
            log.info('ASSISTANT the notice about ChatGPT was not accepted (%s)', 'nobody was asked' if answer is None else answer or 'empty answer')
            return ['ChatGPT is not used, because its limits were not accepted. An assistant in a chat shows them with  bridge/service.sh limits  and after the yes of the user runs  bridge/service.sh assistant codex --accept-limits'], []
        settings.set(codex_notice=True)
    problems, notes = sign_in_and_check(model, browser)
    # Missing, too old, or refused by the check: the tested version may do.
    own = codex_install.path(model.folder)
    if model.unfit and sys.stdin.isatty() and codex_install.package() and not (own and model.command == own):
        print('\n  ' + '\n  '.join(problems))
        error = install_codex(model)
        if error:
            return problems + [error], notes
        problems, notes = sign_in_and_check(model, browser)
    return problems, notes


def sign_in_and_check(model, browser=True):
    problems, notes = model.check()
    if model.signed_out and browser:
        print('Sign in with ChatGPT on the page that opens in the browser.', flush=True)
        model.sign_in()
        problems, notes = model.check()
    return problems, notes
