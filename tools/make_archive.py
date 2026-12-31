#!/usr/bin/env python3
"""For developers: builds the archive that users get, with the git history, so that an installation always knows its version.

    python3 tools/make_archive.py [folder for the archive]          (without a folder: dist/, ignored by git)

It is made from a fresh clone of the last commit, never from this folder: uncommitted and ignored files (data/, LocalRooms/)
cannot get in. The clone loses everything local: remotes, hooks, reflogs, settings of git. Then the archive
is unpacked again and checked; if anything is wrong, no archive is left. Python 3.9 and git, nothing else.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = 'room_viewer'                             # the folder in the archive
PRIVATE = ('data', 'LocalRooms')
CONFIG = '[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n'
IN_GIT = {'HEAD', 'config', 'index', 'objects', 'packed-refs', 'refs', 'shallow'}      # all that may be at the top of .git; shallow is refused below
# No setting, template or hook of this computer has a say.
ENV = dict({k: v for k, v in os.environ.items() if not k.startswith('GIT_')}, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TEMPLATE_DIR='', LC_ALL='C')


def git(folder, *a):
    r = subprocess.run(['git', '-C', folder, *a], env=ENV, capture_output=True, text=True, errors='replace')
    if r.returncode:
        raise SystemExit('FAILED: git %s\n%s' % (' '.join(a), r.stderr.strip()))
    return r.stdout.strip()


def files(folder):
    return sorted(os.path.relpath(os.path.join(d, f), folder) for d, _, fs in os.walk(folder) for f in fs)


def clean_clone(repo, folder):
    branch = git(repo, 'symbolic-ref', '--short', 'HEAD')
    git(os.path.dirname(folder), 'clone', '--quiet', '--no-local', '--no-tags', '--single-branch', '--branch', branch, '--template=', repo, folder)
    git(folder, 'remote', 'remove', 'origin')
    git(folder, 'pack-refs', '--all')
    g = os.path.join(folder, '.git')
    shutil.rmtree(g + '/refs/remotes', True)            # an empty pointer to the branch of the remote is left there
    for n in os.listdir(g):
        if n not in IN_GIT:
            p = os.path.join(g, n)
            print('  left out: .git/' + n)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    with open(os.path.join(g, 'config'), 'w') as f:
        f.write(CONFIG)
    return branch


def pack(folder, path):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for d, ds, fs in os.walk(folder):
            ds.sort()
            z.write(d, os.path.relpath(d, os.path.dirname(folder)))             # also empty folders, .git/refs must exist
            for f in sorted(fs):
                z.write(os.path.join(d, f), os.path.relpath(os.path.join(d, f), os.path.dirname(folder)))


def unpack(path, folder):
    with zipfile.ZipFile(path) as z:
        for i in z.infolist():
            p = z.extract(i, folder)
            if not i.is_dir():                  # zipfile forgets the permissions, Finder and unzip do not
                os.chmod(p, (i.external_attr >> 16) & 0o777)


def check(folder, repo, commit):
    """What is wrong with the unpacked archive."""
    bad = []
    def expect(ok, text):
        print('  %s %s' % ('ok     ' if ok else 'WRONG  ', text))
        if not ok:
            bad.append(text)
    expect(git(folder, 'rev-parse', 'HEAD') == commit, 'version %s' % commit)
    expect(git(folder, 'status', '--porcelain', '--ignored') == '', 'git status is clean, no ignored files')
    n = git(folder, 'rev-list', '--count', 'HEAD')
    expect(n == git(repo, 'rev-list', '--count', commit) and not os.path.exists(folder + '/.git/shallow'), 'whole history, %s commits' % n)
    git(folder, 'fsck', '--full', '--strict')
    tracked = git(folder, '-c', 'core.quotePath=false', 'ls-files').split('\n')
    expect(sorted(f for f in files(folder) if not f.startswith('.git' + os.sep)) == sorted(tracked), 'exactly the %d files of the commit' % len(tracked))
    programs = [l.split('\t')[1] for l in git(folder, '-c', 'core.quotePath=false', 'ls-files', '-s').split('\n') if l.startswith('100755')]
    expect(all(os.access(os.path.join(folder, f), os.X_OK) for f in programs), 'executable: ' + ', '.join(programs))
    past = set(git(folder, '-c', 'core.quotePath=false', 'log', '--format=', '--name-only', 'HEAD').split('\n'))
    private = sorted(f for f in past | set(tracked) if f.split('/')[0] in PRIVATE)
    expect(not private, 'no private files, also not in the history' + (': ' + ', '.join(private[:5]) if private else ''))
    top = set(os.listdir(folder + '/.git'))
    with open(folder + '/.git/config') as f:
        expect(f.read() == CONFIG and top <= IN_GIT and git(folder, 'for-each-ref', '--format=%(refname)').count('\n') == 0, 'nothing local in .git: ' + ', '.join(sorted(top)))
    # Names and paths of this computer in the files, in the texts of the commits, and in the small files of .git.
    home = os.path.expanduser('~').rstrip('/')
    words = [w for w in {home if home.count('/') > 1 else '', os.path.realpath(repo)} if w]
    found = [f for f in files(folder) if not f.startswith(os.path.join('.git', 'objects')) for d in [open(os.path.join(folder, f), 'rb').read()] if any(w.encode() in d for w in words)]
    if any(w in git(folder, 'log', '--format=%an %ae %cn %ce %B') for w in words):
        found.append('messages of the commits')
    for w in words:
        if git(folder, 'log', '--format=%h', '-S' + w):
            found.append('older versions of files')
    expect(not found, 'no path of this computer' + (': ' + ', '.join(sorted(set(found))) if found else ''))
    print('  authors: ' + ', '.join(sorted(set(git(folder, 'log', '--format=%an <%ae>%n%cn <%ce>').split('\n')))) + '   <- everybody with the archive sees them')
    return bad


def main(out):
    commit = git(REPO, 'rev-parse', 'HEAD')
    if git(REPO, 'rev-parse', '--is-shallow-repository') == 'true':
        raise SystemExit('FAILED: this folder has only a part of the history. Run  git fetch --unshallow  first.')
    changed = git(REPO, 'status', '--porcelain')
    if changed:
        print('NOT IN THE ARCHIVE, because not committed:\n' + changed)
    first = git(REPO, 'log', '--reverse', '--format=%H', '--grep=^Action: ').split('\n')[0]
    without = [l for l in git(REPO, 'log', '--format=%h %s%x1f%b%x1e', *([first + '..HEAD'] if first else [])).split('\x1e') if l.strip() and not re.search(r'^Action: \S', l.split('\x1f')[-1], re.M)]
    if without:
        print('WARNING, no line "Action: ..." (see AGENTS.md), a computer that updates will do nothing for:\n  ' + '\n  '.join(l.split('\x1f')[0].strip() for l in without))
    name = '%s-%s-%s.zip' % (TOP, git(REPO, 'log', '-1', '--format=%cd', '--date=short'), commit[:7])
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, name)
    with tempfile.TemporaryDirectory() as d:
        os.mkdir(d + '/new')
        os.mkdir(d + '/test')
        print('Clone of the last commit: %s' % git(REPO, 'log', '-1', '--format=%h %s'))
        branch = clean_clone(REPO, '%s/new/%s' % (d, TOP))
        pack('%s/new/%s' % (d, TOP), d + '/a.zip')
        unpack(d + '/a.zip', d + '/test')
        print('The archive, unpacked again:')
        folder = '%s/test/%s' % (d, TOP)
        bad = check(folder, REPO, commit)
        if bad:
            raise SystemExit('NO ARCHIVE WAS MADE: ' + '; '.join(bad))
        size = {}
        for f in files(folder):
            k = f.split(os.sep)[0]
            size[k] = [size.get(k, [0, 0])[0] + 1, size.get(k, [0, 0])[1] + os.path.getsize(os.path.join(folder, f))]
        print('What went in, branch %s:' % branch)
        for k, (n, b) in sorted(size.items()):
            print('  %-24s %4d files %8.0f KB' % (k, n, b / 1024))
        shutil.move(d + '/a.zip', path)
    print('ARCHIVE %s, %.1f MB' % (path, os.path.getsize(path) / 1e6))


if __name__ == '__main__':
    if len(sys.argv) > 2 or sys.argv[1:] in (['-h'], ['--help']):
        print(__doc__)
        sys.exit(2)
    main(os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(REPO, 'dist'))
