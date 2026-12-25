"""Gold-set and run-record schemas, plus the YAML loader/validator.

A gold file is a YAML mapping::

    version: 1
    questions:
      - id: journeys-count
        type: single_fact
        question: How many user journeys does the PRD define?
        answerable: true
        must_contain: ["six"]          # plain text, or "re:<regex>"
        gold_spans: ["J-06 | Export a report to PDF"]   # verbatim, 20-60 chars
        reviewed: true

Matching strings (`must_contain`, `must_not_contain`, `enumeration`) are
normalized (see `docket.eval.scoring.normalize_text`) before comparison; an
entry starting with ``re:`` is a regular expression matched against the
normalized answer instead.

`split` defaults to a deterministic ~70/30 dev/test assignment by hash of the
question id, so adding questions never reshuffles existing ones.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from docket.intelligence.outcome import OUTCOMES

GOLD_SPAN_MIN_CHARS = 20
GOLD_SPAN_MAX_CHARS = 60
DEV_FRACTION_PERCENT = 70
REGEX_PREFIX = "re:"


class GoldSetError(ValueError):
    """A gold file could not be read or failed validation (message is user-facing)."""


def require_corpus_dir(corpus: Path, *, error_cls: type[Exception] = GoldSetError) -> Path:
    """Raise `error_cls` (each caller's own exception type -- `eval.benchmark`
    raises `GoldSetError`, `eval.runner` raises its own `EvalSetupError`) if
    `corpus` is not an existing directory; otherwise return it as a `Path`.
    Shared so both modules' identical "corpus folder does not exist" check
    can't independently drift in wording."""
    corpus = Path(corpus)
    if not corpus.is_dir():
        raise error_cls(f"corpus folder does not exist: {corpus}")
    return corpus


class QuestionType(str, Enum):
    SINGLE_FACT = "single_fact"
    TABLE_LOOKUP = "table_lookup"
    ENUMERATION = "enumeration"
    NUMERIC = "numeric"
    MULTI_DOC = "multi_doc"
    FOLLOW_UP = "follow_up"
    OUT_OF_CORPUS = "out_of_corpus"
    REVOKED = "revoked"


class Split(str, Enum):
    DEV = "dev"
    TEST = "test"


def default_split(question_id: str) -> Split:
    """Deterministic ~70/30 dev/test assignment from a hash of the id."""
    bucket = int(hashlib.sha256(question_id.encode("utf-8")).hexdigest(), 16) % 100
    return Split.DEV if bucket < DEV_FRACTION_PERCENT else Split.TEST


class HistoryTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    answer: str = Field(min_length=1)


class Scope(BaseModel):
    """The documents or sources a question is restricted to, as a user's selection would restrict it."""

    model_config = ConfigDict(extra="forbid")

    documents: list[str] = Field(default_factory=list)  # corpus-relative file paths
    sources: list[str] = Field(default_factory=list)  # source names (corpus sub-folders)

    @model_validator(mode="after")
    def _non_empty(self) -> Scope:
        if not (self.documents or self.sources):
            raise ValueError("scope needs documents or sources")
        return self


class Setup(BaseModel):
    """Per-question preconditions applied by the runner before asking."""

    model_config = ConfigDict(extra="forbid")

    revoke: list[str] = Field(default_factory=list)  # source names (corpus sub-folders)


