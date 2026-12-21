"""Import the second development set's documents into its own scratch library: evalset_import.py"""
import os, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
for k in [k for k in os.environ if k.startswith("DOCKET_")]:
    del os.environ[k]
os.environ.update(DOCKET_DATA_DIR=str(ROOT / "data/unseen-lib"), HF_HUB_OFFLINE="1")
sys.path.insert(0, str(ROOT.parent / "document-worker/src"))
from docket.interfaces.cli.context import AppContext
ctx = AppContext()
assert str(ctx.settings.data_dir).startswith(str(ROOT))
source = ctx.source_manager.register_source(ROOT / "evalset/docs")
r = ctx.pipeline.run_ingestion_for_source(source.id)
print("import", r.status, r.files_processed, r.files_failed)
