"""M-B1b: routing overhead through the real QueryService FAST path on the synthetic scratch library (CPU only, fake
embeddings and fake generation). One process per run; the flag is fixed per process. Reports the originally specified
resource metric (growth of the process peak RSS, `VmHWM`, over the query phase) and per-question latency.

    for i in 1 2 3; do for f in off on; do python mb1b_overhead.py --backend B --tests T --flag $f; done; done

The library is small (about 14 documents), so this isolates the fixed cost of the routing code and index build, not
its scaling; library-scale numbers (300 documents) are in mb1_report.md section 9."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path


def vmhwm_mb() -> float:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) / 1024
    return float("nan")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", required=True)
    ap.add_argument("--tests", required=True)
    ap.add_argument("--flag", default="off")
    ap.add_argument("--rounds", type=int, default=40)
    a = ap.parse_args()
    backend = Path(a.backend).resolve()
    work = Path(tempfile.mkdtemp(prefix="mb1b-overhead-"))
    os.environ["DOCKET_DATA_DIR"] = str(work / "data")
    os.environ["DOCKET_EMBED_TOKENIZER"] = "heuristic"
    os.environ["DOCKET_DOC_IDENTITY_ROUTING"] = a.flag
    sys.path[:0] = [str(backend / "src"), str(Path(a.tests).resolve())]
    from alembic import command
    from alembic.config import Config
    from mb1b_flagoff_compare import QUESTIONS  # same question set

    from docket.core.config import Settings
    from docket.core.db.engine import get_engine, get_session_factory
    from docket.inference.providers.gateway import FakeInferenceGateway
    from docket.documents.parsing import tokens
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.intelligence.query.classifier import QueryMode
    from docket.intelligence.query.service import QueryService
    from _doc_identity_library import build_library

    class Words:
        name = "test:words"

        def count(self, t: str) -> int:
            return len(t.split())

    tokens.load_token_counter = lambda model: Words()
    tokens.get_token_counter.cache_clear()
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "src" / "docket" / "core" / "db" / "migrations"))
    sqlite = work / "docket.sqlite3"
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite}")
    command.upgrade(cfg, "head")
    engine = get_engine(sqlite)
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(engine, work, gw)
    svc = QueryService(engine=engine, table=table, gateway=gw, resolver=EvidenceResolver(get_session_factory(engine)),
                       top_k=8, settings=Settings())
    svc.ask(QUESTIONS[1], mode=QueryMode.FAST)                    # warm-up (opens tables, first identity index build)
    before = vmhwm_mb()
    lat = []
    for _ in range(a.rounds):
        for q in QUESTIONS:
            t = time.perf_counter()
            svc.ask(q, mode=QueryMode.FAST)
            lat.append(time.perf_counter() - t)
    after = vmhwm_mb()
    lat.sort()
    print(json.dumps({"flag": a.flag, "n": len(lat), "rss_before_mb": round(before, 1), "rss_after_mb": round(after, 1),
                      "peak_rss_growth_mb": round(after - before, 1), "p50_ms": round(1000 * statistics.median(lat), 2),
                      "p95_ms": round(1000 * lat[int(0.95 * (len(lat) - 1))], 2)}))


if __name__ == "__main__":
    main()
