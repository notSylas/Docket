#!/usr/bin/env python3
"""Run acceptance with no checkout/home/host network in the mount namespace.

Host /usr libraries are shared: this is NOT a clean Ubuntu machine. Requires
Bubblewrap/user namespaces already installed; never provisions system packages.
Extract the reviewed archive into ROOT/bundle before invoking this script.
"""
import argparse
import os
from pathlib import Path
import subprocess


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--x11', action='store_true')
    p.add_argument('--cache', type=Path, help='Explicit existing HF hub, mounted read-only for a separate cache probe')
    p.add_argument('command', nargs=argparse.REMAINDER)
    a = p.parse_args()
    root = a.root.resolve()
    if not (root / 'bundle/manifest.json').is_file():
        p.error('Extract bundle into a new root/bundle first')
    for name in ['home', 'scratch', 'run']:
        (root / name).mkdir(mode=0o700, exist_ok=True)
    cmd = ['bwrap', '--die-with-parent', '--unshare-user', '--unshare-pid', '--unshare-net', '--unshare-ipc', '--unshare-uts',
           '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
           '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/sbin', '/sbin', '--proc', '/proc', '--dev', '/dev',
           '--tmpfs', '/tmp', '--tmpfs', '/run', '--dir', '/etc', '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache',
           '--ro-bind', '/etc/fonts', '/etc/fonts', '--ro-bind', '/etc/os-release', '/etc/os-release',
           '--bind', str(root), '/acceptance', '--ro-bind', str(root / 'bundle'), '/acceptance/bundle',
           '--clearenv', '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'HOME', '/acceptance/home',
           '--setenv', 'TMPDIR', '/acceptance/scratch', '--setenv', 'XDG_RUNTIME_DIR', '/acceptance/run',
           '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'HF_HUB_OFFLINE', '1', '--setenv', 'TRANSFORMERS_OFFLINE', '1',
           '--setenv', 'HF_DATASETS_OFFLINE', '1', '--setenv', 'OMP_NUM_THREADS', '2', '--setenv', 'DOCKET_EMBED_TOKENIZER', 'heuristic',
           '--chdir', '/acceptance']
    if a.cache:
        cmd += ['--ro-bind', str(a.cache.resolve()), '/parser-hub', '--setenv', 'HF_HUB_CACHE', '/parser-hub']
    if a.x11:
        auth = Path(os.environ.get('XAUTHORITY', str(Path.home() / '.Xauthority')))
        cmd += ['--ro-bind', '/tmp/.X11-unix', '/tmp/.X11-unix', '--ro-bind', str(auth), '/xauthority',
                '--setenv', 'XAUTHORITY', '/xauthority', '--setenv', 'DISPLAY', os.environ['DISPLAY'],
                '--setenv', 'XDG_SESSION_TYPE', 'x11', '--setenv', 'LIBGL_ALWAYS_SOFTWARE', '1']
    command = a.command[1:] if a.command[:1] == ['--'] else a.command
    if not command:
        p.error('Supply a command after --')
    raise SystemExit(subprocess.run(cmd + ['--'] + command).returncode)


if __name__ == '__main__':
    main()
