"""Runs a gold set through `QueryService` against a throwaway data dir.

The corpus folder is ingested into a temp data dir (never the user's real one).
Each immediate sub-folder of the corpus is one *source*, named after the folder,
so a question's `setup.revoke: [name]` can revoke it; a corpus with no
sub-folders is a single source named after the folder itself.

Recording is done by decorating the services `QueryService` already accepts
(inference gateway, evidence resolver) -- no production code is modified:

- `RecordingGateway` captures the exact system/prompt sent, the reply, latency,
  and (when the inner gateway exposes it) Ollama's `prompt_eval_count`.
- `RecordingResolver` captures the chunks that were resolved for the prompt,
  which is exactly the retrieved set on the fast path.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select

from docket.interfaces.cli.context import AppContext
from docket.core.config import settings
from docket.core.db.models import Chunk, EvidenceVersion, Source, SourceStatus, VersionStatus
from docket.eval.schema import (
    GoldSet,
    GoldSetError,
    Question,
    RecordedChunk,
    RecordedCitation,
    RunRecord,
    Split,
    fingerprint,
    require_corpus_dir,
)
from docket.eval.outputs import open_private
from docket.eval.scoring import normalize_text
from docket.inference.providers.gateway import (
    InferenceError,
    InferenceGateway,
    OllamaGateway,
    strip_think_block,
)
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.service import QueryService
from docket.knowledge.retrieval.resolver import EvidenceResolver, ResolvedEvidence

ProgressFn = Callable[[int, int, RunRecord], None]


class EvalSetupError(Exception):
    """The corpus or a question's setup cannot be run (message is user-facing)."""


class OllamaMetaGateway(OllamaGateway):
    """`OllamaGateway` that also keeps the last response's token counts in
    `last_generate_meta`, which `RecordingGateway` picks up. Lives here so the
    production gateway stays untouched."""

    last_generate_meta: dict[str, Any] | None = None

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        # Goes through the base class's request path (default options,
        # think fallback) so eval runs measure what production calls get.
        response = self._generate_response(system=system, prompt=prompt, **opts)
        self.last_generate_meta = {
            "prompt_eval_count": response.get("prompt_eval_count"),
            "eval_count": response.get("eval_count"),
        }
        return strip_think_block(response["response"])


@dataclass
class GenerateCall:
    system: str
    prompt: str
    response: str
    latency_s: float
    prompt_eval_count: int | None
    eval_count: int | None


class RecordingGateway:
    """Delegates to `inner` and remembers every `generate` call since `reset()`."""

    def __init__(self, inner: InferenceGateway):
        self.inner = inner
        self.calls: list[GenerateCall] = []

    def reset(self) -> None:
        self.calls = []

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        start = time.perf_counter()
        response = self.inner.generate(system=system, prompt=prompt, **opts)
        latency = time.perf_counter() - start
        meta = getattr(self.inner, "last_generate_meta", None) or {}
        self.calls.append(
            GenerateCall(system, prompt, response, latency, meta.get("prompt_eval_count"), meta.get("eval_count"))
        )
        return response

    def embed(self, text: str) -> list[float]:
        return self.inner.embed(text)

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return self.inner.embed_batch(texts)


class RecordingResolver:
    """Delegates to a real `EvidenceResolver`, recording resolved chunks."""

    def __init__(self, inner: EvidenceResolver):
        self.inner = inner
        self.resolved: list[ResolvedEvidence] = []

    def reset(self) -> None:
        self.resolved = []

    def resolve(self, chunk_id: str) -> ResolvedEvidence:
        chunk = self.inner.resolve(chunk_id)
        self.resolved.append(chunk)
        return chunk

    def resolve_many(self, chunk_ids: list[str]) -> list[ResolvedEvidence]:
        chunks = self.inner.resolve_many(chunk_ids)
        self.resolved.extend(chunks)
        return chunks


@dataclass(frozen=True)
class CorpusChunk:
    chunk_id: str
    source_name: str
    heading: str | None
    text: str
    source_document: str | None = None


