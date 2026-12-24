#!/usr/bin/env python3
"""Build a scratch library with the Python ingestion, record what Python retrieval returns over it, and let the Rust
test `parity` read the same library. Scripted embeddings (hashed vectors), no model, no GPU.

    PYTHONPATH=scripts/alpha:agent/python/src agent/python/.venv/bin/python agent/intelligence/knowledge/tests/parity.py \
        [--keep DIR] [--ann]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]
parser = argparse.ArgumentParser()
parser.add_argument("--keep", help="build in this folder and keep it")
parser.add_argument("--ann", action="store_true", help="also give the vector table its IVF_PQ index")
args = parser.parse_args()
base = Path(args.keep or tempfile.mkdtemp(prefix="dk-knowledge-"))
base.mkdir(parents=True, exist_ok=True)
data = base / "data"
os.environ.update({"DOCKET_ISOLATED": "1", "DOCKET_DATA_DIR": str(data), "CUDA_VISIBLE_DEVICES": "",
                   "HF_HUB_OFFLINE": "1", "DOCKET_PARSE_WORKERS": "1"})
if args.ann:
    os.environ["DOCKET_ANN_MIN_ROWS"] = "256"

from sqlalchemy import text  # noqa: E402

from docket.core.db.engine import get_session_factory  # noqa: E402
from docket.documents.structure.passages import load_chunks  # noqa: E402
from docket.inference.providers.gateway import FakeInferenceGateway, format_query_for_embedding  # noqa: E402
from docket.intelligence.query.scope import QueryScope, resolve  # noqa: E402
from docket.intelligence.query.service import QueryService  # noqa: E402
from docket.intelligence.tables.engine import TableEngine  # noqa: E402
from docket.intelligence.tables.units import cell_text  # noqa: E402
from docket.interfaces.cli.context import AppContext  # noqa: E402
from docket.knowledge.evidence.store import ContentAddressedStore  # noqa: E402
from docket.knowledge.retrieval.authorization import evidence_scope  # noqa: E402
from docket.knowledge.retrieval.hybrid import fts_search, vector_search, with_number_forms  # noqa: E402
from docket.knowledge.retrieval.resolver import EvidenceResolver  # noqa: E402
from docket.knowledge.sources.documents import current_documents  # noqa: E402

gateway = FakeInferenceGateway(embed_dim=64)
context = AppContext.for_testing(data_dir=data, gateway=gateway)

TABLE_DOC = """# Regional indicators

Table I-A. Selected Indicators by region for fiscal year 2025

| Region | Revenue | Orders |
|---|---|---|
| North | 1,234.50 | 41 |
| South | 6,545,000 | 77 |

Source: internal ledger.

## Statement of operations

The fiscal year ended June 30.

