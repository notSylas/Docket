"""Import only the exposed pilot documents, sequentially, into a NEW scratch library."""
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "local-archive/query-simplification-pilot"
assert not (WORK / "lib").exists(), "never overwrite or re-import an existing library"
selection = json.loads((Path(__file__).parent / "selection.json").read_text())
config = json.loads((ROOT / "evals/qual100/candidate.json").read_text())["settings"]
os.environ["DOCKET_DATA_DIR"] = str(WORK / "lib")
for key, value in config.items():
    os.environ["DOCKET_" + key.upper()] = json.dumps(value) if not isinstance(value, str) else value
os.environ["DOCKET_PARSE_WORKERS"] = "1"
sys.path.insert(0, str(ROOT / "backend/src"))
from docket.interfaces.cli.context import AppContext

docs = WORK / "docs"
docs.mkdir(parents=True, exist_ok=False)
for name in sorted({n for q in selection["items"] for n in q["docs"]}):
    shutil.copy2(ROOT / "local-archive/final-qualification-2026-12-04/documents" / name, docs / name)
ctx = AppContext()
source = ctx.source_manager.register_source(docs)
result = ctx.pipeline.run_ingestion_for_source(source.id)
print(result, flush=True)
assert result.files_failed == 0
