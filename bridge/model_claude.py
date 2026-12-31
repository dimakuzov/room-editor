"""The only module that knows about Claude Code, see model.py for the interface."""
import json
import re
import subprocess

from model import Model, Result, find

MIN_VERSION = (2, 1, 259)       # --restricted 2.1.248, --system-prompt-snapshot 2.1.257, --permission-prompts 2.1.259


class Claude(Model):
    name, company, program = 'Claude', 'Anthropic', 'Claude Code'
    keep_env = ('CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_OAUTH_TOKEN', 'NODE_EXTRA_CA_CERTS')

    @classmethod
    def installed(cls):
        return find('claude')

    def writing(self):
        return 'Write one file, `%s`, in the working directory, once and complete. You have no other tools: no shell and no internet.' % self.output

    @staticmethod
    def photos():
        return 'Look at every photo in the working directory with your Read tool.'

    def env(self):
        return dict(super().env(), CLAUDE_CODE_DISABLE_AUTO_MEMORY='1', CLAUDE_CODE_DISABLE_CLAUDE_MDS='1', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')

    def arguments(self, session):
        a = [self.command, '-p', '--output-format', 'json',
             # Ignores the user's own settings, hooks and permission rules, removes shell and web tools,
             # confines file tools to the working directory. --bare is not used: it ignores the subscription login.
             '--restricted', '--strict-mcp-config', '--disable-slash-commands', '--no-chrome',
             '--tools', 'Read,Write,Edit', '--allowedTools', 'Edit(./%s)' % self.output,
             '--permission-mode', 'dontAsk', '--permission-prompts', 'none', '--max-turns', str(self.turns),
             '--system-prompt-file', self.system_prompt, '--system-prompt-snapshot', 'off']
        if not self.sessions:
            a.append('--no-session-persistence')
        for flag, value in (('--model', self.model), ('--effort', self.effort), ('--resume', session)):
            if value:
                a += [flag, value]
        return a

    def check(self):
        if not self.command:
            return ['Claude Code is not installed. Run:  curl -fsSL https://claude.ai/install.sh | bash'], []
        try:
            version = re.search(r'(\d+)\.(\d+)\.(\d+)', self.quick('--version'))
            if not version or tuple(map(int, version.groups())) < MIN_VERSION:
                return ['Claude Code %s is too old, %s or newer is needed. Run:  claude update'
                        % (version.group(0) if version else '(unknown version)', '.'.join(map(str, MIN_VERSION)))], []
            out = self.quick('auth', 'status')
            status = json.loads(out[out.index('{'):out.rindex('}') + 1])
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            return ['Claude Code does not answer (%s): %s' % (self.command, e)], []
        if not status.get('loggedIn'):
            return ['Claude Code is not logged in. Run:  claude auth login'], []
        if status.get('authMethod') not in ('claude.ai', 'oauth_token'):
            return ['Claude Code is logged in with "%s", not with a subscription. Run:  claude auth login'
                    % status.get('authMethod')], []
        return [], ['Claude Code %s, login %s, plan %s' % (version.group(0), status['authMethod'], status.get('subscriptionType'))]

    def run(self, prompt, session):
        done = self.execute(self.arguments(session), prompt)
        if not done:
            return Result('', session, 'Claude did not answer within %d seconds.' % self.timeout, 'timeout')
        code, out, err = done
        detail = 'exit %d; %s' % (code, err.strip()[-600:])
        if session and 'No conversation found' in err + out:
            return self.run(prompt, None)
        try:
            d = json.loads(out.strip().split('\n')[-1])
            text = d.get('result') or ''
        except (ValueError, AttributeError):
            return Result('', session, 'Claude could not answer, the log on the computer says why.', detail + out[-600:])
        usage = d.get('usage') or {}
        detail += '; turns %s, %.1f s, tokens in %s (cached %s) out %s, refused tools %s' % (d.get('num_turns'), (d.get('duration_ms') or 0) / 1000, usage.get('input_tokens'),
                                                         usage.get('cache_read_input_tokens'), usage.get('output_tokens'),
                                                         [x.get('tool_name') for x in d.get('permission_denials') or []])
        if d.get('is_error') or code:
            return Result('', session, 'Claude: ' + (text or str(d.get('subtype')))[:300], detail)
        return Result(text.strip(), (d.get('session_id') or session) if self.sessions else None, None, detail)
