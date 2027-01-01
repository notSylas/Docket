"""Why a test cannot run on a system: each marker names what is missing there."""

import os
import sys
import tempfile

import pytest


def _can_link() -> bool:
    with tempfile.TemporaryDirectory() as folder:
        link = os.path.join(folder, "link")
        try:
            os.symlink(folder, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
        return os.path.islink(link)


sandbox = pytest.mark.skipif(sys.platform != "linux", reason="the document sandbox exists only on Linux")
restore = pytest.mark.skipif(sys.platform == "win32", reason="restoring a backup is not available on Windows")
symlinks = pytest.mark.skipif(not _can_link(), reason="this system or account cannot create symbolic links")