def _check_patterns(field: str, patterns: list[str]) -> None:
    for pattern in patterns:
        if not pattern.strip():
            raise ValueError(f"{field} contains an empty entry")
        if pattern.startswith(REGEX_PREFIX):
            try:
                re.compile(pattern[len(REGEX_PREFIX) :])
            except re.error as exc:
                raise ValueError(f"{field}: invalid regex {pattern!r}: {exc}") from exc


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    type: QuestionType
    question: str = Field(min_length=1)
    answerable: bool
    must_contain: list[str] = Field(default_factory=list)
    must_not_contain: list[str] = Field(default_factory=list)
    gold_spans: list[str] = Field(default_factory=list)
    enumeration: list[str] = Field(default_factory=list)
    history: list[HistoryTurn] = Field(default_factory=list)
    setup: Setup = Field(default_factory=Setup)
    reviewed: bool = False
    split: Split | None = None
    origin: str | None = None  # where a drafted question came from (informational)
    source_documents: list[str] = Field(default_factory=list)
    formula_dependent: bool | None = None  # None means not reviewed for formula dependence
    # Outcomes that count as declining an unanswerable question; empty = a justified refusal only.
    acceptable_outcomes: list[str] = Field(default_factory=list)
    scope: Scope | None = None
    # Id of the earlier turn of a rolled-out conversation: history is then the candidate's own answers.
    follows: str | None = None
    # Reviewed family of related documents (versions, templates); families never cross dev/test.
    document_family: str | None = None

    @model_validator(mode="after")
    def _validate(self) -> Question:
        for field in ("must_contain", "must_not_contain", "enumeration"):
            _check_patterns(field, getattr(self, field))
        for span in self.gold_spans:
            length = len(span.strip())
            if not GOLD_SPAN_MIN_CHARS <= length <= GOLD_SPAN_MAX_CHARS:
                raise ValueError(
                    f"gold_spans entries must be {GOLD_SPAN_MIN_CHARS}-{GOLD_SPAN_MAX_CHARS} "
                    f"chars, got {length}: {span!r}"
                )

        if self.answerable:
            if not (self.must_contain or self.enumeration):
                raise ValueError("answerable questions need must_contain or enumeration")
            if not self.gold_spans:
                raise ValueError("answerable questions need at least one gold_spans quote")
        else:
            if self.must_contain or self.enumeration:
                raise ValueError("unanswerable questions must not set must_contain/enumeration")

        if self.type is QuestionType.OUT_OF_CORPUS and self.answerable:
            raise ValueError("out_of_corpus questions must have answerable: false")
        if self.type is QuestionType.REVOKED:
            if self.answerable:
                raise ValueError("revoked questions must have answerable: false")
            if not self.setup.revoke:
                raise ValueError("revoked questions need setup.revoke")
        if self.type is QuestionType.ENUMERATION and not self.enumeration:
            raise ValueError("enumeration questions need an enumeration list")
        if self.follows and self.history:
            raise ValueError("use either fixed history or follows, not both")
        if self.type is QuestionType.FOLLOW_UP and not (self.history or self.follows):
            raise ValueError("follow_up questions need history or follows")
        unknown = set(self.acceptable_outcomes) - OUTCOMES
        if unknown:
            raise ValueError(f"unknown acceptable_outcomes: {sorted(unknown)}")
        if self.type is QuestionType.MULTI_DOC and len(self.gold_spans) < 2:
            raise ValueError("multi_doc questions need at least two gold_spans")

        if self.split is None:
            self.split = default_split(self.source_documents[0] if len(self.source_documents) == 1 else self.id)
        return self


class GoldSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    population: str = "unspecified"  # set to real_user_documents for milestone runs
    questions: list[Question]

    @model_validator(mode="after")
    def _unique_ids(self) -> GoldSet:
        seen: set[str] = set()
        document_splits: dict[str, Split] = {}
        family_splits: dict[str, Split] = {}
        splits = {q.id: q.split for q in self.questions}
        for question in self.questions:
            if question.follows:
                if question.follows not in seen:
                    raise ValueError(f"{question.id}: follows must name an earlier question")
                if splits[question.follows] != question.split:
                    raise ValueError(f"{question.id}: a conversation cannot cross dev and test")
            if question.document_family:
                if family_splits.setdefault(question.document_family, question.split) != question.split:
                    raise ValueError(f"document family {question.document_family!r} appears in both dev and test")
            if question.id in seen:
                raise ValueError(f"duplicate question id: {question.id!r}")
            seen.add(question.id)
            for document in question.source_documents:
                if document in document_splits and document_splits[document] != question.split:
                    raise ValueError(f"source document {document!r} appears in both dev and test")
                document_splits[document] = question.split
        return self

    def by_id(self) -> dict[str, Question]:
        return {q.id: q for q in self.questions}


def _format_validation_error(path: Path, raw: Any, exc: ValidationError) -> str:
    lines = [f"invalid gold set {path}:"]
    questions = raw.get("questions") if isinstance(raw, dict) else None
    for err in exc.errors():
        loc = list(err["loc"])
        where = ".".join(str(part) for part in loc)
        if len(loc) >= 2 and loc[0] == "questions" and isinstance(loc[1], int):
            index = loc[1]
            qid = None
            if isinstance(questions, list) and index < len(questions):
                entry = questions[index]
                qid = entry.get("id") if isinstance(entry, dict) else None
            label = f"question #{index + 1}" + (f" ({qid})" if qid else "")
            where = f"{label}: {'.'.join(str(p) for p in loc[2:])}".rstrip(": ")
        lines.append(f"  - {where}: {err['msg']}")
    return "\n".join(lines)


