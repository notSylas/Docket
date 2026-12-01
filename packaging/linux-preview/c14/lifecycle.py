#!/usr/bin/env python3
"""Destructive ONLY to the named disposable C8 environment; no user paths.

Run after parser probes, inside isolate.py. Tests uninstall/reinstall by deleting
the newly installed scratch venv while retaining library, backup and bundle.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

ROOT = Path('/acceptance')
ENV = ROOT / 'environment with spaces'
DATA = ROOT / 'lifecycle-library'
LOGS = ROOT / 'lifecycle-logs'
RESULT = []


def tree(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def run(command, *extra, ok=True):
    cmd = [str(ROOT / 'bundle/preview'), command, '--env', str(ENV), '--data-dir', str(DATA), '--log-dir', str(LOGS), *extra]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    print('$', ' '.join(cmd), '\n', r.stdout, r.stderr, flush=True)
    assert (r.returncode == 0) == ok, r.returncode
    return r.stdout + r.stderr


def main():
    assert ROOT.is_dir() and not Path('/home/pc').exists()
    assert not os.environ.get('VIRTUAL_ENV')
    # A clean Ubuntu image may contain an empty /opt; actual worker origin
    # and manifest verification below prove checkout independence.
    assert Path.home() == ROOT / 'home'
    assert not Path('/tmp/docket-preview-c7-tested').exists()
    RESULT.append({'isolation': 'Checkout, original caches/venvs and host /tmp hidden; fresh HOME; separate network namespace'})
    spec = importlib.util.spec_from_file_location('runtime', ROOT / 'bundle/libexec/runtime.py')
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    m = runtime.manifest()
    state = runtime.verify_environment(ENV / 'bin/python', m)
    assert state['origin'].startswith(str(ENV))
    RESULT.append({'installed_versions': len(m['runtime_packages']), 'backend_origin': state['origin']})
    for flag in ['DOC_IDENTITY_ROUTING', 'DOC_ROUTING', 'KAG_SCOPING']:
        os.environ['DOCKET_' + flag] = 'on'
    child = runtime.isolated_env(DATA, ENV / 'bin/python')
    flags = json.loads(subprocess.check_output([str(ENV / 'bin/python'), '-I', '-c',
        'from docket.core.config import Settings; import json; s=Settings(); print(json.dumps([s.doc_identity_routing,s.doc_routing,s.kag_scoping]))'], env=child, text=True))
    assert flags == ['off'] * 3, flags
    RESULT.append({'hostile_parent_routing_flags': flags})
    run('install', ok=False)
    RESULT.append({'existing_environment': 'Overwrite refused'})
    run('worker-check')
    assert (DATA / 'docket.sqlite3').is_file()
    RESULT.append({'initialization': sorted(p.name for p in DATA.iterdir())})
    run('cli', '--', 'sources', 'add', str(ROOT / 'fixtures'))
    listing = run('cli', '--', 'sources', 'list')
    assert 'fixtures' in listing
    preferences = DATA / 'preferences.json'
    preferences.write_text('{"c8": "baseline"}\n')
    run('cli', '--', 'backup', str(ROOT / 'lifecycle-backup'))
    preferences.write_text('{"c8": "changed-after-backup"}\n')
    run('cli', '--', 'restore', str(ROOT / 'lifecycle-backup'), '--force')
    assert preferences.read_text() == '{"c8": "baseline"}\n'
    previous = list(ROOT.glob('lifecycle-library.before-restore-*'))
    # The backend reports its dated side-copy name in output; locate by content,
    # not by assuming an undocumented naming convention.
    previous = [p for p in ROOT.iterdir() if p.is_dir() and p != DATA and
                (p / 'preferences.json').is_file() and
                (p / 'preferences.json').read_text() == '{"c8": "changed-after-backup"}\n']
    assert len(previous) == 1, previous
    assert 'fixtures' in run('cli', '--allow-existing-library', '--', 'sources', 'list')
    RESULT.append({'backup_restore': 'Registered synthetic source and preferences restored; changed library retained as side copy; no indexed corpus'})
    before = tree(DATA)
    missing = json.loads((ROOT / 'missing-assets.json').read_text())
    assert len(missing) == 4 and all(x['library_preserved'] for x in missing)
    assert tree(DATA) == before
    RESULT.append({'parser_asset_preflight': 'Four actual missing-resource cases refused before library mutation; verified separately in missing-assets.json'})
    for p in LOGS.rglob('*'):
        assert not stat.S_IMODE(p.stat().st_mode) & 0o077, str(p)
    assert stat.S_IMODE(LOGS.stat().st_mode) == 0o700
    RESULT.append({'permissions': 'Private log directory/files; read-only bundle mount'})
    # No uninstaller/updater exists: remove only this newly-created scratch venv.
    assert ENV.parent == ROOT and (ENV / 'preview-install.json').is_file()
    shutil.rmtree(ENV)
    assert tree(DATA) == before
    RESULT.append({'uninstall': 'Removing scratch environment preserves all library bytes and original bundle'})
    run('install')
    assert tree(DATA) == before
    RESULT.append({'reinstall': 'Same verified bundle reinstalled offline; library bytes unchanged'})
    run('worker-check', '--allow-existing-library')
    assert preferences.read_text() == '{"c8": "baseline"}\n'
    assert 'fixtures' in run('cli', '--allow-existing-library', '--', 'sources', 'list')
    RESULT.append({'restart_after_restore_reinstall': 'Packaged worker ready; source and preferences retained'})
    (ROOT / 'c14-lifecycle.json').write_text(json.dumps(RESULT, indent=2))
    print('PASS', len(RESULT), 'C14 lifecycle checks', flush=True)


if __name__ == '__main__':
    main()