def discover_sources(corpus_dir: Path) -> dict[str, Path]:
    """Map source name -> folder (see module docstring for the rule)."""
    corpus_dir = require_corpus_dir(corpus_dir, error_cls=EvalSetupError)
    subdirs = sorted(p for p in corpus_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not subdirs:
        return {corpus_dir.name: corpus_dir}
    loose = [p.name for p in corpus_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
    if loose:
        raise EvalSetupError(
            f"corpus {corpus_dir} mixes sub-folders (sources) and loose files {loose}; "
            "put every file inside a source sub-folder"
        )
    return {p.name: p for p in subdirs}


def _to_record_chunks(chunks: list[ResolvedEvidence]) -> list[RecordedChunk]:
    return [
        RecordedChunk(
            chunk_id=c.chunk_id,
            text=c.text,
            citation_label=c.citation_label,
            source_display_name=c.source_display_name,
            source_id=c.source_id,
            formula_regions=c.formula_regions,
        )
        for c in chunks
    ]


class EvalRunner:
    """Owns one ingested temp workspace and runs questions against it."""

    def __init__(
        self,
        corpus_dir: Path,
        *,
        gateway: InferenceGateway,
        parser: Any | None = None,
        data_dir: Path | None = None,
        top_k: int = settings.default_top_k,
        mode: QueryMode | None = None,
    ):
        self._corpus_dir = Path(corpus_dir).resolve()
        self._sources = discover_sources(corpus_dir)
        self._owns_data_dir = data_dir is None
        # mkdtemp (not TemporaryDirectory) so `close()` decides when to delete.
        self._data_dir = Path(data_dir) if data_dir else Path(tempfile.mkdtemp(prefix="docket-eval-"))
        self._gateway = RecordingGateway(gateway)
        self._context = AppContext.for_testing(
            data_dir=self._data_dir, gateway=self._gateway, parser=parser
        )
        self._top_k = top_k
        self._mode = mode
        self._source_ids: dict[str, str] = {}
        self._indexed_text: list[str] = []
        self.ingest_failures: list[str] = []
        self._resolver: RecordingResolver | None = None
        self._service: QueryService | None = None
        self._agent_trace: dict[str, Any] | None = None
        self._agent_calls: list[dict[str, Any]] = []

    # -- lifecycle --------------------------------------------------------

    def __enter__(self) -> EvalRunner:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._context.engine.dispose()
        if self._owns_data_dir:
            shutil.rmtree(self._data_dir, ignore_errors=True)

    # -- ingestion --------------------------------------------------------

    def ingest(self, progress: Callable[[str, Any], None] | None = None) -> None:
        ctx = self._context
        for name, path in self._sources.items():
            source = ctx.source_manager.register_source(path)
            self._source_ids[name] = source.id
            result = ctx.pipeline.run_ingestion_for_source(source.id, progress)
            for file_result in result.file_results:
                if file_result.status == "failed":
                    self.ingest_failures.append(f"{name}/{file_result.path.name}: {file_result.error}")
        table = ctx.vector_writer.table
        if table is None:
            raise EvalSetupError(f"nothing was indexed from {sorted(self._sources)}: {self.ingest_failures}")

        with ctx.session_factory() as session:
            texts = session.execute(select(Chunk.text)).scalars().all()
        self._indexed_text = [normalize_text(t) for t in texts]

        self._resolver = RecordingResolver(ctx.resolver)
        self._service = QueryService(
            engine=ctx.engine,
            table=table,
            gateway=self._gateway,  # type: ignore[arg-type]
            resolver=self._resolver,  # type: ignore[arg-type]
            top_k=self._top_k,
            settings=ctx.settings,
            trace_callback=self._capture_agent_trace,
        )

    def corpus_chunks(self) -> list[CorpusChunk]:
        """Every indexed chunk (parsed text, as stored) with its source name.

        Scoped to `status == READY` (servable) evidence versions, matching
        what `hybrid_search` actually returns at query time -- a version
        that's merely the latest lineage slot but still `PENDING`/`FAILED`
        owns no chunks a real query could ever surface, so including it here
        would make this eval corpus diverge from production retrieval.
        """
        names = {sid: name for name, sid in self._source_ids.items()}
        with self._context.session_factory() as session:
            rows = session.execute(
                select(Chunk.id, Chunk.source_id, Chunk.heading, Chunk.text, EvidenceVersion.file_path)
                .join(EvidenceVersion, Chunk.evidence_version_id == EvidenceVersion.id)
                .where(EvidenceVersion.status == VersionStatus.READY)
                .order_by(Chunk.source_id, Chunk.ordinal)
            ).all()
        return [
            CorpusChunk(cid, names.get(sid, sid), heading, text,
                        Path(path).resolve().relative_to(self._corpus_dir).as_posix() if path else None)
            for cid, sid, heading, text, path in rows
        ]

    def _capture_agent_trace(self, state: dict[str, Any]) -> None:
        """Keep the actual agent conversation and model token metadata."""
        if state.get("event") == "model_call":
            self._agent_calls.append({
                "path": "agent",
                "messages": self._serialize_agent_trace(state["messages"]),
                "response": self._serialize_agent_trace([state["response"]])[0],
                "model": state["model"], "options": state["options"],
                "tools": state["tools"], "latency_s": state["latency_s"],
            })
        else:
            self._agent_trace = state

    @staticmethod
    def _serialize_agent_trace(messages: list[Any]) -> list[dict[str, Any]]:
        trace: list[dict[str, Any]] = []
        for message in messages:
            row: dict[str, Any] = {
                "role": message.type,
                "content": message.content,
            }
            if getattr(message, "tool_calls", None):
                row["tool_calls"] = message.tool_calls
            if getattr(message, "tool_call_id", None):
                row["tool_call_id"] = message.tool_call_id
            meta = getattr(message, "response_metadata", None) or {}
            if meta:
                row["response_metadata"] = {
                    key: meta[key] for key in ("prompt_eval_count", "eval_count") if key in meta
                }
            usage = getattr(message, "usage_metadata", None)
            if usage:
                row["usage_metadata"] = dict(usage)
            trace.append(row)
        return trace

    # -- running ----------------------------------------------------------

    def check_setup(self, questions: list[Question]) -> None:
        for question in questions:
            for name in question.setup.revoke:
                if name not in self._sources:
                    raise EvalSetupError(
                        f"question {question.id!r} revokes unknown source {name!r}; "
                        f"corpus sources are {sorted(self._sources)}"
                    )

    def _set_status(self, names: list[str], status: SourceStatus) -> None:
        with self._context.session_factory() as session:
            for name in names:
                source = session.get(Source, self._source_ids[name])
                source.status = status
            session.commit()

    def _spans_indexed(self, question: Question) -> list[bool]:
        return [
            any(normalize_text(span) in text for text in self._indexed_text)
            for span in question.gold_spans
        ]

    def run_once(self, question: Question, repeat: int) -> RunRecord:
        assert self._service is not None and self._resolver is not None, "call ingest() first"
        self._gateway.reset()
        self._resolver.reset()
        self._agent_trace = None
        self._agent_calls = []
        history = [ConversationTurn(question=t.question, answer=t.answer) for t in question.history]
        record = RunRecord(
            question_id=question.id,
            repeat=repeat,
            spans_indexed=self._spans_indexed(question),
            revoked_source_ids=[self._source_ids[name] for name in question.setup.revoke],
            configuration={
                "gen_model": self._context.settings.gen_model,
                "embed_model": self._context.settings.embed_model,
                "num_ctx": self._context.settings.num_ctx,
                "num_predict": self._context.settings.num_predict,
                "answer_temperature": self._context.settings.answer_temperature,
                "answer_think": self._context.settings.answer_think,
                "rewrite_enabled": self._context.settings.rewrite_enabled,
                "rewrite_model": self._context.settings.rewrite_model,
                "rewrite_temperature": self._context.settings.rewrite_temperature,
                "rewrite_think": self._context.settings.rewrite_think,
                "query_scope_enabled": self._context.settings.query_scope_enabled,
                "query_ambiguity_enabled": self._context.settings.query_ambiguity_enabled,
                **(
                    {"compute_stage_enabled": True}
                    if self._context.settings.compute_stage_enabled
                    else {}
                ),
                "top_k": self._top_k,
                "requested_mode": self._mode.value if self._mode else "auto",
            },
        )
        start = time.perf_counter()
        try:
            result = self._service.ask(question.question, mode=self._mode, history=history or None)
        except Exception as exc:
            record.model_calls = list(self._agent_calls) + [asdict(call) for call in self._gateway.calls]
            record.retrieved = _to_record_chunks(self._resolver.resolved)
            record.error = f"{type(exc).__name__}: {exc}"
            from docket.intelligence.outcome import for_error

            record.answer_outcome = for_error(exc).value
            record.latency_s = time.perf_counter() - start
            return record
        record.latency_s = time.perf_counter() - start

        record.answer = result.answer
        record.abstained = result.abstained
        record.mode = result.mode
        record.validation_warnings = list(result.validation_warnings)
        record.dropped_chunk_ids = list(result.dropped_chunk_ids)
        record.standalone_query = result.standalone_query
        record.scoped_to = result.scoped_to
        record.ambiguity = result.ambiguity
        record.compute = result.compute
        record.doc_layer = getattr(result, "doc_layer", None)
        record.latency_by_phase = getattr(result, "latency_by_phase", None)
        record.scope_label = getattr(result, "scope_label", None)
        record.scope_file_count = getattr(result, "scope_file_count", None)
        record.index_coverage = getattr(result, "index_coverage", None)
        if getattr(result, "abstention_reason", None) is not None:
            record.abstention_reason = result.abstention_reason
        record.citations = [RecordedCitation(**c.model_dump()) for c in result.citations]
        from docket.intelligence.outcome import classify

        record.answer_outcome = classify(result).value
        record.answer_checks = getattr(result, "answer_checks", None)
        unique = {c.chunk_id: c for c in self._resolver.resolved}  # first-seen order, deduped
        record.retrieved = _to_record_chunks(list(unique.values()))
        record.model_calls = list(self._agent_calls) + [
            {"path": "generate", **asdict(call)} for call in self._gateway.calls
        ]
        if self._gateway.calls:
            last = self._gateway.calls[-1]  # the answer-generating call
            record.system, record.prompt = last.system, last.prompt
            record.prompt_eval_count = last.prompt_eval_count
            record.eval_count = last.eval_count
        if self._agent_trace is not None:
            trace = self._serialize_agent_trace(self._agent_trace["messages"])
            record.agent_trace = trace
            if not self._gateway.calls:
                final_index = max(
                    (i for i, row in enumerate(trace) if row["role"] == "ai"),
                    default=len(trace),
                )
                record.system = next(
                    (row["content"] for row in trace if row["role"] == "system"), None
                )
                record.prompt = "\n\n".join(
                    f"[{row['role']}] {row['content']}" for row in trace[:final_index]
                    if row["role"] != "system"
                )
                if final_index < len(trace):
                    meta = trace[final_index].get("response_metadata", {})
                    record.prompt_eval_count = meta.get("prompt_eval_count")
                    record.eval_count = meta.get("eval_count")
        if self._agent_calls and not self._gateway.calls:
            import json
            last_call = self._agent_calls[-1]
            record.prompt = json.dumps(last_call["messages"], ensure_ascii=False)
            meta = last_call["response"].get("response_metadata", {})
            usage = last_call["response"].get("usage_metadata", {})
            record.prompt_eval_count = meta.get("prompt_eval_count", usage.get("input_tokens"))
            record.eval_count = meta.get("eval_count", usage.get("output_tokens"))
        return record

    def run(
        self,
        questions: list[Question],
        *,
        repeats: int = 3,
        out_path: Path | None = None,
        progress: ProgressFn | None = None,
        gold_digest: str | None = None,
        benchmark_digest: str | None = None,
        manifest: dict | None = None,
    ) -> list[RunRecord]:
        """Run every question `repeats` times; append each record to
        `out_path` (JSONL) as it finishes so an interrupted run keeps its data.

        Questions with `setup.revoke` run last, each with its sources revoked
        only for the duration of that question (then restored), so ordering
        and other questions are unaffected.
        """
        self.check_setup(questions)
        ordered = [q for q in questions if not q.setup.revoke] + [
            q for q in questions if q.setup.revoke
        ]
        total = len(ordered) * repeats
        records: list[RunRecord] = []
        out = open_private(out_path) if out_path else None
        try:
            done = 0
            for question in ordered:
                self._set_status(question.setup.revoke, SourceStatus.REVOKED)
                try:
                    for repeat in range(repeats):
                        record = self.run_once(question, repeat)
                        record.gold_fingerprint = gold_digest
                        record.benchmark_fingerprint = benchmark_digest
                        record.manifest = manifest
                        records.append(record)
                        done += 1
                        if out:
                            out.write(record.model_dump_json() + "\n")
                            out.flush()
                        if progress:
                            progress(done, total, record)
                finally:
                    self._set_status(question.setup.revoke, SourceStatus.ACTIVE)
        finally:
            if out:
                out.close()
        return records


def select_questions(
    gold: GoldSet, *, split: Split | None = None, ids: list[str] | None = None
) -> list[Question]:
    questions = gold.questions
    if split is not None:
        questions = [q for q in questions if q.split is split]
    if ids:
        wanted = set(ids)
        unknown = wanted - {q.id for q in gold.questions}
        if unknown:
            raise EvalSetupError(f"unknown question ids: {sorted(unknown)}")
        questions = [q for q in questions if q.id in wanted]
    return list(questions)


def run_eval(
    gold: GoldSet,
    corpus_dir: Path,
    out_path: Path,
    *,
    gateway: InferenceGateway,
    parser: Any | None = None,
    repeats: int = 3,
    split: Split | None = None,
    ids: list[str] | None = None,
    top_k: int = settings.default_top_k,
    mode: QueryMode | None = None,
    progress: ProgressFn | None = None,
    manifest_path: Path | None = None,
    lane: str = "cpu",
    judges: list[str] | None = None,
    gold_path: Path | None = None,
    allow_cpu_fallback: bool = False,
) -> list[RunRecord]:
    """Ingest `corpus_dir` into a temp data dir, run the selected questions
    `repeats` times each, write JSONL to `out_path`, and clean up the temp dir."""
    benchmark_digest = None
    if manifest_path is not None:
        from docket.eval.benchmark import load_benchmark, verify_benchmark
        manifest = load_benchmark(manifest_path)
        benchmark_digest = verify_benchmark(manifest, gold, corpus_dir)
        if repeats != manifest.repeats:
            raise GoldSetError(f"frozen benchmark requires {manifest.repeats} repeats")
    questions = select_questions(gold, split=split, ids=ids)
    from docket.eval.benchmark import corpus_hashes
    from docket.eval.manifest import build_manifest, write_manifest

    from docket.eval.gpu_metrics import gpu_lane_guard

    manifest_file = out_path.with_name(out_path.name + ".manifest.json")
    with EvalRunner(corpus_dir, gateway=gateway, parser=parser, top_k=top_k, mode=mode) as runner:
        try:
            hashes = corpus_hashes(corpus_dir)
        except GoldSetError:
            hashes = None
        baseline = build_manifest(
            runner._context.settings, gold, lane=lane, judges=judges or [], gold_path=gold_path, corpus=hashes,
        )
        write_manifest(baseline, manifest_file, overwrite=True)

        def record_gpu(summary: Any) -> None:  # manifest sidecar gains the GPU summary (even if the guard then raises)
            baseline.gpu = summary.to_dict()
            write_manifest(baseline, manifest_file, overwrite=True)

        with gpu_lane_guard(
            lane, out_path.with_name(out_path.name + ".gpu.json"),
            allow_cpu_fallback=allow_cpu_fallback, on_summary=record_gpu,
        ):
            runner.ingest()
            return runner.run(
                questions, repeats=repeats, out_path=out_path, progress=progress,
                gold_digest=fingerprint(gold), benchmark_digest=benchmark_digest,
                manifest=baseline.model_dump(mode="json"),
            )
