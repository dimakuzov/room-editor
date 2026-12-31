"""Installs requirements.txt into its own environment in data/, never into the Python of the system."""
import glob
import hashlib
import logging
import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger('bridge')


def load(data):
    """Makes the packages importable. Returns an error text or None. Needs the internet only the first time."""
    with open(os.path.join(HERE, 'requirements.txt'), 'rb') as f:
        wanted = '%s %s %d.%d %s' % (sys.platform, platform.machine(), *sys.version_info[:2], hashlib.sha256(f.read()).hexdigest())
    env, done = os.path.join(data, 'venv'), os.path.join(data, 'venv', 'installed.txt')
    try:
        with open(done, encoding='utf-8') as f:
            ready = f.read() == wanted
    except FileNotFoundError:
        ready = False
    if not ready:
        log.info('PACKAGES installing cryptography, websockets, segno and certifi into %s, once', env)
        for command in ([sys.executable, '-m', 'venv', '--clear', env],
                        [os.path.join(env, 'Scripts' if os.name == 'nt' else 'bin', 'python'), '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary', ':all:', '-r', os.path.join(HERE, 'requirements.txt')]):
            try:
                r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
            except (OSError, subprocess.SubprocessError) as e:
                return 'The packages for the relay cannot be installed: %s' % e
            if r.returncode:
                log.error('PACKAGES %s failed (exit %d):\n%s', ' '.join(command[1:4]), r.returncode, (r.stdout + r.stderr)[-3000:])
                hint = ' On Ubuntu run first:  sudo apt install python3-venv' if 'ensurepip' in r.stdout + r.stderr else ' Is this computer online? The lines above say more.'
                return 'The packages for the relay cannot be installed.' + hint
        with open(done, 'w', encoding='utf-8') as f:
            f.write(wanted)
        log.info('PACKAGES installed')
    found = glob.glob(os.path.join(env, 'lib', 'python*', 'site-packages')) or glob.glob(os.path.join(env, 'Lib', 'site-packages'))
    if not found:
        return 'The folder %s is damaged. Delete it and start again.' % env
    if found[0] not in sys.path:
        sys.path.append(found[0])
    try:
        import certifi, cryptography, segno, websockets.sync.client      # noqa: F401, E401
    except ImportError as e:
        os.remove(done)             # the next start installs again
        return 'The packages for the relay do not work (%s). Start again to install them once more.' % e
    log.info('PACKAGES cryptography %s, websockets %s', cryptography.__version__, websockets.__version__)
    return None
