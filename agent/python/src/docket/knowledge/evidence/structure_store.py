"""Where structured-evidence records live: one versioned JSON file per evidence
version, ``evidence_store/structure/v<schema>/<version id>.json``.

Additive and disposable: nothing in the database refers to these files, they can
be rebuilt from the stored original, and deleting the folder restores a library
to what it was. Being inside the evidence store, they are backed up with it, and
a source purge removes them.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

from docket.knowledge.retrieval.authorization import permits
from docket.knowledge.evidence.store import ContentAddressedStore

STRUCTURE_DIR = "structure"
_VERSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def structure_path(store: ContentAddressedStore, evidence_version_id: str, schema_version: int) -> Path:
    if not _VERSION_ID_RE.match(evidence_version_id):
        raise ValueError(f"not an evidence version id: {evidence_version_id!r}")
    return store.root / STRUCTURE_DIR / f"v{schema_version}" / f"{evidence_version_id}.json"


def save_structure(store: ContentAddressedStore, record: dict) -> Path:
    """Atomically write ``record``, replacing an earlier one for the version."""
    path = structure_path(store, record["identity"]["evidence_version_id"], record["schema_version"])
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    temp = path.parent / f".tmp-{uuid.uuid4().hex}"
    try:
        with open(temp, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return path


def load_structure(store: ContentAddressedStore, evidence_version_id: str, schema_version: int) -> dict | None:
    """The stored record, or ``None`` when there is none or it cannot be read."""
    if not permits(evidence_version_id):
        return None
    try:
        path = structure_path(store, evidence_version_id, schema_version)
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def delete_structures(store: ContentAddressedStore, evidence_version_ids: list[str]) -> int:
    """Remove every schema version's record for these evidence versions."""
    root = store.root / STRUCTURE_DIR
    if not root.is_dir():
        return 0
    removed = 0
    for folder in root.iterdir():
        for version_id in evidence_version_ids:
            if not _VERSION_ID_RE.match(version_id):
                continue
            path = folder / f"{version_id}.json"
            if path.is_file():
                path.unlink()
                removed += 1
    return removed
