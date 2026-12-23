"""OLD (Markdown chunking) vs NEW (native Docling-tree chunking) on identical fixtures. No model, no Ollama.

    python harness.py --fixtures DIR --path old|new --mode quality|perf --out FILE.json [--repeats 5]

Embeddings are the deterministic hash-vector FakeInferenceGateway, so the vector leg carries no meaning: recall is
reported for lexical (FTS) and for fused (FTS + fake vector) search.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("DOCKET_EMBED_TOKENIZER", "heuristic")
_DATA = tempfile.mkdtemp(prefix="docling-harness-data-")
os.environ["DOCKET_DATA_DIR"] = _DATA  # never the real one
os.environ["OLLAMA_HOST"] = "http://127.0.0.1:9"

import fixtures as fx  # noqa: E402


def build_library(root: Path, files: list[Path], native: bool):
    from alembic import command
    from sqlalchemy import select

    from docket.core.config import Settings
    from docket.core.db.engine import get_engine, get_session_factory
    from docket.core.db.models import EvidenceVersion
    from docket.infra.evidence.manager import EvidenceManager
    from docket.infra.evidence.store import ContentAddressedStore
    from docket.infra.index.fts_index import FtsIndexWriter
    from docket.infra.index.manager import IndexManager
    from docket.infra.index.vector_index import LanceIndexWriter
    from docket.infra.inference.gateway import FakeInferenceGateway
    from docket.infra.parsing.docling_wrapper import DoclingParser
    from docket.infra.parsing.recipes import docling_recipe
    from docket.services.ingestion.pipeline import IngestionPipeline
    from docket.services.sources.manager import SourceManager

    from alembic.config import Config

    worker = Path(__file__).resolve().parents[4] / "services" / "document-worker"

    def _alembic_config(sqlite_path: Path) -> Config:
        config = Config(str(worker / "alembic.ini"))
        config.set_main_option("script_location", str(worker / "src" / "docket" / "core" / "db" / "migrations"))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite_path}")
        return config

    docs = root / "docs"
    docs.mkdir(parents=True)
    for f in files:
        (docs / f"{f.parent.name}_{f.name}").write_bytes(f.read_bytes())
    command.upgrade(_alembic_config(root / "docket.sqlite3"), "head")
    engine = get_engine(root / "docket.sqlite3")
    sessions = get_session_factory(engine)
    for name in ("objects", "manifests", "quarantine", "trash"):
        (root / "evidence_store" / name).mkdir(parents=True)
    store = ContentAddressedStore(root / "evidence_store")
    settings = Settings(structured_evidence=True, native_document_chunking=native)
    parser = LIB_PARSERS.get(native)
    if parser is None:
        parser = LIB_PARSERS[native] = DoclingParser(
            generate_page_images=False, capture_structure=True, native_structure=native)
    timing = {"parse_s": 0.0, "chunk_s": 0.0}
    real_parse = parser.parse

    def timed_parse(*a, **k):
        t = time.perf_counter()
        try:
            return real_parse(*a, **k)
        finally:
            timing["parse_s"] += time.perf_counter() - t

    parser.parse = timed_parse  # type: ignore[method-assign]
    gateway = FakeInferenceGateway()
    index = IndexManager(FtsIndexWriter(engine), LanceIndexWriter(root / "lancedb"), gateway)
    pipeline = IngestionPipeline(
        session_factory=sessions, evidence_manager=EvidenceManager(store, sessions), parser=parser,
        index_manager=index, chunk_recipe=docling_recipe(settings, parser.parser_name, parser.parser_version),
        settings=settings)
    real_chunk = pipeline._chunk_family

    def timed_chunk(*a, **k):
        t = time.perf_counter()
        try:
            return real_chunk(*a, **k)
        finally:
            timing["chunk_s"] += time.perf_counter() - t

    pipeline._chunk_family = timed_chunk  # type: ignore[method-assign]
    source = SourceManager(sessions).register_source(docs)
    t0 = time.perf_counter()
    result = pipeline.run_ingestion_for_source(source.id)
    total = time.perf_counter() - t0
    parser.parse = real_parse  # type: ignore[method-assign]
    assert result.files_failed == 0, [f.error for f in result.file_results]
    with sessions() as session:
        versions = {Path(v.file_path).name: v.id for v in session.execute(select(EvidenceVersion)).scalars()}
    return {"engine": engine, "sessions": sessions, "store": store, "index": index, "gateway": gateway,
            "versions": versions, "timing": {**timing, "total_s": total}}


LIB_PARSERS: dict = {}


# ---------------------------------------------------------------------------------------------------- quality

def _pipe_tables(text: str) -> list[list[list[str]]]:
    tables, cur = [], []
    for line in text.split("\n"):
        if line.strip().startswith("|"):
            cur.append([c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]])
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    return [[r for r in t if not all(re.fullmatch(r":?-{3,}:?", c) or not c for c in r) or any(r)] for t in tables]


def _name_doc(name: str) -> int:
    return int(re.search(r"report_(\d)", name).group(1))


def quality(lib, fmt_files: dict[str, list[str]]) -> dict:
    from sqlalchemy import select

    from docket.core.db.models import Chunk, EvidenceUnit, EvidenceVersion
    from docket.infra.retrieval.hybrid import fts_search, hybrid_search

    sessions, engine = lib["sessions"], lib["engine"]
    with sessions() as s:
        units = s.execute(select(EvidenceUnit.evidence_version_id, EvidenceUnit.unit_index, EvidenceUnit.heading,
                                 EvidenceUnit.locator_json)
                          .order_by(EvidenceUnit.evidence_version_id, EvidenceUnit.unit_index)).all()
        chunks = s.execute(select(Chunk.id, Chunk.evidence_version_id, Chunk.ordinal, Chunk.text, Chunk.page_start,
                                  Chunk.heading).order_by(Chunk.evidence_version_id, Chunk.ordinal)).all()
    by_name = {n: v for n, v in lib["versions"].items()}
    vname = {v: n for n, v in by_name.items()}
    out: dict = {"per_file": {}, "n_chunks": len(chunks), "n_units": len(units)}

    # --- structure fidelity per file
    agg = {k: [0, 0] for k in ("heading_boundary", "heading_path", "table_body_cells", "table_header_cells",
                               "table_group_header", "tables_found", "stray_rows")}
    for name, vid in sorted(by_name.items()):
        i = _name_doc(name)
        truth = fx.truth(i)
        exp_paths = fx.paths(i)
        vunits = [u for u in units if u.evidence_version_id == vid]
        got = {u.heading: json.loads(u.locator_json or "{}").get("heading_path") for u in vunits}
        file_res = {"headings": [], "tables": []}
        for (text, level), path in zip(truth["headings"], exp_paths):
            norm = {" ".join((h or "").split()): p for h, p in got.items()}
            has = text in norm
            ok_path = has and norm[text] is not None and [" ".join(x.split()) for x in norm[text]] == path
            agg["heading_boundary"][0] += has
            agg["heading_boundary"][1] += 1
            agg["heading_path"][0] += ok_path
            agg["heading_path"][1] += 1
            file_res["headings"].append({"text": text, "unit": has, "path_ok": ok_path,
                                         "path": norm.get(text)})
        text_all = "\n".join(c.text for c in chunks if c.evidence_version_id == vid)
        grids = _pipe_tables(text_all)
        # table 1: find the grid with "Northern"; header row = rows before the first body row
        def find(label):
            for g in grids:
                if any(r and r[0] == label for r in g):
                    return g
            return None
        for label, body, header_leaf, group in (
            ("Northern", truth["t1_body"], truth["t1_header_leaf"], truth["t1_group"]),
            ("Acme Fasteners", truth["t2_body"], truth["t2_header"], None),
        ):
            g = find(label)
            agg["tables_found"][1] += 1
            if g is None:
                agg["table_body_cells"][1] += sum(len(r) for r in body)
                agg["table_header_cells"][1] += len(header_leaf)
                if group:
                    agg["table_group_header"][1] += 4
                continue
            agg["tables_found"][0] += 1
            body_rows = {r[0]: r for r in g if r and r[0] in {b[0] for b in body}}
            header_rows = [r for r in g[: g.index(next(r for r in g if r and r[0] == body[0][0]))]]
            for b in body:
                for c, v in enumerate(b):
                    agg["table_body_cells"][1] += 1
                    r = body_rows.get(b[0])
                    agg["table_body_cells"][0] += bool(r and len(r) > c and r[c] == v)
            for c, leaf in enumerate(header_leaf):
                agg["table_header_cells"][1] += 1
                col = " ".join(" ".join(h[c] if len(h) > c else "" for h in header_rows).split())
                agg["table_header_cells"][0] += leaf in col
            if group:
                for c in range(1, 5):
                    agg["table_group_header"][1] += 1
                    col = " ".join(h[c] if len(h) > c else "" for h in header_rows)
                    agg["table_group_header"][0] += group in col
            known = {b[0] for b in body}
            agg["stray_rows"][0] += sum(1 for r in g if r and r[0] and r[0] not in known
                                        and r[0] not in (header_leaf[0],) and not any(
                                            r[0] in " ".join(h) for h in header_rows))
            file_res["tables"].append({"label": label, "rows": len(g)})
        out["per_file"][name] = file_res
    out["fidelity"] = {k: {"hit": v[0], "of": v[1], "rate": round(v[0] / v[1], 4) if v[1] else None}
                       for k, v in agg.items() if k != "stray_rows"}
    out["fidelity"]["stray_table_rows"] = agg["stray_rows"][0]

    # --- fidelity split by format
    for fmt in ("pdf", "docx"):
        hb = [0, 0]; hp = [0, 0]
        for name, res in out["per_file"].items():
            if name.startswith(fmt + "_"):
                for h in res["headings"]:
                    hb[0] += h["unit"]; hb[1] += 1
                    hp[0] += h["path_ok"]; hp[1] += 1
        out["fidelity"][f"heading_boundary_{fmt}"] = {"hit": hb[0], "of": hb[1]}
        out["fidelity"][f"heading_path_{fmt}"] = {"hit": hp[0], "of": hp[1]}

    # --- locator completeness
    nunits = len(units)
    with_page = 0
    regs = [json.loads(u.locator_json or "{}").get("regions") or [] for u in units]
    pdf_units = [(u, r) for u, r in zip(units, regs) if vname[u.evidence_version_id].startswith("pdf_")]
    out["locators"] = {
        "units": nunits,
        "chunks_with_page": sum(1 for c in chunks if c.page_start is not None), "chunks": len(chunks),
        "pdf_units": len(pdf_units), "pdf_units_with_bbox": sum(1 for _, r in pdf_units if r),
        "pdf_units_with_table_bbox": sum(1 for _, r in pdf_units if any(x["kind"] == "table" for x in r)),
        "pdf_chunks": sum(1 for c in chunks if vname[c.evidence_version_id].startswith("pdf_")),
        "pdf_chunks_with_page": sum(1 for c in chunks if vname[c.evidence_version_id].startswith("pdf_")
                                    and c.page_start is not None),
    }

    # --- retrieval recall
    questions = []
    for i in range(len(fx.COMPANIES)):
        questions += fx.qa(i)
    ctext = {c.id: (c.text, vname[c.evidence_version_id]) for c in chunks}
    gw, table = lib["gateway"], lib["index"]._vector.table
    rec: dict = {}
    for fmt in ("pdf", "docx"):
        scope = [v for n, v in by_name.items() if n.startswith(fmt + "_")]
        for k in (1, 3, 5):
            for leg in ("fts", "hybrid"):
                hits = 0
                miss = []
                for q in questions:
                    if leg == "fts":
                        ids = fts_search(engine, q["q"], k, scope_version_ids=scope)
                    else:
                        ids = [r.chunk_id for r in hybrid_search(engine=engine, table=table, gateway=gw,
                                                                  query=q["q"], top_k=k, scope_version_ids=scope)]
                    ok = any(all(n in ctext[c][0] for n in q["needles"]) and f"report_{q['doc']}" in ctext[c][1]
                             for c in ids)
                    hits += ok
                    if not ok and k == 5:
                        miss.append(q["q"])
                rec[f"{fmt}_{leg}_top{k}"] = {"hit": hits, "of": len(questions), "missed": miss}
    out["recall"] = rec
    return out


def engine_check(lib) -> dict:
    """The table engine over each file's tables: the Q3 sum (when a Q3 column was read) and the supplier terms sum must
    equal ground truth. Same engine, same stored structure record, whichever way the chunks were cut."""
    from decimal import Decimal

    from docket.services.tables.engine import TableEngine
    from docket.services.tables.errors import Refusal

    eng = TableEngine(lib["sessions"], lib["store"])
    res = {}
    for name, vid in sorted(lib["versions"].items()):
        i = _name_doc(name)
        rec = eng.records([vid])[vid]
        entry = {"tables": len(rec["tables"])}
        want = {"Q3": fx.truth(i)["q3_total"], "Terms (days)": sum(int(r[1]) for r in fx.truth(i)["t2_body"])}
        for label, expected in want.items():
            tb = next((t for t in rec["tables"] if any(c["name"].endswith(label) for c in t["columns"])), None)
            if tb is None:
                entry[label] = "no such column read"
                continue
            col = next(c["name"] for c in tb["columns"] if c["name"].endswith(label))
            try:
                r = eng.execute({"table": tb["id"], "operation": "sum", "column": col}, [vid])
                entry[label] = {"value": str(Decimal(r.value)), "expected": expected, "verification": r.verification,
                                "operands": [o.original for o in r.operands], "evidence_chunks": len(r.evidence)}
            except Refusal as e:
                entry[label] = {"refused": e.code}
        res[name] = entry
    return res


def chunk_digest(lib) -> list:
    from sqlalchemy import select
    from docket.core.db.models import Chunk
    with lib["sessions"]() as s:
        return sorted(((c.id, c.text, c.page_start or 0, c.page_end or 0) for c in s.execute(select(Chunk)).scalars()))


def structure_signature(lib) -> list:
    """Structure record without ids (ids carry the random evidence-version id): tables, rows, sections in order."""
    from docket.services.tables.engine import TableEngine
    eng = TableEngine(lib["sessions"], lib["store"])
    out = []
    for name, vid in sorted(lib["versions"].items()):
        rec = eng.records([vid])[vid]
        out.append((name, [([c["name"] for c in t["columns"]], [[c.get("joined_value", c["value"]) for c in r["cells"]] for r in t["rows"]]) for t in rec["tables"]],
                    [s["label"] for s in rec["sections"]]))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", required=True)
    ap.add_argument("--path", choices=["old", "new"], required=True)
    ap.add_argument("--mode", choices=["quality", "perf"], required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--repeats", type=int, default=5)
    a = ap.parse_args()
    native = a.path == "new"
    root = Path(a.fixtures)
    files = sorted((root / "pdf").glob("*.pdf")) + sorted((root / "docx").glob("*.docx"))
    result: dict = {"path": a.path, "mode": a.mode, "files": [f.name for f in files]}
    work = Path(tempfile.mkdtemp(prefix="docling-harness-"))
    if a.mode == "quality":
        lib = build_library(work / "a", files, native)
        result["timing_first_run"] = lib["timing"]
        result["quality"] = quality(lib, {})
        result["engine"] = engine_check(lib)
        lib2 = build_library(work / "b", files, native)
        # same bytes, same recipe: chunk text, page spans and structure ids must repeat
        def strip(d): return sorted((t, p, q) for _, t, p, q in d)
        result["deterministic"] = {
            "chunk_text_pages_equal": strip(chunk_digest(lib)) == strip(chunk_digest(lib2)),
            "structure_rows_equal": structure_signature(lib) == structure_signature(lib2),
        }
        result["structure_signature"] = structure_signature(lib)
    else:
        runs = []
        build_library(work / "warm", files[:1], native)  # warm: model load, imports
        for n in range(a.repeats):
            lib = build_library(work / f"r{n}", files, native)
            runs.append(lib["timing"])
        result["runs"] = runs
        for key in ("total_s", "parse_s", "chunk_s"):
            result[f"median_{key}"] = round(statistics.median(r[key] for r in runs), 4)
    result["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    Path(a.out).write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps({k: v for k, v in result.items() if k in ("peak_rss_mb", "median_total_s", "median_chunk_s", "deterministic")}))


if __name__ == "__main__":
    main()
