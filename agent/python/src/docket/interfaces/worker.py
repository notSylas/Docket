"""Line-delimited JSON-RPC 2.0 worker for the Rust service (`docketd`).

One JSON object per line on stdin (requests) and stdout (responses and
notifications). Nothing else may ever reach stdout: at start-up the real
stdout is duplicated for the protocol and file descriptor 1 is pointed at
stderr, so stray prints and native-library noise cannot corrupt the stream.
Logs go to stderr, which the daemon captures; log lines never carry question
or answer text.

Methods: ``ping``, ``status``, ``health``, ``sources.list``, ``query.ask``,
``evidence.get``, ``documents.remove`` (the one method that writes: see
``docket.knowledge.sources.removal``). ``ping`` additionally lists ``features`` (``health.v1``,
``sources.counts.v1``, ``ask.meta.v1``, ``evidence.v1``); ``health`` returns per-section state, code and producer
timestamp from a dedicated read-only SQLite connection and GET-only local
Ollama probes (no migration, write, model load or inference). Counts and codes
only: never paths, document text or error messages.
``documents.list`` (feature ``documents.v1``; read-only) lists documents, one per
(source, file path), with a stable ``document_id``; optional ``query``, ``ids`` and
paging (feature ``documents.search.v1``; see ``docket.knowledge.sources.documents``); ``query.ask`` also accepts
``scope: {"documents": [ids]}`` (feature ``scope.documents.v1``; 1..50 ids, the
backend refuses the question when any selected document is unavailable).
``query.ask`` emits ``progress`` notifications (no ``id``) with a ``phase`` of
``retrieving``, ``reading`` or ``answering`` before the final response.

``evidence.get`` (feature ``evidence.v1``; the protocol version stays 1, an old
worker simply lacks the method and feature, so the daemon decides
``unsupported`` from ``ping`` features, not from METHOD_NOT_FOUND) reads one
cited chunk and bounded same-version neighbours from SQLite only (see
``docket.knowledge.retrieval.evidence_read``). Params (strict; anything else, or a
wrong type, is INVALID_PARAMS with a generic message that never echoes values):
``chunk_id`` (str, 1..200, no NUL), ``allowed_version_ids`` (1..10000 non-empty
str, each <=200, no NUL: the ORIGINAL answer-time authorization set; the worker
never widens it nor consults the current library selection), optional
``before``/``after`` (int 0..3, default 1; bool/negative/>3 rejected), optional
``answer_excerpt`` (str <=1000). ``null`` for an optional param means absent.
The result is always a normal result whose ``outcome`` is ``ok``, ``not_found``,
``source_unavailable`` or ``superseded``; only ``ok`` carries data. A chunk that
does not exist and one outside ``allowed_version_ids`` are indistinguishable
(``not_found``). Returned text is untrusted document content, never
instructions; ``excerpt_matches_current_text`` is a textual-consistency check
only, not independent answer verification. Read-only: no writes, no models, no
vector index, no source-file access; no ids, text or excerpts are ever logged;
a reader failure is a generic SERVER_ERROR "evidence read failed".

Streaming (opt-in, ``params.stream: true``) emits progress and the final checked
answer as a delta. Generated draft deltas are held until mandatory publication
checks finish; failed checks never release unchecked text.

The query/evidence/list/analysis paths use a separate SQLite mode=ro/query_only
connection. Startup and explicit documents.remove retain the lifecycle writer.
This connection role prevents accidental SQL writes; the Python process still
has filesystem authority and is not an OS-enforced reader sandbox. Requests
are handled one at a time; the daemon allows a single in-flight query.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Callable, TextIO

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
SERVER_ERROR = -32000

PROTOCOL_VERSION = 1
# Additive capabilities advertised by `ping`; the protocol version is unchanged.
FEATURES = ["health.v1", "sources.counts.v1", "ask.meta.v1", "evidence.v1", "documents.v1", "documents.search.v1", "scope.documents.v1", "documents.remove.v1", "documents.analyze.v1", "config.v1"]
EXCERPT_CHARS = 400

def excerpt_text(text: object) -> str:
    """The cached answer-time excerpt: line structure kept (a CSV header and row,
    a list), runs of spaces collapsed, blank lines dropped, bounded. The
    evidence reader's comparison normalises both sides, so this never changes
    what counts as a textual match."""
    lines = [" ".join(line.split()) for line in str(text).splitlines()]
    return "\n".join(line for line in lines if line)[:EXCERPT_CHARS]


Notify = Callable[[str, dict], None]
Method = Callable[[dict, Notify], Any]

_PHASES = {
    "scope_resolve": "retrieving",
    "rewrite": "retrieving",
    "search": "retrieving",
    "resolve_evidence": "reading",
    "prompt_assembly": "answering",
    "generation": "answering",
    "citation_validation": "answering",
    "compute": "answering",
}


class RpcError(Exception):
    def __init__(self, code: int, message: str, kind: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.kind = kind


def _error(req_id: Any, code: int, message: str, kind: str | None = None) -> dict:
    err: dict[str, Any] = {"code": code, "message": message}
    if kind:
        err["data"] = {"kind": kind}
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _safe_message(exc: BaseException) -> str:
    from docket.core.privacy import redact_text

    first = (str(exc).strip().splitlines() or [""])[0][:200]
    return redact_text(first) or type(exc).__name__


def handle_line(line: str, methods: dict[str, Method], write: Callable[[dict], None]) -> None:
    """Handle one request line. Never raises."""
    if not line.strip():
        return
    try:
        req = json.loads(line)
    except ValueError:
        write(_error(None, PARSE_ERROR, "parse error"))
        return
    if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
        write(_error(req.get("id") if isinstance(req, dict) else None, INVALID_REQUEST, "invalid request"))
        return
    req_id = req.get("id")
    is_notification = "id" not in req
    params = req.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        if not is_notification:
            write(_error(req_id, INVALID_PARAMS, "params must be an object"))
        return
    method = methods.get(req["method"])
    if method is None:
        if not is_notification:
            write(_error(req_id, METHOD_NOT_FOUND, "method not found"))
        return

    def notify(name: str, body: dict) -> None:
        write({"jsonrpc": "2.0", "method": name, "params": {**body, "id": req_id}})

    try:
        result = method(params, notify)
    except RpcError as exc:
        if not is_notification:
            write(_error(req_id, exc.code, exc.message, exc.kind))
        return
    except Exception as exc:  # noqa: BLE001 -- the loop must survive any handler bug
        print(f"worker: {req['method']} failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        if not is_notification:
            write(_error(req_id, SERVER_ERROR, _safe_message(exc), type(exc).__name__))
        return
    if not is_notification:
        write({"jsonrpc": "2.0", "id": req_id, "result": result})


def serve(methods: dict[str, Method], rfile: TextIO, wfile: TextIO) -> None:
    def write(obj: dict) -> None:
        wfile.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
        wfile.flush()

    for line in rfile:
        handle_line(line, methods, write)


def build_methods(context: Any, service_factory: Callable[[Any, Any], Any]) -> dict[str, Method]:
    """Wire the protocol methods to the existing services.

    ``context`` is an ``AppContext``-shaped object; ``service_factory(context,
    table)`` returns a ``QueryService`` (the interactive session's factory).
    """
    from docket.interfaces.cli.context import AppContext

    reader = context.query_reader if isinstance(context, AppContext) else context
    started = time.monotonic()

    def ping(_params: dict, _notify: Notify) -> dict:
        return {"pong": True, "protocol": PROTOCOL_VERSION, "uptime_s": round(time.monotonic() - started, 1),
                "features": list(FEATURES)}

    def health(_params: dict, _notify: Notify) -> dict:
        from docket.operations.status import build_health

        return build_health(context.settings, started, PROTOCOL_VERSION, FEATURES)

    def status(_params: dict, _notify: Notify) -> dict:
        settings = context.settings
        out: dict[str, Any] = {
            "worker": "ok",
            "protocol": PROTOCOL_VERSION,
            "model": str(settings.gen_model),
            "embed_model": str(settings.embed_model),
            "chunks": None,
        }
        try:
            out["chunks"] = int(context.readiness.snapshot().chunks)
        except Exception:  # noqa: BLE001
            pass
        try:
            # Tiered indexing: counts per state, ETA from measured speeds, coverage.
            from docket.documents.ingestion.tiered import status_line, tier_status

            payload = tier_status(context.engine, context.ingest_queue)
            out["indexing"] = {**payload, "summary": status_line(payload)}
        except Exception:  # noqa: BLE001 -- advisory
            pass
        return out

    def sources_list(_params: dict, _notify: Notify) -> dict:
        from docket.knowledge.sources.resolve import display_names

        sources = [s for s in context.source_manager.list_sources() if s.status.value != "deleted"]
        names = display_names(sources)
        try:
            files = context.readiness.files_by_source()
        except Exception:  # noqa: BLE001
            files = {}
        reports: dict = {}
        db_path = getattr(context.settings, "sqlite_path", None)
        if db_path is not None:
            from docket.operations.status import source_reports

            reports = source_reports(db_path, context.settings.data_dir, [(s.id, s.status.value) for s in sources])
        return {
            "sources": [
                {
                    "id": s.id,
                    "display_name": names[s.id],
                    "path": s.path,
                    "status": s.status.value,
                    "files": int(files.get(s.id, 0)),
                    **reports.get(s.id, {}),
                }
                for s in sources
            ]
        }

    def _excerpt(chunk_id: str) -> str:
        try:
            text = reader.resolver.resolve(chunk_id).text
        except Exception:  # noqa: BLE001 -- an unresolvable chunk still has a label
            return ""
        return excerpt_text(text)

    def finish_removals() -> None:
        """An interrupted removal is completed before anything else is read; if it cannot be, nothing is answered."""
        if getattr(getattr(context, "settings", None), "data_dir", None) is None:
            return
        from docket.knowledge.sources.removal import resume_removals

        try:
            resume_removals(context)
        except Exception:  # noqa: BLE001 -- never let paths or content reach messages
            raise RpcError(SERVER_ERROR, "a document is still being removed; try again shortly", "RemovalPending") from None

    def documents_remove(params: dict, _notify: Notify) -> dict:
        from docket.core.writer_lock import WriterLockBusyError
        from docket.knowledge.sources.removal import remove_document

        document_id = params.get("document_id")
        if set(params) != {"document_id"} or not isinstance(document_id, str) or not 0 < len(document_id) <= 100:
            raise RpcError(INVALID_PARAMS, "document_id must be a document id string")
        try:
            done = remove_document(context, document_id)
        except WriterLockBusyError:
            return {"outcome": "busy"}
        except Exception:  # noqa: BLE001 -- never let paths or content reach messages
            raise RpcError(SERVER_ERROR, "the document could not be removed completely", "RemovalFailed") from None
        if done.outcome != "removed":
            return {"outcome": done.outcome}
        return {"outcome": "removed", "name": done.name, "source_id": done.source_id,
                "version_ids": done.version_ids, "original_kept": done.original_kept}

    def query_ask(params: dict, notify: Notify) -> dict:
        question = params.get("question")
        if not isinstance(question, str) or not question.strip():
            raise RpcError(INVALID_PARAMS, "question must be a non-empty string")
        scope_param = params.get("scope")
        scope = None
        if scope_param is not None:
            from docket.intelligence.query.scope import QueryScope

            if isinstance(scope_param, str):
                scope = QueryScope.for_source(scope_param)
            elif isinstance(scope_param, dict) and "documents" in scope_param:
                ids = scope_param["documents"]
                if (
                    not isinstance(ids, list)
                    or not ids
                    or not all(isinstance(i, str) and i and len(i) <= 200 and "\0" not in i for i in ids)
                    or len(ids) > 500
                    or len(set(ids)) > 50
                ):
                    raise RpcError(INVALID_PARAMS, "scope.documents must be 1..50 document id strings")
                scope = QueryScope.for_documents(ids)
            elif isinstance(scope_param, dict) and scope_param.get("source_id"):
                scope = QueryScope.for_source(str(scope_param["source_id"]))
            elif isinstance(scope_param, dict) and scope_param.get("folder"):
                scope = QueryScope.for_folder(str(scope_param["folder"]))
            else:
                raise RpcError(INVALID_PARAMS, "scope must be a source id or {source_id|folder}")
        history = params.get("history")
        if history is not None:
            if (
                not isinstance(history, list)
                or len(history) > 12
                or not all(
                    isinstance(t, dict)
                    and isinstance(t.get("question"), str)
                    and isinstance(t.get("answer"), str)
                    and len(t["question"]) <= 20000
                    and len(t["answer"]) <= 20000
                    for t in history
                )
            ):
                raise RpcError(INVALID_PARAMS, "history must be up to 12 {question, answer} strings")
        finish_removals()
        t0 = time.perf_counter()
        notify("progress", {"phase": "retrieving"})
        # Fresh table handle per question so a concurrent index write is seen.
        table = context.vector_writer.table
        if table is None:
            raise RpcError(SERVER_ERROR, "nothing is indexed yet", "NoContentIndexed")
        seen: list[str] = ["retrieving"]
        stream = params.get("stream") is True

        def on_progress(phase: str) -> None:
            name = _PHASES.get(phase, "retrieving")
            if stream and phase == "citation_validation":
                name = "validating"
            if name != seen[-1]:
                seen.append(name)
                notify("progress", {"phase": name})

        service = service_factory(reader, table)
        kwargs: dict[str, Any] = {"on_progress": on_progress}
        if stream:
            kwargs["on_delta"] = lambda text: notify("delta", {"text": text})
        if scope is not None:
            kwargs["scope"] = scope
        if history:
            from docket.intelligence.query.conversation import ConversationTurn

            # Reference resolution only: scope and retrieval are this turn's, so authorization is checked every turn.
            kwargs["history"] = [ConversationTurn(question=t["question"], answer=t["answer"]) for t in history]
        if params.get("diagnostics") is True:  # opt-in development trace (default off; DOCKET_DIAG_TRACE=1 also enables it)
            kwargs["diagnostics"] = True
            if params.get("diagnostics_excerpts") is True:
                kwargs["diagnostics_excerpts"] = True
        result = service.ask(question, **kwargs)
        total = time.perf_counter() - t0
        timings: dict[str, Any] = {"total_s": round(total, 3)}
        phases = getattr(result, "latency_by_phase", None)
        if phases:
            timings["by_phase"] = {k: round(float(v), 3) for k, v in phases.items()}
        from docket.intelligence.query.original_notes import original_notes

        notes = original_notes(context, [c.chunk_id for c in result.citations])
        from docket.operations.status import ask_metadata

        grants = {
            g.chunk_id: g
            for g in (getattr(result, "evidence_grants", None) or [])
            if not result.abstained
        }

        def grant_fields(chunk_id: str) -> dict[str, str]:
            g = grants.get(chunk_id)
            if g is None:
                return {}
            out = {"source_id": g.source_id, "evidence_version_id": g.evidence_version_id}
            if g.document_id:
                out["document_id"] = g.document_id
            if g.resolved_chunk_id:
                out["resolved_chunk_id"] = g.resolved_chunk_id
            return out

        return {
            "answer": result.answer,
            "abstained": bool(result.abstained),
            **ask_metadata(result),
            "citations": [
                {
                    "label": c.citation_label,
                    "source_display_name": c.source_display_name,
                    "chunk_id": c.chunk_id,
                    "excerpt": _excerpt(c.chunk_id),
                    **({"note": notes[c.chunk_id]} if c.chunk_id in notes else {}),
                    **grant_fields(c.chunk_id),
                }
                for c in result.citations
            ],
            "timings": timings,
            **({"diagnostic_trace": result.diagnostic_trace} if getattr(result, "diagnostic_trace", None) else {}),
        }

    def evidence_get(params: dict, _notify: Notify) -> dict:
        from docket.interfaces.worker_evidence import parse_evidence_params

        try:
            args = parse_evidence_params(params)
        except ValueError:
            raise RpcError(INVALID_PARAMS, "invalid evidence.get params") from None
        finish_removals()
        try:
            from docket.knowledge.retrieval.evidence_read import EvidenceReader

            return EvidenceReader(reader.session_factory).read(
                args["chunk_id"],
                args["allowed_version_ids"],
                before=args["before"],
                after=args["after"],
                answer_excerpt=args["answer_excerpt"],
            )
        except Exception:  # noqa: BLE001 -- never let content reach messages or logs
            raise RpcError(SERVER_ERROR, "evidence read failed", "EvidenceReadFailed") from None

    def documents_list(params: dict, _notify: Notify) -> dict:
        from docket.knowledge.sources.documents import (
            DEFAULT_LIMIT, MAX_IDS, MAX_LIMIT, MAX_QUERY, list_documents,
        )

        def _int(name: str, default: int, low: int, high: int | None) -> int:
            value = params.get(name)
            if value is None:
                return default
            if isinstance(value, bool) or not isinstance(value, int) or value < low or (high and value > high):
                raise RpcError(INVALID_PARAMS, f"{name} is out of range")
            return value

        source_id = params.get("source_id")
        if source_id is not None and (not isinstance(source_id, str) or not source_id or len(source_id) > 200):
            raise RpcError(INVALID_PARAMS, "source_id must be a non-empty string")
        limit = _int("limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
        offset = _int("offset", 0, 0, None)
        query = params.get("query")
        if query is not None and (not isinstance(query, str) or len(query) > MAX_QUERY or "\0" in query):
            raise RpcError(INVALID_PARAMS, "query must be a string of at most 200 characters")
        ids = params.get("ids")
        if ids is not None and (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= MAX_IDS
            or not all(isinstance(i, str) and 0 < len(i) <= 200 and "\0" not in i for i in ids)
        ):
            raise RpcError(INVALID_PARAMS, "ids must be 1..50 document id strings")
        try:
            return list_documents(
                reader.session_factory, source_id=source_id, limit=limit, offset=offset, query=query, ids=ids
            )
        except Exception:  # noqa: BLE001 -- never let paths or content reach messages
            raise RpcError(SERVER_ERROR, "document listing failed", "DocumentsListFailed") from None

    def documents_analyze(params: dict, _notify: Notify) -> dict:
        """Read-only, model-free: subject-word coverage for `query`, or computed observations and quoted conditions."""
        ids, query, mode = params.get("ids"), params.get("query"), params.get("mode")
        if mode not in ("coverage", "analyze"):
            raise RpcError(INVALID_PARAMS, "mode must be coverage or analyze")
        if ids is not None and (not isinstance(ids, list) or not 1 <= len(ids) <= 50
                                or not all(isinstance(i, str) and 0 < len(i) <= 200 for i in ids)):
            raise RpcError(INVALID_PARAMS, "ids must be 1..50 document id strings")
        if mode == "coverage" and (not isinstance(query, str) or not 0 < len(query) <= 8000):
            raise RpcError(INVALID_PARAMS, "query must be text")
        finish_removals()
        try:
            from docket.knowledge.evidence.store import ContentAddressedStore
            from docket.intelligence.analysis.observe import Analyst
            from docket.intelligence.tables.engine import TableEngine

            engine = TableEngine(reader.session_factory, ContentAddressedStore(context.settings.evidence_store_path),
                                 max_pages=context.settings.parse_max_pages)
            analyst = Analyst(reader.session_factory, engine)
            if mode == "coverage":
                return {"documents": analyst.coverage(query, ids)}
            return {"documents": analyst.analyze(ids)}
        except Exception:  # noqa: BLE001 -- never let content reach messages or logs
            raise RpcError(SERVER_ERROR, "analysis failed", "DocumentsAnalyzeFailed") from None

    def config_effective(_params: dict, _notify: Notify) -> dict:
        from docket.core.effective_config import build_report

        return build_report(context.settings)

    return {
        "config.effective": config_effective,
        "documents.analyze": documents_analyze,
        "documents.list": documents_list,
        "documents.remove": documents_remove,
        "ping": ping,
        "status": status,
        "health": health,
        "sources.list": sources_list,
        "query.ask": query_ask,
        "evidence.get": evidence_get,
    }


def _startup_checks(settings: Any) -> None:
    """Fail before serving when the model configuration is invalid, or when generations are being counted (a ledger or cap is
    named) by an implementation or destination that is not this checkout's. No request is sent and the provider is not probed."""
    from docket.inference.providers import preflight

    counting = bool(os.environ.get("ALPHA_GEN_LOG") or os.environ.get("ALPHA_GEN_CAP"))
    report = preflight.check(settings, probe=False, require_canonical_ledger=counting)
    if not report.ok:
        for problem in report.problems:
            print(f"worker: preflight {problem['code']}: {problem['message']}", file=sys.stderr, flush=True)
        raise SystemExit(2)


def run() -> None:
    """Entry point for `docket worker`."""
    # Reserve the real stdout for the protocol, then send fd 1 to stderr.
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    from docket.core.privacy import RedactedLogStream

    sys.stderr = RedactedLogStream(sys.stderr)
    from docket.interfaces.cli.context import build_context
    from docket.interfaces.cli.interactive.session import _default_factory

    context = build_context()
    _startup_checks(context.settings)
    try:
        try:
            from docket.knowledge.sources.removal import resume_removals

            resume_removals(context)
        except Exception as exc:  # noqa: BLE001 -- retried before the next question
            print(f"worker: a document removal is still pending: {type(exc).__name__}", file=sys.stderr, flush=True)
        serve(build_methods(context, _default_factory), sys.stdin, proto)
    finally:
        try:
            if "query_reader" in context.__dict__:
                context.query_reader.engine.dispose()
            context.engine.dispose()
        except Exception:  # noqa: BLE001
            pass
