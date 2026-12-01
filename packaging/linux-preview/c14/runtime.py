#!/usr/bin/env python3
"""Local preview controller. Stdlib only; all installs are hash-locked/offline."""
import argparse
import ctypes
import fcntl
import hashlib
import http.client
import ipaddress
import importlib.util
import platform
import json
import os
from pathlib import Path
import signal
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
INTERRUPTED = False


def check_interrupted():
    if INTERRUPTED:
        raise KeyboardInterrupt


class PreviewError(Exception):
    pass


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def manifest(root=ROOT, full=True):
    m = json.loads((root / 'manifest.json').read_text())
    if m.get('format') != 1:
        raise PreviewError('Unsupported bundle manifest')
    for name, expected in m['files'].items():
        p = root / name
        if Path(name).is_absolute() or '..' in Path(name).parts or p.is_symlink() or not p.resolve().is_relative_to(root.resolve()) or not p.is_file():
            raise PreviewError('Invalid/missing bundle file: ' + name + '; re-extract the verified C14 archive. Parser resources must be complete; no download attempted.')
        if (full or not name.startswith('wheelhouse/')) and digest(p) != expected:
            raise PreviewError('Bundle checksum mismatch: ' + name + '; re-extract a verified bundle')
    return m


def private_dir(path):
    path = Path(path).absolute()
    if path.is_symlink():
        raise PreviewError('Refusing symlink directory: ' + str(path))
    if not path.exists():
        path.mkdir(parents=True, mode=0o700)
    s = path.stat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) & 0o077:
        raise PreviewError('Use a user-owned private directory (mode 0700): ' + str(path))
    if not stat.S_IMODE(s.st_mode) & 0o200 or not os.access(path, os.W_OK | os.X_OK):
        raise PreviewError('Directory is not writable: ' + str(path))
    return path


def isolated_env(data, python=None):
    env = dict(os.environ)
    for key in ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy', 'LANGSMITH_API_KEY', 'LANGCHAIN_API_KEY', 'PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'DOCKET_APP_AUTOASK', 'DOCKET_WORKER_CMD', 'DOCKETD_BIN', 'DOCLING_ARTIFACTS_PATH']:
        env.pop(key, None)
    env.update(DOCKET_DATA_DIR=str(data), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_DATASETS_OFFLINE='1',
               HF_HOME=str(ROOT / 'resources/hf'), HF_HUB_CACHE=str(ROOT / 'resources/hf/hub'), DOCKET_EMBED_TOKENIZER='Qwen/Qwen3-Embedding-0.6B', DOCKET_VISUAL_INDEX_ENABLED='false', DOCKET_FORMULA_TRANSCRIPTION_ENABLED='false', LANGCHAIN_TRACING_V2='false', LANGSMITH_TRACING='false')
    for key in ['DOC_IDENTITY_ROUTING', 'DOC_ROUTING', 'KAG_SCOPING']:
        env['DOCKET_' + key] = 'off'
    local_ollama_url(env.get('OLLAMA_HOST') or 'http://127.0.0.1:11434')
    if python:
        env['DOCKET_PREVIEW_PYTHON'] = str(python)
    return env


def local_ollama_url(host):
    parsed = urllib.parse.urlsplit(host if '://' in host else 'http://' + host)
    name = parsed.hostname or ''
    try:
        local = name == 'localhost' or ipaddress.ip_address(name).is_loopback
    except ValueError:
        local = False
    if not local or parsed.scheme != 'http' or parsed.username or parsed.password or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise PreviewError('Preview only contacts loopback Ollama over HTTP. Set OLLAMA_HOST=http://127.0.0.1:11434')
    return parsed.geturl().rstrip('/')


