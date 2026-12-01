"""E-B2 arms A/B/C (experiment-only; production code is imported and executed unchanged, never modified).

A  existing hybrid (hybrid_search top 30, pool 30); final = first 12.
B  A + SOFT document-routing leg: scoped hybrid search inside the routed documents (authorized scope enforced first), top 6, fused with the
   global list by weighted RRF (kag.fuse). Nothing is excluded.
C  B + clause-scoped retrieval inside the routed documents: extended question-side clause lexicon, clause hint appended to the scoped query,
   tag-first ordering of the scoped candidates (kag_document_clauses), same cap of 6.
Document identity is logged separately from chunk recall by the analysis (eb2_report.py)."""
from __future__ import annotations

import time
from pathlib import Path

import eb2_lexicon as LX
from eb2_router import RouterIndex, Route

SCOPED_TOP_K = 6
POOL = 30
FINAL = 12


def _dedupe(engine, ids: list[str], named_versions: set[str]) -> list[str]:
    """Drop chunks whose content hash repeats an earlier one (duplicate files); when the question names a file, that file's copy is kept."""
    from sqlalchemy import bindparam, text

    if len(ids) < 2:
        return ids
    with engine.connect() as c:
        rows = c.execute(text("SELECT id, content_hash, evidence_version_id FROM chunks WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
                         {"ids": ids}).all()
    info = {r[0]: (r[1], r[2]) for r in rows}
    best: dict[str, str] = {}
    for cid in ids:
        h, v = info.get(cid, (cid, None))
        if h not in best or (v in named_versions and info[best[h]][1] not in named_versions):
            best[h] = cid
    keep = set(best.values())
    seen, out = set(), []
    for cid in ids:
        h = info.get(cid, (cid, None))[0]
        if cid in keep and h not in seen:
            seen.add(h)
            out.append(cid)
    return out


class Arms:
    def __init__(self, ctx, table, gw, eligible: set[str]):
        from docket.infra.retrieval import hybrid as H

        self.ctx, self.table, self.gw, self.H = ctx, table, gw, H
        self.eligible = eligible
        self.ix = RouterIndex(ctx.engine, eligible)

    def _hybrid(self, q: str, top_k: int, scope: list[str] | None):
        kw = {"scope_version_ids": scope} if scope is not None else {}
        return self.H.hybrid_search(engine=self.ctx.engine, table=self.table, gateway=self.gw, query=q, top_k=top_k, pool_k=POOL, **kw)

    def _cands(self, ids: list[str]):
        from ea2_collect import cand

        chunks = self.ctx.resolver.resolve_many(ids)
        return [cand(c, i) for i, c in enumerate(chunks)]

    def _scoped(self, query: str, route: Route, clause: str | None, scope: set[str] | None):
        allowed = [v for v in route.version_ids if v in self.eligible and (scope is None or v in scope)]   # authorization before retrieval
        if not allowed:
            return []
        sc = self._hybrid(query, 30, allowed)
        ids = _dedupe(self.ctx.engine, [r.chunk_id for r in sc], set(route.named_file_version_ids))
        if clause:
            tagged = [cid for d in self.ix.docs.values() if d.version_id in allowed for cid in self.ix.doc_tags.get((d.did, clause), [])]
            tagged_set = set(tagged)
            first = [c for c in ids if c in tagged_set]
            rest_tagged = [c for c in tagged if c not in set(first)]
            # tagged chunks that the scoped search did not surface are added after the ranked tagged ones (clause-driven discovery)
            order = first + rest_tagged + [c for c in ids if c not in tagged_set]
            ids = _dedupe(self.ctx.engine, order, set(route.named_file_version_ids))
        return ids[:SCOPED_TOP_K]

    def run(self, question: str, scope: set[str] | None = None) -> dict:
        from docket.services.documents import kag

        out: dict = {}
        sc_list = sorted(scope) if scope is not None else None
        t = time.perf_counter()
        glob = self._hybrid(question, POOL, sc_list)
        tA = time.perf_counter() - t
        gids = [r.chunk_id for r in glob]
        out["A"] = {"time_s": tA, "pool": self._cands(gids), "final_n": FINAL}
        t = time.perf_counter()
        route = self.ix.route(question, scope)
        tR = time.perf_counter() - t
        out["route"] = {"active": route.active, "reason": route.reason, "names": route.names, "score": route.score, "signals": route.signals,
                        "candidates": route.candidates, "named_files": len(route.named_file_version_ids), "time_s": tR}
        clause = LX.detect(question)
        out["clause"] = clause
        # B
        t = time.perf_counter()
        idsB = self._scoped(question, route, None, scope) if route.active else []
        fused = self._fuse(gids, idsB, route)
        tB = tR + (time.perf_counter() - t)
        out["B"] = {"time_s": tA + tB, "extra_s": tB, "pool": self._cands(fused), "scoped": idsB, "scoped_n": len(idsB)}
        # C
        t = time.perf_counter()
        qC = question
        if clause:
            ct = kag.clause_type_by_name(clause)
            if ct is not None:
                qC = f"{question} {ct.hint}"
        idsC = self._scoped(qC, route, clause, scope) if route.active else []
        fusedC = self._fuse(gids, idsC, route)
        tC = tR + (time.perf_counter() - t)
        out["C"] = {"time_s": tA + tC, "extra_s": tC, "pool": self._cands(fusedC), "scoped": idsC, "scoped_n": len(idsC),
                    "tagged_in_scoped": sum(1 for c in idsC if clause and clause in self.ix.tags.get(c, ()))}
        return out

    def _fuse(self, gids: list[str], sids: list[str], route: Route) -> list[str]:
        from docket.services.documents import kag

        if not sids:
            return gids[:POOL]
        fused_all = kag.fuse(gids, sids, POOL * 3)
        keep = _dedupe(self.ctx.engine, [c for c, _ in fused_all], set(route.named_file_version_ids))
        keepset = set(keep)
        return [c for c, _ in fused_all if c in keepset][:POOL]
