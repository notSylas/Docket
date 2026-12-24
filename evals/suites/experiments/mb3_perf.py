"""M-B3: cost of explicit file-name resolution at 300 / 5,000 / 20,000 documents (CPU only, synthetic names, scratch
SQLite; no model, no embedding, no real library).

N eligible versions plus N ineligible (superseded / revoked) versions, like the M-B2 numbers (300+300, 5,000+5,000,
20,000+20,000). For each size, per question type, it reports the p50/p95 of the whole per-question resolution path
(`load_eligible_files` + `QueryService._classify_named_sources`) and the SQL statements it issues.

    python mb3_perf.py --backend /path/to/backend [--sizes 300 5000 20000] [--rounds 15]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path


def nm(i: int) -> str:
    return f"Company{i % 997}_{2000 + i % 25}_{i}-EX-{i % 40}-{['SUPPLY', 'LICENSE', 'SERVICES', 'LEASE'][i % 4]} AGREEMENT.txt"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", required=True)
    ap.add_argument("--sizes", type=int, nargs="+", default=[300, 5000, 20000])
    ap.add_argument("--rounds", type=int, default=15)
    a = ap.parse_args()
    backend = Path(a.backend).resolve()
    work = Path(tempfile.mkdtemp(prefix="mb3-perf-"))
    os.environ["DOCKET_DATA_DIR"] = str(work / "data")
    sys.path[:0] = [str(backend / "src")]
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import event, text

    from docket.core.db.engine import get_engine
    from docket.intelligence.query import service as service_module
    from docket.intelligence.query.service import QueryService
    from docket.intelligence.query.signals import QuerySignals, load_eligible_files

    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "src" / "docket" / "core" / "db" / "migrations"))
    out = {}
    for n in a.sizes:
        sqlite = work / f"d{n}.sqlite3"
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite}")
        command.upgrade(cfg, "head")
        engine = get_engine(sqlite)
        now = datetime(2026, 1, 1)
        with engine.begin() as c:
            c.execute(text("INSERT INTO workspaces (id,name,created_at) VALUES ('w','w',:n)"), {"n": now})
            c.execute(text("INSERT INTO authorized_sources (id,workspace_id,scope_path,created_at) VALUES ('a','w','/x',:n)"), {"n": now})
            srcs, vers = [], []
            for i in range(2 * n):
                active = i < n
                sid, vid = f"s{i}", f"v{i}"
                name = "/lib/" + nm(i)
                srcs.append({"id": sid, "p": name, "st": "ACTIVE" if active else "REVOKED", "n": now})
                vers.append({"id": vid, "s": sid, "p": name, "st": "READY", "n": now})
            c.execute(text("INSERT INTO sources (id,workspace_id,authorized_source_id,source_type,path,status,created_at,updated_at) "
                           "VALUES (:id,'w','a','FOLDER',:p,:st,:n,:n)"), srcs)
            c.execute(text("INSERT INTO evidence_versions (id,source_id,content_hash,byte_size,observed_at,parser_name,parser_version,file_path,status) "
                           "VALUES (:id,:s,:id,1,:n,'p','1',:p,:st)"), vers)
        svc = QueryService.__new__(QueryService)
        svc._engine = engine
        eligible_name, other_name, gone_name = nm(3), nm(2), nm(n)        # i < n is ACTIVE, i >= n is REVOKED
        questions = {
            "plain (no quote / noun / extension)": "What is the governing law of the services contracts?",
            "one quoted available file": f'In "{eligible_name}" what is the governing law?',
            "two quoted available files": f'Compare "{eligible_name}" with "{other_name}".',
            "available + unavailable file": f'Compare "{eligible_name}" with "{gone_name}".',
            "noun but no name ('the document')": "Which document covers termination for the supply contracts?",
        }
        counts = {"n": 0}

        def count(conn, cursor, statement, parameters, context, executemany):
            counts["n"] += 1

        event.listen(engine, "before_cursor_execute", count)
        res = {}
        for label, q in questions.items():
            lat, load_t = [], []
            counts["n"] = 0
            for _ in range(a.rounds):
                t0 = time.perf_counter()
                files = load_eligible_files(engine)            # pre-existing per-question cost (scope uses it too)
                t1 = time.perf_counter()
                sig = svc._classify_named_sources(QuerySignals(), files, q, None)
                t2 = time.perf_counter()
                load_t.append(t1 - t0)
                lat.append(t2 - t1)
            lat.sort()
            res[label] = {"load_eligible_files_p50_ms": round(1000 * statistics.median(load_t), 1),
                          "added_p50_ms": round(1000 * statistics.median(lat), 1), "added_p95_ms": round(1000 * lat[int(0.95 * (len(lat) - 1))], 1),
                          "sql_per_question_total": counts["n"] // a.rounds,
                          "scope": len(sig.scope_version_ids), "gap": sig.named_gap, "groups": len(sig.named_groups)}
        event.remove(engine, "before_cursor_execute", count)
        out[n] = res
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
