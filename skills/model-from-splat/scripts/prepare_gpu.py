#!/usr/bin/env python3
"""Step 0, once per computer: a Python of its own for splats, with PyTorch, gsplat and Open3D, and a look for the graphics card and Blender.

    python3 prepare_gpu.py folder --check       only says what is missing
    python3 prepare_gpu.py folder               installs into this folder (about 6 GB); nothing else on the computer is changed

Exit code 0: everything is there. 3: something is missing. 1: the installation failed. Needs Python 3.10, because the ready-made gsplat exists for it;
if the Python that runs this is another one, name one with --python, or have the program uv installed, which brings its own.
"""
# Complete by itself: run it from anywhere, unchanged.
from glob import glob
import argparse
import os
import shutil
import subprocess
import sys


def blender_path():
    """Path of Blender, or None. The newest one on Windows."""
    mac = 'Blender.app/Contents/MacOS/Blender'
    found = sorted(glob(os.path.join(os.environ.get('ProgramFiles', 'C:/Program Files'), 'Blender Foundation', 'Blender *', 'blender.exe')), key=lambda p: [int(n) for n in os.path.basename(os.path.dirname(p)).split()[-1].split('.') if n.isdigit()])
    for p in (os.environ.get('BLENDER'), shutil.which('blender'), '/Applications/' + mac, os.path.expanduser('~/Applications/' + mac), *found[::-1]):
        if p and os.path.exists(p):
            return p
    return None


# These versions worked together on Windows 11 with an RTX 4070 Ti SUPER. Change them only together.
TORCH = ['torch==2.4.1+cu124', '--index-url', 'https://download.pytorch.org/whl/cu124']
GSPLAT = ['gsplat==1.5.3+pt24cu124', '--extra-index-url', 'https://docs.gsplat.studio/whl']
OTHERS = ['numpy==1.26.4', 'scipy==1.15.3', 'scikit-image==0.25.2', 'open3d==0.20.0', 'Pillow==12.3.0', 'ninja']
TEST = ('import torch, numpy, scipy, open3d, PIL.Image, gsplat; from gsplat import rasterization as r; assert torch.cuda.is_available(), "no CUDA"; d = "cuda"; '
        'o = r(torch.tensor([[0., 0, 2]], device=d), torch.tensor([[1., 0, 0, 0]], device=d), torch.full((1, 3), .1, device=d), torch.ones(1, device=d), torch.ones(1, 3, device=d), '
        'torch.eye(4, device=d)[None], torch.tensor([[50., 0, 32], [0, 50, 32], [0, 0, 1]], device=d)[None], 64, 64)[0]; assert float(o.max()) > .5; '
        'print(torch.cuda.get_device_name(0), round(torch.cuda.get_device_properties(0).total_memory / 2 ** 30), "GB")')


def run(command, seconds=3600):
    try:
        r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folder')
    p.add_argument('--check', action='store_true')
    p.add_argument('--python', default=sys.executable)
    a = p.parse_args()
    folder = os.path.abspath(a.folder)
    python = os.path.join(folder, *(('Scripts', 'python.exe') if os.name == 'nt' else ('bin', 'python')))
    code, text = run([python, '-B', '-c', TEST], 600) if os.path.exists(python) else (1, '')
    if code and not a.check:
        if run(['nvidia-smi'], 60)[0]:
            raise SystemExit('FAILED: no NVIDIA graphics card with its driver was found. These scripts cannot run here.')
        if os.path.exists(folder) and os.listdir(folder) and not os.path.exists(os.path.join(folder, 'pyvenv.cfg')):
            raise SystemExit('%s has something else in it. Choose another folder.' % folder)
        uv = shutil.which('uv')
        if uv:
            first, pip = [uv, 'venv', '--python', '3.10', '--clear', folder], [uv, 'pip', 'install', '--python', python]
        else:
            if run([a.python, '-c', 'import sys; sys.exit(sys.version_info[:2] != (3, 10))'])[0]:
                raise SystemExit('FAILED: Python 3.10 is needed. Name one with --python, or install uv.')
            first, pip = [a.python, '-m', 'venv', '--clear', folder], [python, '-m', 'pip', 'install', '--disable-pip-version-check']
        for command in (first, pip + TORCH, pip + OTHERS, pip + GSPLAT):
            print('running:', ' '.join(command[-4:]), flush=True)
            code, text = run(command)
            if code:
                raise SystemExit('FAILED: %s\n%s' % (' '.join(command), text[-3000:]))
        code, text = run([python, '-B', '-c', TEST], 600)
        if code:
            raise SystemExit('FAILED: installed, but the test picture was not drawn:\n' + text[-3000:])
    blender = blender_path()
    print('splat tools: %s' % ('MISSING, about 6 GB' if code else 'ready on %s, run the scripts with  "%s"' % (text.strip().split('\n')[-1], python)))
    print('Blender: %s' % (blender or 'MISSING'))
    sys.exit(0 if not code and blender else 3)


if __name__ == '__main__':
    main()
