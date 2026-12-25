#!/usr/bin/env python3
"""The library for `native_import.rs`: made by the real Python import pipeline, with scripted embeddings."""
import os
import sys
from pathlib import Path

data, files = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
os.environ.update({"DOCKET_ISOLATED": "1", "DOCKET_DATA_DIR": str(data), "CUDA_VISIBLE_DEVICES": "",
                   "HF_HUB_OFFLINE": "1", "DOCKET_PARSE_WORKERS": "1", "DOCKET_EMBED_TOKENIZER": "heuristic"})

from docket.documents.ingestion import importer  # noqa: E402
from docket.inference.providers.gateway import FakeInferenceGateway  # noqa: E402
from docket.interfaces.cli.context import AppContext  # noqa: E402

context = AppContext.for_testing(data_dir=data, gateway=FakeInferenceGateway(embed_dim=64))
print(importer.run_import(context, files, lambda event: None), file=sys.stderr)
