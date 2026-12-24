"""Private Alpha worker: the normal Docket worker, with every model call counted (ledger.py) before it is made.
ALPHA_GEN_LOG names the ledger; ALPHA_GEN_CAP (optional) stops further calls."""
import os

import ledger

os.environ.setdefault("ALPHA_GEN_BY", "worker")
ledger.install()
from docket.interfaces.worker import run
run()