def model_report(env):
    url = local_ollama_url(env.get('OLLAMA_HOST') or 'http://127.0.0.1:11434')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise PreviewError('Ollama redirect refused')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    print('Checking local Ollama with GET /api/tags only; no model download or inference.', flush=True)
    try:
        with opener.open(url + '/api/tags', timeout=2) as r:
            body = r.read(2 * 1024 * 1024 + 1)
        if len(body) > 2 * 1024 * 1024:
            raise PreviewError('Ollama model-list response is too large')
        tags = json.loads(body)
    except (OSError, ValueError) as e:
        raise PreviewError('Local Ollama unavailable. Start your local Ollama service, check OLLAMA_HOST, then retry.') from e
    if not isinstance(tags, dict) or not isinstance(tags.get('models'), list) or not all(isinstance(x, dict) for x in tags['models']):
        raise PreviewError('Invalid local Ollama model listing; check server compatibility')
    installed = {m.get('model') or m.get('name') for m in tags.get('models', [])}
    required = [env.get('DOCKET_GEN_MODEL', 'qwen3:14b'), env.get('DOCKET_EMBED_MODEL', 'qwen3-embedding:0.6b')]
    normalize = lambda n: n if ':' in n.rsplit('/', 1)[-1] else n + ':latest'
    missing = [n for n in required if normalize(n) not in {normalize(x) for x in installed if isinstance(x, str)}]
    if missing:
        raise PreviewError('Required model not installed: ' + ', '.join(missing) + '. Explicitly provision these models with Ollama, then retry. Nothing was downloaded.')
    return {'reachable': True, 'models_installed': required, 'residency': 'Not required for readiness; no model loaded by this diagnostic'}


def verify_environment(python, m, require_stamp=True):
    if require_stamp:
        stamp = python.parent.parent / 'preview-install.json'
        try:
            receipt = json.loads(stamp.read_text())
        except (OSError, ValueError) as e:
            raise PreviewError('Environment has no completed bundle installation receipt; install into a fresh --env path') from e
        if receipt.get('manifest_sha256') != digest(ROOT / 'manifest.json'):
            raise PreviewError('Environment belongs to a different bundle; install into a new --env path')
    if not python.is_file():
        raise PreviewError('Preview environment is not installed. Run preview install first.')
    code = '''import importlib.metadata as m,importlib.util,json,sys
print(json.dumps({'python':sys.version_info[:2],'prefix':sys.prefix,'origin':importlib.util.find_spec('docket').origin,'versions':{d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()}}))'''
    r = subprocess.run([str(python), '-I', '-c', code], capture_output=True, text=True, check=True)
    state = json.loads(r.stdout)
    if state['python'] != [3, 12] or not Path(state['origin']).resolve().is_relative_to(Path(state['prefix']).resolve()):
        raise PreviewError('Worker must import the installed backend from its isolated CPython 3.12 environment')
    for name, version in m['runtime_packages'].items():
        if state['versions'].get(name.lower().replace('_', '-')) != version:
            raise PreviewError('Dependency/version mismatch: ' + name + '; create a fresh preview environment')
    for name, expected in m.get('installed_ocr_files', {}).items():
        path = Path(state['prefix']) / 'lib/python3.12/site-packages/rapidocr/models' / name
        if not path.is_file() or path.is_symlink() or digest(path) != expected:
            raise PreviewError('Missing/corrupt offline OCR asset: ' + name + '; reinstall this verified bundle into a fresh --env path. No download attempted.')
    return state


def native_prerequisites():
    required = {'libX11.so.6':'libx11-6', 'libxcb.so.1':'libxcb1',
                'libxkbcommon.so.0':'libxkbcommon0', 'libxkbcommon-x11.so.0':'libxkbcommon-x11-0',
                'libEGL.so.1':'libegl1', 'libGL.so.1':'libgl1'}
    missing=[]
    for library, package in required.items():
        try: ctypes.CDLL(library)
        except OSError: missing.append(package + ' (' + library + ')')
    if missing:
        raise PreviewError('Missing X11 runtime prerequisite: ' + ', '.join(missing) + '. Ask your administrator to install these Ubuntu packages and retry launch. No daemon or library started; no packages downloaded.')
    return {'x11_libraries':list(required),'network_downloads':False}


