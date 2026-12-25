"""Builds one evidence version's structured record and stores it.

Two ways in, both opt-in: `capture` during ingestion when
``DOCKET_STRUCTURED_EVIDENCE=true``, and `build_for_version` called explicitly
for an already indexed version. Neither changes a version, unit, chunk, index
or the database schema, and nothing is rebuilt on its own.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from docket.core.db.models import KEYWORD_SERVABLE, EvidenceVersion, Source, SourceStatus
from docket.knowledge.evidence.originals import read_original_bytes
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.evidence.structure_store import save_structure
from docket.documents import sandbox
from docket.documents.parsing.docling_wrapper import DoclingParser, ParsedDocument
from docket.documents.parsing.recipes import recipe_family
from docket.documents.parsing.structure import SCHEMA, SCHEMA_VERSION
from docket.documents.parsing.structure_tabular import extract_csv, extract_workbook
from docket.documents.parsing.text_family import ParsedText, TextFamilyParser
from docket.documents.parsing.xlsx_wrapper import ParsedWorkbook, XlsxParser
from docket.knowledge.retrieval.authorization import permits
from docket.documents.structure.passages import link_passages, load_chunks

#: Bumped when the same file would produce a different record.
#: "4" (INT-03): document tables whose header the parser did not flag may get an inferred header row
#: (``header_basis`` "inferred_type_contrast") and carry the unit declarations of their heading, caption, note or lead-in
#: paragraph in ``preamble``. A record stored by an earlier builder keeps its old reading until it is rebuilt; `stale_reason`
#: says so and ``docket structure-rebuild`` rebuilds them from the stored originals.
#: "5" (INT-07): a header row of bare years or year ranges ("2023", "2024-25") over a label column is recognised as a header.
BUILDER_VERSION = "5"


class StructureUnavailable(Exception):
    """No structured record can be built for this version; the message says why."""


def _id(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode("utf-8"))
    return f"{prefix}_{digest.hexdigest()[:24]}"


def assemble(identity: dict, kind: str, body: dict) -> dict:
    """Give every node of ``body`` an id that depends only on the evidence
    version, the schema version, its position and its content, so rebuilding the
    same file with the same parser gives the same ids."""
    root = (identity["evidence_version_id"], SCHEMA_VERSION)
    tables = []
    for position, table in enumerate(body["tables"]):
        table_id = _id("st", *root, position, table.get("sheet"), [c["name"] for c in table["columns"]])
        columns = [{**c, "id": _id("sc", table_id, c["index"], c["name"])} for c in table["columns"]]
        rows = []
        for row_position, row in enumerate(table["rows"]):
            values = [[c["column"], c.get("joined_value", c["value"])] for c in row["cells"]]
            row_id = _id("sr", table_id, row_position, values)
            cells = [{**c, "column_id": columns[c["column"]]["id"]} for c in row["cells"]]
            rows.append({**row, "id": row_id, "index": row_position, "cells": cells})
        tables.append({**table, "id": table_id, "columns": columns, "rows": rows})

    section_ids = [
        _id("ss", *root, s["first_block"], s["label"]) for s in body["sections"]
    ]
    sections = []
    for position, section in enumerate(body["sections"]):
        parent = section["parent"]
        sections.append({
            **{k: v for k, v in section.items() if k not in ("index", "parent", "rank")},
            "id": section_ids[position],
            "parent_id": None if parent is None else section_ids[parent],
            "child_ids": [section_ids[i] for i, s in enumerate(body["sections"]) if s["parent"] == position],
        })
    blocks = []
    for position, block in enumerate(body["blocks"]):
        section = block.get("section")
        node = {k: v for k, v in block.items() if k not in ("section", "table")}
        node["id"] = _id("sn", *root, position, block["kind"], block["text"])
        node["section_id"] = None if section is None else section_ids[section]
        if "table" in block:
            node["table_id"] = tables[block["table"]]["id"]
        blocks.append(node)
    return {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "builder_version": BUILDER_VERSION,
        "identity": identity, "kind": kind, "blocks": blocks, "sections": sections, "tables": tables,
    }


def _body(parsed: object, file_path: str) -> tuple[str, dict] | None:
    if isinstance(parsed, ParsedDocument):
        return None if parsed.structure is None else ("document", parsed.structure)
    if isinstance(parsed, ParsedWorkbook):
        return "workbook", extract_workbook(parsed)
    if isinstance(parsed, ParsedText) and Path(file_path).suffix.lower() == ".csv":
        return "csv", extract_csv(parsed)
    return None


def capture(
    session_factory: sessionmaker, store: ContentAddressedStore, evidence_version_id: str, parsed: object
) -> dict | None:
    """Store the record for ``parsed``, linked to the version's current chunks.
    ``None`` when this kind of file has no structured form (PPTX, mail, HTML,
    plain text, or a document parsed without structure capture)."""
    with session_factory() as session:
        version = session.get(EvidenceVersion, evidence_version_id)
        if version is None:
            return None
        source = session.get(Source, version.source_id)
        file_path = version.file_path or source.path
        built = _body(parsed, file_path)
        if built is None:
            return None
        identity = {
            "source_id": version.source_id, "evidence_version_id": version.id,
            "content_hash": version.content_hash, "file_name": Path(file_path).name,
            "parser_name": getattr(parsed, "parser_name", version.parser_name),
            "parser_version": getattr(parsed, "parser_version", version.parser_version),
        }
        chunks = load_chunks(session, evidence_version_id)
    record = assemble(identity, *built)
    link_passages(record, chunks)
    save_structure(store, record)
    return record


def build_for_version(
    session_factory: sessionmaker,
    store: ContentAddressedStore,
    evidence_version_id: str,
    *,
    settings,
    document_parser: DoclingParser | None = None,
) -> dict:
    """Explicitly build the record for an indexed version from the exact bytes
    that were indexed (the stored original, or the unchanged referenced file)."""
    if not permits(evidence_version_id):
        # Chunk loading honours the caller's evidence scope; building outside it would store a record whose
        # passages are all unlinked (coverage 0) over a good one.
        raise StructureUnavailable("this document version is outside the current evidence scope")
    with session_factory() as session:
        version = session.get(EvidenceVersion, evidence_version_id)
        source = session.get(Source, version.source_id) if version else None
        if version is None or source.status != SourceStatus.ACTIVE or version.status not in KEYWORD_SERVABLE:
            raise StructureUnavailable("this document version is not available")
        file_path = Path(version.file_path or source.path)
        source_id, content_hash = version.source_id, version.content_hash
        size, mtime = version.byte_size, version.source_mtime
    family = recipe_family(str(file_path))
    suffix = file_path.suffix.lower()
    if suffix not in (".pdf", ".docx", ".xlsx", ".csv"):
        raise StructureUnavailable(f"structured evidence is not available for {suffix or 'this'} files")
    data = read_original_bytes(
        store, content_hash=content_hash, file_path=str(file_path), byte_size=size, source_mtime=mtime
    )
    if data is None:
        raise StructureUnavailable("the indexed original is missing or has changed")
    if family == "xlsx":
        parser = sandbox.confine(XlsxParser())
    elif family == "text":
        parser = sandbox.confine(TextFamilyParser())
    else:
        parser = document_parser or sandbox.docling(
            generate_page_images=False, max_pages=settings.parse_max_pages,
            skip_ocr_with_text_layer=settings.pdf_skip_ocr_with_text_layer,
            repair_pdf_tables=settings.pdf_table_repair, capture_structure=True,
        )
    with tempfile.TemporaryDirectory(prefix="docket-structure-") as temp:
        copy = Path(temp) / file_path.name  # the name matters to the parsers
        copy.write_bytes(data)
        parsed = parser.parse(source_id, copy)
    record = capture(session_factory, store, evidence_version_id, parsed)
    if record is None:
        raise StructureUnavailable("the parser returned no document structure")
    return record


def stale_reason(record: dict | None) -> str | None:
    """Why a stored record does not have the current reading of its file, or ``None`` when it does."""
    if not isinstance(record, dict):
        return None
    stored = str(record.get("builder_version") or "0")
    if stored == BUILDER_VERSION:
        return None
    return (f"built by structure builder {stored}, current is {BUILDER_VERSION}: document tables keep their old header and "
            "unit reading until rebuilt (INT-03: inferred headers, units stated in headings, captions and lead-in text)")


def stale_version_ids(store: ContentAddressedStore) -> list[str]:
    """Evidence versions whose stored document record was built by an earlier builder (reads the files only)."""
    from docket.knowledge.evidence.structure_store import STRUCTURE_DIR

    folder = store.root / STRUCTURE_DIR / f"v{SCHEMA_VERSION}"
    found = []
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if record.get("kind") == "document" and stale_reason(record):
                found.append(path.stem)
    return found


def rebuild_stale(session_factory: sessionmaker, store: ContentAddressedStore, *, settings, limit: int | None = None) -> dict:
    """Rebuild stale document records from the stored originals; no model is involved. Returns
    ``{"rebuilt": [...], "failed": {version id: reason}}``. A record that cannot be rebuilt is left as it was."""
    rebuilt: list[str] = []
    failed: dict[str, str] = {}
    for version_id in stale_version_ids(store)[: limit or None]:
        try:
            build_for_version(session_factory, store, version_id, settings=settings)
            rebuilt.append(version_id)
        except Exception as error:  # noqa: BLE001 - one bad file must not stop the rest
            failed[version_id] = f"{type(error).__name__}: {error}"[:200]
    return {"rebuilt": rebuilt, "failed": failed}
