"""The arithmetic seam between the Python table engine and the Rust core (`docket-core`, run as `docketd execute`).

`rust_execution` selects who computes:
  * ``python`` (default): the reference code runs; no request is built and nothing changes.
  * ``shadow``: both compute on the same bound operands; the Python result is used and every difference is recorded.
  * ``rust``: only the Rust result is used. A Rust refusal is the answer, and an unavailable or unreadable executor refuses:
    Python is never a fallback for a rejection. Rollback is setting the flag back.

No model call is made here in any mode.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from docket.core.config import settings
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import Unit

log = logging.getLogger(__name__)

CONTRACT_VERSION = 1
TIMEOUT_S = 10.0
# A `docketd` built before the `execute` subcommand ignores the argument and starts as the daemon. These make such a binary
# fail to start instead: an impossible socket and data directory, and no worker.
_HARMLESS = {"DOCKET_SOCKET": "/dev/null/docket-exec", "DOCKET_DATA_DIR": "/dev/null/docket-exec", "DOCKET_WORKER_CMD": "/bin/false",
             "DOCKET_IMPORT_CMD": "/bin/false"}

# Rust refusal code -> the engine's. A rejection stays a limitation, so that no retrieval or model path answers in its place;
# "unsupported" (an undefined operation, such as a change from zero) keeps the meaning it already has here.
_CODES = {
    "invalid_plan": "unverified_data", "overflow": "unverified_data", "unauthorized": "unauthorized",
    "incompatible_units": "incompatible_units", "missing_values": "missing_values", "incomplete_coverage": "incomplete_data",
    "duplicate_operand": "incomplete_data", "summary_rows": "summary_rows", "version_mismatch": "unverified_data",
    "entity_mismatch": "entity_mismatch", "measure_mismatch": "unverified_data", "period_mismatch": "incomplete_data",
    "ambiguous_row": "ambiguous_row", "unsupported": "unsupported",
}
_FIELDS = ("value", "rounded", "relation", "unit", "winners", "groups")


@dataclass
class Computed:
    """What an operation yields, whoever computed it. ``winners`` are operand ids."""

    value: str | None = None
    rounded: str | None = None
    relation: str | None = None
    unit: Unit = field(default_factory=Unit)
    winners: list[str] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)  # {"group", "value", "rounded", "members"}
    evidence: list[str] = field(default_factory=list)  # Rust only: the passages behind the operands, each once


class ExecutorUnavailable(Exception):
    pass


class _Process:
    """One long-lived `docketd execute`, one request line and one response line at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._binary: str | None = None

    def ask(self, request: dict) -> dict:
        line = json.dumps(request, separators=(",", ":")) + "\n"
        with self._lock:
            binary = settings.rust_execution_bin
            if not binary:
                raise ExecutorUnavailable("no execution binary is configured")
            try:
                if self._child is None or self._child.poll() is not None or self._binary != binary:
                    self.close()
                    self._child = subprocess.Popen([binary, "execute"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                                   env={**os.environ, **_HARMLESS})
                    self._binary = binary
                watchdog = threading.Timer(TIMEOUT_S, self._child.kill)
                watchdog.start()
                try:
                    self._child.stdin.write(line)
                    self._child.stdin.flush()
                    reply = self._child.stdout.readline()
                finally:
                    watchdog.cancel()
                if not reply.endswith("\n"):
                    raise ExecutorUnavailable("the execution process ended without answering")
                return json.loads(reply)
            except (OSError, ValueError) as exc:
                self.close()
                raise ExecutorUnavailable(type(exc).__name__) from exc
            except ExecutorUnavailable:
                self.close()
                raise

    def close(self) -> None:
        if self._child is not None:
            self._child.kill()
            self._child.wait()
            for stream in (self._child.stdin, self._child.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            self._child = None


_process = _Process()


def operand(ident: str, value, unit: Unit | None = None, *, version_id: str, **extra) -> dict:
    return {
        "id": ident, "value": None if value is None else format(value, "f"), "unit": asdict(unit or Unit()),
        "version_id": version_id, **extra,
    }


def ask(request: dict) -> dict:
    """One request to the core, whatever its kind. Raises `ExecutorUnavailable`."""
    return _process.ask(request)


def _ask(operation: str, operands: list[dict], constraints: dict, extra: dict) -> Computed:
    reply = ask({
        "v": CONTRACT_VERSION, "operation": operation, "operands": operands, "constraints": constraints, **extra,
    })
    try:
        if reply["status"] == "refused":
            code = _CODES.get(reply["code"], "unverified_data")
            rows = [ident.rsplit("/", 1)[0] for ident in reply.get("operands") or []]
            raise Refusal(code, reply["message"], **({"row_ids": rows[:20]} if rows else {}))
        if reply["status"] != "ok":
            raise ExecutorUnavailable("unknown reply")
        return Computed(
            value=reply["value"], rounded=reply["rounded"], relation=reply["relation"], unit=Unit(**reply["unit"]),
            winners=list(reply["winners"]), groups=list(reply["groups"]),
            evidence=[e["id"] for e in reply["evidence"]],
        )
    except (KeyError, TypeError) as exc:
        raise ExecutorUnavailable("unreadable reply") from exc


def verify_task(task: str, reference: Callable, request: Callable[[], dict], read: Callable[[dict], object], closed: object):
    """One deterministic verification under the configured mode. ``reference`` is the Python check; ``request`` builds what the
    core receives; ``read`` turns its reply into what ``reference`` returns. In rust mode an unavailable core or a refusal gives
    ``closed``, the answer that verifies nothing; in shadow mode Python's result stands and a difference is logged."""
    mode = settings.rust_execution
    if mode == "python":
        return reference()
    started = time.perf_counter()
    try:
        reply = ask({"task": task, **request()})
        if reply.get("status") != "ok":
            raise ExecutorUnavailable(f"refused: {reply.get('code')}")
        theirs = read(reply)
    except (ExecutorUnavailable, KeyError, TypeError) as exc:
        log.error("rust verification unavailable: task=%s (%s)", task, type(exc).__name__)
        theirs, failed = closed, True
    else:
        failed = False
    microseconds = int((time.perf_counter() - started) * 1e6)
    if mode == "rust":
        log.info("rust verification: task=%s ok=%s microseconds=%d", task, not failed, microseconds)
        return theirs
    mine = reference()
    if failed or mine != theirs:
        log.warning("rust shadow differs: task=%s", task)  # no document content in the log
    else:
        log.info("rust shadow agrees: task=%s", task)
    return mine


def _differences(mine: Computed, theirs: Computed) -> list[str]:
    def shown(c: Computed, name: str):
        v = getattr(c, name)
        return sorted(v) if name == "winners" else v

    return [name for name in _FIELDS if shown(mine, name) != shown(theirs, name)]


def _checked(constraints: dict) -> dict:
    """What the core was asked to hold the operands to, for the record."""
    held = {k: v for k, v in constraints.items() if (k.startswith("required_") and v) or (k.startswith("same_") and v is True)}
    return {"checked": held} if held else {}


def run(
    operation: str, reference: Callable[[], Computed], bound: Callable[[], tuple[list[dict], dict]], **extra,
) -> tuple[Computed, dict | None]:
    """One operation under the configured mode. ``reference`` is the Python computation; ``bound`` builds the operands and
    constraints the Rust core receives (not called in python mode). Returns the result to use and the record of the check."""
    mode = settings.rust_execution
    if mode == "python":
        return reference(), None
    operands, constraints = bound()
    extra = {k: v for k, v in extra.items() if v is not None}
    started = time.perf_counter()
    record = {"mode": mode, "operation": operation, "operands": len(operands)}
    if mode == "rust":
        try:
            result = _ask(operation, operands, constraints, extra)
        except ExecutorUnavailable as exc:
            log.error("rust execution unavailable (%s): %s refused", exc, operation)
            raise Refusal("unverified_data", "the calculation could not be verified because the execution core is unavailable") from exc
        return result, {**record, **_checked(constraints), "evidence": result.evidence,
                        "microseconds": int((time.perf_counter() - started) * 1e6)}

    # shadow: the Python outcome, refusal included, stands
    mine = theirs = mine_code = their_code = None
    refusal = None
    try:
        mine = reference()
    except Refusal as exc:
        refusal, mine_code = exc, exc.code
    try:
        theirs = _ask(operation, operands, constraints, extra)
    except Refusal as exc:
        their_code = exc.code
    except ExecutorUnavailable:
        their_code = "executor_unavailable"
    differs = _differences(mine, theirs) if mine and theirs else ([] if mine_code == their_code else ["refusal"])
    record.update(**_checked(constraints), **({"evidence": theirs.evidence} if theirs else {}))
    record.update(agree=not differs, microseconds=int((time.perf_counter() - started) * 1e6))
    if differs:
        record.update(differs=differs, python_refusal=mine_code, rust_refusal=their_code)
        log.warning("rust shadow differs: operation=%s differs=%s python_refusal=%s rust_refusal=%s",
                    operation, differs, mine_code, their_code)  # no document content in the log
    else:
        log.info("rust shadow agrees: operation=%s operands=%d", operation, len(operands))
    if refusal is not None:
        raise refusal
    return mine, record
