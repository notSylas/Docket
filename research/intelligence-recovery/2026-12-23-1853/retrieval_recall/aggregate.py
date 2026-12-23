"""Aggregate per_case.json (written by retrieval_replay.py) into summary.json. Ids, categories and counts only."""
import collections
import json
import statistics
import sys
from pathlib import Path

out = Path(sys.argv[1])
data = json.load(open(out / "per_case.json"))
cases = data["cases"]
answerable = [c for c in cases if c["class"] != "control"]
rep = [c for c in answerable if c["replayable"]]
controls = [c for c in cases if c["class"] == "control"]


def frac(num, den):
    return {"n": num, "d": den, "rate": round(num / den, 4) if den else None}


def mean(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.mean(vals), 4) if vals else None


def block(rows):
    ops = sum(c["operands_total"] for c in rows)
    tab = [c for c in rows if c["tables_required"] and c["route"] == "table"]
    dist = [c for c in rows if c["distractor_docs_in_scope"]]
    return {
        "cases": len(rows),
        "required_document_recall_scoped_all_docs": frac(sum(c["doc_recall_scoped"] == 1 for c in rows), len(rows)),
        "required_document_recall_unscoped_diagnostic_all_docs": frac(sum(c["unscoped_doc_recall"] == 1 for c in rows), len(rows)),
        "required_evidence_all_operands_retrieved_search_topk": frac(sum(c["all_operands_search_topk"] for c in rows), len(rows)),
        "required_evidence_all_operands_retrieved_any_stage": frac(sum(c["all_operands_search_or_table_topk"] for c in rows), len(rows)),
        "required_evidence_all_operands_in_prompt": frac(sum(c["all_operands_prompt"] for c in rows), len(rows)),
        "required_evidence_all_operands_unscoped_diagnostic": frac(sum(c["unscoped_all_operands"] for c in rows), len(rows)),
        "operand_level_recall_search_topk": frac(sum(c["operand_hits_search_topk"] for c in rows), ops),
        "operand_level_recall_any_stage": frac(sum(c["operand_hits_search_or_table_topk"] for c in rows), ops),
        "operand_level_recall_prompt": frac(sum(c["operand_hits_prompt"] for c in rows), ops),
        "operand_level_recall_unscoped_diagnostic": frac(sum(c["unscoped_operand_hits"] for c in rows), ops),
        "required_table_recall_offered_to_planner_table_route_only": frac(sum(c["tables_required_offered"] for c in tab), sum(c["tables_required"] for c in tab)),
        "table_route_cases_requiring_a_table": len(tab),
        "cases_requiring_a_table_any_route": sum(1 for c in rows if c["tables_required"]),
        "table_route_cases_all_required_tables_offered": frac(sum(c["tables_required_offered"] == c["tables_required"] for c in tab), len(tab)),
        "mean_precision_doc_search_topk": mean(c["precision_doc"] for c in rows if c["retrieved_n"]),
        "mean_precision_chunk_search_topk": mean(c["precision_chunk"] for c in rows if c["retrieved_n"]),
        "cases_with_no_text_search_stage_run": sum(1 for c in rows if c["primary_retrieval_stage"] != "search"),
        "cases_with_no_retrieval_at_all": sum(1 for c in rows if c["primary_retrieval_stage"] == "none"),
        "cases_with_in_scope_distractor_doc": len(dist),
        "distractor_chunks_in_topk_mean": mean(c["distractor_chunks_retrieved"] for c in dist),
        "cases_top1_is_distractor": sum(c["top1_is_distractor"] for c in dist),
        "cases_distractor_chunk_in_prompt": sum(1 for c in dist if c["distractor_in_prompt"]),
        "mean_rank_of_best_required_chunk": mean(c["best_required_rank"] for c in rows),
    }


summary = {
    "scope": "98 replayable of the 100 answerable development cases (MT03 and MT10: the kernel issued no documents.ask)",
    "top_k": data["top_k"], "pool_k": 30,
    "answerable_total": len(answerable), "replayable": len(rep),
    "not_replayable": [{"id": c["id"], "why": c["question_basis"]} for c in answerable if not c["replayable"]],
    "multi_turn_replayed_from_recorded_kernel_question": [c["id"] for c in rep if c["kind"] == "turn"],
    "classified_agent_mode_cases_replayed_as_fast": [c["id"] for c in rep if c.get("classified_mode") == "agent"],
    "overall": block(rep),
    "by_category": {cat: block([c for c in rep if c["category"] == cat]) for cat in sorted({c["category"] for c in rep})},
    "by_route": {r: block([c for c in rep if c["route"] == r]) for r in sorted({c["route"] for c in rep if c["route"]})},
    "controls": {
        "cases": len(controls), "replayable": sum(c["replayable"] for c in controls),
        "retrieved_chunks_outside_authorized_scope_total": sum(c.get("retrieved_outside_authorized_scope", 0) for c in controls + rep),
        "withheld_unauthorized_in_trace_total": sum(c.get("withheld_unauthorized", 0) for c in controls + rep),
    },
    "generation": {"stubbed_generate_calls_that_returned_empty": data["generate_calls_stubbed"], "real_generations": 0,
                   "embedding_calls": data["embed_calls"]},
}
# relation of retrieval to the recorded graded outcome
rel = collections.defaultdict(lambda: collections.Counter())
for c in rep:
    reached = "evidence_retrieved" if c["all_operands_search_or_table_topk"] else "evidence_missing"
    rel[c["grade"]][reached] += 1
summary["graded_outcome_vs_retrieval_any_stage"] = {g: dict(v) for g, v in sorted(rel.items(), key=lambda kv: str(kv[0]))}
miss = [c for c in rep if not c["all_operands_search_or_table_topk"]]
summary["cases_with_required_evidence_not_retrieved"] = [
    {"id": c["id"], "category": c["category"], "grade": c["grade"], "route": c["route"], "operands": f"{c['operand_hits_search_or_table_topk']}/{c['operands_total']}",
     "tables_offered_required": f"{c['tables_required_offered']}/{c['tables_required']}"} for c in miss]
summary["cases_with_required_evidence_retrieved_but_not_in_prompt"] = [
    {"id": c["id"], "grade": c["grade"], "route": c["route"]} for c in rep
    if c["all_operands_search_or_table_topk"] and c["retrieved_n"] and not c["all_operands_prompt"]]
json.dump(summary, open(out / "summary.json", "w"), indent=1)
print(json.dumps({k: summary[k] for k in ("overall", "controls", "graded_outcome_vs_retrieval_any_stage")}, indent=1))
print(len(miss), "cases with evidence not retrieved:", [c["id"] for c in miss])
