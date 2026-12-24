"""No-model rebuild of stored structures on a scratch library copy. usage: rebuild.py LIBDIR"""
import os, sys, json
lib = sys.argv[1]
for k in [k for k in os.environ if k.startswith("DOCKET_")]: del os.environ[k]
os.environ.update(DOCKET_DATA_DIR=lib, DOCKET_NO_HISTORY="1", HF_HUB_OFFLINE="1")
sys.path.insert(0, "/home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/src")
from docket.interfaces.cli.context import AppContext
from docket.services.structure.build import BUILDER_VERSION, rebuild_stale, stale_version_ids
ctx = AppContext(); assert str(ctx.settings.data_dir).startswith(lib)
before = len(stale_version_ids(ctx.store))
res = rebuild_stale(ctx.session_factory, ctx.store, settings=ctx.settings)
after = len(stale_version_ids(ctx.store))
print(json.dumps(dict(builder=BUILDER_VERSION, stale_before=before, rebuilt=len(res["rebuilt"]), failed=res["failed"], stale_after=after)))