| Item | Amount |
|---|---|
| Rent | 900 |
"""


def citing(record: dict, row: dict, column: dict) -> list[str]:
    with sessions() as session:
        chunks = {c.chunk_id: c for c in load_chunks(session, record["identity"]["evidence_version_id"])}
    return TableEngine._chunks_for(SimpleNamespace(record=record, chunks=chunks), row, [column])


def write(folder: Path, name: str, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(body, encoding="utf-8")
    return path


def ingest_folder(folder: Path) -> str:
    source = context.source_manager.register_source(folder)
    result = context.pipeline.run_ingestion_for_source(source.id)
    assert str(result.status).lower().endswith(("succeeded", "partial")), result
    return source.id


alpha, beta = base / "alpha", base / "beta docs"
write(alpha, "lease.md", "# Office lease\n\nThe monthly rent is 4,200 dollars.\n\n## Termination\n\n"
                         "Termination requires ninety days written notice.\n")
write(alpha, "indicators.md", TABLE_DOC)
write(alpha, "policy.txt", "Travel policy. The daily meal allowance is 65 dollars. Receipts are required above 25.\n")
write(alpha, "orders.csv", "region,order_id,amount\n" + "".join(
    f"{('north', 'south', 'east', 'west')[n % 4]},A-{n:04d},{100 + n}\n" for n in range(320)))
for name in ("Harbor-Sales-2026.xlsx", "Supplier-Agreement.docx", "Harbor-Menu-Prices.csv", "Staff-Handbook.pdf"):
    shutil.copy(ROOT / "scripts/alpha/sample-docs" / name, alpha / name)
write(alpha / "nested", "notes.txt", "Nested notes: the termination fee is 500 dollars.\n")
write(beta, "secret.txt", "Revoked agreement. Termination notice is seven days. zqsecret\n")
write(beta, "rent.txt", "Revoked rent schedule: monthly rent 9,999 dollars.\n")

# A table long enough to span several passages, under a heading and after a sentence that names its caption.
write(alpha, "turbines.md", "# Fleet report\n\n## Table II-B. Turbine availability\n\nTable II-B lists availability for every turbine.\n\n"
      "| Turbine | Availability | Site note |\n|---|---|---|\n" + "".join(
          f"| WT-{n:03d} | {90 + n % 9}.{n % 10} | routine inspection of gearbox and blades completed at site {n % 7} |\n"
          for n in range(90)) + "\nFootnote: availability excludes planned outages.\n\n## Other matters\n\nNothing else to report.\n")
import docx  # noqa: E402

document = docx.Document()
document.add_heading("Price schedule", 1)
document.add_paragraph("Table 3. Unit prices agreed for the year.")
grid = document.add_table(rows=5, cols=3)
for r, values in enumerate([("Item", "Unit price", "Currency"), ("Valve", "1,250.00", "USD"), ("Seal", "14.50", "USD"),
                            ("Pump", "8,900", "EUR"), ("Total", "10,164.50", "")]):
    for c, value in enumerate(values):
        grid.rows[r].cells[c].text = value
document.save(alpha / "prices.docx")
alpha_id = ingest_folder(alpha)
beta_id = ingest_folder(beta)
# A newer version of one file: the old content must never come back.
write(alpha, "policy.txt", "Travel policy. The daily meal allowance is 80 dollars. Receipts are required above 30.\n")
context.pipeline.run_ingestion_for_source(alpha_id)
with context.engine.begin() as connection:
    connection.execute(text("UPDATE sources SET status='REVOKED' WHERE id=:s"), {"s": beta_id})
    superseded = connection.execute(text("SELECT count(*) FROM evidence_versions WHERE status='SUPERSEDED'")).scalar()
    assert superseded >= 1
# Markdown files carry no caption context (the PDF path writes it), so put the printed caption on the table's unit.
with context.engine.begin() as connection:
    units = connection.execute(text(
        "SELECT DISTINCT u.id, u.locator_json FROM evidence_units u JOIN chunks c ON c.evidence_unit_id = u.id "
        "WHERE c.text LIKE '%Table II-B%'")).fetchall()
    assert units
    for unit_id, locator in units:
        merged = dict(json.loads(locator or "{}"), context=["Table II-B. Turbine availability"])
        connection.execute(text("UPDATE evidence_units SET locator_json=:l WHERE id=:i"), {"l": json.dumps(merged), "i": unit_id})
if args.ann:
    context.vector_writer.maintain()

engine = context.engine
sessions = get_session_factory(engine)
resolver = EvidenceResolver(sessions)
table = context.vector_writer.table
tables = TableEngine(sessions, ContentAddressedStore(context.settings.evidence_store_path))
documents = {d.path.rsplit("/", 1)[1]: d.document_id for d in current_documents(sessions) if d.source_id == alpha_id}

QUESTIONS = [
    "What is the monthly rent?",
    "How many days notice does termination require?",
    "What is the daily meal allowance?",
    "What does Table I-A show for the North region revenue?",
    "Which region has revenue of 6,545,000?",
    "What is the amount for order A-0042?",
    "total amount of orders in the south region",
    "supplier agreement payment terms",
    "What were Harbor sales in March 2026?",
    "price of a flat white coffee",
    "How much annual leave do staff get?",
    "fiscal year ended June 30 statement of operations",
    "zqsecret revoked agreement",
    "Table I-A",
    "What does Table II-B list?",
    "availability of turbine WT-042 in Table II-B",
    "Compare Table I-A with Table II-B footnote",
    "What is in Table Z-9?",
    "unit price of a valve in Table 3",
    "what is the",
    "?!",
]
SCOPES = [
    ("all", "all", QueryScope.everything()),
    ("source", {"source": alpha_id}, QueryScope.for_source(alpha_id)),
    ("folder", {"folder": str(alpha / "nested")}, QueryScope.for_folder(alpha / "nested")),
    ("documents", {"documents": [documents["lease.md"], documents["policy.txt"]]},
     QueryScope.for_documents([documents["lease.md"], documents["policy.txt"]])),
    ("indicators", {"documents": [documents["indicators.md"]]}, QueryScope.for_documents([documents["indicators.md"]])),
]
REFUSED = [
    {"source": beta_id},
    {"source": "src_missing"},
    {"folder": str(beta)},
    {"folder": str(alpha) + "-not"},
    {"documents": ["doc_" + "0" * 32]},
    {"documents": [documents["lease.md"], "doc_" + "0" * 32]},
]

expected = {"refused": REFUSED, "scopes": [], "searches": [], "tables": []}
for label, request, scope in SCOPES:
    resolved = resolve(engine, scope)
    from docket.intelligence.query.signals import load_eligible_versions

    ids = list(resolved.version_ids) if resolved.version_ids is not None else [v.version_id for v in load_eligible_versions(engine)]
    restriction = None if resolved.version_ids is None else list(resolved.version_ids)
    expected["scopes"].append({"label": label, "request": request, "version_ids": sorted(ids)})
    with evidence_scope(restriction):
        for limit in (12, 4):
            for question in QUESTIONS:
                service = QueryService(engine=engine, table=table, gateway=gateway, resolver=resolver,
                                       settings=context.settings, top_k=limit)
                ranked = service._hybrid(question, None, restriction, top_k=limit)
                passages = resolver.resolve_many([r.chunk_id for r in ranked])
                vector = gateway.embed(format_query_for_embedding(with_number_forms(question)))
                expected["searches"].append({
                    "scope": label, "question": question, "limit": limit, "vector": vector,
                    "embedding_text": format_query_for_embedding(with_number_forms(question)),
                    "fts": fts_search(engine, question, 30, restriction),
                    "vector_ids": vector_search(table, engine, gateway, question, 30, scope_version_ids=restriction),
                    "passages": [{
                        "chunk_id": p.chunk_id, "score": r.score, "source_id": p.source_id,
                        "version_id": p.evidence_version_id, "document_id": p.document_id,
                        "source_name": p.source_display_name, "citation_label": p.citation_label, "text": p.text,
                        "section": p.location,
                    } for r, p in zip(ranked, passages)],
                })
        found = tables.records(ids)
        for version_id, record in found.items():
            for t in record["tables"]:
                rows = [{
                    "row_id": row["id"], "chunk_id": (row["passages"] or [None])[0],
                    "cells": [cell_text(next((c for c in row["cells"] if c["column_id"] == col["id"]), None))
                              for col in t["columns"]],
                    # the passage Python cites first for that cell
                    "cell_chunk_ids": [(citing(record, row, col) or [None])[0] for col in t["columns"]],
                } for row in t["rows"]]
                expected["tables"].append({
                    "scope": label, "table_id": t["id"], "version_id": version_id,
                    "source_name": record["identity"]["file_name"], "columns": [c["name"] for c in t["columns"]],
                    "rows": rows, "readable": t["header_basis"] != "none" and not (
                        record["kind"] == "document" and not record["identity"]["file_name"].lower().endswith((".pdf", ".docx"))),
                })

(base / "expected.json").write_text(json.dumps(expected), encoding="utf-8")
context.engine.dispose()
print(f"library: {len(expected['searches'])} searches, {len(expected['tables'])} table reads recorded in {base}")
env = dict(os.environ, DOCKET_KNOWLEDGE_PARITY=str(base))
status = subprocess.run(["cargo", "test", "-p", "docket-knowledge", "--test", "parity", "--", "--nocapture"],
                        cwd=ROOT, env=env).returncode
if status == 0 and not args.keep:
    shutil.rmtree(base, ignore_errors=True)
else:
    print(f"kept: {base}")
sys.exit(status)
