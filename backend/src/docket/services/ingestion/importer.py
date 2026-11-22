"""Import user-chosen local files into the library via a managed source.

Used by the hidden `docket import-run` command (spawned by the desktop
daemon). Chosen files are copied -- originals are never modified -- into
`<data_dir>/imports`, which is registered as an ordinary local-folder source,
then ingested through the existing path-level pipeline entry.

Events carry only display names (basenames), reason codes and plain sentences;
never absolute paths or document text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, IO

from docket.core.db.models import SourceStatus
from docket.services.ingestion import skips
from docket.services.ingestion.failure import condense_error, plain_failure_reason
from docket.services.ingestion.pipeline import DISCOVERABLE_EXTENSIONS

MAX_PATHS = 200
MANAGED_DIRNAME = "imports"
MANAGED_DISPLAY_NAME = "Imported documents"
MAX_NAME_LEN = 200

EMPTY_FILE = "empty_file"
NOT_FOUND = "not_found"
NOT_A_FILE = "not_a_file"
UNREADABLE = "unreadable"
COPY_FAILED = "copy_failed"

_LOCAL_REASONS = {
    EMPTY_FILE: "The file is empty",
    NOT_FOUND: "The file was not found",
    NOT_A_FILE: "Not a regular file",
    UNREADABLE: "The file cannot be read (check its permissions)",
    COPY_FAILED: "Could not be copied into the library",
}

_FALLBACK_MESSAGE = "Could not be read"
_BAD_NAME_CHARS = re.compile(r'[\x00-\x1f\x7f/\\<>:"|?*]')
_ABS_PATH = re.compile(r"(?:[A-Za-z]:)?(?:[\\/][^\s\\/:'\"]+)+[\\/]([^\s\\/:'\"]+)")

Emit = Callable[[dict[str, Any]], None]


class ManifestError(ValueError):
    """The manifest is not usable (the CLI exits 2)."""


def reason_message(code: str) -> str:
    return _LOCAL_REASONS.get(code) or skips.reason_text(code)


def read_manifest(manifest: Path) -> list[Path]:
    try:
        data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ManifestError("The manifest could not be read as JSON") from exc
    paths = data.get("paths") if isinstance(data, dict) else None
    if not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths):
        raise ManifestError('The manifest must be {"paths": ["/absolute/file", ...]}')
    if len(paths) > MAX_PATHS:
        raise ManifestError(f"The manifest lists more than {MAX_PATHS} files")
    return [Path(p) for p in paths]


def reserve_stdout() -> IO[str]:
    """Keep the real stdout for the event stream; everything else (libraries,
    stray prints) goes to stderr, redacted."""
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    from docket.core.privacy import RedactedLogStream

    sys.stderr = RedactedLogStream(sys.stderr)
    return proto


def make_emitter(stream: IO[str]) -> Emit:
    def emit(event: dict[str, Any]) -> None:
        stream.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
        stream.flush()

    return emit


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_name(name: str) -> str:
    """A single path component: no separators or control characters, at most
    MAX_NAME_LEN characters, extension preserved."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(base).suffix
    stem = base[: len(base) - len(suffix)] if suffix else base
    stem = _BAD_NAME_CHARS.sub("_", stem).strip().lstrip(".").strip() or "document"
    suffix = _BAD_NAME_CHARS.sub("_", suffix)[:20]
    return stem[: max(1, MAX_NAME_LEN - len(suffix))] + suffix


def _scrub(text: str) -> str:
    """Drop directories from anything path-like in a message."""
    return _ABS_PATH.sub(r"\1", text)


def failure_message(error: object, name: str) -> str:
    try:
        text = _scrub(plain_failure_reason(condense_error(error), name)).strip()
    except Exception:  # noqa: BLE001
        text = ""
    return text or _FALLBACK_MESSAGE


@dataclass
class _Candidate:
    name: str
    source: Path | None = None
    reason: str | None = None


def validate(paths: list[Path], max_bytes: int) -> list[_Candidate]:
    out: list[_Candidate] = []
    seen: set[str] = set()
    for path in paths:
        name = path.name or "file"
        cand = _Candidate(name=name)
        out.append(cand)
        if not path.is_absolute():
            cand.reason = NOT_FOUND
            continue
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError):
            cand.reason = NOT_FOUND
            continue
        try:
            st = resolved.stat()
        except OSError:
            cand.reason = NOT_FOUND
            continue
        import stat as _stat

        if not _stat.S_ISREG(st.st_mode):
            cand.reason = NOT_A_FILE
        elif not os.access(resolved, os.R_OK):
            cand.reason = UNREADABLE
        elif st.st_size == 0:
            cand.reason = EMPTY_FILE
        elif path.suffix.lower() not in DISCOVERABLE_EXTENSIONS:
            cand.reason = skips.UNSUPPORTED_TYPE
        elif max_bytes and max_bytes > 0 and st.st_size > max_bytes:
            cand.reason = skips.TOO_LARGE
        if cand.reason is None:
            key = str(resolved)
            if key in seen:
                out.pop()  # duplicate in the manifest: collapsed
                continue
            seen.add(key)
            cand.source = resolved
    return out


