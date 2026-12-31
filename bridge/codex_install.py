"""Installs Codex, the command line program of OpenAI, for this project only: into data/codex, without Homebrew, Node.js or a password.

It is the package that OpenAI publishes for macOS in the npm registry, in the version this project is tested with. The
download is used only if its SHA-512 is the one below, so neither the network nor the registry can put in something else.
For a new version change VERSION and the two hashes: "integrity" in https://registry.npmjs.org/@openai/codex/<version>-darwin-arm64
"""
import base64
import hashlib
import logging
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time

VERSION, MEGABYTES = '0.180.0', 160
URL = 'https://registry.npmjs.org/@openai/codex/-/codex-%s-%s.tgz'
PACKAGES = {('darwin', 'arm64'): ('darwin-arm64', 'aarch64-apple-darwin', '19IG8fNGmwNPqdkP9EusfDJKCP1iexr+WqpgUMSBD5fSstK25p4G+g4w43G1Mlu286PI+nFEDWyA1bjVSTxAJA=='),
            ('darwin', 'x86_64'): ('darwin-x64', 'x86_64-apple-darwin', 'ActayWiZ1sOVQCZkZEMFzRB5eEYi8Baiesav+QLZSkwjH8ZTPMRVVM/9mRkHRXv0LYdsjYrEr8okKSPNiqmHCA==')}
LEFT_OUT = 'codex-resources/voice/'          # talking to Codex is not used here
log = logging.getLogger('bridge')


def package():
    return PACKAGES.get((sys.platform, platform.machine()))


def path(folder):
    """The installed program or None. A new VERSION of this project means a new installation."""
    p = package()
    file = p and folder and os.path.join(folder, VERSION, p[1], 'bin', 'codex')
    return file if file and os.access(file, os.X_OK) else None


def install(folder):
    """An error text or None."""
    p, started = package(), time.time()
    if not p:
        return 'Codex can be installed by this program only on a Mac.'
    name, target, expected = p
    os.makedirs(folder, mode=0o700, exist_ok=True)
    temporary, archive = os.path.join(folder, 'unfinished'), os.path.join(folder, 'download.tgz')
    url = URL % (VERSION, name)
    try:
        shutil.rmtree(temporary, ignore_errors=True)
        log.info('CODEX INSTALL %s into %s', url, folder)
        # curl instead of Python, because Python from python.org comes without certificates
        r = subprocess.run(['curl', '--fail', '--location', '--proto', '=https', '--retry', '3', '--connect-timeout', '20', '--progress-bar' if sys.stderr.isatty() else '--silent', '--show-error', '-o', archive, url],
                           stdin=subprocess.DEVNULL, timeout=3600)
        if r.returncode:
            return 'Codex could not be downloaded from %s (curl %d). Is this computer online?' % (url, r.returncode)
        digest = hashlib.sha512()
        with open(archive, 'rb') as f:
            for block in iter(lambda: f.read(1 << 20), b''):
                digest.update(block)
        found = base64.b64encode(digest.digest()).decode()
        if found != expected:
            log.error('CODEX INSTALL REFUSED, SHA-512 %s, expected %s, %d bytes', found, expected, os.path.getsize(archive))
            return 'The downloaded Codex is not the expected file. It was deleted and not started.'
        prefix = 'package/vendor/%s/' % target
        with tarfile.open(archive) as t:
            for m in t:
                part = m.name[len(prefix):]
                if m.isfile() and m.name.startswith(prefix) and not part.startswith(LEFT_OUT) and '..' not in part.split('/'):
                    file = os.path.join(temporary, target, part)
                    os.makedirs(os.path.dirname(file), exist_ok=True)
                    with open(file, 'wb') as f:
                        shutil.copyfileobj(t.extractfile(m), f, 1 << 20)
                    os.chmod(file, 0o755 if m.mode & 0o100 else 0o644)
        final = os.path.join(folder, VERSION)
        shutil.rmtree(final, ignore_errors=True)
        os.rename(temporary, final)
        if not path(folder):
            return 'The package of Codex has an unknown structure.'
        for old in os.listdir(folder):          # versions of earlier updates of this project
            if old != VERSION and os.path.isdir(os.path.join(folder, old)):
                shutil.rmtree(os.path.join(folder, old), ignore_errors=True)
        log.info('CODEX INSTALL done in %.0f s, SHA-512 is right: %s', time.time() - started, path(folder))
        return None
    except (OSError, EOFError, tarfile.TarError, subprocess.SubprocessError) as e:
        log.exception('CODEX INSTALL failed')
        return 'Codex could not be installed: %s' % e
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
        if os.path.exists(archive):
            os.remove(archive)
