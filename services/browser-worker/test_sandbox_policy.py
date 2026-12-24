"""Inspect exact launcher argv with a fake bwrap; no browser, network, or host reads."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class MountPolicy(unittest.TestCase):
    def launch(self, *args, env=None):
        with tempfile.TemporaryDirectory(prefix='docket-browser-policy-') as td:
            root = Path(td)
            fake = root / 'bwrap'
            fake.write_text('#!/usr/bin/python3\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n')
            fake.chmod(0o700)
            return subprocess.run(['bash', str(HERE / 'sandbox.sh'), str(root / 'session'), *args],
                                  env={**os.environ, 'PATH': str(root) + ':/usr/bin:/bin', **(env or {})},
                                  capture_output=True, text=True)

    def test_empty_root_and_runtime_allowlist(self):
        run = self.launch()
        self.assertEqual(run.returncode, 0, run.stderr)
        args = json.loads(run.stdout)
        binds = [args[i + 1:i + 3] for i, a in enumerate(args) if a in ('--ro-bind', '--bind')]
        self.assertNotIn(['/', '/'], binds)
        self.assertIn('--tmpfs', args)
        self.assertNotIn('/var/lib', [pair[0] for pair in binds])
        self.assertNotIn('/opt', [pair[0] for pair in binds])
        self.assertNotIn('/data', [pair[0] for pair in binds])
        self.assertIn('--unshare-net', args)
        self.assertIn('--unshare-ipc', args)

    def test_headed_refuses_an_ambient_or_undeclared_display(self):
        run = self.launch('--headed', env={'DISPLAY': ':0', 'DOCKET_BROWSER_DISPLAY': ''})
        self.assertNotEqual(run.returncode, 0)
        run = self.launch('--headed', env={'DISPLAY': ':42', 'DOCKET_BROWSER_DISPLAY': ':42'})
        self.assertNotEqual(run.returncode, 0)

    def test_explicit_private_headed_display_keeps_empty_root(self):
        run = self.launch('--headed', env={'DISPLAY': ':0', 'DOCKET_BROWSER_DISPLAY': ':42'})
        self.assertEqual(run.returncode, 0, run.stderr)
        args = json.loads(run.stdout)
        self.assertIn('/tmp/.X11-unix/X42', args)
        self.assertNotIn('/tmp/.X11-unix/X0', args)
        self.assertNotIn('--ro-bind / /', ' '.join(args))


if __name__ == '__main__':
    unittest.main()
