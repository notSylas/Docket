"""M-B1b: flag-off compatibility check. Runs one fixed set of questions through the real `QueryService` FAST path
(real FTS5 + LanceDB over a scratch synthetic library, fake generation model) and prints a canonical JSON record of
everything observable: every `hybrid_search` call (query, scope, top_k), the prompt handed to the model, and the
result fields. Run it once per code tree and diff the outputs:

    # baseline tree (any commit that predates M-B1), exported next to the repo
    git archive b75eb07 backend/src backend/alembic.ini | tar -x -C "$SCRATCH/base"
    python mb1b_flagoff_compare.py --backend "$SCRATCH/base/backend" --tests <repo>/backend/tests/unit > base.json
    python mb1b_flagoff_compare.py --backend <repo>/backend --tests <repo>/backend/tests/unit > head_off.json
    diff base.json head_off.json                                     # must be empty

    # same tree with the flag explicitly on (differs only on inference questions)
    python mb1b_flagoff_compare.py --backend <repo>/backend --tests <repo>/backend/tests/unit --flag on > head_on.json

Only scratch directories are used (a temporary data directory); no private library is touched."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

QUESTIONS = [
    "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?",
    "What does the Services Agreement say about termination?",
    "What notice is needed to terminate the agreement dated July 2, 2016?",
    'What does "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt" say about termination?',
    'What is the governing law in "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt"?',
    'Summarise "ROWAN_01_01_2011-EX-10-DISTRIBUTION AGREEMENT.txt".',
    "Under the contract file ASHWORTH_05_01_2018-(D)-PROMOTION AGREEMENT AND NANTZ COMMUNICATIONS, INC..txt who are the parties?",
    "Which license agreement dated January 2, 2013 with Garnet Media Ltd. has a governing law clause?",
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", required=True, help="backend directory (contains src/ and alembic.ini)")
    ap.add_argument("--tests", required=True, help="backend/tests/unit directory holding _doc_identity_library.py")
    ap.add_argument("--flag", default=None, help="value for DOCKET_DOC_IDENTITY_ROUTING (default: unset)")
    a = ap.parse_args()
    backend = Path(a.backend).resolve()
    work = Path(tempfile.mkdtemp(prefix="mb1b-compare-"))
    os.environ["DOCKET_DATA_DIR"] = str(work / "data")
    os.environ.setdefault("DOCKET_EMBED_TOKENIZER", "heuristic")
    if a.flag is not None:
        os.environ["DOCKET_DOC_IDENTITY_ROUTING"] = a.flag
    sys.path[:0] = [str(backend / "src"), str(Path(a.tests).resolve())]

    from alembic import command
    from alembic.config import Config

    from docket.core.config import Settings
    from docket.core.db.engine import get_engine, get_session_factory
    from docket.inference.providers.gateway import FakeInferenceGateway
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.documents.parsing import tokens
    from docket.intelligence.query import service as service_module
    from docket.intelligence.query.classifier import QueryMode
    from docket.intelligence.query.service import QueryService

    class Words:                                                   # offline token counter, as the unit conftest does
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

    from _doc_identity_library import Spy, build_library

    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(engine, work, gw)

    class MP:                                                      # minimal monkeypatch for Spy
        @staticmethod
        def setattr(obj, name, value):
            setattr(obj, name, value)

    spy = Spy(MP)
    settings = Settings()
    svc = QueryService(engine=engine, table=table, gateway=gw, resolver=EvidenceResolver(get_session_factory(engine)),
                       top_k=8, settings=settings)
    out = []
    for q in QUESTIONS:
        spy.calls.clear()
        gw.generate_calls.clear()
        r = svc.ask(q, mode=QueryMode.FAST)
        out.append({
            "q": q,
            "searches": [{"query": c["query"], "scope": c.get("scope_version_ids"), "top_k": c.get("top_k"),
                          "extra": sorted(k for k in c if k not in ("engine", "table", "gateway", "query", "top_k",
                                                                    "scope_version_ids"))} for c in spy.calls],
            "prompt": gw.generate_calls[-1]["prompt"] if gw.generate_calls else None,
            "answer": r.answer, "abstained": r.abstained, "abstention_reason": r.abstention_reason,
            "citations": [(c.chunk_id, c.source_display_name) for c in r.citations],
            "warnings": r.validation_warnings, "scoped_to": r.scoped_to, "doc_layer": r.doc_layer,
            "dropped": r.dropped_chunk_ids,
        })
    print(json.dumps({"flag": os.environ.get("DOCKET_DOC_IDENTITY_ROUTING"), "results": out}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
