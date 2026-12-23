"""End-to-end causal traces from recorded raw responses + deterministic replays of the non-generative stages.

For each case: (1) the recorded response (status, outcome, citation violation codes, cited chunk ids), (2) the replayed
retrieval / selection from per_case.json (this build's code, real embeddings, no generation), (3) the citation audit
RE-RUN on the recorded answer text and the recorded cited chunks with the diagnostic trace on, which reproduces (or not)
the recorded violation codes and says which sentence/figure/entity triggered each.  Also reports, over all replayable
answers, how often the replayed audit reproduces the recorded violation codes (replay fidelity).

Figures from answers are written as short hashes ("fig#xxxxxx"); question text and expected answers are not written.
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import retrieval_replay as rr  # noqa: E402

CASES = {  # id -> why chosen (mechanism from the independent failure taxonomy)
    "DF01": "Citation grounding (right value, downgraded to partial)",
    "MP01": "Evidence selection (required evidence not retrieved; false refusal)",
    "PT02": "Semantic planning (plan rejected; false refusal)",
    "NC03": "Unsupported execution shape (false refusal)",
    "PT07": "Document extraction (partial)",
    "NC09": "Unit compatibility, confident wrong",
    "AM02": "Entity resolution / ambiguity, confident wrong on a control",
    "PT04": "Answer synthesis (partial)",
}


def h(x) -> str:
    return "fig#" + hashlib.sha256(str(x).encode()).hexdigest()[:6]


def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    if isinstance(obj, str) and re.fullmatch(r"-?\d[\d,]*(\.\d+)?", obj):
        return h(obj)
    return obj


JOBS: dict = {}


def main():
    lib, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
    rr.configure_env(lib)
    from docket.interfaces.cli.context import AppContext
    from docket.services.query import citation_audit
    from docket.services.query.diag_trace import DiagTrace
    from docket.services.query.signals import load_eligible_versions

    ctx = AppContext()
    key = json.load(open(rr.QUAL / "key" / "answers.json"))
    per = {c["id"]: c for c in json.load(open(out / "per_case.json"))["cases"]}
    questions = {q["id"]: q for q in map(json.loads, open(rr.QUAL / "key" / "questions.jsonl"))}
    taxonomy = {t["id"]: t for t in map(json.loads, open(rr.RUN / "failure_taxonomy.jsonl"))}
    graded = {g["id"]: g for g in map(json.loads, open(rr.RUN / "graded.jsonl"))}
    names = {Path(v.path).name: v.version_id for v in load_eligible_versions(ctx.engine)}

    def replay(qid):
        raw = json.load(open(rr.RUN / "raw" / f"{qid}.json"))["out"]
        if raw["kind"] != "ask":
            return None
        resp = raw["response"]
        cites = resp.get("citations") or []
        ev = []
        for c in cites:
            try:
                ev += ctx.resolver.resolve_many([c["chunk_id"]])
            except Exception:  # noqa: BLE001
                pass
        allowed = {names[n] for n in questions[qid]["authorized"] if n in names}
        shown = []
        for cid in per[qid].get("selected_for_prompt") or []:
            try:
                shown += [(e.chunk_id, e.text) for e in ctx.resolver.resolve_many([cid])]
            except Exception:  # noqa: BLE001
                pass
        trace = DiagTrace()
        trace.set_scope(allowed)
        rec = citation_audit.audit(resp["answer"], ev, allowed_version_ids=allowed, unresolved=[c["chunk_id"] for c in cites if c["chunk_id"] not in {e.chunk_id for e in ev}],
                                   question=questions[qid]["text"], abstained=resp.get("abstained", False), trace=trace, retrieved=shown)
        JOBS[qid] = {"answer": resp["answer"], "question": questions[qid]["text"], "allowed": sorted(allowed), "abstained": resp.get("abstained", False),
                     "unresolved": [c["chunk_id"] for c in cites if c["chunk_id"] not in {e.chunk_id for e in ev}], "retrieved": shown,
                     "cited": [{"chunk_id": e.chunk_id, "citation_label": e.citation_label, "evidence_version_id": e.evidence_version_id,
                                "text": e.text, "source_display_name": e.source_display_name} for e in ev]}
        return raw, resp, ev, rec, trace.to_dict()

    # pass 1: replay every recorded answer through the CURRENT tree (with trace) and queue it for the FROZEN audit
    current = {}
    for qid, c in per.items():
        if c.get("replayable") and c["kind"] == "ask":
            got = replay(qid)
            if got is not None and got[1].get("citations"):
                current[qid] = sorted({v["code"] for v in got[3]["violations"]})
    import subprocess, tempfile
    tmp = Path(tempfile.mkdtemp(dir=os.environ.get("SCRATCH", "/tmp")))
    json.dump(JOBS, open(tmp / "jobs.json", "w"))
    frozen_src = "/home/pc/Desktop/Rajdeep_Dev/qualification-frozen-2026-12-23-1726/src/services/document-worker/src"
    subprocess.run([sys.executable, str(Path(__file__).parent / "frozen_audit.py"), str(tmp / "jobs.json"), str(tmp / "frozen.json")],
                   check=True, env={**os.environ, "PYTHONPATH": frozen_src + ":" + os.environ.get("ALPHA_TOOLING", "")}, stderr=subprocess.DEVNULL)
    frozen = json.load(open(tmp / "frozen.json"))
    fid = {"text_route": [0, 0], "table_route": [0, 0]}
    cur_fid = {"text_route": [0, 0], "table_route": [0, 0]}
    mismatches = []
    for qid, codes in frozen.items():
        c = per[qid]
        raw = json.load(open(rr.RUN / "raw" / f"{qid}.json"))["out"]["response"]
        recorded = sorted(set(raw.get("citation_violations") or []))
        bucket = "table_route" if c.get("route") == "table" else "text_route"
        fid[bucket][1] += 1
        cur_fid[bucket][1] += 1
        fid[bucket][0] += codes == recorded
        cur_fid[bucket][0] += current.get(qid) == recorded
        if codes != recorded:
            mismatches.append({"id": qid, "route": c.get("route"), "recorded": recorded, "frozen_replay": codes})
    studies = []
    for qid, why in CASES.items():
        c = per[qid]
        got = replay(qid)
        raw, resp, ev, rec, tr = got
        k = key[qid]
        want = set(c.get("required_chunks", []))
        cited_ids = [x["chunk_id"] for x in resp.get("citations") or []]
        study = {
            "id": qid, "category": c["category"], "why_chosen": why,
            "independent_attribution": {"first_causal_category": taxonomy[qid]["first_causal_category"], "confidence": taxonomy[qid]["confidence"]},
            "recorded": {"grade": graded[qid]["grade"], "answer_status": resp.get("answer_outcome"), "abstained": resp.get("abstained"),
                         "citation_violations": resp.get("citation_violations"), "warning_codes": resp.get("warning_codes"),
                         "unmet_requirements": resp.get("unmet_requirements"), "abstention_reason": resp.get("abstention_reason"),
                         "cited_chunk_ids": cited_ids, "generations": raw["generations"], "wall_s": raw["wall_s"]},
            "replayed_retrieval": ({
                "route": c["route"], "classified_mode": c["classified_mode"], "primary_stage": c["primary_retrieval_stage"],
                "retrieved_n": c["retrieved_n"], "required_chunks": sorted(want),
                "required_chunks_in_primary_top_k": sorted(want & set(c["retrieved_search"] or c["retrieved_table_search"])),
                "best_required_rank": c["best_required_rank"], "tables_required": c["tables_required"],
                "tables_required_offered": c["tables_required_offered"], "tables_offered": c["tables_offered"],
                "operands": f"{c['operand_hits_search_or_table_topk']}/{c['operands_total']} retrieved, {c['operand_hits_prompt']}/{c['operands_total']} in prompt",
                "cited_chunks_that_are_required": sorted(want & set(cited_ids)),
                "unscoped_diagnostic_operands": f"{c['unscoped_operand_hits']}/{c['operands_total']}",
            } if "operands_total" in c else {
                "route": c["route"], "classified_mode": c["classified_mode"], "retrieved_search": len(c["retrieved_search"]),
                "selected_for_prompt": len(c["selected_for_prompt"]), "note": "control case: the key lists no required evidence",
            }),
            "replayed_citation_audit": {
                "violation_codes": sorted({v["code"] for v in rec["violations"]}), "frozen_audit_replay_codes": frozen.get(qid), "frozen_audit_reproduces_recorded": frozen.get(qid) == sorted(set(resp.get("citation_violations") or [])),
                "note": "claims below come from the current tree (opt-in trace); violation_codes are the current tree's",
                "checked": rec["checked"],
                "claims": scrub([{kk: vv for kk, vv in cl.items() if kk != "detail"} | ({"detail_redacted": True} if "detail" in cl else {}) for cl in tr["claims"]]),
                "citations": [{k2: v2 for k2, v2 in x.items() if k2 in ("chunk_id", "resolved", "authorized")} for x in tr["citations"]],
            },
        }
        studies.append(study)
    json.dump({"replay_fidelity_frozen_audit_vs_recorded": {k: {"reproduced": v[0], "of": v[1]} for k, v in fid.items()},
               "current_tree_audit_vs_recorded_note": "the working tree's audit includes in-flight WP-2 changes; differences from the recorded codes are expected where a false negative was repaired",
               "current_tree_audit_vs_recorded": {k: {"same_as_recorded": v[0], "of": v[1]} for k, v in cur_fid.items()},
               "fidelity_mismatches_note": "table-route answers are audited in production with the table engine's operand record, which the recorded response does not carry; those mismatches are expected",
               "frozen_replay_mismatches_text_route": [m for m in mismatches if m["route"] != "table"],
               "case_studies": studies}, open(out / "case_traces.json", "w"), indent=1)
    print(json.dumps(fid), len(mismatches))


main()
