"""Packaging policy/recovery regressions. No installed backend or model calls."""
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('preview_runtime', HERE / 'runtime.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


@contextlib.contextmanager
def tags_server(body, code=200, location=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(code)
            if location:
                self.send_header('Location', location)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='docket-c7-test-')
        self.root = Path(self.tmp.name)
    def tearDown(self):
        self.tmp.cleanup()

    def test_private_directory_rejects_shared_readonly_and_symlink_without_chmod(self):
        for mode in [0o755, 0o500]:
            p = self.root / str(mode)
            p.mkdir(mode=mode)
            with self.assertRaises(r.PreviewError):
                r.private_dir(p)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), mode)
        p = self.root / 'link'
        p.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(r.PreviewError):
            r.private_dir(p)

    def test_existing_library_rejected_byte_for_byte(self):
        p = self.root / 'library'
        p.mkdir()
        sentinel = p / 'docket.sqlite3'
        sentinel.write_bytes(b'not a real database; never open or migrate')
        with self.assertRaisesRegex(r.PreviewError, 'Existing library preserved'):
            r.check_library(p, False)
        self.assertEqual(list(p.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b'not a real database; never open or migrate')

    def test_explicit_existing_library_acceptance_does_not_rewrite_config(self):
        p = self.root / 'data'
        p.mkdir()
        (p / 'preferences.json').write_text('{"appearance":"light"}')
        r.check_library(p, True)
        self.assertEqual((p / 'preferences.json').read_text(), '{"appearance":"light"}')
        self.assertEqual(len(list(p.iterdir())), 1)

    def test_new_preview_library_restart_is_allowed(self):
        p = self.root / 'new'
        r.check_library(p, False)
        (p / 'example').write_text('preserve')
        r.check_library(p, False)
        self.assertEqual((p / 'example').read_text(), 'preserve')

    def test_readonly_library_rejected_without_writes(self):
        p = self.root / 'read-only'
        p.mkdir(mode=0o500)
        with self.assertRaisesRegex(r.PreviewError, 'read-only'):
            r.check_library(p, True)
        self.assertEqual(list(p.iterdir()), [])

    def test_profile_ignores_checkout_and_experimental_environment(self):
        unsafe = {'PYTHONPATH': '/another-checkout', 'PYTHONHOME': '/another-python', 'VIRTUAL_ENV': '/active', 'DOCKET_APP_AUTOASK': 'submit', 'DOCKET_DOC_ROUTING': 'on', 'DOCKET_KAG_SCOPING': 'on', 'DOCKET_DOC_IDENTITY_ROUTING': 'on'}
        with mock.patch.dict(os.environ, unsafe):
            env = r.isolated_env(self.root)
        for key in ['PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'DOCKET_APP_AUTOASK']:
            self.assertNotIn(key, env)
        for key in ['DOC_ROUTING', 'KAG_SCOPING', 'DOC_IDENTITY_ROUTING']:
            self.assertEqual(env['DOCKET_' + key], 'off')
        self.assertEqual(env['HF_HUB_OFFLINE'], '1')
        self.assertEqual(env['LANGSMITH_TRACING'], 'false')
        self.assertEqual(env['LANGCHAIN_TRACING_V2'], 'false')

    def test_nonlocal_and_credential_endpoints_rejected_before_probe(self):
        for host in ['https://127.0.0.1', 'http://example.com', 'http://127.0.0.1/other', 'http://user:pass@127.0.0.1', 'http://127.0.0.1?x=1']:
            with self.subTest(host=host), self.assertRaises(r.PreviewError):
                r.local_ollama_url(host)

    def test_missing_ollama_is_actionable(self):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            host = 'http://127.0.0.1:' + str(s.getsockname()[1])
            with self.assertRaisesRegex(r.PreviewError, 'Start your local Ollama'):
                r.model_report({'OLLAMA_HOST': host})

    def test_missing_configured_model_is_actionable(self):
        with tags_server({'models': [{'name': 'qwen3:14b'}]}) as host:
            with self.assertRaisesRegex(r.PreviewError, 'qwen3-embedding:0.6b'):
                r.model_report({'OLLAMA_HOST': host})

    def test_models_installed_does_not_require_loading_or_inference(self):
        with tags_server({'models': [{'model': 'one:latest'}, {'model': 'two:1'}]}) as host:
            result = r.model_report({'OLLAMA_HOST': host, 'DOCKET_GEN_MODEL': 'one', 'DOCKET_EMBED_MODEL': 'two:1'})
            self.assertTrue(result['reachable'])
            self.assertIn('no model loaded', result['residency'])

    def test_redirect_to_external_service_is_refused(self):
        with tags_server({}, 302, 'http://example.com/') as host:
            with self.assertRaisesRegex(r.PreviewError, 'redirect refused'):
                r.model_report({'OLLAMA_HOST': host})

    def test_manifest_tampering_and_path_escape_rejected(self):
        payload = self.root / 'file'
        payload.write_text('original')
        m = {'format': 1, 'files': {'file': r.digest(payload)}}
        (self.root / 'manifest.json').write_text(json.dumps(m))
        r.manifest(self.root)
        payload.write_text('tamper')
        with self.assertRaisesRegex(r.PreviewError, 'checksum'):
            r.manifest(self.root)
        m['files'] = {'../outside': 'irrelevant'}
        (self.root / 'manifest.json').write_text(json.dumps(m))
        with self.assertRaisesRegex(r.PreviewError, 'Invalid'):
            r.manifest(self.root)

    def test_missing_environment_and_wrong_bundle_receipt_rejected(self):
        with self.assertRaisesRegex(r.PreviewError, 'receipt'):
            r.verify_environment(self.root / 'bin/python', {})
        env = self.root / 'env'
        env.mkdir()
        (env / 'preview-install.json').write_text('{"manifest_sha256":"other"}')
        with mock.patch.object(r, 'digest', return_value='expected'):
            with self.assertRaisesRegex(r.PreviewError, 'different bundle'):
                r.verify_environment(env / 'bin/python', {})

    def test_environment_never_overwritten(self):
        with self.assertRaisesRegex(r.PreviewError, 'refusing to overwrite'):
            r.install(self.root, {})

    def test_owned_child_stop_and_restart(self):
        first = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        try:
            r.stop(first)
            self.assertIsNotNone(first.poll())
            second = subprocess.Popen([sys.executable, '-c', 'pass'])
            second.wait(timeout=3)
            r.stop(second)
            self.assertEqual(second.returncode, 0)
        finally:
            if first.poll() is None:
                first.kill()
                first.wait()

    def test_existing_daemon_socket_is_never_replaced(self):
        data = self.root / 'data'
        data.mkdir()
        runtime = self.root / ('docket-preview-' + str(os.getuid()))
        runtime.mkdir(mode=0o700)
        key = hashlib.sha256(str(data).encode()).hexdigest()[:16]
        path = runtime / (key + '.sock')
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            from argparse import Namespace
            args = Namespace(data_dir=data, command='worker-check', startup_timeout=1)
            with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.root)}), mock.patch.object(r, 'get_status', return_value={}):
                with self.assertRaisesRegex(r.PreviewError, 'Daemon already running'):
                    r.supervise(args, {}, Path('/unused'))
            self.assertTrue(path.exists())


    def test_install_never_overwrites_existing_environment(self):
        env = self.root / 'existing-env'
        env.mkdir()
        (env / 'sentinel').write_text('preserve')
        with self.assertRaisesRegex(r.PreviewError, 'refusing to overwrite'):
            r.install(env, {})
        self.assertEqual((env / 'sentinel').read_text(), 'preserve')

    def test_checkout_import_and_dependency_mismatch_rejected(self):
        env = self.root / 'env'
        (env / 'bin').mkdir(parents=True)
        python = env / 'bin/python'
        python.touch()
        for origin, versions in [('/some/checkout/docket/__init__.py', {'docket': '0.1.0'}),
                                 (str(env / 'lib/docket/__init__.py'), {'docket': 'wrong'})]:
            result = subprocess.CompletedProcess([], 0, json.dumps({'python': [3, 12], 'prefix': str(env), 'origin': origin, 'versions': versions}), '')
            with mock.patch.object(r.subprocess, 'run', return_value=result), self.assertRaises(r.PreviewError):
                r.verify_environment(python, {'runtime_packages': {'docket': '0.1.0'}}, require_stamp=False)

    def test_concurrent_launcher_rejected_without_starting_child(self):
        import fcntl
        from argparse import Namespace
        data = self.root / 'data'
        runtime = self.root / ('docket-preview-' + str(os.getuid()))
        runtime.mkdir(mode=0o700)
        key = hashlib.sha256(str(data).encode()).hexdigest()[:16]
        with (runtime / (key + '.lock')).open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.root)}), mock.patch.object(r.subprocess, 'Popen') as spawn:
                with self.assertRaisesRegex(r.PreviewError, 'running launcher'):
                    r.supervise(Namespace(data_dir=data), {}, Path('/unused'))
                spawn.assert_not_called()

    def test_interrupted_startup_terminates_only_owned_child(self):
        from argparse import Namespace
        child = subprocess.Popen(['sleep', '60'])
        args = Namespace(data_dir=self.root / 'data', log_dir=self.root / 'logs', allow_existing_library=False, command='worker-check', startup_timeout=1)
        try:
            with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.root)}), mock.patch.object(r.subprocess, 'Popen', return_value=child), mock.patch.object(r, 'get_status', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    r.supervise(args, {}, Path('/unused'))
            self.assertIsNotNone(child.poll())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_failed_startup_can_restart_same_library(self):
        from argparse import Namespace
        args = Namespace(data_dir=self.root / 'data', log_dir=self.root / 'logs', allow_existing_library=False, command='worker-check', startup_timeout=.01)
        child = subprocess.Popen(['sleep', '60'])
        try:
            with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.root)}), mock.patch.object(r.subprocess, 'Popen', return_value=child), mock.patch.object(r, 'get_status', side_effect=OSError):
                with self.assertRaisesRegex(r.PreviewError, 'timed out'):
                    r.supervise(args, {}, Path('/unused'))
            self.assertIsNotNone(child.poll())
            second = subprocess.Popen(['sleep', '60'])
            try:
                with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.root)}), mock.patch.object(r.subprocess, 'Popen', return_value=second), mock.patch.object(r, 'get_status', return_value={'service': 'ok', 'worker': {'state': 'up'}}):
                    r.supervise(args, {}, Path('/unused'))
                self.assertIsNotNone(second.poll())
            finally:
                if second.poll() is None:
                    second.kill()
                    second.wait()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


    def test_unvalidated_parser_commands_rejected_before_library_write(self):
        fake = {'files': {}, 'runtime_packages': {}}
        with mock.patch.object(r, 'manifest', return_value=fake), mock.patch.object(r, 'verify_environment', return_value={}), mock.patch.object(r, 'check_library') as library:
            for command in ['ingest', 'watch', 'ui']:
                with self.assertRaisesRegex(r.PreviewError, 'withheld'):
                    r.main(['cli', '--', command])
            library.assert_not_called()


if __name__ == '__main__':
    unittest.main()
