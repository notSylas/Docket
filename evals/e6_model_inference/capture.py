"""E6: capture the exact answer-generation and table-plan model inputs the unified pipeline builds, once.

Usage: DOCKET_DATA_DIR=WORK/lib python capture.py WORK     (WORK/lib must be a scratch library, never a real one)
Writes WORK/captured.json: per question the system prompt, prompt, options, think flag and the pipeline's own
answer (baseline model). The same inputs are then replayed to each candidate model by replay.py, so retrieval is held
fixed. Raw captures hold document text and answers and stay outside Git."""
import json
import os
import sys
import time
from pathlib import Path

from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.interfaces.cli.context import AppContext
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.knowledge.sources.documents import document_id_for

HERE = Path(__file__).parent
E5 = HERE.parent / "e5_unified_smoke" / "spec.json"


def main(root: Path) -> None:
    assert Path(os.environ["DOCKET_DATA_DIR"]) == root / "lib", "DOCKET_DATA_DIR must be WORK/lib"
    ctx = AppContext()
    spec = json.loads(E5.read_text())
    mine = json.loads((HERE / "spec.json").read_text())
    questions = {q["id"]: q for q in spec["questions"] + mine["extra_questions"]}
    with ctx.session_factory() as session:
        versions = {v.file_path.rsplit("/", 1)[-1]: v for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    calls: list[dict] = []
    real = ctx.gateway.generate

    def spy(*, system, prompt, **opts):
        started = time.time()
        out = real(system=system, prompt=prompt, **opts)
        calls.append({"system": system, "prompt": prompt, "opts": opts, "seconds": round(time.time() - started, 2), "out": out})
        return out

    ctx.gateway.generate = spy
    svc = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver,
                       settings=Settings(unified_engine_enabled=True), manifest_guard=ctx.index_manifest_guard)
    out = {}
    for qid in dict.fromkeys(mine["generation_questions"] + mine["plan_questions"]):
        q = questions[qid]
        scope = None
        if q["scope"]:
            v = versions[q["scope"]]
            scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        calls.clear()
        started = time.time()
        r = svc.ask(q["question"], scope=scope)
        out[qid] = {"question": q["question"], "reference": q["reference"], "kind": q["kind"],
                    "scope": q["scope"], "route": (r.unified or {}).get("route"), "executed": (r.unified or {}).get("executed"),
                    "answer": r.answer, "abstained": r.abstained, "seconds": round(time.time() - started, 2),
                    "citations": [c.citation_label for c in r.citations], "calls": [dict(c) for c in calls]}
        print(qid, out[qid]["route"], out[qid]["executed"], len(calls), [len(c["prompt"]) for c in calls], flush=True)
    (root / "captured.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
