"""Opt-in, bounded development diagnostic trace of one question (WP-1, failure observability).

What it is: a small collector object that the query path fills while it answers one question, so that a failed case can
be explained stage by stage (scope -> retrieval legs -> fused candidates -> selected / rejected evidence -> bindings ->
plan -> execution -> citation resolution -> per-claim validation -> final status decision) instead of guessed at.

Rules (each is covered by tests in ``tests/unit/test_diag_trace.py``):

* OFF by default. Enabled only by an explicit request field (``diagnostics: true`` on ``query.ask``) or the environment
  flag ``DOCKET_DIAG_TRACE=1``. When off, no collector exists and the result carries no trace (``None``).
* Identities first. By default the trace holds identifiers (version, chunk, table ids), display names of AUTHORIZED
  documents, page / section labels, scores, closed codes, and a short hash of each passage's text. Passage text itself
  (a bounded excerpt) is added only with a second explicit flag (``diagnostics_excerpts: true`` or
  ``DOCKET_DIAG_EXCERPTS=1``).
* Authorization first. Anything whose evidence version is not in the question's authorized set is counted
  (``withheld``) and never named: no id, no display name, no page, no text.
* Bounded. Every list is capped, every string is cut, and the serialized trace is capped at ``MAX_BYTES``; whatever was
  dropped is reported under ``truncated``. The collector never raises into the answer path.
* No global state. The collector is created per question and threaded through the existing per-question ``scope_sink``.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Callable, Iterable

SCHEMA = "docket.diag_trace/1"
ENV_TRACE = "DOCKET_DIAG_TRACE"
ENV_EXCERPTS = "DOCKET_DIAG_EXCERPTS"
MAX_BYTES = 96_000
MAX_LIST = 64  # items kept per section
MAX_LEG_IDS = 60  # ids kept per retrieval leg
MAX_STR = 200
EXCERPT_CHARS = 160

_SECTIONS = (
    "candidate_documents", "retrieval", "candidate_tables", "evidence_selected", "evidence_rejected",
    "bindings", "plan", "execution", "citations", "claims", "stages",
)


def _env_on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def enabled(requested: bool | None = None) -> bool:
    """True only for an explicit request or the environment flag."""
    return bool(requested) or _env_on(ENV_TRACE)


def excerpts_enabled(requested: bool | None = None) -> bool:
    return bool(requested) or _env_on(ENV_EXCERPTS)


def text_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()[:12]


def _cut(value: Any, limit: int = MAX_STR) -> Any:
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "..."
    return value


def _jsonable(value: Any, depth: int = 0) -> Any:
    """A bounded, JSON-safe copy (depth, string length and container size are capped)."""
    if depth > 6:
        return "<depth>"
    if isinstance(value, (str, int, float, bool)) or value is None:
        return _cut(value, 400)
    if isinstance(value, dict):
        return {str(k)[:60]: _jsonable(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v, depth + 1) for v in list(value)[:40]]
    if hasattr(value, "model_dump"):
        try:
            return _jsonable(value.model_dump(), depth + 1)
        except Exception:  # noqa: BLE001
            return "<unserializable>"
    return _cut(str(value), 200)


class DiagTrace:
    """One question's trace. Create with :meth:`create` (returns None when diagnostics are off)."""

    def __init__(self, *, excerpts: bool = False) -> None:
        self.excerpts = excerpts
        self.authorized: set[str] | None = None  # None = unrestricted (every eligible version)
        self._scope: dict[str, Any] = {"unrestricted": True, "count": None, "version_ids": []}
        self._data: dict[str, Any] = {k: [] for k in _SECTIONS}
        self._data["retrieval"] = {"legs": [], "fused": []}
        self._data["bindings"] = {}
        self._data["plan"] = {}
        self._data["execution"] = {}
        self._data["claims"] = []
        self._data["decision"] = {}
        self._withheld = 0
        self._truncated: dict[str, int] = {}

    @classmethod
    def create(cls, requested: bool | None = None, excerpts: bool | None = None) -> "DiagTrace | None":
        return cls(excerpts=excerpts_enabled(excerpts)) if enabled(requested) else None

    # -- authorization ------------------------------------------------------------------------------------------
    def set_scope(self, version_ids: Iterable[str] | None, label: str | None = None) -> None:
        """Record the authorized scope (None = every eligible version)."""
        if version_ids is None:
            self.authorized = None
            self._scope = {"unrestricted": True, "count": None, "version_ids": []}
        else:
            ids = sorted(set(version_ids))
            self.authorized = set(ids)
            self._scope = {"unrestricted": False, "count": len(ids), "version_ids": ids[:MAX_LIST]}
            if len(ids) > MAX_LIST:
                self._truncated["authorized_scope"] = len(ids) - MAX_LIST
        if label:
            self._scope["label"] = _cut(label, 80)

    def permits(self, version_id: str | None) -> bool:
        if self.authorized is None:
            return True
        return bool(version_id) and version_id in self.authorized

    def _withhold(self, n: int = 1) -> None:
        self._withheld += n

    def _append(self, section: str, item: dict[str, Any], cap: int = MAX_LIST) -> None:
        bucket = self._data[section]
        if len(bucket) >= cap:
            self._truncated[section] = self._truncated.get(section, 0) + 1
            return
        bucket.append(item)

    # -- evidence identity --------------------------------------------------------------------------------------
    def passage(self, ev: Any, **extra: Any) -> dict[str, Any] | None:
        """Identity record of one resolved passage, or None (and counted as withheld) when it is not authorized."""
        version = getattr(ev, "evidence_version_id", None)
        if not self.permits(version):
            self._withhold()
            return None
        text = getattr(ev, "text", "") or ""
        out: dict[str, Any] = {
            "chunk_id": ev.chunk_id, "version_id": version, "source_id": getattr(ev, "source_id", None) or None,
            "document": _cut(getattr(ev, "source_display_name", None), 120),
            "section": _cut(getattr(ev, "heading", None), 120), "location": _cut(getattr(ev, "location", None), 120),
            "text_hash": text_hash(text), "chars": len(text),
        }
        if self.excerpts:
            out["excerpt"] = " ".join(text.split())[:EXCERPT_CHARS]
        out.update({k: _jsonable(v) for k, v in extra.items() if v is not None})
        return out

    def candidate_documents(self, docs: Iterable[tuple[str, str | None]], stage: str) -> None:
        for version_id, name in docs:
            if not self.permits(version_id):
                self._withhold()
                continue
            self._append("candidate_documents", {"version_id": version_id, "document": _cut(name, 120), "stage": stage})

    # -- retrieval ----------------------------------------------------------------------------------------------
    def retrieval_leg(self, stage: str, leg: str, query_index: int, chunk_ids: list[str]) -> None:
        legs = self._data["retrieval"]["legs"]
        if len(legs) >= 24:
            self._truncated["retrieval.legs"] = self._truncated.get("retrieval.legs", 0) + 1
            return
        legs.append({"stage": stage, "leg": leg, "query_index": query_index, "returned": len(chunk_ids),
                     "ids": [{"rank": i + 1, "chunk_id": c} for i, c in enumerate(chunk_ids[:MAX_LEG_IDS])]})

    def retrieval_fused(self, stage: str, fused: list[Any], describe: Callable[[list[str]], dict[str, Any]] | None,
                        top_k: int | None, pool_k: int | None = None) -> None:
        """The fused ranked list the stage handed on: rank, RRF score, which legs found each chunk, identity."""
        retrieval = self._data["retrieval"]
        retrieval.setdefault("params", {})[stage] = {"top_k": top_k, "pool_k": pool_k, "returned": len(fused)}
        by_leg: dict[str, list[str]] = {}
        for leg in retrieval["legs"]:
            if leg["stage"] != stage:
                continue
            for item in leg["ids"]:
                by_leg.setdefault(item["chunk_id"], []).append(f"{leg['leg']}#q{leg['query_index']}")
        described = describe([r.chunk_id for r in fused[:MAX_LIST]]) if describe else {}
        for rank, rc in enumerate(fused, 1):
            if len(retrieval["fused"]) >= 2 * MAX_LIST:
                self._truncated["retrieval.fused"] = self._truncated.get("retrieval.fused", 0) + 1
                continue
            ev = described.get(rc.chunk_id)
            ident = self.passage(ev) if ev is not None else {"chunk_id": rc.chunk_id, "identity": "unresolved"}
            if ident is None:
                continue
            retrieval["fused"].append({"stage": stage, "rank": rank, "score": round(float(rc.score), 6),
                                       "legs": by_leg.get(rc.chunk_id, ["expansion_or_extra"]), **ident})

    # -- selection ----------------------------------------------------------------------------------------------
    def selected(self, stage: str, evidence: list[Any]) -> None:
        for rank, ev in enumerate(evidence, 1):
            ident = self.passage(ev, stage=stage, rank=rank)
            if ident is not None:
                self._append("evidence_selected", ident)

    def rejected(self, stage: str, reason: str, evidence: Iterable[Any] | None = None, chunk_ids: Iterable[str] = ()) -> None:
        """Evidence the stage removed, with the reason. Passages not authorized are only counted."""
        for ev in evidence or ():
            ident = self.passage(ev, stage=stage, reason=reason)
            if ident is not None:
                self._append("evidence_rejected", ident)
        for cid in chunk_ids:
            self._append("evidence_rejected", {"chunk_id": cid, "stage": stage, "reason": reason, "identity": "id_only"})

    def candidate_tables(self, stage: str, table_ids: Iterable[str], chosen: str | None = None) -> None:
        for tid in list(table_ids)[:MAX_LIST]:
            self._append("candidate_tables", {"table_id": tid, "stage": stage, "chosen": tid == chosen})

    # -- planning / execution -------------------------------------------------------------------------------------
    def table_record(self, record: dict[str, Any] | None, status: str | None = None) -> None:
        """Map the table engine's own outcome record: offered tables, proposed vs validated plan, bindings, operands,
        result and refusal. Document cell text is not copied: operands are as printed by the engine (values and ids)."""
        if not isinstance(record, dict):
            return
        try:
            plan = self._data["plan"]
            if "tables_offered" in record:
                self.candidate_tables("table_engine", record.get("tables_offered") or [],
                                      (record.get("plan") or {}).get("table") if isinstance(record.get("plan"), dict) else None)
            if "plan_raw" in record:
                plan["proposed_raw"] = _cut(record["plan_raw"], 600)
            if "plan" in record:
                plan["validated"] = _jsonable(record["plan"])
            for key in ("parts_plans", "normalized", "alternatives", "validator_retry", "refusal_before"):
                if key in record:
                    plan[key] = _jsonable(record[key])
            if record.get("refusal"):
                plan["refusal"] = _jsonable(record["refusal"])
            if record.get("bindings") is not None:
                self._data["bindings"]["table_bindings"] = _jsonable(record["bindings"])
            if record.get("contract"):
                plan["contract"] = _jsonable(record["contract"])
            ex = self._data["execution"]
            ex["status"] = status or record.get("status")
            for key in ("operands", "result", "verification", "requirements", "answer_status", "parts"):
                if key in record:
                    ex[key] = _jsonable(record[key])
        except Exception:  # noqa: BLE001 -- diagnostics never fail a question
            self._truncated["table_record_error"] = 1

    def bindings(self, **named: Any) -> None:
        for k, v in named.items():
            if v not in (None, [], {}, ()):
                self._data["bindings"][k] = _jsonable(v)

    def stage(self, name: str, **fields: Any) -> None:
        self._append("stages", {"stage": name, **{k: _jsonable(v) for k, v in fields.items()}}, cap=48)

    # -- citation resolution / claims / decision ------------------------------------------------------------------
    def citation(self, chunk_id: str, *, label: str | None, resolved: bool, authorized: bool | None,
                 version_id: str | None = None, document: str | None = None) -> None:
        if resolved and authorized is False:
            self._append("citations", {"chunk_id": chunk_id, "label": _cut(label, 80), "resolved": True, "authorized": False})
            return
        item: dict[str, Any] = {"chunk_id": chunk_id, "label": _cut(label, 80), "resolved": resolved, "authorized": authorized}
        if authorized is not False and self.permits(version_id) and version_id:
            item.update({"version_id": version_id, "document": _cut(document, 120)})
        self._append("citations", item)

    def claim(self, record: dict[str, Any]) -> None:
        self._append("claims", {k: _jsonable(v) for k, v in record.items()}, cap=40)

    def decision(self, **fields: Any) -> None:
        self._data["decision"].update({k: _jsonable(v) for k, v in fields.items()})

    # -- output -----------------------------------------------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema": SCHEMA, "excerpts_included": self.excerpts,
            "authorized_scope": self._scope, "withheld_unauthorized_count": self._withheld,
            **self._data, "truncated": dict(self._truncated),
        }
        data["caps"] = {"max_bytes": MAX_BYTES, "max_list": MAX_LIST}
        return self._fit(data)

    @staticmethod
    def _size(data: dict[str, Any]) -> int:
        return len(json.dumps(data, default=str, separators=(",", ":")).encode("utf-8"))

    def _fit(self, data: dict[str, Any]) -> dict[str, Any]:
        """Shrink the largest bulk sections until the serialized trace fits MAX_BYTES."""
        def trim(path: tuple[str, ...], keep: int) -> None:
            node: Any = data
            for key in path[:-1]:
                node = node[key]
            lst = node[path[-1]]
            if len(lst) > keep:
                data["truncated"]["+".join(path)] = data["truncated"].get("+".join(path), 0) + len(lst) - keep
                node[path[-1]] = lst[:keep]

        for keep in (32, 16, 8, 4, 0):
            if self._size(data) <= MAX_BYTES:
                break
            for path in (("retrieval", "legs"), ("retrieval", "fused"), ("evidence_rejected",), ("evidence_selected",),
                         ("candidate_documents",), ("claims",), ("citations",), ("stages",), ("candidate_tables",)):
                trim(path, keep)
                if self._size(data) <= MAX_BYTES:
                    break
        if self._size(data) > MAX_BYTES:  # last resort: the plan / execution blobs
            data["plan"], data["execution"] = {"truncated": True}, {"truncated": True}
            data["truncated"]["plan_execution"] = 1
        return data
