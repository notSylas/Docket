"""M-B4: answer-completeness overhead and before/after record. CPU only, scratch directories only, fake generation.

Runs fixed multi-file and single-file questions through the real `QueryService` (fast path, and a scripted agent) and
prints, per question: p50/p95 wall time over --rounds, SQL statements per question, the abstention outcome, and which
files the model's evidence block contained. Run once per code tree and compare:

    git archive 51e05c2 | tar -x -C "$SCRATCH/base"                      # the tree before M-B4
    python mb4_overhead.py --backend "$SCRATCH/base/backend" --tests <repo>/backend/tests/unit > base.json
    python mb4_overhead.py --backend <repo>/backend --tests <repo>/backend/tests/unit > head.json

No private library is touched. The synthetic library is `_doc_identity_library.py` (backend tests)."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

A = "TAMARIND_07_01_2016-EX-6-SERVICES AGREEMENT.txt"
B = "VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt"
C = "YARROW_07_03_2016-EX-8-SERVICES AGREEMENT.txt"
REVOKED = "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt"
FILES = {"TAMARIND": "ev_s1", "VETCH": "ev_s2", "YARROW": "ev_s3"}


def q2(*n):
    return "Compare " + " with ".join(f'"{x}"' for x in n) + " on termination."


QUESTIONS = [
    ("single", f'In "{A}" what is the governing law?', "fast"),
    ("plain", "What is the governing law of the services contracts?", "fast"),
    ("two", q2(A, B), "fast"),
    ("three", q2(A, B, C), "fast"),
    ("two+revoked", q2(A, REVOKED), "fast"),
    ("two (agent reads nothing)", q2(A, B), "agent"),
]


class NoReadAgent:
    def invoke(self, state, config=None):
        from langchain_core.messages import AIMessage

        return {"messages": [AIMessage(content="agent answer")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", required=True)
    ap.add_argument("--tests", required=True)
    ap.add_argument("--rounds", type=int, default=15)
    a = ap.parse_args()
    backend = Path(a.backend).resolve()
    work = Path(tempfile.mkdtemp(prefix="mb4-overhead-"))
    os.environ["DOCKET_DATA_DIR"] = str(work / "data")
    os.environ.setdefault("DOCKET_EMBED_TOKENIZER", "heuristic")
    sys.path[:0] = [str(backend / "src"), str(Path(a.tests).resolve())]

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import event

    from docket.core.config import Settings
    from docket.core.db.engine import get_engine, get_session_factory
    from docket.inference.providers.gateway import FakeInferenceGateway
    from docket.documents.parsing import tokens
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.intelligence.query.classifier import QueryMode
    from docket.intelligence.query.service import QueryService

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

    from _doc_identity_library import build_library

    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(engine, work, gw)
    n_sql = [0]

    @event.listens_for(engine, "before_cursor_execute")
    def _count(*_a, **_k):
        n_sql[0] += 1

    def svc(agent=None):
        return QueryService(engine=engine, table=table, gateway=gw, resolver=EvidenceResolver(get_session_factory(engine)),
                            top_k=8, settings=Settings(), agent=agent)

    out = []
    for label, q, mode in QUESTIONS:
        s = svc(NoReadAgent() if mode == "agent" else None)
        m = QueryMode.AGENT if mode == "agent" else QueryMode.FAST
        times, sqls = [], []
        r = None
        for _ in range(a.rounds):
            gw.generate_calls.clear()
            n_sql[0] = 0
            t0 = time.perf_counter()
            r = s.ask(q, mode=m)
            times.append((time.perf_counter() - t0) * 1000)
            sqls.append(n_sql[0])
        ctx = gw.generate_calls[-1]["prompt"].split("\n\nQuestion:")[0] if gw.generate_calls else ""
        times.sort()
        out.append({
            "label": label, "mode": mode,
            "p50_ms": round(statistics.median(times), 1), "p95_ms": round(times[min(len(times) - 1, int(len(times) * 0.95))], 1),
            "sql": sqls[-1], "abstained": r.abstained, "reason": r.abstention_reason,
            "answer_prefix": r.answer[:48], "model_called": bool(gw.generate_calls),
            "files_in_evidence": sorted(k for k in FILES if k in ctx),
        })
    print(json.dumps({"results": out}, indent=1))


if __name__ == "__main__":
    main()
