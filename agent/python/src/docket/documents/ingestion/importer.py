"""Import user-chosen local files into the library via a managed source.

Used by the hidden `docket import-run` command (spawned by the desktop
daemon). Chosen files are copied -- originals are never modified -- into
`<data_dir>/imports`, which is registered as an ordinary local-folder source,
then ingested through the existing path-level pipeline entry.

Events carry only display names (basenames), reason codes and plain sentences;
never absolute paths or document text.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import itertools
import json
import os
import re
import shutil
import signal
import stat as _stat
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, IO

from docket.core.db.models import EvidenceVersion, SourceStatus, VersionStatus
from docket.documents.ingestion import skips
from docket.documents.ingestion.failure import condense_error, plain_failure_reason
from docket.documents.ingestion.pipeline import DISCOVERABLE_EXTENSIONS

MAX_PATHS = 200
MANAGED_DIRNAME = "imports"
MANAGED_DISPLAY_NAME = "Imported documents"
MAX_NAME_LEN = 200

EMPTY_FILE = "empty_file"
NOT_FOUND = "not_found"
NOT_A_FILE = "not_a_file"
UNREADABLE = "unreadable"
COPY_FAILED = "copy_failed"
NO_SPACE = "no_space"

LOCK_FILENAME = ".import.lock"
TMP_PREFIX = ".import-"
TMP_SUFFIX = ".tmp"
INTERRUPTED_REASON = "Import interrupted before this file finished"
# Seconds between a cancel request (SIGTERM) and the hard interrupt.
CANCEL_GRACE_SECONDS = 8.0
CANCEL_GRACE_ENV = "DOCKET_IMPORT_CANCEL_GRACE"
_COPY_BLOCK = 1 << 20

_LOCAL_REASONS = {
    EMPTY_FILE: "The file is empty",
    NOT_FOUND: "The file was not found",
    NOT_A_FILE: "Not a regular file",
    UNREADABLE: "The file cannot be read (check its permissions)",
    COPY_FAILED: "Could not be copied into the library",
    NO_SPACE: "Not enough disk space to import this file",
}
_CHANGED_MESSAGE = "The file changed while it was being copied; try again"
_CANCEL_INTERRUPTED = "Stopped while reading this file; nothing was kept. You can retry."
_CANCEL_NOT_STARTED = "Not imported: the import was cancelled before this file started."
_DUPLICATE_MESSAGE = "Same content as another selected file"

_FALLBACK_MESSAGE = "Could not be read"
_BAD_NAME_CHARS = re.compile(r'[\x00-\x1f\x7f/\\<>:"|?*]')
_ABS_PATH = re.compile(r"(?:[A-Za-z]:)?(?:[\\/][^\s\\/:'\"]+)+[\\/]([^\s\\/:'\"]+)")

Emit = Callable[[dict[str, Any]], None]


class ManifestError(ValueError):
    """The manifest is not usable (the CLI exits 2)."""


class ImportCancelled(KeyboardInterrupt):
    """Cooperative cancel: raised at a file boundary once a cancel was requested."""


class ImportBusyError(RuntimeError):
    """Another import holds the managed folder's import lock (the CLI exits 3)."""


class CopyChangedError(OSError):
    """The source file changed while it was being copied."""

    def __init__(self) -> None:
        super().__init__("changed during copy")


_CANCEL = threading.Event()


def request_cancel() -> None:
    _CANCEL.set()


def reset_cancel() -> None:
    _CANCEL.clear()


def cancel_requested() -> bool:
    return _CANCEL.is_set()


def _check_cancel() -> None:
    if _CANCEL.is_set():
        raise ImportCancelled


def cancel_grace_seconds() -> float:
    try:
        value = float(os.environ.get(CANCEL_GRACE_ENV, ""))
        return value if value >= 0 else CANCEL_GRACE_SECONDS
    except ValueError:
        return CANCEL_GRACE_SECONDS


def disarm_hard_interrupt() -> None:
    try:
        signal.setitimer(signal.ITIMER_REAL, 0)
    except (ValueError, AttributeError, OSError):
        pass  # not the main thread / unsupported platform


_lock_fds: set[int] = set()


def _close_lock_fds_in_child() -> None:
    # A forked child must not keep the parent's flock alive after it exits.
    for fd in list(_lock_fds):
        try:
            os.close(fd)
        except OSError:
            pass
    _lock_fds.clear()


os.register_at_fork(after_in_child=_close_lock_fds_in_child)


