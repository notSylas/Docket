#!/usr/bin/env python3
"""The Python side of `removal.rs`: build a scratch library with the real import pipeline, check what Python still sees
after a removal, finish an interrupted one, and import while Rust tries to write. Scripted embeddings, no model."""
import json
import os
import sys
import time
from pathlib import Path

command, data = sys.argv[1], Path(sys.argv[2])
os.environ.update({"DOCKET_ISOLATED": "1", "DOCKET_DATA_DIR": str(data), "CUDA_VISIBLE_DEVICES": "",
                   "HF_HUB_OFFLINE": "1", "DOCKET_PARSE_WORKERS": "1"})

from docket.inference.providers.gateway import FakeInferenceGateway  # noqa: E402
from docket.interfaces.cli.context import AppContext  # noqa: E402
from docket.knowledge.sources import removal  # noqa: E402
from docket.knowledge.sources.documents import list_documents  # noqa: E402

CANARY = "zebrafinch"
context = AppContext.for_testing(data_dir=data, gateway=FakeInferenceGateway(embed_dim=64))


def documents() -> dict:
    return {d["name"]: d["document_id"] for d in list_documents(context.session_factory)["documents"]}


def seen() -> dict:
    """What Python can still find: nothing here reads through the Rust implementation."""
    from docket.knowledge.retrieval.hybrid import fts_search

    table = context.vector_writer.table
    return {
        "documents": sorted(documents()),
        "keyword": {word: len(fts_search(context.engine, word, 10)) for word in (CANARY, "heron", "osprey")},
        "vector_canary": table is not None and CANARY in str(table.to_arrow().to_pylist()),
        "vector_rows": 0 if table is None else table.count_rows(),
        "bytes": sorted(str(p.relative_to(data)) for p in data.rglob("*")
                        if p.is_file() and CANARY.encode() in p.read_bytes()),
        "pending": len(removal.pending_removals(context)),
    }


def import_files(paths: list[Path]) -> None:
    from docket.documents.ingestion import importer

    result = importer.run_import(context, paths, lambda event: None)
    print(f"import: {result}", file=sys.stderr)


if command == "build":
    folder = Path(sys.argv[3])
    folder.mkdir(parents=True)
    (folder / "secret.txt").write_text(f"The {CANARY} agreement has a notice period of 45 days.\n")
    (folder / "keep.txt").write_text("The heron handbook grants 18 days of annual leave.\n")
    source = context.source_manager.register_source(folder)
    context.pipeline.run_ingestion_for_source(source.id)
    outside = folder.parent / "to-import"
    outside.mkdir()
    (outside / "osprey.txt").write_text("The osprey memo moves the review to 12 March.\n")
    import_files([outside / "osprey.txt"])
    print(json.dumps({"ids": documents(), "source": source.id}))
elif command == "verify":
    print(json.dumps(seen()))
elif command == "rescan":
    context.pipeline.run_ingestion_for_source(sys.argv[3])
    print(json.dumps(seen()))
elif command == "interrupt":  # die inside the Python removal at the named step
    def die(*args, **kwargs):
        raise OSError("power cut")

    setattr(removal, sys.argv[4], die)
    try:
        removal.remove_document(context, sys.argv[3])
    except OSError:
        print(json.dumps(seen()))
elif command == "resume":
    print(json.dumps({"resumed": removal.resume_removals(context), **seen()}))
elif command == "import-slowly":  # hold a real import open until the release file appears
    started, release, path = Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5])
    real = context.gateway.embed_batch

    def wait(texts):
        started.touch()
        deadline = time.monotonic() + 120
        while not release.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        return real(texts)

    context.gateway.embed_batch = wait
    import_files([path])
    print(json.dumps(seen()))
elif command == "try-lock":
    from docket.core.writer_lock import WriterLock, WriterLockBusyError

    try:
        with WriterLock(data, timeout=0.3).hold("a test"):
            print(json.dumps({"locked": True}))
    except WriterLockBusyError as busy:
        print(json.dumps({"locked": False, "owner": busy.owner.get("operation")}))
