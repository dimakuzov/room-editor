"""What the two assistants, Claude Code and Codex, have in common. bridge.py uses only this interface:

    check() -> (problems, notes)            lists of texts for the terminal, problems stop the start
    run(prompt, session) -> Result          the file named by `output` is in `workdir` afterwards, if the assistant wrote one
    stop()                                  ends a running request
    writing(), photos()                     the sentences of the instructions that differ between the assistants
"""
import collections
import os
import shutil
import signal
import subprocess

Result = collections.namedtuple('Result', 'text session error detail')      # error: text for the user or None
KEEP_ENV = ('HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY')


def find(name, extra=()):
    """Finder starts Terminal scripts with a short PATH, so the usual places and the login shell are asked too."""
    home = os.path.expanduser('~')
    path = os.pathsep.join([os.environ.get('PATH', ''), home + '/.local/bin', '/opt/homebrew/bin', '/usr/local/bin'])
    found = shutil.which(name, path=path) or next((p for p in extra if os.access(p, os.X_OK)), None)
    if not found and os.path.exists('/bin/zsh'):
        try:
            out = subprocess.run(['/bin/zsh', '-ilc', 'command -v ' + name], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15).stdout
            found = next((l for l in reversed(out.split('\n')) if l.startswith('/') and os.access(l, os.X_OK)), None)
        except (OSError, subprocess.SubprocessError):
            pass
    return found


class Model:
    name = company = program = ''           # for the user: "Claude", "Anthropic", "Claude Code"
    keep_env = ()                           # variables of this program that are passed on

    def __init__(self, workdir, system_prompt, model=None, effort=None, timeout=240, command=None, output='changes.json', turns=12, sessions=True):
        self.output, self.turns, self.sessions = output, turns, sessions      # sessions=False: every run starts from nothing and leaves nothing
        self.workdir, self.system_prompt, self.model, self.effort, self.timeout = workdir, system_prompt, model, effort, timeout
        self.command, self.process = command or self.installed(), None

    @classmethod
    def installed(cls):
        """Path of the program or None."""
        raise NotImplementedError

    def env(self):
        """An allow list: API keys, gateways and other provider settings never reach the child, so the run
        always uses the subscription login."""
        env = {k: os.environ[k] for k in KEEP_ENV + self.keep_env if k in os.environ}
        env['PATH'] = os.pathsep.join([os.path.dirname(self.command), '/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin'])
        return env

    def quick(self, *args):
        r = subprocess.run([self.command] + list(args), env=self.env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        return r.stdout + r.stderr

    def execute(self, arguments, prompt):
        """(exit code, output, errors), or None after the timeout."""
        process = self.process = subprocess.Popen(arguments, cwd=self.workdir, env=self.env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                  stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', start_new_session=True)
        try:
            out, err = process.communicate(prompt, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.stop()
            process.communicate()
            return None
        return process.returncode, out, err

    def painter(self, workdir, system_prompt):
        """The same assistant for photorealistic pictures, None if it cannot make them."""
        return None

    def stop(self):
        if self.process and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
