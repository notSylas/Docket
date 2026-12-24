"""Q2 offline plan replay (ZERO model calls, scratch copy of a library only).

Feeds the planner output RECORDED in a regression trace back through the table path (validation and execution), with the
production settings of that run, optionally with extra settings overrides, and reports what the deterministic stages do.
  PY -I replay_plans.py LIB_COPY RAW_DIR OUT.json [--ids A,B] [--set name=value ...]
LIB_COPY must be a scratch copy of the run's data dir. Nothing here reads an answer key.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class Canned:
    def __init__(self, raw: str):
        self.raw = raw

    def generate(self, **kw):  # the recorded planner reply; no model is contacted
        return self.raw


def settings_for(lib: Path, overrides: dict[str, str]):
    cfg = json.loads((REPO / "config" / "kernel-settings.json").read_text())
    for k, v in cfg.items():
        os.environ["DOCKET_" + k.upper()] = (json.dumps(v) if isinstance(v, (dict, list)) else str(v).lower() if isinstance(v, bool) else str(v))
    os.environ["DOCKET_DATA_DIR"] = str(lib)
    for k, v in overrides.items():
        os.environ["DOCKET_" + k.upper()] = v
    from docket.core.config import Settings
    return Settings()


def replay_one(st, session_factory, trace: dict, question: str, flags: dict | None = None):
    from docket.knowledge.evidence.store import ContentAddressedStore
    from docket.intelligence.tables.engine import TableEngine
    from docket.intelligence.tables.query import TableQuery

    plan_raw = ((trace.get("plan") or {}).get("proposed_raw")) or ""
    scope = list((trace.get("authorized_scope") or {}).get("version_ids") or [])
    named = [v for grp in ((trace.get("bindings") or {}).get("documents_resolved") or []) for v in grp]
    chunks = [c["chunk_id"] for c in ((trace.get("retrieval") or {}).get("fused") or []) if c.get("chunk_id")]
    eng = TableEngine(session_factory, ContentAddressedStore(st.evidence_store_path), max_pages=st.parse_max_pages, row_context=True,
                      unit_provenance=st.table_unit_provenance, unit_suffixes=st.table_unit_suffixes,
                      temporal_normalization=st.temporal_normalization_enabled)
    kw = dict(model=st.table_query_model, num_predict=st.table_query_num_predict, max_tables=st.table_query_max_tables,
              wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
              expose_repeats=st.planner_repeated_labels, single_word_heading=st.heading_single_word_grounding,
              typed_schema=st.planner_typed_schema, source_grounding=st.planner_source_grounding, alternatives=st.table_alternatives,
              recovery=st.table_recovery, combine=st.table_combine, source_bound=st.table_source_bound,
              period_binding=st.table_period_binding, temporal_normalization=st.temporal_normalization_enabled,
              physical_units=st.physical_units_enabled, semantic_recovery=st.semantic_recovery_enabled,
              validator_retry=st.table_validator_retry)
    kw.update(flags or {})
    tq = TableQuery(eng, Canned(plan_raw), **kw)
    return tq.run(question, scope or named, chunks, named, [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib"); ap.add_argument("raw"); ap.add_argument("out")
    ap.add_argument("--src", default=str(REPO / "agent" / "python" / "src")); ap.add_argument("--ids", default=""); ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args()
    sys.path.insert(0, a.src)
    st = settings_for(Path(a.lib).resolve(), {"table_recovery": "true", **dict(x.split("=", 1) for x in a.set)})  # the final-5 run ran with table_recovery on (config_printout)
    from docket.core.db.engine import get_session_factory, get_engine
    sf = get_session_factory(get_engine(st.sqlite_path))
    ids = set(filter(None, a.ids.split(",")))
    out = []
    for p in sorted(Path(a.raw).glob("*.json")):
        d = json.loads(p.read_text())
        cid = d["meta"]["id"]
        if ids and cid not in ids:
            continue
        resp = (d["out"].get("response") or {})
        trace = resp.get("diagnostic_trace") or {}
        if not (trace.get("plan") or {}).get("proposed_raw"):
            continue
        q = d["out"].get("question") or ""
        o = replay_one(st, sf, trace, q)
        rec = o.record or {}
        out.append({"id": cid, "recorded_refusal": (trace.get("plan") or {}).get("refusal"), "status": o.status, "outcome": rec.get("outcome"),
                    "refusal": rec.get("refusal"), "answer": (o.answer or "")[:600]})
        print(cid, o.status, (rec.get("refusal") or {}).get("code"), flush=True)
    Path(a.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
