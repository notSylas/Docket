#!/usr/bin/env python3
"""Actual installed-bundle smoke. Scratch-only; optional owned X11 window."""
import argparse
import ctypes
import ctypes.util
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from test_packaging import tags_server


def children(pid):
    table = []
    for p in Path('/proc').iterdir():
        if p.name.isdigit():
            try:
                info = (p / 'stat').read_text().split(') ', 1)[1].split()
                table.append((int(p.name), int(info[1])))
            except (OSError, ValueError, IndexError):
                continue
    result = set()
    def visit(parent):
        for child, ppid in table:
            if ppid == parent and child not in result:
                result.add(child)
                visit(child)
    visit(pid)
    return result


def wait_clean(pids):
    for _ in range(50):
        remaining = [pid for pid in pids if Path('/proc', str(pid)).exists()]
        if not remaining:
            return
        time.sleep(.1)
    raise AssertionError('Owned child PIDs not yet gone: ' + str(remaining))


def close_owned_window(pid):
    x = ctypes.CDLL(ctypes.util.find_library('X11'))
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XOpenDisplay.restype = ctypes.c_void_p
    display = x.XOpenDisplay(None)
    if not display:
        raise RuntimeError('No accessible X11 display')
    x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    root = x.XDefaultRootWindow(display)
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XInternAtom.restype = ctypes.c_ulong
    x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)), ctypes.POINTER(ctypes.c_uint)]
    x.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte))]
    x.XFree.argtypes = [ctypes.c_void_p]
    def search(window):
        r = ctypes.c_ulong(); parent = ctypes.c_ulong(); n = ctypes.c_uint(); items = ctypes.POINTER(ctypes.c_ulong)()
        x.XQueryTree(display, window, ctypes.byref(r), ctypes.byref(parent), ctypes.byref(items), ctypes.byref(n))
        ids = [items[i] for i in range(n.value)]
        if items:
            x.XFree(items)
        for w in ids:
            kind = ctypes.c_ulong(); fmt = ctypes.c_int(); count = ctypes.c_ulong(); rest = ctypes.c_ulong(); data = ctypes.POINTER(ctypes.c_ubyte)()
            x.XGetWindowProperty(display, w, x.XInternAtom(display, b'_NET_WM_PID', 0), 0, 1, 0, 6, ctypes.byref(kind), ctypes.byref(fmt), ctypes.byref(count), ctypes.byref(rest), ctypes.byref(data))
            value = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[0] if count.value else 0
            if data:
                x.XFree(data)
            if value == pid:
                return w
            found = search(w)
            if found:
                return found
        return None
    try:
        window = search(root)
        if not window:
            raise RuntimeError('Owned native window was not mapped')
        class Message(ctypes.Structure):
            _fields_ = [('type', ctypes.c_int), ('serial', ctypes.c_ulong), ('send_event', ctypes.c_int), ('display', ctypes.c_void_p), ('window', ctypes.c_ulong), ('message_type', ctypes.c_ulong), ('format', ctypes.c_int), ('data', ctypes.c_long * 5)]
        event = Message(33, 0, 1, display, window, x.XInternAtom(display, b'WM_PROTOCOLS', 0), 32, (ctypes.c_long * 5)(x.XInternAtom(display, b'WM_DELETE_WINDOW', 0), 0, 0, 0, 0))
        x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
        x.XSendEvent(display, window, 0, 0, ctypes.byref(event))
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XFlush(display)
    finally:
        x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x.XCloseDisplay(display)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--bundle', type=Path, required=True)
    p.add_argument('--env', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--native', action='store_true')
    a = p.parse_args()
    result = []
    import contextlib
    with contextlib.nullcontext(tempfile.mkdtemp(prefix='c7-bundle-smoke-')) as d:
        d = Path(d)
        print('Scratch evidence:', d, flush=True)
        runenv = dict(os.environ, PYTHONPATH='/nonexistent/hostile-checkout', DOCKET_DOC_ROUTING='on', XDG_RUNTIME_DIR=str(d / 'run'))
        def command(which, *extra):
            return [str(a.bundle / 'preview'), which, '--env', str(a.env), '--data-dir', str(d / 'library'), '--log-dir', str(d / 'logs'), *extra]
        def check(which, *extra, ok=True, environment=None):
            r = subprocess.run(command(which, *extra), cwd=d, env=environment or runenv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
            if (r.returncode == 0) != ok:
                raise AssertionError(r.stdout)
            return r.stdout
        result.append({'verify': check('verify')})
        result.append({'worker_start': check('worker-check')})
        result.append({'worker_restart': check('worker-check')})
        # Foreign to the controller, but owned by this test: controller must refuse reuse.
        import importlib.util
        spec = importlib.util.spec_from_file_location('bundle_runtime', a.bundle / 'libexec/runtime.py')
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        key = hashlib.sha256(str(d / 'library').encode()).hexdigest()[:16]
        sock = d / 'run' / ('docket-preview-' + str(os.getuid())) / (key + '.sock')
        direct_env = runtime.isolated_env(d / 'library', a.env / 'bin/python')
        direct_env['DOCKET_SOCKET'] = str(sock)
        direct_env['DOCKET_WORKER_CMD'] = './worker'
        with (d / 'direct-daemon.log').open('w') as log:
            external = subprocess.Popen([str(a.bundle / 'bin/docketd')], cwd=a.bundle / 'libexec', env=direct_env, stdout=log, stderr=log)
            try:
                for _ in range(100):
                    try:
                        runtime.get_status(sock)
                        break
                    except OSError:
                        time.sleep(.05)
                output = check('worker-check', ok=False)
                assert 'Daemon already running' in output
                assert external.poll() is None
                result.append({'existing_daemon': 'Refused reuse/replacement; direct daemon remained alive'})
            finally:
                external.terminate()
                external.wait(timeout=10)
        existing = d / 'existing'
        existing.mkdir()
        (existing / 'preferences.json').write_text('preserve exactly')
        output = check('worker-check', '--data-dir', str(existing), ok=False)
        assert 'Existing library preserved' in output
        assert [p.name for p in existing.iterdir()] == ['preferences.json']
        assert (existing / 'preferences.json').read_text() == 'preserve exactly'
        result.append({'existing_library': 'Rejected without mutation'})
        readonly = d / 'readonly'
        readonly.mkdir(mode=0o500)
        assert 'read-only' in check('worker-check', '--data-dir', str(readonly), ok=False)
        result.append({'readonly_data': 'Rejected without mutation'})
        with tags_server({'models': []}) as host:
            output = check('diagnose', environment=dict(runenv, OLLAMA_HOST=host), ok=False)
            assert 'Required model not installed' in output
        result.append({'missing_model': 'Actionable rejection'})
        with tags_server({'models': []}) as host:
            pass
        output = check('diagnose', environment=dict(runenv, OLLAMA_HOST=host), ok=False)
        assert 'Ollama unavailable' in output
        result.append({'missing_ollama': 'Actionable rejection'})
        # SIGTERM while the real worker is starting; no process from another session is targeted.
        log = (d / 'interrupted.log').open('w')
        proc = subprocess.Popen(command('worker-check'), cwd=d, env=runenv, stdout=log, stderr=subprocess.STDOUT)
        time.sleep(.2)
        owned = children(proc.pid)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 130
        log.close()
        wait_clean(owned)
        result.append({'interrupted_start': 'Owned children stopped'})
        result.append({'restart_after_interrupt': check('worker-check')})
        if a.native:
            with tags_server({'models': [{'name': 'qwen3:14b'}, {'name': 'qwen3-embedding:0.6b'}]}) as host:
                log = (d / 'native.log').open('w')
                proc = subprocess.Popen(command('launch'), cwd=d, env=dict(runenv, OLLAMA_HOST=host, LIBGL_ALWAYS_SOFTWARE='1'), stdout=log, stderr=subprocess.STDOUT)
                try:
                    app_pid = None
                    for _ in range(100):
                        for pid in children(proc.pid):
                            try:
                                if Path('/proc', str(pid), 'comm').read_text().strip() == 'docket-app':
                                    app_pid = pid
                            except OSError:
                                pass
                        if app_pid:
                            break
                        if proc.poll() is not None:
                            raise AssertionError((d / 'native.log').read_text())
                        time.sleep(.1)
                    assert app_pid, 'No native child'
                    time.sleep(1)
                    owned = children(proc.pid)
                    close_owned_window(app_pid)
                    assert proc.wait(timeout=10) == 0
                    wait_clean(owned)
                    result.append({'native_x11': 'Real mapped window closed through WM_DELETE; daemon/worker cleaned'})
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=10)
                    log.close()
        leftovers = list((d / 'run').rglob('*.sock'))
        if leftovers:
            result.append({'post_interrupt_stale_recovery': check('worker-check')})
        assert not list((d / 'run').rglob('*.sock')), 'Owned socket not removed after restart: ' + str(leftovers)
        a.output.write_text(json.dumps(result, indent=2))
    print('PASS', len(result), 'actual bundle checks')


if __name__ == '__main__':
    main()
