"""E-B2 shared setup: scratch paths (all under ~/docket-eb2 unless EB2_WORK is set), GPU ledger, guard, document-aware metrics.

Read-only access to earlier scratch dirs (~/docket-ea4, ~/docket-ea3, ~/docket-scale) for CUAD raw files and the E-A4 development
index (copied, never opened in place). Nothing here touches a user library."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea2_common as C2  # noqa: E402

HOME = Path.home()
WORK = Path(os.environ.get("EB2_WORK", str(HOME / "docket-eb2")))
RAW = Path(os.environ.get("EB2_CUAD_RAW", str(HOME / "docket-ea3" / "raw" / "CUAD_v1")))      # CUAD csv + txt (read-only)
EA4_DIR = Path(os.environ.get("EB2_EA4", str(HOME / "docket-ea4")))
EXP = Path(__file__).resolve().parent

C2.WORK2 = WORK
C2.GpuLedger.path = WORK / "gpu_ledger.json"
GpuLedger = C2.GpuLedger
metrics = C2.metrics
E1 = C2.E1


def refuse_unless_scratch() -> None:
    dd = os.environ.get("DOCKET_DATA_DIR", "")
    if not dd or not str(Path(dd).resolve()).startswith(str(WORK.resolve())):
        raise SystemExit(f"refusing: DOCKET_DATA_DIR must be inside {WORK} (got {dd!r})")
    for bad in ("docket-backup",):
        if bad in dd:
            raise SystemExit("refusing: backup directory")