def installation_prerequisites():
    """Check the system interpreter before creating an environment or its parent."""
    if sys.version_info[:2] != (3, 12) or platform.machine() != 'x86_64' or sys.platform != 'linux':
        raise PreviewError('Requires Ubuntu 24.04 x86_64 and system CPython 3.12. Run /usr/bin/python3 -I libexec/runtime.py install.')
    if sys.prefix != sys.base_prefix:
        raise PreviewError('Installer requires the system interpreter, not an activated virtual environment. Run ./preview install (uses /usr/bin/python3).')
    missing = [name for name in ('venv', 'ensurepip') if importlib.util.find_spec(name) is None]
    if missing:
        raise PreviewError('Missing Python installation prerequisite: ' + ', '.join(missing) + '. Ask your administrator to install Ubuntu packages python3.12 and python3.12-venv, then retry ./preview install. No environment created; no packages downloaded.')
    return {'python': sys.version.split()[0], 'executable': sys.executable,
            'venv': True, 'ensurepip': True, 'network_downloads': False}


def install(env_path, m):
    installation_prerequisites()
    if env_path.exists():
        raise PreviewError('Environment already exists; refusing to overwrite it. Choose a new --env path.')
    parent = private_dir(env_path.parent)
    env_path = parent / env_path.name
    subprocess.run([sys.executable, '-I', '-m', 'venv', str(env_path)], check=True)
    python = env_path / 'bin/python'
    try:
        subprocess.run([str(python), '-I', '-m', 'pip', 'install', '--no-index', '--only-binary=:all:', '--require-hashes',
                        '--find-links', str(ROOT / 'wheelhouse'), '-r', str(ROOT / 'install.lock')],
                       check=True, env={**{k: v for k, v in os.environ.items() if not k.startswith('PIP_')}, 'PIP_NO_INDEX': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_CONFIG_FILE': os.devnull})
        subprocess.run([str(python), '-I', '-m', 'pip', 'check'], check=True)
        ocr = env_path / 'lib/python3.12/site-packages/rapidocr/models'
        for name, expected in m.get('installed_ocr_files', {}).items():
            source = ROOT / 'resources/ocr' / name
            if source.is_symlink() or not source.is_file() or digest(source) != expected:
                raise PreviewError('Missing/corrupt bundled OCR asset: ' + name + '; re-extract the verified archive. No download attempted.')
            shutil.copyfile(source, ocr / name)
        state = verify_environment(python, m, require_stamp=False)
        (env_path / 'preview-install.json').write_text(json.dumps({'source_revision': m['source_revision'], 'manifest_sha256': digest(ROOT / 'manifest.json'), 'origin': state['origin']}, indent=2))
    except BaseException:
        print('Incomplete environment retained for diagnosis; use a new --env path after fixing the error.', file=sys.stderr)
        raise
    print('Installed offline; packaged backend:', state['origin'])


def check_library(data, allow_existing):
    if data.is_symlink():
        raise PreviewError('Refusing symlink library directory')
    if data.exists():
        if not data.is_dir():
            raise PreviewError('Library path is not a directory')
        if any(data.iterdir()) and not (data / '.docket-preview-library').exists() and not allow_existing:
            raise PreviewError('Existing library preserved. Back it up, then explicitly pass --allow-existing-library if you accept startup migrations.')
        if not data.stat().st_mode & 0o200 or not os.access(data, os.W_OK | os.X_OK):
            raise PreviewError('Library directory is read-only; choose a writable preview library')
    else:
        data.mkdir(parents=True, mode=0o700)
    if not any(data.iterdir()):
        (data / '.docket-preview-library').write_text('Disposable preview library; startup can migrate schema.\n')


def get_status(path):
    conn = http.client.HTTPConnection('localhost', timeout=1)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.settimeout(1)
    try:
        conn.sock.connect(str(path))
        conn.request('GET', '/v1/status')
        r = conn.getresponse()
        body = r.read(128 * 1024 + 1)
        if r.status != 200 or len(body) > 128 * 1024:
            raise PreviewError('Invalid daemon status response')
        return json.loads(body)
    finally:
        conn.close()


def stop(child):
    if child is None or child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=6)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=3)
        print('Owned process required forced shutdown; inspect private logs before retrying.', file=sys.stderr)