def _acquire_import_lock(folder: Path) -> int:
    fd = os.open(folder / LOCK_FILENAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
            raise ImportBusyError("Another import is already running") from None
        raise
    _lock_fds.add(fd)
    return fd


def _release_import_lock(fd: int) -> None:
    _lock_fds.discard(fd)
    try:
        os.close(fd)  # closing drops the flock; the file itself is permanent
    except OSError:
        pass


def reason_message(code: str) -> str:
    return _LOCAL_REASONS.get(code) or skips.reason_text(code)


def read_manifest(manifest: Path) -> list[Path]:
    try:
        data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ManifestError("The manifest could not be read as JSON") from exc
    paths = data.get("paths") if isinstance(data, dict) else None
    if (
        not isinstance(paths, list)
        or not paths
        or not all(isinstance(p, str) and p and "\x00" not in p for p in paths)
    ):
        raise ManifestError('The manifest must be {"paths": ["/absolute/file", ...]}')
    if len(paths) > MAX_PATHS:
        raise ManifestError(f"The manifest lists more than {MAX_PATHS} files")
    return [Path(p) for p in paths]


def reserve_stdout() -> IO[str]:
    """Keep the real stdout for the event stream; everything else (libraries,
    stray prints) goes to stderr, redacted, or is discarded."""
    from docket.core.privacy import protect_output_streams

    return protect_output_streams()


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
    stem = stem[: max(1, MAX_NAME_LEN - len(suffix))]
    # Filesystems limit bytes (255), not characters: keep room for " (n)".
    while len((stem + suffix).encode("utf-8")) > MAX_NAME_LEN and len(stem) > 1:
        stem = stem[:-1]
    return stem + suffix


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
        if not _stat.S_ISREG(st.st_mode):
            cand.reason = NOT_A_FILE
        elif not os.access(resolved, os.R_OK):
            cand.reason = UNREADABLE
        elif st.st_size == 0:
            cand.reason = EMPTY_FILE
        elif (
            path.suffix.lower() not in DISCOVERABLE_EXTENSIONS
            or resolved.suffix.lower() != path.suffix.lower()
        ):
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


_tmp_counter = itertools.count(1)


def _is_plain_file(path: Path) -> bool:
    try:
        return _stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _publish_no_overwrite(tmp: Path, target: Path) -> None:
    """Make `tmp`'s bytes appear at `target` without ever replacing anything.
    Raises FileExistsError when the name is taken."""
    try:
        os.link(tmp, target)
        return
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK, errno.EXDEV):
            raise
    # No hard links on this filesystem: exclusive-create and copy instead.
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as out, open(tmp, "rb") as inp:
            shutil.copyfileobj(inp, out, _COPY_BLOCK)
    except BaseException:
        target.unlink(missing_ok=True)  # we created it a moment ago
        raise


def _open_validated(src: Path) -> int:
    """A descriptor for the very file `validate` accepted: `src` is symlink-free, so a link put in its place (or in
    place of one of its folders) is refused, and a FIFO or device never blocks the import."""
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        opened = f"/proc/self/fd/{fd}"
        if not _stat.S_ISREG(os.fstat(fd).st_mode) or (os.path.islink(opened) and os.readlink(opened) != str(src)):
            raise CopyChangedError
    except BaseException:
        os.close(fd)
        raise
    return fd


