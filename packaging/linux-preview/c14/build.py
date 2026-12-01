#!/usr/bin/env python3
"""Offline, explicit-revision builder. Never reads a working-tree backend."""
import argparse
import email
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def run(args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def wheel_info(path):
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))
        m = email.message_from_bytes(z.read(name))
        return m['Name'], m['Version']


def write_lock(wheels, dest, exclude=()):
    rows = []
    versions = {}
    for wheel in sorted(wheels):
        name, version = wheel_info(wheel)
        if name.lower() in exclude:
            continue
        key = name.lower().replace('_', '-')
        if key in versions:
            raise ValueError('More than one wheel for ' + name)
        versions[key] = version
        rows.append(f'{name}=={version} --hash=sha256:{sha(wheel)}')
    dest.write_text('# Ubuntu 24.04 x86_64 / CPython 3.12; wheels only, offline\n' + '\n'.join(rows) + '\n')
    return versions


def build(args):
    if sys.version_info[:2] != (3, 12) or platform.machine() != 'x86_64':
        raise ValueError('Build requires CPython 3.12 on x86_64 Linux')
    import importlib.metadata
    for line in (HERE / 'build.lock').read_text().splitlines():
        if line and not line.startswith('#'):
            name, version = line.split()[0].split('==')
            if importlib.metadata.version(name) != version:
                raise ValueError('Build environment does not match build.lock: ' + name)
    revision = subprocess.check_output(['git', '-C', REPO, 'rev-parse', args.revision + '^{commit}'], text=True).strip()
    epoch = int(subprocess.check_output(['git', '-C', REPO, 'show', '-s', '--format=%ct', revision], text=True))
    output = args.output.resolve()
    if output.exists():
        raise ValueError('Output already exists; choose a new empty path')
    cache = args.wheelhouse.resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith('PIP_')}
    env.update(SOURCE_DATE_EPOCH=str(epoch), CARGO_BUILD_JOBS='2', PIP_NO_INDEX='1', PIP_DISABLE_PIP_VERSION_CHECK='1', PIP_CONFIG_FILE=os.devnull)
    with tempfile.TemporaryDirectory(prefix='docket-c14-build-') as temp:
        temp = Path(temp)
        source = temp / 'source'
        source.mkdir()
        archive = temp / 'source.tar'
        with archive.open('wb') as f:
            run(['git', '-C', REPO, 'archive', '--format=tar', revision, 'app', 'backend', 'LICENSE'], stdout=f)
        with tarfile.open(archive) as t:
            t.extractall(source, filter='data')
        output.mkdir(parents=True)
        try:
            wheels = output / 'wheelhouse'
            wheels.mkdir()
            # Build backend with the caller's explicitly provisioned, pinned build environment.
            run([sys.executable, '-I', '-m', 'hatchling', 'build', '-t', 'wheel'], cwd=source / 'backend', env=env)
            backend = next((source / 'backend/dist').glob('*.whl'))
            shutil.copy2(backend, wheels / backend.name)
            if args.resolve_lock:
                # This is an explicit lock refresh, never an implicit online resolution.
                run([sys.executable, '-I', '-m', 'pip', 'download', '--no-index', '--only-binary=:all:', '--find-links', cache,
                     '--dest', wheels, backend, 'torch==2.14.0+cpu', 'torchvision==0.29.0+cpu', 'setuptools==84.0.0', 'pip==26.2.1'], env=env)
                write_lock(wheels.glob('*.whl'), args.resolve_lock, exclude=('docket',))
            else:
                if not args.lock:
                    raise ValueError('--lock is required unless explicitly refreshing with --resolve-lock')
                run([sys.executable, '-I', '-m', 'pip', 'download', '--no-index', '--require-hashes', '--only-binary=:all:',
                     '--find-links', cache, '--dest', wheels, '-r', args.lock.resolve()], env=env)
            shutil.copy2(args.resolve_lock or args.lock, output / 'runtime.lock')
            versions = write_lock(wheels.glob('*.whl'), output / 'install.lock')
            # Verify the lock closure before spending time compiling the native application.
            run([sys.executable, '-I', '-m', 'pip', 'install', '--dry-run', '--ignore-installed', '--no-index',
                 '--require-hashes', '--only-binary=:all:', '--find-links', wheels, '-r', output / 'install.lock'], env=env)
            target = args.target_dir.resolve() if args.target_dir else temp / 'target'
            native_env = dict(env, CARGO_TARGET_DIR=str(target), RUSTFLAGS=f'--remap-path-prefix={source}=/docket-source --remap-path-prefix={target}=/docket-target --remap-path-prefix={Path.home() / ".cargo"}=/cargo')
            run(['cargo', 'build', '--manifest-path', source / 'app/Cargo.toml', '--release', '--locked', '--offline', '-p', 'docket-app', '-p', 'docketd'], env=native_env)
            (output / 'bin').mkdir()
            for name in ['docket-app', 'docketd']:
                shutil.copy2(target / 'release' / name, output / 'bin' / name)
            (output / 'libexec').mkdir()
            shutil.copy2(HERE / 'runtime.py', output / 'libexec/runtime.py')
            (output / 'preview').write_text('#!/bin/sh\nexec /usr/bin/python3 -I "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/libexec/runtime.py" "$@"\n')
            (output / 'preview').chmod(0o755)
            (output / 'libexec/worker').write_text('#!/bin/sh\nexec "$DOCKET_PREVIEW_PYTHON" -I -c "from docket.interfaces.worker import run; run()"\n')
            (output / 'libexec/worker').chmod(0o755)
            shutil.copy2(HERE / 'README.md', output / 'README.md')
            shutil.copy2(source / 'LICENSE', output / 'LICENSE')
            # Resources were verified by prepare_resources.py and copied with links resolved.
            resource_manifest = json.loads((args.resources / 'asset-manifest.json').read_text())
            for name, entry in resource_manifest['files'].items():
                path = args.resources / name
                if not path.is_file() or path.is_symlink() or sha(path) != entry['sha256']:
                    raise ValueError('Unverified parser asset: ' + name)
            shutil.copytree(args.resources, output / 'resources', symlinks=False)
            build_packages = json.loads(subprocess.check_output([sys.executable, '-I', '-c',
                'import importlib.metadata as m,json;print(json.dumps({d.metadata["Name"]:d.version for d in m.distributions()}))'], text=True))
            files = {str(p.relative_to(output)): sha(p) for p in sorted(output.rglob('*')) if p.is_file()}
            manifest = {'format': 1, 'source_revision': revision, 'source_date_epoch': epoch,
                        'target': 'ubuntu-24.04-x86_64-x11-cpython312', 'python': platform.python_version(),
                        'os_release': Path('/etc/os-release').read_text(), 'kernel': platform.release(),
                        'rustc': subprocess.check_output(['rustc', '--version'], text=True).strip(),
                        'cargo': subprocess.check_output(['cargo', '--version'], text=True).strip(),
                        'build_python_packages': build_packages, 'runtime_packages': versions,
                        'packaging_tooling_sha256': {p.name: sha(p) for p in sorted(HERE.glob('*')) if p.is_file()},
                        'installed_ocr_files': {p.name: sha(p) for p in (output / 'resources/ocr').iterdir() if p.is_file()}, 'parser_asset_manifest_sha256': sha(output / 'resources/asset-manifest.json'), 'runtime_lock_sha256': sha(output / 'runtime.lock'), 'build_lock_sha256': sha(HERE / 'build.lock'), 'files': files, 'network_used_by_builder': False, 'routing_defaults': {k: 'off' for k in ['doc_identity_routing', 'doc_routing', 'kag_scoping']}}
            (output / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
            artifact = output.with_suffix('.tar.gz')
            import gzip
            with artifact.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=epoch, compresslevel=1) as gz, tarfile.open(fileobj=gz, mode='w') as tar:
                for p in sorted(output.rglob('*')):
                    info = tar.gettarinfo(str(p), arcname=output.name + '/' + str(p.relative_to(output)))
                    info.uid = info.gid = 0
                    info.uname = info.gname = ''
                    info.mtime = epoch
                    if p.is_file():
                        with p.open('rb') as f:
                            tar.addfile(info, f)
                    else:
                        tar.addfile(info)
            artifact.with_suffix(artifact.suffix + '.sha256').write_text(sha(artifact) + '  ' + artifact.name + '\n')
            print('BUNDLE:', artifact, flush=True)
        except BaseException:
            # Keep partial build for diagnosis, clearly unusable without a manifest.
            print('Build failed; partial output retained at', output, file=sys.stderr)
            raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--revision', required=True)
    p.add_argument('--wheelhouse', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--lock', type=Path)
    p.add_argument('--resolve-lock', type=Path, help='Explicit offline lock refresh; pins CPU PyTorch profile')
    p.add_argument('--resources', type=Path, required=True)
    p.add_argument('--target-dir', type=Path)
    build(p.parse_args())
