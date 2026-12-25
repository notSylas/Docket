"""Private output helpers for eval artifacts (runs, judged files, reports, label sheets).

Eval outputs hold full prompts, answers and passage text of the user's documents, so every
file the scripts creates is mode 0600 inside a 0700 directory (directories the tool creates;
existing directories are never re-permissioned). `--redact` style helpers strip the
text-bearing fields so an exported copy can be shared as aggregate data only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import IO, Any

from docket.eval.schema import RunRecord

PRIVATE_FILE_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
REDACTED = "[redacted]"

def ensure_private_dir(path: Path | str) -> Path:
    """Create `path` (and parents) if missing; a directory created here is chmod 0700.
    An already existing directory is left untouched."""
    path = Path(path)
    if path.is_dir():
        return path
    missing = [p for p in (path, *path.parents) if not p.exists()]
    path.mkdir(parents=True, exist_ok=True)
    for created in missing:
        # only the leaf is guaranteed private; parents created on the way are tightened too
        os.chmod(created, PRIVATE_DIR_MODE)
    return path


def open_private(path: Path | str, *, overwrite: bool = True, binary: bool = False) -> IO[Any]:
    """Open for writing a file that is mode 0600 (created with that mode, and tightened if it
    already existed). `overwrite=False` is create-only (raises FileExistsError)."""
    path = Path(path)
    ensure_private_dir(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if overwrite else os.O_EXCL)
    fd = os.open(path, flags, PRIVATE_FILE_MODE)
    os.fchmod(fd, PRIVATE_FILE_MODE)
    return os.fdopen(fd, "wb" if binary else "w", **({} if binary else {"encoding": "utf-8"}))


def write_private_text(path: Path | str, text: str, *, overwrite: bool = True) -> None:
    with open_private(path, overwrite=overwrite) as fh:
        fh.write(text)


# -- redaction ----------------------------------------------------------------------------


_RECORD_KEEP = frozenset({
    "question_id", "repeat", "abstained", "mode", "prompt_eval_count", "eval_count", "dropped_chunk_ids",
    "scope_file_count", "gold_fingerprint", "benchmark_fingerprint", "revoked_source_ids", "latency_s",
    "answer_status", "answer_outcome", "abstention_reason", "latency_by_phase", "spans_indexed", "engine",
    "engine_observed",
})
_CONFIG_KEEP = frozenset({
    "gen_model", "embed_model", "rewrite_model", "num_ctx", "num_predict", "answer_temperature", "answer_think",
    "rewrite_enabled", "rewrite_temperature", "rewrite_think", "query_scope_enabled", "query_ambiguity_enabled",
    "compute_stage_enabled", "top_k", "requested_mode", "engine",
})
_MANIFEST_KEEP = frozenset({
    "version", "lane", "created_at", "code_commit", "git_dirty", "models", "judges", "self_judged",
    "gold_fingerprint", "corpus_hashes_fingerprint", "corpus_files", "python_version", "packages",
    "model_digests", "prompt_hashes", "lock_hashes", "engine", "engine_binary_sha256", "expected_repeats",
})


def redact_record(record: RunRecord) -> RunRecord:
    """A new record holding only fields known to carry no document or user text. Anything not listed here,
    including fields added later, is left at its empty default."""
    data = record.model_dump(mode="json")
    kept: dict[str, Any] = {k: data[k] for k in _RECORD_KEEP}
    kept["answer"] = REDACTED if record.answer else ""
    kept["citations"] = [{"chunk_id": c.chunk_id, "citation_label": REDACTED, "source_display_name": REDACTED}
                         for c in record.citations]
    kept["retrieved"] = [{"chunk_id": c.chunk_id, "source_id": c.source_id, "text": "",
                          "citation_label": REDACTED, "source_display_name": REDACTED} for c in record.retrieved]
    kept["configuration"] = {k: v for k, v in record.configuration.items() if k in _CONFIG_KEEP}
    if record.manifest:
        kept["manifest"] = {k: v for k, v in record.manifest.items() if k in _MANIFEST_KEEP}
    if record.error:  # the exception's type; its message can quote files, paths or document text
        name = record.error.split(":", 1)[0].strip()
        kept["error"] = name if name.isidentifier() else REDACTED
    return RunRecord.model_validate(kept)


_JUDGED_KEEP = ("question_id", "repeat", "verdict", "source", "judge_models", "disagreement", "support_checked",
                "record_fingerprint", "gold_fingerprint", "answer_model", "self_judged", "judge_contract",
                "judge_roles")


def redact_judged(data: dict) -> dict:
    """One judged run reduced to verdicts and bindings: no statements and no judge reasons."""
    kept = {k: data[k] for k in _JUDGED_KEEP if k in data}
    kept["claims"] = [
        {"kind": c.get("kind"), "statement": REDACTED,
         "verdicts": {m: {"supported": v.get("supported"), "attempts": v.get("attempts")}
                      for m, v in c.get("verdicts", {}).items()}}
        for c in data.get("claims", [])
    ]
    return kept


_REPORT_AGGREGATES = (
    "repeats", "runs", "overall", "by_type", "by_split", "by_formula", "recall_k", "recall_any", "recall_all",
    "fact_in_context", "abstention_precision", "abstention_recall", "wrongful_abstention",
    "revoked_retrieval_leaks", "revoked_answer_leaks", "failures", "failures_by_type", "judged_runs",
    "judge_disagreements", "latency_p50_s", "latency_p90_s", "ci_method", "overall_ci", "judge_models",
    "answer_models", "self_judged", "gold_fingerprint", "expected_questions", "complete", "document_clusters",
    "provisional",
)


def redact_report(report: dict) -> dict:
    """The aggregate part of a report. Document names become numbers; configurations, manifest paths,
    environment and free text are not exported."""
    kept = {k: report[k] for k in _REPORT_AGGREGATES if k in report}
    kept["by_document"] = {
        f"document-{n}": value for n, (_, value) in enumerate(sorted(report.get("by_document", {}).items()), 1)
    }
    milestone = report.get("milestone") or {}
    kept["milestone"] = {k: milestone[k] for k in ("passed", "test_rate") if k in milestone}
    kept["missing_questions"] = len(report.get("missing_questions", []))
    kept["short_questions"] = len(report.get("short_questions", []))
    if report.get("manifest"):
        kept["manifest"] = {k: v for k, v in report["manifest"].items() if k in _MANIFEST_KEEP}
    return kept