def load_gold_set(path: str | Path) -> GoldSet:
    """Read and validate a gold YAML file. Raises `GoldSetError` with a
    readable message on any problem (missing file, bad YAML, bad schema)."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GoldSetError(f"cannot read gold set {path}: {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise GoldSetError(f"gold set {path} is not valid YAML: {exc}") from exc
    if isinstance(raw, list):  # bare list of questions is accepted too
        raw = {"questions": raw}
    if not isinstance(raw, dict):
        raise GoldSetError(f"gold set {path} must be a mapping with a 'questions' list")
    try:
        return GoldSet.model_validate(raw)
    except ValidationError as exc:
        raise GoldSetError(_format_validation_error(path, raw, exc)) from exc


# -- run records -----------------------------------------------------------


class RecordedCitation(BaseModel):
    citation_label: str
    chunk_id: str
    source_display_name: str


class RecordedChunk(BaseModel):
    source_id: str = ""
    formula_regions: list[dict[str, Any]] = Field(default_factory=list)
    chunk_id: str
    text: str
    citation_label: str
    source_display_name: str


class RunRecord(BaseModel):
    """Everything captured for one (question, repeat) run; one JSONL line."""

    question_id: str
    repeat: int = Field(ge=0)
    answer: str = ""
    abstained: bool = False
    citations: list[RecordedCitation] = Field(default_factory=list)
    validation_warnings: list[str] = Field(default_factory=list)
    mode: str | None = None
    retrieved: list[RecordedChunk] = Field(default_factory=list)
    system: str | None = None  # exact system prompt sent (None if generation never ran)
    prompt: str | None = None  # exact user prompt sent
    prompt_eval_count: int | None = None  # tokens Ollama actually evaluated, if known
    eval_count: int | None = None  # generated tokens, if known
    # Chunks retrieved but left out of the prompt to fit the token budget.
    dropped_chunk_ids: list[str] = Field(default_factory=list)
    # Follow-up rewrite used as a second retrieval query, if any.
    standalone_query: str | None = None
    # File names the retrieval was scoped to (explicit file reference), if any.
    scoped_to: list[str] | None = None
    # Period ambiguity the answer was asked to resolve, if any (see
    # `docket.intelligence.query.signals`): {"reason": "period", "options": [...]}.
    ambiguity: dict[str, Any] | None = None
    # Deterministic compute stage (flag compute_stage_enabled): plan, derivation
    # and fallback reason; None when the stage was off or did not apply.
    compute: dict[str, Any] | None = None
    # Query scope the question ran inside (None = unscoped), and how many
    # documents it held; absent in run files written before scoping existed.
    scope_label: str | None = None
    scope_file_count: int | None = None
    # Index coverage when the question was asked during indexing
    # ({"indexed", "total", "indexing"}); None otherwise and on older runs.
    index_coverage: dict[str, Any] | None = None
    agent_trace: list[dict[str, Any]] = Field(default_factory=list)
    model_calls: list[dict[str, Any]] = Field(default_factory=list)
    gold_fingerprint: str | None = None
    benchmark_fingerprint: str | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)
    revoked_source_ids: list[str] = Field(default_factory=list)
    latency_s: float = 0.0
    # Structured trust fields (doc 07 section 9); None on runs recorded before
    # they existed. `answer_status` is a docket.intelligence.query.trust.AnswerStatus
    # value, `abstention_reason` an AbstentionReason value.
    answer_status: str | None = None
    # INT-05: the closed `docket.intelligence.outcome.AnswerOutcome` value (None on older runs) and the citation audit record.
    answer_outcome: str | None = None
    answer_checks: dict[str, Any] | None = None
    abstention_reason: str | None = None
    claim_records: list[dict[str, Any]] | None = None
    # Exclusive wall seconds: scope_resolve, rewrite, search, resolve_evidence,
    # prompt_assembly, generation, citation_validation and overhead. Optional
    # compute time appears when used. Older run files leave this unset.
    latency_by_phase: dict[str, float] | None = None
    # Per gold span: does it appear in any indexed chunk of the corpus? Lets the
    # report tell a parse/chunk failure from a retrieval failure.
    spans_indexed: list[bool] = Field(default_factory=list)
    # Document-layer / KAG record for the answer (None when no flag acted).
    doc_layer: dict[str, Any] | None = None
    # Baseline manifest (eval.manifest.BaselineManifest dump); None on older runs.
    manifest: dict[str, Any] | None = None
    error: str | None = None
    # Every chunk id of each named source document, so that "not in the document" can be checked.
    document_chunk_ids: dict[str, list[str]] | None = None
    # Which engine answered: requested ("python" | "rust") and what was observed to answer.
    engine: str | None = None
    engine_observed: str | None = None


# Fields added after artifacts were first written: absent values do not change fingerprints.
_ADDITIVE_QUESTION = ("acceptable_outcomes", "scope", "follows", "document_family")
_ADDITIVE_RECORD = ("manifest", "document_chunk_ids", "engine", "engine_observed")


def load_records(path: str | Path) -> list[RunRecord]:
    records: list[RunRecord] = []
    with Path(path).open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                records.append(RunRecord.model_validate_json(line))
            except ValidationError as exc:
                raise GoldSetError(f"{path}:{line_no}: bad run record: {exc}") from exc
    validate_run_keys(records)
    return records


def fingerprint(value: BaseModel | dict) -> str:
    """Stable digest binding evaluation artifacts to the exact inputs scored."""
    payload = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    if isinstance(value, RunRecord):
        for name in _ADDITIVE_RECORD:
            if payload.get(name) is None:
                payload.pop(name, None)
    elif isinstance(value, GoldSet):
        for question in payload["questions"]:
            for name in _ADDITIVE_QUESTION:
                if not question.get(name):
                    question.pop(name, None)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_run_keys(records: list[RunRecord]) -> None:
    seen: set[tuple[str, int]] = set()
    for record in records:
        key = (record.question_id, record.repeat)
        if key in seen:
            raise GoldSetError(f"duplicate run {record.question_id}#{record.repeat}; compare mode files separately")
        seen.add(key)
