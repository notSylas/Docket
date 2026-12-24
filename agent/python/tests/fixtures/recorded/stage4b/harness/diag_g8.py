"""NO-MODEL diagnostic: why did g8 (prose question, planner said 'none') end in a refusal and not a prose answer? Generation blocked (cap 0, scratch ledger)."""
import os
os.environ["ALPHA_GEN_LOG"] = "/tmp/claude-1000/s/260048111998/scratchpad/stage4/diag-ledger.jsonl"; os.environ["ALPHA_GEN_CAP"] = "0"
from harness import *
b = boot()
import docket.services.query.service as S
from docket.services.query import unified
orig = S.QueryService._prose_instead
def traced(self, question, record, ranked, allowed):
    r = orig(self, question, record, ranked, allowed)
    from docket.services.query.service import stems
    permitted = set(allowed)
    passages = [e for e in self._resolver.resolve_many([x.chunk_id for x in ranked]) if e.evidence_version_id in permitted]
    prose = [e for e in passages if not e.source_display_name.lower().endswith(S.TABULAR_SUFFIXES)]
    vs = sorted({e.evidence_version_id for e in prose})
    print("TRACE contract", record.get("contract"), "refusal", record.get("refusal"))
    print("TRACE prose docs", sorted({e.source_display_name for e in prose}), "asks_for_computed_figure", unified.asks_for_computed_figure(question), "has_tables", self._has_tables(vs), "-> returned", r)
    return r
S.QueryService._prose_instead = traced
r = ask("g8", mode="oracle", plan=None, question="How many deliveries did the Eastgate depot record in March?")
print((r.get("answer") or "")[:200], r.get("blocked_generation"), r.get("error"))
