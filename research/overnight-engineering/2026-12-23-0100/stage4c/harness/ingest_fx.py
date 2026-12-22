"""No-model ingestion of a fixture folder into a NEW scratch library. usage: ingest_fx.py LIBDIR DOCSDIR (cap 0, scratch ledger)"""
import os, sys, json
lib, docs = sys.argv[1], sys.argv[2]
for k in [k for k in os.environ if k.startswith("DOCKET_")]: del os.environ[k]
os.environ.update(DOCKET_DATA_DIR=lib, DOCKET_NO_HISTORY="1", HF_HUB_OFFLINE="1", DOCKET_PARSE_WORKERS="1")
sys.path.insert(0, "/home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/src")
from docket.interfaces.cli.context import AppContext
ctx = AppContext(); assert str(ctx.settings.data_dir).startswith(lib)
s = ctx.source_manager.register_source(docs)
r = ctx.pipeline.run_ingestion_for_source(s.id); print("INGEST", r.status, r.files_processed, r.files_failed)
