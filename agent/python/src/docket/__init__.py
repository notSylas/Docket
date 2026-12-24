__version__ = "0.1.0"

import os as _os

# Local first: model libraries use what is on disk and never fetch. Set before any of them is imported (they
# read it once); an explicit HF_HUB_OFFLINE=0 in the environment still wins.
_os.environ.setdefault("HF_HUB_OFFLINE", "1")