def _copy_into(
    folder: Path, src: Path, name: str, by_digest: dict[tuple[str, str], Path] | None = None, max_bytes: int = 0
) -> Path:
    """Copy `src` into `folder` under a safe name (a ' (n)' variant when
    different content already uses the name) and return the managed path.

    The source is streamed once into a private temp file while hashed; the
    final name is picked from the digest and published with a no-overwrite
    link, so an existing imported document is never replaced. `by_digest`
    (one import run) maps content and extension to the managed file already
    chosen, so differently named files with identical bytes share one document
    only when the same parser would read them."""
    _check_cancel()
    tmp = folder / f"{TMP_PREFIX}{os.getpid()}-{next(_tmp_counter)}{TMP_SUFFIX}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        digest = hashlib.sha256()
        copied = 0
        with os.fdopen(fd, "wb") as out, os.fdopen(_open_validated(src), "rb") as inp:
            before = os.fstat(inp.fileno())
            while True:
                block = inp.read(_COPY_BLOCK)
                if not block:
                    break
                digest.update(block)
                out.write(block)
                copied += len(block)
                if max_bytes > 0 and copied > max_bytes:
                    raise CopyChangedError  # it was within the limit when it was validated
                _check_cancel()
            out.flush()
            after = os.fstat(inp.fileno())
        path_after = os.stat(src)
        if (
            (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
            or (before.st_size, before.st_mtime_ns) != (path_after.st_size, path_after.st_mtime_ns)
            or copied != before.st_size
        ):
            raise CopyChangedError
        hexdigest = digest.hexdigest()
        clean = safe_name(name)
        suffix = Path(clean).suffix
        same = (hexdigest, suffix.lower())
        if by_digest is not None and same in by_digest:
            return by_digest[same]

        stem = clean[: len(clean) - len(suffix)] if suffix else clean
        folder_real = folder.resolve()
        n = 1
        while True:
            label = clean if n == 1 else f"{stem} ({n}){suffix}"
            target = folder / label
            if target.parent.resolve() != folder_real:
                raise OSError("unsafe target")
            if os.path.lexists(target):
                if _is_plain_file(target) and _sha256(target) == hexdigest:
                    if by_digest is not None:
                        by_digest[same] = target
                    return target
                n += 1
                continue
            try:
                _publish_no_overwrite(tmp, target)
            except FileExistsError:
                continue  # raced: re-check this name (same bytes?) before moving on
            if by_digest is not None:
                by_digest[same] = target
            return target
    finally:
        tmp.unlink(missing_ok=True)


def _copy_failure(exc: OSError) -> tuple[str, str]:
    if isinstance(exc, CopyChangedError):
        return COPY_FAILED, _CHANGED_MESSAGE
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return NO_SPACE, reason_message(NO_SPACE)
    return COPY_FAILED, reason_message(COPY_FAILED)


def _cleanup_stale_tmp(folder: Path) -> None:
    for entry in folder.iterdir():
        if entry.name.startswith(TMP_PREFIX) and entry.name.endswith(TMP_SUFFIX):
            try:
                entry.unlink()  # removes a symlink itself, never its target
            except OSError:
                pass


def settle_interrupted(context, source_id: str, folder: Path) -> int:
    """Mark every PENDING version of managed files FAILED (clearing any
    partial units/chunks first) so a retry re-drives it. READY, SUPERSEDED and
    TEXT_READY versions and every file on disk are left alone. Returns the
    number settled."""
    prefix = str(folder) + os.sep
    with context.session_factory() as session:
        pending = [
            v.id
            for v in session.query(EvidenceVersion).filter(
                EvidenceVersion.source_id == source_id,
                EvidenceVersion.status == VersionStatus.PENDING,
            )
            if v.file_path and v.file_path.startswith(prefix)
        ]
    settled = 0
    pipeline = context.pipeline
    with pipeline._writer_lock.hold("settling an interrupted import"):
        for version_id in pending:
            try:
                pipeline._clear_version_chunks(version_id)
                context.evidence_manager.mark_version_status(
                    version_id, VersionStatus.FAILED, failure_reason=INTERRUPTED_REASON
                )
                settled += 1
            except Exception:  # noqa: BLE001 -- stays PENDING; settled by the next import
                continue
    return settled


def recover_managed(context) -> tuple[str, int]:
    """Startup reconciliation of an interrupted managed import (`import-run
    --recover-only`). Returns `(status, recovered)`.

    Takes the import lock NON-BLOCKING: when another importer holds it (an
    import is running, or an orphaned importer is still alive) nothing is
    touched and the result is `("busy", 0)`. Otherwise nothing is running, so
    stale copies are removed and PENDING versions of managed files become
    FAILED exactly as `run_import` does at its start (`("ok", n)`). Never
    creates the managed folder or source; READY/SUPERSEDED/TEXT_READY
    versions, their chunks and every imported file are left alone."""
    folder = Path(context.settings.data_dir) / MANAGED_DIRNAME
    if not folder.is_dir():
        return "ok", 0
    try:
        lock_fd = _acquire_import_lock(folder)
    except ImportBusyError:
        return "busy", 0
    try:
        source = None
        for candidate in context.source_manager.list_sources():
            if (
                candidate.source_type == "local_folder"
                and candidate.status == SourceStatus.ACTIVE
                and Path(candidate.path) == folder
            ):
                source = candidate
                break
        if source is None:
            return "ok", 0
        _cleanup_stale_tmp(folder)
        return "ok", settle_interrupted(context, source.id, folder)
    finally:
        _release_import_lock(lock_fd)


def _version_state(context, source_id: str, path: Path) -> tuple[bool, int]:
    """(a READY version exists for this managed file, its chunk count)."""
    try:
        with context.session_factory() as session:
            row = (
                session.query(EvidenceVersion.id)
                .filter(
                    EvidenceVersion.source_id == source_id,
                    EvidenceVersion.file_path == str(path),
                    EvidenceVersion.status == VersionStatus.READY,
                )
                .first()
            )
        if row is None:
            return False, 0
        try:
            chunks = len(context.pipeline._chunk_writer.chunk_ids_for_version(row[0]))
        except Exception:  # noqa: BLE001
            chunks = 0
        return True, chunks
    except Exception:  # noqa: BLE001
        return False, 0


def run_import(context, paths: list[Path], emit: Emit) -> dict[str, Any]:
    """Run one import and emit events. Returns the `finished` event."""
    max_bytes = getattr(context.settings, "max_file_bytes", 0) or 0
    cands = validate(paths, max_bytes)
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
    counts = {"ingested": 0, "unchanged": 0, "failed": 0, "skipped": 0, "cancelled": 0}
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

    total = len(accepted)
    folder: Path | None = None
    source = None
    lock_fd: int | None = None
    info: dict[str, tuple[int, str]] = {}  # managed path -> (index, display name)
    dups: list[tuple[int, str, str]] = []  # (index, name, primary managed path)
    started: set[str] = set()
    seen: set[str] = set()
    finalized: set[int] = set()
    outcome: dict[str, str] = {}  # managed path -> final status

    def done(index, name, status, reason=None, message=None, chunks=0) -> None:
        counts[status] += 1
        finalized.add(index)
        emit(_file_event("done", index, total, name, status, reason, message, chunks))

    try:
        folder = Path(context.settings.data_dir) / MANAGED_DIRNAME
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o700)
        lock_fd = _acquire_import_lock(folder)
        source = _managed_source(context, folder)
        final["source_id"] = source.id
        # Recovery from an earlier crash / SIGKILL: stale copies and versions
        # left PENDING for managed files.
        _cleanup_stale_tmp(folder)
        settle_interrupted(context, source.id, folder)

        to_ingest: list[Path] = []
        by_digest: dict[tuple[str, str], Path] = {}
        for index, cand in enumerate(accepted, start=1):
            _check_cancel()
            try:
                target = _copy_into(folder, cand.source, cand.name, by_digest, max_bytes)
            except OSError as exc:
                code, message = _copy_failure(exc)
                emit(_file_event("start", index, total, cand.name))
                done(index, cand.name, "failed", code, message)
                continue
            key = str(target)
            if key in info:
                dups.append((index, cand.name, key))
                continue
            to_ingest.append(target)
            info[key] = (index, cand.name)

        def progress(event) -> None:
            index, name = info.get(str(event.path), (event.index, event.path.name))
            key = str(event.path)
            if event.kind == "start":
                _check_cancel()
                started.add(key)
                emit(_file_event("start", index, total, name))
                return
            seen.add(key)
            status, reason, message, chunks = _result_fields(event.result, name)
            outcome[key] = status
            done(index, name, status, reason, message, chunks)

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
                        outcome[key] = "failed"
                        done(index, name, "failed", skips.READ_FAILED, failure_message(exc, name))
        for index, name, key in dups:
            emit(_file_event("start", index, total, name))
            if outcome.get(key) in ("ingested", "unchanged"):
                done(index, name, "unchanged", None, _DUPLICATE_MESSAGE)
            else:
                done(index, name, "failed", skips.READ_FAILED, _FALLBACK_MESSAGE)
    except KeyboardInterrupt:
        disarm_hard_interrupt()
        try:
            if source is not None and folder is not None:
                settle_interrupted(context, source.id, folder)
            in_flight = {info[k][0]: k for k in started - seen}
            for index, cand in enumerate(accepted, start=1):
                if index in finalized:
                    continue
                if index in in_flight and source is not None:
                    key = in_flight[index]
                    committed, chunks = _version_state(context, source.id, Path(key))
                    if committed:
                        done(index, cand.name, "ingested", None, None, chunks)
                        continue
                    done(index, cand.name, "cancelled", "interrupted", _CANCEL_INTERRUPTED)
                else:
                    done(index, cand.name, "cancelled", "not_started", _CANCEL_NOT_STARTED)
            finish("cancelled")
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        if lock_fd is not None:
            _release_import_lock(lock_fd)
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
