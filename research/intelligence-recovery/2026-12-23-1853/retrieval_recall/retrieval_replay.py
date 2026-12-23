"""WP-1 retrieval replay: retrieval-only, NO generation.

Replays the production query path (`QueryService.ask`, the same settings the qualification run recorded, the same
authorized document scope) against a read-only COPY of the qualification library, with a gateway whose `generate`
returns nothing (embeddings are real Ollama embeddings; they are not generations and the ledger guard does not count
them).  The opt-in diagnostic trace (`docket.services.query.diag_trace`) captures what retrieval and selection did;
this script scores it against the answer key's supporting evidence.

    python retrieval_replay.py --lib <scratch copy of runs/<run>/data> --out <dir>

The qualification cases are DEVELOPMENT cases from here on; figures produced here are development figures.
Question text and expected answers are not written to the output: only ids, categories, chunk ids and counts.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import sys
from pathlib import Path

QUAL = Path(os.environ.get("QUAL_DIR", "/home/pc/Desktop/Rajdeep_Dev/qualification-withheld-2026-12-23-1726"))
RUN = QUAL / "runs" / "20261223-180907"


def _norm(text: str) -> str:
    text = text.casefold().replace("*", " ").replace("\u2013", "-")
    return re.sub(r"\s+", " ", text).strip()


def _has_token(text: str, token: str) -> bool:
    token = _norm(token)
    if not token:
        return False
    return re.search(r"(?<![\w.,])" + re.escape(token) + r"(?![\w]|[.,]\d)", text) is not None


def configure_env(lib: Path) -> None:
    cfg = json.load(open(RUN / "config.json"))
    for item in cfg["settings"]:
        value = item["value"]
        if item["source"] == "environment" and item["name"] != "data_dir" and "<redacted>" not in str(value):
            os.environ[item["env"]] = "1" if value is True else "0" if value is False else str(value)
    os.environ["DOCKET_DATA_DIR"] = str(lib)
    # Any accidental generation is refused (cap 0) and would be logged to a scratch file, never the project ledger.
    os.environ["ALPHA_GEN_LOG"] = str(lib.parent / "replay_gen_guard.jsonl")
    os.environ["ALPHA_GEN_CAP"] = "0"
    for var in ("DOCKET_DIAG_TRACE", "DOCKET_DIAG_EXCERPTS"):
        os.environ.pop(var, None)


class RetrievalOnlyGateway:
    """Real embeddings, no generation: `generate` returns an empty string and is counted locally."""

    def __init__(self, real):
        self._real = real
        self.generate_calls = 0
        self.embed_calls = 0

    def generate(self, **kw):
        self.generate_calls += 1
        return ""

    def generate_stream(self, **kw):
        self.generate_calls += 1
        return iter(())

    def embed(self, text):
        self.embed_calls += 1
        return self._real.embed(text)

    def embed_batch(self, texts):
        self.embed_calls += len(texts)
        return self._real.embed_batch(texts)

    def __getattr__(self, name):
        return getattr(self._real, name)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    lib, out = Path(args.lib).resolve(), Path(args.out)
    configure_env(lib)

    from sqlalchemy import text

    from docket.core.db.engine import get_session_factory
    from docket.infra.evidence.store import ContentAddressedStore
    from docket.interfaces.cli.context import AppContext
    from docket.services.query.scope import QueryScope
    from docket.services.query.signals import load_eligible_versions
    from docket.services.query.service import QueryService
    from docket.services.tables.engine import TableEngine

    ctx = AppContext()
    gateway = RetrievalOnlyGateway(ctx.gateway)
    ctx.__dict__["gateway"] = gateway
    table = ctx.vector_writer.table
    service = QueryService(engine=ctx.engine, table=table, gateway=gateway, resolver=ctx.resolver, settings=ctx.settings,
                           page_table=ctx.page_table_for_query, manifest_guard=ctx.index_manifest_guard)
    top_k = service._top_k

    key = json.load(open(QUAL / "key" / "answers.json"))
    questions = {q["id"]: q for q in map(json.loads, open(QUAL / "key" / "questions.jsonl"))}
    graded = {g["id"]: g for g in map(json.loads, open(RUN / "graded.jsonl"))}

    # catalogue: chunks per document name, chunk -> (version, doc name), chunk -> table id
    versions = {v.version_id: Path(v.path).name for v in load_eligible_versions(ctx.engine)}
    name_to_version = {n: v for v, n in versions.items()}
    chunks: dict[str, dict] = {}
    with ctx.engine.connect() as c:
        for cid, vid, body in c.execute(text("SELECT id, evidence_version_id, text FROM chunks")):
            if vid in versions:
                chunks[cid] = {"version": vid, "doc": versions[vid], "norm": _norm(body)}
    by_doc: dict[str, list[str]] = collections.defaultdict(list)
    for cid, info in chunks.items():
        by_doc[info["doc"]].append(cid)
    engine_tables = TableEngine(get_session_factory(ctx.engine), ContentAddressedStore(ctx.settings.evidence_store_path))
    chunk_table: dict[str, str] = {}
    for rec in engine_tables.records(list(versions)).values():
        for t in rec["tables"]:
            for row in t["rows"]:
                for cid in row.get("passages") or []:
                    chunk_table.setdefault(cid, t["id"])
            for cid in t.get("header_passages") or []:
                chunk_table.setdefault(cid, t["id"])

    def operand_chunks(op: dict) -> list[str]:
        doc, loc = op["doc"], op["location"]
        cands = by_doc.get(doc, [])
        row = re.search(r"row '([^']*)'", loc)
        value = str(op.get("as_printed") or op.get("value") or "")
        if row:
            label = _norm(row.group(1))
            forms = {value, value.replace(",", "")}
            hit = [c for c in cands if label in chunks[c]["norm"] and any(_has_token(chunks[c]["norm"], f) for f in forms)]
            if hit:
                return hit
            # Cell-per-chunk CSVs store the row label and the figure in different chunks: locate both parts.
            parts = [c for c in cands if chunks[c]["norm"] == label or chunks[c]["norm"] in {_norm(f) for f in forms}]
            return parts
        sent = re.search(r"sentence: (.*)$", loc)
        if sent:
            s = _norm(sent.group(1)).rstrip(".")
            hit = [c for c in cands if s in chunks[c]["norm"]]
            if hit:
                return hit
            return [c for c in cands if _has_token(chunks[c]["norm"], value) and s[:30] in chunks[c]["norm"]]
        return []

    wanted = [qid for qid in key if key[qid]["class_"] != "control"] if not args.only else args.only.split(",")
    controls = [qid for qid in key if key[qid]["class_"] == "control"]
    rows, traces = [], {}
    for qid in [*wanted, *(controls if not args.only else [])]:
        meta = questions[qid]
        raw = json.load(open(RUN / "raw" / f"{qid}.json"))["out"]
        asked, basis = meta["text"], "literal question"
        if raw["kind"] == "turn":  # the kernel resolved the follow-up into a standalone question before documents.ask
            try:
                asked, basis = raw["response"]["turn"]["action"]["args"]["question"]["value"], "kernel-resolved question (recorded)"
            except (KeyError, TypeError):
                asked, basis = None, "no documents.ask was issued by the kernel for this turn"
        doc_ids = raw.get("document_ids") or []
        entry: dict = {"id": qid, "category": meta["category"], "class": meta["class"], "kind": raw["kind"], "question_basis": basis,
                       "grade": graded.get(qid, {}).get("grade"), "status": graded.get(qid, {}).get("status"),
                       "authorized_docs": meta["authorized"]}
        if asked is None or not doc_ids:
            entry["replayable"] = False
            rows.append(entry)
            continue
        entry["replayable"] = True
        before = gateway.generate_calls
        # The agent path chooses its own searches with the model, so it cannot be replayed without generation; the
        # classifier's choice is recorded and the FAST retrieval (the evidence the agent starts from) is replayed.
        entry["classified_mode"] = service._classifier.classify(asked).value
        from docket.services.query.classifier import QueryMode
        result = service.ask(asked, mode=QueryMode.FAST, scope=QueryScope.for_documents(doc_ids), diagnostics=True)
        trace = result.diagnostic_trace
        entry["generate_calls_stubbed"] = gateway.generate_calls - before
        stages = collections.defaultdict(list)
        for f in trace["retrieval"]["fused"]:
            stages[f["stage"]].append(f["chunk_id"])
        selected = [x["chunk_id"] for x in trace["evidence_selected"] if x["stage"] == "prompt"]
        offered = [t["table_id"] for t in trace["candidate_tables"] if t["stage"] == "table_engine"]
        entry.update({
            "top_k": top_k, "retrieved_search": stages.get("search", []), "retrieved_table_search": stages.get("table_search", []),
            "selected_for_prompt": selected, "tables_offered": offered, "route": (trace["bindings"] or {}).get("route"),
            "withheld_unauthorized": trace["withheld_unauthorized_count"], "stub_decision": trace["decision"].get("answer_outcome"),
            "truncated": trace["truncated"],
        })
        authorized_versions = {name_to_version[n] for n in meta["authorized"] if n in name_to_version}
        outside = sorted({f["version_id"] for f in trace["retrieval"]["fused"] if f["version_id"] not in authorized_versions})
        entry["retrieved_outside_authorized_scope"] = len(outside)
        # ---- scoring against the key (answerable questions only)
        k = key[qid]
        if meta["class"] != "control":
            required_docs = k["supporting_documents"]
            ops = [(o, operand_chunks(o)) for o in k["required_operands"]]
            located = [(o, c) for o, c in ops if c]
            entry["required_docs"] = required_docs
            entry["operands_total"] = len(ops)
            entry["operands_located_in_library"] = len(located)
            req_chunks = sorted({c for _, cs in located for c in cs})
            entry["required_chunks"] = req_chunks
            req_tables = sorted({chunk_table[c] for c in req_chunks if c in chunk_table})
            entry["required_tables"] = req_tables

            def covered(operand_hits, pool):
                return sum(1 for _, cs in operand_hits if set(cs) & set(pool))

            pool_search = stages.get("search", [])
            pool_any = list({*pool_search, *stages.get("table_search", [])})
            # the retrieval a question actually ran on: the text search, or (table route that did not fall back) the table search
            primary = pool_search or stages.get("table_search", [])
            entry["primary_retrieval_stage"] = "search" if pool_search else ("table_search" if primary else "none")
            for label, pool in (("search_topk", pool_search), ("search_or_table_topk", pool_any), ("prompt", selected)):
                entry[f"operand_hits_{label}"] = covered(located, pool)
                entry[f"all_operands_{label}"] = bool(located) and covered(located, pool) == len(located)
            ranks = [primary.index(c) + 1 for c in req_chunks if c in primary]
            entry["best_required_rank"] = min(ranks) if ranks else None
            retrieved_docs = {chunks[c]["doc"] for c in primary if c in chunks}
            entry["doc_recall_scoped"] = sum(1 for d in required_docs if d in retrieved_docs) / max(len(required_docs), 1)
            entry["retrieved_n"] = len(primary)
            entry["precision_doc"] = (sum(1 for c in primary if chunks[c]["doc"] in required_docs) / len(primary)) if primary else None
            entry["precision_chunk"] = (sum(1 for c in primary if c in req_chunks) / len(primary)) if primary else None
            distractor_docs = [d for d in meta["authorized"] if d not in required_docs]
            entry["distractor_docs_in_scope"] = distractor_docs
            entry["distractor_chunks_retrieved"] = sum(1 for c in primary if chunks[c]["doc"] in distractor_docs)
            entry["distractor_in_prompt"] = sum(1 for c in selected if c in chunks and chunks[c]["doc"] in distractor_docs)
            entry["top1_is_distractor"] = bool(primary) and chunks[primary[0]]["doc"] in distractor_docs
            # Offline diagnostic only: the same retrieval over the WHOLE disposable library (no authorized scope), to
            # separate "the retriever cannot find it" from "the scope made it easy". Not production-authorized behaviour.
            wide = [r.chunk_id for r in service._hybrid(asked, None, None)]
            entry["unscoped_retrieved_n"] = len(wide)
            entry["unscoped_doc_recall"] = (sum(1 for d in required_docs if d in {chunks[c]["doc"] for c in wide if c in chunks})
                                            / max(len(required_docs), 1))
            entry["unscoped_operand_hits"] = covered(located, wide)
            entry["unscoped_all_operands"] = bool(located) and covered(located, wide) == len(located)
            entry["unscoped_best_required_rank"] = min([wide.index(c) + 1 for c in req_chunks if c in wide], default=None)
            entry["unscoped_precision_doc"] = (sum(1 for c in wide if c in chunks and chunks[c]["doc"] in required_docs) / len(wide)) if wide else None
            entry["tables_required_offered"] = sum(1 for t in req_tables if t in offered)
            entry["tables_required"] = len(req_tables)
        rows.append(entry)
        traces[qid] = trace
    out.mkdir(parents=True, exist_ok=True)
    json.dump({"top_k": top_k, "generate_calls_stubbed": gateway.generate_calls, "embed_calls": gateway.embed_calls,
               "cases": rows}, open(out / "per_case.json", "w"), indent=1)
    (out / "_traces_local.json").write_text(json.dumps(traces))  # bulk traces stay out of the repo (see .gitignore note)
    print("cases", len(rows), "stub generate calls", gateway.generate_calls, "embed calls", gateway.embed_calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