def supervise(args, m, python):
    runtime_base = Path(os.environ.get('XDG_RUNTIME_DIR') or '/tmp') / ('docket-preview-' + str(os.getuid()))
    runtime = private_dir(runtime_base)
    key = hashlib.sha256(str(args.data_dir).encode()).hexdigest()[:16]
    sock = runtime / (key + '.sock')
    if len(os.fsencode(sock)) >= 100:
        raise PreviewError('Runtime socket path too long; choose a shorter XDG_RUNTIME_DIR')
    lock = (runtime / (key + '.lock')).open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as e:
        lock.close()
        raise PreviewError('This preview library already has a running launcher; close it before restarting.') from e
    daemon = app = None
    try:
        # Never attach to or replace any daemon, even one from another bundle revision.
        if sock.exists() or sock.is_symlink():
            try:
                get_status(sock)
            except (OSError, ValueError, PreviewError):
                if not sock.is_socket() or sock.is_symlink():
                    raise PreviewError('Runtime socket path is not a socket; refusing to replace it')
                # Existing unresponsive socket is left for daemon's own safe stale-socket handling.
            else:
                raise PreviewError('Daemon already running at preview socket. Stop its owning launcher; no process was changed.')
        check_library(args.data_dir, args.allow_existing_library)
        env = isolated_env(args.data_dir, python)
        env.update(DOCKET_SOCKET=str(sock), DOCKET_WORKER_CMD='./worker', DOCKETD_BIN=str(ROOT / 'bin/docketd'))
        logs = private_dir(args.log_dir)
        for name in ['daemon.log', 'app.log']:
            path = logs / name
            if path.is_symlink():
                raise PreviewError('Refusing symlink log file')
            if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
                previous = logs / (name + '.previous')
                if previous.is_symlink():
                    raise PreviewError('Refusing symlink rotated log')
                os.replace(path, previous)
        with (logs / 'daemon.log').open('ab') as daemon_log, (logs / 'app.log').open('ab') as app_log:
            print('Starting packaged daemon/worker; private logs:', logs, flush=True)
            daemon = subprocess.Popen([str(ROOT / 'bin/docketd')], cwd=ROOT / 'libexec', env=env,
                                      stdin=subprocess.DEVNULL, stdout=daemon_log, stderr=daemon_log)
            check_interrupted()
            deadline = time.monotonic() + args.startup_timeout
            while time.monotonic() < deadline:
                check_interrupted()
                if daemon.poll() is not None:
                    raise PreviewError('Daemon exited during startup. Inspect daemon.log; verify native libraries, worker and directory permissions.')
                try:
                    state = get_status(sock)
                    if state['worker']['state'] == 'up':
                        break
                except (OSError, ValueError, KeyError, PreviewError):
                    pass
                time.sleep(.1)
            else:
                raise PreviewError('Worker startup timed out. Inspect daemon.log; verify installed environment and library schema. Retry after fixing the cause.')
            print('Daemon and packaged worker ready:', json.dumps({'service': state['service'], 'worker': state['worker']['state'], 'capabilities': state.get('capabilities', [])}), flush=True)
            if args.command == 'worker-check':
                return
            app = subprocess.Popen([str(ROOT / 'bin/docket-app')], cwd=ROOT / 'libexec', env=env,
                                   stdin=subprocess.DEVNULL, stdout=app_log, stderr=app_log)
            check_interrupted()
            while app.poll() is None:
                check_interrupted()
                if daemon.poll() is not None:
                    raise PreviewError('Owned daemon exited. Close/restart preview after inspecting daemon.log.')
                time.sleep(.1)
            if app.returncode:
                raise PreviewError('Native window failed. Inspect app.log; verify X11 DISPLAY and graphics runtime libraries.')
    finally:
        stop(app)
        stop(daemon)
        lock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prerequisites', 'verify', 'install', 'diagnose', 'worker-check', 'launch', 'cli'])
    base = Path.home() / '.local/share/docket-preview'
    parser.add_argument('--env', type=Path, default=base / 'environments/c14')
    parser.add_argument('--data-dir', type=Path, default=Path(os.environ.get('DOCKET_DATA_DIR') or base / 'libraries/c14'))
    parser.add_argument('--log-dir', type=Path, default=base / 'logs/c14')
    parser.add_argument('--allow-existing-library', action='store_true')
    parser.add_argument('--startup-timeout', type=float, default=120)
    args, cli_args = parser.parse_known_args(argv)
    if cli_args and args.command != 'cli':
        parser.error('Unexpected arguments: ' + ' '.join(cli_args))
    if sys.version_info[:2] != (3, 12):
        raise PreviewError('Preview requires CPython 3.12; select python3.12 when invoking libexec/runtime.py')
    args.env = args.env.expanduser().absolute()
    args.data_dir = args.data_dir.expanduser().absolute()
    args.log_dir = args.log_dir.expanduser().absolute()
    os.umask(0o077)
    check_interrupted()
    if args.command == 'prerequisites':
        print(json.dumps(installation_prerequisites(), indent=2))
        return
    m = manifest(full=args.command in ['verify', 'install'])
    if args.command == 'verify':
        print('Bundle checksums valid; source:', m['source_revision'])
        return
    if args.command == 'install':
        install(args.env, m)
        return
    python = args.env / 'bin/python'
    state = verify_environment(python, m)
    if args.command == 'diagnose':
        print('Packaged backend:', state['origin'])
        print(json.dumps(model_report(isolated_env(args.data_dir)), indent=2))
        return
    if args.command == 'cli':
        cli_args = cli_args[1:] if cli_args[:1] == ['--'] else cli_args
        allowed = ['doctor', 'sources', 'query', 'ingest', 'reindex', 'backup', 'restore', '--help', '--version']
        if not cli_args or cli_args[0] not in allowed:
            raise PreviewError('This C14 preview exposes doctor, sources, ingest, query, reindex, backup and restore. Other commands require separate review; no assets will be fetched.')
        check_library(args.data_dir, args.allow_existing_library)
        env = isolated_env(args.data_dir, python)
        # Do not let query/ingest use a nonlocal inference endpoint through CLI either.
        if cli_args and cli_args[0] in ['query', 'ingest', 'reindex', 'watch']:
            model_report(env)
        result = subprocess.run([str(python), '-I', '-c', 'from docket.interfaces.cli.main import app; app()', *cli_args], env=env, cwd=ROOT / 'libexec')
        if result.returncode:
            raise PreviewError('Packaged CLI exited with code ' + str(result.returncode))
        return
    if args.command == 'launch':
        native_prerequisites()
        if not os.environ.get('DISPLAY') or os.environ.get('XDG_SESSION_TYPE') == 'wayland':
            raise PreviewError('This preview targets X11. Launch in an X11 session with DISPLAY set.')
        model_report(isolated_env(args.data_dir))
    supervise(args, m, python)


if __name__ == '__main__':
    def interrupted(signum, frame):
        global INTERRUPTED
        INTERRUPTED = True
    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except KeyboardInterrupt:
        print('Startup/session interrupted; owned child cleanup completed.', file=sys.stderr)
        sys.exit(130)
    except (PreviewError, OSError, ValueError, subprocess.SubprocessError) as e:
        print('Docket preview:', e, file=sys.stderr)
        sys.exit(1)
