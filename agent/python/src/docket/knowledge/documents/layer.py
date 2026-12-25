"""Query-time orchestration of the document layer (all three flags off by default)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from docket.knowledge.documents import family, identity, lookup, routing

logger = logging.getLogger(__name__)
_ON = ("on", "1", "true", "yes")


def flag(value: Any) -> bool:
    return str(value).lower() in _ON


@dataclass
class LookupAnswer:
    answer: str
    chunk_id: str
    field: str
    document_file: str | None


class DocumentLayer:
    def __init__(self, engine: Engine, session_factory: sessionmaker, settings: Any) -> None:
        self._engine = engine
        self._sf = session_factory
        self._s = settings

    @property
    def routing_on(self) -> bool:
        return flag(getattr(self._s, 'doc_routing', 'off'))

    @property
    def identity_on(self) -> bool:
        return flag(getattr(self._s, 'doc_identity_routing', 'off'))

    _identity_index: Any = None

    def identity_route(self, question: str, scope_ids: list[str] | None) -> identity.IdentityDecision:
        """M-B1 soft document-identity decision. NEVER raises: any failure, stale index or budget breach is
        the decision "none" (= the flag-off path). Eligibility (ACTIVE source, READY/TEXT_READY version) and the
        caller's scope are applied before any signal is computed; the decision's versions are always a subset of
        eligible ∩ scope."""
        try:
            from docket.intelligence.query.signals import load_eligible_versions

            elig_versions = load_eligible_versions(self._engine)
            eligible = {v.version_id for v in elig_versions}
            if scope_ids is not None:
                eligible &= set(scope_ids)
            if not eligible:
                return identity._none("no_eligible_documents")
            if len(eligible) > identity.MAX_ROUTER_DOCS:
                return identity._none("index_too_large")
            names = [PurePath(v.path).name for v in elig_versions if v.version_id in eligible]
            if identity.named_unavailable(self._engine, question, names):
                return identity._none("named_source_unavailable", "E2")
            # the index covers the library's eligible set; the stamp changes whenever that set or `documents` does
            all_elig = {v.version_id for v in elig_versions}
            stamp = identity.IdentityIndex.make_stamp(self._engine, all_elig)
            ix = self._identity_index
            if ix is None or ix.stamp != stamp:
                ix = identity.IdentityIndex(self._engine, all_elig)       # built locally, assigned once complete
                self._identity_index = ix
            have = {d.version_id for d in ix.docs.values()}
            if eligible - have:
                return identity._none("stale_index")                     # metadata missing for some eligible version
            dec = ix.decide(question, eligible)
            if dec.routed:
                bad = [v for v in dec.version_ids if v not in eligible]  # defence in depth: never outside eligible ∩ scope
                if bad:
                    return identity._none("scope_violation_blocked")
            return dec
        except Exception:  # noqa: BLE001
            logger.warning("identity routing failed; searching globally", exc_info=True)
            return identity._none("error")

    @property
    def lookup_on(self) -> bool:
        return flag(getattr(self._s, 'field_lookup', 'off'))

    @property
    def family_on(self) -> bool:
        return flag(getattr(self._s, 'family_latest', 'off'))

    def route(self, question: str, scope_ids: list[str] | None) -> routing.RouteDecision | None:
        """Never raises: any failure means 'no routing'."""
        if not (self.routing_on or self.lookup_on):
            return None
        try:
            return routing.route(self._engine, question, getattr(self._s, 'doc_routing_top_n', 8), scope_version_ids=scope_ids)
        except Exception:  # noqa: BLE001
            logger.warning("document routing failed; searching globally", exc_info=True)
            return None

    extra_k = 4

    def routed_scope(self, decision: routing.RouteDecision | None, scope_ids: list[str] | None) -> list[str] | None:
        """Version ids whose chunks are ADDED as extra candidates. Only when the
        question names exactly one document strongly; never narrows the pool."""
        if not self.routing_on or decision is None or not decision.routed or not decision.top_unique:
            return None
        vid = decision.top_version_id
        if scope_ids is not None and vid not in set(scope_ids):
            return None
        return [vid]

    def lookup_answer(self, question: str, decision: routing.RouteDecision | None, resolver: Any) -> tuple[LookupAnswer, Any] | None:
        """(answer, resolved_evidence) or None. `resolver.resolve_many` supplies the real
        citation label; if the supporting chunk is gone the lookup is dropped."""
        if not self.lookup_on or decision is None or not decision.routed or not decision.top_unique:
            return None
        try:
            intent = lookup.classify_intent(question)
            if intent is None:
                return None
            field, kind = intent
            sf = lookup.stored_field(self._engine, decision.top_version_id, field)
            if not lookup.usable(sf, kind):
                return None
            resolved = resolver.resolve_many([sf.chunk_id])
            if not resolved:
                return None
            ev = resolved[0]
            if ev.evidence_version_id != decision.top_version_id:
                return None
            text_ = lookup.compose(sf, kind, ev.text, ev.citation_label, question)
            if not text_:
                return None
            return LookupAnswer(text_, sf.chunk_id, field, sf.file_name), ev
        except Exception:  # noqa: BLE001
            logger.warning("field lookup failed; using normal retrieval", exc_info=True)
            return None

    def family_filter(self, resolved: list, question: str = "") -> tuple[list, str | None]:
        if not self.family_on or len(resolved) < 2:
            return resolved, None
        try:
            dec = family.apply_latest(self._sf, resolved, lambda c: c.text, question)
        except Exception:  # noqa: BLE001
            logger.warning("family filter failed", exc_info=True)
            return resolved, None
        if not dec.drop_version_ids:
            return resolved, dec.note
        kept = [c for c in resolved if c.evidence_version_id not in dec.drop_version_ids]
        return (kept or resolved), dec.note
