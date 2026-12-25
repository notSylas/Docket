"""SAF-25: nothing a worker prints reaches the parent unredacted. SAF-27: the library is private to its owner."""
import os
import stat
import subprocess
import sys

from docket.core.config import Settings
from docket.knowledge.evidence.store import ContentAddressedStore


def test_python_and_native_output_cannot_reach_the_log_unredacted():
    code = (
        "import os, subprocess, sys\n"
        "from docket.core.privacy import protect_output_streams\n"
        "proto = protect_output_streams()\n"
        "print('library print owner@example.com')\n"
        "sys.stderr.write('warning owner@example.com\\n')\n"
        "os.write(1, b'native owner@example.com\\n')\n"
        "os.write(2, b'native owner@example.com\\n')\n"
        "subprocess.run([sys.executable, '-c', 'print(\"child owner@example.com\")'])\n"
        "proto.write('{\"ok\":1}\\n'); proto.flush()\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert done.stdout == '{"ok":1}\n'
    assert "owner@example.com" not in done.stderr
    assert "library print [email]" in done.stderr and "warning [email]" in done.stderr


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_an_existing_permissive_library_is_made_private_whatever_the_umask(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o755)
    previous = os.umask(0o022)
    try:
        settings = Settings(data_dir=data)
        settings.ensure_data_dirs()
        assert _mode(data) == 0o700
        store = ContentAddressedStore(settings.evidence_store_path)
        digest = store.put(b"private words")
        store.write_manifest(digest, {"name": "a.txt"})
        source = tmp_path / "in.txt"
        source.write_bytes(b"more private words")
        for path in (store._object_path(digest), store._manifest_path(digest), store._object_path(store.put_file(source))):
            assert _mode(path) == 0o600
    finally:
        os.umask(previous)
