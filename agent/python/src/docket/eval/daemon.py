"""Runs a gold set through `docketd`, so that the Rust answering path is what gets measured.

The corpus is ingested exactly as for the in-process run, into a scratch data folder; a daemon started here
(isolated: it refuses any default or installed path) then answers over its own API. Citations are read back
from the daemon's result. The daemon does not report what it retrieved, so `retrieved` holds the cited
passages only and retrieval metrics do not apply to these runs.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from docket.core.db.models import Chunk
from docket.eval.runner import EvalRunner, EvalSetupError
from docket.eval.schema import Question, RecordedChunk, RecordedCitation, RunRecord
from docket.intelligence.query.conversation import ConversationTurn

_LOCAL = ("127.0.0.1", "localhost", "::1")


class _Unix(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("docket", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class DaemonEvalRunner(EvalRunner):
    def __init__(self, corpus_dir: Path, *, docketd: Path, model_url: str, timeout: float = 900, **kwargs: Any):
        address = urlsplit(model_url)
        if address.hostname not in _LOCAL:
            raise EvalSetupError("--engine rust measures against a model server on this machine only")
        if not Path(docketd).is_file():
            raise EvalSetupError(f"no docketd at {docketd}")
        super().__init__(corpus_dir, **kwargs)
        self._docketd, self._model_url, self._timeout = Path(docketd).resolve(), model_url, timeout
        self._runtime = Path(tempfile.mkdtemp(prefix="dk-eval-"))  # short: a socket path has a length limit
        self._process: subprocess.Popen | None = None

    def close(self) -> None:
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(20)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
            self._process = None
        shutil.rmtree(self._runtime, ignore_errors=True)
        super().close()

    def _environment(self) -> dict[str, str]:
        base, settings = self._runtime, self._context.settings
        launches = base / "launches.log"
        worker = base / "worker.sh"
        worker.write_text(f'#!/bin/sh\necho "$@" >> {launches}\nexec {sys.executable} -m docket "$@"\n')
        worker.chmod(0o700)
        (base / "home").mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_", "XDG_", "OLLAMA_"))}
        ledger = os.environ.get("ALPHA_GEN_LOG", "").strip()
        env.update(
            HOME=str(base / "home"), XDG_RUNTIME_DIR=str(base), DOCKET_ISOLATED="1",
            PYTHONPATH=os.pathsep.join(p for p in sys.path if p),
            DOCKET_DATA_DIR=str(self._data_dir), DOCKET_SOCKET=str(base / "d.sock"),
            DOCKET_WORKER_CMD=f"{worker} worker", DOCKET_IMPORT_CMD=f"{worker} import-run",
            DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION="rust",
            DOCKET_EMBED_TOKENIZER="heuristic", DOCKET_HEALTH_INTERVAL_MS="0", DOCKET_INFERENCE_RETRIES="0",
            DOCKET_GEN_MODEL=settings.gen_model, DOCKET_EMBED_MODEL=settings.embed_model,
            DOCKET_QUERY_MODEL_ADDR=urlsplit(self._model_url).netloc, OLLAMA_HOST=self._model_url,
            HF_HUB_OFFLINE="1", ALPHA_GEN_LOG=ledger or str(base / "calls.jsonl"),
        )
        if os.environ.get("ALPHA_GEN_CAP"):
            env["ALPHA_GEN_CAP"] = os.environ["ALPHA_GEN_CAP"]
        return env

    def ingest(self, progress=None) -> None:
        super().ingest(progress)
        log = self._runtime / "docketd.log"
        with open(log, "wb") as out:
            self._process = subprocess.Popen(
                [str(self._docketd)], env=self._environment(), stdout=out, stderr=out, start_new_session=True)
        end = time.monotonic() + 120
        while time.monotonic() < end and self._process.poll() is None:
            try:
                if self._request("GET", "/v1/status")[0] == 200:
                    return
            except OSError:
                time.sleep(0.1)
        raise EvalSetupError(f"docketd did not start: {log.read_text(errors='replace')[-2000:]}")

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
        connection = _Unix(str(self._runtime / "d.sock"), self._timeout)
        try:
            connection.request(method, path, json.dumps(body) if body is not None else None,
                               {"Content-Type": "application/json"})
            reply = connection.getresponse()
            data = reply.read()
            return reply.status, json.loads(data) if data else None
        finally:
            connection.close()

    def _events(self, task_id: str) -> list[dict]:
        connection = _Unix(str(self._runtime / "d.sock"), self._timeout)
        try:
            connection.request("GET", f"/v1/tasks/{task_id}/events", headers={"Accept": "text/event-stream"})
            events = []
            for line in connection.getresponse():
                if line.startswith(b"data:"):
                    events.append(json.loads(line[5:]))
                    if events[-1].get("type") == "state" and events[-1].get("state") in ("succeeded", "failed", "cancelled"):
                        break
            return events
        finally:
            connection.close()

    def _launched(self) -> int:
        log = self._runtime / "launches.log"
        return sum(line.startswith("worker") for line in log.read_text().splitlines()) if log.exists() else 0

    def run_once(self, question: Question, repeat: int, history: list[ConversationTurn] | None = None) -> RunRecord:
        if history is None:
            history = [ConversationTurn(question=t.question, answer=t.answer) for t in question.history]
        record = RunRecord(
            question_id=question.id, repeat=repeat, engine="rust", mode="daemon",
            spans_indexed=self._spans_indexed(question),
            revoked_source_ids=[self._source_ids[name] for name in question.setup.revoke],
            document_chunk_ids=self.document_chunk_ids(question),
            configuration={"gen_model": self._context.settings.gen_model,
                           "embed_model": self._context.settings.embed_model, "engine": "rust"},
        )
        body: dict[str, Any] = {"kind": "ask", "question": question.question}
        if history:
            body["history"] = [{"question": t.question, "answer": t.answer} for t in history]
        ids = self.scope_document_ids(question)
        if ids is not None:
            body["scope"] = {"documents": ids}
        workers, start = self._launched(), time.perf_counter()
        status, reply = self._request("POST", "/v1/tasks", body)
        events = self._events(reply["task_id"]) if status == 202 else []
        record.latency_s = time.perf_counter() - start
        record.engine_observed = "rust" if self._launched() == workers else "python-worker"
        result = next((e["result"] for e in events if e.get("type") == "result"), None)
        if result is None:
            errors = [e for e in events if e.get("type") == "error"] or [reply]
            record.error = f"daemon returned no result: {json.dumps(errors)[:500]}"
            record.answer_outcome = "infrastructure_failure"
            return record
        record.answer = result.get("answer") or ""
        record.abstained = bool(result.get("abstained"))
        record.answer_outcome = result.get("answer_outcome")
        record.validation_warnings = list(result.get("validation_warnings") or result.get("citation_violations") or [])
        record.citations = [
            RecordedCitation(citation_label=c["label"], chunk_id=c["chunk_id"],
                             source_display_name=c["source_display_name"])
            for c in result.get("citations") or []
        ]
        cited = {c.chunk_id: c for c in record.citations}
        with self._context.session_factory() as session:
            rows = session.execute(select(Chunk.id, Chunk.source_id, Chunk.text).where(Chunk.id.in_(cited))).all()
        record.retrieved = [
            RecordedChunk(chunk_id=i, source_id=s, text=t, citation_label=cited[i].citation_label,
                          source_display_name=cited[i].source_display_name)
            for i, s, t in rows
        ]
        return record