def _managed_source(context, folder: Path):
    manager = context.source_manager
    for source in manager.list_sources():
        if (
            source.source_type == "local_folder"
            and source.status == SourceStatus.ACTIVE
            and Path(source.path) == folder
        ):
            return source
    return manager.register_source(folder, display_name=MANAGED_DISPLAY_NAME)


def _copy_into(folder: Path, src: Path, name: str) -> Path:
    """Copy `src` to `folder/<name>` (or a ' (n)' variant when different
    content already uses the name). Skips the copy when identical bytes are
    already there. Always returns the managed path."""
    digest = _sha256(src)
    clean = safe_name(name)
    suffix = Path(clean).suffix
    stem = clean[: len(clean) - len(suffix)] if suffix else clean
    n = 1
    while True:
        label = clean if n == 1 else f"{stem} ({n}){suffix}"
        target = folder / label
        if target.resolve().parent != folder.resolve():
            raise OSError("unsafe target")
        if not target.exists():
            break
        if target.is_file() and _sha256(target) == digest:
            return target
        n += 1
    tmp = folder / f".import-{os.getpid()}-{digest[:12]}.tmp"
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return target


def run_import(context, paths: list[Path], emit: Emit) -> dict[str, Any]:
    """Run one import and emit events. Returns the `finished` event."""
    cands = validate(paths, getattr(context.settings, "max_file_bytes", 0))
    emit({
        "event": "validated",
        "files": [
            {
                "name": c.name,
                "status": "rejected" if c.reason else "accepted",
                "reason": c.reason,
                "message": reason_message(c.reason) if c.reason else None,
            }
            for c in cands
        ],
    })
    accepted = [c for c in cands if c.reason is None]
    counts = {"ingested": 0, "unchanged": 0, "failed": 0, "skipped": 0}
    final: dict[str, Any] = {
        "event": "finished",
        "status": "failed",
        "source_id": None,
        "accepted": len(accepted),
        "rejected": len(cands) - len(accepted),
        **counts,
    }

    def finish(status: str | None = None) -> dict[str, Any]:
        final.update(counts)
        ok = counts["ingested"] + counts["unchanged"]
        bad = counts["failed"] + counts["skipped"] + final["rejected"]
        if status is None:
            status = "failed" if ok == 0 else ("succeeded" if bad == 0 else "partial")
        final["status"] = status
        emit(dict(final))
        return final

    if not accepted:
        return finish("failed")

    try:
        folder = Path(context.settings.data_dir) / MANAGED_DIRNAME
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o700)
        source = _managed_source(context, folder)
        final["source_id"] = source.id
        total = len(accepted)
        to_ingest: list[Path] = []
        info: dict[str, tuple[int, str]] = {}
        for index, cand in enumerate(accepted, start=1):
            try:
                target = _copy_into(folder, cand.source, cand.name)
            except OSError:
                emit(_file_event("start", index, total, cand.name))
                counts["failed"] += 1
                emit(_file_event("done", index, total, cand.name, "failed", COPY_FAILED,
                                 reason_message(COPY_FAILED)))
                continue
            to_ingest.append(target)
            info[str(target)] = (index, cand.name)

        seen: set[str] = set()

        def progress(event) -> None:
            index, name = info.get(str(event.path), (event.index, event.path.name))
            if event.kind == "start":
                emit(_file_event("start", index, total, name))
                return
            seen.add(str(event.path))
            res = event.result
            status, reason, message, chunks = _result_fields(res, name)
            counts[status] += 1
            emit(_file_event("done", index, total, name, status, reason, message, chunks))

        if to_ingest:
            try:
                context.pipeline.run_ingestion_for_paths(
                    source.id, to_ingest, progress=progress, missing="error"
                )
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:  # noqa: BLE001
                if _is_lock_error(exc):
                    raise
                for key, (index, name) in info.items():
                    if key not in seen:
                        counts["failed"] += 1
                        emit(_file_event("done", index, total, name, "failed", skips.READ_FAILED,
                                         failure_message(exc, name)))
    except KeyboardInterrupt:
        try:
            finish("cancelled")
        except Exception:  # noqa: BLE001
            pass
        raise
    return finish()


def _is_lock_error(exc: BaseException) -> bool:
    from docket.core.writer_lock import LibraryReplacedError, WriterLockBusyError

    return isinstance(exc, (WriterLockBusyError, LibraryReplacedError))


def _result_fields(res, name: str) -> tuple[str, str | None, str | None, int]:
    if res is None:
        return "failed", skips.READ_FAILED, _FALLBACK_MESSAGE, 0
    status = res.status
    if status in ("ingested", "unchanged"):
        return status, None, None, int(res.chunks_written or 0)
    if status == "skipped":
        code = res.skip_reason or skips.READ_FAILED
        return "skipped", code, reason_message(code), 0
    # failed (and anything unexpected, e.g. "deleted") counts as failed
    code = skips.classify_exception(res.error) if isinstance(res.error, BaseException) else None
    if code:
        return "failed", code, reason_message(code), 0
    return "failed", skips.READ_FAILED, failure_message(res.error, name), 0


def _file_event(phase, index, total, name, status=None, reason=None, message=None, chunks=0):
    return {
        "event": "file",
        "phase": phase,
        "index": index,
        "total": total,
        "name": name,
        "status": status,
        "reason": reason,
        "message": message,
        "chunks": chunks,
    }
